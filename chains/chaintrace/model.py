"""Ledger model shared by every method.

A ledger is a list of transactions in time order.  Each transaction has a fee,
paid in the native asset of its chain, and a list of transfers (the external
transfer and any internal ones made by a contract in the same transaction).
All amounts are integers in the smallest unit of the asset.
"""

# Assets of the two synthetic chains, A and B.
NATIVE_A, STABLE_A, NATIVE_B, STABLE_B = range(4)
NASSETS = 4
NATIVE = (NATIVE_A, NATIVE_B)

COIN = 10 ** 18     # smallest units in one native coin
DOLLAR = 10 ** 6    # smallest units in one stable token

# Value of one smallest unit, in units of 1e-15 dollars.  Prices are fixed, so
# that "how much value" is an exact integer across assets.
PRICE = (2, 10 ** 9, 1, 10 ** 9)

# Roles of a transfer in a resolved view (see views.py).
PLAIN, LOCK, RELEASE, THEFT = range(4)


def value(asset, amount):
    return amount * PRICE[asset]


class Tx:
    """t: time; chain: 0 or 1; payer: account that pays the fee (or None);
    ops: list of (src, dst, asset, amount, role, link);
    kind: what an observer can read from the called contract;
    ref: transfer id printed by a bridge that publishes one, else None."""
    __slots__ = ("t", "chain", "payer", "fee", "ops", "kind", "ref")

    def __init__(self, t, ops, kind="transfer", chain=0, payer=None, fee=0, ref=None):
        self.t, self.chain, self.payer, self.fee = t, chain, payer, fee
        self.ops = [op if len(op) == 6 else (op[0], op[1], op[2], op[3], PLAIN, None) for op in ops]
        self.kind, self.ref = kind, ref


class Ledger:
    """kinds[a] is the type of account a; genesis maps (account, asset) to its
    opening balance; theft is the time of the marked transaction."""

    def __init__(self, kinds=None, genesis=None, txs=None):
        self.kinds = kinds if kinds is not None else []
        self.genesis = genesis if genesis is not None else {}
        self.txs = txs if txs is not None else []

    def account(self, kind="user", balances=()):
        a = len(self.kinds)
        self.kinds.append(kind)
        for asset, amount in balances:
            self.genesis[(a, asset)] = amount
        return a

    def theft_index(self):
        for i, tx in enumerate(self.txs):
            if any(op[4] == THEFT for op in tx.ops):
                return i
        raise ValueError("no marked transaction")

    def stolen(self):
        """(receiving account, asset, amount) of the marked transfers."""
        return [(op[1], op[2], op[3]) for op in self.txs[self.theft_index()].ops if op[4] == THEFT]

    def check(self):
        """Replay the balances; raise if any account would go negative."""
        bal = dict(self.genesis)
        for tx in self.txs:
            moves = []
            if tx.fee:
                moves.append((tx.payer, None, NATIVE[tx.chain], tx.fee))
            moves += [op[:4] for op in tx.ops]
            for src, dst, asset, amount in moves:
                if amount < 0 or bal.get((src, asset), 0) < amount:
                    raise ValueError(f"overdraft at t={tx.t}: account {src} asset {asset} amount {amount}")
                bal[(src, asset)] -= amount
                if dst is not None:
                    bal[(dst, asset)] = bal.get((dst, asset), 0) + amount
        return bal
