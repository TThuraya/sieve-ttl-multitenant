#!/usr/bin/env python3
"""Contribution 3 probe: multi-tenant mixes that keep TTLs. Which of C1 alone, C2 alone, and their
combination (plus the T2-T5 mechanisms) handles a shared cache whose tenants' objects expire?
  python3 scripts/probe_c3.py [out.jsonl] [mix ...]   -> results/c3_probe.jsonl
"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import run_bench as rb

ROOT = rb.ROOT
BENCH = os.environ.get("BENCH_BIN", os.path.join(ROOT, "NSDI24-SIEVE", "libCacheSim", "_build", "bin", "bench"))
FINAL = "reap=1,refresh=1,ghost=0.25"


def variants(K):
    mt = f"K={K}"
    return [
        # shared single-queue caches
        ("SIEVE", "sieve", "-", "shared", {}),
        ("SIEVE-TTL final (C1 alone)", "sieveTTL", FINAL, "shared", {}),
        ("LRU", "lru", "-", "shared", {}),
        ("LHD", "lhd", "-", "shared", {"BENCH_ENFORCE_TTL": "1"}),
        # contribution 2 alone (plain SIEVE sub-caches, lazy expiry)
        ("SIEVE-MT fair (C2 alone)", "sieve-mt", f"{mt},mode=fair", "c2", {}),
        ("SIEVE-MT utility (C2 alone)", "sieve-mt", f"{mt},mode=utility,floor=0.5", "c2", {}),
        # private-partition references
        ("Private SIEVE (reference)", "sieve-mt", f"{mt},mode=static", "reference", {}),
        ("Private SIEVE-TTL (reference)", "sieve-mt", f"{mt},mode=static,ttl=1", "reference", {}),
        # contribution 3 ladder
        ("C3 fair: T1 compose", "sieve-mt", f"{mt},mode=fair,ttl=1", "c3", {}),
        ("C3 utility: T1 compose", "sieve-mt", f"{mt},mode=utility,floor=0.5,ttl=1", "c3", {}),
        ("C3 utility: T1+T2 directed reaper", "sieve-mt", f"{mt},mode=utility,floor=0.5,ttl=1,reap=dir", "c3", {}),
        ("C3 utility: T1+T2+T3 scavenge", "sieve-mt", f"{mt},mode=utility,floor=0.5,ttl=1,reap=dir,scavenge=8", "c3", {}),
        ("C3 utility: T1-T4 fresh ghost", "sieve-mt", f"{mt},mode=utility,floor=0.5,ttl=1,reap=dir,scavenge=8,vghost=1", "c3", {}),
        ("C3 utility: T1-T5 live shares", "sieve-mt", f"{mt},mode=utility,floor=0.5,ttl=1,reap=dir,scavenge=8,vghost=1,live=1", "c3", {}),
        ("C3 fair: T1-T3+T5", "sieve-mt", f"{mt},mode=fair,ttl=1,reap=dir,scavenge=8,live=1", "c3", {}),
        # floor sensitivity of the plain composition (C2's fairness knob, now under TTLs)
        ("C3 utility f=0.65: T1 compose", "sieve-mt", f"{mt},mode=utility,floor=0.65,ttl=1", "c3", {}),
        ("C3 utility f=0.75: T1 compose", "sieve-mt", f"{mt},mode=utility,floor=0.75,ttl=1", "c3", {}),
        ("C3 utility: T1 compose, no M4 in sub-caches", "sieve-mt", f"{mt},mode=utility,floor=0.5,ttl=1,eghost=0", "c3", {}),
    ]


def main():
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "results", "c3_probe.jsonl")
    mixes = sys.argv[2:]
    stats = {json.loads(l)["out"]: json.loads(l) for l in open(os.path.join(ROOT, "results", "bench_mtttl_trace_stats.jsonl"))}
    done = set()
    if os.path.exists(out):
        done = {(r["trace"], r["label"], r["size_frac"]) for r in map(json.loads, open(out))}
    jobs = []
    for tr, st in sorted(stats.items()):
        mix = os.path.basename(tr)[:-4]
        if mixes and mix not in mixes: continue
        K = st["tenants"]
        for frac in (0.1, 0.25):
            cap = int(frac * st["peak_live_bytes"])
            for label, algo, params, group, env in variants(K):
                if (tr, label, frac) in done: continue
                jobs.append(([BENCH, tr, algo, str(cap), params, "-", "0.2", label], env,
                             {"label": label, "group": group, "mix": mix, "tenants": K, "size_frac": frac, "size_kind": "live"}))
    rb.execute(jobs, out)


if __name__ == "__main__":
    main()
