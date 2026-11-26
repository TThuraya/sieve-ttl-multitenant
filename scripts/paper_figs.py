#!/usr/bin/env python3
"""Figures (PDF) and numbers for the LaTeX report in paper/.
   .venv/bin/python scripts/paper_figs.py
Reads results/*.jsonl and results/tables/*.csv; writes paper/figures/*.pdf and paper/generated/*.tex
(small macro/table files the report \\input{}s, so every number in the text comes from the data)."""
import collections, csv, json, os, statistics as st
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIG = os.path.join(ROOT, "paper", "figures"); os.makedirs(FIG, exist_ok=True)
GEN = os.path.join(ROOT, "paper", "generated"); os.makedirs(GEN, exist_ok=True)
R = lambda *p: os.path.join(ROOT, "results", *p)

# palette (validated reference categorical order); "others" recede in gray
BLUE, ORANGE, AQUA, YELLOW, MAGENTA, GREEN, VIOLET, RED = "#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6", "#e34948"
GRAY, INK, INK2 = "#a8a6a0", "#0b0b0b", "#52514e"
plt.rcParams.update({
    "font.size": 8.5, "axes.titlesize": 9, "axes.labelsize": 8.5, "legend.fontsize": 7.5,
    "xtick.labelsize": 7.5, "ytick.labelsize": 7.5, "axes.spines.top": False, "axes.spines.right": False,
    "axes.edgecolor": INK2, "axes.labelcolor": INK, "xtick.color": INK2, "ytick.color": INK2,
    "axes.grid": True, "grid.color": "#e6e5e1", "grid.linewidth": 0.6, "axes.axisbelow": True,
    "lines.linewidth": 1.8, "lines.markersize": 4.5, "legend.frameon": False, "pdf.fonttype": 42,
    "font.family": "sans-serif",
})


def save(fig, name):
    fig.tight_layout()
    fig.savefig(os.path.join(FIG, name), bbox_inches="tight")
    plt.close(fig)
    print("wrote", name)


def jl(path):
    return [json.loads(l) for l in open(path) if l.strip()]


TRACES = [4, 6, 7, 16, 26, 29, 42, 50]

# ---------------------------------------------------------------- C1: simulator (ttlsim)
main = jl(R("main.jsonl"))
for r in main: r["cluster"] = int(r["trace"].split("cluster")[1].split(".")[0])
M = {(r["cluster"], r["size_frac"], r["name"]): r for r in main}
SIZES = sorted({r["size_frac"] for r in main})

# Fig: TTL penalty per trace at 0.5x and 1x (lazy - exact index)
fig, axes = plt.subplots(1, 2, figsize=(6.6, 2.3), sharey=True)
for ax, s in zip(axes, [0.5, 1.0]):
    x = np.arange(len(TRACES)); w = 0.38
    pl = [100 * (M[(c, s, "lru")]["miss_ratio"] - M[(c, s, "lru-proactive")]["miss_ratio"]) for c in TRACES]
    ps = [100 * (M[(c, s, "sieve")]["miss_ratio"] - M[(c, s, "sieve-proactive")]["miss_ratio"]) for c in TRACES]
    ax.bar(x - w / 2 - 0.01, pl, w, color=GRAY, label="LRU")
    ax.bar(x + w / 2 + 0.01, ps, w, color=ORANGE, label="SIEVE")
    ax.set_xticks(x, [f"c{c}" for c in TRACES]); ax.set_title(f"cache = {s:g}× peak live bytes")
    ax.set_ylim(-1.2, 4.2); ax.axhline(0, color=INK2, lw=0.6)
    for xi, v in zip(x, ps):
        if v > 4: ax.text(xi + w / 2 + 0.05, 3.55, f"{v:.0f} pp\n(clipped)", ha="right", va="top", fontsize=6.3, color=INK)
axes[0].set_ylabel("TTL penalty (pp)\nlazy − exact expiry index"); axes[0].legend(loc="upper left")
for ax in axes:
    for b in ax.patches:
        if b.get_height() > 4.2: b.set_height(4.2)
save(fig, "c1_ttl_penalty.pdf")

# Fig: expired memory vs cache size (mean over traces)
fig, ax = plt.subplots(figsize=(3.3, 2.4))
series = [("sieve", "SIEVE (lazy)", ORANGE, "o"), ("lru", "LRU (lazy)", GRAY, "s"), ("sieve-m1", "SIEVE + M1", AQUA, "^"),
          ("sieve-periodic-60s", "periodic scan 60 s", YELLOW, "v"), ("sieve-ttl", "SIEVE-TTL (M1+M2)", BLUE, "D")]
