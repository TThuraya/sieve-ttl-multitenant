#!/usr/bin/env python3
"""Contribution 2 (multi-tenant SIEVE) experiment runner. Resumable; appends JSON lines.

  python3 scripts/run_mt.py stats   # merged-window footprint for every mix -> results/mt_stats.jsonl
  python3 scripts/run_mt.py char    # characterization: LRU/SIEVE x shared/partitioned -> results/mt_char.jsonl
  python3 scripts/run_mt.py guard   # tenant-guard sweep -> results/mt_guard.jsonl

Replay semantics for every run: TTLs ignored (as in the SIEVE paper), demand fill, and the
client's fill write after a read miss is not counted as reuse (--fill-window 5).
"""
import itertools, json, os, subprocess, sys
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BIN = os.path.join(ROOT, "bin", "mtsim")
CLUSTERS = [4, 6, 7, 16, 26, 29, 42, 50]
MIXES = [tuple(p) for p in itertools.combinations(CLUSTERS, 2)] + [tuple(CLUSTERS)]
SIZES = [0.01, 0.1]  # fraction of the mix's merged footprint
COMMON = ["--ignore-ttl", "--fill-window", "5"]


def mix_name(m): return "+".join(map(str, m))
def tenants_arg(m): return ",".join(f"traces/bin/cluster{c}.bin" for c in m)


def run(cmd):
    r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    return (r.stdout.strip(), None) if r.returncode == 0 else (None, " ".join(cmd) + "\n" + r.stderr)


def execute(jobs, out):
    print(f"{len(jobs)} runs -> {out}", flush=True)
    with ThreadPoolExecutor(max_workers=int(os.environ.get("JOBS", "8"))) as ex, open(out, "a") as f:
        for i, (res, err) in enumerate(ex.map(run, jobs), 1):
            if err: print("FAILED:", err, flush=True); continue
            f.write(res + "\n"); f.flush()
            if i % 20 == 0: print(f"{i}/{len(jobs)}", flush=True)
    print("finished", flush=True)


def load(name):
    p = os.path.join(ROOT, "results", name)
    return [json.loads(l) for l in open(p)] if os.path.exists(p) else []


def main():
    mode = sys.argv[1]
    if mode == "stats":
        out = os.path.join(ROOT, "results", "mt_stats.jsonl")
        done = {r["mix"] for r in load("mt_stats.jsonl")}
        jobs = [[BIN, "--tenants", tenants_arg(m), "--stats"] for m in MIXES if mix_name(m) not in done]
        # tag each stats line with its mix name
        def run_tag(cmd):
            res, err = run(cmd)
            if res: d = json.loads(res); d["mix"] = mix_name([int(t["trace"].split("cluster")[1].split(".")[0]) for t in d["per_tenant"]]); res = json.dumps(d)
            return res, err
        global run_fn
        with ThreadPoolExecutor(max_workers=int(os.environ.get("JOBS", "8"))) as ex, open(out, "a") as f:
            for res, err in ex.map(run_tag, jobs):
                if err: print("FAILED:", err); continue
                f.write(res + "\n"); f.flush()
        print("finished"); return

    fp = {r["mix"]: r["footprint_bytes"] for r in load("mt_stats.jsonl")}
    if mode == "char":
        out_name = "mt_char.jsonl"
        configs = [(f"{p}-{md}", ["--policy", p, "--mode", md]) for p in ("lru", "sieve") for md in ("shared", "partitioned")]
        mixes = MIXES
    elif mode == "guard":
        out_name = "mt_guard.jsonl"
        # (an LRU-guard control was dropped: the naive tail rescan costs ~1,000 skipped objects per
        #  read and minutes per run; a real LRU guard would need per-tenant lists)
        configs = [(f"sieve-guard{g}", ["--policy", "sieve", "--mode", "shared", "--guard", str(g)]) for g in (0.25, 0.5, 0.75, 0.9)]
        mixes = MIXES
    else:
        raise SystemExit("mode must be stats|char|guard")
    out = os.path.join(ROOT, "results", out_name)
    done = {(r["name"], round(r["cap_frac"], 4)) for r in load(out_name)}
    jobs = []
    for m in mixes:
        for s in SIZES:
            for label, args in configs:
                name = f"{mix_name(m)}|{label}"
                if (name, round(s, 4)) in done: continue
                jobs.append([BIN, "--tenants", tenants_arg(m), "--cap-frac", str(s), "--footprint", str(fp[mix_name(m)]),
                             "--name", name] + COMMON + args)
    execute(jobs, out)


if __name__ == "__main__":
    main()
