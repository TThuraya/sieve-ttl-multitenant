// ttlsim.cpp - trace-driven simulator for TTL handling in SIEVE (and LRU/FIFO references).
//
// Policies (choose with --policy):
//   fifo, lru, sieve                  lazy expiry only (expired objects removed when read)
//   lru-proactive, sieve-proactive    exact expiry through an extra expiry index (min-heap)
//   sieve-periodic                    full scan every --period seconds (memcached-crawler style)
//   sieve-ttl                         proposed: expiry-aware hand (M1) + survivor-zone reaper (M2)
//   sieve-m1                          ablation: M1 only (sieve-ttl with --reap 0)
//   sieve-m2                          ablation: M2 only (reaper, hand keeps original behaviour)
//
// The SIEVE code path mirrors libCacheSim/cache/eviction/Sieve.c from the NSDI'24 artifact:
// insert at head, a hit sets the visited bit, the hand starts at the tail and walks toward the
// head clearing visited bits, wrapping to the tail, and evicts the first unvisited object;
// after an eviction the hand rests on the evicted object's predecessor.
//
// Output: one JSON object per run on stdout. See docs/METHODOLOGY.md for metric definitions.

#include <algorithm>
#include <chrono>
#include <cinttypes>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>
#include "trace.h"

static const uint32_t NIL = 0xFFFFFFFFu;

// ---------------------------------------------------------------------------------------------
// Open-addressing hash map: uint64 key -> uint32 slot, linear probing, backward-shift deletion.
struct HashMap {
  std::vector<uint64_t> keys;  // 0 = empty
  std::vector<uint32_t> vals;
  uint64_t mask = 0, n = 0;
  void init(uint64_t cap_pow2) { keys.assign(cap_pow2, 0); vals.assign(cap_pow2, NIL); mask = cap_pow2 - 1; n = 0; }
  static inline uint64_t mix(uint64_t k) { k ^= k >> 33; k *= 0xff51afd7ed558ccdULL; k ^= k >> 33; return k; }
  void grow() {
    std::vector<uint64_t> ok = std::move(keys); std::vector<uint32_t> ov = std::move(vals);
    init(ok.size() * 2);
    for (size_t i = 0; i < ok.size(); i++) if (ok[i]) put(ok[i], ov[i]);
  }
  uint32_t get(uint64_t k) const {
    uint64_t i = mix(k) & mask;
    while (keys[i]) { if (keys[i] == k) return vals[i]; i = (i + 1) & mask; }
    return NIL;
  }
  void put(uint64_t k, uint32_t v) {
    if ((n + 1) * 10 > keys.size() * 7) grow();
    uint64_t i = mix(k) & mask;
    while (keys[i]) { if (keys[i] == k) { vals[i] = v; return; } i = (i + 1) & mask; }
    keys[i] = k; vals[i] = v; n++;
  }
  void erase(uint64_t k) {
    uint64_t i = mix(k) & mask;
    while (keys[i] && keys[i] != k) i = (i + 1) & mask;
    if (!keys[i]) return;
    // backward-shift deletion
    uint64_t j = i;
    while (true) {
      j = (j + 1) & mask;
      if (!keys[j]) break;
      uint64_t h = mix(keys[j]) & mask;
      bool move = (i <= j) ? (h <= i || h > j) : (h <= i && h > j);
      if (move) { keys[i] = keys[j]; vals[i] = vals[j]; i = j; }
    }
    keys[i] = 0; vals[i] = NIL; n--;
  }
};

// ---------------------------------------------------------------------------------------------
// Fenwick tree over expiry second, holding resident bytes per expiry time.
// expired_bytes(t) = sum of resident bytes whose exp <= t  (exp = 0 means "never expires").
struct Fenwick {
  std::vector<int64_t> t;
  void init(size_t n) { t.assign(n + 2, 0); }
  void add(uint64_t pos, int64_t v) { if (pos == 0) return; if (pos >= t.size()) pos = t.size() - 1; for (uint64_t i = pos; i < t.size(); i += i & (~i + 1)) t[i] += v; }
  int64_t sum(uint64_t pos) const { if (pos >= t.size()) pos = t.size() - 1; int64_t s = 0; for (uint64_t i = pos; i > 0; i -= i & (~i + 1)) s += t[i]; return s; }
};

