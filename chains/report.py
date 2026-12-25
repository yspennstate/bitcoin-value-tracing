#!/usr/bin/env python3
"""Tables (results/tables.md, results/summary.json) and figures from the sweep
output in results/raw/.

For each method and target the threshold is the one with the best mean F1 on the
calibration ledgers (seeds below 1000); every number reported is computed on the
other ledgers.  Intervals are 95% bootstrap intervals over ledgers, resampled
within scenario.
"""
import json
import os
import sys
from collections import defaultdict

import numpy as np

SCEN = ["peel", "fan", "swap", "bridge", "mix", "combo"]
RULES = ["poison", "proportional", "fifo", "lifo", "largest"]
VIEW_NAMES = ["raw", "swaps", "bridges", "full", "noids"]
NAME = {"largest": "marked-to-largest", "fifo": "FIFO", "lifo": "LIFO"}
MAIN = [f"{r}/{v}" for v in ("raw", "full") for r in RULES] + [
    "ttr/published", "ttr/full", "appr/raw", "appr/full", "reach/full", "flowscope/whole", "flowscope/seeded"]
OUT = "results"
B = 2000


def label(method):
    kind, view = method.split("/")
    return f"{NAME.get(kind, {'ttr': 'TTR', 'appr': 'local push', 'reach': 'reachability', 'flowscope': 'FlowScope', 'maxflow': 'temporal max flow'}.get(kind, kind))}, {view}"


def load():
    data = defaultdict(list)
    for f in sorted(os.listdir(os.path.join(OUT, "raw"))):
        if f.endswith(".jsonl"):
            with open(os.path.join(OUT, "raw", f)) as fh:
                for line in fh:
                    r = json.loads(line)
                    data[r["sweep"]].append(r)
    for rows in data.values():
        rows.sort(key=lambda r: (r["scenario"], r["seed"]))
    return data


def scores(row, target):
    """precision (None if nothing flagged), recall, F1 (None if nothing to find)."""
    tp, fp, fn = row[:3] if target == "acct" else row[3:6]
    if tp + fn == 0:
        return None
    return (tp / (tp + fp) if tp + fp else None, tp / (tp + fn), 2 * tp / (2 * tp + fp + fn))


def choose(rows, method, target):
    best, tau = -1.0, None
    for t in rows[0]["methods"][method]["rows"]:
        vals = [s[2] for r in rows if (s := scores(r["methods"][method]["rows"][t], target))]
        m = float(np.mean(vals)) if vals else 0.0
        if m > best + 1e-12:
            best, tau = m, t
    return tau


WEIGHTS = {}          # group size -> B resamples, as how often each ledger is drawn


def interval(values, groups, rng):
    """Mean and bootstrap interval, resampling within each group."""
    values, groups = np.asarray(values, float), np.asarray(groups)
    if not len(values):
        return None
    total = np.zeros(B)
    for g in np.unique(groups):
        v = values[groups == g]
        n = len(v)
        if n not in WEIGHTS:
            WEIGHTS[n] = rng.multinomial(n, np.full(n, 1 / n), size=B).astype(float)
        total += WEIGHTS[n] @ v
    lo, hi = np.percentile(total / len(values), [2.5, 97.5])
    return [float(values.mean()), float(lo), float(hi)]


def measure(rows, method, target, tau, rng):
    got = defaultdict(lambda: ([], []))
    for r in rows:
        m = r["methods"][method]
        row = m["rows"][tau]
        s = scores(row, target)
        if not s:
            continue
        found = {"precision": s[0], "recall": s[1], "f1": s[2], "flagged_any": float(s[0] is not None)}
        ap = m.get("ap" if target == "acct" else "cash_ap")
        found["ap"] = ap
        if target == "cash" and row[6] is not None:
            found["value_recall"] = row[6]
            found["value_precision"] = row[6] / row[7] if row[7] > 0 else None
        for k, v in found.items():
            if v is not None:
                got[k][0].append(v)
                got[k][1].append(r["scenario"])
    return {k: interval(v, g, rng) for k, (v, g) in got.items()}


