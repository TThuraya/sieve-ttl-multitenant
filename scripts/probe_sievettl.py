"""usage: vprobe.py ROOT OUT 'label=params;label=params' 'c:frac,c:frac'  -> one JSON line per run (+ debug stderr)"""
import json, subprocess, sys, os, re
from concurrent.futures import ThreadPoolExecutor, as_completed
ROOT, OUT, SPEC, PTS = sys.argv[1:5]
B = os.path.join(ROOT, "NSDI24-SIEVE/libCacheSim/_build/bin/bench")
st = {json.loads(l)["out"]: json.loads(l) for l in open(os.path.join(ROOT, "results/bench_trace_stats.jsonl"))}
V = [x.split("=", 1) for x in SPEC.split(";")]
jobs = []
for pt in PTS.split(","):
    c, f = pt.split(":"); tr = f"traces/bench/c{c}.ttl.bin"; cap = int(float(f) * st[tr]["peak_live_bytes"])
    for lab, p in V: jobs.append((int(c), float(f), lab, p, [B, tr, "sieveTTL", str(cap), p, "-", "0.2", lab]))
def run(j):
    c, f, lab, p, cmd = j
    r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, env={**os.environ, "VT_DEBUG": "1"})
    d = json.loads(r.stdout[r.stdout.rindex('{"name"'):])
    m = re.search(r"fraction seen by reaper ([\d.]+) reaped (\d+)", r.stderr)
    return dict(cluster=c, size=f, variant=lab, params=p, miss=d["miss_ratio"], illegal=d["illegal_hits"], sec=d["seconds"],
                expired_frac=float(m.group(1)) if m else None, reaped=int(m.group(2)) if m else None)
with ThreadPoolExecutor(int(os.environ.get("JOBS", "4"))) as ex, open(os.path.join(ROOT, OUT), "a") as fo:
    for fu in as_completed([ex.submit(run, j) for j in jobs]):
        try: d = fu.result()
        except Exception as e: print("ERR", e, flush=True); continue
        print(json.dumps(d), flush=True); fo.write(json.dumps(d) + "\n"); fo.flush()