struct Obj {
  uint64_t key;
  uint32_t size;   // key + value bytes
  uint32_t exp;    // absolute expiry second (0 = never)
  uint32_t prev, next;
  uint32_t gen;    // bumped whenever exp changes or the slot is freed (for lazy heap invalidation)
  uint8_t visited;
  uint32_t last_access;  // last access time (eviction-age diagnostics, correlation window)
  uint32_t ins_time;     // insertion time (correlation window)
  uint64_t ins_seq;      // insertion sequence number (position-based correlation window)
  uint8_t was_read;      // contribution 2: object has had a read hit since insertion
  uint8_t fill_pending;  // inserted by a read miss; the client's fill write has not arrived yet
  uint8_t tenant;        // contribution 2 (multi-tenant): owning tenant
};

struct HeapEnt { uint32_t exp, idx, gen; };
struct HeapCmp { bool operator()(const HeapEnt &a, const HeapEnt &b) const { return a.exp > b.exp; } };

enum Pol { P_FIFO, P_LRU, P_SIEVE };
enum Exp { E_LAZY, E_PROACTIVE, E_PERIODIC, E_REAPER };

struct Config {
  std::string trace, policy = "sieve", name;
  double size_frac = 0; int64_t cap_bytes = 0;
  uint32_t period = 60;      // sieve-periodic scan period (s)
  uint32_t reap = 1;         // reaper budget: objects examined per request
  uint32_t reap_max = 0;     // adaptive cap (0 = fixed budget)
  bool reap_survivor = true; // reaper confined to the survivor zone [tail, hand)
  bool m1 = false;           // expiry-aware hand
  double warmup = 0.2;       // fraction of requests excluded from metrics
  uint32_t obj_md = 0;       // per-object metadata bytes charged to capacity (all policies)
  uint32_t expiry_md = 16;   // extra per-object index metadata of the proactive policy
  bool charge_expiry_md = false;
  int64_t peak_live = 0;     // reference for --size-frac
  bool stats_only = false;
  bool fill_on_miss = false;
  uint32_t corr_window = 0;  // contribution 2: accesses within this many seconds do not set the visited bit
  int corr_mode = 1;         // 1 = window after insertion, 2 = window after the previous access
  bool write_visit_if_read = false;  // write sets the visited bit only if the object has been read since insertion
  uint32_t fill_window = 0;  // look-aside fill model: the first write within this many seconds of a read-miss insert is the fill, not reuse
  bool write_no_visit = false;  // probe: writes do not set SIEVE's visited bit (only reads count as reuse)
  double corr_frac = 0;      // position window: hits while the object is among the newest corr_frac*n_obj inserts do not count
  bool ignore_ttl = false;    // diagnostic: treat every object as never-expiring
  uint32_t default_ttl = 0;   // demand-fill TTL for keys never written before (median trace TTL)  // validation mode: a read miss inserts the object (libCacheSim semantics)
};

