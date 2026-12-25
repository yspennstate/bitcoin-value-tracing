"""Measure how far and how fast value travels in a window of real chain data.

    python run_real.py ethereum --first 2026-12-01 --days 7 --no-rank
    python run_real.py ethereum --first 2026-12-01 --days 1 --name day
    python run_real.py bitcoin  --first 2026-12-01 --days 7
    python run_real.py xrp      --first 2026-12-01 --days 7
    python run_real.py tron     --file scratch/tron.parquet

Chains: bitcoin, ethereum, bnb, arbitrum, base and xrp are read from the AWS
Public Blockchain Data; tron, polygon, optimism and avalanche are read from a
file made by realflow.rpclogs; litecoin, dogecoin,
bitcoin-cash, dash and zcash (transparent part) from the daily dumps fetched by
realflow.blockchair.

    python run_real.py litecoin --file scratch/blockchair --first 2026-12-01 --days 7
    python run_real.py ethereum --first 2018-12-01 --days 1 --seed-share 0.25 --no-rank

Writes results/<name>_<chain>.json: counts and per-batch totals, no addresses.
The comparison with the tracing rank is slow and is made on a one-day window.
"""
import argparse
import json
import multiprocessing as mp
import pathlib
import time

import numpy as np

from realflow import blockchair, data, flow, ledger, rank, rpclogs, utxo, xrp

BATCHES = 20
SEEDS_PER_BATCH = 100
MINIMUM = {"ETH": 10.0, "USDC": 1e5, "USDT": 1e5, "BNB": 40.0, "XRP": 1e4, "RLUSD": 1e4, "BTC": 1.0,
           "LTC": 100.0, "DOGE": 1e5, "BCH": 50.0, "DASH": 500.0, "ZEC": 50.0,
           "TON": 1e4, "APT": 1e3, "HASH": 1e4}
GRAPHS = dict(blockchair.CHAINS, bitcoin="BTC")  # ledgers of outputs, and their coin
HUB = 1000
LIMITS = (100, HUB, 10000)
RANK_SEEDS = 100
G = {}


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def one_run(job):
    rule, opening, limit = job
    t0 = time.time()
    trace = G["make"](rule, opening, limit)
    out = trace.run(G["seeds"][limit], G["groups"])
    out.pop("received")
    error = flow.check(out, G["per_group"][limit])
    out = {k: np.round(v, 6).tolist() for k, v in out.items()}
    out.update(rule=rule, opening=opening, hub=limit, conservation_error=error, seconds=round(time.time() - t0))
    log("done", rule, opening, limit, "conservation error", error, "seconds", out["seconds"])
    return out


