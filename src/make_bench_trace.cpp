// make_bench_trace.cpp - builds the common benchmark traces (libCacheSim binary "<IQII":
// time u32, obj_id u64, size u32, ttl u32) from one or more ttlsim binary traces.
//
//   * reads only (get/gets); writes are used only to learn each key's TTL and size, so the
//     look-aside fill-write double-count cannot occur
//   * TTL of a read = TTL of the key's most recent write, else the tenant's median TTL (--ttl list)
//     (--ignore-ttl writes TTL 0)
//   * several inputs are merged by timestamp; obj_id = (key hash ^ tenant salt) with the tenant
//     index in the top byte; the window ends at the shortest input span (or --max-time)
//   * --only T keeps only tenant T's requests (private-partition reference runs)
// Prints JSON stats: requests, footprint bytes (unique objects), peak live bytes (unexpired
// distinct objects, infinite cache, TTL-aware).
// Usage: make_bench_trace out.bin in1.bin[,in2.bin...] [--ttl t1,t2..] [--ignore-ttl] [--max-time T] [--only T]
#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <queue>
#include <sstream>
#include <string>
#include <unordered_map>
#include <vector>
#include "trace.h"

#pragma pack(push, 1)
struct LcsRec { uint32_t time; uint64_t id; uint32_t size; uint32_t ttl; };
#pragma pack(pop)

static uint64_t splitmix(uint64_t x) {
  x += 0x9e3779b97f4a7c15ULL; x = (x ^ (x >> 30)) * 0xbf58476d1ce4e5b9ULL;
  x = (x ^ (x >> 27)) * 0x94d049bb133111ebULL; return x ^ (x >> 31);
}

