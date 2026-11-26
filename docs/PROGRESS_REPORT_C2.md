# Progress Report: Contribution 2, multi-tenant SIEVE (SIEVE-MT)

Companion to `docs/PROGRESS_REPORT.md` (contribution 1, SIEVE-TTL). Methodology details:
`docs/C2_METHODOLOGY.md`. Rejected directions: `docs/C2_EXPLORATION.md`. Common benchmark against
all baselines and competitors: `docs/BENCHMARK.md`, and §6 below.

## 1. Summary

- **Limitation addressed.** The SIEVE paper evaluates one workload per cache. In production, one
  cache cluster often serves several services (tenants). SIEVE has a single hand, so every
  tenant's objects are judged on one shared clock.
- **Research question.** When tenants share a SIEVE cache, who is hurt, why, and can SIEVE be
  made tenant-fair without giving up the efficiency of sharing or SIEVE's simplicity?
- **Findings, characterization.**
  - Shared SIEVE is more efficient than shared LRU: overall miss ratio −5.9 points at 1% of the
    footprint, −1.6 at 10%.
  - On average SIEVE is about as fair as LRU: mean worst-tenant harm 7.7 vs 9.0 points at 1%,
    10.9 vs 8.0 at 10%.
  - SIEVE has pathological pairs where LRU does not. For 26+50 at 10%, cluster 26 is hurt by
    +34.7 points under SIEVE and +1.8 under LRU.
- **Diagnosis (new).** A shared hand judges a slow tenant's reuse on a fast tenant's clock. A
  large-object or high-churn neighbour makes the hand sweep quickly, so the victim's objects lose
  their visited bits before they are re-read. The victim keeps a reasonable *amount* of cache, but
  the *wrong objects*.
  - A reservation (our guard v1) protects the quantity of cache and fails for this reason. A
    controlled time-stretch experiment rules out request rate alone as the cause.
- **Design.** SIEVE-MT gives every tenant its own SIEVE queue and hand (its own clock) while
  capacity stays shared. On overflow, a victim tenant is chosen by max-min fair share (`fair`) or
  by lowest marginal utility above a floor (`utility`). Per-object state is SIEVE's single bit;
  per-tenant state is a head, tail and hand (plus a small ghost in `utility` mode).
- **Results (§6; 58 points: 29 mixes × 2 sizes; all 12 SIEVE-paper baselines and 6 SIEVE
  extensions, inside libCacheSim).**
  - SIEVE-MT `utility`: overall miss ratio 9.3% lower than shared SIEVE, with 4.9 pp less
    worst-tenant harm. It ranks third on efficiency of 24 configurations (behind LHD and TinyLFU)
    and caps the worst tenant at 30.5 pp, where every shared policy reaches 35–56 pp.
  - With floor 0.75: mean harm 1.64 pp (LHD 3.68) and max 12.8 pp, while still more efficient than
    SIEVE, LRU and every SIEVE extension.
  - SIEVE-MT `fair`: harm ≤ 0.46 pp at every point, and more efficient than private partitions.

## 2. Setting and metrics

- **Tenants** are the 8 Twitter clusters used in contribution 1: 4, 6, 7, 16, 26, 29, 42 and 50.
- **Mixes:** all 28 pairs, plus the all-8 mix. Traces are merged by timestamp, with keys salted per
  tenant.
- **Replay:** TTLs are ignored, as in the SIEVE paper, so the effect comes from eviction alone.
- **Cache size:** 1% or 10% of the mix's merged footprint. The first 20% of the window is warm-up.
- **Sharing harm** of tenant t = its miss ratio in the shared cache − its miss ratio in a private
  C/K partition.
  - Worst-tenant harm (fairness) = max over tenants.
  - Overall miss ratio (efficiency) = over all reads.

## 3. Characterization: shared SIEVE vs shared LRU (`results/mt_char.jsonl`, `results/mt_summary.md`)

