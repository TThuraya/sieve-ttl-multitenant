// convert_twitter.cpp
// Converts the Twitter (twemcache) open-source trace format, read from stdin,
//   timestamp,anonymized_key,key_size,value_size,client_id,operation,TTL
// into a compact little-endian binary record stream (see trace.h), written to argv[1].
// Keys are hashed with 64-bit FNV-1a. Malformed lines are skipped and counted.
// Usage: zstd -dc clusterN.sort.zst | head -n N | ./convert_twitter out.bin

#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <cstdint>
#include "trace.h"

static uint64_t fnv1a(const char *s, size_t n) {
  uint64_t h = 1469598103934665603ULL;
  for (size_t i = 0; i < n; i++) { h ^= (unsigned char)s[i]; h *= 1099511628211ULL; }
  return h ? h : 1;  // reserve 0
}

static int op_code(const char *s, size_t n) {
  struct { const char *name; int code; } tbl[] = {
      {"get", OP_GET}, {"gets", OP_GETS}, {"set", OP_SET}, {"add", OP_ADD},
      {"replace", OP_REPLACE}, {"cas", OP_CAS}, {"append", OP_APPEND},
      {"prepend", OP_PREPEND}, {"delete", OP_DELETE}, {"incr", OP_INCR},
      {"decr", OP_DECR}};
  for (auto &t : tbl)
    if (strlen(t.name) == n && memcmp(t.name, s, n) == 0) return t.code;
  return -1;
}

int main(int argc, char **argv) {
  if (argc < 2) { fprintf(stderr, "usage: %s out.bin < trace.csv\n", argv[0]); return 1; }
  FILE *out = fopen(argv[1], "wb");
  if (!out) { perror("fopen"); return 1; }
  static char line[1 << 16];
  uint64_t n_ok = 0, n_bad = 0;
  while (fgets(line, sizeof(line), stdin)) {
    // split into 7 fields
    char *f[7]; size_t len[7]; int nf = 0; char *p = line;
    while (nf < 7) {
      f[nf] = p;
      char *c = strchr(p, nf < 6 ? ',' : '\n');
      if (!c) { c = p + strlen(p); }
      len[nf] = (size_t)(c - p);
      nf++;
      if (*c == '\0') break;
      p = c + 1;
    }
    if (nf < 7) { n_bad++; continue; }
    int op = op_code(f[5], len[5]);
    if (op < 0) { n_bad++; continue; }
    TraceRec r;
    r.ts = (uint32_t)strtoul(f[0], nullptr, 10);
    r.key = fnv1a(f[1], len[1]);
    r.key_size = (uint16_t)strtoul(f[2], nullptr, 10);
    r.val_size = (uint32_t)strtoul(f[3], nullptr, 10);
    r.op = (uint8_t)op;
    long ttl = strtol(f[6], nullptr, 10);
    r.ttl = ttl < 0 ? 0 : (uint32_t)ttl;
    fwrite(&r, sizeof(r), 1, out);
    n_ok++;
  }
  fclose(out);
  fprintf(stderr, "converted %llu records, skipped %llu malformed\n",
          (unsigned long long)n_ok, (unsigned long long)n_bad);
  return 0;
}
