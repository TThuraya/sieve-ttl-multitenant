# Methodology

## Simulator

`src/ttlsim.cpp` is a single-file, trace-driven cache simulator written for this project.
A separate simulator was needed because the libCacheSim snapshot in the SIEVE artifact
(`NSDI24-SIEVE/libCacheSim`) cannot run TTL experiments as-is:

- `cache_insert_base` ignores a request's own TTL (it only applies `default_ttl`).
- `cache_find_base` dereferences a NULL pointer after removing an expired object
  (`cache_obj = NULL; ... cache_obj->misc...`).
- It has no hooks for the metrics this study needs: bytes held by expired objects over time,
  and work done by each expiry mechanism.

**Validation against the authors' code.** In `fill-on-miss` mode, with no TTLs, ttlsim reproduces
libCacheSim's `cachesim` (built from the SIEVE artifact) *exactly*: object and byte miss ratio,
to 4 decimals, for FIFO, LRU and SIEVE at 6 cache sizes on the Twitter cluster52 sample shipped
with libCacheSim (18/18 identical). See `validation/validate.sh` and
`validation/validation_results.csv`. The SIEVE code path mirrors `Sieve.c` line for line
(hand start, wrap, and the post-eviction and post-removal hand position).

## Traces

Production traces from Twitter's in-memory caches (Yang et al., OSDI '20;
https://github.com/twitter/cache-trace). Each row has a timestamp, key, key size, value size,
operation and TTL. The 1M-row samples in that repository cover only 1-11 minutes, too short
for TTLs to expire. Instead, a prefix of each full trace is streamed from CMU PDL
(`scripts/fetch_traces.sh`) and converted to a 23-byte binary record (`src/convert_twitter.cpp`;
keys are hashed with 64-bit FNV-1a).

**Selection.** Clusters whose per-cluster statistics (`stat/2020Mar.md`) show TTLs from
minutes to a few hours, and a TTL-aware working set much smaller than the TTL-oblivious
one. The prefix length was chosen so the trace covers several TTL periods.

| cluster | requests | span | reads | median TTL (p10-p90) | footprint | peak live bytes |
|---|---|---|---|---|---|---|
| 4 | 80 M | 7.4 h | 92% | 300 s (60 s-4 h) | 1.97 GB | 247 MB |
| 6 | 60 M | 1.6 h | 97% | 543 s (492-595 s) | 448 MB | 172 MB |
| 7 | 60 M | 11.5 h | 81% | 1.8 h (1.6-2.0 h) | 5.64 GB | 2.14 GB |
| 16 | 60 M | 1.7 h | 90% | 1 h | 258 MB | 183 MB |
| 26 | 40 M | 44.6 h | 71% | 60 s (60-600 s) | 3.21 GB | 59 MB |
| 29 | 60 M | 2.1 h | 86% | 1 h (1-2 h) | 3.16 GB | 2.05 GB |
| 42 | 60 M | 4.2 h | 93% | 600 s (300-600 s) | 952 MB | 834 MB |
| 50 | 25 M | 33.5 h | 48% | 900 s (900-1200 s) | 76.9 GB | 7.25 GB |

(Exact values are in `results/trace_stats_part*.jsonl`. "Peak live bytes" is the maximum,
over time, of the bytes of unexpired objects under an infinite cache.)

Limitation: clusters 16 and 29 cover fewer than two periods of their dominant TTL. They are
kept, but their results reflect a mostly-warming cache.

## Request semantics

- `get` / `gets`: a hit if the key is present and unexpired. A hit sets SIEVE's visited bit,
  or moves the object to the head in LRU. An expired key is removed (lazy expiry) and counts
  as a miss. **A read miss inserts the object (demand fill)**, as in libCacheSim and the
  SIEVE paper's evaluation. Its TTL is the TTL of the key's most recent write, or the trace's
  median TTL if the key has not been written yet. Its size is the size from the request, or
  the key's last written size when the trace records value size 0.