int main(int argc, char **argv) {
  if (argc < 3) { fprintf(stderr, "usage: %s out.bin in1[,in2..] [--ttl a,b] [--ignore-ttl] [--max-time T] [--only T]\n", argv[0]); return 1; }
  std::string out = argv[1]; std::vector<std::string> ins; std::vector<uint32_t> dttl;
  { std::stringstream ss(argv[2]); std::string t; while (std::getline(ss, t, ',')) ins.push_back(t); }
  bool ignore_ttl = false; uint32_t max_time = 0; int only = -1;
  for (int a = 3; a < argc; a++) {
    std::string s = argv[a];
    if (s == "--ttl") { std::stringstream ss(argv[++a]); std::string t; while (std::getline(ss, t, ',')) dttl.push_back((uint32_t)atoi(t.c_str())); }
    else if (s == "--ignore-ttl") ignore_ttl = true;
    else if (s == "--max-time") max_time = (uint32_t)atoi(argv[++a]);
    else if (s == "--only") only = atoi(argv[++a]);
  }
  const int K = (int)ins.size();
  dttl.resize(K, 3600);
  std::vector<FILE *> f(K); std::vector<TraceRec> cur(K); std::vector<bool> has(K);
  uint32_t window = UINT32_MAX;
  for (int t = 0; t < K; t++) {
    f[t] = fopen(ins[t].c_str(), "rb"); if (!f[t]) { perror(ins[t].c_str()); return 1; }
    TraceRec last; fseek(f[t], -(long)sizeof(TraceRec), SEEK_END); fread(&last, sizeof(last), 1, f[t]); fseek(f[t], 0, SEEK_SET);
    window = std::min(window, last.ts);
    has[t] = fread(&cur[t], sizeof(TraceRec), 1, f[t]) == 1;
  }
  if (max_time) window = std::min(window, max_time);
  // pre-pass: each key's object size (last non-zero key+value size seen anywhere in the window),
  // used for reads that record a 0-byte value (production misses before the first write)
  std::vector<std::unordered_map<uint64_t, uint32_t>> objsize(K);
  for (int t = 0; t < K; t++) {
    std::vector<TraceRec> rb(1 << 16); size_t n;
    while ((n = fread(rb.data(), sizeof(TraceRec), rb.size(), f[t])) > 0) {
      bool stop = false;
      for (size_t i = 0; i < n; i++) {
        if (rb[i].ts > window) { stop = true; break; }
        if (rb[i].val_size) objsize[t][rb[i].key] = (uint32_t)rb[i].key_size + rb[i].val_size;
      }
      if (stop) break;
    }
    fseek(f[t], 0, SEEK_SET); has[t] = fread(&cur[t], sizeof(TraceRec), 1, f[t]) == 1;
  }
  FILE *o = fopen(out.c_str(), "wb");
  std::vector<std::unordered_map<uint64_t, std::pair<uint32_t, uint32_t>>> meta(K);  // key -> (ttl, size)
  std::unordered_map<uint64_t, std::pair<uint32_t, uint32_t>> seen;                    // id -> (size, exp of latest copy)
  // peak live bytes: an object is live from its first read until exp; re-reads extend it (demand fill)
  std::priority_queue<std::pair<uint32_t, uint64_t>, std::vector<std::pair<uint32_t, uint64_t>>, std::greater<>> expq;
  int64_t live = 0, peak = 0, footprint = 0; uint64_t n_out = 0;
  std::vector<LcsRec> buf; buf.reserve(1 << 16);
  for (;;) {
    int b = -1;
    for (int t = 0; t < K; t++) if (has[t] && (b < 0 || cur[t].ts < cur[b].ts)) b = t;
    if (b < 0 || cur[b].ts > window) break;
    TraceRec r = cur[b]; has[b] = fread(&cur[b], sizeof(TraceRec), 1, f[b]) == 1;
    uint32_t size = (uint32_t)r.key_size + r.val_size;
    if (!op_is_read(r.op)) {
      if (!op_is_delete(r.op)) {
        auto &m = meta[b][r.key];
        if (r.ttl) m.first = r.ttl;
        if (r.val_size) m.second = size;
      }
      continue;
    }
    if (only >= 0 && b != only) continue;
    auto it = meta[b].find(r.key);
    uint32_t ttl = ignore_ttl ? 0 : (it != meta[b].end() && it->second.first ? it->second.first : dttl[b]);
    if (r.val_size == 0) { auto z = objsize[b].find(r.key); if (z != objsize[b].end()) size = z->second; }
    if (size == 0) size = 1;
    uint64_t id = ((r.key ^ splitmix((uint64_t)b + 1)) & ((1ULL << 56) - 1)) | ((uint64_t)b << 56);
    if (id == 0) id = 1;
    // live-bytes accounting
    while (!expq.empty() && expq.top().first <= r.ts) {
      auto [e, x] = expq.top(); expq.pop();
      auto s = seen.find(x); if (s != seen.end() && s->second.second == e) { live -= s->second.first; s->second.second = 0; }
    }
    auto s = seen.find(id);
    if (s == seen.end()) { footprint += size; s = seen.emplace(id, std::make_pair(size, 0u)).first; }
    if (s->second.second == 0) {  // not currently live: (re)filled now
      live += size; s->second.first = size;
      s->second.second = ttl ? r.ts + ttl : UINT32_MAX;
      if (ttl) expq.push({s->second.second, id});
      peak = std::max(peak, live);
    }
    buf.push_back({r.ts, id, size, ttl}); n_out++;
    if (buf.size() == buf.capacity()) { fwrite(buf.data(), sizeof(LcsRec), buf.size(), o); buf.clear(); }
  }
  fwrite(buf.data(), sizeof(LcsRec), buf.size(), o); fclose(o);
  printf("{\"out\":\"%s\",\"inputs\":\"%s\",\"tenants\":%d,\"window_s\":%u,\"reads\":%llu,\"footprint_bytes\":%lld,\"peak_live_bytes\":%lld}\n",
         out.c_str(), argv[2], K, window, (unsigned long long)n_out, (long long)footprint, (long long)peak);
  return 0;
}
