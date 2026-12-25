"""Follow value from one chain to another.

    python run_cross.py --first 2026-12-01 --days 3

Ethereum, Arbitrum and Base are read for the same days.  Transfers across the
chains are matched from the logs of three protocols (Circle's burn and mint,
Across deposits and fills, LayerZero token messages), the three ledgers are
joined along those links, and USDC receipts are traced on the ledger joined by
all three, on the one joined by Circle's protocol alone, and on the three kept
apart.  Writes results/<name>_cross.json: counts
and totals, no addresses.
"""
import argparse
import json
import multiprocessing
import pathlib
import time

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from realflow import bridges, cross, data, flow, ledger, logs

CHAINS = ("ethereum", "arbitrum", "base")
ASSET = "USDC"
MINIMUM = 1e5                  # size of the receipts traced, as in run_real.py
UNRESTRICTED_FLOOR = 1000.0    # smallest transfer the rule of thumb looks at
HUB = 1000
BATCHES = 20
SEEDS_PER_BATCH = 100


def log(*a):
    try:  # memory held and the most held so far, on Linux
        status = dict(line.split(":", 1) for line in open("/proc/self/status"))
        a += ("[GB %.1f, peak %.1f]" % tuple(int(status[k].split()[0]) / 2 ** 20 for k in ("VmRSS", "VmHWM")),)
    except (OSError, KeyError):
        pass
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def direct(function, *arguments):
    return function(*arguments)


def in_child(function, *arguments):
    """The call in a process of its own.  Reading and de-duplicating a day takes
    several times the memory of what is kept, and it is all given back when the
    process ends."""
    with multiprocessing.get_context("spawn").Pool(1) as pool:
        return pool.apply(function, arguments)


def load(chain, args):
    w = data.window(chain, args.first, args.days, log, text=True, run=in_child if args.child_load else None)
    w["assets"] = data.CHAINS[chain]["assets"]
    return w


def bridge_day(chain, day):
    return logs.read_bridges(data.filesystem(), chain, day)


def note_day(reader, day):
    return getattr(logs, reader)(data.filesystem(), day)


def events(args):
    run = in_child if args.child_load else direct
    got = {k: [] for k in ("burns", "mints", "deposits", "fills", "sent", "received")}
    others = {}
    for chain in CHAINS:
        others[chain] = {"cctp": 0, "across": 0}
        for day in data.days(args.first, args.days):
            e = run(bridge_day, chain, day)
            for k in got:
                got[k] += e[k]
            for k, n in e["others"].items():
                others[chain][k] += n
            log(chain, day, " ".join("%s %d" % (k, len(e[k])) for k in got), "other contracts", e["others"])
    return got, others


def by_protocol(links, placed):
    """Counts of matched transfers per protocol, asset and route.  A LayerZero
    (oft) message names no token and counts in that token's own units, so its
    asset is "unread" and no amount is summed."""
    out = {}
    for k, x in enumerate(links):
        oft = x.get("protocol") == "oft"
        key = "%s %s %s>%s" % (x.get("protocol", "cctp"), "unread" if oft else x.get("asset") or "USDC",
                               x["source"], x["destination"])
        r = out.setdefault(key, {"pairs": 0, "placed": 0, "amount": None if oft else 0.0, "same_address": 0,
                                 "delays": []})
        r["pairs"] += 1
        r["placed"] += int(k in placed)
        if not oft:
            r["amount"] += x["amount"]
        r["same_address"] += int(x["same_address"])
        r["delays"].append(x["delay"])
    for r in out.values():
        r["delay_seconds"] = bridges.percentiles(r.pop("delays"))
    return out


def count(items, key):
    out = {}
    for x in items:
        k = key(x)
        out[k] = out.get(k, 0) + 1
    return out