for n, lab, col, mk in series:
    ax.plot(SIZES, [100 * st.mean(M[(c, s, n)]["mean_expired_frac"] for c in TRACES) for s in SIZES], color=col, marker=mk, label=lab)
ax.set_xscale("log"); ax.set_xticks(SIZES, [f"{s:g}" for s in SIZES]); ax.minorticks_off()
ax.set_xlabel("cache size / peak live bytes"); ax.set_ylabel("capacity held by expired objects (%)")
ax.legend(loc="upper left", fontsize=6.8)
save(fig, "c1_expired_memory.pdf")

# Fig: cluster 50 leak
fig, ax = plt.subplots(figsize=(3.3, 2.4))
for n, lab, col, mk, ls in [("sieve", "SIEVE (lazy)", ORANGE, "o", "-"), ("lru", "LRU (lazy)", GRAY, "s", "-"),
                            ("sieve-proactive", "SIEVE + exact index", INK2, "", ":"), ("sieve-ttl", "SIEVE-TTL", BLUE, "D", "-")]:
    ax.plot(SIZES, [M[(50, s, n)]["miss_ratio"] for s in SIZES], color=col, marker=mk or None, ls=ls, label=lab)
ax.set_xscale("log"); ax.set_xticks(SIZES, [f"{s:g}" for s in SIZES]); ax.minorticks_off()
ax.set_xlabel("cache size / peak live bytes"); ax.set_ylabel("miss ratio (cluster 50)"); ax.set_ylim(0.3, 1.0)
ax.legend(loc="lower left")
save(fig, "c1_leak_c50.pdf")

# ---------------------------------------------------------------- C1: common benchmark (libCacheSim)
ttl = list(csv.DictReader(open(R("tables", "ttl_all_runs.csv"))))
T = collections.defaultdict(dict)
for r in ttl:
    if r["valid"] == "1": T[(r["algorithm"], r["view"])][(int(r["cluster"]), float(r["size_frac_of_peak_live"]))] = float(r["miss_ratio"])
BROKEN = {"ARC", "LeCaR", "TinyLFU", "CACHEUS", "S3-FIFO", "ARC-SIEVE (SIEVE paper)", "TwoQ", "TwoQ-SIEVE (SIEVE paper)"}
FINAL, COMPOSED = "SIEVE-TTL final: M1+M2+M3+M4 (ours)", "SIEVE-TTL final + GhostSIEVE (ours, composed)"
algos = sorted({a for a, v in T})
row = {}
for a in algos:
    if a.startswith("SIEVE-TTL") and a not in (FINAL, COMPOSED): continue
    if a == "Randomized SIEVE (approx.)": continue
    view = "refresh" if a in BROKEN else "native"
    if len(T[(a, view)]) == 32: row[a] = (view, T[(a, view)])
row["SIEVE + refresh in place (view B)"] = ("refresh", T[("SIEVE", "refresh")])
pts32 = sorted(T[(FINAL, "native")])
fig, ax = plt.subplots(figsize=(6.6, 3.6))
items = sorted(row.items(), key=lambda kv: st.mean(kv[1][1].values()))
y = np.arange(len(items))
cols = [BLUE if "ours" in a else ORANGE if a in ("SIEVE", "SIEVE + refresh in place (view B)") else GRAY for a, _ in items]
vals = [st.mean(v[1].values()) for _, v in items]
ax.barh(y, vals, color=cols, height=0.7)
ax.set_yticks(y, [a + (" †" if v[0] == "refresh" and a in BROKEN else "") for a, v in items], fontsize=7)
for yi, v in zip(y, vals): ax.text(v + 0.002, yi, f"{v:.3f}", va="center", fontsize=6.5, color=INK2)
ax.invert_yaxis(); ax.set_xlim(0.22, 0.40); ax.set_xlabel("mean miss ratio over 32 points (8 traces × 4 sizes)")
ax.grid(axis="y", visible=False)
save(fig, "c1_bench_ranking.pdf")

# small multiples: miss ratio vs size per trace
fig, axes = plt.subplots(2, 4, figsize=(6.8, 3.4))
SZ = [0.1, 0.25, 0.5, 1.0]
lines = [("SIEVE", "native", "SIEVE", ORANGE, "o", "-"), ("LRU", "native", "LRU", GRAY, "s", "-"),
         ("LHD", "native", "LHD", INK2, "", ":"), (FINAL, "native", "SIEVE-TTL", BLUE, "D", "-"),
         (COMPOSED, "native", "SIEVE-TTL + GhostSIEVE", AQUA, "^", "--")]
