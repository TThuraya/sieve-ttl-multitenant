#!/usr/bin/env python3
"""Common benchmark inside the authors' libCacheSim: our contributions vs the SIEVE paper's
baselines vs SIEVE extensions from the literature. Resumable; appends JSON lines.

  python3 scripts/run_bench.py ttl   # contribution 1: 8 single-tenant TTL traces -> results/bench_ttl.jsonl
  python3 scripts/run_bench.py mt    # contribution 2: multi-tenant mixes          -> results/bench_mt.jsonl
  python3 scripts/run_bench.py mtttl # contribution 3: multi-tenant mixes with TTLs -> results/bench_mtttl.jsonl
"""
import json, os, subprocess, sys
from concurrent.futures import ThreadPoolExecutor, as_completed

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# libCacheSim with our patch, built by setup.sh (override with BENCH_BIN=...)
BENCH = os.environ.get("BENCH_BIN", os.path.join(ROOT, "NSDI24-SIEVE", "libCacheSim", "_build", "bin", "bench"))

# (label, libCacheSim algo, eviction params, admission, group, extra env)
ALGOS = [
    # original SIEVE paper's baselines (all available in libCacheSim)
    ("FIFO", "fifo", "-", "-", "paper-baseline", {}),
    ("LRU", "lru", "-", "-", "paper-baseline", {}),
    ("CLOCK", "clock", "-", "-", "paper-baseline", {}),
    ("ARC", "arc", "-", "-", "paper-baseline", {}),
    # LIRS excluded: libCacheSim's LIRS takes >11 min per 8M requests on these traces
    ("TwoQ", "twoq", "-", "-", "paper-baseline", {}),
    ("TinyLFU", "wtinyLFU", "-", "-", "paper-baseline", {}),
    ("LHD", "lhd", "-", "-", "paper-baseline", {"BENCH_ENFORCE_TTL": "1"}),
    ("CACHEUS", "cacheus", "-", "-", "paper-baseline", {}),
    ("LeCaR", "lecar", "-", "-", "paper-baseline", {}),
    ("Hyperbolic", "hyperbolic", "-", "-", "paper-baseline", {}),
    ("B-LRU", "lru", "-", "bloomfilter", "paper-baseline", {}),
    ("S3-FIFO", "s3fifo", "-", "-", "paper-baseline", {}),
    ("SIEVE", "sieve", "-", "-", "sieve", {}),
    # SIEVE extensions from the 74-paper survey (see SieveVariants.c for provenance)
    ("SIEVE-k (Brooker)", "sieve-k", "k=2", "-", "competitor", {}),
    ("GhostSIEVE (Stanford)", "ghost-sieve", "-", "-", "competitor", {}),
    ("Length-aware SIEVE (Tanvir&Kesidis)", "len-sieve", "mode=dual", "-", "competitor", {}),
    ("Randomized SIEVE (approx.)", "rand-sieve", "K=15", "-", "competitor", {}),
    ("SR-SIEVE (reconstr.)", "sr-sieve", "-", "-", "competitor", {}),
    ("ARC-SIEVE (SIEVE paper)", "arc-sieve", "-", "-", "competitor", {}),
    ("TwoQ-SIEVE (SIEVE paper)", "twoq-sieve", "-", "-", "competitor", {}),
    # ours
    ("SIEVE-TTL k=1 (ours)", "sieveTTL", "reap=1", "-", "ours", {}),
    ("SIEVE-TTL k=4 (ours)", "sieveTTL", "reap=4", "-", "ours", {}),
    ("SIEVE-TTL full: M1+M2+M3 (ours)", "sieveTTL", "reap=1,refresh=1", "-", "ours", {}),
    ("SIEVE-TTL M3 only (ours, ablation)", "sieveTTL", "reap=0,m1=0,refresh=1", "-", "ours", {}),
    ("SIEVE-TTL final: M1+M2+M3+M4 (ours)", "sieveTTL", "reap=1,refresh=1,ghost=0.25", "-", "ours", {}),
    # composition: SIEVE-TTL's ghost also remembers ordinarily evicted keys (GhostSIEVE's eviction
    # idea, capacity ~ cache size), showing the TTL mechanisms compose with eviction-side extensions
    ("SIEVE-TTL final + GhostSIEVE (ours, composed)", "sieveTTL", "reap=1,refresh=1,ghost=1,ghost-evict=1", "-", "ours", {}),
]
# algorithms whose libCacheSim TTL path crashes or serves expired objects (expiry audit, see
# docs/BENCHMARK.md); they appear only in the refresh-in-place view
NATIVE_BROKEN = {"ARC", "LeCaR", "TinyLFU", "CACHEUS", "S3-FIFO", "ARC-SIEVE (SIEVE paper)"}
CLUSTERS = [4, 6, 7, 16, 26, 29, 42, 50]
TTL_SIZES = [("live", 0.1), ("live", 0.25), ("live", 0.5), ("live", 1.0)]


