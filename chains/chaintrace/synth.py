"""Synthetic two-chain ledgers with a theft and a known laundering path.

Ordinary users trade, deposit to exchanges, swap, bridge and use a mixer while
a thief moves stolen funds in one of six ways.  The generator keeps the
thief's own bookkeeping (how much of each transfer is stolen money), which is
the ground truth; no method is allowed to read it.
"""
import heapq
import random
from dataclasses import dataclass, field

from .model import (COIN, DOLLAR, NATIVE, NATIVE_A, NATIVE_B, PRICE, STABLE_A,
                    STABLE_B, THEFT, Ledger, Tx)

SCENARIOS = ("peel", "fan", "swap", "bridge", "mix", "combo")
GAS = COIN // 20          # native coins a thief wallet keeps back for fees


@dataclass
class Config:
    users: int = 300
    background: int = 6000      # ordinary actions over the whole run
    horizon: int = 6000         # clock ticks
    commingle: float = 0.35     # chance that a thief wallet also holds clean money
    together: float = 0.3       # chance that such a wallet sends everything at once
    careless: float = 0.35      # chance of a traceable mixer habit
    ids: float = 0.5            # share of bridge transfers with a public id
    dust: float = 0.3           # chance of a decoy payment after a hop
    spend: float = 0.5          # chance that clean money in a mixed wallet is spent


@dataclass
class Truth:
    source: int = -1
    accounts: set = field(default_factory=set)     # thief wallets that handled stolen funds
    neutral: set = field(default_factory=set)      # victim and the thief's clean wallets
    cash: dict = field(default_factory=dict)       # deposit address -> stolen value
    bridge: set = field(default_factory=set)       # (deposit tx, release tx)
    mixer: set = field(default_factory=set)        # (deposit tx, withdrawal tx)
    value: int = 0
    scenario: str = ""


@dataclass
class Holding:
    account: int
    asset: int
    amount: int                  # stolen units held by the thief's account
    mixed: bool = False          # the account also holds clean money


def chain_of(asset):
    return 0 if asset in (NATIVE_A, STABLE_A) else 1


