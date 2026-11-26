# Traces (not stored in git)

| Directory | Made by | Contents | Size |
|---|---|---|---|
| `bin/` | `scripts/fetch_traces.sh` | prefixes of Twitter clusters 4, 6, 7, 16, 26, 29, 42, 50 as 23-byte records | 9.5 GB |
| `bench/` | `scripts/build_bench_traces.sh ttl` | single-cache TTL traces `cN.ttl.bin` (contributions 1 and 4) | 7 GB |
| `bench_mt/` | `scripts/build_bench_traces.sh mt` | 28 pairs + the all-8 mix, TTLs ignored (contribution 2) | 39 GB |
| `bench_mtttl/` | `scripts/build_bench_traces.sh mtttl` | the same 29 mixes with TTLs (contribution 3) | 39 GB |
| `quick/` | `scripts/quickstart.sh` | 4M-request prefixes of clusters 26 and 50, and their mix | < 1 GB |

Source: Twitter's production cache traces (Yang et al., OSDI '20),
<https://ftp.pdl.cmu.edu/pub/datasets/twemcacheWorkload/open_source/>. Each cluster's trace is
streamed and only a prefix is kept (40–80M requests, see `scripts/fetch_traces.sh`); the
statistics of every trace we built are in `results/*trace_stats.jsonl`.

Benchmark trace format (libCacheSim binary, `<IQII`): time u32 (seconds), object id u64 (the
tenant is in the top byte), size u32 (bytes), TTL u32 (seconds, 0 = none).