def paired(rows, method, other, target, taus, rng):
    """F1 of method minus F1 of other on the same ledgers."""
    if method not in taus[target]:
        return None
    diffs, groups = [], []
    for r in rows:
        a = scores(r["methods"][method]["rows"][taus[target][method]], target)
        b = scores(r["methods"][other]["rows"][taus[target][other]], target)
        if a and b:
            diffs.append(a[2] - b[2])
            groups.append(r["scenario"])
    return interval(diffs, groups, rng)


def fmt(x, ci=True):
    if x is None:
        return "-"
    return f"{x[0]:.3f} ({x[1]:.3f}-{x[2]:.3f})" if ci else f"{x[0]:.2f}"


def table(head, rows):
    out = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    out += ["| " + " | ".join(r) + " |" for r in rows]
    return "\n".join(out) + "\n"


def main():
    if "--figures" in sys.argv:           # redraw from summary.json alone
        with open(os.path.join(OUT, "summary.json"), encoding="utf-8") as f:
            d = json.load(f)
        figures(d["overall"], d["by_scenario"], d["sensitivity"], list(d["overall"]["acct"]), list(d["overall"]["cash"]))
        return
    data = load()
    rng = np.random.default_rng(1)
    main_rows = data["main"]
    cal = [r for r in main_rows if r["seed"] < 1000]
    test = [r for r in main_rows if r["seed"] >= 1000]
    methods = list(test[0]["methods"])
    acct = [m for m in methods if not m.startswith("maxflow")]
    taus = {t: {m: choose(cal, m, t) for m in (acct if t == "acct" else methods)} for t in ("acct", "cash")}
    res = {t: {m: measure(test, m, t, taus[t][m], rng) for m in taus[t]} for t in taus}
    per = {s: [r for r in test if r["scenario"] == s] for s in SCEN}
    by = {t: {m: {s: measure(per[s], m, t, taus[t][m], rng) for s in SCEN} for m in taus[t]} for t in taus}

    md = []
    n = {s: len(per[s]) for s in SCEN}
    md.append(f"Test ledgers: {len(test)} ({', '.join(f'{s} {n[s]}' for s in SCEN)}); calibration ledgers: {len(cal)}.\n")
    sizes = [(s, np.mean([r["txs"] for r in per[s]]), np.mean([r["accounts"] for r in per[s]]),
              np.median([r["truth"] for r in per[s]]), np.median([r["cash"] for r in per[s]]),
              np.mean([r["deposits"] for r in per[s]])) for s in SCEN]
    md.append("## Ledger sizes (test)\n\n" + table(
        ["scenario", "transactions", "accounts", "thief accounts (median)", "cash-out addresses (median)", "all deposit addresses"],
        [[s, f"{a:.0f}", f"{b:.0f}", f"{c:.0f}", f"{d:.0f}", f"{e:.0f}"] for s, a, b, c, d, e in sizes]))

    md.append("## Thief accounts, all scenarios\n\n" + table(
        ["method", "threshold", "precision", "recall", "F1", "average precision"],
        [[label(m), taus["acct"][m], fmt(res["acct"][m].get("precision")), fmt(res["acct"][m]["recall"]),
          fmt(res["acct"][m]["f1"]), fmt(res["acct"][m].get("ap"))] for m in acct]))
    md.append("Precision is the mean over ledgers where the method flagged something.\n")

    md.append("## Cash-out deposit addresses, all scenarios\n\n" + table(
        ["method", "threshold", "precision", "recall", "F1", "average precision", "value recall", "value precision"],
        [[label(m), taus["cash"][m], fmt(res["cash"][m].get("precision")), fmt(res["cash"][m]["recall"]),
          fmt(res["cash"][m]["f1"]), fmt(res["cash"][m].get("ap")), fmt(res["cash"][m].get("value_recall")),
          fmt(res["cash"][m].get("value_precision"))] for m in methods]))

    for t, title in (("acct", "Thief accounts"), ("cash", "Cash-out addresses")):
        for k in ("f1", "precision", "recall"):
            md.append(f"## {title}: {k} by scenario\n\n" + table(
                ["method"] + SCEN,
                [[label(m)] + [fmt(by[t][m][s].get(k)) for s in SCEN] for m in taus[t]]))

    md.append("## Share of ledgers where anything was flagged (thief accounts)\n\n" + table(
        ["method", "share"], [[label(m), fmt(res["acct"][m]["flagged_any"])] for m in acct]))

    columns = [("acct", "all"), ("acct", "mix"), ("acct", "combo"), ("cash", "all"), ("cash", "mix"), ("cash", "combo")]
    md.append("## Paired differences from proportional, full (F1, same ledgers)\n\n" + table(
        ["method"] + [f"{'thief' if t == 'acct' else 'cash-out'}, {s}" for t, s in columns],
        [[label(m)] + [fmt(paired(test if s == "all" else per[s], m, "proportional/full", t, taus, rng))
                       for t, s in columns]
         for m in ("ttr/full", "appr/full", "maxflow/full", "fifo/full", "lifo/full", "largest/full",
                   "proportional/noids", "proportional/bridges", "proportional/swaps", "proportional/raw")]))

    links = defaultdict(lambda: defaultdict(lambda: np.zeros(5)))
    for r in test:
        for k, v in r["links"].items():
            links[k][r["scenario"]][:len(v)] += v
    link_rows = []
    for k, per_s in links.items():
        tot = sum(per_s.values())
        row = [k, f"{tot[0] / tot[1]:.3f}" if tot[1] else "-", f"{tot[0] / tot[2]:.3f}" if tot[2] else "-",
               f"{int(tot[0])}/{int(tot[1])}/{int(tot[2])}"]
        row.append(f"{int(tot[3])}/{int(tot[4])}" if k.startswith("mix") else "-")
        link_rows.append(row)
    md.append("## Linking heuristics (test ledgers pooled)\n\n" + table(
        ["heuristic", "precision", "recall", "right/made/true", "thief withdrawals linked/all"], link_rows))

    sens = {}
    base = [r for r in test if r["scenario"] == "combo"]
    defaults = {"background": 6000, "commingle": 0.35, "careless": 0.35, "ids": 0.5, "dust": 0.3}
    picked = ["poison/full", "proportional/full", "fifo/full", "lifo/full", "largest/full", "proportional/noids",
              "ttr/published", "ttr/full", "appr/full", "flowscope/seeded", "maxflow/full"]
    for factor, default in defaults.items():
        points = {default: base}
        for sweep, rows in data.items():
            if sweep.startswith(factor + "_"):
                points[type(default)(sweep.split("_", 1)[1])] = rows
        if len(points) < 2:
            continue
        xs = sorted(points)
        sens[factor] = {"x": xs, "n": [len(points[x]) for x in xs], "methods": {}}
        for m in picked:
            t = "cash" if m.startswith("maxflow") else "acct"
            sens[factor]["methods"][m] = [measure(points[x], m, t, taus[t][m], rng)["f1"] for x in xs]
        md.append(f"## Sensitivity to {factor} (combo; F1, thresholds from the main calibration)\n\n" + table(
            ["method"] + [f"{factor} = {x} (n={len(points[x])})" for x in xs],
            [[label(m)] + [fmt(v) for v in sens[factor]["methods"][m]] for m in picked]))
        cash = []
        for m in picked:
            vals = [measure(points[x], m, "cash", taus["cash"][m], rng)["f1"] for x in xs]
            cash.append([label(m)] + [fmt(v) for v in vals])
        md.append(f"## Sensitivity to {factor} (combo; cash-out F1)\n\n" + table(
            ["method"] + [f"{factor} = {x}" for x in xs], cash))

    everything = [r for rows in data.values() for r in rows]
    broken = sum(bool(r["conservation_failures"]) for r in everything)
    md.append(f"## Checks and run times\n\nLedgers evaluated: {len(everything)}. Ledgers with a conservation "
              f"failure in any rule or view: {broken}.\n")
    md.append(table(["method", "median seconds", "95th percentile"],
                    [[label(m), f"{np.median([r['methods'][m]['sec'] for r in test]):.3f}",
                      f"{np.percentile([r['methods'][m]['sec'] for r in test], 95):.3f}"] for m in methods]))

    with open(os.path.join(OUT, "tables.md"), "w", newline="\n") as f:
        f.write("# All tables\n\nWritten by report.py. Intervals are 95% bootstrap intervals over ledgers.\n\n"
                + "\n".join(md))
    with open(os.path.join(OUT, "summary.json"), "w", newline="\n") as f:
        json.dump({"taus": taus, "overall": res, "by_scenario": by, "sensitivity": sens,
                   "ledgers": len(everything), "conservation_failures": broken}, f, indent=1)
    figures(res, by, sens, acct, methods)


