"""Follow chosen receipts forward under the proportional or first-in-first-out rule.

Every chosen receipt (a seed) carries one unit of share.  A share moves with the
money that carries it, so shares of different seeds never interact and the total
over all places stays equal to the number of seeds.  Only transactions that
spend from a marked holding are visited.

Places a share can end up: an ordinary account, a hub (an account with very many
counterparties, where value is pooled, so it is not followed further), the zero
address, or lost (a leg with no matching receipt).  A part of a share smaller
than SMALL is set aside as dust instead of being followed.
"""
import heapq
from bisect import bisect_left
from collections import deque

import numpy as np

DEPTH = 12                                    # deeper arrivals are counted here
SMALL = 1e-4                                  # smallest part of a share followed
TIMES = (600, 3600, 6 * 3600, 86400, 3 * 86400, 6 * 86400)   # seconds after the seed


class Trace:
    def __init__(self, legs, tx_time, tx_sender, stop, rule, opening="min", zero=-1, through=None, label=None):
        self.legs = legs
        self.time = tx_time
        self.sender = tx_sender
        self.stop = stop                      # boolean per account
        self.fifo = rule == "fifo"
        self.before = legs.before_min if opening == "min" else legs.before_cushion
        self.zero = zero
        self.through = through                # accounts that only carry value across: not a step
        self.label = label                    # a class per account, to report where value ended

    def run(self, seeds, n_groups, track=False):
        """seeds: list of (leg index, group).  A group is a set of seeds that is
        reported together."""
        L, A = self.legs, self.legs.n_assets
        # memoryviews give plain numbers, much faster than indexing arrays
        bounds = memoryview(L.bounds(len(self.time)))
        key, delta, before = memoryview(L.key), memoryview(L.delta), memoryview(self.before)
        tx_of, next_debit = memoryview(L.tx), memoryview(L.next_debit)
        tx_time, sender = memoryview(self.time), memoryview(self.sender)
        stop = memoryview(self.stop)
        carrier = None if self.through is None else memoryview(self.through)
        received = {} if track else None      # (group, account) -> shares that arrived
        at = {}                               # leg -> groups seeded at this credit
        # A share is filed under (group, depth).  Until its first move a receipt
        # keeps a key of its own (depth written as -1 - number), so that the time
        # of the first move is measured from that receipt and not from a mean.
        for n, (leg, g) in enumerate(seeds):
            at.setdefault(int(leg), []).append((g, -1 - n))
        arrived = np.zeros((n_groups, DEPTH + 1, len(TIMES) + 1))
        pooled = np.zeros((n_groups, A))
        burned = np.zeros(n_groups)
        lost = np.zeros(n_groups)
        dust = np.zeros(n_groups)
        converted = np.zeros(n_groups)        # shares that went through a swap, with repeats
        label = None if self.label is None else memoryview(self.label)
        ended = None if label is None else np.zeros((n_groups, int(self.label.max()) + 1))
        held = {}                             # holding -> marked content
        seen = {}                             # holding -> balance after the last visit (fifo)
        todo = list({tx_of[leg] for leg in at})
        queued = set(todo)
        heapq.heapify(todo)

        def take(k, i):
            """Remove the debit of leg i from holding k and return its shares."""
            amount, had = -delta[i], before[i]
            box = held.get(k)
            if box is None:
                return {}
            if not self.fifo:
                f = 1.0 if had <= amount else amount / had
                out = {p: [v[0] * f, v[1] * f] for p, v in box.items()}
                if f >= 1.0:
                    del held[k]
                else:
                    for v in box.values():
                        v[0] *= 1 - f
                        v[1] *= 1 - f
                return out
            if had - seen[k] > 1e-9:          # clean receipts since the last visit
                box.append([had - seen[k], None])
            out, need = {}, amount
            while box and need > 1e-9:
                lot = box[0]
                if lot[0] <= need + 1e-9:
                    need -= lot[0]
                    box.popleft()
                    part = lot[1]
                else:
                    f = need / lot[0]
                    part = None
                    if lot[1] is not None:
                        part = {p: [v[0] * f, v[1] * f] for p, v in lot[1].items()}
                        for v in lot[1].values():
                            v[0] *= 1 - f
                            v[1] *= 1 - f
                    lot[0] -= need
                    need = 0.0
                if part:
                    for p, v in part.items():
                        w = out.setdefault(p, [0.0, 0.0])
                        w[0] += v[0]
                        w[1] += v[1]
            seen[k] = had - amount
            if not any(lot[1] for lot in box):
                del held[k]
            return out

        def put(k, i, shares):
            """Add the credit of leg i to holding k, carrying `shares`."""
            amount, had = delta[i], before[i]
            box = held.get(k)
            if not self.fifo:
                if shares:
                    if box is None:
                        box = held[k] = {}
                    for p, v in shares.items():
                        w = box.setdefault(p, [0.0, 0.0])
                        w[0] += v[0]
                        w[1] += v[1]
                return
            if box is None:
                if not shares:
                    return
                box = held[k] = deque()
                if had > 1e-9:
                    box.append([had, None])
            elif had - seen[k] > 1e-9:
                box.append([had - seen[k], None])
            box.append([amount, shares or None])
            seen[k] = had + amount

        def arrive(shares, k, now):
            """Shares that moved to another owner go one step deeper."""
            account, asset = int(k // A), int(k % A)
            out = {}
            if carrier is not None and carrier[account]:
                return {p: [v[0], v[1]] for p, v in shares.items()}
            for (g, depth), (q, qt) in shares.items():
                if depth < DEPTH:
                    depth = max(depth, 0) + 1
                    elapsed = now - qt / q if q > 0 else 0
                    arrived[g, depth, bisect_left(TIMES, elapsed)] += q
                if received is not None:
                    received[g, account] = received.get((g, account), 0.0) + q
                if account == self.zero:
                    burned[g] += q
                elif q < SMALL and not stop[account]:
                    dust[g] += q
                elif stop[account]:
                    pooled[g, asset] += q
                    if label is not None:
                        ended[g, label[account]] += q
                else:
                    w = out.setdefault((g, depth), [0.0, 0.0])
                    w[0] += q
                    w[1] += qt
            return out

        while todo:
            t = heapq.heappop(todo)
            queued.discard(t)
            now = float(tx_time[t])
            lo, hi = bounds[t], bounds[t + 1]
            legs_by_asset = {}
            for i in range(lo, hi):
                legs_by_asset.setdefault(int(key[i] % A), []).append(i)
            # a sender that gives one asset and receives another has swapped
            me = sender[t]
            gave = [i for i in range(lo, hi) if key[i] // A == me and delta[i] < 0]
            got = [i for i in range(lo, hi) if key[i] // A == me and delta[i] > 0]
            swap = bool(gave and got) and not stop[me]
            carried = {}                      # shares the swapper is converting
            if swap:
                for i in gave:
                    for p, v in take(int(key[i]), i).items():
                        w = carried.setdefault(p, [0.0, 0.0])
                        w[0] += v[0]
                        w[1] += v[1]
            skip = set(gave) if swap else set()
            back = {}                         # the swapper's receipts and their weights
            if swap:                          # one receipt per asset, split equally
                back = {i: 1.0 / len(got) for i in got}
                for p, v in carried.items():
                    converted[p[0]] += v[0]
            for asset, rows in legs_by_asset.items():
                pool = {}
                for i in rows:
                    if delta[i] < 0 and i not in skip and not stop[key[i] // A]:
                        for p, v in take(int(key[i]), i).items():
                            w = pool.setdefault(p, [0.0, 0.0])
                            w[0] += v[0]
                            w[1] += v[1]
                credit = [i for i in rows if delta[i] > 0]
                total = sum(delta[i] for i in credit)
                if total <= 0:
                    for p, v in pool.items():
                        lost[p[0]] += v[0]
                for i in credit:
                    k = int(key[i])
                    f = delta[i] / total
                    part = {p: [v[0] * f, v[1] * f] for p, v in pool.items()} if pool else {}
                    if part:
                        part = arrive(part, k, now)
                    f = back.get(i)
                    if f:                     # a conversion keeps its owner and depth
                        for p, v in carried.items():
                            w = part.setdefault(p, [0.0, 0.0])
                            w[0] += v[0] * f
                            w[1] += v[1] * f
                    put(k, i, part)
            for i in range(lo, hi):
                k = int(key[i])
                if i in at:                   # seed the receipt just credited
                    mark = {p: [1.0, now] for p in at[i]}
                    if self.fifo:
                        box = held.get(k)
                        if box is None:
                            box = held[k] = deque()
                            if before[i] > 1e-9:
                                box.append([before[i], None])
                            box.append([delta[i], mark])
                            seen[k] = before[i] + delta[i]
                        else:
                            lot = box[-1]     # the credit appended a moment ago
                            merged = dict(lot[1] or {})
                            for p, v in mark.items():
                                w = merged.get(p, [0.0, 0.0])
                                merged[p] = [w[0] + v[0], w[1] + v[1]]
                            lot[1] = merged
                    else:
                        box = held.setdefault(k, {})
                        for p, v in mark.items():
                            w = box.setdefault(p, [0.0, 0.0])
                            w[0] += v[0]
                            w[1] += v[1]
                if k in held:
                    j = next_debit[i]
                    if j >= 0:
                        u = tx_of[j]
                        if u > t and u not in queued:
                            queued.add(u)
                            heapq.heappush(todo, u)

        resting = np.zeros((n_groups, A))     # in ordinary accounts, by asset
        unmoved = np.zeros(n_groups)          # still with the first recipient
        pieces = np.zeros(n_groups)           # holdings with at least 0.001 of a seed
        for k, box in held.items():
            parts = (lot[1] for lot in box if lot[1]) if self.fifo else (box,)
            here = {}
            for part in parts:
                for (g, depth), v in part.items():
                    resting[g, k % A] += v[0]
                    if label is not None:
                        ended[g, label[k // A]] += v[0]
                    here[g] = here.get(g, 0.0) + v[0]
                    if depth <= 0:
                        unmoved[g] += v[0]
            for g, q in here.items():
                if q >= 1e-3:
                    pieces[g] += 1
        out = {"received": received, "arrived": arrived, "resting": resting, "pooled": pooled, "burned": burned,
                "lost": lost, "dust": dust, "converted": converted, "unmoved": unmoved, "pieces": pieces}
        if ended is not None:                 # value at rest or at a hub, by class of account
            out["ended"] = ended
        return out


def check(result, seeds_per_group):
    """Largest relative error in the conservation of shares over the groups."""
    total = (result["resting"].sum(1) + result["pooled"].sum(1) + result["burned"] + result["lost"]
             + result["dust"])
    return float(np.max(np.abs(total - seeds_per_group) / np.maximum(seeds_per_group, 1)))


def choose_seeds(legs, tx_sender, stop, zero, asset, threshold, last_tx, per_group, groups, rng):
    """Uniformly chosen receipts of at least `threshold` of one asset, by an
    ordinary account, in transactions before last_tx.  Returns (leg, group) pairs."""
    A = legs.n_assets
    account = legs.key // A
    ok = (legs.tx < last_tx) & (legs.key % A == asset) & (legs.delta >= threshold)
    idx = np.flatnonzero(ok)
    idx = idx[(~stop[account[idx]]) & (account[idx] != zero)]
    # a receipt that is the second half of the sender's own swap is not a fresh receipt
    idx = idx[account[idx] != tx_sender[legs.tx[idx]]]
    want = min(len(idx), per_group * groups)
    pick = rng.permutation(idx)[:want]
    return [(int(leg), n % groups) for n, leg in enumerate(pick)], len(idx)