def describe_links(burns, mints, links, end):
    """Counts of what was matched.  A burn is matchable if it goes to one of the
    chains read and was made at least an hour before the window closed."""
    routes = {}
    for x in links:
        r = routes.setdefault("%s>%s v%d" % (x["source"], x["destination"], x["version"]),
                              {"pairs": 0, "usdc": 0.0, "same_address": 0, "delays": []})
        r["pairs"] += 1
        r["usdc"] += x["amount"]
        r["same_address"] += int(x["same_address"])
        r["delays"].append(x["delay"])
    for r in routes.values():
        r["delay_seconds"] = bridges.percentiles(r.pop("delays"))
    matched = {(x["source"], x["burn_hash"]) for x in links}
    matchable = [b for b in burns if b["destination"] in CHAINS and b["time"] <= end - 3600]
    hit = sum((b["source"], b["hash"]) in matched for b in matchable)
    return {"burns": count(burns, lambda b: "%s v%d" % (b["source"], b["version"])),
            "mints": count(mints, lambda m: "%s v%d" % (m["destination"], m["version"])),
            "burns_to_chains_not_read": sum(b["destination"] not in CHAINS for b in burns),
            "matchable_burns": len(matchable), "matchable_burns_matched": hit, "pairs": len(links),
            "routes": routes}


def bridge_rule(burns, mints):
    """The rule of thumb on bridge events only, scored against the exact pairs."""
    sends = [(b["source"], b["sender"], b["amount"], b["time"]) for b in burns]
    arrivals = [(m["destination"], m["recipient"], m["amount"] - m["fee"], m["time"]) for m in mints]
    truth = bridges.match_cctp(burns, mints)
    found = bridges.heuristic(sends, arrivals)
    out = bridges.score(found, truth)
    out["exact_same_address"] = sum(burns[i]["sender"] == mints[j]["recipient"] for i, j in truth)
    out["found_with_arrivals_shifted_a_day"] = bridges.shift_control(sends, arrivals)
    return out


def transfers_rule(parts, stops):
    """The rule of thumb on all dollar transfers of ordinary accounts, where
    there is no record to check it against: only the shifted control."""
    sends, arrivals = [], []
    for chain, w in parts.items():
        i = w["assets"].index(ASSET)
        big = (w["asset"] == i) & (w["amount"] >= UNRESTRICTED_FLOOR)
        stamp = w["time"][w["tx"]]
        for side, column in ((sends, "src"), (arrivals, "dst")):
            who = w[column]
            ok = np.flatnonzero(big & ~stops[chain][who] & (who != w["zero"]))
            names = w["names"].take(pa.array(who[ok])).to_pylist()
            side.extend(zip([chain] * len(ok), names, w["amount"][ok].tolist(), stamp[ok].tolist()))
    log("rule of thumb on", len(sends), "sends and", len(arrivals), "arrivals")
    return {"sends": len(sends), "arrivals": len(arrivals), "floor_usdc": UNRESTRICTED_FLOOR,
            "found": len(bridges.heuristic(sends, arrivals)),
            "found_with_arrivals_shifted_a_day": bridges.shift_control(sends, arrivals)}


def shared_senders(parts):
    """Addresses that sent a followed transaction on two chains: counts only."""
    own = {c: w["names"].take(pa.array(np.unique(w["sender"]))) for c, w in parts.items()}
    names = list(parts)
    out = []
    for k, a in enumerate(names):
        for b in names[k + 1:]:
            both = int(pc.sum(pc.is_in(own[a], value_set=own[b])).as_py() or 0)
            out.append({"chains": [a, b], "senders": [len(own[a]), len(own[b])], "both": both,
                        "share_of_smaller": both / max(1, min(len(own[a]), len(own[b])))})
    return out


def leg_at(legs, bounds, tx, account, asset):
    """The leg of one transaction, account and asset, or -1."""
    lo, hi = bounds[tx], bounds[tx + 1]
    at = np.flatnonzero(legs.key[lo:hi] == account * legs.n_assets + asset)
    return int(lo + at[0]) if len(at) else -1


