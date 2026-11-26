#!/bin/bash
# Regenerates the two validation inputs (byte-identical to the ones used in the report):
#   validation/c52_sample.bin           1M requests of Twitter cluster 52, from the CSV shipped with libCacheSim
#   validation/xcheck_c26.{ttlsim,lcs}.bin  8M requests of cluster 26 with per-request TTLs (default 60 s)
# The second needs traces/bin/cluster26.bin (CLUSTERS=26 bash scripts/fetch_traces.sh).
set -euo pipefail
cd "$(dirname "$0")/.."
make -s bin/convert_twitter bin/make_xcheck_trace
awk 'BEGIN{FS=", "} NR>1 {print $1","$2",0,"$3",0,get,0"}' NSDI24-SIEVE/libCacheSim/data/twitter_cluster52.csv \
  | bin/convert_twitter validation/c52_sample.bin
if [ -s traces/bin/cluster26.bin ]; then
  bin/make_xcheck_trace traces/bin/cluster26.bin validation/xcheck_c26 8000000 60
else
  echo "skipping xcheck_c26: run 'CLUSTERS=26 bash scripts/fetch_traces.sh' first"
fi
