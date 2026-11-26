#!/bin/bash
# Downloads the Twitter production cache traces (Yang et al., OSDI '20) from CMU PDL and converts
# each to our 23-byte binary records (traces/bin/clusterN.bin). Only a prefix of each trace is
# streamed (it covers several TTL periods; see docs/METHODOLOGY.md), so nothing huge is stored.
#
#   bash scripts/fetch_traces.sh                 # all 8 clusters used in the report (~9.5 GB on disk)
#   CLUSTERS="26 50" bash scripts/fetch_traces.sh
#   LINES=2000000 CLUSTERS=26 bash scripts/fetch_traces.sh   # a small prefix, for quick tests
set -euo pipefail
cd "$(dirname "$0")/.."
BASE=https://ftp.pdl.cmu.edu/pub/datasets/twemcacheWorkload/open_source
mkdir -p traces/bin
# cluster -> number of lines used in the report
full_lines() { case $1 in 4) echo 80000000;; 6|7|16|29|42) echo 60000000;; 26) echo 40000000;; 50) echo 25000000;; *) echo 0;; esac; }
[ -x bin/convert_twitter ] || make -s bin/convert_twitter
for c in ${CLUSTERS:-4 6 7 16 26 29 42 50}; do
  n=${LINES:-$(full_lines "$c")}
  [ "$n" = 0 ] && { echo "unknown cluster $c (the report uses 4 6 7 16 26 29 42 50)"; exit 1; }
  out=traces/bin/cluster$c.bin
  if [ -z "${LINES:-}" ] && [ -s "$out" ]; then echo "cluster $c: already there (delete $out to fetch again)"; continue; fi
  echo "cluster $c: streaming $n lines"
  # curl stops with "Failure writing output" once head has enough lines; that is expected
  ( set +o pipefail; curl -s "$BASE/cluster$c.sort.zst" | zstd -dc 2>/dev/null | head -n "$n" | bin/convert_twitter "$out" ) &
done
wait
for c in ${CLUSTERS:-4 6 7 16 26 29 42 50}; do
  [ -s traces/bin/cluster$c.bin ] || { echo "download of cluster $c failed (check your connection to ftp.pdl.cmu.edu)"; exit 1; }
done
ls -l traces/bin