for ax, c in zip(axes.flat, TRACES):
    for a, v, lab, col, mk, ls in lines:
        ax.plot(SZ, [T[(a, v)][(c, s)] for s in SZ], color=col, marker=mk or None, ls=ls, label=lab, lw=1.4, ms=3.5)
    ax.set_xscale("log"); ax.set_xticks(SZ, ["0.1", ".25", "0.5", "1"]); ax.minorticks_off(); ax.set_title(f"cluster {c}", fontsize=8)
for ax in axes[:, 0]: ax.set_ylabel("miss ratio")
for ax in axes[1]: ax.set_xlabel("size / peak live")
h, l = axes[0, 0].get_legend_handles_labels()
fig.legend(h, l, loc="upper center", ncol=5, bbox_to_anchor=(0.5, 1.04))
fig.tight_layout(rect=(0, 0, 1, 0.95)); fig.savefig(os.path.join(FIG, "c1_bench_curves.pdf"), bbox_inches="tight"); plt.close(fig)
print("wrote c1_bench_curves.pdf")

# ablation
abl = [("SIEVE", "native", "SIEVE (lazy)"), ("SIEVE-TTL k=1 (ours)", "native", "M1+M2"), ("SIEVE-TTL k=4 (ours)", "native", "M1+M2, k=4"),
       ("SIEVE-TTL M3 only (ours, ablation)", "native", "M3 only"), ("SIEVE-TTL full: M1+M2+M3 (ours)", "native", "M1+M2+M3"),
       (FINAL, "native", "M1+M2+M3+M4 (final)"), (COMPOSED, "native", "final + GhostSIEVE")]
fig, ax = plt.subplots(figsize=(3.3, 2.4))
v = [st.mean(T[(a, w)].values()) for a, w, _ in abl]
ax.bar(range(len(abl)), v, color=[ORANGE] + [BLUE] * 6, width=0.7)
for i, x in enumerate(v): ax.text(i, x + 0.002, f"{x:.3f}", ha="center", fontsize=6.3, color=INK2)
ax.set_xticks(range(len(abl)), [l for *_, l in abl], rotation=35, ha="right", fontsize=6.8); ax.set_ylim(0.25, 0.36)
ax.set_ylabel("mean miss ratio (32 points)"); ax.grid(axis="x", visible=False)
save(fig, "c1_ablation.pdf")

# reduction vs SIEVE by size
red_by = {s: [100 * (T[("SIEVE", "native")][(c, s)] - T[(FINAL, "native")][(c, s)]) / T[("SIEVE", "native")][(c, s)] for c in TRACES] for s in SZ}

# ---------------------------------------------------------------- C2: multi-tenant (no TTL)
mts = list(csv.DictReader(open(R("tables", "mt_summary.csv"))))
mta = list(csv.DictReader(open(R("tables", "mt_all_runs.csv"))))


def pareto(ax, rows, ours_key, label_set, xkey, ykey, namekey, off={}, part=lambda n: False):
    for r in rows:
        n = r[namekey]; x, y = float(r[xkey]), float(r[ykey])
        col = BLUE if ours_key(n) else AQUA if part(n) else ORANGE if n == "SIEVE" else INK2 if n.startswith(("Private", "Partitioned")) else GRAY
        ax.scatter(x, y, s=34 if col == BLUE else 22, color=col, edgecolor="white", linewidth=0.8, zorder=3,
                   marker="D" if col == BLUE else "s" if col == INK2 else "o")
        if n in label_set:
            dx, dy, ha = off.get(n, (4, 3, "left"))
            ax.annotate(label_set[n], (x, y), xytext=(dx, dy), textcoords="offset points", fontsize=6.6, color=INK, ha=ha)


lab2 = {"SIEVE-MT utility f=0.5 (ours)": "SIEVE-MT utility", "SIEVE-MT utility f=0.75 (ours, sensitivity)": "utility f=0.75",
        "SIEVE-MT fair (ours)": "SIEVE-MT fair", "SIEVE": "SIEVE", "LRU": "LRU", "LHD": "LHD", "TinyLFU": "TinyLFU",
        "S3-FIFO": "S3-FIFO", "GhostSIEVE (Stanford)": "GhostSIEVE", "Partitioned SIEVE (reference)": "private partitions",
        "SIEVE + tenant guard g=0.5 (ours, v1)": "guard v1", "FIFO": "FIFO", "B-LRU": "B-LRU"}
fig, ax = plt.subplots(figsize=(3.4, 2.7))
off2 = {"TinyLFU": (-4, 4, "right"), "S3-FIFO": (0, -11, "center"), "GhostSIEVE (Stanford)": (8, -2, "left"),
        "SIEVE-MT fair (ours)": (-4, 5, "right"), "Partitioned SIEVE (reference)": (4, 5, "left"), "SIEVE + tenant guard g=0.5 (ours, v1)": (5, -8, "left")}