struct Sim {
  Config cfg; Pol pol; Exp emode;
  std::vector<Obj> pool; std::vector<uint32_t> freelist;
  HashMap map; Fenwick fw; HashMap last_ttl, last_size;  // key -> TTL / size of its most recent write (demand fill)
  uint32_t head = NIL, tail = NIL, hand = NIL, reaper = NIL;
  int64_t used = 0, cap = 0; uint64_t n_obj = 0;
  std::vector<HeapEnt> heap; uint32_t next_scan = 0;
  uint32_t now = 0;
  uint64_t ins_counter = 0;
  bool measuring = false;
  // metrics
  uint64_t reads = 0, read_miss = 0, read_miss_expired = 0, read_bytes = 0, read_miss_bytes = 0;
  uint64_t writes = 0, evictions = 0, evict_live = 0, evict_expired_hand = 0;
  uint64_t reclaimed_lazy = 0, reclaimed_index = 0, reclaimed_scan = 0, reclaimed_reaper = 0;
  uint64_t hand_steps = 0, scan_steps = 0, reaper_steps = 0, heap_ops = 0;
  uint64_t hand_wraps = 0; long double live_evict_age_sum = 0; uint64_t live_evict_n = 0;
  uint64_t second_chance_expired = 0;  // visited-but-expired objects the hand spared (original SIEVE)
  long double exp_byte_sec = 0, used_byte_sec = 0; uint64_t sec_samples = 0; int64_t max_expired = 0;
  uint32_t last_sample_sec = 0; bool sampled_any = false;
  // --- contribution 2: multi-tenancy ---
  // cur_tenant tags inserts; t_used tracks bytes per tenant; an object whose tenant is at or
  // below its guaranteed share t_guard is skipped by the eviction hand (tenant guard).
  int cur_tenant = 0; std::vector<int64_t> t_used = std::vector<int64_t>(1, 0), t_guard;
  std::vector<uint64_t> t_reads = std::vector<uint64_t>(1, 0), t_miss = std::vector<uint64_t>(1, 0);
  uint64_t guard_skips = 0;
  uint64_t last_evicted_key = 0; uint32_t last_evicted_size = 0;  // for multi-tenant ghosts
  void set_tenants(int k) { t_used.assign(k, 0); t_reads.assign(k, 0); t_miss.assign(k, 0); }
  bool guarded(const Obj &o) const { return !t_guard.empty() && t_used[o.tenant] <= t_guard[o.tenant]; }

  int64_t objcost(const Obj &o) const {
    int64_t c = (int64_t)o.size + cfg.obj_md;
    if (emode == E_PROACTIVE && cfg.charge_expiry_md) c += cfg.expiry_md;
    return c;
  }
  // contribution 2: does this access count as reuse (set SIEVE's visited bit)?
  bool counts_as_reuse(const Obj &o) const {
    if (cfg.corr_frac > 0) return (double)(ins_counter - o.ins_seq) >= cfg.corr_frac * (double)n_obj;
    if (cfg.corr_window == 0) return true;
    uint32_t ref = (cfg.corr_mode == 2) ? o.last_access : o.ins_time;
    return now >= ref + cfg.corr_window;
  }
  bool expired(const Obj &o) const { return o.exp != 0 && o.exp <= now; }

  // --- list helpers (head = newest, tail = oldest; prev points toward head) ---
  void link_head(uint32_t i) {
    Obj &o = pool[i]; o.prev = NIL; o.next = head;
    if (head != NIL) pool[head].prev = i; head = i; if (tail == NIL) tail = i;
  }
  void unlink(uint32_t i) {
    Obj &o = pool[i];
    if (o.prev != NIL) pool[o.prev].next = o.next; else head = o.next;
    if (o.next != NIL) pool[o.next].prev = o.prev; else tail = o.prev;
    o.prev = o.next = NIL;
  }
  // remove object from cache entirely
  void drop(uint32_t i) {
    Obj &o = pool[i];
    if (hand == i) hand = o.prev;       // as in Sieve_remove_obj: hand moves toward head
    if (reaper == i) reaper = o.prev;
    unlink(i);
    map.erase(o.key);
    fw.add(o.exp, -(int64_t)o.size);
    used -= objcost(o); t_used[o.tenant] -= objcost(o); n_obj--;
    o.gen++; freelist.push_back(i);
  }
  void heap_push(uint32_t i) {
    if (emode != E_PROACTIVE || pool[i].exp == 0) return;
    heap.push_back({pool[i].exp, i, pool[i].gen}); std::push_heap(heap.begin(), heap.end(), HeapCmp()); if (measuring) heap_ops++;
  }

