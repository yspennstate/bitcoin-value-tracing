"""Draw the figures from the pooled tables in results/.  Needs matplotlib.

Every figure is written to figures/ as PDF and PNG.  Error bars are two standard
errors over replicas; the number of replicas is in the n column of the tables.
"""
import csv
import math
import os
from collections import defaultdict

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NAMES = {"fifo": "FIFO", "lifo": "LIFO", "prop": "proportional", "large": "largest-first",
         "tiho": "marked-to-largest", "poison": "poison", "rot": "rotated FIFO"}
STYLE = {"fifo": ("C0", "o"), "lifo": ("C3", "s"), "prop": ("C2", "^"), "large": ("C1", "v"),
         "tiho": ("C4", "D"), "poison": ("0.3", "x"), "rot": ("C5", "o")}


def table(name):
    """group -> (rule, metric) -> [(time, mean, sem)], sorted by time"""
    out = defaultdict(lambda: defaultdict(list))
    with open(os.path.join(ROOT, "results", name + ".csv"), encoding="utf-8") as f:
        for r in csv.DictReader(f):
            sem = float(r["sem"])
            out[r["group"]][r["rule"], r["metric"]].append(
                (float(r["time"]), float(r["mean"]), 0.0 if math.isnan(sem) else sem))
    for rows in out.values():
        for pts in rows.values():
            pts.sort()
    return out


def bars(ax, x, mean, sem, log=False, **kw):
    """Points with bars of two standard errors, cut off above zero on a log axis."""
    up = [2 * s for s in sem]
    down = [min(2 * s, 0.9 * m) for m, s in zip(mean, sem)] if log else up
    ax.errorbar(x, mean, yerr=[down, up], **kw)


def line(ax, rows, rule, label=None, log=False, **kw):
    t, m, s = zip(*rows)
    color, marker = STYLE[rule]
    kw.setdefault("color", color)
    bars(ax, t, m, s, log=log, marker=marker, ms=3, lw=1, label=label or NAMES[rule], **kw)


def save(fig, name):
    fig.tight_layout()
    fig.savefig(os.path.join(ROOT, "figures", name + ".png"), dpi=170)
    fig.savefig(os.path.join(ROOT, "figures", name + ".pdf"), metadata={"CreationDate": None})
    plt.close(fig)


def shrink(N, k, a):
    """The factor lambda of the exact decay formula; a = 0 stands for equal shares."""
    if a == 0:
        return 1 - (k - 1) / (N - 1)
    return 1 - k * (k - 1) * (N * a + 1) / ((k * a + 1) * N * (N - 1))


def decay():
    groups = sorted(table("decay").items())
    check = sorted(table("decaycheck").items())
    fig, axes = plt.subplots(1, 2, figsize=(11, 4.3))
    for i, (g, rows) in enumerate(groups + check):
        kind, N, k, a = g.split("_")
        N, k, a = int(N[1:]), int(k[1:]), float(a[1:])
        lam = shrink(N, k, a)
        pts = rows["prop", "D"]
        d0 = pts[0][1]
        x = [-t * math.log(lam) for t, _, _ in pts]
        second = kind == "decaycheck"
        label = "N=%d k=%d %s%s" % (N, k, "equal shares" if a == 0 else "a=%g" % a,
                                    ", second set" if second else "")
        style = dict(fmt="s" if second else "o", ms=3, color="k" if second else "C%d" % i)
        bars(axes[0], x, [m / d0 for _, m, _ in pts], [s / d0 for _, _, s in pts],
             log=True, label=label, **style)
        bars(axes[1], x, [m / d0 / lam ** t for t, m, _ in pts],
             [s / d0 / lam ** t for t, _, s in pts], label=label, **style)
    axes[0].plot([0, 7], [1, math.exp(-7)], color="k", lw=0.8, label="formula")
    axes[0].set(yscale="log", ylabel="mean D(t) / D(0), proportional rule")
    axes[1].axhline(1, color="k", lw=0.8)
    axes[1].set(ylabel="simulation / formula")
    for ax in axes:
        ax.set_xlabel("-t log(lambda), t in transactions")
    axes[0].legend(fontsize=7)
    save(fig, "decay")


