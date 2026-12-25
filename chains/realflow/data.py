"""Read bounded windows of the AWS Public Blockchain Data in place.

Nothing is written to disk here.  Only the columns needed are read, each day is
filtered before the next is loaded, and the result is a set of plain arrays with
accounts numbered 0..n-1.  Needs pyarrow and numpy.
"""
import datetime
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.fs as fs
import pyarrow.parquet as pq

ROOT = "aws-public-blockchain/"
ZERO = "0x0000000000000000000000000000000000000000"

# Token contracts, all public protocol constants.  Amounts are divided by 10**decimals
# where the table stores base units.
CHAINS = {
    "ethereum": {
        "assets": ("ETH", "USDC", "USDT"),
        "seeded": ("ETH", "USDC", "USDT"),
        "wrapped": "0xc02aaa39b223fe8d0a0e5c4f27ead9083c756cc2",
        "tokens": {"0xc02aaa39b223fe8d0a0e5c4f27ead9083c756cc2": (0, 18),
                   "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48": (1, 6),
                   "0xdac17f958d2ee523a2206206994597c13d831ec7": (2, 6)},
    },
    # On the two layer-2 chains the transfer table has no native-coin transfers
    # made inside contract calls, so only tokens are followed there.  Wrapped
    # ether is kept so that a swap into it can be recognised.
    "bnb": {"assets": ("BNB",), "seeded": ("BNB",), "wrapped": None, "tokens": {}},
    "arbitrum": {
        "assets": ("WETH", "USDC", "USDT"),
        "seeded": ("USDC", "USDT"),
        "wrapped": "0x82af49447d8a07e3bd95bd0d56f35241523fbab1",
        "tokens": {"0x82af49447d8a07e3bd95bd0d56f35241523fbab1": 0,
                   "0xaf88d065e77c8cc2239327c5edb3a432268e5831": 1,
                   "0xfd086bc7cd5c481dcc9c85ebe478a1c0b69fcbb9": 2},
    },
    "aptos": {"assets": ("APT", "USDC", "USDT"), "seeded": ("APT", "USDC", "USDT"), "wrapped": None,
              "tokens": {"0x1::aptos_coin::AptosCoin": 0,
                         "0xf22bede237a07e121b56d91a491eb7bcdfd1f5907926a9e58338f964a01b17fa::asset::USDC": 1,
                         "0xf22bede237a07e121b56d91a491eb7bcdfd1f5907926a9e58338f964a01b17fa::asset::USDT": 2}},
    "provenance": {"assets": ("HASH", "USDC"), "seeded": ("HASH", "USDC"), "wrapped": None,
                   "tokens": {"nhash": 0, "uusdc.figure.se": 1}},
    # TON native value and its USDT jetton
    "ton": {"assets": ("TON", "USDT"), "seeded": ("TON", "USDT"), "wrapped": None,
            "tokens": {"native": 0,
                       "0:B113A994B5024A16719F69139328EB759596C38A25F59028B146FECDC3621DFE": 1}},
    "base": {
        "assets": ("WETH", "USDC"),
        "seeded": ("USDC",),
        "wrapped": "0x4200000000000000000000000000000000000006",
        "tokens": {"0x4200000000000000000000000000000000000006": 0,
                   "0x833589fcd6edb6e08f4c7c32d4f71b54bda02913": 1},
    },
}

def filesystem():
    return fs.S3FileSystem(anonymous=True, region="us-east-2", connect_timeout=30, request_timeout=300)


def days(first, count):
    d = datetime.date.fromisoformat(first)
    return [(d + datetime.timedelta(days=i)).isoformat() for i in range(count)]


