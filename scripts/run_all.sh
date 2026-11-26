#!/bin/bash
# Reruns every experiment in the report, in order. This takes several days on a laptop and about
# 100 GB of disk; run the steps one at a time if you only need some of them (see README.md).
# Results are appended to results/*.jsonl and runs that are already there are skipped, so you can
# stop and restart. To start a step from scratch, move its .jsonl file away first.
set -euo pipefail
cd "$(dirname "$0")/.."
# keep a Mac awake while this runs (no-op elsewhere)
command -v caffeinate >/dev/null && { caffeinate -i -w $$ & }
PY=.venv/bin/python

bash scripts/fetch_traces.sh
bash scripts/build_bench_traces.sh all

# validation against the authors' libCacheSim
bash validation/make_inputs.sh
bash validation/validate.sh     > validation/validation_results.csv
bash validation/validate_ttl.sh > validation/validation_ttl_results.csv

# contribution 1: our simulator's experiments, then the common libCacheSim benchmark
for mode in main sensitivity fillmodel diag; do $PY scripts/run_experiments.py $mode; done
$PY scripts/run_bench.py ttl
# contribution 2: characterization, then the benchmark
for mode in stats char guard; do $PY scripts/run_mt.py $mode; done
$PY scripts/run_rate.py
$PY scripts/run_bench.py mt
# contribution 3: shared caches with expiring data (the design probe with the rejected extra
# mechanisms T2-T5 is optional: $PY scripts/probe_c3.py)
$PY scripts/run_bench.py mtttl
# contribution 4: miss-path reaper parity, then multi-threaded throughput (needs an idle machine)
$PY scripts/probe_c4.py
SKIP_ASAN=${SKIP_ASAN:-1} bash scripts/run_conc.sh

# tables and figures
$PY scripts/analyze.py
$PY scripts/analyze_mt.py
$PY scripts/analyze_bench.py
$PY scripts/compare_plots.py
$PY scripts/analyze_c3.py results/bench_mtttl.jsonl --csv results/tables/mtttl_all_runs.csv > results/bench_mtttl_summary.txt
$PY scripts/paper_figs.py
echo "all done"
