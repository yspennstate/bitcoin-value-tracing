"""Regenerate every table and figure of the paper into out/ and compare the tables with the printed ones.

    python run_all.py
"""
import os
import subprocess
import sys

from common import HERE, OUT

for script in ("check_fifo.py", "check_flows.py", "check_depth.py", "check_reach.py", "make_tables.py",
               "figures.py"):
    print("==", script, flush=True)
    subprocess.run([sys.executable, os.path.join(HERE, script)], check=True)

print("== comparison with the tables printed in the paper")
expected = os.path.join(HERE, "expected")
bad = 0
for name in sorted(os.listdir(expected)):
    with open(os.path.join(expected, name), encoding="utf-8") as f:
        a = f.read().split("\n")
    with open(os.path.join(OUT, name), encoding="utf-8") as f:
        b = f.read().split("\n")
    same = [x.rstrip() for x in a] == [x.rstrip() for x in b]
    bad += not same
    print(("ok    " if same else "FAIL  ") + name)
if bad:
    raise SystemExit("%d tables differ from the paper" % bad)
print("all tables match; figures are in out/")
