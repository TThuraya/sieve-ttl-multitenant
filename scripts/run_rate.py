#!/usr/bin/env python3
"""Contribution 2, controlled rate experiment: slow down one tenant (stretch its timestamps by s)
against an unchanged fast partner, and measure the slowed tenant's sharing harm under SIEVE and
LRU. Output: results/mt_rate.jsonl (resumable)."""
import json, os, subprocess
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BIN = os.path.join(ROOT, "bin", "mtsim")
PAIRS = [(42, 29), (16, 6), (29, 42)]       # (slowed tenant, fast partner)
SCALES = [1, 2, 4, 8, 16]
SIZES = [0.01, 0.1]
COMMON = ["--ignore-ttl", "--fill-window", "5"]
OUT = os.path.join(ROOT, "results", "mt_rate.jsonl")


def sh(cmd):
    r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    if r.returncode: raise RuntimeError(" ".join(cmd) + r.stderr)
    return json.loads(r.stdout)


def job(args):
    (x, y), s, size, pol, mode = args
    tenants = f"traces/bin/cluster{x}.bin,traces/bin/cluster{y}.bin"
    ts = f"{s},1"
    fp = sh([BIN, "--tenants", tenants, "--time-scale", ts, "--stats"])["footprint_bytes"]
    d = sh([BIN, "--tenants", tenants, "--time-scale", ts, "--cap-frac", str(size), "--footprint", str(fp),
            "--policy", pol, "--mode", mode, "--name", f"{x}slow{s}+{y}|{pol}-{mode}"] + COMMON)
    d.update({"slowed": x, "partner": y, "scale": s})
    return d


done = set()
if os.path.exists(OUT):
    for l in open(OUT):
        d = json.loads(l); done.add((d["name"], round(d["cap_frac"], 4)))
jobs = [(p, s, z, pol, md) for p in PAIRS for s in SCALES for z in SIZES for pol in ("lru", "sieve") for md in ("shared", "partitioned")
        if (f"{p[0]}slow{s}+{p[1]}|{pol}-{md}", round(z, 4)) not in done]
print(len(jobs), "runs", flush=True)
with ThreadPoolExecutor(max_workers=int(os.environ.get("JOBS", "4"))) as ex, open(OUT, "a") as f:
    for i, d in enumerate(ex.map(job, jobs), 1):
        f.write(json.dumps(d) + "\n"); f.flush()
        if i % 20 == 0: print(f"{i}/{len(jobs)}", flush=True)
print("finished")