def short_addresses(t):
    """Some tables give an account as the 32-byte word of an event log, others as
    the 20-byte address.  Make every from and to column the lower-case address."""
    for i, name in enumerate(t.column_names):
        if name.lower() not in ("from_address", "to_address"):
            continue
        low = pc.utf8_lower(t.column(i))
        # a failed contract creation has no recipient and a block reward no
        # sender, written as "", "None" or "nan"
        absent = pc.is_in(low, value_set=pa.array(["", "none", "nan"]))
        low = pc.if_else(absent, pa.scalar(None, type=low.type), low)
        cut = pc.binary_join_element_wise("0x", pc.utf8_slice_codeunits(low, 26), "")
        low = pc.if_else(pc.equal(pc.utf8_length(low), 66), cut, low)
        bad = pc.sum(pc.cast(pc.not_equal(pc.utf8_length(low), 42), pa.int64())).as_py()
        if bad:
            raise ValueError("%d values in %s are not addresses" % (bad, name))
        t = t.set_column(i, name, low)
    return t


def read(s3, table, day, columns, keep=None, evm=True):
    """One day of one table, filtered row group by row group.  evm=False leaves
    address columns as they are (the XRP Ledger writes them in its own form)."""
    path = ROOT + table + "/date=" + day
    infos = s3.get_file_info(fs.FileSelector(path, recursive=True))
    files = sorted(i.path for i in infos if i.type == fs.FileType.File)
    if not files:
        raise IOError("no files under " + path)

    def one(name):
        for attempt in range(4):
            try:
                got = []
                f = pq.ParquetFile(s3.open_input_file(name), pre_buffer=True)
                for g in range(f.num_row_groups):
                    t = f.read_row_group(g, columns=columns)
                    t = short_addresses(t) if evm else t
                    got.append(t.filter(keep(t)) if keep else t)
                return got
            except OSError:
                if attempt == 3:
                    raise

    # a few files at a time, kept in their order
    with ThreadPoolExecutor(8) as pool:
        parts = [t for got in pool.map(one, files) for t in got]
    return pa.concat_tables(parts).combine_chunks()


def unique(t, what, log=print):
    """Drop repeated rows.  Some days hold two copies of the export."""
    out = t.group_by(t.column_names).aggregate([])
    if len(out) != len(t):
        log("  %s: %d rows, %d after dropping repeats" % (what, len(t), len(out)), flush=True)
    return out


def as_float(column):
    """Amounts as doubles; integers above 2**53 are rounded, not refused."""
    return pc.cast(column, pa.float64(), safe=False).to_numpy(zero_copy_only=False)


def ethereum_day(s3, day, spec):
    tx = read(s3, "v1.0/eth/transactions", day,
              ["hash", "from_address", "block_number", "transaction_index", "block_timestamp"])
    tx = unique(tx, "transactions")
    if len(pc.unique(tx["hash"])) != len(tx):
        raise ValueError("one hash with two different transaction rows on " + day)
    order = np.lexsort((tx["transaction_index"].to_numpy(), tx["block_number"].to_numpy()))
    tx = tx.take(pa.array(order))
    wrapped = spec["wrapped"]

    def moves(t):
        call = pc.or_kleene(pc.is_in(t["call_type"], value_set=pa.array(["call"])),
                            pc.is_in(t["trace_type"], value_set=pa.array(["create", "suicide"])))
        ok = pc.and_kleene(pc.equal(t["status"], 1), pc.greater(t["value"], 0))
        return pc.fill_null(pc.and_kleene(ok, call), False)

    traces = read(s3, "v1.0/eth/traces", day,
                  ["transaction_hash", "trace_address", "from_address", "to_address", "value", "status",
                   "call_type", "trace_type"], moves)
    traces = unique(traces, "traces")
    # ether going into or out of the wrapping contract is a change of form, not a payment
    away = pc.and_(pc.fill_null(pc.not_equal(traces["from_address"], wrapped), False),
                   pc.fill_null(pc.not_equal(traces["to_address"], wrapped), False))
    traces = traces.filter(away)
    addresses = pa.array(list(spec["tokens"]))
    tokens = read(s3, "v1.0/eth/token_transfers", day,
                  ["transaction_hash", "log_index", "token_address", "from_address", "to_address", "value"],
                  lambda t: pc.is_in(t["token_address"], value_set=addresses))
    tokens = unique(tokens, "token transfers")
    which = pc.index_in(tokens["token_address"], value_set=addresses).to_numpy()
    asset = np.array([v[0] for v in spec["tokens"].values()])[which]
    scale = np.array([10.0 ** v[1] for v in spec["tokens"].values()])[which]
    hashes = pa.concat_arrays([traces["transaction_hash"].combine_chunks(),
                               tokens["transaction_hash"].combine_chunks()])
    pos = pc.index_in(hashes, value_set=tx["hash"].combine_chunks()).to_numpy(zero_copy_only=False)
    return {
        "hash": tx["hash"].combine_chunks(),
        "sender": tx["from_address"].combine_chunks(),
        "time": tx["block_timestamp"].cast(pa.int64()).to_numpy() // 1_000_000_000,
        "pos": pos,
        "asset": np.concatenate([np.zeros(len(traces), dtype=np.int64), asset]),
        "src": pa.concat_arrays([traces["from_address"].combine_chunks(), tokens["from_address"].combine_chunks()]),
        "dst": pa.concat_arrays([traces["to_address"].combine_chunks(), tokens["to_address"].combine_chunks()]),
        "amount": np.concatenate([as_float(traces["value"]) / 1e18, as_float(tokens["value"]) / scale]),
    }