- `set`, `add`, `replace`, `cas`, `append`, `prepend`: upsert. The TTL is taken from the
  request (`0` means never expires). A write to a present object counts as an access (visited
  bit, or move to head), keeps its queue position in SIEVE, and updates its size and expiry.
- `incr` / `decr`: update in place if present (memcached fails them on a missing key).
- `delete`: remove if present.
- Object size = key size + value size. Capacity is in bytes. Per-object metadata is not
  charged in the main runs. The sensitivity runs charge 48 B per object for every policy,
  plus 16 B per object for the expiry index.

### Discarded alternative: write-only fill (recorded for transparency)

The first grid used "write-allocate only" semantics: a read miss did not insert, and only the
trace's own writes filled the cache, mimicking a look-aside client. It was abandoned after a
sanity check failed. On cluster 6 at 0.25x, removing expired objects *later* gave *lower* miss
ratios than removing them exactly on time:

| policy | miss ratio |
|---|---|
| exact index | 0.4832 |
| periodic scan, 1 s | 0.4832 (identical, so the index is not buggy) |
| periodic scan, 10 s | 0.4282 |
| periodic scan, 60 s | 0.4572 |

The cause is a replay artifact. When the simulated cache evicts an object that production
kept, that key's reads miss until production happened to rewrite it, which can be up to a full
TTL later. So miss ratio becomes dominated by *when* hot keys are evicted relative to their
production rewrite, not by eviction quality. Under demand fill the same experiment is monotonic
(exact index 0.2390 < SIEVE-TTL 0.2394 < periodic 10 s 0.2397 < lazy SIEVE 0.2401), and SIEVE
beats LRU (0.2562) as in the original paper. The partial write-only results are kept in
`results/discarded_write_allocate/` and are not used in any conclusion.

## Cache sizes

Cache size is expressed as a fraction of each trace's **peak live bytes** (the TTL-aware working
set): 0.1, 0.25, 0.5, 0.75, 1.0, 1.5. A size at or above 1.0 is how production in-memory
caches are typically provisioned. At these sizes, a cache with perfect expiry needs no
capacity evictions, so any extra misses are caused purely by expired objects taking memory.

## Metrics (requests in the first 20% of each trace are warm-up and not measured)

| metric | definition |
|---|---|
| `miss_ratio` | read misses / reads (expired-on-read counts as a miss) |
| `byte_miss_ratio` | bytes of missed reads / bytes of reads |
| `mean_expired_frac` | time-averaged (per trace second) bytes of resident-but-expired objects / capacity, computed exactly with a Fenwick tree indexed by expiry second |
| `evict_live` | capacity evictions of objects that were still valid (the harm caused by wasted memory) |
| `second_chance_expired` | times original SIEVE's hand cleared the visited bit of an already-expired object and kept it |
| `hand_steps_per_req` | objects the SIEVE hand examined per request |
| `expiry_work_per_req` | objects examined by scan or reaper, or heap operations, per request |
| `extra_md_bytes_per_obj` | per-object metadata beyond SIEVE's own |

Derived:

- **TTL penalty** = miss ratio (lazy) - miss ratio (exact expiry index), for the same base
  policy and size.
- **Share of penalty closed** by a SIEVE variant V = (sieve - V) / (sieve - sieve-proactive),
  computed where the penalty exceeds 0.2 points.

## Reproducing

```
bash scripts/fetch_traces.sh                                  # ~10 GB of binary traces
clang++ -O2 -std=c++17 -o bin/ttlsim src/ttlsim.cpp
clang++ -O2 -std=c++17 -o bin/convert_twitter src/convert_twitter.cpp
for c in 4 6 7 16 26 29 42 50; do bin/ttlsim --trace traces/bin/cluster$c.bin --stats; done   # trace stats
python3 scripts/run_experiments.py main
python3 scripts/run_experiments.py sensitivity
.venv/bin/python scripts/analyze.py                   # results/summary.md + figures/
bash validation/validate.sh                           # libCacheSim cross-check (needs cmake, glib, argp-standalone)
```