lab2.pop("FIFO"); lab2.pop("B-LRU")
pareto(ax, mts, lambda n: "(ours" in n, lab2, "mean_overall_miss", "mean_worst_harm_pp", "algorithm", off2)
ax.set_xlabel("mean overall miss ratio (58 points)"); ax.set_ylabel("mean worst-tenant harm (pp)")
save(fig, "c2_pareto.pdf")


def ecdf(ax, vals, **kw):
    v = np.sort(vals); ax.step(np.concatenate([[v[0]], v]), np.concatenate([[0], np.arange(1, len(v) + 1) / len(v)]), where="post", **kw)


H2 = collections.defaultdict(list)
for r in mta: H2[r["algorithm"]].append(float(r["worst_tenant_harm_pct_points"]))
fig, ax = plt.subplots(figsize=(3.3, 2.4))
for a, lab, col, ls in [("SIEVE", "SIEVE", ORANGE, "-"), ("LRU", "LRU", GRAY, "-"), ("LHD", "LHD", INK2, ":"),
                        ("SIEVE-MT utility f=0.5 (ours)", "SIEVE-MT utility", BLUE, "-"),
                        ("SIEVE-MT utility f=0.75 (ours, sensitivity)", "utility f=0.75", AQUA, "--"), ("SIEVE-MT fair (ours)", "SIEVE-MT fair", VIOLET, "-")]:
    ecdf(ax, H2[a], color=col, ls=ls, label=lab, lw=1.5)
ax.set_xscale("symlog", linthresh=1); ax.set_xticks([0, 1, 3, 10, 30], ["0", "1", "3", "10", "30"])
ax.set_xlabel("worst-tenant harm (pp)"); ax.set_ylabel("fraction of the 58 points"); ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.25), ncol=3, fontsize=6.6)
save(fig, "c2_harm_cdf.pdf")

# ---------------------------------------------------------------- C3: multi-tenant with TTLs
c3 = jl(R("bench_mtttl.jsonl"))
B = {(r["mix"], r["size_frac"], r["label"]): r for r in c3}
REF = "Private SIEVE-TTL (reference)"
P3 = sorted({(r["mix"], r["size_frac"]) for r in c3 if (r["mix"], r["size_frac"], REF) in B})


def harm3(r):
    ref = B[(r["mix"], r["size_frac"], REF)]
    return 100 * max(t["miss_ratio"] - u["miss_ratio"] for t, u in zip(r["per_tenant"], ref["per_tenant"]))


labels3 = [l for l in dict.fromkeys(r["label"] for r in c3) if sum((m, f, l) in B for m, f in P3) == len(P3)]
S3 = {}
for l in labels3:
    rs = [B[(m, f, l)] for m, f in P3]
    hs = [harm3(r) for r in rs]
    S3[l] = dict(miss=st.mean(r["miss_ratio"] for r in rs), harm=st.mean(hs), maxh=max(hs), medh=st.median(hs), hs=hs,
                 illegal=sum(r["illegal_hits"] for r in rs))
C3U, C3U75, C3F = "SIEVE-MT-TTL utility f=0.5 (C3, ours)", "SIEVE-MT-TTL utility f=0.75 (C3, ours)", "SIEVE-MT-TTL fair (C3, ours)"
C1A, C2U, C2F = "SIEVE-TTL final (C1 alone)", "SIEVE-MT utility f=0.5 (C2 alone)", "SIEVE-MT fair (C2 alone)"

# motivation: 26+50 at 0.1
mot = [(REF, "private SIEVE-TTL\npartitions"), ("SIEVE", "shared\nSIEVE"), (C1A, "C1 alone\n(SIEVE-TTL)"),
       (C2U, "C2 alone\n(SIEVE-MT)"), (C3U, "C3\n(SIEVE-MT-TTL)")]
fig, ax = plt.subplots(figsize=(4.6, 2.4))
x = np.arange(len(mot)); w = 0.38
t26 = [B[("26+50", 0.1, l)]["per_tenant"][0]["miss_ratio"] for l, _ in mot]
t50 = [B[("26+50", 0.1, l)]["per_tenant"][1]["miss_ratio"] for l, _ in mot]
ax.bar(x - w / 2 - 0.01, t26, w, color=BLUE, label="cluster 26 (victim)")
ax.bar(x + w / 2 + 0.01, t50, w, color=YELLOW, label="cluster 50 (garbage-heavy)")
for xi, a, b in zip(x, t26, t50):
    ax.text(xi - w / 2, a + 0.015, f"{a:.2f}", ha="center", fontsize=6.5); ax.text(xi + w / 2, b + 0.015, f"{b:.2f}", ha="center", fontsize=6.5)
