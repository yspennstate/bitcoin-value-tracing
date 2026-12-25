"""The five marking rules on an account ledger.

Poison, proportional (haircut), first in first out, last in first out, and
marked-to-largest.  All arithmetic is in integers, so that for every rule
except poison the marked value is conserved exactly:

    marked value held + marked value paid as fees + marked value in transit
    + marked value lost to conversion fees and rounding  =  value stolen.

A balance is tracked per (account, asset).  Value moves as a "parcel", a list of
(amount, marked) pieces; only the two queue rules care about their order.

Marked-to-largest needs a list of outputs to rank.  On an account ledger the
outputs of one spending step are the consecutive payments made by the same
account in the same asset within one transaction (the fee included), together
with the balance that stays behind.  The marked units go to the largest first.
"""
from collections import deque

from .model import LOCK, NASSETS, NATIVE, PRICE, RELEASE, THEFT

RULES = ("poison", "proportional", "fifo", "lifo", "largest")


def marked(parcel):
    return sum(n for n, m in parcel if m)


class Result:
    def __init__(self):
        self.inflow = {}      # account -> marked value ever received
        self.held = 0         # marked value still in accounts at the end
        self.fees = 0         # marked value paid as fees
        self.pending = 0      # marked value locked and never released
        self.lost = 0         # marked value lost in conversions (fees, rounding)
        self.stolen = 0


class Engine:
    def __init__(self, rule, genesis, terminal=()):
        if rule not in RULES:
            raise ValueError(rule)
        self.rule = rule
        self.queue = rule in ("fifo", "lifo")
        self.terminal = frozenset(terminal)    # accounts that never pass a mark on
        self.bal = {}
        self.mark = {}        # key -> marked amount (rules that do not keep lots)
        self.lots = {}        # key -> deque of [amount, marked]
        self.sink = {}        # key -> marked amount held by a terminal account
        self.poisoned = set()
        self.pending = {}     # link -> (parcel, asset, amount)
        self.out = Result()
        for (a, s), n in genesis.items():
            k = a * NASSETS + s
            self.bal[k] = n
            if self.queue and n:
                self.lots[k] = deque([[n, False]])

    # -- moving value out of and into an account ---------------------------
    def take(self, a, s, n, chosen=None):
        """Remove n units of asset s from account a and return the parcel."""
        if a in self.terminal:
            return [(n, False)]
        k = a * NASSETS + s
        have = self.bal.get(k, 0)
        if n > have:
            raise ValueError(f"overdraft: account {a} asset {s} has {have}, sends {n}")
        self.bal[k] = have - n
        if self.queue:
            lots, out, need = self.lots.get(k), [], n
            fifo = self.rule == "fifo"
            while need:
                lot = lots[0] if fifo else lots[-1]
                use = min(lot[0], need)
                out.append((use, lot[1]))
                lot[0] -= use
                need -= use
                if not lot[0]:
                    lots.popleft() if fifo else lots.pop()
            if not fifo:
                out.reverse()        # keep the sender's stacking order
            return out
        m = self.mark.get(k, 0)
        if self.rule == "poison":
            x = n if a in self.poisoned else 0
            x_held = min(m, n)
            self.mark[k] = m - x_held
        else:
            if self.rule == "proportional":
                x = m * n // have if have else 0
            else:
                x = chosen or 0    # None only for the marked transfer itself
            self.mark[k] = m - x
        return [(n - x, False), (x, True)]

    def put(self, a, s, parcel):
        x = marked(parcel)
        if x:
            self.out.inflow[a] = self.out.inflow.get(a, 0) + x * PRICE[s]
        k = a * NASSETS + s
        if a in self.terminal:
            if x:
                self.sink[k] = self.sink.get(k, 0) + x
            return
        self.bal[k] = self.bal.get(k, 0) + sum(n for n, _ in parcel)
        if self.queue:
            lots = self.lots.setdefault(k, deque())
            for n, m in parcel:
                if not n:
                    continue
                if lots and lots[-1][1] == m:
                    lots[-1][0] += n
                else:
                    lots.append([n, m])
        else:
            if x:
                self.mark[k] = self.mark.get(k, 0) + x
                if self.rule == "poison":
                    self.poisoned.add(a)

    # -- marked-to-largest -------------------------------------------------
    def allocate(self, a, s, amounts):
        """Marked units for each output; the remaining balance competes too."""
        k = a * NASSETS + s
        have, m = self.bal.get(k, 0), self.mark.get(k, 0)
        outputs = list(amounts) + [have - sum(amounts)]
        give = [0] * len(outputs)
        for i in sorted(range(len(outputs)), key=lambda i: (-outputs[i], i)):
            give[i] = min(m, max(outputs[i], 0))
            m -= give[i]
        return give[:-1]

    # -- transactions ------------------------------------------------------
    def apply(self, tx):
        moves = []
        if tx.fee:
            moves.append((tx.payer, None, NATIVE[tx.chain], tx.fee, 0, None))
        moves += tx.ops
        i = 0
        while i < len(moves):
            j = i + 1
            src, asset, role = moves[i][0], moves[i][2], moves[i][4]
            chosen = [None]
            if self.rule == "largest" and src not in self.terminal and role in (0, LOCK):
                while j < len(moves) and moves[j][0] == src and moves[j][2] == asset and moves[j][4] in (0, LOCK):
                    j += 1
                chosen = self.allocate(src, asset, [m[3] for m in moves[i:j]])
            for m, c in zip(moves[i:j], chosen):
                self.move(m, c)
            i = j

    def move(self, op, chosen):
        src, dst, s, n, role, link = op
        if role == RELEASE:
            parcel = self.release(link, s, n)
        else:
            parcel = self.take(src, s, n, chosen)
        if role == THEFT:
            parcel = [(n, True)]
            self.out.stolen += n * PRICE[s]
            if self.rule == "poison":
                self.poisoned.add(dst)
        if dst is None:
            self.out.fees += marked(parcel) * PRICE[s]
        elif role == LOCK:
            self.pending[link] = (parcel, s, n)
        else:
            self.put(dst, s, parcel)

    def release(self, link, s, n):
        """Turn a locked parcel into n units of asset s, keeping the marked share."""
        if link not in self.pending:
            return [(n, False)]
        parcel, s_in, n_in = self.pending.pop(link)
        out, seen, done = [], 0, 0
        for amount, m in parcel:
            seen += amount
            upto = seen * n // n_in
            out.append((upto - done, m))
            done = upto
        self.out.lost += marked(parcel) * PRICE[s_in] - marked(out) * PRICE[s]
        return out

    def finish(self):
        r = self.out
        if self.queue:
            r.held = sum(n * PRICE[k % NASSETS] for k, lots in self.lots.items() for n, m in lots if m)
        else:
            r.held = sum(n * PRICE[k % NASSETS] for k, n in self.mark.items())
        r.held += sum(n * PRICE[k % NASSETS] for k, n in self.sink.items())
        r.pending = sum(marked(p) * PRICE[s] for p, s, _ in self.pending.values())
        return r


def run(rule, genesis, txs, terminal=()):
    e = Engine(rule, genesis, terminal)
    for tx in txs:
        e.apply(tx)
    return e.finish()
