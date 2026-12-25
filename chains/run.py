#!/usr/bin/env python3
"""Run the sweeps.  One JSON line per ledger in results/raw/<sweep>.jsonl;
rerunning skips the ledgers already there.

    python3 run.py --workers 8              all sweeps
    python3 run.py --sweep main --limit 2   a quick look

Calibration seeds (0..) are used only to choose thresholds; the tables are
computed on the test seeds (1000..).
"""
import argparse
import json
import multiprocessing as mp
import os
import sys
import time

from chaintrace.evaluate import evaluate
from chaintrace.synth import SCENARIOS, Config

CALIBRATE = range(0, 40)
TEST = range(1000, 1200)

# sweep name -> (scenarios, changes to Config, calibration seeds, test seeds)
SWEEPS = {"main": (SCENARIOS, {}, CALIBRATE, TEST)}
for name, key, values in (("background", "background", (2000, 18000)),
                          ("commingle", "commingle", (0.0, 0.8)),
                          ("careless", "careless", (0.0, 1.0)),
                          ("ids", "ids", (0.0, 1.0)),
                          ("dust", "dust", (0.0, 0.9))):
    for v in values:
        SWEEPS[f"{name}_{v}"] = (("combo",), {key: v}, range(0), range(2000, 2100))

def one(job):
    sweep, scenario, seed = job
    t = time.time()
    try:
        out = evaluate(seed, scenario, Config(**SWEEPS[sweep][1]))
    except Exception as e:                 # record and go on with the other ledgers
        return sweep, {"scenario": scenario, "seed": seed, "error": repr(e)}
    out["sweep"], out["seconds"] = sweep, round(time.time() - t, 2)
    return sweep, out


def limit_memory(gb):
    try:
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (int(gb * 2 ** 30),) * 2)
    except (ImportError, ValueError, OSError):
        pass


def free_gb():
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemAvailable"):
                    return int(line.split()[1]) / 2 ** 20
    except OSError:
        pass
    return float("inf")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sweep", action="append", help="default: all")
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--limit", type=int, help="ledgers per scenario and seed set")
    ap.add_argument("--out", default="results/raw")
    ap.add_argument("--mem-gb", type=float, default=2.0, help="address-space cap per worker")
    ap.add_argument("--floor-gb", type=float, default=2.0, help="do not start below this much free memory")
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)
    jobs = []
    for sweep in args.sweep or list(SWEEPS):
        scenarios, _, calibrate, test = SWEEPS[sweep]
        done = set()
        path = os.path.join(args.out, sweep + ".jsonl")
        if os.path.exists(path):
            with open(path) as f:
                for line in f:
                    try:
                        r = json.loads(line)
                        done.add((r["scenario"], r["seed"]))
                    except ValueError:
                        pass
        for seeds in (calibrate, test):
            for seed in list(seeds)[:args.limit]:
                jobs += [(sweep, s, seed) for s in scenarios if (s, seed) not in done]
    if free_gb() < args.floor_gb + args.workers * 0.5:
        sys.exit(f"only {free_gb():.1f} GB free; not starting")
    print(len(jobs), "ledgers,", args.workers, "workers", flush=True)
    t = time.time()
    with mp.Pool(args.workers, initializer=limit_memory, initargs=(args.mem_gb,), maxtasksperchild=50) as pool:
        for i, (sweep, out) in enumerate(pool.imap_unordered(one, jobs), 1):
            name = "errors.log" if "error" in out else sweep + ".jsonl"
            with open(os.path.join(args.out, name), "a") as f:
                f.write(json.dumps(out) + "\n")
            if i % 50 == 0 or i == len(jobs):
                print(f"{i}/{len(jobs)} after {time.time() - t:.0f}s", flush=True)


if __name__ == "__main__":
    main()