ax.set_xticks(x, [l for _, l in mot], fontsize=7); ax.set_ylabel("tenant miss ratio"); ax.set_ylim(0, 1.0)
ax.legend(loc="lower center", ncol=2, bbox_to_anchor=(0.5, 1.0)); ax.grid(axis="x", visible=False)
save(fig, "c3_motivation.pdf")
MOT = {l: (a, b, B[("26+50", 0.1, l)]["miss_ratio"]) for (l, _), a, b in zip(mot, t26, t50)}

# pareto
lab3 = {C3U: "C3 utility", C3U75: "C3 utility f=0.75", C3F: "C3 fair", "SIEVE": "SIEVE", "LRU": "LRU", "LHD": "LHD",
        "TinyLFU": "TinyLFU", "S3-FIFO": "S3-FIFO", "GhostSIEVE (Stanford)": "GhostSIEVE", C1A: "C1 alone", C2U: "C2 utility",
        C2F: "C2 fair", REF: "private SIEVE-TTL", "Private SIEVE (reference)": "private SIEVE"}
fig, ax = plt.subplots(figsize=(3.4, 2.7))
off3 = {"TinyLFU": (-4, 4, "right"), "S3-FIFO": (4, 4, "left"), C1A: (0, -11, "center"), C3F: (-5, 5, "right"),
        REF: (5, 5, "left"), "Private SIEVE (reference)": (-4, 5, "right"), C2U: (0, 7, "center"), C2F: (-6, -10, "right"), "LRU": (4, -9, "left")}
pareto(ax, [dict(n=l, x=v["miss"], y=v["harm"]) for l, v in S3.items()], lambda n: "C3" in n, lab3, "x", "y", "n", off3,
       part=lambda n: "C1 alone" in n or "C2 alone" in n)
ax.set_xlabel("mean overall miss ratio (58 points)"); ax.set_ylabel("mean worst-tenant harm (pp)\nvs private SIEVE-TTL")
save(fig, "c3_pareto.pdf")

# head-to-head
comp3 = ["SIEVE", "LRU", "GhostSIEVE (Stanford)", "SR-SIEVE (reconstr.)", "S3-FIFO", "TinyLFU", "LHD", C1A, C2U, C2F, REF]


def h2h(x, y):
    d = [100 * (B[(m, f, y)]["miss_ratio"] - B[(m, f, x)]["miss_ratio"]) / B[(m, f, y)]["miss_ratio"] for m, f in P3]
    return st.mean(d), sum(v > 0.1 for v in d), sum(v < -0.1 for v in d), d


H2H = {(x, y): h2h(x, y) for x in (C3U, C3U75, C3F) for y in comp3}
fig, ax = plt.subplots(figsize=(4.6, 2.9))
nm = {"GhostSIEVE (Stanford)": "GhostSIEVE", "SR-SIEVE (reconstr.)": "SR-SIEVE", C1A: "C1 alone (SIEVE-TTL)",
      C2U: "C2 alone (SIEVE-MT utility)", C2F: "C2 alone (SIEVE-MT fair)", REF: "private SIEVE-TTL partitions"}
y = np.arange(len(comp3))
vals = [H2H[(C3U, c)][0] for c in comp3]
ax.barh(y, vals, color=[BLUE if v > 0 else RED for v in vals], height=0.65)
for yi, c, v in zip(y, comp3, vals):
    m, w_, l_, _ = H2H[(C3U, c)]
    ax.text(max(v, 0) + 0.4, yi, f"{v:+.1f}%  ({w_}/{l_})", va="center", ha="left", fontsize=6.6)
ax.set_yticks(y, [nm.get(c, c) for c in comp3], fontsize=7); ax.invert_yaxis(); ax.axvline(0, color=INK2, lw=0.8)
ax.set_xlim(-14, 25); ax.set_xlabel("C3 utility: mean relative miss-ratio reduction (better/worse points)"); ax.grid(axis="y", visible=False)
save(fig, "c3_head_to_head.pdf")

# harm ECDF
fig, ax = plt.subplots(figsize=(3.3, 2.4))
for a, lab, col, ls in [("SIEVE", "shared SIEVE", ORANGE, "-"), (C1A, "C1 alone", GRAY, "-"), (C2U, "C2 alone (utility)", INK2, ":"),
                        ("LHD", "LHD", YELLOW, "--"), (C3U, "C3 utility", BLUE, "-"), (C3U75, "C3 utility f=0.75", AQUA, "--"), (C3F, "C3 fair", VIOLET, "-")]:
    ecdf(ax, S3[a]["hs"], color=col, ls=ls, label=lab, lw=1.5)