def rules():
    d = table("rules")
    big = d["rules_N1000000"]
    fig, axes = plt.subplots(1, 2, figsize=(10, 4))
    for rule in ("fifo", "large", "tiho", "prop"):
        line(axes[0], [p for p in big[rule, "energy"] if p[0] > 0], rule, log=True)
    tau = list(range(1, 36))
    axes[0].plot(tau, [math.exp(-x / 3) for x in tau], "k:", lw=0.8, label="exp(-tau/3)")
    tau = list(range(5, 101))
    axes[0].plot(tau, [4 / x for x in tau], "k--", lw=0.8, label="4/tau")
    axes[0].set(xscale="log", yscale="log", ylim=(1e-5, 2), xlabel="tau (generations)", ylabel="energy E")
    for rule in ("fifo", "large", "tiho", "prop", "poison"):
        line(axes[1], big[rule, "holders1pct" if rule != "poison" else "holders"], rule)
    axes[1].set(xscale="symlog", xlabel="tau (generations)",
                ylabel="share of coins at least 1% marked")
    for ax in axes:
        ax.legend(fontsize=7)
    fig.suptitle("N = 1,000,000 coins, 10% marked, k = 2, a = 1 (3 replicas)", fontsize=9)
    save(fig, "rules")


def fifo_constant():
    d, long = table("fifoc"), table("fifolong")
    fig, axes = plt.subplots(1, 4, figsize=(12, 3.4), sharex=True)
    for ax, k in zip(axes, (2, 3, 5, 10)):
        for i, a in enumerate((0.3, 1, 3)):
            name = "k%d_a%g" % (k, a)
            sets = [([p for p in d["fifoc_" + name]["fifo", "energy"] if p[0] >= 1],
                     dict(marker="o", ms=3, lw=1, label="a=%g, N=1e5" % a))]
            if "fifolong_" + name in long:
                sets.append(([p for p in long["fifolong_" + name]["fifo", "energy"] if p[0] >= 100],
                             dict(marker="x", ms=4, lw=0.8, ls=":", label="a=%g, N=1e4" % a)))
            for pts, style in sets:
                t, m, s = zip(*pts)
                bars(ax, t, [x * y for x, y in zip(t, m)], [x * y for x, y in zip(t, s)],
                     color="C%d" % i, **style)
        ax.axhline(2 * k / (k - 1), color="k", ls="--", lw=0.8)
        ax.set(xscale="log", title="k = %d" % k, xlabel="tau")
    axes[0].set_ylabel("tau E(tau), FIFO")
    axes[0].legend(fontsize=6)
    save(fig, "fifo_constant")


def source():
    d = table("source")
    fine = table("sourcefine")["sourcefine_b0.5"]
    fig, axes = plt.subplots(1, 3, figsize=(13, 4))
    g = d["source_b1"]
    for rule in ("fifo", "large", "prop", "lifo"):
        line(axes[0], [p for p in g[rule, "left"] if p[0] >= 1 and p[1] > 1e-9], rule, log=True)
    ts = [10 ** (x / 10) for x in range(15, 41)]
    axes[0].plot(ts, [16 * math.pi / t ** 2 for t in ts], "k--", lw=0.8, label="16 pi / t^2")
    axes[0].set(xscale="log", yscale="log", ylim=(1e-8, 2), xlabel="steps t",
                ylabel="mean marked share left (b = 1)")

    xs = [1, 4, 16, 64, 256, 1024]
    fine_x = [10 ** (i / 20) for i in range(0, 61)]
    cases = ((0.5, fine, "o"), (1.0, d["source_b1"], "s"), (1.5, d["source_b1.5"], "^"))
    for i, (b, h, marker) in enumerate(cases):
        kappa = 2 ** (-b / 2) / math.gamma(1 + b / 2)
        t_end = h["lifo", "tail_1"][-1][0]
        ys = [h["lifo", "tail_%d" % x][-1][1] for x in xs]
        axes[1].plot(xs, ys, marker, color="C%d" % i, label="b = %g, t = %g" % (b, t_end))
        axes[1].plot(fine_x, [math.exp(-kappa * v ** (b / 2) / 4) for v in fine_x], color="C%d" % i, lw=0.8)

        lim = math.gamma(1 + 2 / b) * (4 / kappa) ** (2 / b)
        pts = [p for p in h["lifo", "scaled_left"] if p[0] >= 10]
        t, m, s = zip(*pts)
        bars(axes[2], t, [x / lim for x in m], [x / lim for x in s], color="C%d" % i,
             marker=marker, ms=3, lw=1, label="b = %g" % b)
    axes[1].set(xscale="log", xlabel="x", ylabel="P(t^(2/b) R_t > x), LIFO (lines: limit law)")
    axes[2].axhline(1, color="k", lw=0.8)
    axes[2].set(xscale="log", xlabel="steps t", ylabel="mean of t^(2/b) R_t / its limit")
    for ax in axes:
        ax.legend(fontsize=7)
    save(fig, "source")