| | 1% of footprint | 10% of footprint |
|---|---|---|
| shared SIEVE − shared LRU, overall miss (28 pairs) | −5.89 pts | −1.60 pts |
| mean worst-tenant harm, LRU / SIEVE | +9.04 / +7.73 pts | +7.99 / +10.91 pts |
| pairs where SIEVE's worst tenant is hurt more than LRU's | 12 / 28 | 13 / 28 |
| tenants harmed by more than 1 pt, LRU / SIEVE | 26 / 56, 22 / 56 | 25 / 56, 24 / 56 |

**Cluster 26 is SIEVE's systematic victim.**
- Its mean harm across its 7 partners is +14.2 pts at 1% and +28.4 at 10% under SIEVE, against
  +11.6 and +12.1 under LRU.
- It holds only 12–14% of the cache when shared, against 50% when partitioned.
- Worst cases at 10%: 26+29 +38.4 (LRU +5.5), 26+42 +39.4, 4+26 +31.7 (LRU +4.5), and 26+50
  +34.7 (LRU +1.8).

## 4. What did not work, and why

### 4.1 Guard v1: a per-tenant reservation inside SIEVE's single queue (`results/mt_guard.jsonl`)

**Design.** Each tenant is guaranteed g × C/K bytes. While a tenant is at or below its
reservation, the hand passes over its objects without clearing their bits.

**Result.**