def layer2_day(s3, day, spec, chain):
    """Arbitrum and Base: the followed tokens only."""
    addresses = pa.array(list(spec["tokens"]))
    wrapped = spec["wrapped"]

    def followed(t):
        token, src, dst = t["TOKEN_ADDRESS"], t["FROM_ADDRESS"], t["TO_ADDRESS"]
        wanted = pc.and_kleene(pc.is_in(token, value_set=addresses), pc.greater(t["VALUE"], 0))
        # wrapping and unwrapping change the form of ether only
        mint = pc.and_kleene(pc.equal(token, wrapped), pc.or_kleene(pc.equal(src, ZERO), pc.equal(dst, ZERO)))
        return pc.and_(pc.fill_null(wanted, False), pc.invert(pc.fill_null(mint, False)))

    tokens = read(s3, "v1.1/sonarx/%s/transfers" % chain, day,
                  ["TRANSACTION_HASH", "LOG_INDEX", "TOKEN_ADDRESS", "FROM_ADDRESS", "TO_ADDRESS", "VALUE"],
                  followed)
    tokens = unique(tokens, "token transfers")
    wanted_hashes = pc.unique(tokens["TRANSACTION_HASH"])
    tx = read(s3, "v1.1/sonarx/%s/transactions" % chain, day,
              ["TRANSACTION_HASH", "FROM_ADDRESS", "BLOCK_NUMBER", "TRANSACTION_INDEX", "TIMESTAMP"],
              lambda t: pc.is_in(t["TRANSACTION_HASH"], value_set=wanted_hashes))
    tx = unique(tx, "transactions")
    if len(pc.unique(tx["TRANSACTION_HASH"])) != len(tx):
        raise ValueError("one hash with two different transaction rows on " + day)
    block = pc.cast(tx["BLOCK_NUMBER"], pa.int64()).to_numpy()
    index = pc.cast(tx["TRANSACTION_INDEX"], pa.int64()).to_numpy()
    order = np.lexsort((index, block))
    tx = tx.take(pa.array(order))
    stamp = pc.cast(tx["TIMESTAMP"], pa.int64()).to_numpy()
    if len(stamp) and stamp[0] > 10 ** 11:
        stamp = stamp // 1000
    pos = pc.index_in(tokens["TRANSACTION_HASH"], value_set=tx["TRANSACTION_HASH"].combine_chunks())
    pos = pos.to_numpy(zero_copy_only=False)
    which = pc.index_in(tokens["TOKEN_ADDRESS"], value_set=addresses).to_numpy()
    keep = ~np.isnan(pos) if np.isnan(pos).any() else np.ones(len(pos), dtype=bool)
    if (~keep).any():
        print("  %s: %d transfers without a transaction row" % (day, (~keep).sum()), flush=True)
    if (~keep).mean() > 0.001:
        raise ValueError("more than one transfer in a thousand has no transaction row on " + day)
    tokens = tokens.take(pa.array(np.flatnonzero(keep)))
    return {
        "hash": tx["TRANSACTION_HASH"].combine_chunks(),
        "sender": tx["FROM_ADDRESS"].combine_chunks(),
        "time": stamp,
        "pos": pos[keep],
        "asset": np.array(list(spec["tokens"].values()))[which[keep]],
        "src": tokens["FROM_ADDRESS"].combine_chunks(),
        "dst": tokens["TO_ADDRESS"].combine_chunks(),
        "amount": as_float(tokens["VALUE"]),
    }


