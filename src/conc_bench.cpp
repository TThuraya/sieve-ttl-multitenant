// conc_bench.cpp - contribution 4: multi-threaded throughput of SIEVE, LRU and SIEVE-TTL variants.
//
// A real concurrent cache, organized like the SIEVE paper's prototype: a hash table with striped
// locks (4096 stripes) and one lock for the eviction queue. What differs between policies is
// which requests must take the queue lock:
//   lru          every hit moves the object to the head            -> queue lock on every hit
//   sieve        a hit stores the visited bit (relaxed atomic)     -> queue lock only on misses
//   ttl-req      SIEVE-TTL as in contribution 1: the reaper advances on *every* request
//                                                                  -> queue lock on every request
//   ttl-miss     SIEVE-TTL with the reaper on the miss path only (contribution 4)
//                                                                  -> queue lock only on misses
// All TTL variants have M1 (expiry-aware hand), M3 (refresh in place: an expired copy is a miss
// but is refreshed under its stripe lock, without the queue lock) and M4 (expiry ghost, under the
// queue lock on the miss path). Plain lru/sieve use lazy expiry (an expired copy is a miss and is
// reinserted as new).
//
// Input: libCacheSim binary "<IQII" (time u32, id u64, size u32, ttl u32). The first N requests are
// loaded into memory; thread i replays requests i, i+T, i+2T, ... (each with its own timestamp).
// Prints JSON: policy, threads, requests, seconds, Mops/s, miss ratio, queue-lock acquisitions.
//
// Usage: conc_bench TRACE CACHE_BYTES POLICY THREADS [N_REQUESTS] [REAP_K] [REPEAT]
#include <atomic>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <string>
#include <thread>
#include <unordered_map>
#include <unordered_set>
#include <vector>
#if defined(__APPLE__) && !defined(USE_MUTEX)
#include <os/lock.h>
struct Lock {
  os_unfair_lock l = OS_UNFAIR_LOCK_INIT;
  void lock() { os_unfair_lock_lock(&l); }
  void unlock() { os_unfair_lock_unlock(&l); }
};
#else
#include <mutex>
struct Lock { std::mutex m; void lock() { m.lock(); } void unlock() { m.unlock(); } };
#endif

#pragma pack(push, 1)
struct Rec { uint32_t time; uint64_t id; uint32_t size; uint32_t ttl; };
#pragma pack(pop)

struct Node {
  uint64_t key; uint32_t size; std::atomic<uint32_t> exp; std::atomic<uint8_t> visited;
  Node *prev = nullptr, *next = nullptr; bool linked = false;
};

enum Policy { LRU, SIEVE, TTL_REQ, TTL_MISS };

struct alignas(64) Stripe { Lock lk; std::unordered_map<uint64_t, Node *> m; };

struct Cache {
  Policy pol; int64_t cap; int reap_k;
  static const int NS = 4096;
  Stripe st[NS];
  alignas(64) Lock q;  // queue lock
  Node *head = nullptr, *tail = nullptr, *hand = nullptr, *reaper = nullptr;
  int64_t used = 0; uint64_t nobj = 0;
  std::deque<uint64_t> gring; std::unordered_set<uint64_t> gset;  // M4 expiry ghost (under q)
  std::atomic<uint64_t> qlocks{0};

  Cache(Policy p, int64_t c, int k) : pol(p), cap(c), reap_k(k) {}
  static uint64_t mix(uint64_t x) { x ^= x >> 33; x *= 0xff51afd7ed558ccdULL; x ^= x >> 33; return x; }
  Stripe &stripe(uint64_t k) { return st[mix(k) & (NS - 1)]; }
  bool ttl() const { return pol == TTL_REQ || pol == TTL_MISS; }
  static bool expired(Node *n, uint32_t now) { uint32_t e = n->exp.load(std::memory_order_relaxed); return e != 0 && e <= now; }