  // --- eviction: one object ---
  void evict_one() {
    uint32_t v = NIL;
    if (pol == P_FIFO) {
      v = tail;
    } else if (pol == P_LRU) {
      v = tail;
      if (!t_guard.empty()) {  // tenant guard: evict the least recent object of an unguarded tenant
        uint32_t o = tail; uint64_t steps = 0;
        while (o != NIL && guarded(pool[o]) && steps++ <= n_obj) { if (measuring) guard_skips++; o = pool[o].prev; }
        if (o != NIL) v = o;
      }
    } else {  // SIEVE (mirrors Sieve_evict)
      uint32_t o = (hand == NIL) ? tail : hand;
      uint64_t guard_steps = 0;
      while (true) {
        Obj &x = pool[o];
        if (measuring) hand_steps++;
        if (cfg.m1 && expired(x)) { evict_expired_hand++; break; }  // M1: dead objects get no second chance
        // tenant guard: objects of a tenant within its guaranteed share are passed over without
        // touching their visited bit (bounded so the loop always terminates)
        if (guarded(x) && guard_steps++ < 2 * n_obj + 2) {
          if (measuring) guard_skips++;
          o = (x.prev == NIL) ? tail : x.prev;
          continue;
        }
        if (!x.visited) break;
        if (expired(x) && measuring) second_chance_expired++;
        x.visited = 0;
        if (x.prev == NIL && measuring) hand_wraps++;
        o = (x.prev == NIL) ? tail : x.prev;
      }
      v = o;
      hand = pool[v].prev;
    }
    last_evicted_key = pool[v].key; last_evicted_size = pool[v].size;
    if (measuring) { evictions++; if (!expired(pool[v])) { evict_live++; live_evict_age_sum += now - pool[v].last_access; live_evict_n++; } }
    drop(v);
  }

  void make_room(int64_t need) {
    while (used + need > cap && n_obj > 0) evict_one();
  }

  // --- expiry mechanisms run before each request ---
  void run_expiry() {
    if (emode == E_PROACTIVE) {
      while (!heap.empty() && heap.front().exp <= now) {
        HeapEnt e = heap.front(); std::pop_heap(heap.begin(), heap.end(), HeapCmp()); heap.pop_back(); if (measuring) heap_ops++;
        Obj &o = pool[e.idx];
        if (o.gen == e.gen && o.exp == e.exp) { if (measuring) reclaimed_index++; drop(e.idx); }
      }
    } else if (emode == E_PERIODIC) {
      if (now >= next_scan) {
        uint32_t i = tail;
        while (i != NIL) { uint32_t p = pool[i].prev; if (measuring) scan_steps++; if (expired(pool[i])) { if (measuring) reclaimed_scan++; drop(i); } i = p; }
        next_scan = now + cfg.period;
      }
    } else if (emode == E_REAPER) {
      // budget: cfg.reap objects per request; adaptive mode grants one extra step per expired
      // object found (Redis-style "keep going while it pays off"), capped at cfg.reap_max.
      uint32_t budget = cfg.reap;
      for (uint32_t b = 0; b < budget && n_obj > 0; b++) {
        if (reaper == NIL || (cfg.reap_survivor && reaper == hand)) reaper = tail;  // wrap
        // survivor zone = [tail, hand): objects the hand already passed and spared this sweep.
        // It is empty before the first eviction (hand == NIL) or when the hand sits on the tail.
        if (cfg.reap_survivor && (hand == NIL || reaper == hand)) break;
        uint32_t i = reaper; reaper = pool[i].prev;
        if (measuring) reaper_steps++;
        if (expired(pool[i])) { if (measuring) reclaimed_reaper++; drop(i); if (cfg.reap_max > budget) budget++; }
      }
    }
  }

  void sample_time() {
    if (!measuring) return;
    if (!sampled_any) { last_sample_sec = now; sampled_any = true; return; }
    while (last_sample_sec < now) {  // one sample per elapsed trace second
      int64_t e = fw.sum(last_sample_sec);
      exp_byte_sec += e; used_byte_sec += used; sec_samples++; if (e > max_expired) max_expired = e;
      last_sample_sec++;
    }
  }

  uint32_t alloc() {
    uint32_t i;
    if (!freelist.empty()) { i = freelist.back(); freelist.pop_back(); }
    else { pool.push_back(Obj{}); i = (uint32_t)pool.size() - 1; pool[i].gen = 0; }
    return i;
  }

  void insert(uint64_t key, uint32_t size, uint32_t exp) {
    int64_t c = (int64_t)size + cfg.obj_md + ((emode == E_PROACTIVE && cfg.charge_expiry_md) ? cfg.expiry_md : 0);
    if (c > cap) return;  // never cacheable
    make_room(c);
    uint32_t i = alloc();
    Obj &o = pool[i]; o.key = key; o.size = size; o.exp = exp; o.visited = 0; o.last_access = now; o.ins_time = now; o.ins_seq = ++ins_counter; o.was_read = 0; o.fill_pending = 0; o.tenant = (uint8_t)cur_tenant;
    link_head(i); map.put(key, i); fw.add(exp, size); used += c; t_used[cur_tenant] += c; n_obj++;
    heap_push(i);
  }