| g = 0.5 | 1% of footprint | 10% of footprint |
|---|---|---|
| mean worst-tenant harm, SIEVE → SIEVE + guard | 7.7 → 5.9 pts | 10.9 → 9.1 pts |
| 26+50 (cluster 26's harm) | ≈ 42 pts → ≈ 42 pts (unchanged) | |

**Why it fails on 26+50.**
- With the guard, cluster 26 holds about 47% of the cache, yet its miss ratio stays at 0.54,
  against 0.11 in a private partition.
- Cluster 50's large objects drive the hand around the queue quickly, so cluster 26's objects
  have their visited bits cleared before cluster 26 re-reads them.
- The guard preserves the *quantity* of cache a tenant holds, not the *quality* of what it keeps.
  The tenant's reuse has to be judged on its own clock.

### 4.2 Is it simply request rate? A controlled time-stretch experiment (`results/mt_rate.jsonl`)

**Hypothesis.** A slow tenant loses in SIEVE because its re-reads arrive after the hand has
cleared its bits.

**Experiment.** We stretch one tenant's timestamps by a factor s (1–16) against an unchanged
fast partner, on 3 pairs × 2 sizes, and measure the slowed tenant's harm.

| slowdown s | LRU mean harm | SIEVE mean harm | SIEVE − LRU |
|---|---|---|---|
| 1 | +6.57 | +6.12 | −0.45 |
| 2 | +9.70 | +10.02 | +0.32 |
| 4 | +13.71 | +14.01 | +0.30 |
| 8 | +16.86 | +17.32 | +0.47 |
| 16 | +18.08 | +19.95 | +1.87 |

Rate-driven unfairness grows with s, but it affects SIEVE and LRU almost equally. **Request rate
alone is not SIEVE-specific.** What is SIEVE-specific is the clock coupling in 4.1: the hand's
speed is set by the neighbour's eviction volume (object sizes and churn), not just by request
rates.

## 5. Design: SIEVE-MT (`libCacheSim/cache/eviction/SieveMT.c`; prototype in `src/mtsim.cpp`)

- **Per-tenant hands.** Each tenant t has its own SIEVE queue and hand (a plain `Sieve`
  sub-cache), so tenant t's objects are judged only against tenant t's own insertions. Hits are
  unchanged: SIEVE's bit is set, and nothing moves.
- **Shared capacity.** There is one capacity C. On overflow, a victim tenant v is chosen and v's
  own hand evicts one object (ordinary SIEVE eviction inside v's queue).
  - `fair`: v = argmax over tenants of used_t / (C/K), i.e. max-min fair share. A tenant that does
    not need its share leaves it to the others (work-conserving).
  - `utility`: each tenant keeps a small FIFO ghost of recently evicted keys (ghost = 0.25 × C/K
    bytes, decayed hit counters). v is the tenant with the lowest ghost hits per ghost byte among
    tenants above a floor of f × C/K (f = 0.5). If no tenant is above its floor, the fair rule
    applies.
    - This trades a little fairness for efficiency: capacity flows to tenants whose evicted
      objects are being re-requested, but no tenant can be pushed below f × C/K.
  - `static`: tenant t never exceeds C/K. This is the private-partition reference.
- **Cost.**
  - Per object: SIEVE's visited bit. Nothing new.
  - Per tenant: head, tail and hand pointers, a byte counter, and in `utility` mode a ghost of
    about 0.25 × C/K bytes worth of keys.
  - Per eviction: an O(K) victim choice; K ≤ 8 here.
- **Why this is still SIEVE.** Within a tenant, eviction is exactly SIEVE: lazy promotion and quick
  demotion on that tenant's own clock. SIEVE-MT changes only *whose* hand moves, which is what
  §4.1 showed matters.

**Prototype results (`src/mtsim.cpp`, before the common benchmark):**
- 26+50 at 1%: `fair` gives cluster 26 a miss ratio of 0.1129, against 0.1135 in a private
  partition, so its harm falls from 42 points to zero. Overall miss ratio is 0.4394, the best of
  shared SIEVE, partitioned SIEVE and the guard. `utility` reaches 0.4343 overall.
- 26+42 at 10%, `utility` f = 0.5: worst harm 39.4 → 13.5 pts, overall miss 0.140 → 0.145.
- 6+16 at 10%, `utility`: overall miss 0.2606, better than shared SIEVE's 0.288.
- `fair` equals partitioned when every tenant demands its full share, which is expected.

## 6. Common benchmark against all baselines and competitors

(Numbers: `results/tables/mt_summary.csv`, `mt_all_runs.csv`, `mt_{utility,utility75,fair}_vs_each.csv`,
`results/bench_summary.md`. Figures: `figures/bench_mt_pareto.png`, `figures/cmp_mt_harm_{0.01,0.1}.png`.)

**Setup.**
- Everything runs inside the authors' libCacheSim (`bin/bench`).
- **Mixes:** all 28 tenant pairs plus the 8-tenant mix. **Sizes:** 1% and 10% of the merged
  footprint. That gives 58 points per algorithm.
- **Shared-cache competitors:** the SIEVE paper's 12 baselines and 6 SIEVE extensions; Randomized
  SIEVE is dropped here because it runs about 15× slower.
- **Ours:** SIEVE-MT `fair`, SIEVE-MT `utility` (floor f = 0.5, plus f = 0.75 as a sensitivity
  point), and the guard v1.
- **Reference:** SIEVE in private 1/K partitions.
- Harm is measured against that same private-partition reference for every algorithm.

### 6.1 Overall (58 points)

| algorithm | mean overall miss | mean worst-tenant harm (pp) | median | max |
|---|---|---|---|---|
| LHD | **0.1891** | 3.68 | 0.73 | 35.1 |
| TinyLFU | 0.2118 | 7.11 | 4.05 | 55.9 |
| **SIEVE-MT utility f=0.5 (ours)** | **0.2133** | 3.92 | 1.57 | 30.5 |
| S3-FIFO | 0.2138 | 7.02 | 3.46 | 55.5 |
| **SIEVE-MT utility f=0.75 (ours)** | 0.2210 | **1.64** | 0.75 | **12.8** |
| GhostSIEVE | 0.2215 | 7.09 | 3.61 | 55.4 |
| SIEVE | 0.2285 | 8.86 | 3.79 | 56.2 |
| SIEVE + guard v1 (ours) | 0.2311 | 6.62 | 2.86 | 40.8 |
| **SIEVE-MT fair (ours)** | 0.2336 | **0.01** | 0.00 | 0.46 |
| private partitions (SIEVE) | 0.2352 | 0 | 0 | 0 |
| LRU | 0.2511 | 9.09 | 5.39 | 54.8 |

All 24 rows are in `mt_summary.csv`.

### 6.2 Head to head: SIEVE-MT vs each shared algorithm (58 points)

| vs | **utility f=0.5**: rel. miss reduction (better / worse) | harm reduction pp (fairer / less fair) | **fair**: rel. miss reduction | harm reduction pp |
|---|---|---|---|---|
| SIEVE | **+9.3%** (37 / 21) | **+4.9** (42 / 16) | −1.5% (28 / 30) | **+8.9** (54 / 3) |
| SIEVE-k | +9.1% (37 / 21) | +5.7 (43 / 14) | −1.8% | +9.6 (56 / 0) |
| GhostSIEVE | +7.1% (35 / 23) | +3.2 (38 / 20) | −3.9% | +7.1 (51 / 4) |
| LRU | **+18.2%** (53 / 5) | +5.2 (45 / 12) | +9.5% (39 / 19) | +9.1 (54 / 2) |
| S3-FIFO | +3.5% (29 / 29) | +3.1 (38 / 20) | −7.9% | +7.0 (45 / 12) |
| TinyLFU | +1.7% (25 / 32) | +3.2 (36 / 22) | −10.2% | +7.1 (49 / 7) |
| LHD | −13.9% (9 / 49) | −0.2 (23 / 31) | −28.0% | +3.7 (37 / 15) |

**Reading the results.**

- **SIEVE-MT utility makes SIEVE both more efficient and fairer at once.**
  - Against shared SIEVE: 9.3% lower overall miss ratio and 4.9 pp less worst-tenant harm.
  - It beats every SIEVE extension and every SIEVE-paper baseline except LHD on efficiency, and
    every shared algorithm except LHD on fairness.
  - The worst tenant's harm is capped at 30.5 pp (f = 0.5) or 12.8 pp (f = 0.75). Every shared
    policy reaches 35–56 pp on its worst mix.
- **The floor is a fairness/efficiency knob.** f = 0.75 has lower mean harm than LHD (1.64 vs 3.68
  pp) and a third of LHD's maximum (12.8 vs 35.1). It still has a lower miss ratio than SIEVE, LRU
  and every SIEVE extension.
- **SIEVE-MT fair gives near-perfect isolation (max harm 0.46 pp) and keeps sharing's efficiency.**
  It beats private partitions on overall miss ratio (0.2336 vs 0.2352), since unused shares are
  lent out. It stays within 1.5% of shared SIEVE while being fairer on 54 of 58 points.
- **The 8-tenant mix is where sharing hurts most.** At 1% of the footprint, every shared policy
  harms one tenant by 35–51 pp:

  | | worst-tenant harm (pp) | overall miss |
  |---|---|---|
  | LHD | 35.1 | 0.171 |
  | TinyLFU | 37.9 | 0.201 |
  | GhostSIEVE | 48.9 | – |
  | S3-FIFO | 49.2 | – |
  | SIEVE | 49.7 | 0.224 |
  | LRU | 50.8 | – |
  | **SIEVE-MT utility f=0.75** | **12.8** | 0.222 |

  At 10%:

  | | overall miss | worst-tenant harm (pp) |
  |---|---|---|
  | SIEVE | 0.099 | 12.5 |
  | **SIEVE-MT utility f=0.5** | **0.068** | 3.8 |
  | **SIEVE-MT utility f=0.75** | **0.068** | 1.1 |
  | LHD | 0.064 | 4.2 |

  SIEVE-MT utility is second only to LHD on miss ratio and fairer than LHD.
- **The guard v1 is dominated** by SIEVE-MT on both axes, as §4.1 predicted.
- **Where utility f=0.5 hurts.** In two pairs at 10% (6+26: 25 pp; 16+26: 17.8 pp), the floor lets
  the low-utility tenant be squeezed to half its share. Raising the floor to 0.75 cuts these
  sharply (max over all points 12.1 pp at 10%).

**Honest limits.**
- LHD, a learned policy with per-object statistics, remains more efficient overall.
- Across all 58 points, SIEVE-MT's per-tenant SIEVE is at parity with S3-FIFO and TinyLFU on
  efficiency, not ahead (f = 0.5: +3.5% and +1.7% relative, about half the points each way), but
  much fairer than both.
- A natural next step is composing SIEVE-MT with an eviction-side extension inside each tenant,
  as done for contribution 1 with GhostSIEVE.
