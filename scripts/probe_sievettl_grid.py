import json, subprocess, sys, os
from concurrent.futures import ThreadPoolExecutor
ROOT = sys.argv[1]; OUT = sys.argv[2]
B = os.path.join(ROOT, "NSDI24-SIEVE/libCacheSim/_build/bin/bench")
st = {json.loads(l)["out"]: json.loads(l) for l in open(os.path.join(ROOT, "results/bench_trace_stats.jsonl"))}
V0 = [("M3 only", "reap=0,m1=0,refresh=1"), ("M1+M3", "reap=0,refresh=1"), ("M2+M3", "m1=0,refresh=1"),
     ("M1+M2+M3", "refresh=1"), ("cold M2 + M3", "refresh=1,cold-only=1"),
     ("cold M2 adaptive + M3", "refresh=1,cold-only=1,reap-max=16"), ("cold M2 k=4 + M3", "refresh=1,cold-only=1,reap=4")]
V = V0 if os.environ.get("VARIANTS") is None else [v for v in [
    ("M3 only", "reap=0,m1=0,refresh=1"), ("M1+M2+M3", "refresh=1"),
    ("grace auto q.9", "refresh=1,grace=auto"), ("grace auto q.99", "refresh=1,grace=auto,grace-q=0.99"),
    ("grace auto q.9 adaptive", "refresh=1,grace=auto,reap-max=16"), ("grace 3600s", "refresh=1,grace=3600")]
    if v[0] in os.environ["VARIANTS"].split("|")]
pts = [(int(a), float(b)) for a, b in (x.split(":") for x in sys.argv[3].split(","))]
jobs = []
for c, f in pts:
    tr = f"traces/bench/c{c}.ttl.bin"; cap = int(f * st[tr]["peak_live_bytes"])
    for lab, p in V: jobs.append((c, f, lab, [B, tr, "sieveTTL", str(cap), p, "-", "0.2", lab]))
def run(j):
    c, f, lab, cmd = j
    o = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True).stdout
    d = json.loads(o[o.rindex('{"name"'):]); return c, f, lab, d["miss_ratio"], d["illegal_hits"], d["seconds"]
with ThreadPoolExecutor(int(os.environ.get("JOBS", "4"))) as ex, open(OUT, "a") as fo:
    for r in ex.map(run, jobs):
        print(*r, flush=True); fo.write(json.dumps(dict(zip(["cluster", "size", "variant", "miss", "illegal", "sec"], r))) + "\n")