  void access(const TraceRec &r0) {
    TraceRec r = r0; if (cfg.ignore_ttl) r.ttl = 0;
    if (r.ts != now) { now = r.ts; }
    sample_time();
    run_expiry();
    uint64_t key = r.key;
    uint32_t i = map.get(key);
    if (i != NIL && expired(pool[i])) {  // lazy expiry on access (all policies)
      if (measuring) reclaimed_lazy++;
      drop(i); i = NIL;
      if (op_is_read(r.op) && measuring) read_miss_expired++;
    }
    uint32_t size = (uint32_t)r.key_size + r.val_size;
    if (op_is_read(r.op)) {
      // bytes of this read (libCacheSim convention: the request's size); when the trace records
      // a 0-byte value (production miss), fall back to the key's last written size
      if (r.val_size == 0 && cfg.fill_on_miss) { uint32_t ls = last_size.get(key); if (ls != NIL) size = ls; }
      if (measuring) { reads++; read_bytes += size; t_reads[cur_tenant]++; }
      if (i != NIL) {
        if (pol == P_LRU) { unlink(i); link_head(i); } else if (pol == P_SIEVE && counts_as_reuse(pool[i])) pool[i].visited = 1;
        pool[i].was_read = 1;
        pool[i].last_access = now;
      } else {
        if (measuring) { read_miss++; read_miss_bytes += size; t_miss[cur_tenant]++; }
        if (cfg.fill_on_miss) {
          // demand fill (libCacheSim / SIEVE-paper semantics): the miss inserts the object.
          // TTL: from the request, else the key's last written TTL, else the trace median.
          uint32_t ttl = r.ttl;
          if (!ttl && !cfg.ignore_ttl) { uint32_t t = last_ttl.get(key); ttl = (t != NIL) ? t : cfg.default_ttl; }
          insert(key, size, ttl ? now + ttl : 0);
          if (cfg.fill_window) { uint32_t j = map.get(key); if (j != NIL) pool[j].fill_pending = 1; }
        }
      }
      return;  // look-aside: a read miss does not fill; the client's subsequent write does
    }
    if (op_is_delete(r.op)) { if (i != NIL) drop(i); return; }
    // write
    if (measuring) writes++;
    if (r.ttl && cfg.fill_on_miss) last_ttl.put(key, r.ttl);
    if (cfg.fill_on_miss && r.val_size) last_size.put(key, size);
    bool keep_exp = (r.ttl == 0) && (r.op == OP_INCR || r.op == OP_DECR || r.op == OP_APPEND || r.op == OP_PREPEND);
    if (i == NIL) {
      if (r.op == OP_INCR || r.op == OP_DECR) return;  // memcached: incr/decr on a missing key fails
      uint32_t exp = r.ttl ? now + r.ttl : 0;
      insert(key, size, exp);
      return;
    }
    Obj &o = pool[i];
    // update in place: SIEVE/FIFO keep position, LRU moves to head; a write counts as an access
    uint32_t new_exp = keep_exp ? o.exp : (r.ttl ? now + r.ttl : 0);
    uint32_t new_size = (r.op == OP_INCR || r.op == OP_DECR) ? o.size : (size > 0 ? size : o.size);
    fw.add(o.exp, -(int64_t)o.size); used -= objcost(o); t_used[o.tenant] -= objcost(o);
    bool exp_changed = (new_exp != o.exp);
    o.exp = new_exp; o.size = new_size;
    fw.add(o.exp, o.size); used += objcost(o); t_used[o.tenant] += objcost(o);
    if (exp_changed) { o.gen++; heap_push(i); }
    if (pol == P_LRU) { if (!cfg.write_no_visit) { unlink(i); link_head(i); } } else if (pol == P_SIEVE && !cfg.write_no_visit && (!cfg.write_visit_if_read || o.was_read) && counts_as_reuse(o)) {
      bool is_fill = o.fill_pending && now <= o.ins_time + cfg.fill_window;
      if (!is_fill) o.visited = 1;
    }
    o.fill_pending = 0;
    o.last_access = now;
    if (used > cap) make_room(0);  // object grew
  }
};

