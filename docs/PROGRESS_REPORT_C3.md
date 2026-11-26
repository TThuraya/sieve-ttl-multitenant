# Contribution 3: SIEVE-MT-TTL, shared caches whose tenants' objects expire

Contribution 3 builds directly on the first two:

- **Contribution 1 (SIEVE-TTL)** handles expiry, but in a single-tenant cache.
- **Contribution 2 (SIEVE-MT)** handles several tenants sharing a cache, but its benchmark mixes
  ignored TTLs (`--ignore-ttl`).

Real shared caches have both. Twitter's memcached pools serve many tenants, each with its own
TTLs, and some tenants (cluster 50) produce expired data much faster than others. Contribution 3
asks what happens when the two problems occur together, and whether our two designs compose.

All runs are inside the authors' libCacheSim (`_build_c3`).

## 1. Setup

- **Traces.** The same 28 tenant pairs plus the all-8 mix as contribution 2, rebuilt by
  `scripts/build_bench_traces.sh mtttl` **with each tenant's TTLs kept**. Builder: `src/make_bench_trace.cpp`
  without `--ignore-ttl`; outputs in `traces/bench_mtttl/`, statistics in
  `results/bench_mtttl_trace_stats.jsonl`.
- **Cache sizes.** 0.1× and 0.25× of the mix's peak live bytes (unexpired distinct bytes at the
  busiest moment). This matches contribution 1's sizing; footprint-based sizes are meaningless when
  most of the footprint expires.
- **Harm.** For each tenant: its miss ratio in the shared cache minus its miss ratio in a private
  partition of cap/K bytes running **SIEVE-TTL**, the best single-tenant policy we have. Reported in
  percentage points; the worst tenant counts. Contribution 2 used private plain SIEVE as the
  reference, and that number is also exported (`harm_vs_private_sieve_pp`).
- **Correctness.** Every SIEVE-MT-TTL run reports 0 illegal hits in the driver's independent expiry
  audit. With `ttl=0`, SIEVE-MT gives bit-identical results to contribution 2's build (checked on
  4+29: 0.350496, same per-tenant values).

## 2. The problem: each contribution alone fixes half of it

Probe: 6 mixes chosen to pair garbage-heavy tenants (clusters 50, 26, 4) with cleaner ones
(7, 29, 42), 2 sizes, 18 policies. Run with `scripts/probe_c3.py`; summary in
`results/c3_probe_summary.txt`, every run in `results/tables/c3_probe_all_runs.csv`.

The clearest case is cluster 26 sharing a cache with cluster 50, at 0.1× (miss ratio):

| policy | cluster 26 | cluster 50 | overall |
|---|---|---|---|
| cluster 26 alone in a private SIEVE-TTL partition | 0.128 | | |
| shared SIEVE | **0.604** | 0.984 | 0.749 |
| C1 alone: shared SIEVE-TTL | 0.294 | 0.861 | 0.511 |
| C2 alone: SIEVE-MT, plain SIEVE sub-caches | 0.130 | **0.971** | 0.451 |
| **C3: SIEVE-MT with SIEVE-TTL sub-caches** | **0.128** | **0.868** | **0.411** |

- **Shared SIEVE.** Cluster 50's expired objects fill the shared queue; this is contribution 1's
  "TTL memory leak", where the hand never wraps. They also drag cluster 26 from 0.13 to 0.60, a
  47-point harm. *One tenant's expired data harms another tenant.* This cross-tenant TTL harm does
  not appear in either earlier contribution.
- **C1 alone** reclaims the garbage, but both tenants are still judged by one hand, so cluster 26
  still loses 17 points.
- **C2 alone** isolates cluster 26, but cluster 50's own partition still fills with its expired
  data (0.97).
- **C3** fixes both: cluster 26 is as good as in its private partition, and cluster 50 is as good
  as under SIEVE-TTL.

Across the 6 mixes, the worst cross-tenant harm is 47.6 points under shared SIEVE, 34.3 under shared
SIEVE-TTL, and 24.2 under SIEVE-MT without TTL handling.

