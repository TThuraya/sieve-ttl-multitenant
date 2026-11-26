// mtsim.cpp - multi-tenant driver for contribution 2 (noisy neighbours in a shared SIEVE cache).
//
// Merges K single-tenant traces (ttlsim binary format) into one request stream by timestamp,
// tags each request with its tenant, salts keys so tenants never share objects, and replays the
// stream against the validated cache core in ttlsim.cpp.
//
//   --mode shared       one cache of --cap bytes shared by all tenants (optionally with --guard)
//   --mode partitioned  K independent caches of cap/K bytes each (static equal partitioning)
//   --guard g           tenant guard: each tenant keeps g * cap/K bytes protected from eviction
//   --mode fairshare    per-tenant queues and hands (each tenant's reuse judged on its own clock),
//                       one shared capacity: on overflow, evict from the tenant with the largest
//                       used/entitled ratio (max-min fair; entitled = cap/K)
//   --mode utility      per-tenant queues and hands; on overflow, evict from the tenant with the
//                       lowest marginal utility (decayed ghost hits per ghost byte) among tenants
//                       above their floor f * cap/K (--floor f, default 0.5); ghost = recently
//                       evicted keys of each tenant, capped at --ghost-frac of cap/K
//   --stats             print merged-window statistics (per-tenant footprint, requests) and exit
//
// Output: one JSON object with overall and per-tenant miss ratios and time-averaged cache shares.

#define TTLSIM_NO_MAIN
#include "ttlsim.cpp"
#include <sstream>

static uint64_t splitmix(uint64_t x) {
  x += 0x9e3779b97f4a7c15ULL; x = (x ^ (x >> 30)) * 0xbf58476d1ce4e5b9ULL;
  x = (x ^ (x >> 27)) * 0x94d049bb133111ebULL; return x ^ (x >> 31);
}

struct Reader {
  FILE *f = nullptr; std::vector<TraceRec> buf; size_t pos = 0, n = 0; bool eof = false;
  uint32_t last_ts = 0;
  bool open(const std::string &p) {
    f = fopen(p.c_str(), "rb"); if (!f) return false;
    fseek(f, -(long)sizeof(TraceRec), SEEK_END); TraceRec r; fread(&r, sizeof(r), 1, f); last_ts = r.ts;
    fseek(f, 0, SEEK_SET); buf.resize(1 << 14); return true;
  }
  const TraceRec *peek() {
    if (pos == n) { if (eof) return nullptr; n = fread(buf.data(), sizeof(TraceRec), buf.size(), f); pos = 0; if (n == 0) { eof = true; return nullptr; } }
    return &buf[pos];
  }
  void next() { pos++; }
};

