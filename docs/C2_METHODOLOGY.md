# Contribution 2 methodology: SIEVE in multi-tenant (shared) caches

## Setting

Production cache clusters are often shared by several services (tenants). SIEVE has one
global hand, so tenants are coupled through it: every insertion by any tenant moves the hand,
and the hand clears visited bits regardless of who owns the object. We measure how sharing a
SIEVE cache affects each tenant, compared with LRU and with static partitioning, and then
evaluate a tenant guard that keeps SIEVE's single queue.

## Multi-tenant replay (`src/mtsim.cpp`)

- **Tenants** are Twitter production clusters (the same 8 traces as contribution 1). A mix of K
  tenants is replayed by merging the K traces by timestamp (all start at t = 0), tagging each
  request with its tenant.
- **Keys are salted per tenant** (XOR with a per-tenant 64-bit constant), so tenants never share
  objects.
- **The window** is the shortest trace span in the mix, so every tenant is active for the whole
  run. For mixes containing cluster 6 or 16 this is about 1.6-1.7 h.
- **Warm-up:** the first 20% of the window (by time) is excluded from all metrics.
- **Replay semantics** (identical for every run):
  - TTLs ignored, as in the SIEVE paper, so effects come from eviction alone.
  - Demand fill.
  - The client's fill write after a read miss is not counted as reuse (`--fill-window 5`; see
    `docs/C2_EXPLORATION.md`, probe 3).
- **Cache size** is a fraction (1% or 10%) of the mix's merged footprint (unique bytes in the
  window).

## Configurations

| config | meaning |
|---|---|
| `lru-shared`, `sieve-shared` | one cache of C bytes shared by all tenants |
| `lru-partitioned`, `sieve-partitioned` | K separate caches of C/K bytes each (static equal partitioning: perfect isolation, no sharing) |
| `sieve-guard{g}` | shared SIEVE; each tenant has a guaranteed reservation of g x C/K bytes. While a tenant uses no more than its reservation, the hand passes over its objects without touching their visited bits |
| `lru-guard{g}` | the same guard applied to LRU (evict the least recent object of an unguarded tenant), as a control |

## Metrics (per tenant t, and overall)

- **Miss ratio** of tenant t's reads: m_t.
- **Sharing harm** h_t = m_t(shared) - m_t(partitioned). Positive means tenant t is worse off
  sharing the cache than with a private C/K slice (a noisy-neighbour victim). Negative means it
  benefits from sharing.
- **Worst-tenant harm** = max_t h_t (the fairness view). **Overall miss ratio** over all reads
  (the efficiency view).
- **Mean cache share** = time-averaged fraction of the cache held by tenant t.

## Validation of the harness

| check | result |
|---|---|
| `mtsim` with one tenant vs the validated `ttlsim` (same flags, cluster 26) | identical miss ratio for LRU (0.110004) and SIEVE (0.145544) |
| a tenant's miss ratio under `partitioned` (2 tenants, cap C) vs the same tenant alone with C/2 over the same window | identical for both tenants (0.151962, 0.162695) |
| the cache core after adding tenant tracking | still matches the authors' libCacheSim 30/30 (`validation/validate.sh`, `validation/validate_ttl.sh` with `TTLSIM=./bin/ttlsim`) |
