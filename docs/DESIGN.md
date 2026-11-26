# Design of SIEVE-TTL (contribution 1) and SIEVE-MT (contribution 2)

## Original SIEVE (as implemented in `NSDI24-SIEVE/libCacheSim/.../Sieve.c`)

```
on hit(x):     x.visited = 1                      # no list movement, no lock
on insert(x):  push x at head; x.visited = 0
evict():
    o = hand if hand else tail
    while o.visited:                              # second chance
        o.visited = 0
        o = o.prev if o.prev else tail            # move toward head, wrap to tail
    hand = o.prev
    remove o
```

Expiry in production caches (Memcached, Redis, Pelikan) is **lazy** by default: a request for
an expired key removes it and reports a miss. Optional background mechanisms reclaim
expired memory proactively.

## SIEVE-TTL

SIEVE-TTL keeps SIEVE's data structure unchanged: one insertion-ordered queue, one visited bit,
one hand. Each object needs an expiry timestamp, which every TTL-supporting cache stores anyway.
SIEVE-TTL adds no other per-object state.

### M1: expiry-aware hand (dead objects get no second chance)

```
evict():
    o = hand if hand else tail
    while True:
        if expired(o): break                      # M1: evict dead objects immediately,
        if not o.visited: break                   #     even if their visited bit is set
        o.visited = 0
        o = o.prev if o.prev else tail
    hand = o.prev
    remove o
```

Cost: one timestamp comparison per hand step. The object is already being read, so this adds
no memory access.

### M2: request-paced reaper (a second cursor)

```
per request, before serving it:
    repeat k times:
        if reaper is NULL: reaper = tail          # wrap
        x = reaper; reaper = x.prev
        if expired(x): remove x                   # (and fix the hand if it pointed at x)
```

- **Budget.** `k` objects per request (default 1). A full sweep therefore takes `N / k`
  requests for `N` resident objects. Work is bounded and spread evenly across requests;
  there is no stop-the-world scan.
- **Zone.** `all` (default) cycles over the whole queue. `survivor` cycles only over
  `[tail, hand)`, the objects the hand already spared this sweep. That region is where
  original SIEVE keeps dead objects longest. Both zones are evaluated.
- **Adaptive budget** (`--reap-max`, variant `sieve-ttl-adaptive`): each expired object
  found grants one extra step, up to `reap_max` (16) steps per request. Work is about
  1 + (objects reclaimed) per request: a regime with few expirations pays the minimum, and a
  burst of expirations is cleared quickly. The "keep going while it pays off" idea is the
  same one behind Redis's active-expiry loop, applied here to SIEVE's insertion-ordered queue
  instead of random sampling.
- **Interaction with the hand.** Removing an object the hand points at moves the hand to that
  object's predecessor, exactly as `Sieve_remove_obj` does for user deletes.

Memory cost: one pointer per cache (not per object). Concurrency: like SIEVE's hand, the
reaper runs on the eviction path's lock and never touches the hit path, so SIEVE's
lock-free hits are preserved.

### M3: refresh in place (added after the common benchmark)

Under lazy expiry, a request that finds an expired copy deletes it, and the refetched object is
inserted at the head as a **new, unvisited** object. For SIEVE this throws away exactly the
popularity evidence it relies on: the object was just requested. LRU is barely affected, because a
reinsertion goes to the head anyway.

M3 counts the request as a miss (the value had to be refetched) but refreshes the copy in place:
it gets the new expiry time and size, and its visited bit is set. Cost: none.

On the 16 MiB check trace, SIEVE goes 0.3530 → 0.3287 with M3 alone. LRU changes only
0.3279 → 0.3229 with refresh in place.

### M4: reap but remember (expiry ghost)

The benchmark showed that reaping can hurt. On some traces, expired keys are re-requested soon
after they expire, and removing them loses their history. On others (the cluster 50 leak), expired
objects are garbage and must be removed.