def load(name):
    p = os.path.join(ROOT, "results", name)
    return [json.loads(l) for l in open(p)] if os.path.exists(p) else []


TIMEOUT = int(os.environ.get("RUN_TIMEOUT", "3600"))


def run(job):
    cmd, env, tag = job
    try:
        r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, env={**os.environ, **env}, timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        return None, f"TIMEOUT>{TIMEOUT}s " + " ".join(cmd)
    if r.returncode: return None, " ".join(cmd) + "\n" + r.stderr[-500:]
    # some algorithms log warnings to stdout (e.g. the Bloom-filter admissioner); the result is
    # the last line that is a JSON object
    try:
        d = json.loads(r.stdout[r.stdout.rindex('{"name"'):].strip())
    except Exception as e:
        return None, f"BAD OUTPUT ({e}) " + " ".join(cmd) + " :: " + r.stdout[-300:]
    d.update(tag); return json.dumps(d), None


def execute(jobs, out):
    # results are written as each run completes (not in submission order), so a slow run cannot
    # hold back finished ones; failures and timeouts go to <out>.failed
    print(f"{len(jobs)} runs -> {out}", flush=True)
    with ThreadPoolExecutor(max_workers=int(os.environ.get("JOBS", "6"))) as ex, open(out, "a") as f, \
            open(out + ".failed", "a") as ff:
        futs = [ex.submit(run, j) for j in jobs]
        for i, fu in enumerate(as_completed(futs), 1):
            try: res, err = fu.result()
            except Exception as e: res, err = None, f"EXCEPTION {e!r}"
            if err: print("FAILED:", err, flush=True); ff.write(err.replace("\n", " | ") + "\n"); ff.flush(); continue
            f.write(res + "\n"); f.flush()
            if i % 50 == 0: print(f"{i}/{len(jobs)}", flush=True)
    print("finished", flush=True)


