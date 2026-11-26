# Progress Report: Contribution 1, TTL-aware SIEVE (SIEVE-TTL)

*Course project extending Zhang et al., "SIEVE is Simpler than LRU: an Efficient Turn-Key
Eviction Algorithm for Web Caches", NSDI '24.*

## 1. Summary

SIEVE's evaluation treats every cached object as never-expiring. Production caches attach a
time-to-live (TTL) to nearly every object, and by default they expire objects **lazily**: an
expired object is removed only when someone requests it. We show that this combination is
harmful for SIEVE specifically. We then propose **SIEVE-TTL**. Its first two mechanisms (M1, M2)
reuse SIEVE's own hand and queue and add **zero bytes of per-object metadata**. The common
benchmark (§5.8) added two more: M3, refresh in place, and M4, a bounded ghost of expired keys
costing about 6 B per cached object, which is still less than an exact expiry index (16 B).

Main results (8 production Twitter cache traces, 6 cache sizes, 480 simulations):

1. **Lazy expiry reverses SIEVE's advantage over LRU.** At a cache sized to half the live
   working set, original SIEVE has a higher miss ratio than LRU on **7 of 8** traces. With
   SIEVE-TTL, SIEVE wins on 4, ties on 2, and loses on 2.
2. **We found a TTL-induced memory leak in SIEVE.** On a write-heavy trace (cluster 50),
   SIEVE's hand never wraps around the queue. Objects it already passed expire and are never
   examined again, so **95% of the cache fills with expired data** and the miss ratio is
   0.84-0.97 at every size, versus 0.43-0.92 for LRU. SIEVE-TTL removes the leak
   (0.873 → 0.434 at 1x).
3. **SIEVE-TTL lowers SIEVE's miss ratio by 2.2-7.4% on average and by up to 50.8%**, depending
   on cache size. It is worse than SIEVE in only 1 of 48 trace-size cases (+2.6%).
4. **Cost.** SIEVE-TTL examines 1 object per request and adds 0 B per object. It keeps expired
   memory at 1-4% of capacity (original SIEVE: 13-44%). An exact expiry index removes all
   expired memory but costs 16 B per object. A 60-second periodic scan costs 2.4-4 objects per
   request.
5. **Robustness.** A reaper budget of k = 4-8 objects per request matches an exact index with
   no metadata. When per-object metadata is charged to capacity, SIEVE-TTL beats SIEVE with an
   exact index on 6 of 8 traces at small caches. Inside the authors' libCacheSim, SieveTTL shows
   no throughput loss (12.5 vs 10.5 M requests/s single-thread; noisy).
6. **Robust to the replay model (§5.7).** Re-run with a more faithful look-aside replay, in
   which the client's fill write after a miss is not counted as reuse, every main conclusion
   holds and the gains grow: mean reduction 16.3% at 0.5x and 21.5% at 1x, up to 68%.
7. **Honest negative result.** In one case (cluster 26 at 0.25x, faithful replay), reclaiming
   expired objects *at all*, even with a perfect index, hurts SIEVE, and M1 alone is best. A
   similar effect on cluster 4 under the first replay disappeared under the faithful one.

8. **Common benchmark inside libCacheSim against all 12 SIEVE-paper baselines and 7 SIEVE
   extensions (§5.8).** It led to two new mechanisms: M3 (refresh in place) and M4 (reap but
   remember: a bounded ghost of expired keys, about 6 B per cached object).
   - SIEVE-TTL final beats SIEVE on **31 of 32** points with none worse (mean −17.6%, up to
     −65.9%), and beats LRU on 19 of 32.
   - Composed with GhostSIEVE's eviction ghost, it has the lowest mean miss ratio of every
     configuration except LHD. It beats GhostSIEVE on 31 of 32 points (0 worse) and SR-SIEVE on
     32 of 32.

Both the simulator and an implementation inside the authors' own code (libCacheSim) were
validated against each other: **30/30 identical results**.