class World:
    def __init__(self, seed, scenario, cfg):
        self.rng = random.Random(f"{scenario}-{seed}")
        self.cfg = cfg
        self.lg = Ledger()
        self.bal = {}
        self.queue, self.seq, self.t = [], 0, 0
        self.truth = Truth(scenario=scenario)
        self.hot_of = {}
        big = [(NATIVE_A, 10 ** 8 * COIN), (NATIVE_B, 10 ** 8 * COIN),
               (STABLE_A, 10 ** 11 * DOLLAR), (STABLE_B, 10 ** 11 * DOLLAR)]
        self.pool = [self.account("pool", big), self.account("pool", big)]
        self.bridge = [self.account("bridge", big), self.account("bridge", big)]
        self.mixer = self.account("mixer", big)
        self.relayer = self.account("relayer", big)
        self.splitter = self.account("contract")
        self.hot = [self.account("hot", big) for _ in range(4)]
        self.users = [self.new_user() for _ in range(cfg.users)]
        self.dep_of = {}

    # -- plumbing ----------------------------------------------------------
    def account(self, kind="user", balances=()):
        a = self.lg.account(kind, balances)
        for s, n in balances:
            self.bal[(a, s)] = n
        return a

    def new_user(self):
        r = self.rng
        return self.account("user", [
            (NATIVE_A, int(r.lognormvariate(3, 1.4) * COIN)),
            (NATIVE_B, int(r.lognormvariate(3, 1.4) * COIN)),
            (STABLE_A, int(r.lognormvariate(10, 1.6) * DOLLAR)),
            (STABLE_B, int(r.lognormvariate(10, 1.6) * DOLLAR))])

    def has(self, a, s):
        return self.bal.get((a, s), 0)

    def gas(self):
        return self.rng.randrange(2, 20) * COIN // 10000

    def send(self, ops, payer, chain=0, kind="transfer", fee=None, ref=None):
        """Apply one transaction; return its index, or None if it cannot pay."""
        fee = self.gas() if fee is None else fee
        need = {(payer, NATIVE[chain]): fee}
        for src, _, s, n, *_ in ops:
            if src == self.splitter:
                continue
            need[(src, s)] = need.get((src, s), 0) + n
        if any(self.has(*k) < n for k, n in need.items()) or any(op[3] <= 0 for op in ops):
            return None
        self.bal[(payer, NATIVE[chain])] -= fee
        for src, dst, s, n, *_ in ops:
            self.bal[(src, s)] = self.has(src, s) - n
            self.bal[(dst, s)] = self.has(dst, s) + n
        self.lg.txs.append(Tx(self.t, ops, kind, chain, payer, fee, ref))
        return len(self.lg.txs) - 1

    def at(self, t, fn, *args):
        self.seq += 1
        heapq.heappush(self.queue, (max(t, self.t), self.seq, fn, args))

    def later(self, lo, hi, fn, *args):
        self.at(self.t + self.rng.randint(lo, hi), fn, *args)

    def run(self):
        while self.queue:
            self.t, _, fn, args = heapq.heappop(self.queue)
            fn(*args)

    # -- services, used by everyone ----------------------------------------
    def deposit_address(self, exchange):
        a = self.account("user")
        self.hot_of[a] = self.hot[exchange]
        return a

    def sweep(self, dep, s):
        hot = self.hot_of[dep]
        n = self.has(dep, s)
        if n:
            self.send([(dep, hot, s, n)], payer=hot, chain=chain_of(s), kind="sweep")

    def swap(self, a, s, n, chain):
        out_s = {NATIVE_A: STABLE_A, STABLE_A: NATIVE_A, NATIVE_B: STABLE_B, STABLE_B: NATIVE_B}[s]
        keep = 10000 - self.rng.randint(30, 80)                 # pool fee and slippage, basis points
        out = n * PRICE[s] * keep // (10000 * PRICE[out_s])
        i = self.send([(a, self.pool[chain], s, n), (self.pool[chain], a, out_s, out)],
                      payer=a, chain=chain, kind="swap")
        return None if i is None else (out_s, out)

    def bridge_send(self, a, s, n, to, done=None):
        """Lock stable tokens on one chain, release them on the other later."""
        chain = chain_of(s)
        ref = f"x{len(self.lg.txs)}-{self.rng.getrandbits(32):08x}" if self.rng.random() < self.cfg.ids else None
        i = self.send([(a, self.bridge[chain], s, n)], payer=a, chain=chain, kind="bridge_out", ref=ref)
        if i is None:
            return False
        other = STABLE_B if s == STABLE_A else STABLE_A
        got = n - n * self.rng.randint(5, 30) // 10000

        def release():
            j = self.send([(self.bridge[1 - chain], to, other, got)], payer=self.relayer,
                          chain=1 - chain, kind="bridge_in", ref=ref)
            self.truth.bridge.add((i, j))
            if done:
                done(other, got, j)

        delay = self.rng.randint(1, 30) if self.rng.random() > 0.05 else self.rng.randint(41, 90)
        self.at(self.t + delay, release)
        return True

    def notes(self, s):
        return (10 * COIN, COIN) if s == NATIVE_A else (10000 * DOLLAR, 1000 * DOLLAR)

    def mix_in(self, a, s, note):
        return self.send([(a, self.mixer, s, note)], payer=a, kind="mix_dep")

    def mix_out(self, dep, to, s, note):
        cut = note * self.rng.randint(10, 40) // 10000
        j = self.send([(self.mixer, to, s, note - cut), (self.mixer, self.relayer, s, cut)],
                      payer=self.relayer, kind="mix_wd", ref=note)
        self.truth.mixer.add((dep, j))
        return note - cut

    # -- ordinary activity ---------------------------------------------------
    def share(self, a, s, lo=0.02, hi=0.6):
        return int(self.has(a, s) * self.rng.uniform(lo, hi))

    def background(self):
        r = self.rng
        kinds = ("pay", "fresh", "deposit", "withdraw", "swap", "bridge", "mix", "disperse")
        k = r.choices(kinds, (40, 8, 14, 12, 12, 5, 3, 3))[0]
        u = r.choice(self.users)
        chain = 0 if r.random() < 0.7 else 1
        s = NATIVE[chain] if r.random() < 0.5 else (STABLE_A, STABLE_B)[chain]
        if k == "pay":
            self.send([(u, r.choice(self.users), s, self.share(u, s))], payer=u, chain=chain)
        elif k == "fresh":
            self.own_chain(u, s, self.share(u, s, 0.3, 0.9), r.randint(1, 4))
        elif k == "deposit":
            if (u, chain) not in self.dep_of:
                self.dep_of[(u, chain)] = self.deposit_address(r.randrange(len(self.hot)))
            d = self.dep_of[(u, chain)]
            if self.send([(u, d, s, self.share(u, s))], payer=u, chain=chain) is not None:
                self.later(2, 80, self.sweep, d, s)
        elif k == "withdraw":
            h = r.choice(self.hot)
            scale = COIN if s in NATIVE else 1000 * DOLLAR
            self.send([(h, u, s, int(r.lognormvariate(2, 1.5) * scale))], payer=h, chain=chain, kind="withdraw")
        elif k == "swap":
            n = self.share(u, s)
            if n:
                self.swap(u, s, n, chain)
        elif k == "bridge":
            s = (STABLE_A, STABLE_B)[chain]
            to = u if r.random() < 0.7 else r.choice(self.users)
            self.bridge_send(u, s, self.share(u, s), to)
        elif k == "mix":
            self.innocent_mix(u)
        else:
            self.disperse(u, s, self.share(u, s), r.sample(self.users, r.randint(3, 8)), chain)

    def own_chain(self, a, s, n, hops):
        """A user moving money between their own new addresses."""
        chain = chain_of(s)
        b = self.account("user")
        if s not in NATIVE:
            self.send([(a, b, NATIVE[chain], COIN // 50)], payer=a, chain=chain)
        else:
            n -= COIN // 50
        if n <= 0 or self.send([(a, b, s, n)], payer=a, chain=chain) is None:
            return
        if hops > 1:
            self.later(5, 200, self.own_chain, b, s, int(n * self.rng.uniform(0.6, 0.99)), hops - 1)
        else:
            self.users.append(b)

    def innocent_mix(self, u):
        r = self.rng
        s = NATIVE_A if r.random() < 0.7 else STABLE_A
        note = self.notes(s)[0 if r.random() < 0.5 else 1]
        count = r.choice((1, 1, 1, 2, 3, 4))
        deps = [d for d in (self.mix_in(u, s, note) for _ in range(count)) if d is not None]
        if not deps:
            return
        careless = r.random() < self.cfg.careless
        to = u if careless and r.random() < 0.4 else self.account("user")
        if careless and to != u and r.random() < 0.5:
            self.send([(u, to, NATIVE_A, COIN // 100)], payer=u)       # earlier direct contact
        for d in deps:
            self.later(50, 900, self.mix_out, d, to if careless else self.account("user"), s, note)

    def disperse(self, a, s, total, targets, chain):
        """One transaction to a splitter contract that forwards to many."""
        part = total // len(targets)
        if part <= 0:
            return None
        ops = [(a, self.splitter, s, part * len(targets))]
        ops += [(self.splitter, b, s, part) for b in targets]
        return self.send(ops, payer=a, chain=chain, kind="disperse")


class Thief:
    """Moves a holding through a plan; a plan is a list of step names."""

    def __init__(self, world):
        self.w = world
        self.rng = world.rng
        self.truth = world.truth
        rich = [(NATIVE_A, 10 ** 5 * COIN), (NATIVE_B, 10 ** 5 * COIN),
                (STABLE_A, 10 ** 8 * DOLLAR), (STABLE_B, 10 ** 8 * DOLLAR)]
        self.purse = world.account("user", rich)         # gas and clean money, never stolen funds
        self.truth.neutral.add(self.purse)

    def pause(self, fn, *args):
        self.w.later(5, 120, fn, *args)

    def fund_gas(self, a, chain, n=1):
        self.w.send([(self.purse, a, NATIVE[chain], n * 2 * GAS)], payer=self.purse, chain=chain)

    def wallet(self, s, expected):
        """A new wallet for about `expected` stolen units of asset s."""
        w, r = self.w, self.rng
        a = w.account("user")
        mixed = None
        if r.random() < w.cfg.commingle:
            mixed = "before" if r.random() < 0.5 else "after"
            if mixed == "before":
                self.clean(a, s, int(expected * r.uniform(0.2, 2.0)))
        return a, mixed

    def clean(self, a, s, n):
        if n > 0:
            self.w.send([(self.purse, a, s, n)], payer=self.purse, chain=chain_of(s))

    def arrive(self, a, mixed, s, n):
        self.truth.accounts.add(a)
        if mixed == "after":
            self.clean(a, s, int(n * self.rng.uniform(0.2, 2.0)))
        if mixed and self.rng.random() < self.w.cfg.spend:
            self.w.later(1, 90, self.purchase, a, s, n)
        if self.rng.random() < self.w.cfg.dust:
            self.w.later(1, 40, self.decoy, a, s, n)
        return Holding(a, s, n, mixed is not None)

    def purchase(self, a, s, n):
        """The thief pays an ordinary user with the clean money of a wallet."""
        chain = chain_of(s)
        pay = int(n * self.rng.uniform(0.05, 0.19))       # less than the clean part
        keep = GAS if s in NATIVE else 0
        if pay <= 0 or self.w.has(a, s) < pay + keep:
            return
        if s not in NATIVE and self.w.has(a, NATIVE[chain]) < GAS:
            self.fund_gas(a, chain)
        self.w.send([(a, self.rng.choice(self.w.users), s, pay)], payer=a, chain=chain)

    def decoy(self, a, s, n):
        tiny = n // self.rng.randint(2000, 20000)
        if tiny and self.w.has(a, s) > tiny * 50:
            self.w.send([(a, self.rng.choice(self.w.users), s, tiny)], payer=a, chain=chain_of(s))

    def ready(self, h):
        """Make sure the wallet can pay gas, and return what it should send."""
        w, chain = self.w, chain_of(h.asset)
        native = NATIVE[chain]
        if h.asset == native:            # fees come out of the stolen coins
            h.amount = min(h.amount, w.has(h.account, native) - GAS)
        else:
            if w.has(h.account, native) < GAS:
                self.fund_gas(h.account, chain)
            h.amount = min(h.amount, w.has(h.account, h.asset))
        return h.amount

    def move(self, h, n, to, everything=False):
        """Send n stolen units (or the whole balance) from h's wallet to `to`."""
        w, chain = self.w, chain_of(h.asset)
        send = n
        if everything:
            send = w.has(h.account, h.asset) - (GAS if h.asset == NATIVE[chain] else 0)
        if send <= 0 or n <= 0:
            return False
        return w.send([(h.account, to, h.asset, send)], payer=h.account, chain=chain) is not None

    def all_at_once(self, h):
        return h.mixed and self.rng.random() < self.w.cfg.together

    # -- steps: each takes a holding and the rest of the plan ----------------
    def go(self, h, plan):
        if h.amount <= 0:
            return
        step = plan[0] if plan else "cash"
        getattr(self, "do_" + step)(h, plan[1:])

    def do_hop(self, h, plan):
        n = self.ready(h)
        a, mixed = self.wallet(h.asset, n)
        if self.move(h, n, a, self.all_at_once(h)):
            self.pause(self.go, self.arrive(a, mixed, h.asset, n), plan)

    def do_peel(self, h, plan, left=None):
        left = self.rng.randint(5, 14) if left is None else left
        n = self.ready(h)
        if left == 0 or n <= 0:
            return self.go(h, plan)
        part = int(n * self.rng.uniform(0.05, 0.18))
        self.cash_out(Holding(h.account, h.asset, part, h.mixed), part)
        h.amount -= part
        n = self.ready(h)
        if n <= 0:
            return
        a, mixed = self.wallet(h.asset, n)
        if self.move(h, n, a, self.all_at_once(h)):
            self.pause(self.do_peel, self.arrive(a, mixed, h.asset, n), plan, left - 1)

    def do_fan(self, h, plan):
        w, r = self.w, self.rng
        n = self.ready(h) - (GAS if h.asset in NATIVE else 0)
        k = r.randint(4, 10)
        if n <= 0:
            return
        cuts = sorted(r.uniform(0, 1) for _ in range(k - 1))
        parts = [int(n * (b - a)) for a, b in zip([0] + cuts, cuts + [1])]
        parts = [p for p in parts if p > n // 100]
        wallets = [self.wallet(h.asset, p) for p in parts]
        sent = []
        if r.random() < 0.3 and parts:
            part = sum(parts) // len(parts)
            if w.disperse(h.account, h.asset, part * len(parts), [a for a, _ in wallets], chain_of(h.asset)) is not None:
                sent = [(a, m, part) for a, m in wallets]
        else:
            for (a, m), p in zip(wallets, parts):
                if self.move(h, p, a):
                    sent.append((a, m, p))
        gather = r.random() < 0.6
        sinks = [self.wallet(h.asset, n) for _ in range(r.randint(1, 2))] if gather else []
        for a, m, p in sent:
            part = self.arrive(a, m, h.asset, p)
            if gather:
                self.w.later(10, 200, self.collect, part, r.choice(sinks), plan)
            else:
                self.w.later(10, 200, self.go, part, plan)

    def collect(self, h, sink, plan):
        a, mixed = sink
        n = self.ready(h)
        if self.move(h, n, a, self.all_at_once(h)):
            self.pause(self.go, self.arrive(a, mixed, h.asset, n), plan)

    def do_swap(self, h, plan):
        n = self.ready(h)
        if n <= 0:
            return
        got = self.w.swap(h.account, h.asset, n, chain_of(h.asset))
        if got:
            self.pause(self.go, Holding(h.account, got[0], got[1], h.mixed), plan)

    def do_bridge(self, h, plan):
        if h.asset in NATIVE:
            return self.do_swap(h, ["bridge"] + list(plan))
        n = self.ready(h)
        pieces = self.rng.randint(1, 3)
        other = STABLE_B if h.asset == STABLE_A else STABLE_A
        for _ in range(pieces):
            part = n // pieces
            a, mixed = self.wallet(other, part)

            def done(s, got, _tx, a=a, mixed=mixed):
                self.pause(self.go, self.arrive(a, mixed, s, got), plan)

            self.w.later(0, 60, self.w.bridge_send, h.account, h.asset, part, a, done)

    def do_mix(self, h, plan):
        w, r = self.w, self.rng
        if h.asset not in (NATIVE_A, STABLE_A):
            return self.go(h, ["hop"] + list(plan))
        n = self.ready(h)
        note = w.notes(h.asset)[0]
        count = min(n // note, 40)
        if count < 1:
            return self.go(h, plan)
        deps = [d for d in (w.mix_in(h.account, h.asset, note) for _ in range(count)) if d is not None]
        if not deps:
            return
        habit = None
        if r.random() < w.cfg.careless:
            habit = r.choice(("reuse", "contact", "count"))
        if habit == "reuse":
            targets = [(h.account, "after" if h.mixed else None)] * len(deps)
        elif habit == "count":
            targets = [self.wallet(h.asset, note * len(deps))] * len(deps)
        elif habit == "contact":
            one = w.account("user")
            w.send([(h.account, one, NATIVE_A, COIN // 1000)], payer=h.account)
            targets = [(one, None)] * len(deps)
        else:
            pool = [self.wallet(h.asset, note * 2) for _ in range(max(1, len(deps) // 2))]
            targets = [r.choice(pool) for _ in deps]
        start = w.t + r.randint(100, 600)
        got = {}
        for d, (a, mixed) in zip(deps, targets):
            w.at(start + r.randint(0, 500), self.withdraw, d, a, h.asset, note, got)
        for a, mixed in dict(targets).items():
            w.at(start + 520, self.after_mix, a, mixed, h.asset, got, plan)
        rest = n - count * note
        if rest > n // 50:
            self.pause(self.go, Holding(h.account, h.asset, rest, h.mixed), ["hop", "cash"])

    def withdraw(self, d, a, s, note, got):
        got[a] = got.get(a, 0) + self.w.mix_out(d, a, s, note)
        self.truth.accounts.add(a)

    def after_mix(self, a, mixed, s, got, plan):
        if got.get(a):
            self.go(self.arrive(a, mixed, s, got[a]), plan)

    def cash_out(self, h, n):
        w = self.w
        d = w.deposit_address(self.rng.randrange(len(w.hot)))
        chain = chain_of(h.asset)
        if w.send([(h.account, d, h.asset, n)], payer=h.account, chain=chain) is None:
            return
        self.truth.accounts.add(d)
        self.truth.cash[d] = self.truth.cash.get(d, 0) + n * PRICE[h.asset]
        w.later(2, 80, w.sweep, d, h.asset)

    def do_cash(self, h, plan):
        n = self.ready(h)
        if n > 0:
            w = self.w
            if self.all_at_once(h):
                n_all = w.has(h.account, h.asset) - (GAS if h.asset in NATIVE else 0)
                d = w.deposit_address(self.rng.randrange(len(w.hot)))
                if w.send([(h.account, d, h.asset, n_all)], payer=h.account, chain=chain_of(h.asset)) is not None:
                    self.truth.accounts.add(d)
                    self.truth.cash[d] = n * PRICE[h.asset]
                    w.later(2, 80, w.sweep, d, h.asset)
            else:
                self.cash_out(h, n)


def plan_for(scenario, rng):
    if scenario == "peel":
        return ["hop", "peel", "hop", "cash"]
    if scenario == "fan":
        return ["hop", "fan", "hop", "cash"]
    if scenario == "swap":
        return ["hop", "swap", "hop", "fan", "cash"]
    if scenario == "bridge":
        return ["hop", "bridge", "hop", "hop", "cash"]
    if scenario == "mix":
        return ["hop", "mix", "hop", "cash"]
    steps = ["hop"] + rng.sample(["fan", "swap", "bridge", "mix"], rng.randint(2, 3))
    return steps + ["hop", "cash"]


def generate(seed, scenario, cfg=None):
    """Return (ledger, truth) for one seed and scenario."""
    cfg = cfg or Config()
    w = World(seed, scenario, cfg)
    r = w.rng
    for _ in range(cfg.background):
        w.at(r.randrange(cfg.horizon), w.background)
    thief = Thief(w)
    asset = NATIVE_A if r.random() < 0.6 else STABLE_A
    amount = r.randint(200, 900) * COIN if asset == NATIVE_A else r.randint(400, 1800) * 1000 * DOLLAR
    victim = w.account("user", [(NATIVE_A, 2000 * COIN), (STABLE_A, 4 * 10 ** 6 * DOLLAR)])
    source = w.account("user")
    w.truth.source = source
    w.truth.neutral.add(victim)

    def steal():
        w.send([(victim, source, asset, amount, THEFT, None)], payer=victim)
        w.truth.value = amount * PRICE[asset]
        thief.pause(thief.go, Holding(source, asset, amount), plan_for(scenario, r))

    w.at(cfg.horizon // 6, steal)
    w.run()
    return w.lg, w.truth
