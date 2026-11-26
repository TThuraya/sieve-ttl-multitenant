#!/usr/bin/env python3
"""Summarize contribution 3 runs (multi-tenant mixes with TTLs).
harm = max over tenants of (tenant miss ratio in the shared cache - its miss ratio in its own private
partition of cap/K bytes running SIEVE-TTL), in percentage points; also vs private plain SIEVE.
  python3 scripts/analyze_c3.py [results/c3_probe.jsonl] [--csv results/tables/c3_...csv]
"""
import collections, json, os, statistics as st, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
args = [a for a in sys.argv[1:] if not a.startswith("--")]
src = args[0] if args else os.path.join(ROOT, "results", "c3_probe.jsonl")
csv = sys.argv[sys.argv.index("--csv") + 1] if "--csv" in sys.argv else None
rows = [json.loads(l) for l in open(src)]
REF, REF0 = "Private SIEVE-TTL (reference)", "Private SIEVE (reference)"
by = {(r["mix"], r["size_frac"], r["label"]): r for r in rows}
points = sorted({(r["mix"], r["size_frac"]) for r in rows})
labels = list(dict.fromkeys(r["label"] for r in rows))


def harm(r, ref):
    if ref is None: return None
    return 100 * max(t["miss_ratio"] - u["miss_ratio"] for t, u in zip(r["per_tenant"], ref["per_tenant"]))


agg = collections.defaultdict(lambda: collections.defaultdict(list))
detail = []
for m, f in points:
    ref, ref0 = by.get((m, f, REF)), by.get((m, f, REF0))
    for lab in labels:
        r = by.get((m, f, lab))
        if not r: continue
        h, h0 = harm(r, ref), harm(r, ref0)
        a = agg[lab]; a["miss"].append(r["miss_ratio"]); a["pts"].append((m, f))
        if h is not None: a["harm"].append(h)
        if h0 is not None: a["harm0"].append(h0)
        if r["illegal_hits"]: a["illegal"].append(r["illegal_hits"])
        detail.append((m, f, lab, r["miss_ratio"], h, h0, [t["miss_ratio"] for t in r["per_tenant"]], r["seconds"]))

n_pts = len(points)
print(f"{n_pts} points: {points}\n")
print(f"{'policy':45s} {'n':>3s} {'miss':>7s} {'harm':>6s} {'maxH':>6s} {'harm0':>6s} {'maxH0':>6s}")
for lab in labels:
    a = agg[lab]
    if not a["miss"]: continue
    mh = lambda k, fn: f"{fn(a[k]):6.2f}" if a[k] else "   -  "
    print(f"{lab:45s} {len(a['miss']):3d} {st.mean(a['miss']):7.4f} {mh('harm', st.mean)} {mh('harm', max)} {mh('harm0', st.mean)} {mh('harm0', max)}"
          + (f"  ILLEGAL {sum(a['illegal'])}" if a["illegal"] else ""))


def h2h(x, y):
    """x vs y on common points: mean relative miss reduction, wins/losses (0.1% tie band)"""
    common = [p for p in points if (p[0], p[1], x) in by and (p[0], p[1], y) in by]
    if not common: return None
    red = [(by[(*p, y)]["miss_ratio"] - by[(*p, x)]["miss_ratio"]) / by[(*p, y)]["miss_ratio"] for p in common]
    w = sum(r > 0.001 for r in red); l = sum(r < -0.001 for r in red)
    return len(common), 100 * st.mean(red), w, l


best = [l for l in labels if l.startswith("C3")]
print("\nhead-to-head (miss ratio): row vs column, mean relative reduction %, wins/losses")
for x in best:
    for y in ["SIEVE", "SIEVE-TTL final (C1 alone)", "SIEVE-MT utility (C2 alone)", "SIEVE-MT fair (C2 alone)", "LRU", "LHD"]:
        r = h2h(x, y)
        if r: print(f"  {x:40s} vs {y:30s} n={r[0]:2d} {r[1]:+6.1f}%  {r[2]}/{r[3]}")
print("\nper point:")
for m, f, lab, miss, h, h0, pt, s in detail:
    print(f"  {m:8s} {f:<5} {lab:45s} {miss:.4f} harm {h if h is None else round(h,2)!s:>6} tenants {[round(x,4) for x in pt]} {s:.0f}s")
if csv:
    os.makedirs(os.path.dirname(csv), exist_ok=True)
    with open(csv, "w") as fo:
        fo.write("mix,size_frac,policy,miss_ratio,harm_vs_private_sievettl_pp,harm_vs_private_sieve_pp,per_tenant_miss\n")
        for m, f, lab, miss, h, h0, pt, s in detail:
            fo.write(f"{m},{f},\"{lab}\",{miss:.6f},{'' if h is None else f'{h:.3f}'},{'' if h0 is None else f'{h0:.3f}'},\"{' '.join(f'{x:.6f}' for x in pt)}\"\n")