def notes(args):
    """Swaps between chains announced in transaction notes: a payout note names
    the hash of the payment it answers, so each pair is exact."""
    run = in_child if args.child_load else direct
    records = []
    for day in data.days(args.first, args.days):
        for reader in ("bitcoin_memos", "ethereum_memos", "xrp_memos"):
            found = run(note_day, reader, day)
            records += found
            log(day, reader, len(found))
    links = bridges.memo_links(records)
    routes = count(links, lambda x: "%s>%s %s" % (x[0][0], x[1][0], x[2]))
    delays = {r: bridges.percentiles([b[2] - a[2] for a, b, kind in links
                                      if "%s>%s %s" % (a[0], b[0], kind) == r]) for r in routes}
    return {"notes": count(records, lambda r: "%s %s" % (r[0], r[3])), "pairs": routes, "delay_seconds": delays}


def prepare(w):
    legs = ledger.Legs(w["tx"], w["asset"], w["src"], w["dst"], w["amount"], w["n_accounts"], len(w["assets"]))
    stop = ledger.hubs(w["src"], w["dst"], w["n_accounts"], HUB)
    return legs, stop


def old_positions(w, parts):
    """For each new transaction number, its chain and number on that chain."""
    n = len(w["time"])
    chain = np.empty(n, dtype=np.int8)
    own = np.empty(n, dtype=np.int64)
    for i, c in enumerate(parts):
        chain[w["number"][c]] = i
        own[w["number"][c]] = np.arange(len(w["number"][c]))
    return chain, own