def rotation():
    d = table("rot")
    fig, ax = plt.subplots(figsize=(6, 4))
    for i, (g, rows) in enumerate(sorted(d.items())):
        line(ax, rows["rot", "rmse_vs_prop"], "rot", log=True, color="C%d" % i,
             label="N=%s: mean of M rotated FIFO runs" % g.split("_")[1][1:])
        line(ax, rows["fifo", "rmse_vs_prop"], "fifo", log=True, color="C%d" % i, ls=":",
             label="N=%s: FIFO, no rotation" % g.split("_")[1][1:])
    ms = [10 ** (i / 4) for i in range(4, 25)]
    first = d["rot_N50"]["rot", "rmse_vs_prop"][0]
    ax.plot(ms, [first[1] * math.sqrt(first[0] / m) for m in ms], "k--", lw=0.8, label="M^(-1/2)")
    ax.set(xscale="log", yscale="log", xlabel="rotation draws M",
           ylabel="rms distance to proportional / mean coin")
    ax.legend(fontsize=7)
    save(fig, "rotation")


def pool():
    d = table("pool")
    fig, axes = plt.subplots(1, 3, figsize=(12, 3.6), sharex=True)
    pis = sorted({g.split("_")[2] for g in d})
    for ax, metric, label in zip(axes, ("pool_share", "energy", "holders1pct"),
                                 ("marked value inside the pool", "energy E at tau = 100",
                                  "share of coins at least 1% marked")):
        for pi, ls in zip(pis, ("-", "--")):
            for rule in ("fifo", "prop", "large", "tiho"):
                pts = []
                for g, rows in d.items():
                    _, P, p = g.split("_")
                    if p == pi:
                        _, m, s = rows[rule, metric][-1]
                        pts.append((int(P[1:]), m, s))
                line(ax, sorted(pts), rule, log=metric == "pool_share",
                     label=NAMES[rule] + " " + pi.replace("pi", "pi="), ls=ls)
        ax.set(xscale="log", xlabel="pool size P", ylabel=label)
    axes[0].set_yscale("log")
    axes[0].legend(fontsize=6)
    save(fig, "pool")


def accounts():
    d = table("acct")
    fig, axes = plt.subplots(2, 3, figsize=(11, 6.5), sharex=True, sharey=True)
    for row, b in zip(axes, (1, 4)):
        for ax, s in zip(row, ("0", "0.8", "1.2")):
            g = d["acct_N100000_s%s_b%d" % (s, b)]
            for rule in ("fifo", "lifo", "large", "prop"):
                line(ax, [p for p in g[rule, "energy"] if p[1] > 0], rule, log=True)
            ax.set(yscale="log", title="N = 100,000, s = %s, b = %d" % (s, b))
    for ax in axes[1]:
        ax.set_xlabel("transfers per account")
    axes[0][0].set_ylabel("energy E")
    axes[1][0].set_ylabel("energy E")
    axes[0][0].legend(fontsize=7)
    save(fig, "accounts")


def accounts_size():
    d = table("acct")
    fig, axes = plt.subplots(1, 3, figsize=(11, 3.4), sharey=True)
    for ax, s in zip(axes, ("0", "0.8", "1.2")):
        for rule in ("fifo", "lifo", "large", "prop"):
            pts = []
            for N in (1000, 10000, 100000, 1000000):
                rows = d.get("acct_N%d_s%s_b1" % (N, s), {}).get((rule, "energy"), [])
                pts += [(N, m, se) for t, m, se in rows if t == 50]
            line(ax, pts, rule, log=True)
        ax.set(xscale="log", yscale="log", xlabel="accounts N", title="s = %s, b = 1" % s)
    axes[0].set_ylabel("energy E at 50 transfers per account")
    axes[0].legend(fontsize=7)
    save(fig, "accounts_size")


if __name__ == "__main__":
    os.makedirs(os.path.join(ROOT, "figures"), exist_ok=True)
    for fn in (decay, rules, fifo_constant, source, rotation, pool, accounts, accounts_size):
        fn()
        print("ok", fn.__name__)
