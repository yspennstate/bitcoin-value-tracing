"""The same measurements on Bitcoin, whose ledger is a graph of outputs.

An output is created by one transaction and spent whole by at most one later one,
so there are no balances and no unknown opening amounts.  A traced share sits on
an output.  When the output is spent, the share is divided over the outputs of the
spending transaction (and its fee), either in proportion to their values or first
in, first out along the order of inputs and outputs.  An output paid to an address
that is also among the inputs is change: the value has not changed hands.  Change
sent to a new address cannot be told apart from a payment and counts as a move.
"""
import heapq
from bisect import bisect_left

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.fs as fs
import pyarrow.parquet as pq

from realflow import data
from realflow.flow import DEPTH, SMALL, TIMES

SATS = 10 ** 8
OP_RETURN = "6a"


class Graph:
    """Transactions in chain order.  Outputs are numbered transaction by
    transaction; src holds, for each input, the output it spends if that output
    was created inside the window, and -1 otherwise."""

    def __init__(self, time, n_outputs, out_value, out_address, n_inputs, in_src, in_value, in_address):
        self.time = np.asarray(time, dtype=np.int64)
        self.out_start = np.r_[0, np.cumsum(n_outputs)].astype(np.int64)
        self.in_start = np.r_[0, np.cumsum(n_inputs)].astype(np.int64)
        self.out_value = np.asarray(out_value, dtype=np.int64)
        self.out_address = np.asarray(out_address, dtype=np.int64)
        self.in_src = np.asarray(in_src, dtype=np.int64)
        self.in_value = np.asarray(in_value, dtype=np.int64)
        self.in_address = np.asarray(in_address, dtype=np.int64)
        self.out_tx = np.repeat(np.arange(len(self.time)), np.diff(self.out_start))
        in_tx = np.repeat(np.arange(len(self.time)), np.diff(self.in_start))
        inside = self.in_src >= 0
        if (self.out_tx[self.in_src[inside]] >= in_tx[inside]).any():
            raise ValueError("an output is spent before it is made: transactions are out of order")
        self.spender = np.full(len(self.out_value), -1, dtype=np.int64)
        self.spender[self.in_src[inside]] = in_tx[inside]


