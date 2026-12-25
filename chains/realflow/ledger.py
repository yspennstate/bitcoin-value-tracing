"""Turn a list of transfers into netted legs, one per (transaction, asset, account).

A transfer list is five parallel arrays: transaction number (in chain order),
asset number, sender, recipient, amount.  Accounts are integers.  Netting inside
a transaction removes routers and other pass-through contracts, so that one
transaction is at most one step for the value it moves.
"""
import numpy as np

DUST = 1e-9


class Legs:
    """Netted legs sorted by (transaction, asset, account), with what each
    account held just before each leg."""

    def __init__(self, tx, asset, src, dst, amount, n_accounts, n_assets):
        self.n_assets = n_assets
        self.n_accounts = n_accounts
        key_src = src.astype(np.int64) * n_assets + asset
        key_dst = dst.astype(np.int64) * n_assets + asset
        key = np.concatenate([key_src, key_dst])
        t = np.concatenate([tx, tx]).astype(np.int64)
        d = np.concatenate([-amount, amount]).astype(np.float64)
        order = np.lexsort((key, t))
        key, t, d = key[order], t[order], d[order]
        first = np.flatnonzero(np.r_[True, (t[1:] != t[:-1]) | (key[1:] != key[:-1])])
        d = np.add.reduceat(d, first)
        key, t = key[first], t[first]
        keep = np.abs(d) > DUST
        key, t, d = key[keep], t[keep], d[keep]
        # the arrays above are sorted by (tx, key); asset order inside a tx is restored here
        order = np.lexsort((key, key % n_assets, t))
        self.key, self.tx, self.delta = key[order], t[order], d[order]
        self._balances()

    def _balances(self):
        order = np.lexsort((self.tx, self.key))          # per holding, in time
        key, d = self.key[order], self.delta[order]
        start = np.flatnonzero(np.r_[True, key[1:] != key[:-1]])
        size = np.diff(np.r_[start, len(key)])
        total = np.cumsum(d)
        base = np.repeat(np.r_[0.0, total][start], size)
        after = total - base                             # change since the window opened
        low = np.minimum(np.minimum.reduceat(after, start), 0.0)
        out = np.add.reduceat(np.where(d < 0, -d, 0.0), start)
        # index of the next debit of the same holding, or -1
        debit = np.where(d < 0, np.arange(len(d)), len(d))
        following = np.r_[np.minimum.accumulate(debit[::-1])[::-1][1:], len(d)]
        end = np.repeat(start + size, size)
        nxt = np.where(following < end, following, -1)
        n = len(d)
        self.before_min = np.empty(n)
        self.before_cushion = np.empty(n)
        opening = np.repeat(-low, size)
        self.before_min[order] = np.maximum(opening + after - d, 0.0)
        self.before_cushion[order] = np.maximum(opening + np.repeat(out, size) + after - d, 0.0)
        self.next_debit = np.full(n, -1, dtype=np.int64)
        self.next_debit[order] = np.where(nxt >= 0, order[np.maximum(nxt, 0)], -1)

    def bounds(self, n_tx):
        """Start of each transaction's legs: legs of t are bounds[t]:bounds[t+1]."""
        return np.searchsorted(self.tx, np.arange(n_tx + 1))


def hubs(src, dst, n_accounts, limit):
    """Accounts that dealt with at least `limit` different counterparties."""
    a = np.concatenate([src, dst]).astype(np.int64)
    b = np.concatenate([dst, src]).astype(np.int64)
    pair = np.unique(a * n_accounts + b)
    degree = np.bincount(pair // n_accounts, minlength=n_accounts)
    return degree >= limit
