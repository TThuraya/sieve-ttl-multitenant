# SIEVE for expiring and shared caches

Course project extending **SIEVE** (Zhang et al., *SIEVE is Simpler than LRU*, NSDI '24) to two
situations the paper does not test: cached items that **expire** (TTLs), and caches **shared by
several applications** (tenants). Every experiment runs inside the SIEVE authors' own simulator,
libCacheSim, on production Twitter cache traces.

| | Contribution | Code |
|---|---|---|
| 1 | **SIEVE-TTL**: expiry handling. The hand evicts expired items first, a cleaner pointer removes expired items as requests arrive, an expired item that is asked for again is refreshed in place, and a small memory of expired keys keeps returning keys popular | `SieveTTL.c` (libCacheSim, via our patch); `src/ttlsim.cpp` (our own simulator) |
| 2 | **SIEVE-MT**: one queue and hand per tenant over shared space, with a fair or a utility rule for which tenant gives up space | `SieveMT.c` |
| 3 | **SIEVE-MT-TTL**: both together (SIEVE-TTL inside every tenant of SIEVE-MT) | `SieveMT.c` with `ttl=1` |
| 4 | **Miss-path cleaner**: the cleaner runs only on misses, so hits stay lock-free and SIEVE keeps its multi-core speed | `SieveTTL.c` with `reap-on=miss`; `src/conc_bench.cpp` (multi-threaded cache) |

The full write-up is [paper/main.pdf](paper/main.pdf) (LaTeX source in [paper/](paper)).

## Main results

All from [results/](results), the same numbers as in the report.

| Test | Original SIEVE | Ours |
|---|---|---|
| Expiring data, 8 traces × 4 cache sizes (32 tests), mean miss ratio | 0.350 (27% more misses than LRU) | **0.278** with SIEVE-TTL: 17.6% fewer misses, better on 31 of 32 tests |
| Shared caches with expiring data, 29 mixes × 2 sizes (58 tests), mean miss ratio | 0.179 | **0.142** with SIEVE-MT-TTL: 18.3% fewer misses, better on 55 of 58 |
| Same tests, worst extra misses for one tenant from sharing | 50.8 pp | **29.7 pp** (utility mode), **0.06 pp** (fair mode) |
| Throughput at 4 threads, million requests/s | 24–33 (SIEVE without expiry handling) | expiry handling on every request: 4–7; **miss-path cleaner: 19–28**, 4.4–5.9× faster, same miss ratio (within 1%) |

## Repository layout

```
setup.sh                      one-time setup: fetch the authors' code, apply our patch, build everything
libcachesim/sieve_extensions.patch
                              all our changes to libCacheSim: SieveTTL.c, SieveMT.c, SieveGuard.c,
                              SieveVariants.c (SIEVE extensions from the literature), ARC_SIEVE.c,
                              TwoQ_SIEVE.c, the benchmark driver bin/bench/main.c, and 6 bug fixes
src/                          our standalone tools (C++17)
  ttlsim.cpp                  trace-driven simulator for contribution 1 (validated 30/30 against libCacheSim)
  mtsim.cpp                   multi-tenant driver built on ttlsim (contribution 2 characterization)
  conc_bench.cpp              multi-threaded cache for the contribution 4 throughput runs
  convert_twitter.cpp         Twitter trace CSV -> 23-byte binary records
  make_bench_trace.cpp        builds the libCacheSim benchmark traces and shared-cache mixes
  make_xcheck_trace.cpp       builds the TTL cross-check trace
scripts/
  quickstart.sh, quickstart.py   small end-to-end run (start here)
  fetch_traces.sh             download the Twitter traces
  build_bench_traces.sh       build the benchmark traces and mixes
  run_bench.py                the common benchmark inside libCacheSim (modes: ttl, mt, mtttl)
  run_experiments.py          contribution 1 experiments with ttlsim
  run_mt.py, run_rate.py      contribution 2 characterization with mtsim
  probe_c3.py, probe_c4.py    contribution 3 design probe; contribution 4 miss-path cleaner parity
  run_conc.sh                 contribution 4 throughput
  probe_sievettl*.py          design probes for SIEVE-TTL variants
  analyze*.py, compare_plots.py, paper_figs.py   tables, figures, and the report's numbers
  run_all.sh                  every step above, in order
validation/                   cross-checks of our simulator against the authors' libCacheSim
results/                      every raw result (.jsonl), CSV tables and summaries used in the report
figures/                      analysis figures (PNG)
paper/                        the report (LaTeX source, figures, PDF)
docs/                         design, methodology, benchmark details and progress reports
traces/                       downloaded and built traces (not in git, see traces/README.md)
```

## Requirements

- **macOS** (what we used: Apple M4, macOS 26.4, Apple clang 17) or **Linux**. On **Windows**, use
  [WSL2](https://learn.microsoft.com/windows/wsl/install) with Ubuntu and follow the Linux steps.
  We only tested macOS; the Linux steps use the same tools and should work.
- Packages:
  - macOS (Homebrew): `brew install cmake pkg-config argp-standalone glib zstd`, plus the Xcode command line tools (`xcode-select --install`)
  - Ubuntu / WSL2: `sudo apt install build-essential cmake pkg-config libglib2.0-dev libzstd-dev zstd curl git python3-venv`
- Python 3.9 or newer (setup installs numpy and matplotlib into `.venv/`).
- Disk: under 1 GB for the quick start; about **100 GB** for every trace of the full reproduction
  (9.5 GB downloaded traces, 7 GB single-cache traces, 2 × 39 GB shared-cache mixes).
- Memory: 16 GB is enough (we used 16 GB, with 3 to 6 runs in parallel).

## Quick start (2 minutes)

```bash
git clone https://github.com/TThuraya/sieve-ttl-multitenant.git
cd sieve-ttl-multitenant
./setup.sh
bash scripts/quickstart.sh
```

`setup.sh` clones the authors' code ([cacheMon/NSDI24-SIEVE](https://github.com/cacheMon/NSDI24-SIEVE))
at commit `0861f82`, applies our patch, and builds libCacheSim, our tools and a Python environment.
The quick start downloads the first 4 million requests of clusters 26 and 50, and runs SIEVE, LRU
and our designs on them. Expected output (exact numbers on any machine):

```
Single cache with expiring data: miss ratio (lower is better)
                                  c26 @10%  c26 @50%  c50 @10%  c50 @50%
  LRU                                0.696     0.462     0.827     0.557
  SIEVE                              0.668     0.588     0.962     0.882
  Expiry handling (SIEVE-TTL)        0.658     0.544     0.874     0.563

Shared cache, clusters 26 + 50 at 10% of peak live data
                                  overall     c26     c50  worst harm (pp)
  SIEVE (one shared cache)          0.629   0.528   0.938             39.8
  Expiry handling only              0.317   0.166   0.774              3.7
  Per-tenant hands only             0.335   0.131   0.954              5.5
  Both (utility mode)               0.293   0.129   0.787              0.0
  Both (fair mode)                  0.293   0.129   0.787              0.0
  Private slices (reference)        0.321   0.129   0.899              0.0
```

These are short prefixes, so the numbers differ from the report, but the pattern is the same:
on cluster 50 SIEVE fills with expired items (0.882 at half size, against 0.563 with expiry
handling), and sharing one SIEVE cache costs cluster 26 about 40 extra percentage points of
misses, which our designs remove.

## Reproducing the full results

`bash scripts/run_all.sh` runs everything below in order. In total it is several days of compute
on a laptop, so you will usually run only the steps you need. Every runner appends to
`results/*.jsonl` and skips runs that are already there, so it can be stopped and restarted; the
results we got are already in `results/`, so **move a file away first if you want to rerun that
step from scratch**, or compare your new lines with ours.

**1. Traces** (about 10 minutes to download; 95 GB in total once built)

```bash
bash scripts/fetch_traces.sh                    # traces/bin/clusterN.bin, clusters 4 6 7 16 26 29 42 50
bash scripts/build_bench_traces.sh ttl          # 8 single-cache traces (contributions 1 and 4)
bash scripts/build_bench_traces.sh mt           # 29 shared-cache mixes, TTLs ignored (contribution 2)
bash scripts/build_bench_traces.sh mtttl        # 29 shared-cache mixes with TTLs (contribution 3)
```

Use `CLUSTERS="26 50"` with `fetch_traces.sh` to download only some clusters.

**2. Experiments**

| Report section | Command | Output | Compute |
|---|---|---|---|
| C1: our simulator (TTL penalty, expired memory, ablation) | `.venv/bin/python scripts/run_experiments.py main` (also `sensitivity`, `fillmodel`, `diag`) | `results/main.jsonl`, … | hours |
| C1: benchmark vs every baseline (32 tests) | `JOBS=6 .venv/bin/python scripts/run_bench.py ttl` | `results/bench_ttl.jsonl` | ~17 CPU-hours |
| C2: characterization | `.venv/bin/python scripts/run_mt.py stats` (then `char`, `guard`), `scripts/run_rate.py` | `results/mt_*.jsonl` | hours |
| C2: benchmark (58 tests) | `JOBS=6 .venv/bin/python scripts/run_bench.py mt` | `results/bench_mt.jsonl` | ~7 CPU-hours |
| C3: benchmark (58 tests) | `JOBS=3 .venv/bin/python scripts/run_bench.py mtttl` | `results/bench_mtttl.jsonl` | ~36 CPU-hours |
| C4: miss-path cleaner, miss ratio parity | `.venv/bin/python scripts/probe_c4.py` | `results/c4_missreap.jsonl` | hours |
| C4: throughput (idle machine) | `SKIP_ASAN=1 bash scripts/run_conc.sh` | `results/c4_throughput.jsonl` | ~1 hour |

`JOBS` is the number of runs in parallel; the shared-cache mixes need more memory per run.

**3. Tables and figures**

```bash
.venv/bin/python scripts/analyze_bench.py      # results/bench_summary.md, figures/bench_*.png
.venv/bin/python scripts/compare_plots.py      # results/tables/*.csv, figures/cmp_*.png
.venv/bin/python scripts/analyze_c3.py results/bench_mtttl.jsonl --csv results/tables/mtttl_all_runs.csv > results/bench_mtttl_summary.txt
.venv/bin/python scripts/paper_figs.py         # paper/figures/*.pdf, paper/generated/*.tex
```

## Will my numbers match?

**Miss ratios: yes, exactly.** They come from replaying a fixed trace through a deterministic
simulator, so they do not depend on the machine or operating system. We checked this by building
the repository from scratch with `setup.sh` and rerunning 17 of the report's runs (baselines and
all four contributions, single and shared caches): every miss ratio matched the stored result
exactly. The rebuilt traces and validation inputs are byte-identical to ours, and the analysis
scripts regenerate the stored tables and the report's numbers exactly.

**Throughput (requests per second): no.** It depends on the CPU, the number of cores and the
operating system's locks (`os_unfair_lock` on macOS, `std::mutex` elsewhere), so only compare the
ratios between policies on the same machine, not the absolute numbers.

## Using our algorithms directly

libCacheSim's `cachesim` (built by `setup.sh` in `NSDI24-SIEVE/libCacheSim/_build/bin/`) accepts our
algorithms by name, on any trace in libCacheSim's binary format (`time u32, id u64, size u32, ttl u32`):

```bash
cachesim trace.bin binary sieveTTL 16mb -t "format=<IQII, time-col=1, obj-id-col=2, obj-size-col=3, ttl-col=4" -e "reap=1,refresh=1,ghost=0.25"
```

```bash
cachesim mix.bin binary sieve-mt 16mb -t "format=<IQII, time-col=1, obj-id-col=2, obj-size-col=3, ttl-col=4" -e "K=2,mode=utility,floor=0.5,ttl=1"
```

Parameters are documented at the top of each file in the patch. The benchmark driver
`bench TRACE ALGO CACHE_BYTES [PARAMS|-] [ADMISSION|-] [WARMUP_FRAC] [NAME]` prints overall and
per-tenant miss ratios as JSON.

## Validation

```bash
bash validation/make_inputs.sh      # regenerates the two validation traces (needs cluster 26 for the second)
bash validation/validate.sh         # FIFO/LRU/SIEVE: our ttlsim vs libCacheSim on Twitter cluster 52
bash validation/validate_ttl.sh     # SIEVE and SIEVE-TTL with TTLs: ttlsim vs libCacheSim on cluster 26
```

Our results are in `validation/validation_results.csv` and `validation/validation_ttl_results.csv`.

## Documentation

| Document | Contents |
|---|---|
| [docs/DESIGN.md](docs/DESIGN.md) | SIEVE-TTL (M1–M4), SIEVE-MT, and the baselines |
| [docs/METHODOLOGY.md](docs/METHODOLOGY.md), [docs/C2_METHODOLOGY.md](docs/C2_METHODOLOGY.md) | simulator, validation, traces, metrics |
| [docs/BENCHMARK.md](docs/BENCHMARK.md) | the common benchmark: competitors, expired-item audit, the 6 libCacheSim bug fixes |
| [docs/PROGRESS_REPORT.md](docs/PROGRESS_REPORT.md), [docs/PROGRESS_REPORT_C2.md](docs/PROGRESS_REPORT_C2.md), [docs/PROGRESS_REPORT_C3.md](docs/PROGRESS_REPORT_C3.md) | detailed reports per contribution |
| [docs/C1_M4_REVISION.md](docs/C1_M4_REVISION.md), [docs/C2_EXPLORATION.md](docs/C2_EXPLORATION.md) | design alternatives we tried and rejected |
| [docs/PROPOSAL.md](docs/PROPOSAL.md) | the original proposal |

Some of these documents were written while the work was in progress, so they mention build
directories such as `_build_ttl2` or `_build_c3`; in this repository there is a single build,
`NSDI24-SIEVE/libCacheSim/_build`, made by `setup.sh`.

## Credits and license

- SIEVE and libCacheSim are by Juncheng Yang, Yazhuo Zhang and colleagues: the paper's code is
  [cacheMon/NSDI24-SIEVE](https://github.com/cacheMon/NSDI24-SIEVE) (Apache-2.0), which contains
  libCacheSim (GPL-3.0). It is downloaded by `setup.sh`, not copied here.
- The traces are Twitter's production cache traces (Yang et al., *A large scale analysis of
  hundreds of in-memory cache clusters at Twitter*, OSDI '20), hosted by CMU PDL.
- Our patch modifies libCacheSim, so this repository is released under the **GPL-3.0** ([LICENSE](LICENSE)).