def choose(parts, joined, legs, stop):
    """Seeds as (chain, transaction on that chain, account on that chain), so
    that the same receipts can be found in either ledger."""
    usdc = joined["assets"].index(ASSET)
    chain_of_tx, own_tx = old_positions(joined, parts)
    local = {c: np.full(joined["n_accounts"], -1, dtype=np.int64) for c in parts}
    for c in parts:
        local[c][joined["account"][c]] = np.arange(parts[c]["n_accounts"])
    sets = {}
    for i, c in enumerate(parts):
        rng = np.random.default_rng(20261224 + i)
        closed = stop | joined["through"] | (joined["chain_of"] != i)
        chosen, eligible = flow.choose_seeds(legs, joined["sender"], closed, joined["zero"], usdc, MINIMUM,
                                             joined["first_day_tx"], SEEDS_PER_BATCH, BATCHES, rng)
        sets[c] = {"eligible": eligible, "seeds": []}
        for leg, g in chosen:
            tx, account = int(legs.tx[leg]), int(legs.key[leg] // legs.n_assets)
            sets[c]["seeds"].append((c, int(own_tx[tx]), int(local[c][account]), g))
    # receipts that had just come over the bridge
    ok = (legs.delta > 0) & (legs.key % legs.n_assets == usdc) & (legs.tx < joined["first_day_tx"])
    paid = np.zeros(len(joined["time"]), dtype=bool)
    from_transit = joined["through"][joined["src"]]
    paid[joined["tx"][from_transit]] = True
    receivers = set(zip(joined["tx"][from_transit].tolist(), joined["dst"][from_transit].tolist()))
    idx = [int(k) for k in np.flatnonzero(ok & paid[legs.tx])
           if (int(legs.tx[k]), int(legs.key[k] // legs.n_assets)) in receivers
           and not stop[legs.key[k] // legs.n_assets]]
    pick = np.random.default_rng(20261224).permutation(np.array(idx, dtype=np.int64))[:BATCHES * SEEDS_PER_BATCH]
    sets["arrivals over the bridge"] = {"eligible": len(idx), "seeds": []}
    for n, leg in enumerate(pick.tolist()):
        tx, account = int(legs.tx[leg]), int(legs.key[leg] // legs.n_assets)
        c = joined["chains"][chain_of_tx[tx]]
        sets["arrivals over the bridge"]["seeds"].append((c, int(own_tx[tx]), int(local[c][account]), n % BATCHES))
    return sets


def trace(w, legs, stop, seeds, rule):
    """Trace the seeds and say where the value is at the end, by chain."""
    usdc = w["assets"].index(ASSET)
    bounds = legs.bounds(len(w["time"]))
    found = []
    for chain, tx, account, g in seeds:
        leg = leg_at(legs, bounds, int(w["number"][chain][tx]), int(w["account"][chain][account]), usdc)
        if leg < 0:
            raise ValueError("a seed is missing from this ledger")
        found.append((leg, g))
    per = np.zeros(BATCHES)
    for _, g in found:
        per[g] += 1
    run = flow.Trace(legs, w["time"], w["sender"], stop, rule, "min", w["zero"], through=w["through"],
                     label=w["chain_of"].astype(np.int64))
    out = run.run(found, BATCHES)
    error = flow.check(out, per)
    out.pop("received")
    out = {k: np.round(v, 6).tolist() for k, v in out.items()}
    out.update(rule=rule, seeds_per_batch=per.tolist(), conservation_error=error)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--first", required=True)
    ap.add_argument("--days", type=int, required=True)
    ap.add_argument("--name", default="real")
    ap.add_argument("--child-load", action="store_true", help="read each day in its own process to save memory")
    args = ap.parse_args()
    t0 = time.time()
    got, others = events(args)
    burns, mints = got["burns"], got["mints"]
    cctp = cross.links_of(burns, mints, [b["hash"] for b in burns], [m["hash"] for m in mints])
    across = cross.numbered_links("across", got["deposits"], got["fills"])
    layerzero = cross.numbered_links("oft", got["sent"], got["received"])
    links = cctp + across + layerzero
    log("matched pairs", "cctp", len(cctp), "across", len(across), "layerzero", len(layerzero))
    parts = {c: load(c, args) for c in CHAINS}
    end = max(float(w["time"][-1]) for w in parts.values())
    result = {"meta": {"first_day": args.first, "days": args.days, "chains": list(CHAINS), "asset": ASSET,
                       "minimum": MINIMUM, "hub": HUB, "batches": BATCHES, "times": list(flow.TIMES),
                       "depth": flow.DEPTH,
                       "transfers": {c: int(len(w["tx"])) for c, w in parts.items()},
                       "accounts": {c: int(w["n_accounts"]) for c, w in parts.items()},
                       "events_from_other_contracts": others},
              "links": describe_links(burns, mints, cctp, end),
              "events": {k: len(v) for k, v in got.items()}}
    result["rule_on_bridge_events"] = bridge_rule(burns, mints)
    stops = {c: ledger.hubs(w["src"], w["dst"], w["n_accounts"], HUB) for c, w in parts.items()}
    result["rule_on_all_transfers"] = transfers_rule(parts, stops)
    result["shared_senders"] = shared_senders(parts)
    log("shared senders done")
    result["notes"] = notes(args)

    # one ledger at a time, the joined one first: it chooses the receipts
    result["runs"] = []
    sets = None
    for ledger_name, pairs in (("joined", links), ("cctp only", cctp), ("apart", [])):
        w = cross.merge(parts, pairs)
        legs, stop = prepare(w)
        if sets is None:
            result["by_protocol"] = by_protocol(links, set(w["linked"]))
            result["meta"]["links_placed_in_the_joined_ledger"] = len(w["linked"])
            log("links placed", len(w["linked"]), "of", len(links))
            sets = choose(parts, w, legs, stop)
            result["meta"]["seeds"] = {k: {"eligible": v["eligible"], "chosen": len(v["seeds"])}
                                       for k, v in sets.items()}
        for name, group in sets.items():
            if not group["seeds"]:
                continue
            for rule in ("proportional", "fifo"):
                run = trace(w, legs, stop, group["seeds"], rule)
                run.update(seed_set=name, ledger=ledger_name)
                result["runs"].append(run)
                log("done", name, ledger_name, rule, "conservation error", run["conservation_error"])
        del w, legs, stop
    result["meta"]["seconds"] = round(time.time() - t0)
    out = pathlib.Path("results")
    out.mkdir(exist_ok=True)
    path = out / ("%s_cross.json" % args.name)
    path.write_text(json.dumps(result, separators=(",", ":")))
    log("wrote", str(path), path.stat().st_size, "bytes")


if __name__ == "__main__":
    main()