## 2. Problem and research question

(Full version: [PROPOSAL.md](PROPOSAL.md).)

The paper covers TTLs in one paragraph (§7.3) with no mechanism or evaluation. Two
SIEVE-specific problems arise:

- **Second chances for dead objects.** An object read after the hand last passed it and then
  expired still has its visited bit set. SIEVE clears the bit and keeps the dead object for
  another full sweep. We counted up to **2.3 million** such second chances per trace
  (`results/summary.md`).
- **Reclamation paced by the hand.** In LRU an expired object is never touched again, so it
  sinks to the tail and is evicted first. In SIEVE objects never move, so an expired object
  waits until the hand reaches it. Section 5.2 shows the hand may never reach it.

**RQ:** How much does lazy TTL expiry hurt SIEVE compared with LRU? Can SIEVE's existing hand
and insertion-ordered queue reclaim expired objects with no extra per-object metadata? And
how close does that get to an exact expiry index?

**Novelty.** None of the 74 papers citing SIEVE addresses TTLs. Psyche (U. Toronto thesis,
2025) handles TTLs for LRU and LFU and explicitly lists SIEVE as future work. Segcache
(NSDI '21) handles TTLs with a different, segment-based design.

## 3. Design: SIEVE-TTL

(Full version: [DESIGN.md](DESIGN.md).)

- **M1, expiry-aware hand.** When the hand reaches an expired object, it evicts it even if its
  visited bit is set. Cost: one timestamp comparison per hand step.
- **M2, request-paced reaper.** A second cursor walks the queue from tail to head, examining
  `k = 1` object per request and removing it if expired. Cost: one pointer per cache. It stays
  off SIEVE's lock-free hit path.
- **Variants evaluated:** M1 only, M2 only, reaper confined to the region the hand already
  passed ("survivor zone"), and an adaptive reaper that takes one extra step for each expired
  object it finds (capped at 16).
- **M3, refresh in place** (added after the common benchmark, §5.8). A request for an expired copy
  is still a miss, but the copy is refreshed in place and marked visited, instead of being deleted
  and reinserted as a new, unvisited object.
- **M4, reap but remember** (§5.8). An object removed because it expired leaves its key in a
  bounded FIFO ghost (0.25 × the number of cached objects). If the key returns, it is reinserted
  as visited.
- **Final design:** M1 + M2 + M3 + M4. Sections 5.1–5.7 evaluate M1 + M2 in our simulator;
  §5.8 evaluates the final design inside libCacheSim against every competitor.

## 4. Methodology

(Full version: [METHODOLOGY.md](METHODOLOGY.md).)

- **Simulator:** `src/ttlsim.cpp`, a purpose-built C++ simulator. The libCacheSim snapshot in the
  SIEVE artifact could not run TTL experiments: we found **4 bugs** in its TTL path (below).
- **Validation:**
  - *No TTL.* ttlsim matches the authors' `cachesim` exactly for FIFO, LRU and SIEVE at 6 cache
    sizes (18/18 identical object and byte miss ratios; `validation/validation_results.csv`).
  - *With TTL.* We implemented SieveTTL **inside the authors' libCacheSim**
    (`NSDI24-SIEVE/.../eviction/SieveTTL.c`), fixed the four TTL bugs, and checked SIEVE and
    three SieveTTL variants at 3 sizes against ttlsim on 8M requests of a real TTL trace:
    12/12 identical (`validation/validation_ttl_results.csv`).
- **The four libCacheSim TTL bugs we fixed** (`libcachesim/sieve_extensions.patch`):
  1. `cache_find_base` dereferences NULL after removing an expired object.
  2. `cache_insert_base` ignores the request's own TTL.
  3. The binary reader guards TTL parsing with `ENABLE_TTL` while the build defines
     `SUPPORT_TTL`, so TTLs are never read.
  4. The command-line parser cannot specify a TTL column.
- **Traces:** 8 Twitter production clusters (4, 6, 7, 16, 26, 29, 42, 50), chosen for TTLs
  from 60 s to 4 h. Each uses a 25-80M request prefix of the full trace covering several TTL
  periods (1.6-44.6 hours).
- **Semantics:** demand fill (every read miss inserts the object, as in the SIEVE paper and
  libCacheSim), lazy expiry on access, writes update size and TTL in place.
- **Cache sizes:** 0.1-1.5x each trace's *peak live bytes* (the TTL-aware working set).
- **Metrics:** miss ratio after a 20% warm-up; time-averaged fraction of capacity held by
  expired objects (exact, via a Fenwick tree over expiry times); live objects evicted; hand
  steps and expiry work per request; extra metadata.
- **A methodology correction we made.** Our first experiment grid inserted objects only on the
  trace's own writes (no fill on a read miss). A sanity check failed: removing expired objects
  *later* gave *lower* miss ratios than removing them on time. We traced this to a replay
  artifact, switched to demand fill (where the check passes), and documented the discarded
  grid (METHODOLOGY.md, "Discarded alternative").

## 5. Results

All tables: [results/summary.md](../results/summary.md). Figures: `figures/`.

### 5.1 Lazy expiry hurts SIEVE far more than LRU

![TTL penalty](../figures/fig2_ttl_penalty_lru_vs_sieve.png)

*Figure 2. Miss-ratio increase caused by lazy expiry: lazy expiry minus an exact expiry index,
for the same algorithm and cache size.*

Across all traces and sizes, LRU's TTL penalty is at most 1.0 percentage point. SIEVE's reaches
3.2 points on cluster 26 and **46 points** on cluster 50. Averaged over traces, original SIEVE
wastes 13-44% of capacity on expired objects (Figure 3). That is 1.2-1.8x LRU's waste at
0.5-1.5x, and 3x or more at smaller sizes, where LRU's expired objects sink to the tail and are
evicted first.

| cache size / live set | SIEVE wins vs LRU (lazy) | SIEVE loses vs LRU | SIEVE-TTL wins | SIEVE-TTL loses |
|---|---|---|---|---|
| 0.25 | 4 | 3 | 6 | 2 |
| 0.5 | 1 | **7** | 4 | 2 |
| 1.0 | 2 | 5 | 4 | 2 |

### 5.2 A TTL-induced memory leak in SIEVE (new finding)

On cluster 50 (52% writes, ~67 KB values), the hand's diagnostics show:

- **zero wraps** during the measured period;
- evicted live objects had been idle for **~0 s**, so newly inserted objects are evicted
  almost immediately;
- **95%** of capacity is held by expired objects.

**Mechanism.** New objects arrive at the head as fast as the hand advances toward it, so the
hand never reaches the head and never wraps back to the tail. The objects behind it (the
visited survivors it already passed) expire, but with lazy expiry nothing ever examines them
again. Over time they fill the cache. M1 cannot help, because the hand never reaches them.
The reaper (M2) does, bringing the miss ratio from 0.873 to 0.434 at 1x, the same as LRU
(0.435) and the exact index (0.433).

This failure mode cannot occur in LRU, where unreferenced objects always sink to the eviction
end. It is invisible in the SIEVE paper because objects without TTLs never die.

### 5.3 SIEVE-TTL closes most of the gap at zero metadata cost

![Miss-ratio curves](../figures/fig1_miss_ratio_curves.png)

*Figure 1. Miss ratio against cache size for all 8 traces.*

| cache size / live set | mean miss-ratio reduction vs SIEVE | max | traces improved | traces worse |
|---|---|---|---|---|
| 0.1 | 2.2% | 13.3% | 4/8 | 0/8 |
| 0.25 | 3.9% | 26.3% | 6/8 | 0/8 |
| 0.5 | 5.5% | 43.8% | 7/8 | 1/8 |
| 0.75 | 7.3% | 50.8% | 7/8 | 0/8 |
| 1.0 | 7.4% | 50.3% | 6/8 | 0/8 |
| 1.5 | 6.9% | 48.2% | 4/8 | 0/8 |

![Ablation](../figures/fig4_ablation.png)

*Figure 4. Share of SIEVE's TTL penalty closed by each variant, where 100% means as good as
an exact expiry index. Averaged over the traces where the penalty exceeds 0.2 points (2-4
traces per size).*

- **M1 alone closes 5-68%.** It is free, but it cannot reach objects the hand never visits.
- **M2 alone closes 66-100%.** It does most of the work.
- **M1 + M2 (SIEVE-TTL) closes 73-100%.** It is best or within 1 point of the best variant at
  5 of 6 sizes. At 1x the 60-second scan closes more (78% vs 73%), at 4x the work per request.
- **The adaptive reaper** gives no meaningful gain over a fixed k = 1, so the simple version is
  recommended.
- **The survivor-zone reaper** reaches similar miss ratios but leaves 4x more expired memory
  at 1x (15.4% vs 3.9% of capacity), so it is not recommended.

### 5.4 Cost comparison (mean over 8 traces, cache = 1x live set)

![Expired memory](../figures/fig3_expired_memory.png)

*Figure 3. Fraction of capacity held by expired objects.*

| mechanism | expired memory | live objects evicted | expiry work / request | extra metadata / object |
|---|---|---|---|---|
| SIEVE (lazy) | 34.1% | 3.02 M | 0 | 0 B |
| SIEVE + M1 | 29.0% | 2.70 M | 0 | 0 B |
| **SIEVE-TTL** | **3.9%** | **0.80 M** | **1.0** | **0 B** |
| SIEVE + periodic scan (60 s) | 1.4% | 0.67 M | 4.0 | 0 B |
| SIEVE + exact expiry index | 0% | 0.47 M | 0.47 heap ops | 16 B |
| LRU (lazy) | 24.3% | 0.84 M | 0 | 0 B |

For a cache of small objects (Twitter's median value is a few hundred bytes), 16 B per object is
a significant memory tax. Psyche reports the same 16 B figure for a second expiry queue.
SIEVE-TTL removes about 89% of the expired memory with none of that tax and a constant, small
amount of per-request work.

### 5.5 Sensitivity

All 8 traces, at 0.25x and 1x (144 extra runs). Values are means over the 8 traces.

| variant | miss @0.25x | expired @0.25x | work/req @0.25x | miss @1x | expired @1x | work/req @1x |
|---|---|---|---|---|---|---|
| SIEVE (lazy) | 0.2970 | 18.0% | 0 | 0.2345 | 34.1% | 0 |
| exact expiry index (+16 B/obj) | 0.2618 | 0% | 0.59 | 0.1782 | 0% | 0.47 |
| **SIEVE-TTL, k = 1** | 0.2639 | 1.8% | 1 | 0.1787 | 3.9% | 1 |
| SIEVE-TTL, k = 2 | 0.2627 | 1.0% | 2 | 0.1789 | 2.1% | 2 |
| SIEVE-TTL, k = 4 | 0.2617 | 0.5% | 4 | 0.1786 | 1.0% | 4 |
| SIEVE-TTL, k = 8 | 0.2612 | 0.2% | 8 | 0.1784 | 0.5% | 8 |
| periodic scan, 10 s | 0.2611 | 0.4% | 7.5 | 0.1786 | 0.3% | 23.8 |
| periodic scan, 60 s | 0.2634 | 1.9% | 1.2 | 0.1786 | 1.4% | 4.0 |
| periodic scan, 300 s | 0.2676 | 5.8% | 0.26 | 0.1786 | 5.0% | 0.86 |

- **Reaper budget.** k = 1 is already within 0.002 of an exact index. Raising k to 4-8 matches
  or slightly beats it (0.2612 vs 0.2618 at 0.25x) with no metadata. Returns diminish fast,
  so k is a simple knob for trading CPU against memory.
- **Periodic scanning** reaches the same miss ratios only at much higher work (7.5-24
  objects per request for a 10 s period). Cheap periods (300 s) leave 5-6% of memory expired
  and lose miss ratio at small sizes.
- **Charging metadata to capacity** (48 B per object for everyone, +16 B for the index):
  - SIEVE-TTL beats SIEVE with an exact index on **6 of 8 traces** at 0.25x. At 1x it beats it
    on 3 traces and ties on 3.
  - At 1x it also has the lower mean miss ratio (0.1805 vs 0.1821).
  - The index loses because its 16 B per object directly shrinks the space for data.

**Throughput (single thread, inside the authors' libCacheSim, 8M requests, 16 MiB, 3 runs).**

| | requests/s (millions) |
|---|---|
| SIEVE | 10.5 |
| SieveTTL (k = 1) | 12.5 |
| SieveTTL, M1 only | 12.1 |
| SieveTTL, adaptive | 11.6 |

There is no throughput penalty; SieveTTL is faster, probably because it needs fewer
evictions and shorter hand scans. Runs are noisy (SIEVE: 8.5-11.6 M/s), and these are simulator
speeds, not a production multi-threaded cache (`results/throughput_libcachesim.txt`).

### 5.6 Where SIEVE-TTL does not help (honest negatives)

- **Reclaiming expired objects can hurt SIEVE.** Under the main replay this happened on
  cluster 4 at 0.5x:

  | variant | miss ratio |
  |---|---|
  | M1 only | **0.2300** |
  | lazy SIEVE | 0.2342 |
  | SIEVE-TTL | 0.2404 |
  | exact expiry index | 0.2421 |

  Under the faithful replay (§5.7) this cluster 4 case **disappears**. There, lazy SIEVE leaks
  (0.432), and SIEVE-TTL (0.250) is within 0.003 of the exact index (0.248). The effect does
  appear, under the faithful replay, on cluster 26 at 0.25x:

  | variant | miss ratio |
  |---|---|
  | M1 only | **0.508** |
  | lazy SIEVE | 0.568 |
  | exact expiry index | 0.588 |
  | SIEVE-TTL | 0.591 |

  Diagnostics suggest the hand stalls when expired objects are removed early, while expired
  objects left in place give the hand cheap victims. The mechanism is not fully explained and
  is listed as an open question.
- **LRU with an exact expiry index is the best policy on cluster 4 at all 6 sizes** under the
  main replay, beating all SIEVE variants. SIEVE-TTL fixes SIEVE's TTL problems; it does not
  make SIEVE universally better than LRU.
- **At very large caches (1.5x) and on low-churn traces (7, 16, 29, 42)**, the differences are
  within ±0.1%.

### 5.7 Robustness to the replay model

While exploring contribution 2 (`docs/C2_EXPLORATION.md`, probe 3) we found that the main
replay double-counts one access. A read miss inserts the object (demand fill), and the client's
own fill write, which is the next trace record for that key, then counts as a hit that sets
SIEVE's visited bit. A real look-aside cache would simply insert on that write. We re-ran the
key comparisons (6 policies x 8 traces x 3 sizes = 144 runs,
`results/robustness_fillmodel.jsonl`) with the first write within 5 s of a read-miss insert
treated as the fill (`--fill-window 5`):

| claim | main replay | faithful replay |
|---|---|---|
| SIEVE loses to LRU (of 8 traces), at 0.5x / 1x | 7 / 5 | 6 / 6 |
| SIEVE-TTL vs LRU at 1x (wins / losses) | 4 / 2 | 5 / 1 |
| SIEVE-TTL vs SIEVE, mean reduction at 0.25x / 0.5x / 1x | 3.9% / 5.5% / 7.4% | 4.7% / 16.3% / 21.5% |
| SIEVE-TTL vs SIEVE, max reduction | 50.3% | 68.3% |
| cluster 50 leak at 1x (SIEVE, then SIEVE-TTL) | 0.873, then 0.434 | 0.733, then 0.436 |
| cases where SIEVE-TTL is worse than SIEVE (24 points) | 1 | 2 (cluster 26 @0.25x: +4%; cluster 29 @0.5x: +0.3%) |

Every main conclusion holds, and SIEVE's TTL problem (and SIEVE-TTL's benefit) is *larger*
under the more faithful replay.

### 5.8 Common benchmark against every baseline and SIEVE extension, and the M3/M4 revision

(Full detail: [BENCHMARK.md](BENCHMARK.md), [C1_M4_REVISION.md](C1_M4_REVISION.md); numbers:
`results/tables/ttl_ours_vs_each*.csv`, `results/bench_summary.md`; figures
`figures/cmp_ttl_*.png`.)

**Setup.**
- Everything runs inside the authors' libCacheSim, on the 8 Twitter traces (reads only, each read
  carrying its key's TTL) at 4 cache sizes (0.1, 0.25, 0.5 and 1× peak live bytes): 32 points.
- **Competitors:**
  - the SIEVE paper's 12 baselines (LIRS excluded; see BENCHMARK.md);
  - 7 SIEVE extensions from our 74-paper survey: SIEVE-k, GhostSIEVE, Length-aware SIEVE, ARC-SIEVE,
    TwoQ-SIEVE, and the labelled stand-ins SR-SIEVE (reconstruction) and Randomized SIEVE
    (approximation).
- **Expiry audit.** A driver-side audit counts hits on copies that should have expired. CACHEUS,
  TinyLFU, S3-FIFO and ARC-SIEVE serve expired objects in libCacheSim, and ARC and LeCaR crash
  (TwoQ and TwoQ-SIEVE too, at one point).
- **Two views.** These algorithms appear only in view B, where the driver applies uniform refresh
  in place for every algorithm. View A is each algorithm's native lazy expiry.
- **Two libCacheSim fixes along the way:** a CACHEUS crash (bug fix #5) and TinyLFU's sketch being
  sized in bytes rather than objects, 8.6 GB per run (bug fix #6).

**Design revision found by the benchmark.**
- **M3, refresh in place.** Under lazy expiry a re-requested expired object is deleted and
  reinserted as new and unvisited, so SIEVE loses exactly the popularity evidence it depends on.
  LRU is barely affected, because a reinsertion goes to the head anyway. M3 refreshes the copy in
  place and marks it visited.
- **M4, reap but remember.** The benchmark then showed that reaping (M2/M1) can *hurt*: on
  cluster 4, expired keys are re-requested soon after they expire. Four ways of deciding *when*
  to reap were each only a compromise (C1_M4_REVISION.md §2). M4 keeps both benefits instead: a
  removed expired object frees its bytes, but its key stays in a bounded FIFO ghost (0.25 × the
  number of cached objects, about 6 B per cached object). A re-request is then inserted as
  visited.
- **Final design:** M1 + M2 (k = 1) + M3 + M4.

**Results, SIEVE-TTL final (M1+M2+M3+M4), mean over 32 points:**

| | mean miss ratio | SIEVE-TTL final better / worse (of 32) | mean relative reduction |
|---|---|---|---|
| SIEVE (lazy expiry) | 0.3505 | **31 / 0** (1 tie) | **+17.6%** (up to 65.9%) |
| SIEVE-k (Brooker) | 0.3528 | 30 / 2 | +18.0% |
| Length-aware SIEVE | 0.3166 | 27 / 5 | +11.0% |
| TwoQ-SIEVE (SIEVE paper) | 0.3130 | 25 / 4 | +8.7% |
| LRU (lazy) | 0.2768 | 19 / 10 | +1.1% |
| SIEVE with refresh in place (view B) | 0.2980 | 23 / 6 | +3.5% |
| GhostSIEVE / SR-SIEVE (lazy) | 0.2732 / 0.2733 | 19 / 13 each | +0.6% / +0.4% |
| LHD (driver-enforced expiry) | 0.2515 | 9 / 22 | −8.3% |
| **SIEVE-TTL final** | **0.2777** | | |

- **SIEVE's TTL gap to LRU closes.** Lazy expiry leaves SIEVE worse than LRU on 23 of 32 points
  (mean +30% relative). SIEVE-TTL is better than LRU on 19 points and worse on 10.
- **The reduction over SIEVE grows with cache size:** 7.0% at 0.1×, 15.7% at 0.25×, 24.2% at
  0.5× and 23.4% at 1×.
- **Ablation, mean miss ratio:**

  | variant | mean miss ratio |
  |---|---|
  | M1+M2 | 0.2877 |
  | M1+M2 with k = 4 | 0.2864 |
  | M3 only | 0.2979 |
  | M1+M2+M3 | 0.2845 |
  | **M1+M2+M3+M4** | **0.2777** |

  M4 beats M1+M2+M3 on 18 points (4 worse) and M3 only on 23 points (6 worse).

**Composition with an eviction-side extension (turn-key).**
- GhostSIEVE's idea, a ghost of evicted keys whose hit is reinserted as visited, uses the same
  mechanism as M4. Letting M4's ghost also record evicted keys (ghost of about cache size) gives
  **SIEVE-TTL + GhostSIEVE**.
- Mean miss ratio 0.2658, the lowest of all 33 algorithm/view configurations except LHD (0.2515
  native, 0.2605 with refresh).
- It beats GhostSIEVE itself on **31 of 32 points, 0 worse** (+3.4%), SR-SIEVE on **32 of 32**,
  LRU on 22 (7 worse, +3.9%), S3-FIFO with refresh on 22 (10 worse), and TinyLFU with refresh on
  18 (14 worse).
- So the TTL mechanisms are orthogonal to eviction-side improvements of SIEVE, and they add to
  them.

**Honest limits.**
- LHD, a learned hit-density policy with per-object statistics, has a lower miss ratio on most
  points.
- SIEVE-TTL still loses to LRU at 0.25× on clusters 26 and 50. There, even SIEVE with free refresh
  in place loses, so the gap is in SIEVE's eviction quality, not TTL handling.
- Ghost size is a real trade-off. f = 1 helps cluster 4 and 42 (e.g. c4 @0.1 0.386 → 0.369) but
  hurts cluster 50 (0.769 → 0.780). We keep f = 0.25 rather than tune on the test traces.

## 6. Limitations

- Simulation only. Throughput was measured single-threaded in the simulator, not in a real
  multi-threaded cache, where the reaper would share SIEVE's eviction lock.
- Traces come from one company (Twitter, 2020). Clusters 16 and 29 cover fewer than two TTL
  periods.
- Read misses use the key's last written TTL, or the trace's median TTL if never written.
- Per-object metadata is not charged in the main grid. The sensitivity grid charges 48 B per
  object, plus 16 B for the expiry index.

## 7. Artifacts

| artifact | path |
|---|---|
| simulator | `src/ttlsim.cpp` |
| SieveTTL in the authors' libCacheSim, with 4 TTL bug fixes | `NSDI24-SIEVE/libCacheSim/libCacheSim/cache/eviction/SieveTTL.c`, `libcachesim/sieve_extensions.patch` |
| validation scripts and results | `validation/` |
| experiment runner, analysis | `scripts/run_experiments.py`, `scripts/analyze.py` |
| raw results | `results/main.jsonl`, `results/sensitivity.jsonl`, `results/diagnostics.jsonl` |

## 8. Possible next steps (contribution 2 candidates)

1. Explain and exploit the cluster 4 effect: decide *when* to reclaim expired objects (for
   example, switch the reaper off when the hand is stalling).
2. Measure real throughput: the reaper on SIEVE's eviction lock, in a multi-threaded prototype.
3. Move to a different SIEVE limitation from the literature survey, such as cost-aware SIEVE
   or mixed human/AI-crawler traffic.