## 3. Design

SIEVE-MT-TTL is contribution 2's SIEVE-MT whose per-tenant sub-caches are contribution 1's
SIEVE-TTL (`sieve-mt` with `ttl=1`; code in `cache/eviction/SieveMT.c`).

- Each tenant has its own SIEVE-TTL queue and hand. Its expiry is handled as in contribution 1:
  - M1, the expiry-aware hand;
  - M2, the reaper, one step per request of that tenant;
  - M3, refresh in place;
  - M4, the expiry ghost.
- Capacity is shared. On overflow, a victim tenant is chosen as in contribution 2:
  - **fair:** the tenant furthest above its equal share;
  - **utility:** the tenant whose eviction ghost gets the fewest hits per byte, above a floor f of
    its equal share.

  The victim's own hand evicts one object.
- **Memory cost** is the sum of the two parents: contribution 2's per-tenant eviction ghost
  (utility mode only) plus contribution 1's expiry ghost (about 6 B per cached object). There is no
  per-object field beyond SIEVE's visited bit and the expiry time every TTL cache keeps.
- **Interface change.** SIEVE-TTL gained an external reaper entry point (`SieveTTL_reap_n`), so a
  wrapper can drive a sub-cache's reaper. The sub-caches are created with `reap=0`.

Parameters: `K=<tenants>,mode=fair|utility,floor=f,ttl=1` (`reap`, `refresh` and `eghost` are
forwarded to the sub-caches; defaults 1, 1, 0.25).

## 4. Probe results (6 mixes × 2 sizes)

Mean over the 12 points. Harm is in percentage points against private SIEVE-TTL partitions.

| policy | miss ratio | mean harm | max harm |
|---|---|---|---|
| SIEVE (shared) | 0.2781 | 20.3 | 47.6 |
| SIEVE-MT fair (C2 alone) | 0.2262 | 11.6 | 25.4 |
| SIEVE-MT utility (C2 alone) | 0.2090 | 12.4 | 24.2 |
| LRU (shared) | 0.2025 | 6.4 | 43.2 |
| SIEVE-TTL final (C1 alone, shared) | 0.2024 | 8.9 | 34.3 |
| Private SIEVE-TTL partitions (reference) | 0.2011 | 0 | 0 |
| **SIEVE-MT-TTL fair (C3)** | **0.1927** | **0.0** | **0.0** |
| SIEVE-MT-TTL utility f=0.75 (C3) | 0.1869 | 1.3 | 4.2 |
| SIEVE-MT-TTL utility f=0.65 (C3) | 0.1854 | 1.9 | 7.0 |
| **SIEVE-MT-TTL utility f=0.5 (C3)** | **0.1837** | 2.8 | 9.2 |
| LHD (shared, learned) | 0.1724 | 0.6 | 5.1 |

Head-to-head, C3 utility f=0.5 against each policy (mean relative miss-ratio reduction; points
better / worse):

| vs | reduction | better / worse |
|---|---|---|
| SIEVE | 26.5% | 12 / 0 |
| C1 alone (shared SIEVE-TTL) | 8.4% | 10 / 2 |
| C2 alone (SIEVE-MT utility) | 10.2% | 12 / 0 |
| LRU | 9.7% | 9 / 3 |
| LHD | −7.4% | 5 / 7 |

**Reading the table.**
- **The composition beats both parents.** It is more efficient than either contribution alone and
  three times fairer than C1 alone (mean harm 2.8 vs 8.9 points).
- **C3 fair is a free lunch.** It has a lower miss ratio than shared SIEVE-TTL (C1 alone) *and*
  essentially zero harm. It also beats private partitions (0.1927 vs 0.2011), because one tenant's
  unused share goes to the other.