def chain_window(hashes, stamp, sender, tx_order, moves):
    """The dict a day loader returns, from transactions (hash, time, sender) put
    in tx_order and transfers (hash, asset number, from, to, amount)."""
    hashes = hashes.take(pa.array(tx_order))
    pos = pc.index_in(moves["hash"], value_set=hashes).to_numpy(zero_copy_only=False)
    return {"hash": hashes, "sender": sender.take(pa.array(tx_order)), "time": stamp[tx_order],
            "pos": pos.astype(np.float64), "asset": moves["asset"], "src": moves["src"], "dst": moves["dst"],
            "amount": moves["amount"]}


def first_of(keys, *columns):
    """One row per key, the first in the order given: the keys and the columns."""
    codes = keys.dictionary_encode()
    code = codes.indices.to_numpy(zero_copy_only=False)
    _, at = np.unique(code, return_index=True)
    at = np.sort(at)
    return [keys.take(pa.array(at))] + [c.take(pa.array(at)) for c in columns], at


def sonar_day(s3, day, spec, chain):
    """Aptos and Provenance: the followed assets from the transfer table.  The
    first payer of a transaction stands for its sender."""
    addresses = pa.array(list(spec["tokens"]))

    def followed(t):
        ok = pc.and_kleene(pc.equal(t["SUCCESS"], True), pc.is_in(t["TOKEN_ADDRESS"], value_set=addresses))
        ok = pc.and_kleene(ok, pc.greater(t["VALUE"], 0))
        ends = pc.and_(pc.greater(pc.utf8_length(t["FROM_ADDRESS"]), 0),
                       pc.greater(pc.utf8_length(t["TO_ADDRESS"]), 0))
        return pc.fill_null(pc.and_kleene(ok, ends), False)

    t = read(s3, "v1.1/sonarx/%s/transfers" % chain, day,
             ["TRANSACTION_HASH", "EVENT_INDEX" if chain == "provenance" else "WITHDRAWAL_INDEX",
              "DEPOSIT_INDEX" if chain == "aptos" else "TRANSACTION_INDEX", "SUCCESS", "DATETIME",
              "FROM_ADDRESS", "TO_ADDRESS", "TOKEN_ADDRESS", "VALUE"], followed, evm=False)
    t = unique(t, "transfers")
    stamp = t["DATETIME"].cast(pa.int64()).to_numpy() // 1000
    order = np.lexsort((t["TRANSACTION_HASH"].to_numpy(zero_copy_only=False), stamp))
    t = t.take(pa.array(order)).combine_chunks()
    stamp = stamp[order]
    (hashes, sender), at = first_of(t["TRANSACTION_HASH"].combine_chunks(), t["FROM_ADDRESS"].combine_chunks())
    which = pc.index_in(t["TOKEN_ADDRESS"], value_set=addresses).to_numpy()
    moves = {"hash": t["TRANSACTION_HASH"].combine_chunks(),
             "asset": np.array(list(spec["tokens"].values()))[which],
             "src": t["FROM_ADDRESS"].combine_chunks(), "dst": t["TO_ADDRESS"].combine_chunks(),
             "amount": as_float(t["VALUE"])}
    return chain_window(hashes, stamp[at], sender, np.arange(len(at)), moves)


