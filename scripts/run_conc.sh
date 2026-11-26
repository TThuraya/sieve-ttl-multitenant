#!/bin/bash
# contribution 4: multi-threaded throughput (needs an otherwise idle machine).
# 4 traces (cache size = 1x peak live bytes for the high-hit-ratio clusters 6, 16, 42; 0.5x for
# cluster 4), 4 policies (+ miss-path reaper budgets k = 1, 2, 4), 1/2/4/8 threads, 20M requests,
# best of 3 repetitions. Output: results/c4_throughput.jsonl
cd "$(dirname "$0")/.."
OUT=results/c4_throughput.jsonl
make -s bin/conc_bench || exit 1
# safety check first: AddressSanitizer build, 4 threads, every policy (SKIP_ASAN=1 skips it:
# on macOS 26 the ASan runtime hangs in InitializeShadowMemory before main, see results/c4_asan_hang.txt)
if [ -z "$SKIP_ASAN" ]; then
${CXX:-c++} -O1 -g -std=c++17 -pthread -fsanitize=address -o bin/conc_bench_asan src/conc_bench.cpp || exit 1
for p in lru sieve ttl-req ttl-miss; do
  bin/conc_bench_asan traces/bench/c4.ttl.bin 20000000 $p 4 2000000 2 > results/c4_asan_$p.txt 2>&1 || echo "ASAN FAILED $p" >> results/c4_asan_failed.txt
done
fi
for spec in "c6 183741680" "c16 172278264" "c42 383400003" "c4 101518928"; do
  set -- $spec; tr=traces/bench/$1.ttl.bin; cap=$2
  for t in 1 2 4 8; do
    for p in lru sieve ttl-req; do bin/conc_bench $tr $cap $p $t 20000000 1 3 >> $OUT; done
    for k in 1 2 4; do bin/conc_bench $tr $cap ttl-miss $t 20000000 $k 3 >> $OUT; done
  done
done
echo done