static bool parse_policy(Config &c, Pol &p, Exp &e) {
  const std::string &s = c.policy;
  if (s == "fifo") { p = P_FIFO; e = E_LAZY; }
  else if (s == "lru") { p = P_LRU; e = E_LAZY; }
  else if (s == "lru-proactive") { p = P_LRU; e = E_PROACTIVE; }
  else if (s == "sieve") { p = P_SIEVE; e = E_LAZY; }
  else if (s == "sieve-proactive") { p = P_SIEVE; e = E_PROACTIVE; }
  else if (s == "sieve-periodic") { p = P_SIEVE; e = E_PERIODIC; }
  else if (s == "sieve-ttl") { p = P_SIEVE; e = E_REAPER; c.m1 = true; if (c.reap == 0) e = E_LAZY; }
  else if (s == "sieve-m1") { p = P_SIEVE; e = E_LAZY; c.m1 = true; }
  else if (s == "sieve-m2") { p = P_SIEVE; e = E_REAPER; c.m1 = false; }
  else return false;
  return true;
}

// Trace statistics pass: footprint, live working set under an infinite cache with exact expiry.
static int stats(const Config &cfg) {
  FILE *f = fopen(cfg.trace.c_str(), "rb"); if (!f) { perror("trace"); return 1; }
  HashMap seen; seen.init(1 << 22);
  struct E { uint64_t key; uint32_t size, exp; }; std::vector<E> objs;
  std::vector<HeapEnt> heap; int64_t live = 0, peak = 0; long double live_sum = 0; uint64_t live_n = 0;
  uint64_t n = 0, reads = 0, writes = 0, writes_ttl = 0, footprint = 0; uint32_t first_ts = 0, last_ts = 0, max_ttl = 0;
  std::vector<std::pair<uint32_t, uint64_t>> ttlhist;  // small histogram via sort later
  std::vector<uint32_t> ttls; ttls.reserve(1 << 20);
  TraceRec buf[4096]; size_t got; uint32_t cur = 0;
  while ((got = fread(buf, sizeof(TraceRec), 4096, f)) > 0) {
    for (size_t k = 0; k < got; k++) {
      const TraceRec &r = buf[k];
      if (n == 0) first_ts = r.ts; last_ts = r.ts; n++;
      if (r.ts != cur) { cur = r.ts; live_sum += live; live_n++; }
      while (!heap.empty() && heap.front().exp <= cur) {
        HeapEnt e = heap.front(); std::pop_heap(heap.begin(), heap.end(), HeapCmp()); heap.pop_back();
        E &o = objs[e.idx]; if (o.exp == e.exp && o.exp != 0) { live -= o.size; o.exp = 0xFFFFFFFF; }
      }
      uint32_t size = (uint32_t)r.key_size + r.val_size;
      uint32_t i = seen.get(r.key);
      if (op_is_read(r.op)) { reads++; continue; }
      if (op_is_delete(r.op)) { if (i != NIL && objs[i].exp != 0xFFFFFFFF) { live -= objs[i].size; objs[i].exp = 0xFFFFFFFF; } continue; }
      writes++; if (r.ttl) { writes_ttl++; ttls.push_back(r.ttl); if (r.ttl > max_ttl) max_ttl = r.ttl; }
      if (i == NIL) { objs.push_back({r.key, 0, 0xFFFFFFFF}); i = (uint32_t)objs.size() - 1; seen.put(r.key, i); footprint += size; }
      E &o = objs[i];
      bool alive = (o.exp != 0xFFFFFFFF);
      if (alive) live -= o.size;
      o.size = size; o.exp = r.ttl ? cur + r.ttl : 0; live += size; if (live > peak) peak = live;
      if (o.exp) heap.push_back({o.exp, i, 0}), std::push_heap(heap.begin(), heap.end(), HeapCmp());
    }
  }
  fclose(f);
  std::sort(ttls.begin(), ttls.end());
  auto pct = [&](double q) -> uint32_t { return ttls.empty() ? 0 : ttls[(size_t)(q * (ttls.size() - 1))]; };
  printf("{\"trace\":\"%s\",\"requests\":%" PRIu64 ",\"reads\":%" PRIu64 ",\"writes\":%" PRIu64 ",\"writes_with_ttl\":%" PRIu64
         ",\"span_s\":%u,\"objects_written\":%zu,\"footprint_bytes\":%" PRIu64 ",\"peak_live_bytes\":%" PRId64
         ",\"mean_live_bytes\":%.0Lf,\"ttl_p10\":%u,\"ttl_p50\":%u,\"ttl_p90\":%u,\"ttl_max\":%u}\n",
         cfg.trace.c_str(), n, reads, writes, writes_ttl, last_ts - first_ts, objs.size(), footprint, peak,
         live_n ? live_sum / live_n : 0.0L, pct(0.1), pct(0.5), pct(0.9), max_ttl);
  return 0;
}

