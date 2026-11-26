#!/usr/bin/env python3
"""Contribution 4, step 1: does moving SIEVE-TTL's reaper to the miss path (so a hit never touches
the queue) keep contribution 1's miss ratios? 8 TTL traces x 4 sizes, inside libCacheSim.
  python3 scripts/probe_c4.py   -> results/c4_missreap.jsonl
"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import run_bench as rb
ROOT = rb.ROOT
BENCH = os.environ.get("BENCH_BIN", os.path.join(ROOT, "NSDI24-SIEVE", "libCacheSim", "_build", "bin", "bench"))
V = [("SIEVE-TTL final, reaper per request (C1)", "reap=1,refresh=1,ghost=0.25")] + \
    [(f"SIEVE-TTL final, reaper on miss k={k} (C4)", f"reap={k},refresh=1,ghost=0.25,reap-on=miss") for k in (1, 2, 4, 8)] + \
    [("SIEVE-TTL final, no reaper (M1+M3+M4)", "reap=0,refresh=1,ghost=0.25")]
out = os.path.join(ROOT, "results", "c4_missreap.jsonl")
stats = {json.loads(l)["out"]: json.loads(l) for l in open(os.path.join(ROOT, "results", "bench_trace_stats.jsonl"))}
done = {(r["trace"], r["label"], r["size_frac"]) for r in map(json.loads, open(out))} if os.path.exists(out) else set()
jobs = []
for c in rb.CLUSTERS:
    tr = f"traces/bench/c{c}.ttl.bin"; st = stats[tr]
    for kind, frac in rb.TTL_SIZES:
        cap = int(frac * st["peak_live_bytes"])
        for label, params in V:
            if (tr, label, frac) in done: continue
            jobs.append(([BENCH, tr, "sieveTTL", str(cap), params, "-", "0.2", label], {},
                         {"label": label, "cluster": c, "size_kind": kind, "size_frac": frac}))
rb.execute(jobs, out)
