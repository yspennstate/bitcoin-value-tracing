"""Tables and figures from results/real_<chain>.json (the windows) and
results/day_<chain>.json (one day, with the comparison of the three methods), and from
results/real_cross.json (tracing across chains).

    python report_real.py              write results/tables_real.md
    python report_real.py --figures    draw the figures too (needs matplotlib)
    python report_real.py --more       tables for the further chains (results/more_<chain>.json) and
                                       for single days across years (results/hist<year>_<chain>.json)
"""
import json
import pathlib
import sys

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parent
CHAIN_NAMES = {"bitcoin": "Bitcoin", "ethereum": "Ethereum", "bnb": "BNB Chain", 
               "tron": "Tron", "xrp": "XRP Ledger", "arbitrum": "Arbitrum", "base": "Base",
               "polygon": "Polygon", "optimism": "Optimism", "avalanche": "Avalanche", "litecoin": "Litecoin",
               "dogecoin": "Dogecoin", "bitcoin-cash": "Bitcoin Cash", "dash": "Dash", "zcash": "Zcash (transparent)",
               "ton": "TON", "stellar": "Stellar", "cronos": "Cronos", "provenance": "Provenance", "aptos": "Aptos"}
HUB = 1000
T975 = 2.093                                    # Student t, 19 degrees of freedom


def load(kind="real"):
    out = {}
    for name in CHAIN_NAMES:
        path = ROOT / "results" / ("%s_%s.json" % (kind, name))
        if path.exists():
            out[name] = json.loads(path.read_text())
    return out


def pick(data, rule, opening="min", hub=HUB):
    for run in data["runs"]:
        if (run["rule"], run["opening"], run["hub"]) == (rule, opening, hub):
            return run
    raise KeyError((rule, opening, hub))


