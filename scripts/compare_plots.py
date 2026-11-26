#!/usr/bin/env python3
"""Quantitative comparison of our contributions against every baseline and competitor.

Reads the common libCacheSim benchmark (results/bench_ttl.jsonl, results/bench_mt.jsonl) and writes
  results/tables/*.csv     every number behind every figure (per point and aggregated), for the report
  figures/cmp_*.png        comparison figures
Works on partial results (whatever has finished). Run with .venv/bin/python.

Conventions
  relative miss reduction of ours vs X = (miss_X - miss_ours) / miss_X   (positive = ours better)
  multi-tenant harm of a tenant = its miss ratio in the shared cache - its miss ratio in a private
  1/K partition running SIEVE (same reference for every algorithm); worst harm = max over tenants
"""
import csv, json, os
from collections import defaultdict
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import LinearSegmentedColormap, TwoSlopeNorm
from matplotlib.lines import Line2D

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIG = os.path.join(ROOT, "figures"); TAB = os.path.join(ROOT, "results", "tables")
os.makedirs(FIG, exist_ok=True); os.makedirs(TAB, exist_ok=True)

# reference palette (dataviz skill): categorical slots in fixed order, recessive ink and grid
SURF, INK, INK2, MUTED, GRID = "#fcfcfb", "#0b0b0b", "#52514e", "#9b9a96", "#e4e3df"
S1, S2, S3, S4 = "#2a78d6", "#eb6834", "#1baf7a", "#eda100"
plt.rcParams.update({"font.size": 8.5, "axes.spines.top": False, "axes.spines.right": False, "axes.grid": True,
                     "grid.color": GRID, "grid.linewidth": 0.6, "figure.facecolor": SURF, "axes.facecolor": SURF,
                     "axes.edgecolor": INK2, "axes.labelcolor": INK2, "xtick.color": INK2, "ytick.color": INK2,
                     "text.color": INK, "savefig.dpi": 170, "lines.linewidth": 2})
DIVERGING = LinearSegmentedColormap.from_list("div", ["#e34948", "#f0efec", "#2a78d6"])  # red = ours worse, blue = ours better


def load(name):
    p = os.path.join(ROOT, "results", name)
    return [json.loads(l) for l in open(p)] if os.path.exists(p) else []


def write_csv(name, header, rows):
    with open(os.path.join(TAB, name), "w", newline="") as f:
        w = csv.writer(f); w.writerow(header); w.writerows(rows)


def short(label):
    return (label.replace(" (ours)", "").replace(" (SIEVE paper)", "").replace(" (Tanvir&Kesidis)", "")
            .replace(" (Stanford)", "").replace(" (Brooker)", "").replace(" (reconstr.)", "*").replace(" (approx.)", "*"))


