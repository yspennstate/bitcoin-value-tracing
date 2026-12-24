"""Draw the paper's four figures into out/. Run after the check scripts."""
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patheffects as pe

from common import OUT, data, made

plt.rcParams.update({"font.size": 9, "axes.grid": False, "hatch.linewidth": 0.6, "pdf.fonttype": 42,
                     "axes.spines.top": False, "axes.spines.right": False, "legend.frameon": False})
K, W = "black", "white"  # black and white only; series differ by dash, marker or hatch


def save(fig, name):
    fig.tight_layout()
    fig.savefig(os.path.join(OUT, name), metadata={"CreationDate": None})
    plt.close(fig)


# 1. fragmentation
r = made("fifo_series.csv")
h = [int(x["block"]) / 1000 for x in r]
fig, ax = plt.subplots(1, 2, figsize=(6.4, 2.5))
ax[0].plot(h, [float(x["runs"]) / 1e9 for x in r], color=K, label="runs")
ax[0].plot(h, [float(x["live_out"]) / 1e9 for x in r], color=K, ls="--", label="unspent outputs")
ax[0].set_ylabel("billions")
ax[0].legend()
ax[1].plot(h, [float(x["mean_runs"]) for x in r], color=K)
ax[1].set_ylabel("runs per unspent output")
for a in ax:
    a.set_xlabel("block height (thousands)")
save(fig, "fig_fragmentation.pdf")

# 2. large-to-large share
r = made("flow_series.csv")
h = [int(x["stretch_end"]) / 1000 for x in r]
fig, ax = plt.subplots(2, 1, figsize=(6.4, 3.8), sharex=True, height_ratios=[2, 1.2])
ax[0].plot(h, [float(x["share_into_large_pct"]) for x in r], color="black", lw=1.2, label="all transactions")
s = [(a, x) for a, x in zip(h, r) if x["other_txs_share_pct"]]
ax[0].plot([a for a, _ in s], [float(x["selfpay_txs_share_pct"]) for _, x in s], color=K, lw=0.7, marker="o", ms=3, mfc=W,
           mew=0.7, label="self-paying transactions")
ax[0].plot([a for a, _ in s], [float(x["other_txs_share_pct"]) for _, x in s], color=K, ls="--", lw=0.7,
           marker="^", ms=3, mew=0.5, label="other transactions")
ax[0].set_ylabel("FIFO share into\nlarge outputs (%)")
ax[0].legend(ncol=3, fontsize=8, loc="lower left")
ax[0].set_ylim(91, 100.3)
ax[1].bar(h, [float(x["spent_btc"]) / 1e6 for x in r], width=1.0, color=K)
ax[1].set_ylabel("BTC from large\ninputs (millions)")
ax[1].set_xlabel("last block of the 1,250-block stretch (thousands)")
save(fig, "fig_large_share.pdf")

# 3. depth
BUCKETS = ["1", "2", "3-5", "6-10", "11-30", "31-60", ">60"]
KEYS = ["1", "2", "3_5", "6_10", "11_30", "31_60", "over_60"]
tabs = {int(r["last_block"]): tuple([float(r[side + "_" + k]) for k in KEYS] for side in ("lower", "upper"))
        for r in data("depth_tables.csv")}
fig, ax = plt.subplots(figsize=(6.4, 2.7))
x = range(7)
for i, (tip, hatch) in enumerate(zip(tabs, ["", "/////", "xxxxxxx"])):
    low, up = tabs[tip]
    off = (i - 1) * 0.27
    ax.bar([a + off for a in x], low, width=0.26, color=W, edgecolor=K, lw=0.6, hatch=hatch, label="to block {:,}".format(tip))
    ax.plot([a + off for a in x], up, ls="none", marker="_", ms=11, mew=1.6, color="black", path_effects=[pe.withStroke(linewidth=3.4, foreground="white")],
            label="upper-bound depth" if i == 2 else None)
ax.set_xticks(list(x), BUCKETS)
ax.set_xlabel("number of consecutive large outputs")
ax.set_ylabel("share of BTC placed\nin large outputs (%)")
ax.legend(fontsize=8)
save(fig, "fig_depth.pdf")

# 4. reach
r = made("reach_series.csv")
g = made("reach_growth.csv")
h = [int(x["height"]) / 1000 for x in r]
y = [100 * float(x["frac_of_later"]) for x in r]
lo = [a - 100 * float(x["frac_lo"]) for a, x in zip(y, r)]
hi = [100 * float(x["frac_hi"]) - a for a, x in zip(y, r)]
fig, ax = plt.subplots(1, 2, figsize=(6.4, 2.6))
ax[0].errorbar(h, y, yerr=[lo, hi], color=K, marker="o", ms=3, capsize=2, lw=1)
ax[0].set_ylim(60, 90)
ax[0].set_ylabel("later transactions reached (%)")
ax[0].set_xlabel("block height (thousands)")
for hgt, mark, ls in ((269486, "o", "-"), (410000, "s", "--"), (590000, "^", "-.")):
    s = [x for x in g if int(x["height"]) == hgt]
    ax[1].plot([int(x["hops"]) for x in s], [100 * float(x["share_of_all"]) for x in s], color=K, ls=ls,
               marker=mark, ms=3.5, mfc=W if mark == "s" else K, label="to block {:,}".format(hgt))
ax[1].set_xlabel("hop limit")
ax[1].set_ylabel("mean reach, % of all")
ax[1].legend(fontsize=8)
save(fig, "fig_reach.pdf")