def ton_day(s3, day, spec):
    """TON: native transfers are the internal messages as received, token
    transfers the jetton events.  One trace (everything that follows from one
    outside message) counts as one transaction; the wallet that received the
    outside message is its sender."""
    def internal(t):
        ok = pc.and_kleene(pc.equal(t["direction"], "in"), pc.greater(t["value"], 0))
        return pc.fill_null(pc.and_kleene(ok, pc.is_valid(t["source"])), False)

    def outside(t):
        return pc.fill_null(pc.and_(pc.equal(t["direction"], "in"), pc.invert(pc.is_valid(t["source"]))), False)

    master = pa.array([k for k in spec["tokens"] if k != "native"])
    msg = read(s3, "v1.1/ton/messages", day, ["trace_id", "tx_now", "tx_lt", "direction", "source",
                                              "destination", "value"], internal, evm=False)
    ext = read(s3, "v1.1/ton/messages", day, ["trace_id", "destination", "source", "direction"], outside,
               evm=False)
    jet = read(s3, "v1.1/ton/jetton_events", day,
               ["type", "tx_aborted", "jetton_master", "amount", "source", "destination", "trace_id", "utime",
                "tx_lt"],
               lambda t: pc.fill_null(pc.and_(pc.and_(pc.equal(t["type"], "transfer"),
                                                      pc.invert(t["tx_aborted"])),
                                              pc.is_in(t["jetton_master"], value_set=master)), False), evm=False)
    msg, jet = unique(msg, "messages"), unique(jet, "jetton events")
    trace = pa.concat_arrays([msg["trace_id"].combine_chunks(), jet["trace_id"].combine_chunks()])
    stamp = np.concatenate([msg["tx_now"].cast(pa.int64()).to_numpy(), jet["utime"].cast(pa.int64()).to_numpy()])
    lt = np.concatenate([msg["tx_lt"].to_numpy(), jet["tx_lt"].to_numpy()])
    which = pc.index_in(jet["jetton_master"], value_set=master).to_numpy()
    tokens = np.array([spec["tokens"][m] for m in master.to_pylist()], dtype=np.int64)
    moves = {"hash": trace,
             "asset": np.concatenate([np.zeros(len(msg), dtype=np.int64), tokens[which]]),
             "src": pa.concat_arrays([msg["source"].combine_chunks(), jet["source"].combine_chunks()]),
             "dst": pa.concat_arrays([msg["destination"].combine_chunks(), jet["destination"].combine_chunks()]),
             "amount": np.concatenate([as_float(msg["value"]) / 1e9, as_float(jet["amount"]) / 1e6])}
    order = np.lexsort((lt, stamp))
    moves = {k: (v.take(pa.array(order)) if isinstance(v, pa.Array) else v[order]) for k, v in moves.items()}
    stamp = stamp[order]
    (hashes, payer), at = first_of(moves["hash"], moves["src"])
    ext = ext.group_by("trace_id").aggregate([("destination", "min")])
    found = pc.index_in(hashes, value_set=ext["trace_id"].combine_chunks())
    sender = pc.coalesce(ext["destination_min"].combine_chunks().take(found), payer)
    return chain_window(hashes, stamp[at], sender, np.arange(len(at)), moves)


def seconds(stamp):
    """Unix times given in seconds, milliseconds, microseconds or nanoseconds."""
    stamp = np.asarray(stamp, dtype=np.int64)
    while len(stamp) and stamp.max() > 10 ** 11:
        stamp = stamp // 1000
    return stamp