def compare_rank(_):
    """Where the three methods put the same seeds: proportional, first in first
    out and the tracing rank."""
    legs, stop = G["legs"], G["stop"][HUB]
    seeds = [s for s in G["seeds"][HUB] if s[1] < BATCHES][:RANK_SEEDS]
    seeds = [(leg, n) for n, (leg, _) in enumerate(seeds)]
    flows = {}
    for rule in ("proportional", "fifo"):
        trace = flow.Trace(legs, G["time"], G["sender"], stop, rule, "min", G["zero"])
        got = trace.run(seeds, len(seeds), track=True)["received"]
        per = [dict() for _ in seeds]
        for (g, account), q in got.items():
            per[g][account] = q
        flows[rule] = per
    A = legs.n_assets
    src, dst, t, given, got = rank.edges(legs, G["sender"], stop)
    n = legs.n_accounts * A
    out, inn = rank.Side(src, dst, t, given, n), rank.Side(dst, src, t, got, n)
    halt = np.repeat(stop, A)

    def top(scores, me, k=20):
        order = sorted((a for a in scores if a != me), key=lambda a: (-scores[a], a))
        return order[:k]

    rows = []
    for leg, g in seeds:
        me, when = int(legs.key[leg] // A), int(legs.tx[leg])
        p = {}
        for holding, v in rank.ttr(out, inn, {(int(legs.key[leg]), when): 1.0}, halt).items():
            p[holding // A] = p.get(holding // A, 0.0) + v
        a, b = flows["proportional"][g], flows["fifo"][g]
        rows.append({
            "accounts_proportional": len(a), "accounts_fifo": len(b), "accounts_rank": len(p),
            "rank_at_hubs": sum(v for u, v in p.items() if stop[u] and u != me) / max(sum(p.values()), 1e-300),
            "rank_on_accounts_with_no_flow": sum(v for u, v in p.items() if u != me and u not in a)
            / max(sum(v for u, v in p.items() if u != me), 1e-300),
            "overlap_proportional_fifo": overlap(top(a, me), top(b, me)),
            "overlap_proportional_rank": overlap(top(a, me), top(p, me)),
            "overlap_fifo_rank": overlap(top(b, me), top(p, me)),
        })
    log("rank comparison done", len(rows), "seeds")
    return rows


def swaps(legs, sender, stop):
    """Transactions whose sender, not a hub, gave one asset and received another."""
    mine = (legs.key // legs.n_assets == sender[legs.tx]) & ~stop[sender[legs.tx]]
    n = len(sender)
    gave = np.bincount(legs.tx[mine & (legs.delta < 0)], minlength=n) > 0
    got = np.bincount(legs.tx[mine & (legs.delta > 0)], minlength=n) > 0
    return int((gave & got).sum())


def overlap(x, y):
    """Share of the shorter list found in the other; None if either is empty."""
    k = min(len(x), len(y))
    return len(set(x) & set(y)) / k if k else None


def load(args):
    """A window of an account ledger: the arrays, the asset names and which of
    them receipts are traced from."""
    if args.chain in rpclogs.SOURCES:
        if not args.file:
            raise SystemExit("%s is read from a file: --file" % args.chain)
        names = rpclogs.SOURCES[args.chain]["assets"]
        return rpclogs.window(args.chain, args.file), names, names
    if not args.first or not args.days:
        raise SystemExit("%s needs --first and --days" % args.chain)
    if args.chain == "xrp":
        return xrp.window("xrp", args.first, args.days, log), xrp.CHAIN["assets"], xrp.CHAIN["seeded"]
    spec = data.CHAINS[args.chain]
    return data.window(args.chain, args.first, args.days, log), spec["assets"], spec["seeded"]


def accounts_setup(args):
    """Fill G for an account ledger and return the description of the window."""
    w, names, seeded = load(args)
    if args.seed_share:
        w["first_day_tx"] = int((w["tx"].max() + 1) * args.seed_share)
    log("loaded", len(w["tx"]), "transfers,", w["n_accounts"], "accounts")
    legs = ledger.Legs(w["tx"], w["asset"], w["src"], w["dst"], w["amount"], w["n_accounts"], len(names))
    log("netted legs", len(legs.key))
    # a fetched file covers what it covers, whatever --first and --days say
    fetched = args.chain in rpclogs.SOURCES
    first = None if fetched else args.first
    span = None if fetched else args.days
    meta = {"first_day": first or time.strftime("%Y-%m-%d", time.gmtime(int(w["time"][0]))),
            "days": span or round(float(w["time"][-1] - w["time"][0]) / 86400, 2), "assets": names,
            "transactions_with_followed_transfers": int(len(np.unique(w["tx"]))), "transfers": int(len(w["tx"])),
            "legs": int(len(legs.key)), "accounts": int(w["n_accounts"]), "seeds": {}, "hubs": {}}
    meta["transfers_by_asset"] = {a: int((w["asset"] == i).sum()) for i, a in enumerate(names)}

    def make(rule, opening, limit):
        return flow.Trace(legs, w["time"], w["sender"], G["stop"][limit], rule, opening, w["zero"])

    G.update(legs=legs, time=w["time"], sender=w["sender"], zero=w["zero"], groups=BATCHES * len(names),
             make=make, stop={}, seeds={}, per_group={})
    for limit in LIMITS:
        stop = ledger.hubs(w["src"], w["dst"], w["n_accounts"], limit)
        rng = np.random.default_rng(20261224)
        seeds, info = [], {}
        for a, name in enumerate(names):
            if name not in seeded:
                continue
            chosen, eligible = flow.choose_seeds(legs, w["sender"], stop, w["zero"], a, MINIMUM[name],
                                                 w["first_day_tx"], SEEDS_PER_BATCH, BATCHES, rng)
            seeds += [(leg, a * BATCHES + g) for leg, g in chosen]
            info[name] = {"eligible": eligible, "chosen": len(chosen), "minimum": MINIMUM[name]}
        keep(meta, limit, stop, seeds, info)
    jobs = [(r, o, HUB) for r in ("proportional", "fifo") for o in ("min", "cushion")]
    jobs += [(r, "min", h) for r in ("proportional", "fifo") for h in LIMITS if h != HUB]
    return meta, jobs


def bitcoin_setup(args):
    """The same for Bitcoin and its relatives, where there are no opening balances to assume."""
    coin = GRAPHS[args.chain]
    if args.chain == "bitcoin":
        w = utxo.window(args.first, args.days, log)
    elif args.file:
        w = blockchair.window(args.chain, args.file, args.first, args.days, log)
    else:
        raise SystemExit("%s is read from fetched files: --file" % args.chain)
    if args.seed_share:
        w["first_day_tx"] = int(len(w["graph"].time) * args.seed_share)
    g = w["graph"]
    meta = {"first_day": args.first, "days": args.days, "assets": [coin], "transfers": int(len(g.out_value)),
            "transactions_with_followed_transfers": int(len(g.time)), "accounts": int(w["n_addresses"]),
            "inputs": int(len(g.in_src)), "inputs_spending_outputs_of_the_window": int((g.in_src >= 0).sum()),
            "seeds": {}, "hubs": {}}

    def make(rule, opening, limit):
        return utxo.Trace(g, G["stop"][limit], rule)

    G.update(groups=BATCHES, make=make, stop={}, seeds={}, per_group={})
    for limit in LIMITS:
        stop = utxo.hubs(g, w["n_addresses"], limit)
        chosen, eligible = utxo.choose_seeds(g, stop, int(MINIMUM[coin] * utxo.SATS), w["first_day_tx"],
                                             SEEDS_PER_BATCH, BATCHES, np.random.default_rng(20261224))
        keep(meta, limit, stop, chosen,
             {coin: {"eligible": eligible, "chosen": len(chosen), "minimum": MINIMUM[coin]}})
    return meta, [(r, "min", h) for r in ("proportional", "fifo") for h in LIMITS]


def keep(meta, limit, stop, seeds, info):
    per = np.zeros(G["groups"])
    for _, g in seeds:
        per[g] += 1
    G["stop"][limit], G["seeds"][limit], G["per_group"][limit] = stop, seeds, per
    meta["seeds"][str(limit)] = info
    meta["hubs"][str(limit)] = int(stop.sum())
    log("hub limit", limit, "hubs", int(stop.sum()), "seeds", info)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("chain")
    ap.add_argument("--first")
    ap.add_argument("--days", type=int)
    ap.add_argument("--file")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--name", default="real")
    ap.add_argument("--no-rank", action="store_true")
    ap.add_argument("--seed-share", type=float, help="take receipts from this leading share of the transactions")
    args = ap.parse_args()
    t0 = time.time()
    bitcoin = args.chain in GRAPHS
    meta, jobs = (bitcoin_setup if bitcoin else accounts_setup)(args)
    meta.update(chain=args.chain, times=list(flow.TIMES), depth=flow.DEPTH, batches=BATCHES)
    with mp.get_context("fork").Pool(args.workers) as pool:
        ranked = None if args.no_rank or bitcoin else pool.apply_async(compare_rank, (None,))
        runs = pool.map(one_run, jobs, chunksize=1)
        rows = [] if ranked is None else ranked.get()
    meta["seconds"] = round(time.time() - t0)
    meta["swaps"] = None if bitcoin else swaps(G["legs"], G["sender"], G["stop"][HUB])
    out = pathlib.Path("results")
    out.mkdir(exist_ok=True)
    path = out / ("%s_%s.json" % (args.name, args.chain))
    path.write_text(json.dumps({"meta": meta, "runs": runs, "rank": rows}, separators=(",", ":")))
    log("wrote", str(path), path.stat().st_size, "bytes")


if __name__ == "__main__":
    main()