  // ---- queue operations (q held) ----
  void link_head(Node *n) { n->prev = nullptr; n->next = head; if (head) head->prev = n; head = n; if (!tail) tail = n; n->linked = true; used += n->size; nobj++; }
  void unlink(Node *n) {
    if (hand == n) hand = n->prev;
    if (reaper == n) reaper = n->prev;
    if (n->prev) n->prev->next = n->next; else head = n->next;
    if (n->next) n->next->prev = n->prev; else tail = n->prev;
    n->prev = n->next = nullptr; n->linked = false; used -= n->size; nobj--;
  }
  void ghost_add(uint64_t k) {
    size_t capg = (size_t)(0.25 * nobj) + 16;
    if (!gset.insert(k).second) return;
    gring.push_back(k);
    while (gring.size() > capg) { gset.erase(gring.front()); gring.pop_front(); }
  }
  Node *pick_victim(uint32_t now) {
    if (pol == LRU) return tail;
    Node *o = hand ? hand : tail;
    while (o && o->visited.load(std::memory_order_relaxed)) {
      if (ttl() && expired(o, now)) break;  // M1
      o->visited.store(0, std::memory_order_relaxed);
      o = o->prev ? o->prev : tail;
    }
    return o;
  }
  void reap(int k, uint32_t now, std::vector<Node *> &dead) {
    for (int b = 0; b < k && tail; b++) {
      if (!reaper) reaper = tail;
      Node *o = reaper; reaper = o->prev;
      if (expired(o, now)) { ghost_add(o->key); unlink(o); dead.push_back(o); }
    }
  }
  void free_nodes(std::vector<Node *> &dead) {  // erase from the hash table (stripe locks), then free
    for (Node *n : dead) {
      Stripe &s = stripe(n->key); s.lk.lock();
      auto it = s.m.find(n->key); if (it != s.m.end() && it->second == n) s.m.erase(it);
      s.lk.unlock(); delete n;
    }
    dead.clear();
  }

  // returns hit
  bool get(const Rec &r, std::vector<Node *> &dead) {
    uint32_t now = r.time;
    if (pol == TTL_REQ) {  // contribution 1's reaper: one step on every request, hit or miss
      q.lock(); qlocks.fetch_add(1, std::memory_order_relaxed); reap(reap_k, now, dead); q.unlock();
      if (!dead.empty()) free_nodes(dead);
    }
    Stripe &s = stripe(r.id);
    s.lk.lock();
    auto it = s.m.find(r.id);
    if (it != s.m.end()) {
      Node *n = it->second;
      if (!expired(n, now)) {
        if (pol == LRU) {  // move to head: needs the queue lock (order: stripe -> queue)
          q.lock(); qlocks.fetch_add(1, std::memory_order_relaxed);
          if (n->linked) { unlink(n); link_head(n); }
          q.unlock();
        } else n->visited.store(1, std::memory_order_relaxed);
        s.lk.unlock();
        return true;
      }
      if (ttl()) {  // M3: refresh in place, a miss, no queue lock
        n->exp.store(r.ttl ? now + r.ttl : 0, std::memory_order_relaxed);
        n->visited.store(1, std::memory_order_relaxed);
        s.lk.unlock();
        if (pol == TTL_MISS) {  // miss path: the reaper's budget for this miss
          q.lock(); qlocks.fetch_add(1, std::memory_order_relaxed); reap(reap_k, now, dead); q.unlock();
          if (!dead.empty()) free_nodes(dead);
        }
        return false;
      }
      // lazy expiry: drop the expired copy (stripe -> queue lock order, as for LRU hits). If an
      // evictor already unlinked it, the node is in that evictor's free list and is freed there.
      s.m.erase(it);
      q.lock(); qlocks.fetch_add(1, std::memory_order_relaxed);
      bool mine = n->linked; if (mine) unlink(n);
      q.unlock();
      if (mine) delete n;
      // fall through to the miss path with the stripe lock still held
    }
    // miss: insert into the table first (so a concurrent miss on the same key does not double-insert)
    Node *n = new Node; n->key = r.id; n->size = r.size ? r.size : 1;
    n->exp.store(r.ttl ? now + r.ttl : 0, std::memory_order_relaxed); n->visited.store(0, std::memory_order_relaxed);
    s.m[r.id] = n;
    s.lk.unlock();
    q.lock(); qlocks.fetch_add(1, std::memory_order_relaxed);
    if (pol == TTL_MISS) reap(reap_k, now, dead);
    if (ttl() && gset.erase(r.id)) n->visited.store(1, std::memory_order_relaxed);  // M4 ghost hit
    link_head(n);
    while (used > cap && nobj > 1) {
      Node *v = pick_victim(now);
      if (!v || v == n) { if (v == n) { v = n->next ? n->next : tail; if (v == n) break; } else break; }
      if (pol != LRU) hand = v->prev;
      if (ttl() && expired(v, now)) ghost_add(v->key);
      unlink(v); dead.push_back(v);
    }
    q.unlock();
    if (!dead.empty()) free_nodes(dead);
    return false;
  }
};

