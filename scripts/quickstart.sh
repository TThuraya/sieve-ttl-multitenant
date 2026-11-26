#!/bin/bash
# A small end-to-end run (a minute or two, ~100 MB download) that checks your setup and shows each
# contribution on short prefixes of two Twitter clusters. Run ./setup.sh first.
#
# It downloads the first $LINES requests of clusters 26 and 50 into traces/quick/, builds one
# single-cache TTL trace per cluster and one shared-cache mix (26+50), runs SIEVE, LRU and our
# designs, and prints the miss ratios. Output: results/quickstart.jsonl.
# The numbers differ from the report (short prefixes, not the full traces); the ordering is the point.
set -euo pipefail
cd "$(dirname "$0")/.."
LINES=${LINES:-4000000}
BASE=https://ftp.pdl.cmu.edu/pub/datasets/twemcacheWorkload/open_source
B=NSDI24-SIEVE/libCacheSim/_build/bin/bench
[ -x "$B" ] && [ -x bin/make_bench_trace ] || { echo "run ./setup.sh first"; exit 1; }
mkdir -p traces/quick

for c in 26 50; do
  f=traces/quick/cluster$c.bin
  if [ ! -s "$f" ]; then
    echo "downloading the first $LINES requests of cluster $c"
    # curl stops with "Failure writing output" once head has enough lines; that is expected
    ( set +o pipefail; curl -s "$BASE/cluster$c.sort.zst" | zstd -dc 2>/dev/null | head -n "$LINES" | bin/convert_twitter "$f" )
    [ -s "$f" ] || { echo "download of cluster $c failed (check your connection to ftp.pdl.cmu.edu)"; rm -f "$f"; exit 1; }
  fi
done

echo "building benchmark traces"
: > traces/quick/stats.jsonl
bin/make_bench_trace traces/quick/c26.ttl.bin traces/quick/cluster26.bin --ttl 60 >> traces/quick/stats.jsonl
bin/make_bench_trace traces/quick/c50.ttl.bin traces/quick/cluster50.bin --ttl 900 >> traces/quick/stats.jsonl
bin/make_bench_trace traces/quick/26+50.bin traces/quick/cluster26.bin,traces/quick/cluster50.bin >> traces/quick/stats.jsonl

echo "running (a few minutes)"
.venv/bin/python scripts/quickstart.py