- **The floor is a clean efficiency/fairness knob.** At f = 0.75, mean harm drops to 1.3 points and
  the worst case to 4.2 points (LHD's worst case is 5.1), while the miss ratio is still 6.6% below
  C1 alone.
- **LHD remains better on average**, as in contributions 1 and 2. C3 beats or ties it on 5 of 12
  points: 4+50 at both sizes, 42+50 at both sizes, and 7+50 at 0.25×.

**C1's M4 is needed inside C3.** With M4 turned off in the sub-caches (`eghost=0`), C3 utility's
miss ratio rises from 0.1837 to 0.1887, and its worst-case harm from 9.2 to 23.4 points. Expired
keys that come back are as important in a shared cache as in a private one.

## 5. Four TTL × multi-tenant mechanisms we tried and rejected

These mechanisms only make sense when both problems occur together. Each sounded right, and none
helped. All are kept in the code as parameters, for reproducibility.

| mechanism | idea | utility miss ratio (T1 alone = 0.1837) | why it fails |
|---|---|---|---|
| T2 directed reaper (`reap=dir`) | spend the reaper budget on the tenant with the most *estimated* expired bytes (occupied bytes × the expired share its reaper recently saw; every 8th step round-robin), not on the requesting tenant | 0.1890 | a tenant's reaper already runs at its request rate, which is the rate at which it creates and refreshes objects. Moving reaper steps away from a busy tenant lets its garbage accumulate, while a quiet tenant's garbage costs little because it is evicted first anyway |
| T3 reclaim before evicting (`scavenge=8`) | on overflow, up to 8 reaper steps on the tenant with the most estimated garbage before any live object is evicted | 0.1868 | it removes expired objects that were about to be refreshed in place (M3). On 26+50 at 0.25×, cluster 50 goes from 0.611 to 0.724. This is contribution 1's lesson again: *expired is not dead* |
| T4 fresh-only ghost hits (`vghost=1`) | count a hit on a tenant's eviction ghost as "this tenant needs space" only if the evicted copy would still be unexpired | 0.1870 | ghost hits on expired copies are still evidence of demand: with M3, a larger share keeps the copy, and its refresh keeps its popularity |
| T5 live-byte shares (`live=1`) | charge tenants' shares on estimated live bytes only | 0.1868 | the garbage estimate is noisy, and expired bytes are reclaimed quickly anyway, so charging them changes little |

Point by point the four are mixed: each is better than the plain composition on 6 of 12 points
and worse on 4–5. But every one has a higher mean miss ratio, the two that change tenant shares
(T4, T5) raise the worst-case harm from 9.2 to about 12 points, and the gains are smaller than the
losses (for example 26+42 at 0.25×: T3 0.0917 vs 0.0972, but 26+50 at 0.25×: 0.3559 vs 0.3126).

The design that worked is the plain composition. The extra cross-tenant machinery did not pay for
itself.

## 6. Full benchmark

Every SIEVE-paper baseline, every SIEVE extension from the survey, contributions 1 and 2 alone,
and C3, on all 28 pairs plus the all-8 mix at 2 sizes, with TTLs.

- Runner: `scripts/run_bench.py mtttl` → `results/bench_mtttl.jsonl`.
- Baselines whose TTL path failed the illegal-hit audit (TinyLFU, S3-FIFO, CACHEUS, ARC, LeCaR,
  ARC-SIEVE) run in the refresh-in-place view; all others run with native lazy expiry.

*(Results: §6.1 to be filled in when the benchmark completes.)*

## 7. Files

| file | content |
|---|---|
| `cache/eviction/SieveMT.c` | SIEVE-MT with `ttl=1` (C3), and the rejected T2–T5 options |
| `cache/eviction/SieveTTL.c` | `SieveTTL_reap_n`: external reaper entry point for the wrapper |
| `scripts/build_bench_traces.sh mtttl` | builds the TTL-keeping mixes |
| `scripts/probe_c3.py`, `scripts/analyze_c3.py` | probe runner and analysis (harm, head-to-head, CSV) |
| `results/c3_probe.jsonl`, `results/c3_probe_summary.txt`, `results/tables/c3_probe_all_runs.csv` | probe data |
| `results/bench_mtttl.jsonl` | full benchmark data |