int main(int argc, char **argv) {
  if (argc < 5) { fprintf(stderr, "usage: %s trace cache_bytes lru|sieve|ttl-req|ttl-miss threads [n_requests] [reap_k] [repeat]\n", argv[0]); return 1; }
  const char *trace = argv[1]; int64_t cap = atoll(argv[2]); std::string ps = argv[3]; int T = atoi(argv[4]);
  uint64_t N = argc > 5 ? strtoull(argv[5], nullptr, 10) : 20000000ULL;
  int k = argc > 6 ? atoi(argv[6]) : 1;
  int repeat = argc > 7 ? atoi(argv[7]) : 1;
  Policy pol = ps == "lru" ? LRU : ps == "sieve" ? SIEVE : ps == "ttl-req" ? TTL_REQ : TTL_MISS;
  FILE *f = fopen(trace, "rb"); if (!f) { perror(trace); return 1; }
  std::vector<Rec> recs(N); size_t got = fread(recs.data(), sizeof(Rec), N, f); fclose(f); recs.resize(got); N = got;
  double best = 0; uint64_t miss_best = 0, ql_best = 0; double secs_best = 0;
  for (int rep = 0; rep < repeat; rep++) {
    Cache *c = new Cache(pol, cap, k);
    // warm-up: first 20% single-threaded (not timed), so every run measures a full cache
    uint64_t warm = N / 5; std::vector<Node *> dead;
    for (uint64_t i = 0; i < warm; i++) c->get(recs[i], dead);
    c->qlocks = 0;
    std::vector<uint64_t> misses(T, 0);
    std::atomic<int> ready{0}; std::atomic<bool> go{false};
    std::vector<std::thread> th;
    for (int t = 0; t < T; t++)
      th.emplace_back([&, t] {
        std::vector<Node *> d; uint64_t m = 0;
        ready++; while (!go.load()) {}
        for (uint64_t i = warm + t; i < N; i += T) if (!c->get(recs[i], d)) m++;
        misses[t] = m;
      });
    while (ready.load() < T) {}
    auto t0 = std::chrono::steady_clock::now(); go = true;
    for (auto &x : th) x.join();
    double secs = std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count();
    uint64_t M = 0; for (auto m : misses) M += m;
    double mops = (N - warm) / secs / 1e6;
    if (mops > best) { best = mops; miss_best = M; ql_best = c->qlocks.load(); secs_best = secs; }
    // (cache intentionally not freed: process exits)
  }
  uint64_t timed = N - N / 5;
  printf("{\"policy\":\"%s\",\"threads\":%d,\"reap_k\":%d,\"trace\":\"%s\",\"cap_bytes\":%lld,\"requests\":%llu,\"seconds\":%.3f,"
         "\"mops\":%.3f,\"miss_ratio\":%.6f,\"qlock_per_req\":%.4f}\n",
         ps.c_str(), T, k, trace, (long long)cap, (unsigned long long)timed, secs_best, best,
         (double)miss_best / timed, (double)ql_best / timed);
  return 0;
}