def main():
    mode = sys.argv[1]
    if mode == "ttl":
        stats = {json.loads(l)["out"]: json.loads(l) for l in open(os.path.join(ROOT, "results", "bench_trace_stats.jsonl"))}
        out = os.path.join(ROOT, "results", "bench_ttl.jsonl")
        done = {(r["trace"], r["label"], r["view"], r["size_kind"], r["size_frac"]) for r in load("bench_ttl.jsonl")}
        jobs = []
        for c in CLUSTERS:
            tr = f"traces/bench/c{c}.ttl.bin"; st = stats[tr]
            for kind, frac in TTL_SIZES:
                cap = int(frac * (st["peak_live_bytes"] if kind == "live" else st["footprint_bytes"]))
                for label, algo, params, adm, group, env in ALGOS:
                    views = ["native"] if group == "ours" else (["refresh"] if label in NATIVE_BROKEN else ["native", "refresh"])
                    for view in views:
                        if (tr, label, view, kind, frac) in done: continue
                        e = dict(env)
                        if view == "refresh": e = {"BENCH_TTL_REFRESH": "1"}
                        jobs.append(([BENCH, tr, algo, str(cap), params, adm, "0.2", label], e,
                                     {"label": label, "group": group, "view": view, "cluster": c, "size_kind": kind, "size_frac": frac}))
        execute(jobs, out)
    elif mode == "mt":
        # contribution 2: every algorithm as one shared cache over a merged multi-tenant trace,
        # plus ours (tenant-aware) and the private-partition reference (SieveMT static)
        stats = {json.loads(l)["out"]: json.loads(l) for l in open(os.path.join(ROOT, "results", "bench_mt_trace_stats.jsonl"))}
        out = os.path.join(ROOT, "results", "bench_mt.jsonl")
        done = {(r["trace"], r["label"], r["size_frac"]) for r in load("bench_mt.jsonl")}
        # SIEVE-TTL == SIEVE when TTLs are ignored; Randomized SIEVE (approx.) dropped here: ~15x slower
        algos = [a for a in ALGOS if a[4] != "ours" and not a[0].startswith("Randomized")]
        jobs = []
        for tr, st in sorted(stats.items()):
            K = st["tenants"]
            ours = [("Partitioned SIEVE (reference)", "sieve-mt", f"K={K},mode=static", "-", "reference", {}),
                    ("SIEVE + tenant guard g=0.5 (ours, v1)", "sieve-guard", f"g=0.5,K={K}", "-", "ours", {}),
                    ("SIEVE-MT fair (ours)", "sieve-mt", f"K={K},mode=fair", "-", "ours", {}),
                    ("SIEVE-MT utility f=0.5 (ours)", "sieve-mt", f"K={K},mode=utility,floor=0.5", "-", "ours", {}),
                    ("SIEVE-MT utility f=0.75 (ours, sensitivity)", "sieve-mt", f"K={K},mode=utility,floor=0.75", "-", "ours", {})]
            for frac in (0.01, 0.1):
                cap = int(frac * st["footprint_bytes"])
                for label, algo, params, adm, group, env in algos + ours:
                    if (tr, label, frac) in done: continue
                    jobs.append(([BENCH, tr, algo, str(cap), params, adm, "0.2", label], env,
                                 {"label": label, "group": group, "mix": os.path.basename(tr)[:-4], "tenants": K, "size_frac": frac}))
        execute(jobs, out)
    elif mode == "mtttl":
        # contribution 3: multi-tenant mixes that keep each tenant's TTLs. Every baseline as one shared
        # cache (native lazy expiry where its TTL path passed the audit, else the uniform
        # refresh-in-place view), contributions 1 and 2 alone, their composition, and the
        # private-partition references
        c3 = os.environ.get("BENCH_BIN", os.path.join(ROOT, "NSDI24-SIEVE", "libCacheSim", "_build", "bin", "bench"))
        stats = {json.loads(l)["out"]: json.loads(l) for l in open(os.path.join(ROOT, "results", "bench_mtttl_trace_stats.jsonl"))}
        out = os.path.join(ROOT, "results", "bench_mtttl.jsonl")
        done = {(r["trace"], r["label"], r["size_frac"]) for r in load("bench_mtttl.jsonl")}
        # reduced competitor set (a 16 GB laptop cannot run all 26 policies x 58 points in reasonable
        # time): the SIEVE paper's strongest baselines in contributions 1-2 (LHD, S3-FIFO, TinyLFU),
        # LRU and SIEVE, and the two strongest SIEVE extensions (GhostSIEVE, SR-SIEVE); the full sets
        # are in the contribution 1 and 2 benchmarks. MTTTL_ALL=1 restores every algorithm.
        keep = {"LRU", "LHD", "S3-FIFO", "TinyLFU", "SIEVE", "GhostSIEVE (Stanford)", "SR-SIEVE (reconstr.)"}
        base = [a for a in ALGOS if a[4] != "ours" and not a[0].startswith("Randomized")
                and (os.environ.get("MTTTL_ALL") or a[0] in keep)]
        jobs = []
        for tr, st in sorted(stats.items()):
            K = st["tenants"]; mt = f"K={K}"
            ours = [
                ("SIEVE-TTL final (C1 alone)", "sieveTTL", "reap=1,refresh=1,ghost=0.25", "-", "c1", {}),
                ("SIEVE-MT fair (C2 alone)", "sieve-mt", f"{mt},mode=fair", "-", "c2", {}),
                ("SIEVE-MT utility f=0.5 (C2 alone)", "sieve-mt", f"{mt},mode=utility,floor=0.5", "-", "c2", {}),
                ("Private SIEVE (reference)", "sieve-mt", f"{mt},mode=static", "-", "reference", {}),
                ("Private SIEVE-TTL (reference)", "sieve-mt", f"{mt},mode=static,ttl=1", "-", "reference", {}),
                ("SIEVE-MT-TTL fair (C3, ours)", "sieve-mt", f"{mt},mode=fair,ttl=1", "-", "ours", {}),
                ("SIEVE-MT-TTL utility f=0.5 (C3, ours)", "sieve-mt", f"{mt},mode=utility,floor=0.5,ttl=1", "-", "ours", {}),
                ("SIEVE-MT-TTL utility f=0.75 (C3, ours)", "sieve-mt", f"{mt},mode=utility,floor=0.75,ttl=1", "-", "ours", {}),
            ]
            for frac in (0.1, 0.25):
                cap = int(frac * st["peak_live_bytes"])
                for label, algo, params, adm, group, env in base + ours:
                    if (tr, label, frac) in done: continue
                    view = "native"
                    e = dict(env)
                    if label in NATIVE_BROKEN: view, e = "refresh", {"BENCH_TTL_REFRESH": "1"}
                    jobs.append(([c3, tr, algo, str(cap), params, adm, "0.2", label], e,
                                 {"label": label, "group": group, "view": view, "mix": os.path.basename(tr)[:-4], "tenants": K,
                                  "size_kind": "live", "size_frac": frac}))
        execute(jobs, out)
    else:
        raise SystemExit("mode: ttl | mt | mtttl")


if __name__ == "__main__":
    main()
