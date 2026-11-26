# Common benchmark: our contributions vs the SIEVE paper's baselines vs SIEVE extensions

Everything here runs **inside the authors' libCacheSim** (`NSDI24-SIEVE/libCacheSim`, TTL build).
A small driver, `libCacheSim/bin/bench/main.c`, replays a trace through any libCacheSim
algorithm by name and reports overall and per-tenant miss ratios.

- Runner: `scripts/run_bench.py ttl|mt`
- Raw results: `results/bench_ttl.jsonl`, `results/bench_mt.jsonl`

## Competitors

### Original SIEVE paper's baselines (libCacheSim implementations)

FIFO, LRU, CLOCK, ARC, TwoQ, TinyLFU (W-TinyLFU), LHD, CACHEUS, LeCaR, Hyperbolic, B-LRU (LRU +
Bloom-filter admission), and S3-FIFO (the sister algorithm).

**LIRS is excluded**: libCacheSim's LIRS took more than 11 minutes per 8M requests on these traces,
whether or not TTL removals happen. That would be hours per run.

### SIEVE extensions from the 74-paper survey (`cache/eviction/SieveVariants.c`, `fifo/ARC_SIEVE.c`, `fifo/TwoQ_SIEVE.c`)

| competitor | source | fidelity |
|---|---|---|
| SIEVE-k (k=2) | Brooker blog, 2023 | exact (counter instead of bit, hand decrements) |
| GhostSIEVE | Stanford CS244C project, Algorithm 1 | exact |
| Length-aware SIEVE (Dual-Threshold) | Tanvir & Kesidis, arXiv 2610.21035 | exact equations; running mean over distinct objects |
| ARC-SIEVE, TwoQ-SIEVE | SIEVE paper §6 (turn-key primitive) | libCacheSim's LP_ARC / LP_TwoQ with SIEVE replacing CLOCK |
| SR-SIEVE | Zheng & Yang, SR-Gadgets, arXiv 2609.30468 | **reconstruction**: ProbBypass + RecencyGuard; the under-specified "stable freq-0 set" path omitted |
| Randomized SIEVE | Wang, Desnoyers, Van Houdt, SIGMETRICS'26 | **approximation from the abstract** (paper inaccessible): 4-bit counters, random-sampling eviction |
| Mobius | Dong et al., SIGMETRICS'25 | **not included**: a lock-free throughput design that keeps SIEVE's hit ratio; paper inaccessible |
| dSIEVE (GoCache) | ICDE'26 | **not included**: paper not found |
| BitSIEVE | Stanford CS244C | **not included**: a data-structure speedup (<1% hit-rate change) |

### Ours

- `sieveTTL`: contribution 1. Rows in the TTL benchmark:
  - M1+M2 with k = 1 and k = 4;
  - M1+M2+M3;
  - M3 only (ablation);
  - **final: M1+M2+M3+M4** (`reap=1,refresh=1,ghost=0.25`);
  - **composed with GhostSIEVE's eviction ghost** (`ghost=1,ghost-evict=1`).

  M4 is explained in `docs/C1_M4_REVISION.md`.
- `sieve-guard` and `sieve-mt`: contribution 2. Rows in the multi-tenant benchmark:
  - guard v1 (g = 0.5);
  - SIEVE-MT `fair`;
  - SIEVE-MT `utility` with floors f = 0.5 and 0.75;
  - private partitions (`mode=static`) as the harm reference.

## Traces (`src/make_bench_trace.cpp`)

- **Reads only.** Writes are used only to learn each key's TTL and size, so the look-aside
  fill-write double-count found in contribution 2's probe 3 cannot occur.
- **TTL.** Each read carries the TTL of the key's most recent write, or the trace's median TTL if
  the key has not been written. With demand fill, a miss inserts the object with that TTL.
- **Object size** comes from a pre-pass over the window: the last non-zero key+value size seen for
  that key. Without this, reads before a key's first write record a 0-byte value. That made peak
  live bytes exceed the footprint, a check that caught the problem.
- **Single-tenant TTL traces:** `traces/bench/c{4,6,7,16,26,29,42,50}.ttl.bin` (12-74M reads each).
- **Multi-tenant traces:** `traces/bench_mt/<mix>.bin` (28 pairs plus the all-8 mix, TTLs ignored,
  tenant in the top byte of the id).

## TTL correctness audit (important)

The driver independently tracks every cached copy's expiry and counts **illegal hits**: hits on a
copy that should already have expired. A tiny hand-made trace also checks basic expiry. On the
8M-request check trace:

| algorithm | native TTL path |
|---|---|
| FIFO, LRU, CLOCK, TwoQ, Hyperbolic, SIEVE, all SIEVE competitors except ARC-SIEVE, SIEVE-TTL | correct (0 illegal hits) |
| LHD | ignores TTLs; correct with driver-enforced removal (`BENCH_ENFORCE_TTL`) |
| ARC | crashes (duplicate hashtable insert after a TTL removal) |
| LeCaR | crashes |
| TwoQ, TwoQ-SIEVE | correct on 31 of 32 points; crash on cluster 4 at 1× (the same duplicate hashtable insert after a TTL removal as ARC), so that point appears only in view B |
| LIRS | pathologically slow |
| CACHEUS | crashed in `CR_LFU_remove` (NULL dereference; **fixed**, bug fix #5); then serves expired objects: 1,841,289 illegal hits, so its native miss ratio of 0.093 is invalid |
| TinyLFU | serves expired objects: 1,283,831 illegal hits (native 0.196, invalid) |
| S3-FIFO | serves expired objects: 494,301 illegal hits (native 0.278, invalid) |
| ARC-SIEVE | serves expired objects: 102,227 illegal hits |

**TinyLFU sizing bug (bug fix #6).** TinyLFU's frequency sketch was sized with
`entries = main-cache size` in **bytes**, not objects. The library's own CBF error message notes
that it "should be divided by average object size". With byte-sized caches of 50–200 MB this
allocated up to INT_MAX counters (8.6 GB) per process, and the first full benchmark run stalled
for 18 hours in memory compression. We size the sketch, and its decay period (32 × entries), by the
expected number of cached objects instead: cache bytes / mean object size. The driver measures the
mean size over the first 4M requests and passes it in `LCS_AVG_OBJ_SIZE`; leaving it unset keeps
the original behaviour.

This is a fix to the sketch's size, not to the algorithm: on cluster 4 at 200 MB (3.5M requests)
the miss ratio is 0.2533 before and 0.2532 after, and the run time drops from 167 s to 1.5 s.

The runner (`scripts/run_bench.py`) now writes each result as soon as its run completes, enforces
a per-run timeout (`RUN_TIMEOUT`, default 3600 s), and logs failures to `<out>.failed`. A single
slow run can no longer hold back finished results. It takes the last JSON line of a run's output,
because the Bloom-filter admissioner used by B-LRU logs a warning to stdout, and it catches
per-run errors so that one bad run cannot end the loop.

Hence two views.

### View A, native lazy expiry (memcached default)

An expired copy is deleted when requested, and the refetched object is reinserted as new. Only
algorithms whose TTL path is correct appear in this view.

### View B, uniform refresh in place (`BENCH_TTL_REFRESH`)

The algorithm sees TTL 0 and never removes anything. The driver tracks expiry and counts a request
for an expired copy as a miss, while the copy stays where it is (refreshed in place). Every
baseline and competitor runs in this view, so it is the apples-to-apples comparison.

Our SIEVE-TTL always runs natively. Its M3 mechanism *is* refresh in place, so it belongs in both
views.

## Discovery that changed contribution 1: SIEVE needs refresh in place (M3)

On the check trace, the two views give very different results for SIEVE and almost none for LRU:

| | view A (lazy delete) | view B (refresh in place) |
|---|---|---|
| SIEVE | 0.3530 | 0.3230 (-8.5%) |
| LRU | 0.3279 | 0.3229 (-1.5%) |

Lazy delete reinserts a just-requested, popular object at the head as a new, unvisited object, so
SIEVE throws away exactly the popularity evidence it depends on. LRU puts a reinserted object at
the head anyway. Hence **M3** in SieveTTL: a request that finds an expired copy is still a miss,
but the copy is refreshed in place (new expiry and size) and marked visited.

On the check trace (16 MiB):

| variant | miss ratio |
|---|---|
| SIEVE (lazy) | 0.3530 |
| M1+M2 | 0.3373 |
| M3 only | 0.3287 |
| M1+M3 | 0.3255 |
| M2+M3 | 0.3238 |
| **M1+M2+M3** | **0.3237** |

## Quantitative comparison outputs (`scripts/compare_plots.py`)

Every number behind every comparison figure is exported as CSV for the final report:

| file | content |
|---|---|
| `results/tables/ttl_all_runs.csv` | every TTL run: trace, size, algorithm, view, miss ratio, illegal hits, refreshes, seconds, validity |
| `results/tables/ttl_miss_ratio_wide.csv` | one row per (trace, size), one column per algorithm and view |
| `results/tables/ttl_ours_vs_each.csv` | SIEVE-TTL full against each competitor: mean miss ratios, absolute and relative reduction (mean, median, worst, best), wins / ties / losses |
| `results/tables/mt_all_runs.csv` | every multi-tenant run: overall miss, worst-tenant harm, per-tenant miss ratios |
| `results/tables/mt_summary.csv` | per algorithm: mean overall miss, mean / median / max worst-tenant harm |
| `results/tables/mt_{utility,fair}_vs_each.csv` | SIEVE-MT against each shared algorithm: efficiency and fairness deltas, wins / losses |

Figures:

| figure | content |
|---|---|
| `figures/cmp_ttl_curves.png` | miss ratio vs cache size per trace: SIEVE, LRU, the best of all other algorithms, ours |
| `figures/cmp_ttl_reduction.png` | distribution of our relative reduction over all points, per competitor and view |
| `figures/cmp_ttl_heatmap.png` | competitor × trace: our mean relative reduction |
| `figures/cmp_mt_harm_<size>.png` | per mix: worst-tenant harm of SIEVE, LRU, the fairest shared competitor, and ours |
| `figures/bench_ttl_ranking.png`, `figures/bench_mt_pareto.png` | overall ranking; efficiency vs fairness (from `scripts/analyze_bench.py`) |