#ifndef TTLSIM_NO_MAIN
int main(int argc, char **argv) {
  Config cfg;
  for (int a = 1; a < argc; a++) {
    std::string s = argv[a];
    auto val = [&]() { if (a + 1 >= argc) { fprintf(stderr, "missing value for %s\n", s.c_str()); exit(1); } return std::string(argv[++a]); };
    if (s == "--trace") cfg.trace = val();
    else if (s == "--policy") cfg.policy = val();
    else if (s == "--cap") cfg.cap_bytes = atoll(val().c_str());
    else if (s == "--size-frac") cfg.size_frac = atof(val().c_str());
    else if (s == "--peak-live") cfg.peak_live = atoll(val().c_str());
    else if (s == "--period") cfg.period = (uint32_t)atoi(val().c_str());
    else if (s == "--reap") cfg.reap = (uint32_t)atoi(val().c_str());
    else if (s == "--reap-max") cfg.reap_max = (uint32_t)atoi(val().c_str());
    else if (s == "--reap-zone") cfg.reap_survivor = (val() == "survivor");
    else if (s == "--warmup") cfg.warmup = atof(val().c_str());
    else if (s == "--obj-md") cfg.obj_md = (uint32_t)atoi(val().c_str());
    else if (s == "--charge-expiry-md") cfg.charge_expiry_md = true;
    else if (s == "--name") cfg.name = val();
    else if (s == "--stats") cfg.stats_only = true;
    else if (s == "--fill-on-miss") cfg.fill_on_miss = true;
    else if (s == "--ignore-ttl") cfg.ignore_ttl = true;
    else if (s == "--write-no-visit") cfg.write_no_visit = true;
    else if (s == "--fill-window") cfg.fill_window = (uint32_t)atoi(val().c_str());
    else if (s == "--write-visit-if-read") cfg.write_visit_if_read = true;
    else if (s == "--corr-frac") cfg.corr_frac = atof(val().c_str());
    else if (s == "--corr-window") cfg.corr_window = (uint32_t)atoi(val().c_str());
    else if (s == "--corr-mode") cfg.corr_mode = (val() == "access") ? 2 : 1;
    else if (s == "--default-ttl") cfg.default_ttl = (uint32_t)atoi(val().c_str());
    else { fprintf(stderr, "unknown arg %s\n", s.c_str()); return 1; }
  }
  if (cfg.trace.empty()) { fprintf(stderr, "--trace required\n"); return 1; }
  if (cfg.stats_only) return stats(cfg);

  Sim sim; sim.cfg = cfg;
  if (!parse_policy(sim.cfg, sim.pol, sim.emode)) { fprintf(stderr, "unknown policy %s\n", cfg.policy.c_str()); return 1; }
  sim.cap = cfg.cap_bytes ? cfg.cap_bytes : (int64_t)(cfg.size_frac * cfg.peak_live);
  if (sim.cap <= 0) { fprintf(stderr, "need --cap or --size-frac with --peak-live\n"); return 1; }

  FILE *f = fopen(cfg.trace.c_str(), "rb"); if (!f) { perror("trace"); return 1; }
  fseek(f, 0, SEEK_END); uint64_t n_req = (uint64_t)ftell(f) / sizeof(TraceRec); fseek(f, 0, SEEK_SET);
  uint64_t warm = (uint64_t)(cfg.warmup * n_req);
  sim.map.init(1 << 22); sim.pool.reserve(1 << 20);
  if (cfg.fill_on_miss) { sim.last_ttl.init(1 << 20); sim.last_size.init(1 << 20); }
  // expiry times are at most last_ts + max_ttl; size the Fenwick tree lazily by first reading the last record
  { TraceRec last; fseek(f, (long)((n_req - 1) * sizeof(TraceRec)), SEEK_SET); fread(&last, sizeof(last), 1, f); fseek(f, 0, SEEK_SET);
    sim.fw.init((size_t)last.ts + 40u * 86400u); }

  auto t0 = std::chrono::steady_clock::now();
  TraceRec buf[4096]; size_t got; uint64_t idx = 0;
  while ((got = fread(buf, sizeof(TraceRec), 4096, f)) > 0) {
    for (size_t k = 0; k < got; k++, idx++) {
      if (idx == warm) sim.measuring = true;
      sim.access(buf[k]);
    }
  }
  fclose(f);
  double secs = std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count();
  double S = sim.sec_samples ? (double)sim.sec_samples : 1.0;
  double reqs = (double)(n_req - warm);
  double extra_md = (sim.emode == E_PROACTIVE) ? cfg.expiry_md : 0;
  printf("{\"trace\":\"%s\",\"policy\":\"%s\",\"name\":\"%s\",\"size_frac\":%.4f,\"cap_bytes\":%" PRId64
         ",\"corr_frac\":%.4f,\"corr_window\":%u,\"corr_mode\":%d,\"reap\":%u,\"reap_max\":%u,\"reap_zone\":\"%s\",\"period\":%u,\"charge_expiry_md\":%d,\"fill\":\"%s\""
         ",\"reads\":%" PRIu64 ",\"miss_ratio\":%.6f,\"byte_miss_ratio\":%.6f,\"expired_read_misses\":%" PRIu64
         ",\"mean_expired_frac\":%.6f,\"max_expired_frac\":%.6f,\"mean_used_frac\":%.6f"
         ",\"evictions\":%" PRIu64 ",\"evict_live\":%" PRIu64 ",\"evict_expired_by_hand\":%" PRIu64
         ",\"second_chance_expired\":%" PRIu64 ",\"reclaimed_lazy\":%" PRIu64 ",\"reclaimed_index\":%" PRIu64
         ",\"reclaimed_scan\":%" PRIu64 ",\"reclaimed_reaper\":%" PRIu64
         ",\"hand_steps_per_req\":%.4f,\"expiry_work_per_req\":%.4f,\"extra_md_bytes_per_obj\":%.0f,\"hand_wraps\":%" PRIu64 ",\"mean_live_evict_age_s\":%.1f,\"sim_seconds\":%.2f}\n",
         cfg.trace.c_str(), cfg.policy.c_str(), cfg.name.c_str(), cfg.size_frac, sim.cap,
         cfg.corr_frac, cfg.corr_window, cfg.corr_mode, sim.cfg.reap, sim.cfg.reap_max, sim.cfg.reap_survivor ? "survivor" : "all", cfg.period, cfg.charge_expiry_md ? 1 : 0, cfg.fill_on_miss ? "demand" : "write",
         sim.reads, sim.reads ? (double)sim.read_miss / sim.reads : 0.0,
         sim.read_bytes ? (double)sim.read_miss_bytes / sim.read_bytes : 0.0, sim.read_miss_expired,
         (double)(sim.exp_byte_sec / S) / sim.cap, (double)sim.max_expired / sim.cap, (double)(sim.used_byte_sec / S) / sim.cap,
         sim.evictions, sim.evict_live, sim.evict_expired_hand, sim.second_chance_expired,
         sim.reclaimed_lazy, sim.reclaimed_index, sim.reclaimed_scan, sim.reclaimed_reaper,
         sim.hand_steps / reqs, (sim.scan_steps + sim.reaper_steps + sim.heap_ops) / reqs, extra_md, sim.hand_wraps, sim.live_evict_n ? (double)(sim.live_evict_age_sum / sim.live_evict_n) : 0.0, secs);
  return 0;
}
#endif  // TTLSIM_NO_MAIN
