"""Hand-checked cases for the rules, views and graph methods, and conservation
checks on generated ledgers.  Run with:  python3 -m unittest discover tests
"""
import unittest

from chaintrace import methods, rules, views
from chaintrace.evaluate import Judge
from chaintrace.model import (NATIVE_A as N, NATIVE_B, PRICE, STABLE_A as S, STABLE_B,
                              THEFT, Ledger, Tx)
from chaintrace.synth import SCENARIOS, Config, generate


def simple(send, fee=0):
    """V's 10 units are taken into T, which already holds 5; T pays X."""
    lg = Ledger()
    v, t, x = lg.account(balances=[(N, 10)]), lg.account(balances=[(N, 5)]), lg.account()
    lg.txs = [Tx(1, [(v, t, N, 10, THEFT, None)], payer=v),
              Tx(2, [(t, x, N, send)], payer=t, fee=fee)]
    lg.check()
    return lg, t, x


def got(rule, lg, account, asset=N):
    r = rules.run(rule, lg.genesis, lg.txs)
    return r.inflow.get(account, 0) // PRICE[asset], r


class Rules(unittest.TestCase):
    def test_large_payment(self):
        lg, t, x = simple(8)
        want = {"poison": 8, "proportional": 5, "fifo": 3, "lifo": 8, "largest": 8}
        for rule, n in want.items():
            self.assertEqual(got(rule, lg, x)[0], n, rule)

    def test_small_payment(self):
        lg, t, x = simple(4)
        want = {"poison": 4, "proportional": 2, "fifo": 0, "lifo": 4, "largest": 0}
        for rule, n in want.items():
            self.assertEqual(got(rule, lg, x)[0], n, rule)

    def test_fee_is_an_output(self):
        lg, t, x = simple(8, fee=1)
        want = {"proportional": (5, 0), "fifo": (4, 0), "lifo": (8, 1), "largest": (8, 0)}
        for rule, (n, fee) in want.items():
            n_got, r = got(rule, lg, x)
            self.assertEqual((n_got, r.fees // PRICE[N]), (n, fee), rule)
            self.assertEqual(r.stolen, r.held + r.fees + r.pending + r.lost, rule)

    def test_internal_transfers_in_one_transaction(self):
        lg = Ledger()
        v, t = lg.account(balances=[(N, 10)]), lg.account(balances=[(N, 10)])
        c, x, y = lg.account("contract"), lg.account(), lg.account()
        lg.txs = [Tx(1, [(v, t, N, 10, THEFT, None)], payer=v),
                  Tx(2, [(t, c, N, 16), (c, x, N, 12), (c, y, N, 4)], "disperse", payer=t)]
        lg.check()
        # T holds 20, half marked; 16 go to the contract, which pays 12 then 4.
        # Units keep their stacking order when they move, so under LIFO the
        # marked ones are still on top inside the contract.
        for rule, (nx, ny) in {"proportional": (6, 2), "fifo": (2, 4), "lifo": (10, 0),
                               "largest": (10, 0), "poison": (12, 4)}.items():
            self.assertEqual((got(rule, lg, x)[0], got(rule, lg, y)[0]), (nx, ny), rule)
        es = methods.edges(views.raw(lg))
        self.assertEqual([(e.u, e.v, e.amount) for e in es[1:]], [(t, x, 12), (t, y, 4)])

    def test_swap_follows_the_new_asset(self):
        lg = Ledger()
        v = lg.account(balances=[(N, 10 ** 9)])
        t, x = lg.account(), lg.account()
        pool = lg.account("pool", [(S, 10 ** 6)])
        lg.txs = [Tx(1, [(v, t, N, 10 ** 9, THEFT, None)], payer=v),
                  Tx(2, [(t, pool, N, 10 ** 9), (pool, t, S, 1)], "swap", payer=t),
                  Tx(3, [(t, x, S, 1)], payer=t)]
        lg.check()
        view = views.resolved(lg)
        for rule in rules.RULES:
            r = rules.run(rule, lg.genesis, view.txs, view.terminal)
            self.assertEqual(r.inflow.get(x, 0), 1 * PRICE[S], rule)
            if rule != "poison":
                self.assertEqual(r.lost, 10 ** 9 * PRICE[N] - PRICE[S], rule)
        raw = rules.run("fifo", lg.genesis, lg.txs)
        self.assertEqual(raw.inflow.get(x, 0), 0)          # the mark stayed with the pool


def bridged(ref):
    lg = Ledger()
    v = lg.account(balances=[(S, 10 ** 6)])
    t, b = lg.account(), lg.account()
    lock, rel = lg.account("bridge"), lg.account("bridge", [(STABLE_B, 10 ** 7)])
    lg.txs = [Tx(1, [(v, t, S, 10 ** 6, THEFT, None)], payer=v),
              Tx(2, [(t, lock, S, 10 ** 6)], "bridge_out", ref=ref),
              Tx(9, [(rel, b, STABLE_B, 998000)], "bridge_in", chain=1, ref=ref)]
    lg.check()
    return lg, b


class Views(unittest.TestCase):
    def test_bridge(self):
        for ref, use_ids in (("id1", True), (None, True), (None, False)):
            lg, b = bridged(ref)
            self.assertEqual(len(views.match_bridges(lg, use_ids=use_ids)), 1)
            view = views.resolved(lg, bridges="id" if use_ids else "soft")
            r = rules.run("proportional", lg.genesis, view.txs, view.terminal)
            self.assertEqual(r.inflow.get(b), 998000 * PRICE[STABLE_B])
            self.assertEqual(r.lost, 2000 * PRICE[S])

    def test_bridge_tolerance(self):
        lg, _ = bridged(None)
        self.assertEqual(views.match_bridges(lg, use_ids=False, tolerance=0.001), [])
        self.assertEqual(views.match_bridges(lg, use_ids=False, window=5), [])

    def test_mixer_habits(self):
        lg = Ledger()
        a, b, c, d = (lg.account(balances=[(N, 100)]) for _ in range(4))
        new = lg.account()
        mixer = lg.account("mixer")
        dep = lambda t, who: Tx(t, [(who, mixer, N, 10)], "mix_dep")
        wd = lambda t, to: Tx(t, [(mixer, to, N, 9)], "mix_wd", ref=10)
        lg.txs = [dep(1, a), dep(2, b), dep(3, b), dep(4, b), Tx(5, [(c, d, N, 1)]), dep(6, c),
                  wd(7, a), wd(8, d), wd(9, new), wd(10, new), wd(11, new)]
        lg.check()
        links = {(x[1], w[1], why) for x, w, why in views.match_mixer(lg)}
        self.assertEqual(links, {(a, a, "reuse"), (c, d, "contact"), (b, new, "count")})
        self.assertEqual(len(views.match_mixer(lg)), 5)


def transfers(*moves, accounts=6):
    lg = Ledger()
    for _ in range(accounts):
        lg.account(balances=[(N, 1000)])
    lg.txs = [Tx(i, [(u, v, N, n)]) for i, (u, v, n) in enumerate(moves)]
    return methods.edges(views.View(lg.txs, frozenset(), frozenset()))


class Graph(unittest.TestCase):
    def test_reach_respects_time(self):
        es = transfers((1, 2, 5), (0, 1, 10), (1, 3, 4))
        self.assertEqual(set(methods.reach(es, 0, -1, frozenset())), {0, 1, 3})

    def test_ttr_follows_money_forward(self):
        es = transfers((1, 4, 10), (0, 1, 10), (1, 2, 8), (1, 3, 2))
        start = {(0, -1, N): 1.0}
        p = methods.ttr(es, start, eps=1e-6, beta=1.0)
        self.assertGreater(p[2], p[3])                  # larger payment, larger rank
        self.assertEqual(p.get(4, 0), 0)                # paid before the money arrived
        self.assertLessEqual(sum(p.values()), 1 + 1e-9)

    def test_max_flow_by_hand(self):
        # 0 receives 10, sends 7 to 1 and 3 to 2; 2 pays 1; 1 pays 3 twice
        es = transfers((0, 1, 7), (1, 3, 5), (0, 2, 3), (2, 1, 3), (1, 3, 6))
        net = methods.TemporalFlow(es, 0, -1, frozenset(), 10 * PRICE[N])
        self.assertEqual(net.into(3), 10 * PRICE[N])    # 5 early, then 2 + 3
        self.assertEqual(net.into(2), 3 * PRICE[N])
        self.assertEqual(net.into(4), 0)

    def test_max_flow_cannot_spend_before_receipt(self):
        es = transfers((1, 2, 9), (0, 1, 9))
        net = methods.TemporalFlow(es, 0, -1, frozenset(), 9 * PRICE[N])
        self.assertEqual(net.into(2), 0)

    def test_flowscope_finds_the_planted_block(self):
        moves = [(a, m, 100) for a in (0, 1) for m in (2, 3, 4)]
        moves += [(m, c, 100) for m in (2, 3, 4) for c in (5, 6)]
        moves += [(7, 8, 3), (8, 9, 1), (9, 10, 2), (10, 11, 2)]
        a, m, c = methods.flowscope(transfers(*moves, accounts=12), frozenset())
        self.assertEqual((a, m, c), ({0, 1}, {2, 3, 4}, {5, 6}))


class Generated(unittest.TestCase):
    def test_ledgers_are_valid_and_marks_are_conserved(self):
        cfg = Config(users=60, background=600, horizon=2000)
        for scenario in SCENARIOS:
            lg, truth = generate(3, scenario, cfg)
            lg.check()                                  # no overdraft anywhere
            self.assertGreater(len(truth.accounts), 0)
            self.assertLessEqual(sum(truth.cash.values()), truth.value * 1.001)
            for name in (None, "full"):
                view = views.raw(lg) if name is None else views.resolved(lg)
                for rule in ("proportional", "fifo", "lifo", "largest"):
                    r = rules.run(rule, lg.genesis, view.txs, view.terminal)
                    self.assertEqual(r.stolen, r.held + r.fees + r.pending + r.lost,
                                     (scenario, rule, name))

    def test_no_value_figures_without_a_cash_out(self):
        judge = Judge.__new__(Judge)          # no stolen money ever reached a service
        judge.truth, judge.deposits, judge.cash, judge.cash_total = set(), {1}, {}, 0
        self.assertEqual(judge.counts({1}, {1: 5}), [0, 1, 0, 0, 1, 0, None, None])

    def test_same_seed_same_ledger(self):
        cfg = Config(users=40, background=300, horizon=1000)
        a, b = generate(5, "combo", cfg)[0], generate(5, "combo", cfg)[0]
        self.assertEqual([t.ops for t in a.txs], [t.ops for t in b.txs])


if __name__ == "__main__":
    unittest.main()
