// make_xcheck_trace.cpp - builds a TTL cross-check trace in two formats from a ttlsim binary trace.
// Every request becomes a read carrying its key's TTL (last written TTL, else a default), so that
// libCacheSim (demand fill, per-request TTL) and ttlsim (--fill-on-miss) see identical inputs.
// Outputs: <out>.ttlsim.bin (TraceRec) and <out>.lcs.bin (libCacheSim binary, format "IQII":
// time, obj_id, size, ttl).
// Usage: make_xcheck_trace in.bin out_prefix n_requests default_ttl
#include <cstdio>
#include <cstdlib>
#include <string>
#include <unordered_map>
#include "trace.h"

#pragma pack(push, 1)
struct LcsRec { uint32_t time; uint64_t id; uint32_t size; uint32_t ttl; };
#pragma pack(pop)

int main(int argc, char **argv) {
  if (argc < 5) { fprintf(stderr, "usage: %s in.bin out_prefix n default_ttl\n", argv[0]); return 1; }
  FILE *in = fopen(argv[1], "rb");
  std::string pre = argv[2];
  FILE *o1 = fopen((pre + ".ttlsim.bin").c_str(), "wb"), *o2 = fopen((pre + ".lcs.bin").c_str(), "wb");
  uint64_t n = strtoull(argv[3], nullptr, 10); uint32_t dttl = (uint32_t)atoi(argv[4]);
  std::unordered_map<uint64_t, uint32_t> ttl, sz;
  TraceRec r; uint64_t k = 0;
  while (k < n && fread(&r, sizeof(r), 1, in) == 1) {
    uint32_t size = (uint32_t)r.key_size + r.val_size;
    if (!op_is_read(r.op) && !op_is_delete(r.op)) { if (r.ttl) ttl[r.key] = r.ttl; if (r.val_size) sz[r.key] = size; }
    if (r.val_size == 0) { auto it = sz.find(r.key); if (it != sz.end()) size = it->second; }
    if (size == 0) size = 1;
    auto it = ttl.find(r.key); uint32_t t = r.ttl ? r.ttl : (it != ttl.end() ? it->second : dttl);
    TraceRec w{}; w.ts = r.ts; w.key = r.key; w.key_size = 0; w.val_size = size; w.op = OP_GET; w.ttl = t;
    LcsRec l{r.ts, r.key, size, t};
    fwrite(&w, sizeof(w), 1, o1); fwrite(&l, sizeof(l), 1, o2); k++;
  }
  fclose(in); fclose(o1); fclose(o2);
  fprintf(stderr, "wrote %llu requests\n", (unsigned long long)k);
  return 0;
}
