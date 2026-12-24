"""Depth of value in large outputs, 10 BTC and more (Section 5 of the paper).

Depth of a satoshi in a large output: how many large outputs in a row it has passed through, this one included. A
satoshi that comes into a transaction from a small input or a coinbase counts 0 there, so it has depth 1 in the large
output it lands in; a satoshi from a large input of depth d has depth d + 1.

The trace reads one row per transaction that spends a large output, from block 1 on. exact() follows every satoshi
first in, first out and carries a lower and an upper bound (lo, hi) on its depth. Where a row has the values of all
inputs (from block 541,250) the division is known exactly. Where it does not (small = None, before that block) the
division is known up to the first small input. A satoshi after that point may come from the small input, so its lo
there is 0 (1 in the output), and its hi at a position is the largest hi among the large inputs that can reach the
position when every small input is taken as 0 satoshis, which is the earliest each later input can start.

An input that no earlier row made comes from a transaction without a large input, or from a coinbase, and has depth
exactly 1: pass default=lambda k: (1, 1). The default UNKNOWN is for a record that does not start at block 1;
bounds() then gives an interval for each output made before the rows begin.

exact() also records, without using first in, first out, the shortest and longest chain of large outputs that could
lead to each output; every rule of division gives a depth between the two.

Run this file to test the bounds against a satoshi-by-satoshi trace of random small ledgers.
"""

BUCKETS = [(1, 1), (2, 2), (3, 5), (6, 10), (11, 30), (31, 60), (61, 10 ** 9)]
UNKNOWN = (1, 10 ** 9)    # a large input with no record: any depth from 1 up


def bounds(pre_rows, iv=None, default=lambda k: UNKNOWN):
    """pre_rows: (ins [large input ordinals], outs [large output ordinals], has_small) in chain order; has_small is
    True when the tx has a small input or is a coinbase, and 2 when it may also hold a large input the rows do not
    track. Returns {ordinal: (lo, hi)} for the large outputs still unspent at the end."""
    iv = {} if iv is None else iv
    for ins, outs, has_small in pre_rows:
        c = [iv.pop(k) if k in iv else default(k) for k in ins]
        if has_small == 2:      # the tx may also spend a large output the rows do not track: any depth
            c.append((0, 10 ** 9))
        elif has_small or not c:
            c.append((0, 0))
        r = (min(x[0] for x in c) + 1, min(max(x[1] for x in c) + 1, 10 ** 9))
        for ko in outs:
            iv[ko] = r
    return iv


def bucket(d):
    for i, (lo, hi) in enumerate(BUCKETS):
        if lo <= d <= hi:
            return i
    return len(BUCKETS) - 1


def exact(rows, VAL, pre, default=lambda k: UNKNOWN, count_from=0, deep=61):
    """rows: (h, nin, ins [(input index, ordinal)], outs [(ordinal, position in the line)], small {input index: value}
    or None when the small values are unknown), one per transaction; ins and outs list the large ones only. VAL:
    value of each large output by ordinal. pre: bounds() of the large outputs made before the rows (one not in pre
    gets default()). Returns satoshis made in rows at height count_from or later by the bucket of their lower and
    upper depth bound, the exactly known number, the shortest- and longest-path totals at depth >= deep, and the live
    segments."""
    carry, paths = {}, {}
    t = {"made": 0, "exact": 0, "unbounded": 0, "lo_by": [0] * len(BUCKETS), "hi_by": [0] * len(BUCKETS),
         "short_deep": 0, "lo_deep": 0, "long_deep": 0}
    for h, nin, ins, outs, small in rows:
        big = dict(ins)
        # line: segments (from, to, lo, hi) of the laid-out inputs. tail: (earliest start, hi) of everything from the
        # first small input of unknown value on; es: earliest position the next input can start at
        line, s, tail, es = [], 0, None, 0
        cand = [(0, 0)] if nin > len(ins) or not ins else []
        for j in range(nin):
            if j in big:
                k = big[j]
                segs = carry.pop(k, None)
                pp = paths.pop(k, None)
                if segs is None:
                    iv = tuple(pre.pop(k) if k in pre else default(k))
                    segs = [(0, VAL[k]) + iv]
                    pp = (iv[0], iv[0])
                cand.append(pp)
                if tail is None:
                    line += [(s + a, s + b, lo, hi) for a, b, lo, hi in segs]
                    s += VAL[k]
                else:
                    tail += [(es + a, hi) for a, b, lo, hi in segs]
                    es += VAL[k]
            elif small is not None:
                line.append((s, s + small[j], 0, 0))
                s += small[j]
            else:
                if tail is None:
                    tail, es = [], s
                tail.append((es, 0))
        if tail is not None:
            tail.sort()
            steps, m = [], -1
            for x, hi in tail:
                if hi > m:
                    m = hi
                    if steps and steps[-1][0] == x:
                        steps[-1] = (x, m)
                    else:
                        steps.append((x, m))
            for i, (x, m) in enumerate(steps):
                line.append((x, steps[i + 1][0] if i + 1 < len(steps) else 1 << 62, 0, m))
        pr = (min(c[0] for c in cand) + 1, max(c[1] for c in cand) + 1)
        for ko, p in outs:
            paths[ko] = pr
            e = p + VAL[ko]
            segs = []
            for a, b, lo, hi in line:
                if b <= p or a >= e:
                    continue
                x0, x1 = max(a, p) - p, min(b, e) - p
                nlo, nhi = lo + 1, min(hi + 1, 10 ** 9)
                if segs and segs[-1][1] == x0 and segs[-1][2] == nlo and segs[-1][3] == nhi:
                    segs[-1] = (segs[-1][0], x1, nlo, nhi)
                else:
                    segs.append((x0, x1, nlo, nhi))
            carry[ko] = segs
            if h < count_from:
                continue
            t["made"] += VAL[ko]
            t["short_deep"] += VAL[ko] if pr[0] >= deep else 0
            t["long_deep"] += VAL[ko] if pr[1] >= deep else 0
            for a, b, lo, hi in segs:
                w = b - a
                t["lo_deep"] += w if lo >= deep else 0
                t["exact"] += w if lo == hi else 0
                t["unbounded"] += w if hi >= 10 ** 9 else 0
                t["lo_by"][bucket(lo)] += w
                t["hi_by"][bucket(hi)] += w
    t["carry"], t["paths"] = carry, paths
    return t


