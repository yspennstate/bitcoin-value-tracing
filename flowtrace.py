"""Tracing rules on a ledger of transactions, in exact integer arithmetic. No third-party packages.

A ledger is a list of transactions (inputs, outputs). inputs is a list of output names (t, j), meaning output j of
transaction t. outputs is a list of whole values. A transaction without inputs is a coinbase.

The sources are a set of outputs whose whole value is followed. A source is labelled with its own name even if traced
value flows into it, so to add up several sources choose ones that cannot receive each other's units (by spends, or by
carried fees).

Fees. With fees="stop" (the default) a fee is split off like an output and then goes no further. With fees="carry" a
coinbase closes a block: it collects the fees paid since the previous coinbase, so its parts are drawn from its new
units followed by those fees, in order. The new units are sum(outputs) minus the fees unless a third entry of the
coinbase gives them; anything the coinbase does not claim is lost.

Command line:  python flowtrace.py examples/small_ledger.json --rule fifo --fees stop
"""
import argparse
import json
from collections import deque

RULES = ("fifo", "lifo", "prorata", "poison")
FEES = ("stop", "carry")


# ---------------------------------------------------------------- ledger

def outputs(L):
    """all output names, in ledger order"""
    return [(t, j) for t, tx in enumerate(L) for j in range(len(tx[1]))]


def value(L, o):
    return L[o[0]][1][o[1]]


def unspent(L):
    spent = {tuple(i) for tx in L for i in tx[0]}
    return [o for o in outputs(L) if o not in spent]


def _steps(L, fees):
    """one (t, input keys, part values, new units) per transaction.

    A key is an output name, ("fee", t) or ("new", t). Parts are the outputs followed by the fee (for a coinbase, by
    the unclaimed remainder). Also returns the value of every key."""
    if fees not in FEES:
        raise ValueError("fees must be 'stop' or 'carry'")
    steps, val, spent, pending = [], {}, set(), []
    for t, tx in enumerate(L):
        ins, outs = [tuple(i) for i in tx[0]], list(tx[1])
        if any(not isinstance(v, int) or v < 0 for v in outs):
            raise ValueError("transaction %d: values must be whole numbers, zero or more" % t)
        new = 0
        if ins:
            for i in ins:
                if i not in val or i in spent or not isinstance(i[1], int):
                    raise ValueError("transaction %d: input %r is missing or already spent" % (t, i))
                spent.add(i)
            keys = ins
            total = sum(val[i] for i in ins)
            if sum(outs) > total:
                raise ValueError("transaction %d: outputs exceed inputs" % t)
        elif fees == "carry":
            paid = sum(val[k] for k in pending)
            new = tx[2] if len(tx) > 2 else sum(outs) - paid
            if new < 0 or sum(outs) > new + paid:
                raise ValueError("coinbase %d: outputs do not fit its new units and fees; give the new units" % t)
            val[("new", t)] = new
            keys = [("new", t)] + pending
            pending = []
            total = new + paid
        else:
            keys, total, new = [], sum(outs), sum(outs)
        parts = outs + [total - sum(outs)]
        steps.append((t, keys, parts, new))
        for j, v in enumerate(outs):
            val[(t, j)] = v
        val[("fee", t)] = parts[-1]
        if ins and fees == "carry" and parts[-1]:
            pending.append(("fee", t))
    return steps, val


# ---------------------------------------------------------------- FIFO and LIFO

def _push(runs, label, n):
    if n:
        if runs and runs[-1][0] == label:
            runs[-1][1] += n
        else:
            runs.append([label, n])


def _cut(line, sizes, from_back):
    """cut a list of [label, length] runs into consecutive pieces, taken from the front or from the back"""
    line = deque([a, n] for a, n in line)
    pieces = []
    for size in sizes:
        taken = []
        while size:
            run = line[-1] if from_back else line[0]
            n = min(size, run[1])
            taken.append((run[0], n))
            run[1] -= n
            size -= n
            if not run[1]:
                line.pop() if from_back else line.popleft()
        piece = []
        for label, n in (reversed(taken) if from_back else taken):
            _push(piece, label, n)
        pieces.append(piece)
    return pieces


def _ordered(L, sources, fees, from_back):
    steps, val = _steps(L, fees)
    A = {tuple(a) for a in sources}
    runs = {}
    for t, keys, parts, new in steps:
        line = []
        if not keys:
            _push(line, None, sum(parts))
        for k in keys:
            if k[0] == "new":
                _push(line, None, val[k])
            else:
                for label, n in runs[k]:
                    _push(line, label, n)
        pieces = _cut(line, parts, from_back)
        for j in range(len(parts) - 1):
            o = (t, j)
            if o in A:
                runs[o] = [[o, val[o]]] if val[o] else []
            else:
                runs[o] = pieces[j]
        runs[("fee", t)] = pieces[-1]
    return runs


