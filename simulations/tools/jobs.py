"""Run the plan with a few low-priority workers on a shared machine.

Each worker runs at nice 19 under an address-space cap; a job starts only while
the machine has at least FLOOR_GB available.  Finished jobs are skipped on a
rerun.  A file named STOP in the working folder stops new launches.
"""
import json
import os
import resource
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from plan import plan  # noqa: E402

WORKERS = int(os.environ.get("WORKERS", "6"))
FLOOR_GB = 30


def available_gb():
    for line in open("/proc/meminfo"):
        if line.startswith("MemAvailable"):
            return int(line.split()[1]) / 1048576
    return 0


def start(job):
    group, seed, cmd, params, cap = job
    out = f"results/raw/{group}__s{seed}.csv"
    args = ["./flowsim", cmd] + [f"{k}={v}" for k, v in params.items()]

    def limits():
        os.nice(19)
        lim = cap * 1024 ** 3
        resource.setrlimit(resource.RLIMIT_AS, (lim, lim))

    f = open(out + ".tmp", "w")
    p = subprocess.Popen(args, stdout=f, stderr=subprocess.PIPE, preexec_fn=limits, text=True)
    return p, f, out, args, time.time()


def main():
    os.makedirs("results/raw", exist_ok=True)
    jobs = [j for j in plan() if not os.path.exists(f"results/raw/{j[0]}__s{j[1]}.csv")]
    print(time.strftime("%FT%TZ", time.gmtime()), "jobs to run", len(jobs), flush=True)
    running, failed = [], 0
    while jobs or running:
        while jobs and len(running) < WORKERS and not os.path.exists("STOP") and available_gb() > FLOOR_GB:
            running.append(start(jobs.pop(0)))
        if not running and (os.path.exists("STOP")):
            break
        time.sleep(2)
        for item in running[:]:
            p, f, out, args, t0 = item
            if p.poll() is None:
                continue
            running.remove(item)
            f.close()
            err = p.stderr.read()
            if p.returncode == 0:
                os.replace(out + ".tmp", out)
                rec = dict(out=out, args=args, seconds=round(time.time() - t0, 1))
                open("results/runs.jsonl", "a").write(json.dumps(rec) + "\n")
                print("done", out, rec["seconds"], "s, left", len(jobs), flush=True)
            else:
                failed += 1
                print("FAILED", out, p.returncode, err.strip()[-300:], flush=True)
    print("STOPPED" if os.path.exists("STOP") else "FINISHED", "failed", failed, "unstarted", len(jobs), flush=True)


if __name__ == "__main__":
    main()
