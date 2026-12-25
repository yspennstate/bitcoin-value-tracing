"""Transaction Tracing Rank (Wu et al., TRacer, Algorithm 1) on array storage.

The same local push as chaintrace.methods.ttr with the edges kept in sorted
arrays, so that tens of millions of them fit in memory.  The nodes are holdings
(account and asset).  A swap by the transaction's sender is an edge from the
holding given to the holding received, which carries the rank across assets.
"""
import heapq

import numpy as np


def edges(legs, tx_sender, stop):
    """Edges between holdings: (from, to, transaction, amount given, amount
    received).  Within a transaction every payer of an asset is matched with
    every payee of it in proportion to the amounts.  The legs of a swapping
    sender are not matched; they become one edge between its own holdings."""
    A = legs.n_assets
    key, tx, d = legs.key, legs.tx, legs.delta
    mine = (key // A == tx_sender[tx]) & ~stop[key // A]
    gave, got = mine & (d < 0), mine & (d > 0)
    n_tx = len(tx_sender)
    swapped = (np.bincount(tx[gave], minlength=n_tx) > 0) & (np.bincount(tx[got], minlength=n_tx) > 0)
    own = mine & swapped[tx]
    # ordinary matching, one (transaction, asset) block at a time
    group = tx * A + key % A
    order = np.argsort(group, kind="stable")
    order = order[~own[order]]
    neg, pos = order[d[order] < 0], order[d[order] > 0]
    first = np.searchsorted(group[pos], group[neg], "left")
    count = np.searchsorted(group[pos], group[neg], "right") - first
    who = np.repeat(np.arange(len(neg)), count)
    pick = np.repeat(first - np.r_[0, np.cumsum(count)[:-1]], count) + np.arange(count.sum())
    total = np.bincount(np.searchsorted(group[pos], group[pos], "left"), weights=d[pos], minlength=len(pos))
    given = -d[neg][who] * d[pos][pick] / total[np.searchsorted(group[pos], group[pos][pick], "left")]
    # swaps: each leg given goes to each asset received, split equally
    i, j = np.flatnonzero(own & (d < 0)), np.flatnonzero(own & (d > 0))
    first = np.searchsorted(tx[j], tx[i], "left")
    count = np.searchsorted(tx[j], tx[i], "right") - first
    sw = np.repeat(np.arange(len(i)), count)
    to = j[np.repeat(first - np.r_[0, np.cumsum(count)[:-1]], count) + np.arange(count.sum())]
    share = 1.0 / count[sw]
    n_gave = np.bincount(tx[i], minlength=n_tx)
    return (np.r_[key[neg][who], key[i][sw]], np.r_[key[pos][pick], key[to]],
            np.r_[tx[neg][who], tx[i][sw]], np.r_[given, -d[i][sw] * share],
            np.r_[given, d[to] / n_gave[tx[to]]])


class Side:
    def __init__(self, node, other, t, amount, n):
        order = np.lexsort((t, node))
        self.other, self.t, self.amount = other[order], t[order], amount[order]
        self.ptr = np.r_[0, np.cumsum(np.bincount(node, minlength=n))]

    def of(self, u):
        a, b = self.ptr[u], self.ptr[u + 1]
        return self.other[a:b], self.t[a:b], self.amount[a:b]


def ttr(out, inn, start, stop, alpha=0.15, beta=0.7, eps=1e-3, max_push=20000):
    """`start` maps (holding, time) to a share of the residual and `stop` is
    indexed by holding.  Returns {holding: rank}."""
    p, res, mass, heap = {}, {}, {}, []

    def add(u, t, x):
        box = res.setdefault(u, {})
        box[t] = box.get(t, 0.0) + x
        mass[u] = mass.get(u, 0.0) + x
        if mass[u] >= eps:
            heapq.heappush(heap, (-mass[u], u))

    for (u, t), x in start.items():
        add(u, t, x)
    pushes = 0
    while heap and pushes < max_push:
        neg, u = heapq.heappop(heap)
        if mass[u] < eps or -neg != mass[u]:
            continue
        pushes += 1
        items, res[u], mass[u] = res[u], {}, 0.0
        have = sum(items.values())
        p[u] = p.get(u, 0.0) + alpha * have
        if stop[u]:
            p[u] += (1 - alpha) * have
            continue
        when = np.fromiter(items.keys(), dtype=np.int64, count=len(items))
        share = np.fromiter(items.values(), dtype=np.float64, count=len(items))
        for forward, coeff, side in ((True, (1 - alpha) * beta, out), (False, (1 - alpha) * (1 - beta), inn)):
            other, t, amount = side.of(u)
            n = len(t)
            cum = np.r_[0.0, np.cumsum(amount)]
            if forward:
                i = np.searchsorted(t, when, "right")
                total = cum[n] - cum[i]
            else:
                i = np.searchsorted(t, when, "left")
                total = cum[i]
            live = total > 0
            for t0, x in zip(when[~live].tolist(), (coeff * share[~live]).tolist()):
                add(u, t0, x)
            if not live.any():
                continue
            at = np.zeros(n + 1)
            np.add.at(at, i[live], coeff * share[live] / total[live])
            running = np.cumsum(at[:n]) if forward else np.cumsum(at[::-1])[::-1][1:]
            give = running * amount
            k = np.flatnonzero(give > 0)
            for v, t1, x in zip(other[k].tolist(), t[k].tolist(), give[k].tolist()):
                add(v, t1, x)
    for u, x in mass.items():
        p[u] = p.get(u, 0.0) + alpha * x
    return p
