#!/bin/bash
# Cross-checks ttlsim's FIFO/LRU/SIEVE against the authors' libCacheSim (NSDI24-SIEVE snapshot)
# on the 1M-request Twitter cluster52 sample shipped with libCacheSim. TTLs are not involved here:
# --fill-on-miss reproduces libCacheSim's "insert on every miss" semantics.
set -e
cd "$(dirname "$0")/.."
LCS=NSDI24-SIEVE/libCacheSim
SIZES_MB="1 2 4 8 16 64"
sizes=$(for s in $SIZES_MB; do printf "%smb," $s; done); sizes=${sizes%,}
echo "policy,size_bytes,libcachesim_miss,ttlsim_miss,libcachesim_byte_miss,ttlsim_byte_miss"
$LCS/_build_plain/bin/cachesim $LCS/data/twitter_cluster52.csv csv fifo,lru,sieve $sizes \
  -t "time-col=1, obj-id-col=2, obj-size-col=3, has-header=true" 2>/dev/null \
  | grep "cache size" | python3 -c '
import sys,re
for l in sys.stdin:
    m=re.search(r"(\w+) cache size\s+(\d+)(KiB|MiB), \d+ req, miss ratio ([\d.]+), byte miss ratio ([\d.]+)", l)
    b=int(m[2])*(1024 if m[3]=="KiB" else 1048576)
    print(m[1].lower(), b, m[4], m[5])' > /tmp/lcs.txt
while read p sz mr bmr; do
  ours=$(${TTLSIM:-./bin/ttlsim} --trace validation/c52_sample.bin --policy $p --cap $sz --fill-on-miss --warmup 0 \
         | python3 -c "import json,sys; d=json.load(sys.stdin); print('%.4f,%.4f'%(d['miss_ratio'],d['byte_miss_ratio']))")
  echo "$p,$sz,$mr,${ours%,*},$bmr,${ours#*,}"
done < /tmp/lcs.txt
