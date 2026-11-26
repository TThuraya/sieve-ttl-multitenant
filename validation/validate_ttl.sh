#!/bin/bash
# TTL cross-check: SIEVE and SieveTTL implemented inside the authors' libCacheSim (with the TTL
# fixes, built with -DSUPPORT_TTL=ON) versus ttlsim, on 8M requests of Twitter cluster 26 where
# every request carries its key's TTL (validation/xcheck_c26.*, made by bin/make_xcheck_trace).
set -e
cd "$(dirname "$0")/.."
LCS=NSDI24-SIEVE/libCacheSim/_build/bin/cachesim
T="format=<IQII, time-col=1, obj-id-col=2, obj-size-col=3, ttl-col=4"
echo "variant,size_bytes,libcachesim_miss,ttlsim_miss,libcachesim_byte_miss,ttlsim_byte_miss"
for v in "sieve||--policy sieve" "sieveTTL|reap=0|--policy sieve-m1" "sieveTTL|reap=1|--policy sieve-ttl --reap 1 --reap-zone all" \
         "sieveTTL|reap=1,reap-max=16|--policy sieve-ttl --reap 1 --reap-max 16 --reap-zone all"; do
  IFS='|' read algo eparams ours <<< "$v"
  args=(validation/xcheck_c26.lcs.bin binary $algo 8mb,16mb,32mb -t "$T"); [ -n "$eparams" ] && args+=(-e "$eparams")
  $LCS "${args[@]}" 2>/dev/null | grep "cache size" | sed -E 's/.*cache size +([0-9]+)MiB.*miss ratio ([0-9.]+), byte miss ratio ([0-9.]+).*/\1 \2 \3/' |
  while read mb lm lb; do
    tm=$(${TTLSIM:-./bin/ttlsim} --trace validation/xcheck_c26.ttlsim.bin --cap $((mb*1048576)) --fill-on-miss --warmup 0 $ours \
         | python3 -c "import json,sys; d=json.load(sys.stdin); print('%.4f,%.4f'%(d['miss_ratio'],d['byte_miss_ratio']))")
    echo "$algo${eparams:+(${eparams//,/;})},$((mb*1048576)),$lm,${tm%,*},$lb,${tm#*,}"
  done
done
