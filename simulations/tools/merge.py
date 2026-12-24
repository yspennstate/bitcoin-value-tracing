"""Pool the per-seed files of each group into results/<experiment>.csv
with columns group,time,rule,metric,n,mean,sem."""
import csv
import glob
import math
import os
import sys

KEEP = {"total", "energy", "D", "holders", "holders1pct", "share_half", "share_pure", "eff_holders",
        "pool_share", "runs", "value_share", "rmse_vs_prop", "left", "source_left", "scaled_left",
        "log_left_per_step", "positive", "tail_1", "tail_4", "tail_16", "tail_64", "tail_256",
        "tail_1024", "envelope_violations", "checks", "lifo_identity_failures",
        "fifo_identity_failures"}


def main(raw="results/raw", out="results"):
    acc, worst = {}, 0.0
    for path in sorted(glob.glob(os.path.join(raw, "*.csv"))):
        group = os.path.basename(path).rsplit("__s", 1)[0]
        for r in csv.DictReader(open(path)):
            m = r["metric"]
            if m not in KEEP:
                continue
            n, mean, m2 = float(r["n"]), float(r["mean"]), float(r["m2"])
            if m == "total" and r["rule"] != "poison":
                worst = max(worst, abs(mean - 1))  # conservation, checked then dropped
                continue
            key = (group, float(r["time"]), r["rule"], m)
            if key not in acc:
                acc[key] = [n, mean, m2]
            else:
                N, M, S = acc[key]
                d = mean - M
                acc[key] = [N + n, M + d * n / (N + n), S + m2 + d * d * N * n / (N + n)]
    tables = {}
    for key in sorted(acc):
        tables.setdefault(key[0].split("_")[0], []).append(key)
    for exp, keys in tables.items():
        with open(os.path.join(out, exp + ".csv"), "w", newline="") as f:
            w = csv.writer(f, lineterminator="\n")
            w.writerow(["group", "time", "rule", "metric", "n", "mean", "sem"])
            for key in keys:
                n, mean, m2 = acc[key]
                sem = math.sqrt(m2 / (n - 1) / n) if n > 1 else float("nan")
                w.writerow([key[0], "%g" % key[1], key[2], key[3], int(n), "%.7g" % mean, "%.3g" % sem])
    with open(os.path.join(out, "conservation.txt"), "w") as f:
        f.write("largest |marked total / initial - 1| over all conserving rules and runs: %.3g\n" % worst)
    print("merged", len(acc), "rows; worst conservation error", worst)


if __name__ == "__main__":
    main(*sys.argv[1:])
