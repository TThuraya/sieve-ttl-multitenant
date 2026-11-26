#!/bin/bash
# Builds the libCacheSim benchmark traces from traces/bin/clusterN.bin (run scripts/fetch_traces.sh first).
#
#   bash scripts/build_bench_traces.sh ttl     # 8 single-cache TTL traces  -> traces/bench/        (~7 GB)
#   bash scripts/build_bench_traces.sh mt      # 29 shared-cache mixes, TTLs ignored -> traces/bench_mt/   (~39 GB)
#   bash scripts/build_bench_traces.sh mtttl   # 29 shared-cache mixes with TTLs     -> traces/bench_mtttl/ (~39 GB)
#   bash scripts/build_bench_traces.sh all
#
# Mixes: all 28 pairs of the 8 clusters plus the all-8 mix. Each trace's statistics (window, reads,
# footprint, peak live bytes; the benchmark sizes caches from them) are appended to
# results/*_trace_stats.jsonl. Existing traces are skipped.
set -euo pipefail
cd "$(dirname "$0")/.."
[ -x bin/make_bench_trace ] || make -s bin/make_bench_trace
CL=(4 6 7 16 26 29 42 50)
PAR=${PAR:-4}

mixes() {
  for ((i = 0; i < ${#CL[@]}; i++)); do for ((j = i + 1; j < ${#CL[@]}; j++)); do echo "${CL[i]}+${CL[j]}"; done; done
  echo "4+6+7+16+26+29+42+50"
}
inputs() { local s=""; for c in $(echo "$1" | tr '+' ' '); do s="$s${s:+,}traces/bin/cluster$c.bin"; done; echo "$s"; }
# TTL given to reads of keys never written in the window: each cluster's median write TTL
# (results/trace_stats_part*.jsonl) for the single-cache traces; the mixes use make_bench_trace's
# default of 3600 s, as in the report
median_ttl() { case $1 in 4) echo 300;; 6) echo 543;; 7) echo 6501;; 16|29) echo 3600;; 26) echo 60;; 42) echo 600;; 50) echo 900;; esac; }
throttle() { while [ "$(jobs -r | wc -l)" -ge "$PAR" ]; do sleep 1; done; }

build() {  # kind dir stats_file flags...
  local kind=$1 dir=$2 stats=$3; shift 3
  mkdir -p "$dir"
  local list; if [ "$kind" = ttl ]; then list="${CL[*]}"; else list=$(mixes); fi
  for m in $list; do
    local out in extra=()
    if [ "$kind" = ttl ]; then out=$dir/c$m.ttl.bin; in=traces/bin/cluster$m.bin; extra=(--ttl "$(median_ttl "$m")")
    else out=$dir/$m.bin; in=$(inputs "$m"); fi
    [ -f "$out" ] && continue
    throttle
    bin/make_bench_trace "$out" "$in" ${extra[@]+"${extra[@]}"} "$@" >> "$stats" &
  done
  wait
}

case "${1:-}" in
  ttl)   build ttl traces/bench results/bench_trace_stats.jsonl ;;
  mt)    build mix traces/bench_mt results/bench_mt_trace_stats.jsonl --ignore-ttl ;;
  mtttl) build mix traces/bench_mtttl results/bench_mtttl_trace_stats.jsonl ;;
  all)   "$0" ttl; "$0" mt; "$0" mtttl ;;
  *) echo "usage: $0 ttl | mt | mtttl | all"; exit 1 ;;
esac
