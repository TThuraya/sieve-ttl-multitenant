// trace.h - compact binary request record shared by the converter and simulator.
#pragma once
#include <cstdint>

enum Op : uint8_t {
  OP_GET = 0, OP_GETS, OP_SET, OP_ADD, OP_REPLACE, OP_CAS,
  OP_APPEND, OP_PREPEND, OP_DELETE, OP_INCR, OP_DECR
};

static inline bool op_is_read(uint8_t op) { return op == OP_GET || op == OP_GETS; }
static inline bool op_is_delete(uint8_t op) { return op == OP_DELETE; }
// every other op is a write that (re)creates or updates the object

#pragma pack(push, 1)
struct TraceRec {
  uint32_t ts;        // seconds since trace start
  uint64_t key;       // FNV-1a hash of the anonymized key
  uint16_t key_size;  // bytes
  uint32_t val_size;  // bytes
  uint8_t op;         // Op
  uint32_t ttl;       // seconds, 0 if not a write / not specified
};
#pragma pack(pop)
static_assert(sizeof(TraceRec) == 23, "TraceRec must be 23 bytes");