# ====================================================================== contribution 1 (TTL)
ttl = load("bench_ttl.jsonl")
OURS = os.environ.get("OURS", "SIEVE-TTL final: M1+M2+M3+M4 (ours)")
SFX = os.environ.get("SUFFIX", "")  # e.g. "_composed" when OURS is another variant
if ttl:
    write_csv("ttl_all_runs.csv",
              ["cluster", "size_frac_of_peak_live", "cap_bytes", "algorithm", "group", "view", "miss_ratio",
               "illegal_hits", "refreshed", "driver_expired", "seconds", "valid"],
              [[r["cluster"], r["size_frac"], r["cap_bytes"], r["label"], r["group"], r["view"], r["miss_ratio"],
                r.get("illegal_hits", 0), r.get("refreshed", 0), r.get("driver_expired", 0), r.get("seconds", ""),
                int(not (r["view"] == "native" and r.get("illegal_hits", 0) > 0))]
               for r in sorted(ttl, key=lambda r: (r["cluster"], r["size_frac"], r["group"], r["label"], r["view"]))])
    valid = [r for r in ttl if not (r["view"] == "native" and r.get("illegal_hits", 0) > 0)]
    M = defaultdict(dict); group = {}
    for r in valid:
        M[(r["label"], r["view"])][(r["cluster"], r["size_frac"])] = r["miss_ratio"]; group[r["label"]] = r["group"]
    ours = M.get((OURS, "native"), {})
    clusters = sorted({p[0] for p in ours}); sizes = sorted({p[1] for p in ours})
    others = [k for k in M if group[k[0]] not in ("ours",)]

    def name(k):
        return f"{k[0]} [{'A: lazy' if k[1] == 'native' else 'B: refresh'}]"

    # wide table: one row per point, one column per algorithm/view
    cols = sorted(M, key=lambda k: (k[1], group[k[0]], k[0]))
    write_csv("ttl_miss_ratio_wide.csv", ["cluster", "size_frac"] + [name(k) for k in cols],
              [[c, s] + [M[k].get((c, s), "") for k in cols] for c, s in sorted({p for k in M for p in M[k]})])

    # ours vs each competitor
    rows = []; red = {}
    for k in sorted(others, key=lambda k: (k[1], k[0])):
        common = [p for p in ours if p in M[k]]
        if not common: continue
        rr = np.array([(M[k][p] - ours[p]) / M[k][p] * 100 for p in common])
        ab = np.array([(M[k][p] - ours[p]) * 100 for p in common])
        red[k] = {p: (M[k][p] - ours[p]) / M[k][p] * 100 for p in common}
        rows.append([k[0], group[k[0]], "A: native lazy expiry" if k[1] == "native" else "B: uniform refresh in place",
                     len(common), f"{np.mean([M[k][p] for p in common]):.4f}", f"{np.mean([ours[p] for p in common]):.4f}",
                     f"{np.mean(ab):+.2f}", f"{np.mean(rr):+.2f}", f"{np.median(rr):+.2f}", f"{rr.min():+.2f}", f"{rr.max():+.2f}",
                     int((rr > 0.05).sum()), int((np.abs(rr) <= 0.05).sum()), int((rr < -0.05).sum())])
    write_csv(f"ttl_ours_vs_each{SFX}.csv",
              ["competitor", "group", "view", "points", "competitor_mean_miss", "ours_mean_miss",
               "mean_abs_reduction_pct_points", "mean_rel_reduction_pct", "median_rel_reduction_pct",
               "worst_rel_reduction_pct", "best_rel_reduction_pct", "ours_better", "tie(|d|<=0.05%)", "ours_worse"], rows)

    # ---- figure 1: miss ratio vs cache size, one panel per trace (SIEVE-paper style)
    def best_other(p):
        c = [(M[k][p], k) for k in others if p in M[k]]
        return min(c) if c else (np.nan, None)
    n = len(clusters)
    if n:
        nc = 4; nr = (n + nc - 1) // nc
        fig, axs = plt.subplots(nr, nc, figsize=(10, 2.5 * nr + 0.6), squeeze=False)
        for ax, c in zip(axs.flat, clusters):
            xs = [s for s in sizes if (c, s) in ours]
            for key, col, lab, ls in [(("SIEVE", "native"), S2, "SIEVE (lazy expiry)", "-"),
                                      (("LRU", "native"), S3, "LRU (lazy expiry)", "-")]:
                ax.plot(xs, [M[key].get((c, s), np.nan) for s in xs], color=col, ls=ls, marker="o", ms=4, label=lab)
            ax.plot(xs, [best_other((c, s))[0] for s in xs], color=INK2, ls="--", marker="s", ms=3.5,
                    label=f"best of the {len({k[0] for k in others})} other algorithms (either view)")
            ax.plot(xs, [ours[(c, s)] for s in xs], color=S1, marker="o", ms=4.5, label=short(OURS) + " (ours)")
            ax.set_xscale("log"); ax.set_xticks(xs, [f"{s:g}" for s in xs]); ax.minorticks_off()
            ax.set_title(f"cluster {c}", fontsize=8.5, color=INK, loc="left")
        for ax in list(axs.flat)[n:]: ax.axis("off")
        for ax in axs[:, 0]: ax.set_ylabel("miss ratio")
        for ax in axs[-1, :]: ax.set_xlabel("cache size (x peak live bytes)")
        h, l = axs[0, 0].get_legend_handles_labels()
        fig.legend(h, l, loc="upper center", ncol=4, frameon=False, fontsize=8)
        fig.tight_layout(rect=(0, 0, 1, 0.95)); fig.savefig(os.path.join(FIG, f"cmp_ttl_curves{SFX}.png")); plt.close(fig)

    # ---- figure 2: distribution of the relative reduction over all points, per competitor
    if red:
        keys = sorted(red, key=lambda k: np.median(list(red[k].values())))
        fig, ax = plt.subplots(figsize=(7.4, 0.26 * len(keys) + 1.3))
        for y, k in enumerate(keys):
            v = np.array(list(red[k].values()))
            q1, md, q3 = np.percentile(v, [25, 50, 75])
            ax.plot([v.min(), v.max()], [y, y], color=MUTED, lw=1)
            ax.plot([q1, q3], [y, y], color=S1 if k[1] == "native" else S4, lw=5, solid_capstyle="round")
            ax.plot(md, y, "o", color=SURF, ms=4.5, mec=INK, mew=1)
        ax.axvline(0, color=INK2, lw=1)
        ax.set_yticks(range(len(keys)), [f"{short(k[0])}  {'A' if k[1] == 'native' else 'B'}" for k in keys], fontsize=7.3)
        ax.set_xlabel(f"relative miss-ratio reduction by {short(OURS)} (%)   (right of 0 = ours better)")
        ax.legend(handles=[Line2D([], [], color=S1, lw=5, label="view A: competitor with native lazy expiry (IQR)"),
                           Line2D([], [], color=S4, lw=5, label="view B: competitor given refresh-in-place (IQR)"),
                           Line2D([], [], color=MUTED, lw=1, label="min to max over all trace x size points"),
                           Line2D([], [], marker="o", color=SURF, mec=INK, ls="", label="median")],
                  frameon=False, fontsize=7, loc="lower right")
        fig.tight_layout(); fig.savefig(os.path.join(FIG, f"cmp_ttl_reduction{SFX}.png")); plt.close(fig)

        # ---- figure 3: heatmap competitor x trace (mean over sizes)
        keys = sorted(red, key=lambda k: -np.mean(list(red[k].values())))
        H = np.array([[np.mean([red[k][p] for p in red[k] if p[0] == c]) if any(p[0] == c for p in red[k]) else np.nan
                       for c in clusters] for k in keys])
        lim = max(5, np.nanpercentile(np.abs(H), 95))
        fig, ax = plt.subplots(figsize=(1.0 * len(clusters) + 3.4, 0.25 * len(keys) + 1.2))
        im = ax.imshow(H, cmap=DIVERGING, norm=TwoSlopeNorm(0, -lim, lim), aspect="auto")
        for i in range(H.shape[0]):
            for j in range(H.shape[1]):
                if not np.isnan(H[i, j]):
                    ax.text(j, i, f"{H[i, j]:+.0f}", ha="center", va="center", fontsize=6.3,
                            color=SURF if abs(H[i, j]) > 0.6 * lim else INK)
        ax.set_xticks(range(len(clusters)), [f"c{c}" for c in clusters]); ax.set_yticks(range(len(keys)),
                      [f"{short(k[0])}  {'A' if k[1] == 'native' else 'B'}" for k in keys], fontsize=7)
        ax.grid(False); ax.tick_params(length=0)
        cb = fig.colorbar(im, ax=ax, fraction=0.03, pad=0.02); cb.set_label("% miss reduction by ours (blue = ours better)")
        cb.outline.set_visible(False)
        fig.tight_layout(); fig.savefig(os.path.join(FIG, f"cmp_ttl_heatmap{SFX}.png")); plt.close(fig)