def selftest(ledgers=2000, big=10, seed=1):
    """Random ledgers traced one satoshi at a time (truth) against exact() with small values hidden before a random
    height. Checks lo <= depth <= hi and shortest <= depth <= longest for every satoshi of every large output made by
    a transaction with a large input, and lo == hi == depth when no value is hidden."""
    import random
    rnd = random.Random(seed)
    checked = loose = 0
    for n in range(ledgers):
        VAL, unspent, rows, truth = {}, {}, [], []
        hidden_before = 0 if n % 4 == 0 else rnd.randrange(1, 25)
        nxt = 0
        for _ in range(6):                       # coinbase outputs: depth 1 if large
            v = rnd.choice([rnd.randrange(1, big), rnd.randrange(big, 4 * big)])
            VAL[nxt] = v
            unspent[nxt] = [1 if v >= big else 0] * v
            nxt += 1
        for h in range(1, 25):
            take = rnd.sample(sorted(unspent), min(len(unspent), rnd.randrange(1, 4)))
            line, ins, small = [], [], {}
            for j, k in enumerate(take):
                line += unspent.pop(k)
                if VAL[k] >= big:
                    ins.append((j, k))
                else:
                    small[j] = VAL[k]
            total, p, outs, made = len(line), 0, [], []
            while p < total:
                v = min(total - p, rnd.choice([rnd.randrange(1, big), rnd.randrange(big, 4 * big)]))
                if p and rnd.random() < 0.1:
                    break                        # the rest is the fee
                VAL[nxt] = v
                depth = [d + 1 for d in line[p:p + v]] if v >= big else [0] * v
                unspent[nxt] = depth
                if v >= big:
                    outs.append((nxt, p))
                    made.append((nxt, depth))
                nxt += 1
                p += v
            if ins:
                rows.append((h, len(take), ins, outs, None if h < hidden_before else small))
                truth.append(made)
            v = rnd.randrange(big, 3 * big)      # a new coinbase output
            VAL[nxt] = v
            unspent[nxt] = [1] * v
            nxt += 1
        for i, made in enumerate(truth):
            t = exact(rows[:i + 1], VAL, {}, default=lambda k: (1, 1))
            for k, depth in made:
                segs = t["carry"][k]
                assert segs[0][0] == 0 and segs[-1][1] == len(depth), "segments do not cover the output"
                assert all(a[1] == b[0] for a, b in zip(segs, segs[1:])), "gap between segments"
                short, long_ = t["paths"][k]
                for a, b, lo, hi in segs:
                    for x in range(a, b):
                        assert lo <= depth[x] <= hi, (n, i, k, x, lo, depth[x], hi)
                        assert short <= depth[x] <= long_, (n, i, k, x, short, depth[x], long_)
                        if not hidden_before:
                            assert lo == hi == depth[x], (n, i, k, x, lo, depth[x], hi)
                        checked += 1
                        loose += lo != hi
    print("ok: %d ledgers, %d satoshis within their bounds, %d of them with lo < hi" % (ledgers, checked, loose))


if __name__ == "__main__":
    selftest()