def batches(data, run, a, value):
    """Per-batch value of one quantity for asset a, per seed."""
    B = data["meta"]["batches"]
    chosen = data["meta"]["seeds"][str(run["hub"])][data["meta"]["assets"][a]]["chosen"]
    n = np.array([chosen // B + (g < chosen % B) for g in range(B)], dtype=float)
    return np.array([value(run, a * B + g) for g in range(B)]) / n


def interval(x):
    return float(x.mean()), float(T975 * x.std(ddof=1) / np.sqrt(len(x)))


def cell(x, scale=100.0, digits=1):
    m, h = interval(x)
    return "%.*f ± %.*f" % (digits, scale * m, digits, scale * h)


def hops(d):
    return lambda run, g: sum(run["arrived"][g][d])


def moved_within(j):
    return lambda run, g: sum(run["arrived"][g][1][:j + 1])


def total(key):
    return lambda run, g: (sum(run[key][g]) if isinstance(run[key][g], list) else run[key][g])


def table(head, rows):
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    lines += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return "\n".join(lines) + "\n"


def series(results):
    for chain, data in results.items():
        for a, asset in enumerate(data["meta"]["assets"]):
            # a mean over batches needs at least one receipt in each
            if data["meta"]["seeds"][str(HUB)].get(asset, {}).get("chosen", 0) >= data["meta"]["batches"]:
                yield chain, data, a, asset


def tables(results):
    out = []
    rows = []
    for chain, d in results.items():
        m = d["meta"]
        span = "%g days" % m["days"] if m["days"] >= 1 else "%g hours" % (24 * m["days"])
        rows.append([CHAIN_NAMES[chain], "%s, %s" % (m["first_day"], span), "%d" % m["transfers"],
                     "%d" % m["transactions_with_followed_transfers"], "%d" % m["accounts"],
                     "%d" % m["hubs"][str(HUB)], "-" if m["swaps"] is None or len(m["assets"]) == 1 else "%d" % m["swaps"]])
    out.append("### Windows\n\n" + table(["chain", "window from", "transfers followed", "transactions",
                                          "accounts", "hubs", "swaps"], rows))
    rows = []
    for chain, d, a, asset in series(results):
        info = d["meta"]["seeds"][str(HUB)][asset]
        rows.append([CHAIN_NAMES[chain], asset, "%g" % info["minimum"], info["eligible"], info["chosen"]])
    out.append("### Traced receipts\n\n" + table(["chain", "asset", "smallest amount", "eligible receipts",
                                                  "traced"], rows))
    rows = []
    for chain, d, a, asset in series(results):
        for rule in ("proportional", "fifo"):
            run = pick(d, rule)
            rows.append([CHAIN_NAMES[chain], asset, rule] + [cell(batches(d, run, a, hops(k)))
                                                             for k in (1, 2, 3, 5, 8, 12)])
    out.append("### Share of the traced value that made at least k moves (per cent)\n\n"
               + table(["chain", "asset", "rule", "k = 1", "2", "3", "5", "8", "12"], rows))
    rows = []
    for chain, d, a, asset in series(results):
        for rule in ("proportional", "fifo"):
            run = pick(d, rule)
            rows.append([CHAIN_NAMES[chain], asset, rule] + [cell(batches(d, run, a, moved_within(j)))
                                                             for j in range(6)])
    out.append("### Share that had made its first move within a given time (per cent)\n\n"
               + table(["chain", "asset", "rule", "10 min", "1 h", "6 h", "1 day", "3 days", "6 days"], rows))
    rows = []
    for chain, d, a, asset in series(results):
        for rule in ("proportional", "fifo"):
            run = pick(d, rule)
            resting = batches(d, run, a, total("resting"))
            unmoved = batches(d, run, a, total("unmoved"))
            rows.append([CHAIN_NAMES[chain], asset, rule, cell(unmoved), cell(resting - unmoved),
                         cell(batches(d, run, a, total("pooled"))), cell(batches(d, run, a, total("burned"))),
                         cell(batches(d, run, a, lambda r, g: r["lost"][g] + r["dust"][g]))])
    out.append("### Where the value was at the end of the window (per cent)\n\n"
               + table(["chain", "asset", "rule", "never moved", "moved, in an ordinary account", "at a hub",
                        "at the zero address", "dust or unmatched"], rows))
    rows = []
    for chain, d, a, asset in series(results):
        for rule in ("proportional", "fifo"):
            run = pick(d, rule)
            here = batches(d, run, a, lambda r, g: sum(r["pooled"][g]) - r["pooled"][g][a])
            there = batches(d, run, a, lambda r, g: sum(r["resting"][g]) - r["resting"][g][a])
            rows.append([CHAIN_NAMES[chain], asset, rule, cell(here + there),
                         cell(batches(d, run, a, total("converted"))),
                         cell(batches(d, run, a, total("pieces")), 1.0, 2)])
    out.append("### Change of asset and fragmentation\n\n"
               + table(["chain", "asset traced", "rule", "value ending in another asset (per cent)",
                        "value passed through swaps, per 100 receipts (repeats counted)",
                        "holdings with at least 0.001 of a receipt, per receipt"], rows))
    rows = []
    for chain, d, a, asset in series(results):
        # first in, first out with the larger balances moves nothing by construction
        for label, rule, opening, hub in [(x, r, o, h) for r in ("proportional", "fifo") for x, o, h in (
                ("base case", "min", HUB), ("larger opening balances", "cushion", HUB),
                ("hub at 100", "min", 100), ("hub at 10000", "min", 10000)) if (r, o) != ("fifo", "cushion")]:
            if opening == "cushion" and not any(x["opening"] == "cushion" for x in d["runs"]):
                continue                        # Bitcoin has no opening balances
            run = pick(d, rule, opening, hub)
            rows.append([CHAIN_NAMES[chain], asset, rule, label, cell(batches(d, run, a, hops(1))),
                         cell(batches(d, run, a, hops(5))), cell(batches(d, run, a, total("pooled")))])
    out.append("### Sensitivity to the two assumptions (per cent)\n\n"
               + table(["chain", "asset", "rule", "setting", "moved", "made 5 moves", "at a hub"], rows))
    rows = []
    for chain, d in load("day").items():
        r = d["rank"]
        if not r:
            continue

        def mean(key):
            x = np.array([row[key] for row in r if row[key] is not None], dtype=float)
            return "%.2f ± %.2f" % (x.mean(), 1.96 * x.std(ddof=1) / np.sqrt(len(x)))

        def median(key):
            return "%.0f" % np.median([row[key] for row in r])

        rows.append([CHAIN_NAMES[chain], len(r), median("accounts_proportional"), median("accounts_fifo"),
                     median("accounts_rank"), mean("overlap_proportional_fifo"),
                     mean("overlap_proportional_rank"), mean("overlap_fifo_rank"),
                     mean("rank_on_accounts_with_no_flow")])
    out.append("### The three methods on the same ether receipts, one-day window\n\n"
               + table(["chain", "receipts", "accounts, proportional (median)", "accounts, FIFO", "accounts, rank",
                        "overlap of the top 20 (of the shorter list), proportional and FIFO", "proportional and rank", "FIFO and rank",
                        "rank on accounts the value never reached"], rows))
    worst = max(run["conservation_error"] for d in results.values() for run in d["runs"])
    out.append("Largest conservation error over all runs: %.1e.\n" % worst)
    return "\n".join(out)


def cross_batches(run, value):
    """Per-batch value of one quantity of a cross-chain run, per seed."""
    n = np.array(run["seeds_per_batch"], dtype=float)
    return np.array([value(run, g) for g in range(len(n))]) / n


def place(i):
    """Value at rest or at a hub on one chain (the last class is value in transit)."""
    return lambda run, g: run["ended"][g][i] if i < len(run["ended"][g]) else 0.0


def seconds_cell(d, key):
    return "%.0f" % d[key] if key in d else "-"


def cross_tables(c):
    m, links = c["meta"], c["links"]
    names = [CHAIN_NAMES[x] for x in m["chains"]]
    out = ["## Across chains\n", "%s, %d days from %s, %s.\n" % (", ".join(names), m["days"], m["first_day"],
                                                             m["asset"])]
    rows = []
    for route, r in sorted(links["routes"].items()):
        rows.append([route, r["pairs"], "%.1f" % (r["usdc"] / 1e6), "%.1f" % (100.0 * r["same_address"] / r["pairs"]),
                     seconds_cell(r["delay_seconds"], "50"), seconds_cell(r["delay_seconds"], "90")])
    out.append("### Matched bridge transfers\n\n" + table(
        ["route and version", "pairs", "millions of USDC", "same address both sides (per cent)",
         "median delay (s)", "90th percentile (s)"], rows))
    out.append("Of %d burns bound for a chain that was read, made at least an hour before the window closed, "
               "%d found their mint. %d burns went to chains that were not read.\n"
               % (links["matchable_burns"], links["matchable_burns_matched"], links["burns_to_chains_not_read"]))
    if c.get("by_protocol"):
        rows = []
        for key, r in sorted(c["by_protocol"].items()):
            protocol, asset, route = key.split(" ", 2)
            rows.append([protocol, "not read" if asset == "unread" else asset, route, r["pairs"], r["placed"],
                         "-" if r["amount"] is None else "%.1f" % (r["amount"] / 1e6),
                         "%.1f" % (100.0 * r["same_address"] / r["pairs"]),
                         seconds_cell(r["delay_seconds"], "50"), seconds_cell(r["delay_seconds"], "90")])
        out.append("### Matched transfers of the three protocols\n\n" + table(
            ["protocol", "asset", "route", "pairs", "placed in the joined ledger", "millions",
             "same address both sides (per cent)", "median delay (s)", "90th percentile (s)"], rows))
        out.append("A LayerZero (oft) message does not name its token and gives the amount in the token's own "
                   "units, so no total is shown and the pairs include tokens that are not followed. Only those "
                   "placed in the joined ledger are known to be transfers of USDC or USDT.\n")
    a, b = c["rule_on_bridge_events"], c["rule_on_all_transfers"]
    rows = [["bridge events only", a["found"], "%.1f" % (100 * a["precision"]), "%.1f" % (100 * a["recall"]),
             a["found_with_arrivals_shifted_a_day"]],
            ["all dollar transfers of ordinary accounts", b["found"], "-", "-",
             b["found_with_arrivals_shifted_a_day"]]]
    out.append("### The rule of thumb, with arrivals a day late as the control\n\n" + table(
        ["applied to", "matches found", "precision (per cent)", "recall (per cent)",
         "matches in the control"], rows))
    out.append("On the exact pairs, %d of %d have the same address on both sides. The second row applies the "
               "rule to %d sends and %d arrivals of at least %g USDC.\n"
               % (a["exact_same_address"], a["exact"], b["sends"], b["arrivals"], b["floor_usdc"]))
    rows = [[" and ".join(CHAIN_NAMES[x] for x in r["chains"]), r["senders"][0], r["senders"][1], r["both"],
             "%.1f" % (100 * r["share_of_smaller"])] for r in c["shared_senders"]]
    out.append("### Addresses that sent a transaction on two chains\n\n" + table(
        ["chains", "senders on the first", "on the second", "on both", "share of the smaller (per cent)"], rows))
    notes = c["notes"]
    rows = []
    for route, k in sorted(notes["pairs"].items(), key=lambda x: -x[1]):
        d = notes["delay_seconds"].get(route, {})
        rows.append([route, k, seconds_cell(d, "50"), seconds_cell(d, "90")])
    out.append("### Swaps between chains announced in transaction notes\n\n" + table(
        ["from, to and kind of payout", "pairs", "median delay (s)", "90th percentile (s)"], rows))
    out.append("Notes read: " + ", ".join("%s %d" % x for x in sorted(notes["notes"].items())) + ".\n")
    rows = []
    for run in c["runs"]:
        rows.append([run["seed_set"] if run["seed_set"] not in CHAIN_NAMES else CHAIN_NAMES[run["seed_set"]],
                     run["rule"], run["ledger"], cell(cross_batches(run, hops(1))),
                     cell(cross_batches(run, hops(5))), cell(cross_batches(run, total("pooled")))]
                    + [cell(cross_batches(run, place(i))) for i in range(len(names) + 1)])
    rows.sort(key=lambda r: (r[0], r[1], r[2]))
    seeds = ", ".join("%s %d of %d" % (CHAIN_NAMES.get(k, k), v["chosen"], v["eligible"])
                      for k, v in m["seeds"].items())
    out.append("### Tracing on the joined ledger and on the chains kept apart (per cent)\n\n" + table(
        ["receipts on", "rule", "ledger", "moved", "made 5 moves", "at a hub"]
        + ["ended on " + n for n in names] + ["in transit"], rows))
    out.append("Receipts traced, of those eligible: %s. \"Ended on\" counts value at rest or at a hub.\n" % seeds)
    worst = max(run["conservation_error"] for run in c["runs"])
    out.append("Largest conservation error over these runs: %.1e.\n" % worst)
    return "\n".join(out)


def cross_figure(c):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    names = [CHAIN_NAMES[x] for x in c["meta"]["chains"]]
    parts = ["on " + n for n in names] + ["in transit", "zero address", "dust or unmatched"]
    shades = ["0.0", "0.4", "0.65", "0.82", "0.92", "1.0"]
    runs = sorted(c["runs"], key=lambda r: (r["seed_set"], r["rule"], r["ledger"]))
    values, labels = [], []
    for run in runs:
        values.append([cross_batches(run, place(i)).mean() for i in range(len(names) + 1)]
                      + [cross_batches(run, total("burned")).mean(),
                         cross_batches(run, lambda r, g: r["lost"][g] + r["dust"][g]).mean()])
        labels.append("%s, %s, %s" % (CHAIN_NAMES.get(run["seed_set"], run["seed_set"]), run["rule"], run["ledger"]))
    values = 100 * np.array(values)
    fig, ax = plt.subplots(figsize=(8.5, 0.26 * len(labels) + 1.4))
    left = np.zeros(len(labels))
    for k, label in enumerate(parts):
        ax.barh(range(len(labels)), values[:, k], left=left, color=shades[k], edgecolor="black", lw=0.5,
                label=label)
        left += values[:, k]
    ax.set_yticks(range(len(labels)), labels, fontsize=7)
    ax.invert_yaxis()
    ax.set_xlim(0, 100)
    ax.set_xlabel("per cent of traced value at the end of the window")
    ax.legend(fontsize=7, ncol=3, loc="lower center", bbox_to_anchor=(0.4, 1.0), frameon=False)
    fig.tight_layout()
    fig.savefig(ROOT / "figures" / "real_cross.png", dpi=160)
    plt.close(fig)


def figures(results):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    shades = {"ETH": "0.0", "BNB": "0.0", "BTC": "0.0", "XRP": "0.0", "USDC": "0.45", "RLUSD": "0.45", "USDT": "0.7"}
    styles = {"proportional": "-", "fifo": "--"}
    names = list(results)

    def panels(value, x, xlabel, ylabel, path, log=False):
        cols = min(3, len(names))
        rows = -(-len(names) // cols)
        fig, axes = plt.subplots(rows, cols, figsize=(3.3 * cols, 3.0 * rows), sharey=True, squeeze=False)
        for ax in axes.flat[len(names):]:
            ax.set_visible(False)
        for ax, chain in zip(axes.flat, names):
            d = results[chain]
            for a, asset in enumerate(d["meta"]["assets"]):
                if asset not in d["meta"]["seeds"][str(HUB)]:
                    continue
                for rule in ("proportional", "fifo"):
                    y = [interval(batches(d, pick(d, rule), a, value(v))) for v in x]
                    mid = np.array([100 * m for m, _ in y])
                    half = np.array([100 * h for _, h in y])
                    xs = x if not log else [d["meta"]["times"][v] / 3600 for v in x]
                    ax.plot(xs, mid, styles[rule], color=shades[asset], label="%s, %s" % (asset, rule), lw=1.4)
                    ax.fill_between(xs, mid - half, mid + half, color=shades[asset], alpha=0.12, lw=0)
            ax.set_title(CHAIN_NAMES[chain], fontsize=10)
            ax.set_xlabel(xlabel)
            ax.legend(fontsize=7, frameon=False)
            if log:
                ax.set_xscale("log")
        for row in axes:
            row[0].set_ylabel(ylabel)
        axes[0][0].set_ylim(0, 100)
        fig.tight_layout()
        fig.savefig(ROOT / "figures" / path, dpi=160)
        plt.close(fig)

    panels(hops, list(range(1, 13)), "number of moves k", "per cent of value with at least k moves",
           "real_moves.png")
    panels(moved_within, list(range(6)), "hours since receipt", "per cent of value that had moved",
           "real_first_move.png", log=True)

    parts = [("never moved", "1.0"), ("moved, ordinary account", "0.75"), ("hub", "0.45"),
             ("zero address", "0.2"), ("dust or unmatched", "0.0")]
    labels, values = [], []
    for chain, d, a, asset in series(results):
        for rule in ("proportional", "fifo"):
            run = pick(d, rule)
            resting = batches(d, run, a, total("resting")).mean()
            unmoved = batches(d, run, a, total("unmoved")).mean()
            values.append([unmoved, resting - unmoved, batches(d, run, a, total("pooled")).mean(),
                           batches(d, run, a, total("burned")).mean(),
                           batches(d, run, a, lambda r, g: r["lost"][g] + r["dust"][g]).mean()])
            labels.append("%s %s, %s" % (CHAIN_NAMES[chain], asset, rule))
    values = 100 * np.array(values)
    fig, ax = plt.subplots(figsize=(7.5, 0.3 * len(labels) + 1.2))
    left = np.zeros(len(labels))
    for k, (label, shade) in enumerate(parts):
        ax.barh(range(len(labels)), values[:, k], left=left, color=shade, edgecolor="black", lw=0.5, label=label)
        left += values[:, k]
    ax.set_yticks(range(len(labels)), labels, fontsize=8)
    ax.invert_yaxis()
    ax.set_xlim(0, 100)
    ax.set_xlabel("per cent of traced value at the end of the window")
    ax.legend(fontsize=7, ncol=5, loc="lower center", bbox_to_anchor=(0.4, 1.0), frameon=False)
    fig.tight_layout()
    fig.savefig(ROOT / "figures" / "real_fate.png", dpi=160)
    plt.close(fig)


def history_table():
    """One day from several years, the same measurement on each."""
    rows = []
    for path in sorted((ROOT / "results").glob("hist*.json")):
        d = json.loads(path.read_text())
        m = d["meta"]
        for chain, data, a, asset in series({m["chain"]: d}):
            for rule in ("proportional", "fifo"):
                run = pick(data, rule)
                rows.append([CHAIN_NAMES[chain], asset, m["first_day"], rule, "%d" % m["transfers"],
                             data["meta"]["seeds"][str(HUB)][asset]["eligible"],
                             cell(batches(data, run, a, hops(1))), cell(batches(data, run, a, hops(5))),
                             cell(batches(data, run, a, total("pooled")))])
    rows.sort(key=lambda r: (r[0], r[1], r[3], r[2]))
    return ("### One day in several years (receipts from the first quarter of the day, followed to its end; per cent)\n\n"
            + table(["chain", "asset", "day", "rule", "transfers", "eligible receipts", "moved", "made 5 moves",
                     "at a hub"], rows))


def main():
    if "--more" in sys.argv:
        text = tables(load("more")) + "\n" + history_table()
        (ROOT / "results" / "tables_more.md").write_text(text, encoding="utf-8", newline="\n")
        print("wrote results/tables_more.md")
        return
    results = load()
    if not results:
        sys.exit("no results/real_*.json found")
    text = tables(results)
    path = ROOT / "results" / "real_cross.json"
    across = json.loads(path.read_text()) if path.exists() else None
    if across:
        text += "\n" + cross_tables(across)
    (ROOT / "results" / "tables_real.md").write_text(text, encoding="utf-8", newline="\n")
    print("wrote results/tables_real.md for", ", ".join(results))
    if "--figures" in sys.argv:
        figures(results)
        if across:
            cross_figure(across)
        print("wrote figures")


if __name__ == "__main__":
    main()