ax.set_xscale("symlog", linthresh=1); ax.set_xticks([0, 1, 3, 10, 30], ["0", "1", "3", "10", "30"]); ax.set_xlim(-1, 60)
ax.set_xlabel("worst-tenant harm vs private SIEVE-TTL (pp)"); ax.set_ylabel("fraction of the 58 points"); ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.25), ncol=3, fontsize=6.4)
save(fig, "c3_harm_cdf.pdf")

# ---------------------------------------------------------------- C4: miss-path reaper
c4 = jl(R("c4_missreap.jsonl"))
Q = {(r["cluster"], r["size_frac"], r["label"]): r["miss_ratio"] for r in c4}
REQ = "SIEVE-TTL final, reaper per request (C1)"
var4 = [("SIEVE-TTL final, reaper on miss k=1 (C4)", "k=1"), ("SIEVE-TTL final, reaper on miss k=2 (C4)", "k=2"),
        ("SIEVE-TTL final, reaper on miss k=4 (C4)", "k=4"), ("SIEVE-TTL final, reaper on miss k=8 (C4)", "k=8"),
        ("SIEVE-TTL final, no reaper (M1+M3+M4)", "no reaper")]
P4 = sorted({(c, s) for c, s, l in Q if l == REQ})
D4 = {l: [100 * (Q[(c, s, l)] - Q[(c, s, REQ)]) / Q[(c, s, REQ)] for c, s in P4] for l, _ in var4}
fig, ax = plt.subplots(figsize=(3.3, 2.4))
rng = np.random.default_rng(1)
for i, (l, lab) in enumerate(var4):
    d = np.array(D4[l]); col = GRAY if lab == "no reaper" else BLUE
    ax.scatter(i + rng.uniform(-0.18, 0.18, len(d)), d, s=10, color=col, alpha=0.75, edgecolor="none", zorder=3)
    ax.plot([i - 0.28, i + 0.28], [d.mean()] * 2, color=INK, lw=1.6, zorder=4)
ax.axhline(0, color=INK2, lw=0.8); ax.set_xticks(range(len(var4)), [lab for _, lab in var4])
ax.set_yscale("symlog", linthresh=2); ax.set_yticks([-10, -2, 0, 2, 10, 25], ["−10", "−2", "0", "2", "10", "25"])
ax.set_xlabel("reaper steps per miss"); ax.set_ylabel("miss-ratio change vs\nper-request reaper (%)"); ax.grid(axis="x", visible=False)
save(fig, "c4_parity.pdf")

fig, ax = plt.subplots(figsize=(3.3, 2.4))
S4 = sorted({s for c, s in P4})
for l, lab, col, mk, ls in [(REQ, "per request (C1)", INK2, "", ":"), (var4[0][0], "on miss, k=1", AQUA, "^", "-"),
                            (var4[2][0], "on miss, k=4 (C4)", BLUE, "D", "-"), (var4[4][0], "no reaper", ORANGE, "o", "-")]:
    ax.plot(S4, [Q[(50, s, l)] for s in S4], color=col, marker=mk or None, ls=ls, label=lab)
ax.set_xscale("log"); ax.set_xticks(S4, [f"{s:g}" for s in S4]); ax.minorticks_off()
ax.set_xlabel("cache size / peak live bytes"); ax.set_ylabel("miss ratio (cluster 50)"); ax.legend(loc="lower left")
save(fig, "c4_c50.pdf")

# throughput (may be partial while the run is going)
tp_path = R("c4_throughput.jsonl")
TP = jl(tp_path) if os.path.exists(tp_path) else []
TPD = {}
for r in TP:
    c = int(r["trace"].split("/c")[-1].split(".")[0])
    pol = r["policy"] + (f"-k{r['reap_k']}" if r["policy"] == "ttl-miss" else "")
    TPD[(c, pol, r["threads"])] = r
tp_traces = [c for c in (6, 16, 42, 4) if any(k[0] == c for k in TPD)]
if tp_traces:
    fig, axes = plt.subplots(1, len(tp_traces), figsize=(1.75 * len(tp_traces) + 0.4, 2.3), sharey=False, squeeze=False)
    for ax, c in zip(axes[0], tp_traces):
        for pol, lab, col, mk, ls in [("lru", "LRU", GRAY, "s", "-"), ("sieve", "SIEVE", ORANGE, "o", "-"),
                                      ("ttl-req", "SIEVE-TTL, reaper per request (C1)", RED, "v", "--"),
                                      ("ttl-miss-k4", "SIEVE-TTL, reaper on miss k=4 (C4)", BLUE, "D", "-")]:
            th = sorted(t for (cc, p, t) in TPD if cc == c and p == pol)
            if th: ax.plot(th, [TPD[(c, pol, t)]["mops"] for t in th], color=col, marker=mk, ls=ls, label=lab, lw=1.5, ms=3.5)
        ax.set_xscale("log", base=2); ax.set_xticks([1, 2, 4, 8], ["1", "2", "4", "8"]); ax.minorticks_off()
        ax.set_title(f"cluster {c}", fontsize=8); ax.set_xlabel("threads"); ax.set_ylim(bottom=0)
    axes[0][0].set_ylabel("throughput (M requests/s)")
    h, l = axes[0][0].get_legend_handles_labels()
    fig.legend(h, l, loc="upper center", ncol=2, bbox_to_anchor=(0.5, 1.12))
    fig.tight_layout(); fig.savefig(os.path.join(FIG, "c4_throughput.pdf"), bbox_inches="tight"); plt.close(fig)
    print("wrote c4_throughput.pdf", len(TP), "runs")

