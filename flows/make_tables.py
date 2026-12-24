"""Write the LaTeX bodies of the paper's tables to out/tab_*.tex. Run after the check scripts."""
import os

from common import OUT, data, made


def write(name, rows):
    with open(os.path.join(OUT, name), "w", encoding="utf-8", newline="\n") as f:
        f.write("".join(" & ".join(r) + r" \\" + "\n" for r in rows))


def n(x):
    return "{:,}".format(int(x)).replace(",", "{,}")


fifo = {int(r["block"]): r for r in made("fifo_series.csv")}
pick = [99999, 209999, 299999, 399999, 499999, 599999, 699999, 799999, 899999, 973528]
write("tab_fifo.tex", [[n(h), n(fifo[h]["txs"]), n(fifo[h]["live_out"]), n(fifo[h]["runs"]),
                        "%.2f" % float(fifo[h]["mean_runs"])] for h in pick])
write("tab_percentiles.tex", [[n(h), n(fifo[h]["run_p50"]), n(fifo[h]["run_p90"]), n(fifo[h]["run_p99"]),
                               n(fifo[h]["run_max"])] for h in (99999, 209999, 299999, 399999, 499999, 549999)])

kind = {"self-paying": "self-paying", "others": "others", "all": "all"}
write("tab_self.tex", [[kind[r["transactions_kind"]], n(r["number"]), n(round(float(r["spent_btc"]))),
                        r"%.2f\%%" % float(r["share_pct"])] for r in made("selfpay_totals.csv")])

B = ["1", "2", "3_5", "6_10", "11_30", "31_60", "over_60"]
depth = data("depth_tables.csv")
rows = []
for r in depth:
    rows.append([n(r["last_block"]), "lower"] + [r["lower_" + b] for b in B])
    rows.append(["", "upper"] + [r["upper_" + b] for b in B])
write("tab_depth.tex", rows)
write("tab_depth_checks.tex", [[n(r["last_block"]), "%.1f" % (float(r["value_btc"]) / 1e6), r["depth_known_pct"],
                                r["shortest_path_over_60_pct"], r["lower_bound_over_60_pct"],
                                r["longest_path_over_60_pct"]] for r in depth])

reach = made("reach_series.csv")
rows, outside = [], []
for r in reach:
    N, k = int(r["transactions"]), int(r["sources"])
    mean, ker = float(r["plain_mean"]), float(r["kernel_mean"])
    plain_later = 2 * (mean - 1) / (N - 1)
    plain_ci = 2 * float(r["plain_ci"]) / (N - 1)
    if abs(mean - ker) > float(r["plain_ci"]):
        outside.append((r["height"], 100 * abs(plain_later - float(r["frac_of_later"])), 100 * plain_ci))
    pairs = N * ker
    exp = len("%d" % int(pairs)) - 1
    rows.append([n(r["height"]), n(N), n(k), r"$%.3f\times10^{%d}$" % (pairs / 10**exp, exp),
                 "%.1f" % (100 * float(r["frac_of_later"])),
                 "[%.1f, %.1f]" % (100 * float(r["frac_lo"]), 100 * float(r["frac_hi"])),
                 r"%.1f $\pm$ %.1f" % (100 * plain_later, 100 * plain_ci)])
write("tab_reach.tex", rows)
for h, diff, half in outside:
    print("block %s: the two estimates differ by %.1f points, half width of the sample mean %.1f" % (h, diff, half))
print("share of later pairs joined, over the thirteen heights: %.1f%% to %.1f%%"
      % (100 * min(float(r["frac_of_later"]) for r in reach), 100 * max(float(r["frac_of_later"]) for r in reach)))