def hubs(g, n_addresses, limit):
    """Addresses that appear in at least `limit` different transactions."""
    n_tx = len(g.time)
    tx = np.concatenate([g.out_tx, np.repeat(np.arange(n_tx), np.diff(g.in_start))])
    address = np.concatenate([g.out_address, g.in_address])
    keep = address >= 0
    pairs = np.unique(address[keep] * n_tx + tx[keep])
    return np.bincount(pairs // n_tx, minlength=n_addresses) >= limit


def choose_seeds(g, stop, threshold, last_tx, per_group, groups, rng):
    """Uniformly chosen outputs of at least `threshold` satoshi made by
    transactions before last_tx, to an ordinary address that is not among the
    inputs.  Returns (output, group) pairs and the number eligible."""
    idx = np.flatnonzero((g.out_value >= threshold) & (g.out_tx < last_tx) & (g.out_address >= 0))
    idx = idx[~stop[g.out_address[idx]]]
    fresh = [o for o in idx if not _is_change(g, o)]
    pick = rng.permutation(np.array(fresh, dtype=np.int64))[:per_group * groups]
    return [(int(o), n % groups) for n, o in enumerate(pick)], len(fresh)


def _is_change(g, o):
    t = g.out_tx[o]
    return bool((g.in_address[g.in_start[t]:g.in_start[t + 1]] == g.out_address[o]).any())


class Trace:
    """Same result fields as flow.Trace, with one asset."""

    def __init__(self, graph, stop, rule):
        self.g = graph
        self.stop = stop
        self.fifo = rule == "fifo"

    def run(self, seeds, n_groups, track=False):
        g = self.g
        out_start, in_start = memoryview(g.out_start), memoryview(g.in_start)
        out_value, out_address = memoryview(g.out_value), memoryview(g.out_address)
        in_src, in_value, in_address = memoryview(g.in_src), memoryview(g.in_value), memoryview(g.in_address)
        spender, time, stop = memoryview(g.spender), memoryview(g.time), memoryview(self.stop)
        received = {} if track else None
        arrived = np.zeros((n_groups, DEPTH + 1, len(TIMES) + 1))
        pooled = np.zeros((n_groups, 1))
        fees = np.zeros(n_groups)
        dust = np.zeros(n_groups)
        held = {}                             # output -> {(group, depth): [share, share * seed time]}
                                              # or, first in first out, [[satoshi, such a dict or None]]
        todo, queued = [], set()

        def queue(o):
            u = spender[o]
            if u >= 0 and u not in queued:
                queued.add(u)
                heapq.heappush(todo, u)

        # A seed marks its output from the start.  If an earlier seed's value also
        # reaches that output, the two are added when the output is made.
        marks = {}
        # a key of its own until the first move (depth written as -1 - number),
        # so that the time of that move is measured from this receipt
        for n, (o, group) in enumerate(seeds):
            w = marks.setdefault(o, {}).setdefault((group, -1 - n), [0.0, 0.0])
            w[0] += 1.0
            w[1] += float(time[int(g.out_tx[o])])
        for o, mark in marks.items():
            held[o] = [[out_value[o], mark]] if self.fifo else mark
            queue(o)

        def add(part, mark, f):
            """part plus the fraction f of mark."""
            part = dict(part or {})
            for p, v in mark.items():
                w = part.get(p, (0.0, 0.0))
                part[p] = [w[0] + v[0] * f, w[1] + v[1] * f]
            return part

        def arrive(shares, o, now, mine):
            """Put shares on output o; `mine` marks change."""
            address = out_address[o]
            keep = {}
            for (group, depth), (q, qt) in shares.items():
                if not mine:
                    if depth < DEPTH:
                        depth = max(depth, 0) + 1
                        arrived[group, depth, bisect_left(TIMES, now - qt / q if q > 0 else 0)] += q
                    if received is not None:
                        received[group, address] = received.get((group, address), 0.0) + q
                halt = address >= 0 and stop[address]
                if halt and not mine:
                    pooled[group, 0] += q
                elif q < SMALL:
                    dust[group] += q
                else:
                    w = keep.setdefault((group, depth), [0.0, 0.0])
                    w[0] += q
                    w[1] += qt
            return keep

        while todo:
            t = heapq.heappop(todo)
            now = float(time[t])
            lo, hi = in_start[t], in_start[t + 1]
            total_in = 0
            for i in range(lo, hi):
                total_in += in_value[i]
            owners = {in_address[i] for i in range(lo, hi)}
            outputs = range(out_start[t], out_start[t + 1])
            if self.fifo:
                line = []                     # [satoshi, shares or None] in input order
                for i in range(lo, hi):
                    box = held.pop(in_src[i], None) if in_src[i] >= 0 else None
                    if box is None:
                        line.append([in_value[i], None])
                    else:
                        line.extend(box)
                k = 0
                for o in list(outputs) + [None]:          # None: the fee
                    need = out_value[o] if o is not None else total_in - sum(out_value[j] for j in outputs)
                    cut = []
                    while need > 0 and k < len(line):
                        size, part = line[k]
                        if size <= need:
                            need -= size
                            k += 1
                            cut.append([size, part])
                        else:
                            f = need / size
                            taken = None
                            if part is not None:
                                taken = {p: [v[0] * f, v[1] * f] for p, v in part.items()}
                                part = {p: [v[0] * (1 - f), v[1] * (1 - f)] for p, v in part.items()}
                            line[k] = [size - need, part]
                            cut.append([need, taken])
                            need = 0
                    if o is None:
                        for _, part in cut:
                            for (group, _), v in (part or {}).items():
                                fees[group] += v[0]
                        continue
                    mine = out_address[o] in owners and out_address[o] >= 0
                    box = [[size, arrive(part, o, now, mine) or None if part else None] for size, part in cut]
                    if o in marks:
                        box = [[size, add(part, marks[o], size / out_value[o])] for size, part in box]
                    if any(part for _, part in box):
                        held[o] = box
                        queue(o)
                continue
            pool = {}
            for i in range(lo, hi):
                box = held.pop(in_src[i], None) if in_src[i] >= 0 else None
                if box:
                    for p, v in box.items():
                        w = pool.setdefault(p, [0.0, 0.0])
                        w[0] += v[0]
                        w[1] += v[1]
            if not pool:
                continue
            spent = 0
            for o in outputs:
                spent += out_value[o]
                if out_value[o] <= 0:
                    continue
                f = out_value[o] / total_in
                mine = out_address[o] in owners and out_address[o] >= 0
                part = arrive({p: [v[0] * f, v[1] * f] for p, v in pool.items()}, o, now, mine)
                if o in marks:
                    part = add(part, marks[o], 1.0)
                if part:
                    held[o] = part
                    queue(o)
            f = (total_in - spent) / total_in if total_in else 1.0
            for (group, _), v in pool.items():
                fees[group] += v[0] * f

        resting = np.zeros((n_groups, 1))
        unmoved = np.zeros(n_groups)
        pieces = np.zeros(n_groups)
        for box in held.values():
            parts = (lot[1] for lot in box if lot[1]) if self.fifo else (box,)
            here = {}
            for part in parts:
                for (group, depth), v in part.items():
                    resting[group, 0] += v[0]
                    here[group] = here.get(group, 0.0) + v[0]
                    if depth <= 0:
                        unmoved[group] += v[0]
            for group, q in here.items():
                if q >= 1e-3:
                    pieces[group] += 1
        zero = np.zeros(n_groups)
        return {"received": received, "arrived": arrived, "resting": resting, "pooled": pooled, "burned": fees,
                "lost": zero, "dust": dust, "converted": zero.copy(), "unmoved": unmoved, "pieces": pieces}


def _memo(script_hex):
    """Text of an OP_RETURN script with one push."""
    raw = bytes.fromhex(script_hex[2:])
    if not raw:
        return ""
    start = 2 if raw[0] == 0x4c else 3 if raw[0] == 0x4d else 1
    return raw[start:].decode("utf-8", "replace")


def window(first, count, log=print, memos=False):
    """Read `count` days of Bitcoin transactions.  Returns the graph, the number
    of addresses, the transaction count of the first day and, if asked, the
    OP_RETURN texts as (transaction number, text) pairs."""
    s3 = data.filesystem()
    txids, times, n_out, n_in = [], [], [], []
    out_value, out_address, in_value, in_address, in_hash, in_index = [], [], [], [], [], []
    notes, offset, first_day_tx = [], 0, None
    columns = ["txid", "block_number", "index", "block_timestamp", "inputs", "outputs"]
    for day in data.days(first, count):
        path = data.ROOT + "v1.0/btc/transactions/date=" + day
        files = sorted(i.path for i in s3.get_file_info(fs.FileSelector(path)) if i.type == fs.FileType.File)
        if not files:
            raise IOError("no files under " + path)
        t = pa.concat_tables([pq.ParquetFile(s3.open_input_file(f), pre_buffer=True).read(columns=columns)
                              for f in files]).combine_chunks()
        order = np.lexsort((t["index"].to_numpy(), t["block_number"].to_numpy()))
        t = t.take(pa.array(order))
        txids.append(t["txid"].combine_chunks())
        times.append(t["block_timestamp"].cast(pa.int64()).to_numpy() // 1_000_000_000)
        inputs, outputs = t["inputs"].combine_chunks(), t["outputs"].combine_chunks()
        n_in.append(np.nan_to_num(pc.list_value_length(inputs).to_numpy(zero_copy_only=False)).astype(np.int64))
        n_out.append(np.nan_to_num(pc.list_value_length(outputs).to_numpy(zero_copy_only=False)).astype(np.int64))
        i, o = inputs.flatten(), outputs.flatten()
        in_value.append(np.rint(data.as_float(i.field("value")) * SATS).astype(np.int64))
        out_value.append(np.rint(data.as_float(o.field("value")) * SATS).astype(np.int64))
        in_address.append(i.field("address"))
        out_address.append(o.field("address"))
        in_hash.append(i.field("spent_transaction_hash"))
        in_index.append(np.nan_to_num(i.field("spent_output_index").to_numpy(zero_copy_only=False),
                                      nan=-1).astype(np.int64))
        if memos:
            script = o.field("script_hex")
            at = np.flatnonzero(pc.fill_null(pc.starts_with(script, OP_RETURN), False).to_numpy(zero_copy_only=False))
            if len(at):
                owner = np.repeat(np.arange(len(t)), n_out[-1])[at] + offset
                notes.extend(zip(owner.tolist(), (_memo(s) for s in script.take(pa.array(at)).to_pylist())))
        offset += len(t)
        if first_day_tx is None:
            first_day_tx = len(t)
        log("bitcoin %s: %d transactions, %d inputs, %d outputs" % (day, len(t), len(i), len(o)))
    n_in, n_out = np.concatenate(n_in), np.concatenate(n_out)
    ids, n_addresses, _ = data.number_accounts(out_address + in_address)
    n_o = int(n_out.sum())
    # an output without an address (data or a bare script) has no owner
    missing = np.concatenate([a.is_null().to_numpy(zero_copy_only=False) for a in out_address + in_address])
    ids = np.where(missing, -1, ids)
    every_txid = pa.chunked_array(txids, type=pa.string())
    spent = pc.index_in(pa.chunked_array(in_hash, type=pa.string()), value_set=every_txid.combine_chunks())
    spent = np.nan_to_num(spent.to_numpy(zero_copy_only=False), nan=-1).astype(np.int64)
    out_start = np.r_[0, np.cumsum(n_out)]
    index = np.concatenate(in_index)
    src = np.where((spent >= 0) & (index >= 0), out_start[np.maximum(spent, 0)] + index, -1)
    graph = Graph(np.concatenate(times), n_out, np.concatenate(out_value), ids[:n_o], n_in, src,
                  np.concatenate(in_value), ids[n_o:])
    return {"graph": graph, "n_addresses": n_addresses, "first_day_tx": first_day_tx, "memos": notes,
            "txids": every_txid}