# ---------------------------------------------------------------- numbers for the text
def f3(x): return f"{x:.3f}"
def f4(x): return f"{x:.4f}"
def p1(x): return f"{x:.1f}"
def neg(t): return t.replace("-", "$-$", 1) if t.startswith("-") else t
def pc(x, d=1):
    v = f"{x:+.{d}f}"
    return (f"{0:.{d}f}" if float(v) == 0 else neg(v)) + "\\%"


with open(os.path.join(GEN, "c3_summary_table.tex"), "w") as fo:
    order = sorted(S3, key=lambda l: S3[l]["miss"])
    nice = {**lab3, C3U: "\\textbf{C3 SIEVE-MT-TTL utility $f{=}0.5$ (ours)}", C3U75: "\\textbf{C3 SIEVE-MT-TTL utility $f{=}0.75$ (ours)}",
            C3F: "\\textbf{C3 SIEVE-MT-TTL fair (ours)}", C1A: "C1 alone: shared SIEVE-TTL", C2U: "C2 alone: SIEVE-MT utility $f{=}0.5$",
            C2F: "C2 alone: SIEVE-MT fair", REF: "Private SIEVE-TTL partitions (reference)", "Private SIEVE (reference)": "Private SIEVE partitions",
            "SR-SIEVE (reconstr.)": "SR-SIEVE (reconstr.)"}
    for l in order:
        v = S3[l]; n = nice.get(l, l).replace("&", "\\&")
        fo.write(f"{n} & {f4(v['miss'])} & {v['harm']:.2f} & {v['medh']:.2f} & {v['maxh']:.1f} \\\\\n")

with open(os.path.join(GEN, "c3_h2h_table.tex"), "w") as fo:
    for c in comp3:
        cells = []
        for x in (C3U, C3U75, C3F):
            m, w_, l_, _ = H2H[(x, c)]
            cells.append(f"{pc(m)} & {w_}/{l_}")
        fo.write(f"{nm.get(c, c)} & " + " & ".join(cells) + " \\\\\n")

with open(os.path.join(GEN, "c4_parity_table.tex"), "w") as fo:
    for l, lab in var4:
        d = D4[l]; worst = max(range(len(d)), key=lambda i: d[i])
        fo.write(f"{lab} & {pc(st.mean(d), 2)} & {pc(st.median(d), 2)} & {pc(max(d), 2)} (c{P4[worst][0]}, {P4[worst][1]:g}$\\times$) & {pc(min(d), 2)} \\\\\n")

with open(os.path.join(GEN, "c4_throughput_table.tex"), "w") as fo:
    for c in tp_traces:
        for t in (1, 2, 4, 8):
            g = lambda p: TPD.get((c, p, t))
            if not all(g(p) for p in ("lru", "sieve", "ttl-req", "ttl-miss-k4")): continue
            a, b, d, e = g("lru"), g("sieve"), g("ttl-req"), g("ttl-miss-k4")
            fo.write(f"c{c} & {t} & {a['mops']:.2f} & {b['mops']:.2f} & {d['mops']:.2f} & \\textbf{{{e['mops']:.2f}}} & "
                     f"{e['mops'] / d['mops']:.2f}$\\times$ & {d['qlock_per_req']:.2f} / {e['qlock_per_req']:.2f} & {d['miss_ratio']:.4f} / {e['miss_ratio']:.4f} \\\\\n")