def fifo(L, sources, fees="stop"):
    """First in, first out. Returns {key: [[label, length], ...]}; label None is untraced, and a key is an output
    name or ("fee", t). Inputs are laid end to end in order; outputs, then the fee, take consecutive stretches."""
    return _ordered(L, sources, fees, False)


def lifo(L, sources, fees="stop"):
    """Last in, first out: as fifo, but each part takes its stretch from the back of the line, keeping the order
    inside the stretch."""
    return _ordered(L, sources, fees, True)


def by_source(runs):
    """{source: units} for a list of runs, untraced units left out"""
    res = {}
    for label, n in runs:
        if label is not None:
            res[label] = res.get(label, 0) + n
    return res


# ---------------------------------------------------------------- pro rata

def split(T, w):
    """Largest remainder split of T units over parts of sizes w (Hamilton's method), ties to the earlier part.
    Needs 0 <= T <= sum(w)."""
    V = sum(w)
    if not 0 <= T <= V:
        raise ValueError("T must lie between 0 and the sum of the parts")
    if V == 0:
        return [0] * len(w)
    q = [T * x // V for x in w]
    r = [T * x % V for x in w]
    for j in sorted(range(len(w)), key=lambda j: (-r[j], j))[: T - sum(q)]:
        q[j] += 1
    return q


def prorata(L, sources, fees="stop"):
    """Integer pro rata (haircut) for the source set as a whole. Returns {key: traced units}: the traced total of a
    transaction's inputs is split over its parts in proportion to their values."""
    steps, val = _steps(L, fees)
    A = {tuple(a) for a in sources}
    tau = {}
    for t, keys, parts, new in steps:
        T = sum(tau.get(k, 0) for k in keys if k[0] != "new")
        shares = split(T, parts)
        for j in range(len(parts) - 1):
            tau[(t, j)] = val[(t, j)] if (t, j) in A else shares[j]
        tau[("fee", t)] = shares[-1]
    return tau


def prorata_by_source(L, sources, fees="stop"):
    """Pro rata with every source kept separate in one pass: {key: {source: units}}. Each source is split on its own,
    so the figure for a source equals prorata() run with that source alone (when no source can receive another's units).
    Rounding is per source, so these figures need not add up to the pooled prorata() value."""
    steps, val = _steps(L, fees)
    A = {tuple(a) for a in sources}
    res = {}
    for t, keys, parts, new in steps:
        total = {}
        for k in keys:
            if k[0] != "new":
                for a, s in res[k].items():
                    total[a] = total.get(a, 0) + s
        got = [dict() for _ in parts]
        for a, s in total.items():
            for j, x in enumerate(split(s, parts)):
                if x:
                    got[j][a] = x
        for j in range(len(parts) - 1):
            o = (t, j)
            if o in A:
                res[o] = {o: val[o]} if val[o] else {}
            else:
                res[o] = got[j]
        res[("fee", t)] = got[-1]
    return res


# ---------------------------------------------------------------- poison

def poison(L, sources, fees="stop"):
    """If any traced unit goes in, everything that comes out is traced. Returns {key: traced units}."""
    steps, val = _steps(L, fees)
    A = {tuple(a) for a in sources}
    tau = {}
    for t, keys, parts, new in steps:
        dirty = any(tau.get(k, 0) for k in keys if k[0] != "new")
        for j in range(len(parts) - 1):
            o = (t, j)
            tau[o] = val[o] if o in A or dirty else 0
        tau[("fee", t)] = parts[-1] if dirty else 0
    return tau


def trace(L, sources, rule="fifo", fees="stop"):
    """{output or ("fee", t): traced units} under one of RULES"""
    if rule == "poison":
        return poison(L, sources, fees)
    if rule == "prorata":
        return prorata(L, sources, fees)
    if rule in ("fifo", "lifo"):
        runs = (fifo if rule == "fifo" else lifo)(L, sources, fees)
        return {k: sum(n for label, n in r if label is not None) for k, r in runs.items()}
    raise ValueError("rule must be one of " + ", ".join(RULES))


# ---------------------------------------------------------------- distance in transactions

def hops(L, sources):
    """{output: (fewest, most)} transactions on a path from a source, for the outputs that have one. A path goes from
    an input of a transaction to any of its outputs; values play no part and fees are not followed."""
    A = {tuple(a) for a in sources}
    d = {}
    for t, tx in enumerate(L):
        known = [d[tuple(i)] for i in tx[0] if tuple(i) in d]
        through = (1 + min(lo for lo, _ in known), 1 + max(hi for _, hi in known)) if known else None
        for j in range(len(tx[1])):
            if (t, j) in A:
                d[(t, j)] = (0, 0)
            elif through:
                d[(t, j)] = through
    return d


def shortest_path(L, sources, o):
    """a shortest chain of outputs from a source to o, or None"""
    d = hops(L, sources)
    o = tuple(o)
    if o not in d:
        return None
    path = [o]
    while d[path[-1]][0]:
        ins = [tuple(i) for i in L[path[-1][0]][0]]
        path.append(min((i for i in ins if i in d), key=lambda i: d[i][0]))
    return path[::-1]


# ---------------------------------------------------------------- FIFO certificates (fees stop)

def certificate(L, sources, o, x, m=1):
    """A short proof that units x .. x+m-1 of output o come from one source under FIFO, or None if they do not (they
    are untraced, or they split between inputs on the way back). It holds the path of (output, offset) pairs and the
    records of the transactions needed to check it."""
    A = {tuple(a) for a in sources}
    o = tuple(o)
    if m < 1 or x < 0 or x + m > value(L, o):
        return None
    chain = [(o, x)]
    while o not in A:
        ins, outs = L[o[0]][0], L[o[0]][1]
        g = sum(outs[: o[1]]) + x
        before = 0
        for i in map(tuple, ins):
            if before <= g < before + value(L, i):
                break
            before += value(L, i)
        else:
            return None
        if g + m > before + value(L, i):
            return None
        o, x = i, g - before
        chain.append((o, x))
    need = {o[0]}
    for (p, _), (c, _) in zip(chain, chain[1:]):
        ins = [tuple(i) for i in L[p[0]][0]]
        need.add(p[0])
        need.update(i[0] for i in ins[: ins.index(c) + 1])
    records = {t: ([tuple(i) for i in L[t][0]], list(L[t][1])) for t in need}
    return {"chain": chain, "m": m, "records": records}


def check_certificate(cert, sources, o, x, m=1):
    """Check a certificate using only the records inside it. The records themselves have to be checked against the
    ledger (for Bitcoin, against block headers) by other means."""
    A = {tuple(a) for a in sources}
    try:
        R, chain = cert["records"], [(tuple(c), y) for c, y in cert["chain"]]

        def val(c):
            return R[c[0]][1][c[1]]

        a, y = chain[-1]
        if m < 1 or cert["m"] != m or chain[0] != (tuple(o), x) or a not in A:
            return False
        if x < 0 or x + m > val(chain[0][0]) or y < 0 or y + m > val(a):
            return False
        for (p, xp), (c, xc) in zip(chain, chain[1:]):
            if p in A or min(p[1], c[1]) < 0:
                return False
            ins, outs = [tuple(i) for i in R[p[0]][0]], R[p[0]][1]
            before = sum(val(i) for i in ins[: ins.index(c)])
            g = sum(outs[: p[1]]) + xp
            if not (before <= g and g + m <= before + val(c) and xc == g - before):
                return False
        return True
    except (KeyError, IndexError, ValueError, TypeError):
        return False


# ---------------------------------------------------------------- pro rata bounds from part of the ledger (fees stop)

def bounds(records, sources, known):
    """Lower and upper bounds for the unrounded pro rata value of the outputs of the transactions in `known`, using
    only records[t] for t in known and for the creators of their inputs. An input made outside `known` counts as
    anywhere between nothing and its whole value. Returns (low, high)."""
    A = {tuple(a) for a in sources}
    low, high = {}, {}

    def val(o):
        return records[o[0]][1][o[1]]

    for t in sorted(known):
        ins, outs = [tuple(i) for i in records[t][0]], records[t][1]
        got = [(val(i), val(i)) if i in A else (low[i], high[i]) if i[0] in known else (0, val(i)) for i in ins]
        lo_in, hi_in = sum(a for a, _ in got), sum(b for _, b in got)
        V = sum(val(i) for i in ins)
        for j, w in enumerate(outs):
            o = (t, j)
            if o in A:
                low[o] = high[o] = w
            elif ins and V:
                low[o], high[o] = w * lo_in // V, -(-w * hi_in // V)
            else:
                low[o] = high[o] = 0
    return low, high


# ---------------------------------------------------------------- command line

def load(path):
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    L = []
    for tx in data["transactions"]:
        row = ([tuple(i) for i in tx.get("in", [])], tx["out"])
        L.append(row + (tx["new"],) if "new" in tx else row)
    return L, [tuple(a) for a in data["sources"]]


def main():
    ap = argparse.ArgumentParser(description="Trace value through a small ledger.")
    ap.add_argument("ledger", help="JSON file, see examples/small_ledger.json")
    ap.add_argument("--rule", choices=RULES, default="fifo")
    ap.add_argument("--fees", choices=FEES, default="stop")
    args = ap.parse_args()
    L, sources = load(args.ledger)
    res = trace(L, sources, args.rule, args.fees)
    far = hops(L, sources)
    print("unspent output   value  traced  fewest and most hops")
    for o in unspent(L):
        print("%14s  %6d  %6d  %s" % ("%d:%d" % o, value(L, o), res[o],
                                     "%d..%d" % far[o] if o in far else "-"))


if __name__ == "__main__":
    main()
