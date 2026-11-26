# Contribution 1: TTL-aware SIEVE (SIEVE-TTL)

## Limitation of the original paper being addressed

SIEVE (Zhang et al., NSDI '24) is evaluated on miss ratio with every object treated as
never-expiring. Real web and key-value caches attach a **time-to-live (TTL)** to almost every
object: all 54 Twitter production clusters set TTLs, many of them from 60 seconds to a few hours.
The paper discusses TTLs in a single paragraph (§7.3, "TTL-friendliness"). It observes that
SIEVE keeps objects in insertion order, which "allows objects in TTL-partitioned caches,
e.g. Segcache, to be sorted by expiration time", but proposes and evaluates no mechanism.

When TTLs are combined with SIEVE's design, two problems appear that do not exist for LRU:

1. **Second chances for dead objects.** If an object was read after the hand last passed it
   and then expired, its visited bit is still set. When the hand reaches it, SIEVE clears the
   bit and *keeps* the object, so an object that can never produce another hit occupies memory
   for one more full sweep of the hand.
2. **Reclamation is paced by the hand.** With lazy expiry (Memcached and Redis remove an
   expired object only when someone asks for it, or through an extra mechanism), an expired
   object in SIEVE is reclaimed only when the hand reaches it. In LRU an expired object is
   never touched again, so it drifts toward the LRU tail and is evicted first. In SIEVE an
   object's position never changes, so expired objects stay scattered through the queue.

## Research question

> **RQ.** How much does lazy TTL expiry hurt SIEVE compared with LRU on production
> workloads? Can SIEVE's existing structures (the visited bit, the hand, and its
> insertion-ordered queue) be reused to reclaim expired objects with **no extra per-object
> metadata**? And how close does that get to an exact expiry index, which costs extra
> metadata per object?

Sub-questions:

- RQ1 (characterization): How large is the "TTL penalty" (the miss-ratio increase from lazy
  expiry) for SIEVE versus LRU, and how much memory do expired objects occupy?
- RQ2 (mechanism): Which part of the penalty comes from second chances to expired objects,
  and which from slow, hand-paced reclamation?
- RQ3 (design): Do two zero-metadata mechanisms close the gap?
  - **M1, an expiry-aware hand:** the hand evicts an expired object regardless of its visited bit.
  - **M2, a request-paced reaper:** a second cursor that examines `k` objects per request and
    removes expired ones.
- RQ4 (cost): What do the alternatives cost in metadata and CPU work: an exact expiry
  index (heap or TTL list, +16 B per object), a periodic full scan (Memcached-crawler style),
  and SIEVE-TTL?

## Hypotheses

- H1: Lazy expiry hurts SIEVE more than LRU, most visibly when the cache is around the size of
  the live (TTL-aware) working set, which is how production caches are provisioned.
- H2: M1 alone recovers most of the penalty at small and medium cache sizes, where the hand
  moves fast.
- H3: M1 + M2 matches an exact expiry index within a small margin, with zero extra metadata
  and about one object examined per request.

## Why this is novel (relative to the 74 citing works surveyed)

| Prior work | What it does with TTLs | Gap left for this project |
|---|---|---|
| SIEVE paper §7.3 | Remarks that insertion order could help TTL-partitioned caches | No mechanism, no evaluation |
| Segcache (Yang et al., NSDI '21) | TTL-bucketed segments with proactive expiry; replaces the eviction structure | Not SIEVE; requires a segment-structured store |
| Psyche (Chu, U. Toronto MASc thesis, 2025) | Predicts eviction vs. expiry to keep each object in one queue; built for LRU and LFU | **Explicitly lists extending to SIEVE as future work** |
| TTLs Matter (Sultan et al., EuroSys '24) | TTL-aware miss-ratio curves for cache *sizing* | Not eviction |
| Memcached LRU crawler / Redis active expiry | Background scanning or sampling of expired keys | Generic; never analyzed together with SIEVE's hand |
| SIEVE follow-ups (Randomized SIEVE, SR-Gadgets, Mobius, length-aware SIEVE, ...) | Scan resistance, concurrency, object size | None addresses TTL / expiry |

The contribution is therefore:

1. The first measurement showing SIEVE is uniquely vulnerable to lazy TTL expiry, with the
   mechanism explained, on 8 production Twitter clusters.
2. SIEVE-TTL, a zero-metadata fix that reuses SIEVE's own hand and queue.
3. An overhead-aware comparison against the standard expiry designs.

The reaper (M2) is close in spirit to Memcached's LRU crawler. The project does not claim
incremental crawling itself as new; the claims are the SIEVE-specific failure mode, M1, and
the combined design and evaluation.
