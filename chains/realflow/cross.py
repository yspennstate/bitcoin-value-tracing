"""One account ledger made of several chains, joined where a bridge is known.

An account is a (chain, address) pair.  The assets of the chains are matched by
name.  The zero addresses become one account.  For a linked burn and mint the
burning transfer is redirected to an account that stands for value in transit,
and the minting transfer is paid from it, so value crosses with the timing the
two chains recorded.  Without links the chains stay side by side.
"""
import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from realflow import bridges


def positions(hashes, wanted):
    """Transaction number of each wanted hash in one chain's window, -1 if the
    window has no followed transfer for it."""
    if not wanted:
        return np.empty(0, dtype=np.int64)
    have = pc.utf8_lower(hashes)
    found = pc.index_in(pa.array([w.lower() for w in wanted], type=have.type), value_set=have)
    return np.nan_to_num(found.to_numpy(zero_copy_only=False), nan=-1).astype(np.int64)


def numbers(names, addresses):
    """Account number of each address in one chain's window, -1 if absent."""
    if not addresses:
        return np.empty(0, dtype=np.int64)
    found = pc.index_in(pa.array(addresses, type=names.type), value_set=names)
    return np.nan_to_num(found.to_numpy(zero_copy_only=False), nan=-1).astype(np.int64)


def merge(parts, links=()):
    """parts: chain -> window made with text=True, plus "assets" (names).
    links: dicts with source, destination, burn_hash, mint_hash, recipient,
    amount (burned) and minted.  Returns a window over all chains with "chain_of"
    (chain number per account; len(chains) for value in transit), "through",
    "assets", "linked" (the links actually placed), "number" (chain -> new
    number of each of its transactions) and "account" (chain -> new number of
    each of its accounts)."""
    chains = list(parts)
    assets = []
    for c in chains:
        assets += [a for a in parts[c]["assets"] if a not in assets]
    base, total = {}, 0
    for c in chains:
        base[c] = total
        total += parts[c]["n_accounts"]
    zero = next((base[c] + parts[c]["zero"] for c in chains if parts[c]["zero"] >= 0), -1)

    def account(c, ids):
        out = ids.astype(np.int64) + base[c]
        if parts[c]["zero"] >= 0:
            out[ids == parts[c]["zero"]] = zero
        return out

    src = {c: account(c, parts[c]["src"]) for c in chains}
    dst = {c: account(c, parts[c]["dst"]) for c in chains}
    amount = {c: parts[c]["amount"] for c in chains}
    stamp = {c: parts[c]["time"].astype(np.float64).copy() for c in chains}

    # rows of each chain's transfers, grouped by transaction
    order, start = {}, {}
    for c in chains:
        order[c] = np.argsort(parts[c]["tx"], kind="stable")
        start[c] = np.searchsorted(parts[c]["tx"][order[c]], np.arange(len(parts[c]["time"]) + 1))

    def rows(c, t):
        return order[c][start[c][t]:start[c][t + 1]]

    where = {}
    for c in chains:
        burns = [k for k, x in enumerate(links) if x["source"] == c]
        mints = [k for k, x in enumerate(links) if x["destination"] == c]
        for side, ks, key in (("burn", burns, "burn_hash"), ("mint", mints, "mint_hash")):
            t = positions(parts[c]["hashes"], [links[k][key] for k in ks])
            for k, tx in zip(ks, t):
                where[k, side] = int(tx)
        for ks, key, field in ((mints, "recipient", "recipient"), (burns, "sender", "sender"),
                               (burns, "pool", "pool")):
            have = [k for k in ks if links[k].get(field)]
            for k, who in zip(have, numbers(parts[c]["names"], [links[k][field] for k in have])):
                where[k, key] = int(who)

    taken = {c: np.zeros(len(parts[c]["src"]), dtype=bool) for c in chains}

    def pick(c, t, asset, value, src=None, dst=None):
        """The first free transfer of transaction number t of chain c with this
        asset and amount and, where given, these ends."""
        if t < 0 or asset not in parts[c]["assets"]:
            return None
        code = parts[c]["assets"].index(asset)
        for i in rows(c, t):
            if (not taken[c][i] and parts[c]["asset"][i] == code and abs(amount[c][i] - value) < 5e-7
                    and (src is None or parts[c]["src"][i] == src) and (dst is None or parts[c]["dst"][i] == dst)):
                return i
        return None

    def ends(k, a, b):
        """The burn (or payment in) and the mint (or payment out) of link k, as
        row numbers, or (None, None)."""
        x = links[k]
        protocol = x.get("protocol", "cctp")
        who, sender, pool = (where.get((k, key), -1) for key in ("recipient", "sender", "pool"))
        if who < 0 or (protocol == "oft" and sender < 0) or (protocol == "across" and pool < 0):
            return None, None
        first = {"cctp": {"dst": parts[a]["zero"]}, "across": {"dst": pool}, "oft": {"src": sender}}[protocol]
        second = {"dst": who}
        if protocol == "cctp":
            second["src"] = parts[b]["zero"]
        for asset in [x["asset"]] if x.get("asset") else ["USDC", "USDT"]:
            burn = pick(a, where.get((k, "burn"), -1), asset, x["amount"], **first)
            mint = None if burn is None else pick(b, where.get((k, "mint"), -1), asset, x["minted"], **second)
            if mint is not None:
                return burn, mint
        return None, None

    virtual, placed = total, []
    for k, x in enumerate(links):
        a, b = x["source"], x["destination"]
        if a not in parts or b not in parts:
            continue
        burn, mint = ends(k, a, b)
        if mint is None:
            continue
        taken[a][burn] = True
        taken[b][mint] = True
        dst[a][burn] = virtual
        src[b][mint] = virtual
        fee = x["amount"] - x["minted"]
        if x.get("protocol", "cctp") == "cctp" and fee > 5e-7:       # the fee is minted beside the payment
            extra = pick(b, where[k, "mint"], "USDC", fee, src=parts[b]["zero"])
            if extra is not None:
                taken[b][extra] = True
                src[b][extra] = virtual
        t_burn, t_mint = where[k, "burn"], where[k, "mint"]
        stamp[b][t_mint] = max(stamp[b][t_mint], stamp[a][t_burn] + 1)
        virtual += 1
        placed.append(k)

    n_tx = [len(stamp[c]) for c in chains]
    all_time = np.concatenate([stamp[c] for c in chains])
    chain_index = np.concatenate([np.full(n, i) for i, n in enumerate(n_tx)])
    own_index = np.concatenate([np.arange(n) for n in n_tx])
    turn = np.lexsort((own_index, chain_index, all_time))
    rank = np.empty(len(turn), dtype=np.int64)
    rank[turn] = np.arange(len(turn))
    offset = np.concatenate([[0], np.cumsum(n_tx)])
    first_time = all_time.min() if len(all_time) else 0
    chain_of = np.concatenate([np.full(parts[c]["n_accounts"], i, dtype=np.int8) for i, c in enumerate(chains)]
                              + [np.full(virtual - total, len(chains), dtype=np.int8)])
    through = np.zeros(virtual, dtype=bool)
    through[total:] = True
    return {
        "src": np.concatenate([src[c] for c in chains]),
        "dst": np.concatenate([dst[c] for c in chains]),
        "amount": np.concatenate([amount[c] for c in chains]),
        "asset": np.concatenate([np.array([assets.index(a) for a in parts[c]["assets"]])[parts[c]["asset"]]
                                 for c in chains]),
        "tx": np.concatenate([rank[offset[i] + parts[c]["tx"]] for i, c in enumerate(chains)]),
        "time": all_time[turn].astype(np.int64),
        "sender": np.concatenate([account(c, parts[c]["sender"]) for c in chains])[turn],
        "n_accounts": virtual, "zero": zero, "chain_of": chain_of, "through": through, "chains": chains,
        "assets": tuple(assets), "linked": placed,
        # where each chain's transaction, and each of its accounts, went
        "number": {c: rank[offset[i]:offset[i + 1]] for i, c in enumerate(chains)},
        "account": {c: account(c, np.arange(parts[c]["n_accounts"])) for c in chains},
        "first_day_tx": int((all_time < first_time + 86400).sum()),
    }