nums = {
    "CthreeUmiss": f4(S3[C3U]["miss"]), "CthreeUharm": f"{S3[C3U]['harm']:.2f}", "CthreeUmaxh": p1(S3[C3U]["maxh"]),
    "CthreeUsevmiss": f4(S3[C3U75]["miss"]), "CthreeUsevharm": f"{S3[C3U75]['harm']:.2f}", "CthreeUsevmaxh": p1(S3[C3U75]["maxh"]),
    "CthreeFmiss": f4(S3[C3F]["miss"]), "CthreeFharm": f"{S3[C3F]['harm']:.2f}", "CthreeFmaxh": f"{S3[C3F]['maxh']:.2f}",
    "ConeAmiss": f4(S3[C1A]["miss"]), "ConeAmaxh": p1(S3[C1A]["maxh"]), "ConeAharm": f"{S3[C1A]['harm']:.2f}",
    "CtwoUmiss": f4(S3[C2U]["miss"]), "CtwoUmaxh": p1(S3[C2U]["maxh"]),
    "SIEVEthreemiss": f4(S3["SIEVE"]["miss"]), "SIEVEthreemaxh": p1(S3["SIEVE"]["maxh"]), "SIEVEthreeharm": f"{S3['SIEVE']['harm']:.2f}",
    "LHDthreemiss": f4(S3["LHD"]["miss"]), "LHDthreemaxh": p1(S3["LHD"]["maxh"]), "LHDthreeharm": f"{S3['LHD']['harm']:.2f}",
    "PrivTTLmiss": f4(S3[REF]["miss"]),
    "CthreeIllegal": str(sum(S3[l]["illegal"] for l in (C3U, C3U75, C3F))),
    "CthreeVsSIEVE": p1(H2H[(C3U, "SIEVE")][0]), "CthreeVsConeA": p1(H2H[(C3U, C1A)][0]), "CthreeVsCtwoU": p1(H2H[(C3U, C2U)][0]),
    "CthreeVsLRU": p1(H2H[(C3U, "LRU")][0]), "CthreeVsLHD": p1(H2H[(C3U, "LHD")][0]),
    "CthreeVsSIEVEwl": "{}/{}".format(*H2H[(C3U, "SIEVE")][1:3]), "CthreeVsCtwoUwl": "{}/{}".format(*H2H[(C3U, C2U)][1:3]),
    "CthreeVsConeAwl": "{}/{}".format(*H2H[(C3U, C1A)][1:3]), "CthreeVsLHDwl": "{}/{}".format(*H2H[(C3U, "LHD")][1:3]),
    "MotPriv": f"{MOT[REF][0]:.3f}", "MotSIEVE": f"{MOT['SIEVE'][0]:.3f}", "MotConeA": f"{MOT[C1A][0]:.3f}",
    "MotCtwo": f"{MOT[C2U][1]:.3f}", "MotCthreeA": f"{MOT[C3U][0]:.3f}", "MotCthreeB": f"{MOT[C3U][1]:.3f}",
    "ConeRedTen": p1(st.mean(red_by[0.1])), "ConeRedQuarter": p1(st.mean(red_by[0.25])), "ConeRedHalf": p1(st.mean(red_by[0.5])), "ConeRedOne": p1(st.mean(red_by[1.0])),
    "CfourKfourMean": f"{st.mean(D4[var4[2][0]]):+.2f}", "CfourKfourWorst": f"{max(D4[var4[2][0]]):+.2f}",
    "CfourNoneWorst": f"{max(D4[var4[4][0]]):+.1f}", "CfourIllegal": str(sum(r["illegal_hits"] for r in c4)),
}
with open(os.path.join(GEN, "numbers.tex"), "w") as fo:
    for k, v in nums.items(): fo.write(f"\\newcommand{{\\{k}}}{{{neg(v)}}}\n")
    fo.write(f"\\newcommand{{\\TPruns}}{{{len(TP)}}}\n")
    four = [c for c in tp_traces if all((c, q, 4) in TPD for q in ("ttl-req", "ttl-miss-k4", "sieve"))]
    sp = [TPD[(c, "ttl-miss-k4", 4)]["mops"] / TPD[(c, "ttl-req", 4)]["mops"] for c in four]
    vs = [100 * TPD[(c, "ttl-miss-k4", 4)]["mops"] / TPD[(c, "sieve", 4)]["mops"] for c in four]
    hi = [c for c in four if c != 4]
    sph = [TPD[(c, "ttl-miss-k4", 4)]["mops"] / TPD[(c, "ttl-req", 4)]["mops"] for c in hi]
    c1max = max(r["mops"] for k, r in TPD.items() if k[1] == "ttl-req")
    c4max = max(r["mops"] for k, r in TPD.items() if k[1] == "ttl-miss-k4")
    for k, v in [("TPspeedHiMin", min(sph)), ("TPspeedHiMax", max(sph)), ("TPspeedMin", min(sp)), ("TPspeedMax", max(sp)),
                 ("TPvsSieveMin", min(vs)), ("TPvsSieveMax", max(vs)), ("TPconeMax", c1max), ("TPcfourMax", c4max)]:
        fo.write(f"\\newcommand{{\\{k}}}{{{v:.{0 if k.startswith('TPvs') else 1}f}}}\n")
print("numbers:", nums)