def figures(res, by, sens, acct, methods):
    try:
        import matplotlib
    except ImportError:
        print("matplotlib not installed; run `python3 report.py --figures` where it is")
        return
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.colors import LinearSegmentedColormap

    ink, muted = "#191919", "#666666"
    plt.rcParams.update({"font.size": 9, "text.color": ink, "axes.labelcolor": ink, "xtick.color": muted,
                         "ytick.color": muted, "axes.edgecolor": "#cccccc", "savefig.dpi": 160})
    os.makedirs("figures", exist_ok=True)
    blues = LinearSegmentedColormap.from_list("b", ["#f4f8fd", "#9cc3f2", "#257de0", "#0c3f7a"])

    fig, axes = plt.subplots(1, 2, figsize=(11, 7.2), gridspec_kw={"width_ratios": [1, 1]})
    for ax, target, names, title in ((axes[0], "acct", MAIN, "Thief accounts (F1)"),
                                     (axes[1], "cash", MAIN + ["maxflow/full"], "Cash-out addresses (F1)")):
        grid = np.array([[by[target][m][s]["f1"][0] for s in SCEN] + [res[target][m]["f1"][0]] for m in names])
        ax.imshow(grid, cmap=blues, vmin=0, vmax=1, aspect="auto")
        for i in range(grid.shape[0]):
            for j in range(grid.shape[1]):
                ax.text(j, i, f"{grid[i, j]:.2f}", ha="center", va="center", fontsize=8,
                        color="white" if grid[i, j] > 0.55 else ink)
        ax.set_xticks(range(len(SCEN) + 1), SCEN + ["all"])
        ax.set_yticks(range(len(names)), [label(m) for m in names])
        ax.axvline(len(SCEN) - 0.5, color="white", lw=3)
        ax.set_title(title, loc="left", fontsize=11)
        ax.tick_params(length=0)
        for s in ax.spines.values():
            s.set_visible(False)
    fig.tight_layout()
    fig.savefig("figures/f1_by_scenario.png")
    plt.close(fig)

    if sens:
        series = [("proportional/full", "#257de0", "o", "-"), ("fifo/full", "#f47230", "s", "-"),
                  ("ttr/full", "#00b894", "^", "-"), ("appr/full", "#8a2f6b", "D", "--")]
        title = {"background": "other transactions", "commingle": "chance a thief wallet is mixed",
                 "careless": "chance of a careless mixer habit", "ids": "share of bridge transfers with an id",
                 "dust": "chance of a decoy payment"}
        fig, axes = plt.subplots(2, 3, figsize=(11, 6.4), sharey=True)
        for ax, (factor, d) in zip(axes.flat, sens.items()):
            for i, (m, color, mark, line) in enumerate(series):
                v = np.array(d["methods"][m])
                x = np.arange(len(d["x"])) + (i - 1.5) * 0.035       # keep the intervals apart
                ax.errorbar(x, v[:, 0], yerr=[v[:, 0] - v[:, 1], v[:, 2] - v[:, 0]],
                            color=color, marker=mark, ls=line, lw=2, ms=6, capsize=0, label=label(m))
            ax.set_xticks(range(len(d["x"])), [str(x) for x in d["x"]])
            ax.set_title(title[factor], loc="left", fontsize=10)
            ax.set_ylim(0, 1.02)
            ax.grid(axis="y", color="#e8e8e8", lw=0.8)
            ax.set_axisbelow(True)
            ax.spines[["top", "right"]].set_visible(False)
        for ax in axes.flat[len(sens):]:
            ax.axis("off")
        axes.flat[0].set_ylabel("F1, thief accounts")
        axes.flat[3].set_ylabel("F1, thief accounts")
        handles, labels = axes.flat[0].get_legend_handles_labels()
        axes.flat[-1].legend(handles, labels, loc="center", frameon=False)
        fig.tight_layout()
        fig.savefig("figures/sensitivity.png")
        plt.close(fig)


if __name__ == "__main__":
    main()
