"""Paths and file helpers shared by the scripts."""
import csv
import os

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")
OUT = os.path.join(HERE, "out")


def data(name):
    """Rows of a CSV file in data/, as dictionaries of strings."""
    with open(os.path.join(DATA, name), encoding="utf-8") as f:
        return list(csv.DictReader(f))


def made(name):
    """Rows of a CSV file written by one of the check scripts in out/."""
    with open(os.path.join(OUT, name), encoding="utf-8") as f:
        return list(csv.DictReader(f))


def save_csv(name, rows):
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, name), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()), lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def check(label, ok):
    """Print the outcome of one consistency check and stop the run if it fails."""
    print(("ok    " if ok else "FAIL  ") + label)
    if not ok:
        raise SystemExit("check failed: " + label)