def numbered_links(protocol, sends, arrivals):
    """Links of Across deposits and fills, or of LayerZero sends and arrivals."""
    out = []
    for i, j in bridges.match_numbered(sends, arrivals):
        s, r = sends[i], arrivals[j]
        asset = s.get("asset")
        if protocol == "across" and (asset is None or asset != r.get("asset")):
            continue                       # a swap, or a token that is not followed
        out.append({"protocol": protocol, "source": s["source"], "destination": r["destination"],
                    "burn_hash": s["hash"], "mint_hash": r["hash"], "sender": s["sender"],
                    "recipient": r["recipient"], "pool": s["emitter"] if protocol == "across" else None,
                    "asset": asset, "amount": s["amount"], "minted": r["amount"], "delay": r["time"] - s["time"],
                    "version": 0, "same_address": s["sender"] == r["recipient"]})
    return out


def links_of(burns, mints, hashes_burn, hashes_mint):
    """Turn matched CCTP events into the links merge() takes."""
    out = []
    for i, j in bridges.match_cctp(burns, mints):
        b, m = burns[i], mints[j]
        out.append({"source": b["source"], "destination": m["destination"], "burn_hash": hashes_burn[i],
                    "mint_hash": hashes_mint[j], "recipient": m["recipient"], "amount": b["amount"],
                    "minted": b["amount"] - m["fee"], "delay": m["time"] - b["time"],
                    "version": b["version"], "same_address": b["sender"] == m["recipient"]})
    return out