# ====================================================================== contribution 2 (multi-tenant)
mt = load("bench_mt.jsonl")
REF = "Partitioned SIEVE (reference)"
if mt:
    R = {(r["mix"], r["size_frac"], r["label"]): r for r in mt}
    group = {r["label"]: r["group"] for r in mt}
    pts = sorted({(m, s) for (m, s, l) in R if l == REF})
    long_rows, agg = [], defaultdict(list)
    for (m, s) in pts:
        refm = {t["tenant"]: t["miss_ratio"] for t in R[(m, s, REF)]["per_tenant"]}
        for lab in sorted({l for (mm, ss, l) in R if (mm, ss) == (m, s)}):
            r = R[(m, s, lab)]
            ten = [t for t in r["per_tenant"] if t["reads"] > 0]
            harms = [t["miss_ratio"] - refm[t["tenant"]] for t in ten]
            long_rows.append([m, s, lab, group[lab], r["miss_ratio"], max(harms) * 100, sum(h > 0.01 for h in harms)]
                             + [";".join(f"t{t['tenant']}={t['miss_ratio']:.4f}" for t in ten)])
            agg[lab].append((m, s, r["miss_ratio"], max(harms) * 100))
    write_csv("mt_all_runs.csv", ["mix", "size_frac_of_footprint", "algorithm", "group", "overall_miss",
                                  "worst_tenant_harm_pct_points", "tenants_harmed_gt1pt", "per_tenant_miss"], long_rows)
    rows = []
    for lab, v in sorted(agg.items(), key=lambda kv: np.mean([x[2] for x in kv[1]])):
        o = np.array([x[2] for x in v]); w = np.array([x[3] for x in v])
        rows.append([lab, group[lab], len(v), f"{o.mean():.4f}", f"{w.mean():.2f}", f"{np.median(w):.2f}", f"{w.max():.2f}"])
    write_csv("mt_summary.csv", ["algorithm", "group", "points", "mean_overall_miss", "mean_worst_harm_pp",
                                 "median_worst_harm_pp", "max_worst_harm_pp"], rows)
    # ours vs each shared algorithm, point by point
    for ours_lab in ("SIEVE-MT utility f=0.5 (ours)", "SIEVE-MT fair (ours)", "SIEVE-MT utility f=0.75 (ours, sensitivity)"):
        if ours_lab not in agg: continue
        O = {(m, s): (o, w) for m, s, o, w in agg[ours_lab]}
        rows = []
        for lab, v in agg.items():
            if group[lab] in ("ours", "reference"): continue
            c = [(O[(m, s)], (o, w)) for m, s, o, w in v if (m, s) in O]
            if not c: continue
            d_eff = np.array([(x[1][0] - x[0][0]) / x[1][0] * 100 for x in c])
            d_fair = np.array([x[1][1] - x[0][1] for x in c])
            rows.append([lab, group[lab], len(c), f"{np.mean(d_eff):+.2f}", int((d_eff > 0.05).sum()), int((d_eff < -0.05).sum()),
                         f"{np.mean(d_fair):+.2f}", int((d_fair > 0.1).sum()), int((d_fair < -0.1).sum())])
        write_csv(f"mt_{('utility75' if '0.75' in ours_lab else 'utility') if 'utility' in ours_lab else 'fair'}_vs_each.csv",
                  ["competitor", "group", "points", "mean_rel_overall_miss_reduction_pct", "ours_more_efficient", "ours_less_efficient",
                   "mean_worst_harm_reduction_pp", "ours_fairer", "ours_less_fair"], rows)

    # ---- figure 4: per mix worst-tenant harm, shared SIEVE / LRU / best shared other / ours
    for s in sorted({p[1] for p in pts}):
        mixes = [m for (m, ss) in pts if ss == s]
        def wh(lab, m):
            r = R.get((m, s, lab));
            if not r: return np.nan
            refm = {t["tenant"]: t["miss_ratio"] for t in R[(m, s, REF)]["per_tenant"]}
            return max(t["miss_ratio"] - refm[t["tenant"]] for t in r["per_tenant"] if t["reads"] > 0) * 100
        shared = [l for l in agg if group[l] not in ("ours", "reference")]
        order = sorted(mixes, key=lambda m: -wh("SIEVE", m))
        fig, ax = plt.subplots(figsize=(10, 3.4))
        x = np.arange(len(order))
        ax.plot(x, [min(wh(l, m) for l in shared) for m in order], color=INK2, ls="--", marker="s", ms=3.5, lw=1.3,
                label="fairest shared competitor (per mix)")
        for lab, col in [("SIEVE", S2), ("LRU", S3), ("SIEVE-MT fair (ours)", S4), ("SIEVE-MT utility f=0.75 (ours, sensitivity)", "#6250d6"), ("SIEVE-MT utility f=0.5 (ours)", S1)]:
            if lab in agg: ax.plot(x, [wh(lab, m) for m in order], color=col, marker="o", ms=4, lw=1.3, label=short(lab).replace(" (ours, sensitivity)", ""))
        ax.axhline(0, color=INK2, lw=0.8)
        ax.set_xticks(x, [m.replace("mix_", "").replace("_", "+") for m in order], rotation=60, fontsize=7)
        ax.set_ylabel("worst-tenant harm (pp)"); ax.set_title(f"cache = {s:g} x footprint", loc="left", fontsize=8.5)
        ax.legend(frameon=False, fontsize=7.3, ncol=3, loc="upper right")
        fig.tight_layout(); fig.savefig(os.path.join(FIG, f"cmp_mt_harm_{s:g}.png")); plt.close(fig)

print("tables ->", os.path.relpath(TAB, ROOT), sorted(os.listdir(TAB)))
print("figures ->", sorted(f for f in os.listdir(FIG) if f.startswith("cmp_")))
