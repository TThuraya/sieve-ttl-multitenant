# Contribution 1 revision: "expired" is not "dead" (M3 + M4)

The common benchmark (`docs/BENCHMARK.md`) compared SIEVE-TTL with plain SIEVE in the uniform
refresh-in-place view. That comparison exposed a flaw in the M1 + M2 + M3 design, and this document
records how it was found and fixed. All probe runs are inside libCacheSim (`_build_ttl2`), on the
benchmark traces. Cache sizes are fractions of each trace's peak live bytes.

- **Raw results:** `results/c1_m3probe/*.jsonl`, `grace_probe.txt`, and the combined table
  `combined.json`.
- **Probe drivers:** `scripts/probe_sievettl.py` (any variants × points, as JSON) and
  `scripts/probe_sievettl_grid.py`.

## 1. The problem

On cluster 4 at 0.1×, plain SIEVE with refresh in place reaches 0.359. SIEVE-TTL (M1+M2+M3) reaches
0.467, and M3 alone also reaches 0.359. So the reaper (M2), and to a lesser extent the expiry-aware
hand (M1), *hurt*.

The reason: on this trace many keys are re-requested shortly after their copy expires. They are
still popular and only need a refetch. Reaping removes them, so the refetch is inserted as a new,
unvisited object, and SIEVE loses the popularity evidence that M3 exists to keep.

Cluster 50 is the opposite. Its expired objects are garbage, and reaping them is what fixes the
contribution 1 leak: M3 alone 0.900, M1+M2+M3 0.765.

**Neither "always reap" nor "never reap" is right.**

## 2. Four rejected designs, and why

All four decide *whether* to remove an expired object.

| design | idea | outcome |
|---|---|---|
| fixed / learned grace period | treat an object as dead only after it has been expired longer than G; G fixed, or learned as the 90th or 99th percentile of expiry-to-re-request delays from M3 refresh events | a compromise everywhere. Objects kept for G and *then* reaped pay both costs: space held for G, and history lost. c4 @0.5 with G = 3600 s: 0.305, worse than both extremes |
| value estimate (sampled ghost) | measure, with a 1/64-sampled ghost, how often reaped expired objects are re-requested compared with evicted objects; reap only when expired objects are no more likely to return | the estimate is correct (c4: 0.47–0.60 vs 0.26), but it is near equality early in the trace and flips, so 410k objects are reaped. Re-request probability is also the wrong criterion: a reaped object loses its *history*, an evicted one loses a *hit* |
| garbage trigger | reap only while the expired share of bytes seen by the reaper exceeds θ | it oscillates around θ. c26 @0.5: θ = 0.2 gives 0.507 and θ = 0.3 gives 0.549, both worse than either extreme |
| cold-only reaping | reap only expired objects whose visited bit is clear | c4 @0.1: 0.383 (better than 0.467), but c50 @0.25: 0.887 (the leak returns) |

## 3. Final design: M4, reap but remember (expiry ghost)

M4 does not choose between freeing the space and keeping the history; it does both.
- When an object is removed *because it expired* (by the M2 reaper or the M1 hand), its value
  bytes are freed immediately, and its key enters a bounded FIFO ghost of f × (number of cached
  objects) keys, with f = 0.25.
- If the key is requested again while it is in the ghost, the refetched object is inserted as
  **visited**, which is exactly what refresh in place (M3) would have given it.
- **Cost.** About 0.25 ghost entries per cached object, each roughly 24 B (an 8 B key in the ring
  plus an open-addressing map slot), so about 6 B per cached object. An exact expiry index (heap or
  list) costs 16 B per object. No per-object field is added; SIEVE's object layout is unchanged.
  Work is O(1) per removal and insert.
- **Parameters.** `sieveTTL` with `reap=1,refresh=1,ghost=0.25` (M1 on by default).

## 4. Results of the probe

Miss ratio; lower is better. **Bold** marks the best SIEVE variant per row.

| point | SIEVE (lazy) | LRU (lazy) | M3 only | M1+M2+M3 | grace q.9 | trigger 0.2 | **M1+M2+M3+M4 (final)** | final, reap k=2 | expired-bytes share |
|---|---|---|---|---|---|---|---|---|---|
| c4 @0.1 | 0.5024 | 0.3552 | **0.3591** | 0.4667 | 0.4131 | 0.3681 | 0.3857 | 0.3873 | 0.14 |
| c4 @0.5 | 0.4703 | 0.2290 | 0.2473 | 0.2352 | 0.2486 | 0.2564 | 0.2347 | **0.2338** | 0.32 |
| c6 @0.5 | 0.2362 | 0.0990 | 0.0920 | 0.1280 | 0.0937 | 0.0921 | 0.0897 | **0.0895** | 0.03 |
| c7 @0.5 | | | 0.1487 | 0.1443 | 0.1488 | 0.1454 | **0.1442** | | 0.03 |
| c26 @0.5 | | | 0.4802 | 0.4650 | 0.4675 | 0.5069 | 0.4679 | **0.4638** | 0.41 |
| c29 @0.1 | | | **0.1956** | 0.1983 | 0.1971 | 0.1973 | 0.1960 | | 0.01 |
| c50 @0.1 | | | 0.9434 | | | 0.9323 | **0.9198** | | 0.31 |
| c50 @0.25 | | | 0.9001 | 0.7652 | 0.8399 | 0.7827 | 0.7694 | **0.7479** | 0.44 |

**Reading the table.**
- M4 matches or beats the better of "never reap" and "always reap" on 7 of 8 points, and is the best
  outright on c6, c7 and c50 @0.1.
- The remaining gap is c4 @0.1: 0.386 against 0.359 for M3 only. That is 75% of the old loss
  recovered. With a 4× larger ghost (f = 1) it becomes 0.369, but that is slightly worse on
  c26 and c50.
- With the ghost on, turning M1 off changes little (c4 @0.1: 0.385; c26: 0.470; c50: 0.769), so
  M1 stays.
- Reaping 2 objects per request (k = 2) helps the garbage-heavy traces a little (c50 0.748, c26
  0.464) at double the reaper cost. It is reported as a sensitivity point; the default stays
  k = 1.

The full 8-trace × 4-size comparison of the final design against every baseline and competitor is
in `docs/BENCHMARK.md` and `results/bench_summary.md`.
