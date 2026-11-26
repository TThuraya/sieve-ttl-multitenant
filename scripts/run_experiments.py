#!/usr/bin/env python3
"""Runs the TTL-aware SIEVE experiment grid with ttlsim and appends JSON lines to results/.

Usage:
  python3 scripts/run_experiments.py main         # policy x cache-size grid on all traces
  python3 scripts/run_experiments.py sensitivity  # reaper budget / scan period / metadata charging
Runs already present in the output file are skipped, so the script can be resumed.
"""
import json, os, subprocess, sys
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BIN = os.path.join(ROOT, "bin", "ttlsim")
TRACES = [4, 6, 7, 16, 26, 29, 42, 50]
SIZES = [0.1, 0.25, 0.5, 0.75, 1.0, 1.5]  # fraction of peak live bytes (TTL-aware working set)

# (label, extra args)
MAIN_POLICIES = [
    ("lru", ["--policy", "lru"]),
    ("lru-proactive", ["--policy", "lru-proactive"]),
    ("sieve", ["--policy", "sieve"]),
    ("sieve-proactive", ["--policy", "sieve-proactive"]),
    ("sieve-periodic-60s", ["--policy", "sieve-periodic", "--period", "60"]),
    ("sieve-m1", ["--policy", "sieve-m1"]),
    ("sieve-m2", ["--policy", "sieve-m2", "--reap", "1", "--reap-zone", "all"]),
    ("sieve-ttl", ["--policy", "sieve-ttl", "--reap", "1", "--reap-zone", "all"]),
    ("sieve-ttl-survivor", ["--policy", "sieve-ttl", "--reap", "1", "--reap-zone", "survivor"]),
    ("sieve-ttl-adaptive", ["--policy", "sieve-ttl", "--reap", "1", "--reap-max", "16", "--reap-zone", "all"]),
]

SENS_TRACES = TRACES
SENS_SIZES = [0.25, 1.0]
SENS_POLICIES = (
    [(f"sieve-ttl-k{k}", ["--policy", "sieve-ttl", "--reap", str(k), "--reap-zone", "all"]) for k in (2, 4, 8)]
    + [(f"sieve-periodic-{p}s", ["--policy", "sieve-periodic", "--period", str(p)]) for p in (10, 300)]
    # metadata charged to capacity: 48 B per object for everyone (memcached-like item header),
    # plus 16 B expiry-index metadata for the proactive policy
    + [(f"{n}-md48", a + ["--obj-md", "48"]) for n, a in [
        ("sieve", ["--policy", "sieve"]),
        ("sieve-ttl", ["--policy", "sieve-ttl", "--reap", "1", "--reap-zone", "all"]),
        ("lru-proactive", ["--policy", "lru-proactive", "--charge-expiry-md"]),
        ("sieve-proactive", ["--policy", "sieve-proactive", "--charge-expiry-md"]),
    ]]
)


def trace_stats():
    """cluster -> (peak live bytes, median TTL)"""
    out = {}
    for f in ("trace_stats_part1.jsonl", "trace_stats_part2.jsonl", "trace_stats_part3.jsonl"):
        p = os.path.join(ROOT, "results", f)
        if os.path.exists(p):
            for line in open(p):
                d = json.loads(line)
                c = int(os.path.basename(d["trace"]).replace("cluster", "").replace(".bin", ""))
                out[c] = (d["peak_live_bytes"], d["ttl_p50"])
    return out


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "main"
    global BIN
    if mode == "main":
        traces, sizes, pols, outname = TRACES, SIZES, MAIN_POLICIES, "main.jsonl"
    elif mode == "fillmodel":
        # robustness check for contribution 1: the client's fill write after a read miss is not
        # counted as reuse (--fill-window 5), i.e. a more faithful look-aside replay
        BIN = os.path.join(ROOT, "bin", "ttlsim")
        traces, sizes, outname = TRACES, [0.25, 0.5, 1.0], "robustness_fillmodel.jsonl"
        pols = [(n, a + ["--fill-window", "5"]) for n, a in MAIN_POLICIES
                if n in ("lru", "lru-proactive", "sieve", "sieve-proactive", "sieve-m1", "sieve-ttl")]
    elif mode == "diag":
        # hand-movement diagnostics (hand wraps, idle age of evicted live objects)
        BIN = os.path.join(ROOT, "bin", "ttlsim")
        traces, sizes, outname = TRACES, [0.25, 0.5, 1.0], "diagnostics.jsonl"
        pols = [p for p in MAIN_POLICIES if p[0] in ("lru", "lru-proactive", "sieve", "sieve-m1", "sieve-proactive", "sieve-ttl", "sieve-ttl-adaptive")]
    else:
        traces, sizes, pols, outname = SENS_TRACES, SENS_SIZES, SENS_POLICIES, "sensitivity.jsonl"
    out = os.path.join(ROOT, "results", outname)
    done = set()
    if os.path.exists(out):
        for line in open(out):
            d = json.loads(line)
            done.add((d["trace"], d["name"], round(d["size_frac"], 4)))
    st = trace_stats()
    jobs = []
    for c in traces:
        tr = os.path.join("traces", "bin", f"cluster{c}.bin")
        for s in sizes:
            for label, args in pols:
                if (tr, label, round(s, 4)) in done:
                    continue
                # demand fill (every read miss inserts), as in libCacheSim and the SIEVE paper;
                # keys never written before get the trace's median TTL
                jobs.append([BIN, "--trace", tr, "--peak-live", str(st[c][0]), "--size-frac", str(s), "--name", label,
                             "--fill-on-miss", "--default-ttl", str(st[c][1])] + args)
    print(f"{len(jobs)} runs to do -> {out}", flush=True)

    def run(cmd):
        r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
        if r.returncode != 0:
            return None, " ".join(cmd) + "\n" + r.stderr
        return r.stdout.strip(), None

    n = 0
    with ThreadPoolExecutor(max_workers=int(os.environ.get("JOBS", "8"))) as ex, open(out, "a") as f:
        for res, err in ex.map(run, jobs):
            n += 1
            if err:
                print("FAILED:", err, flush=True)
                continue
            f.write(res + "\n"); f.flush()
            if n % 25 == 0:
                print(f"{n}/{len(jobs)}", flush=True)
    print("finished", flush=True)


if __name__ == "__main__":
    main()
