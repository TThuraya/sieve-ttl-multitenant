#!/usr/bin/env python3
"""Contribution 2 analysis: noisy-neighbour effects in shared SIEVE vs LRU, and the tenant guard.
Writes results/mt_summary.md (and figures when the guard results exist)."""
import json, os, sys
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load(name):
    p = os.path.join(ROOT, "results", name)
    return [json.loads(l) for l in open(p)] if os.path.exists(p) else []


def key(r):
    mix, cfg = r["name"].split("|")
    return mix, cfg, round(r["cap_frac"], 4)


def cl(t): return int(t["trace"].split("cluster")[1].split(".")[0])


rows = load("mt_char.jsonl") + load("mt_guard.jsonl")
R = {key(r): r for r in rows}
mixes = sorted({k[0] for k in R}, key=lambda m: (m.count("+"), [int(x) for x in m.split("+")]))
sizes = sorted({k[2] for k in R})


def per_tenant(mix, cfg, s):
    r = R.get((mix, cfg, s))
    return None if r is None else {cl(t): t for t in r["per_tenant"]}


def harm(mix, cfg, base, s):
    """per-tenant miss-ratio increase of cfg vs base (both runs on the same mix and size)"""
    a, b = per_tenant(mix, cfg, s), per_tenant(mix, base, s)
    if a is None or b is None: return None
    return {c: a[c]["miss_ratio"] - b[c]["miss_ratio"] for c in a}


out = []
P = out.append
P("# Contribution 2 results: noisy neighbours in shared SIEVE vs LRU (auto-generated)\n")
P("Sharing harm of tenant t = miss ratio when sharing - miss ratio with a private C/K partition "
  "(same policy). Positive = hurt by its neighbours. Cache = fraction of the mix's merged footprint.\n")

for s in sizes:
    P(f"## Cache = {s:g} x merged footprint\n")
    P("| mix | LRU overall shared / part. | SIEVE overall shared / part. | LRU worst harm (tenant) | SIEVE worst harm (tenant) |")
    P("|---|---|---|---|---|")
    agg = defaultdict(list)
    for m in mixes:
        need = [(m, c, s) for c in ("lru-shared", "lru-partitioned", "sieve-shared", "sieve-partitioned")]
        if not all(k in R for k in need): continue
        hl = harm(m, "lru-shared", "lru-partitioned", s); hs = harm(m, "sieve-shared", "sieve-partitioned", s)
        wl = max(hl.items(), key=lambda x: x[1]); ws = max(hs.items(), key=lambda x: x[1])
        o = {c: R[(m, c, s)]["miss_ratio"] for c in ("lru-shared", "lru-partitioned", "sieve-shared", "sieve-partitioned")}
        P(f"| {m} | {o['lru-shared']:.4f} / {o['lru-partitioned']:.4f} | {o['sieve-shared']:.4f} / {o['sieve-partitioned']:.4f} | "
          f"{wl[1]*100:+.2f} pts ({wl[0]}) | {ws[1]*100:+.2f} pts ({ws[0]}) |")
        if m.count("+") == 1:
            agg["lru_worst"].append(wl[1]); agg["sieve_worst"].append(ws[1])
            agg["sieve_more"].append(ws[1] > wl[1] + 1e-4); agg["lru_more"].append(wl[1] > ws[1] + 1e-4)
            agg["lru_gain"].append(o["lru-partitioned"] - o["lru-shared"]); agg["sieve_gain"].append(o["sieve-partitioned"] - o["sieve-shared"])
            agg["sieve_vs_lru_shared"].append(o["sieve-shared"] - o["lru-shared"])
            for c, v in hs.items(): agg["sieve_all_harm"].append(v)
            for c, v in hl.items(): agg["lru_all_harm"].append(v)
    if agg["lru_worst"]:
        n = len(agg["lru_worst"])
        mean = lambda xs: sum(xs) / len(xs)
        P("")
        P(f"**Pairs ({n}):**\n")
        P(f"- mean worst-tenant harm: LRU {mean(agg['lru_worst'])*100:+.2f} pts, SIEVE {mean(agg['sieve_worst'])*100:+.2f} pts")
        P(f"- SIEVE's worst tenant is hurt more than LRU's in {sum(agg['sieve_more'])}/{n} pairs, less in {sum(agg['lru_more'])}/{n}")
        P(f"- tenants harmed by more than 1 point: LRU {sum(v > 0.01 for v in agg['lru_all_harm'])}/{2*n}, SIEVE {sum(v > 0.01 for v in agg['sieve_all_harm'])}/{2*n}")
        P(f"- efficiency gain from sharing (partitioned - shared overall miss ratio): LRU {mean(agg['lru_gain'])*100:+.2f} pts, SIEVE {mean(agg['sieve_gain'])*100:+.2f} pts")
        P(f"- shared SIEVE vs shared LRU overall: {mean(agg['sieve_vs_lru_shared'])*100:+.2f} pts (negative = SIEVE better)\n")

# per-tenant view: who is the victim, who is the aggressor (pairs only)
P("## Per-tenant sharing harm across all pairs (mean over the 7 partners)\n")
P("| tenant | size | LRU mean harm | SIEVE mean harm | SIEVE mean cache share when shared | its partitioned share |")
P("|---|---|---|---|---|---|")
for s in sizes:
    acc = defaultdict(lambda: defaultdict(list))
    for m in mixes:
        if m.count("+") != 1: continue
        hl = harm(m, "lru-shared", "lru-partitioned", s); hs = harm(m, "sieve-shared", "sieve-partitioned", s)
        if hl is None or hs is None: continue
        pt = per_tenant(m, "sieve-shared", s)
        for c in hl: acc[c]["l"].append(hl[c]); acc[c]["s"].append(hs[c]); acc[c]["sh"].append(pt[c]["mean_share"])
    for c in sorted(acc):
        a = acc[c]
        P(f"| {c} | {s:g} | {sum(a['l'])/len(a['l'])*100:+.2f} | {sum(a['s'])/len(a['s'])*100:+.2f} | {sum(a['sh'])/len(a['sh']):.2f} | 0.50 |")
P("")

open(os.path.join(ROOT, "results", "mt_summary.md"), "w").write("\n".join(out))
print("wrote results/mt_summary.md")