def bnb_day(s3, day, spec):
    """Native BNB moved by a transaction itself.  The data set has no receipts or
    traces for this chain: failed transactions cannot be told apart and transfers
    made inside contract calls are not seen."""
    columns = ["hash", "block_number", "transaction_index", "block_timestamp", "from_address", "to_address", "value"]
    tx = read(s3, "v1.1/bnb/transactions", day, columns, lambda t: pc.not_equal(t["value"], "0"))
    tx = unique(tx, "transactions")
    if len(pc.unique(tx["hash"])) != len(tx):
        raise ValueError("one hash with two different transaction rows on " + day)
    order = np.lexsort((tx["transaction_index"].to_numpy(), tx["block_number"].to_numpy()))
    tx = tx.take(pa.array(order))
    stamp = tx["block_timestamp"].cast(pa.int64()).to_numpy()
    return {
        "hash": tx["hash"].combine_chunks(),
        "sender": tx["from_address"].combine_chunks(),
        "time": seconds(stamp),
        "pos": np.arange(len(tx)),
        "asset": np.zeros(len(tx), dtype=np.int64),
        "src": tx["from_address"].combine_chunks(),
        "dst": tx["to_address"].combine_chunks(),
        "amount": as_float(tx["value"]) / 1e18,
    }


DAY_LOADERS = {"ton": ton_day,
               "aptos": lambda s3, day, spec: sonar_day(s3, day, spec, "aptos"),
               "provenance": lambda s3, day, spec: sonar_day(s3, day, spec, "provenance"),
               "bnb": bnb_day,
               "ethereum": lambda s3, day, spec: ethereum_day(s3, day, spec),
               "arbitrum": lambda s3, day, spec: layer2_day(s3, day, spec, "arbitrum"),
               "base": lambda s3, day, spec: layer2_day(s3, day, spec, "base")}


def number_accounts(columns, names_too=False):
    """Number the addresses of several columns, read one after the other.
    Returns the numbers, how many there are and the number of the zero address
    (or -1).  The columns are never joined into one string array, which in a
    week of data would pass the 2 GB an array can hold."""
    text = pa.chunked_array(columns, type=pa.string())
    coded = pc.fill_null(text, ZERO).dictionary_encode().unify_dictionaries()
    ids = np.concatenate([c.indices.to_numpy() for c in coded.chunks]).astype(np.int64)
    names = coded.chunk(0).dictionary
    out = ids, len(names), names.index(ZERO).as_py()
    return out + (names,) if names_too else out


def load_day(chain, day):
    return DAY_LOADERS[chain](filesystem(), day, CHAINS[chain])


def window(chain, first, count, log=print, text=False, run=None):
    """Transfers of `count` days, with transactions numbered in chain order.
    text=True also returns the address of each account number ("names") and the
    hash of each transaction ("hashes").  run(function, *arguments), if given,
    makes the call that reads one day, for instance in another process."""
    parts, offset = [], 0
    for day in days(first, count):
        d = run(load_day, chain, day) if run else load_day(chain, day)
        if np.isnan(d["pos"]).any():
            raise ValueError("%d transfers without a transaction on %s" % (int(np.isnan(d["pos"]).sum()), day))
        d["pos"] = d["pos"].astype(np.int64) + offset
        offset += len(d["sender"])
        parts.append(d)
        log("%s %s: %d transactions, %d transfers" % (chain, day, len(d["sender"]), len(d["pos"])))
    n = sum(len(p["pos"]) for p in parts)
    ids, n_accounts, zero, names = number_accounts([p[c] for c in ("src", "dst", "sender") for p in parts], True)
    out = {
        "src": ids[:n], "dst": ids[n:2 * n], "sender": ids[2 * n:],
        "tx": np.concatenate([p["pos"] for p in parts]),
        "asset": np.concatenate([p["asset"] for p in parts]).astype(np.int64),
        "amount": np.concatenate([p["amount"] for p in parts]),
        "time": np.concatenate([p["time"] for p in parts]).astype(np.int64),
        "n_accounts": n_accounts, "zero": zero,
        "first_day_tx": len(parts[0]["sender"]),
    }
    if text:
        out["names"] = names
        out["hashes"] = pa.chunked_array([p["hash"] for p in parts])
    return out