M4 keeps both benefits:
- an object removed **because it expired**, by the M2 reaper or the M1 hand, frees its bytes
  immediately;
- its key enters a bounded FIFO ghost of f × (number of cached objects) keys, with f = 0.25;
- a key that is reinserted while in the ghost is inserted as visited.

Cost: about 6 B per cached object at f = 0.25, against 16 B for an exact expiry index. Work is O(1)
per removal and per insert.

Four alternatives that instead decide *whether* to reap were evaluated and rejected: grace periods,
a sampled-ghost value estimate, a garbage-fraction trigger, and cold-only reaping
(`docs/C1_M4_REVISION.md`). They remain available as parameters, for reproducibility.

**Final SIEVE-TTL:** `sieveTTL` with `reap=1,refresh=1,ghost=0.25` (M1 on by default).

**Composition.** With `ghost=1,ghost-evict=1`, the same ghost also remembers ordinarily evicted
keys. That is GhostSIEVE's eviction idea, giving "SIEVE-TTL + GhostSIEVE" (§5.8 of the progress
report).

## Baselines implemented for comparison

| Policy | Expiry mechanism | Extra memory | CPU work |
|---|---|---|---|
| `lru` | lazy | 0 | 0 |
| `lru-proactive` | exact expiry index (min-heap keyed on expiry time) | +16 B/object (charged in the sensitivity runs) | about 1 heap op per write |
| `sieve` | lazy (original SIEVE) | 0 | 0 |
| `sieve-proactive` | exact expiry index | +16 B/object | about 1 heap op per write |
| `sieve-periodic` | full scan every P seconds (Memcached-crawler style) | 0 | N objects per P seconds |
| `sieve-m1` | M1 only (ablation) | 0 | 0 |
| `sieve-m2` | M2 only (ablation) | 0 | k objects per request |
| `sieve-ttl` | **M1 + M2** | **0** | k objects per request |

The 16 B figure for an exact index follows what Psyche reports for Proactive-TTL
(two list pointers per object). A heap needs a comparable index per object.


---

# SIEVE-MT: multi-tenant SIEVE (contribution 2)

Code: `libCacheSim/cache/eviction/SieveMT.c`. Prototype and characterization: `src/mtsim.cpp`.
Rationale and results: `docs/PROGRESS_REPORT_C2.md`.

**Problem.**
- In one shared SIEVE queue, the hand's sweep speed is set by the *aggregate* eviction volume.
- A neighbour with large objects or high churn sweeps the hand around quickly, so a slower
  tenant's objects lose their visited bits before they are re-read.
- A per-tenant reservation (guard v1, `SieveGuard.c`) protects the *quantity* of cache a tenant
  holds, but not the *quality* of what it keeps.

**Design.**

| element | behaviour |
|---|---|
| per-tenant hands | tenant t (top byte of the object id) has its own SIEVE queue and hand, a plain `Sieve` sub-cache. Its objects are judged only against its own insertions. Hits are unchanged |
| shared capacity | one capacity C. On overflow, a victim tenant v is chosen, and v's own hand evicts one object |
| `mode=fair` | v = argmax over t of used_t / (C/K): max-min fair and work-conserving |
| `mode=utility` | each tenant keeps a FIFO ghost of recently evicted keys (0.25 × C/K bytes; hit counters halved every 100k requests). v = the tenant with the fewest ghost hits per ghost byte among tenants holding more than f × C/K (floor f = 0.5; f = 0.75 is the fairer setting). If no tenant is above its floor, the fair rule applies |
| `mode=static` | tenant t never exceeds C/K: private partitions, used as the reference |

**Cost.**
- Per object: SIEVE's visited bit; nothing new.
- Per tenant: head, tail and hand pointers, a byte counter, and in `utility` mode a ghost.
- Per eviction: an O(K) victim choice.

**Parameters:** `sieve-mt` with `K=<tenants>,mode=fair|utility|static,floor=0.5,ghost=0.25`.