int main(int argc, char **argv) {
  Config cfg; cfg.fill_on_miss = true;
  std::vector<std::string> files; std::string mode = "shared"; double guard = 0, cap_frac = 0;
  std::vector<double> tscale;  // per-tenant time stretch (rate-control experiment): ts -> ts * scale
  int64_t cap = 0, footprint = 0; uint32_t max_time = 0; bool stats = false;
  double floor_frac = 0.5, ghost_frac = 0.25; uint64_t decay_every = 100000;
  for (int a = 1; a < argc; a++) {
    std::string s = argv[a];
    auto val = [&]() { if (a + 1 >= argc) { fprintf(stderr, "missing value for %s\n", s.c_str()); exit(1); } return std::string(argv[++a]); };
    if (s == "--tenants") { std::stringstream ss(val()); std::string t; while (std::getline(ss, t, ',')) files.push_back(t); }
    else if (s == "--policy") cfg.policy = val();
    else if (s == "--time-scale") { std::stringstream ss(val()); std::string t; while (std::getline(ss, t, ',')) tscale.push_back(atof(t.c_str())); }
    else if (s == "--mode") mode = val();
    else if (s == "--floor") floor_frac = atof(val().c_str());
    else if (s == "--ghost-frac") ghost_frac = atof(val().c_str());
    else if (s == "--guard") guard = atof(val().c_str());
    else if (s == "--cap") cap = atoll(val().c_str());
    else if (s == "--cap-frac") cap_frac = atof(val().c_str());
    else if (s == "--footprint") footprint = atoll(val().c_str());
    else if (s == "--max-time") max_time = (uint32_t)atoi(val().c_str());
    else if (s == "--warmup") cfg.warmup = atof(val().c_str());
    else if (s == "--ignore-ttl") cfg.ignore_ttl = true;
    else if (s == "--fill-window") cfg.fill_window = (uint32_t)atoi(val().c_str());
    else if (s == "--default-ttl") cfg.default_ttl = (uint32_t)atoi(val().c_str());
    else if (s == "--reap") cfg.reap = (uint32_t)atoi(val().c_str());
    else if (s == "--reap-zone") cfg.reap_survivor = (val() == "survivor");
    else if (s == "--name") cfg.name = val();
    else if (s == "--stats") stats = true;
    else { fprintf(stderr, "unknown arg %s\n", s.c_str()); return 1; }
  }
  const int K = (int)files.size();
  if (K < 1 || K > 250) { fprintf(stderr, "need 1..250 --tenants\n"); return 1; }
  std::vector<Reader> rd(K);
  for (int t = 0; t < K; t++) if (!rd[t].open(files[t])) { perror(files[t].c_str()); return 1; }
  if (tscale.empty()) tscale.assign(K, 1.0);
  if ((int)tscale.size() != K) { fprintf(stderr, "--time-scale needs one value per tenant\n"); return 1; }
  for (int t = 0; t < K; t++) rd[t].last_ts = (uint32_t)(rd[t].last_ts * tscale[t]);
  if (!max_time) { max_time = UINT32_MAX; for (auto &r : rd) max_time = std::min(max_time, r.last_ts); }
  const uint32_t warm_ts = (uint32_t)(cfg.warmup * max_time);
  std::vector<uint64_t> salt(K); for (int t = 0; t < K; t++) salt[t] = splitmix((uint64_t)t + 1);

  // k-way merge by timestamp (ties broken by tenant index); fn(rec, tenant)
  auto replay = [&](auto &&fn) {
    while (true) {
      int best = -1; uint32_t bts = UINT32_MAX;
      for (int t = 0; t < K; t++) { const TraceRec *r = rd[t].peek(); if (r) { uint32_t ts = (uint32_t)(r->ts * tscale[t]); if (ts < bts) { bts = ts; best = t; } } }
      if (best < 0 || bts > max_time) break;
      TraceRec r = *rd[best].peek(); rd[best].next(); r.ts = bts;
      r.key ^= salt[best]; if (r.key == 0) r.key = 1;
      fn(r, best);
    }
  };

  if (stats) {
    HashMap seen; seen.init(1 << 22); std::vector<int64_t> fp(K, 0); std::vector<uint64_t> req(K, 0), rds(K, 0);
    replay([&](const TraceRec &r, int t) {
      req[t]++; if (op_is_read(r.op)) rds[t]++;
      if (seen.get(r.key) == NIL) { seen.put(r.key, 1); fp[t] += (int64_t)r.key_size + r.val_size; }
    });
    int64_t tot = 0; for (auto x : fp) tot += x;
    printf("{\"tenants\":%d,\"max_time\":%u,\"footprint_bytes\":%" PRId64 ",\"per_tenant\":[", K, max_time, tot);
    for (int t = 0; t < K; t++) printf("%s{\"trace\":\"%s\",\"requests\":%" PRIu64 ",\"reads\":%" PRIu64 ",\"footprint_bytes\":%" PRId64 "}",
                                       t ? "," : "", files[t].c_str(), req[t], rds[t], fp[t]);
    printf("]}\n");
    return 0;
  }

  if (!cap) cap = (int64_t)(cap_frac * (double)footprint);
  if (cap <= 0) { fprintf(stderr, "need --cap, or --cap-frac with --footprint\n"); return 1; }

  // shared: one Sim; partitioned: K Sims of cap/K each
  const bool util = (mode == "utility");
  const bool fair = (mode == "fairshare") || util;
  const int nsims = (mode == "partitioned" || fair) ? K : 1;
  std::vector<Sim> sims(nsims);
  for (int i = 0; i < nsims; i++) {
    Sim &sm = sims[i]; sm.cfg = cfg;
    if (!parse_policy(sm.cfg, sm.pol, sm.emode)) { fprintf(stderr, "unknown policy %s\n", cfg.policy.c_str()); return 1; }
    sm.cap = (nsims == 1) ? cap : (fair ? cap : cap / K);  // fairshare: capacity enforced jointly below
    sm.map.init(1 << 20); sm.fw.init((size_t)max_time + 40u * 86400u);
    sm.last_ttl.init(1 << 18); sm.last_size.init(1 << 18);
    sm.set_tenants(K);
    if (nsims == 1 && guard > 0) sm.t_guard.assign(K, (int64_t)(guard * (double)cap / K));
  }

  // utility mode: per-tenant ghost FIFO of evicted keys (byte-capped) and decayed ghost-hit counters
  struct Ghost { std::vector<std::pair<uint64_t, uint32_t>> q; size_t head = 0; int64_t bytes = 0; HashMap set; };
  std::vector<Ghost> ghost(K); std::vector<double> ghits(K, 0.0); uint64_t nreq = 0;
  const int64_t ghost_cap = (int64_t)(ghost_frac * (double)cap / K);
  for (auto &g : ghost) g.set.init(1 << 16);
  auto ghost_add = [&](int u, uint64_t key, uint32_t size) {
    Ghost &g = ghost[u]; g.q.push_back({key, size}); g.bytes += size; g.set.put(key, 1);
    while (g.bytes > ghost_cap && g.head < g.q.size()) { g.bytes -= g.q[g.head].second; g.set.erase(g.q[g.head].first); g.head++; }
    if (g.head > (1u << 20) && g.head * 2 > g.q.size()) { g.q.erase(g.q.begin(), g.q.begin() + g.head); g.head = 0; }
  };
  // time-averaged cache share per tenant (sampled once per trace second, measured period only)
  std::vector<long double> share(K, 0); uint64_t share_n = 0; uint32_t last_sec = 0;
  auto t0 = std::chrono::steady_clock::now();
  replay([&](const TraceRec &r, int t) {
    Sim &sm = sims[nsims == 1 ? 0 : t];
    if (!sm.measuring && r.ts >= warm_ts) for (auto &x : sims) x.measuring = true;
    if (sims[0].measuring && r.ts != last_sec) {
      for (uint32_t s = last_sec; s < r.ts; s++) {
        for (int u = 0; u < K; u++) share[u] += (long double)(nsims == 1 ? sims[0].t_used[u] : sims[u].t_used[u]);
        share_n++;
      }
      last_sec = r.ts;
    } else if (!sims[0].measuring) last_sec = r.ts;
    sm.cur_tenant = t;
    if (util) {
      if (++nreq % decay_every == 0) for (auto &h : ghits) h *= 0.5;
      if (op_is_read(r.op) && sm.map.get(r.key) == NIL && ghost[t].set.get(r.key) != NIL) ghits[t] += 1.0;
    }
    sm.access(r);
    if (fair) {  // joint capacity: evict from the tenant furthest above its entitlement
      int64_t total = 0; for (auto &x : sims) total += x.used;
      const double ent = (double)cap / K;
      while (total > cap) {
        int v = -1; double worst = -1;
        if (util) {  // lowest marginal utility among tenants above their floor
          double best = 1e300;
          for (int u = 0; u < K; u++) if (sims[u].n_obj > 0 && sims[u].used > floor_frac * ent) {
            double mu = ghits[u] / (double)std::max<int64_t>(ghost_cap, 1);
            if (mu < best || (mu == best && sims[u].used > (v >= 0 ? sims[v].used : -1))) { best = mu; v = u; }
          }
        }
        if (v < 0) for (int u = 0; u < K; u++) if (sims[u].n_obj > 0) { double ratio = sims[u].used / ent; if (ratio > worst) { worst = ratio; v = u; } }
        if (v < 0) break;
        // evict one object of tenant v (remember it in v's ghost)
        uint32_t vi = (sims[v].pol == P_SIEVE) ? NIL : sims[v].tail;
        int64_t before = sims[v].used;
        if (util) {
          // peek the victim the SIEVE hand would choose: replicate evict_one's choice via a wrapper
          uint64_t key_before_n = sims[v].n_obj; (void)key_before_n;
        }
        (void)vi;
        sims[v].evict_one();
        if (util && sims[v].last_evicted_key) ghost_add(v, sims[v].last_evicted_key, sims[v].last_evicted_size);
        total -= before - sims[v].used;
      }
    }
  });
  double secs = std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count();

  uint64_t R = 0, M = 0, skips = 0, hs = 0;
  std::vector<uint64_t> tr(K, 0), tm(K, 0);
  for (int i = 0; i < nsims; i++) { for (int t = 0; t < K; t++) { tr[t] += sims[i].t_reads[t]; tm[t] += sims[i].t_miss[t]; } skips += sims[i].guard_skips; hs += sims[i].hand_steps; }
  for (int t = 0; t < K; t++) { R += tr[t]; M += tm[t]; }
  printf("{\"name\":\"%s\",\"policy\":\"%s\",\"mode\":\"%s\",\"guard\":%.3f,\"tenants\":%d,\"cap_bytes\":%" PRId64 ",\"cap_frac\":%.4f,\"max_time\":%u,"
         "\"reads\":%" PRIu64 ",\"miss_ratio\":%.6f,\"guard_skips_per_read\":%.4f,\"hand_steps_per_read\":%.4f,\"sim_seconds\":%.1f,\"per_tenant\":[",
         cfg.name.c_str(), cfg.policy.c_str(), mode.c_str(), guard, K, cap, cap_frac, max_time, R, R ? (double)M / R : 0.0,
         R ? (double)skips / R : 0.0, R ? (double)hs / R : 0.0, secs);
  for (int t = 0; t < K; t++)
    printf("%s{\"trace\":\"%s\",\"reads\":%" PRIu64 ",\"miss_ratio\":%.6f,\"mean_share\":%.4f}", t ? "," : "", files[t].c_str(), tr[t],
           tr[t] ? (double)tm[t] / tr[t] : 0.0, share_n ? (double)(share[t] / share_n) / (double)cap : 0.0);
  printf("]}\n");
  return 0;
}
