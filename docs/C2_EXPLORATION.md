# Contribution 2: exploration log (candidate limitations tested before committing)

Each candidate was probed cheaply on the 8 Twitter traces at two cache sizes (1% and 10% of
the trace footprint), with **TTLs ignored**, as in the original SIEVE paper, so the effect is
attributable to eviction alone. Raw results are in `results/c2_probes/`; the simulator flags
are in `src/ttlsim.cpp` (`--corr-window`, `--corr-frac`, `--write-no-visit`,
`--write-visit-if-read`, `--fill-window`). None of these flags changes default behavior: the
regression check reproduces contribution 1 exactly.

## Probe 1: hand starvation without TTLs (rejected)

**Hypothesis.** Contribution 1's cluster 50 leak happened because SIEVE's hand never wrapped,
freezing the objects behind it. Without TTLs, frozen objects that have gone cold would also
waste space.

**Result.** Without TTLs, SIEVE beats or ties LRU on most trace/size points, consistent with the
paper. On cluster 50 the hand still never wraps, but SIEVE is within 3% of LRU (0.3757 vs 0.3656
at 10%). Starvation is only harmful when TTLs turn frozen objects into garbage, which
contribution 1 already fixes. **Not a separate limitation on these traces.**

## Probe 2: correlated references / correlation window (rejected; negative result)

**Hypothesis.** A burst of back-to-back accesses sets SIEVE's single visited bit and protects an
object for a whole sweep. Ignoring hits that come too soon after insertion (as Clock2Q+ does
inside S3-FIFO; LRU-K's "correlated reference period") should help.

| window | mean change vs SIEVE @1% | mean change @10% | traces improved (of 8) |
|---|---|---|---|
| 1 s after insertion | -9.2% (worse) | -0.5% | 3 at 1%, 4 at 10% |
| 10 s after insertion | -67% | -37% | 2 at 1%, 2 at 10% |
| position window, newest 1-25% of queue | -47% to -85% | -20% to -101% | 1-3 |

(Negative = higher miss ratio.) Some traces gain (cluster 7: -16%, cluster 29: -11% at 1-60 s),
but most lose heavily (cluster 16's miss ratio doubles).

**Why (a SIEVE-specific insight).** SIEVE's quick demotion means the hand mostly examines
*recently inserted* objects. A window over new objects therefore discards exactly the early
reuse SIEVE depends on. Correlated-reference filtering conflicts with SIEVE's design. It works
in Clock2Q+ because there a small probationary FIFO absorbs new objects.

## Probe 3: should a write count as reuse? (mostly a replay artifact)

**Hypothesis.** In key-value caches, a `set` may not predict a future read, so only reads
should set the visited bit.

**First result (naive replay).** Reads-only helped SIEVE on 6/8 traces (up to -10.3%) but hurt
clusters 26 and 50 (+30%, +34%). LRU was almost unaffected.

**Artifact found.** Under demand fill, a read miss inserts the object, and then the client's own
fill `set` (the next trace record for that key) counts as a hit that sets the visited bit. A
real look-aside cache would simply insert on that `set`. When the first write within 5 s of a
read-miss insert is modelled as the fill (`--fill-window 5`), the remaining question (do
*genuine updates* predict reads?) moves SIEVE's miss ratio by only 0-3% on 7 traces (-7.2% on
one). **Not a strong contribution.**

**Consequence for contribution 1.** Contribution 1's experiments used the naive replay, which
double-counts the fill write. Its key comparisons are being re-run under the fill model
(`results/robustness_fillmodel.jsonl`, `python3 scripts/run_experiments.py fillmodel`) to check
whether its conclusions hold.

## Takeaway

Three cheap probes ruled out three directions. This is recorded so the progress report can show
that alternatives were considered, and why they were rejected, with data.
