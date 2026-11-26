#!/usr/bin/env python3
"""Runs the quickstart experiments on the traces built by scripts/quickstart.sh and prints a table.
Same benchmark driver and algorithm parameters as the full runs (scripts/run_bench.py)."""
import json, os, subprocess
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BENCH = os.environ.get("BENCH_BIN", os.path.join(ROOT, "NSDI24-SIEVE", "libCacheSim", "_build", "bin", "bench"))
OUT = os.path.join(ROOT, "results", "quickstart.jsonl")
stats = {json.loads(l)["out"]: json.loads(l) for l in open(os.path.join(ROOT, "traces", "quick", "stats.jsonl"))}

SINGLE = [  # label, algo, params, extra env
    ("LRU", "lru", "-", {}),
    ("SIEVE", "sieve", "-", {}),
    ("Expiry handling (SIEVE-TTL)", "sieveTTL", "reap=1,refresh=1,ghost=0.25", {}),
]
MIX = [
    ("SIEVE (one shared cache)", "sieve", "-"),
    ("Expiry handling only", "sieveTTL", "reap=1,refresh=1,ghost=0.25"),
    ("Per-tenant hands only", "sieve-mt", "K=2,mode=utility,floor=0.5"),
    ("Both (utility mode)", "sieve-mt", "K=2,mode=utility,floor=0.5,ttl=1"),
    ("Both (fair mode)", "sieve-mt", "K=2,mode=fair,ttl=1"),
    ("Private slices (reference)", "sieve-mt", "K=2,mode=static,ttl=1"),
]


def run(job):
    trace, algo, cap, params, label, env, tag = job
    r = subprocess.run([BENCH, trace, algo, str(cap), params, "-", "0.2", label], cwd=ROOT,
                       capture_output=True, text=True, env={**os.environ, **env})
    if r.returncode:
        raise SystemExit(f"{label} failed:\n{r.stderr[-800:]}")
    d = json.loads(r.stdout[r.stdout.rindex('{"name"'):]); d.update(tag); return d


jobs = []
for c in (26, 50):
    tr = f"traces/quick/c{c}.ttl.bin"; live = stats[tr]["peak_live_bytes"]
    for frac in (0.1, 0.5):
        for label, algo, params, env in SINGLE:
            jobs.append((tr, algo, int(frac * live), params, label, env, {"label": label, "test": f"cluster {c}", "size_frac": frac}))
tr = "traces/quick/26+50.bin"; live = stats[tr]["peak_live_bytes"]
for label, algo, params in MIX:
    jobs.append((tr, algo, int(0.1 * live), params, label, {}, {"label": label, "test": "mix 26+50", "size_frac": 0.1}))

with ThreadPoolExecutor(max_workers=int(os.environ.get("JOBS", "4"))) as ex:
    res = list(ex.map(run, jobs))
with open(OUT, "w") as f:
    for d in res: f.write(json.dumps(d) + "\n")

print("\nSingle cache with expiring data: miss ratio (lower is better)")
print(f"  {'':30s} {'c26 @10%':>9s} {'c26 @50%':>9s} {'c50 @10%':>9s} {'c50 @50%':>9s}")
for label, *_ in SINGLE:
    row = [next(d["miss_ratio"] for d in res if d["label"] == label and d["test"] == t and d["size_frac"] == s)
           for t in ("cluster 26", "cluster 50") for s in (0.1, 0.5)]
    print(f"  {label:30s} " + " ".join(f"{x:9.3f}" for x in row))

mix = [d for d in res if d["test"] == "mix 26+50"]
ref = next(d for d in mix if d["label"].startswith("Private"))
refm = {t["tenant"]: t["miss_ratio"] for t in ref["per_tenant"]}
print("\nShared cache, clusters 26 + 50 at 10% of peak live data")
print(f"  {'':30s} {'overall':>8s} {'c26':>7s} {'c50':>7s} {'worst harm (pp)':>16s}")
for d in mix:
    pt = {t["tenant"]: t["miss_ratio"] for t in d["per_tenant"]}
    harm = max(100 * (pt[t] - refm[t]) for t in pt)
    print(f"  {d['label']:30s} {d['miss_ratio']:8.3f} {pt[0]:7.3f} {pt[1]:7.3f} {harm:16.1f}")
print(f"\nwrote {os.path.relpath(OUT, ROOT)}")
