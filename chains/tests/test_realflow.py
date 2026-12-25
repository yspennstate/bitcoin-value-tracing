import random
import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from chaintrace import methods  # noqa: E402
from chaintrace.methods import Edge  # noqa: E402
from realflow import flow, ledger, rank, rpclogs, utxo  # noqa: E402


def build(transfers, senders, n_accounts, n_assets=1):
    """transfers: (tx, asset, src, dst, amount) rows."""
    cols = list(zip(*transfers))
    legs = ledger.Legs(*(np.array(c, dtype=np.int64) for c in cols[:4]), np.array(cols[4], dtype=float),
                       n_accounts, n_assets)
    return legs, np.arange(len(senders), dtype=np.int64) * 100, np.array(senders, dtype=np.int64)


def leg_of(legs, tx, account, asset=0):
    hit = np.flatnonzero((legs.tx == tx) & (legs.key == account * legs.n_assets + asset))
    return int(hit[0])


def holdings(rule, legs, time, sender, seeds, stop=None):
    stop = np.zeros(legs.n_accounts, bool) if stop is None else stop
    trace = flow.Trace(legs, time, sender, stop, rule)
    return trace.run(seeds, 1, track=True)


class Netting(unittest.TestCase):
    def test_a_router_disappears(self):
        legs, _, _ = build([(0, 0, 0, 1, 5.0), (0, 0, 1, 2, 5.0)], [0], 3)
        self.assertEqual(sorted(legs.key.tolist()), [0, 2])
        self.assertEqual(sorted(legs.delta.tolist()), [-5.0, 5.0])

    def test_opening_balance_is_the_smallest_that_never_overdraws(self):
        legs, _, _ = build([(0, 0, 0, 1, 3.0), (1, 0, 2, 0, 2.0), (2, 0, 0, 1, 4.0)], [0, 2, 0], 3)
        rows = [leg_of(legs, t, 0) for t in (0, 1, 2)]
        self.assertEqual(legs.before_min[rows].tolist(), [5.0, 2.0, 4.0])
        self.assertEqual(legs.before_cushion[rows].tolist(), [12.0, 9.0, 11.0])
        self.assertEqual(legs.next_debit[rows[0]], rows[2])
        self.assertEqual(legs.next_debit[rows[2]], -1)


class Rules(unittest.TestCase):
    # account 1 holds 10 of its own, receives a seeded 10, then pays 10 to account 2
    TRANSFERS = [(0, 0, 3, 1, 10.0), (1, 0, 0, 1, 10.0), (2, 0, 1, 2, 10.0), (3, 0, 1, 4, 10.0)]

    def run_rule(self, rule):
        legs, time, sender = build(self.TRANSFERS, [3, 0, 1, 1], 5)
        out = holdings(rule, legs, time, sender, [(leg_of(legs, 1, 1), 0)])
        return out, out["received"]

    def test_proportional_halves(self):
        out, got = self.run_rule("proportional")
        self.assertAlmostEqual(got[0, 2], 0.5)
        self.assertAlmostEqual(got[0, 4], 0.5)
        self.assertLess(flow.check(out, 1), 1e-12)

    def test_first_in_first_out_spends_the_older_money_first(self):
        out, got = self.run_rule("fifo")
        self.assertNotIn((0, 2), got)
        self.assertAlmostEqual(got[0, 4], 1.0)
        self.assertLess(flow.check(out, 1), 1e-12)

    def test_first_in_first_out_keeps_clean_receipts_in_order(self):
        # seed, then clean money in, then two payments: the seed leaves first
        legs, time, sender = build([(0, 0, 0, 1, 4.0), (1, 0, 3, 1, 6.0), (2, 0, 1, 2, 4.0), (3, 0, 1, 4, 6.0)],
                                   [0, 3, 1, 1], 5)
        out = holdings("fifo", legs, time, sender, [(leg_of(legs, 0, 1), 0)])
        self.assertEqual(out["received"], {(0, 2): 1.0})

    def test_depth_and_time(self):
        legs, time, sender = build([(0, 0, 0, 1, 1.0), (1, 0, 1, 2, 1.0), (2, 0, 2, 3, 1.0)], [0, 1, 2], 4)
        for rule in ("proportional", "fifo"):
            out = holdings(rule, legs, time, sender, [(leg_of(legs, 0, 1), 0)])
            self.assertEqual(out["arrived"][0, 1, 0], 1.0)
            self.assertEqual(out["arrived"][0, 2, 0], 1.0)
            self.assertEqual(out["arrived"].sum(), 2.0)
            self.assertEqual(out["unmoved"][0], 0.0)

    def test_hubs_keep_what_they_receive(self):
        legs, time, sender = build([(0, 0, 0, 1, 1.0), (1, 0, 1, 2, 1.0), (2, 0, 2, 3, 1.0)], [0, 1, 2], 4)
        stop = np.array([False, False, True, False])
        out = holdings("proportional", legs, time, sender, [(leg_of(legs, 0, 1), 0)], stop)
        self.assertEqual(out["pooled"][0, 0], 1.0)
        self.assertNotIn((0, 3), out["received"])

    def test_a_swap_moves_the_share_to_the_asset_received(self):
        # account 1 gets ether, swaps it with account 2 for a token, pays the token on
        rows = [(0, 0, 0, 1, 2.0), (1, 0, 1, 2, 2.0), (1, 1, 2, 1, 500.0), (2, 1, 1, 3, 500.0)]
        for rule in ("proportional", "fifo"):
            legs, time, sender = build(rows, [0, 1, 1], 4, 2)
            out = holdings(rule, legs, time, sender, [(leg_of(legs, 0, 1, 0), 0)])
            self.assertAlmostEqual(out["resting"][0, 1], 1.0)
            self.assertAlmostEqual(out["converted"][0], 1.0)
            self.assertEqual(list(out["received"]), [(0, 3)])
            self.assertLess(flow.check(out, 1), 1e-12)

    def test_shares_are_conserved_on_random_ledgers(self):
        rnd = random.Random(7)
        for _ in range(30):
            rows = []
            for t in range(60):
                for _ in range(rnd.randint(1, 3)):
                    a, b = rnd.sample(range(8), 2)
                    rows.append((t, rnd.randrange(3), a, b, rnd.choice([0.5, 1.0, 2.5, 7.0])))
            senders = [next(r[2] for r in rows if r[0] == t) for t in range(60)]
            legs, time, sender = build(rows, senders, 8, 3)
            credits = [int(i) for i in np.flatnonzero((legs.delta > 0) & (legs.tx < 20))]
            stop = np.array([False] * 7 + [True])
            seeds = [(i, 0) for i in rnd.sample(credits, 5) if not stop[legs.key[i] // 3]]
            for rule in ("proportional", "fifo"):
                for opening in ("min", "cushion"):
                    out = flow.Trace(legs, time, sender, stop, rule, opening).run(seeds, 1)
                    self.assertLess(flow.check(out, len(seeds)), 1e-9)


class Rank(unittest.TestCase):
    def test_matches_the_edge_list_version(self):
        rnd = random.Random(3)
        for _ in range(20):
            rows = []
            for t in range(80):
                a, b = rnd.sample(range(12), 2)
                rows.append((t, 0, a, b, float(rnd.randint(1, 9))))
            legs, _, sender = build(rows, [12] * 80, 13)
            src, dst, t, amount, got_amount = rank.edges(legs, sender, np.zeros(13, bool))
            self.assertEqual(len(src), 80)
            out, inn = rank.Side(src, dst, t, amount, 13), rank.Side(dst, src, t, got_amount, 13)
            stop = np.array([False] * 11 + [True])
            es = [Edge(a, b, 0, 0, i, i, v, v) for i, _, a, b, v in rows]
            want = methods.ttr(es, {(rows[0][3], 0, 0): 1.0}, terminal=frozenset([11]))
            got = rank.ttr(out, inn, {(rows[0][3], 0): 1.0}, stop)
            for u in range(12):
                self.assertAlmostEqual(got.get(u, 0.0), want.get(u, 0.0), places=9)

    def test_a_swap_is_an_edge_between_the_senders_holdings(self):
        legs, _, sender = build([(0, 0, 1, 2, 2.0), (0, 1, 2, 1, 500.0)], [1], 3, 2)
        src, dst, _, given, got = rank.edges(legs, sender, np.zeros(3, bool))
        self.assertEqual((src.tolist(), dst.tolist()), ([2], [3]))
        self.assertEqual((given.tolist(), got.tolist()), ([2.0], [500.0]))

    def test_edges_split_a_transaction_in_proportion(self):
        legs, _, sender = build([(0, 0, 0, 2, 3.0), (0, 0, 1, 3, 1.0)], [4], 5)
        src, dst, _, amount, _ = rank.edges(legs, sender, np.zeros(5, bool))
        table = {(int(a), int(b)): v for a, b, v in zip(src, dst, amount)}
        self.assertAlmostEqual(table[0, 2], 2.25)
        self.assertAlmostEqual(table[1, 3], 0.25)

    def test_accounts_are_numbered_across_columns(self):
        import pyarrow as pa
        from realflow import data
        ids, n, zero = data.number_accounts([pa.array(["a", "b"]), pa.array([None, "a"]), pa.array(["c"])])
        self.assertEqual(n, 4)
        self.assertEqual(ids.tolist(), [ids[0], ids[1], zero, ids[0], ids[4]])
        self.assertEqual(len(set(ids.tolist())), 4)

    def test_padded_and_plain_addresses_name_the_same_account(self):
        import pyarrow as pa
        from realflow import data
        plain = "0x" + "ab" * 20
        t = pa.table({"from_address": ["0x" + "0" * 24 + "AB" * 20, plain, None], "value": [1, 2, 3]})
        self.assertEqual(data.short_addresses(t)["from_address"].to_pylist(), [plain, plain, None])
        t = pa.table({"to_address": ["", "None", plain]})
        self.assertEqual(data.short_addresses(t)["to_address"].to_pylist(), [None, None, plain])


def outputs_graph(txs):
    """txs: (inputs, outputs); an input is (output number or -1, satoshi, address),
    an output is (satoshi, address)."""
    ins = [i for inputs, _ in txs for i in inputs]
    outs = [o for _, outputs in txs for o in outputs]
    return utxo.Graph(np.arange(len(txs)) * 100, [len(o) for _, o in txs], [v for v, _ in outs],
                      [a for _, a in outs], [len(i) for i, _ in txs], [i[0] for i in ins], [i[1] for i in ins],
                      [i[2] for i in ins])


class Outputs(unittest.TestCase):
    # transaction 0 makes output 0 (the seed); transaction 1 spends it with clean money
    def run_rule(self, rule, txs, n=8, stop=()):
        g = outputs_graph(txs)
        halt = np.zeros(n, bool)
        halt[list(stop)] = True
        out = utxo.Trace(g, halt, rule).run([(0, 0)], 1, track=True)
        self.assertLess(flow.check(out, 1), 1e-9)
        return out

    MERGE = [([(-1, 10, 0)], [(10, 1)]),
             ([(0, 10, 1), (-1, 10, 2)], [(10, 3), (10, 4)])]

    def test_proportional_splits_by_value(self):
        got = self.run_rule("proportional", self.MERGE)["received"]
        self.assertAlmostEqual(got[0, 3], 0.5)
        self.assertAlmostEqual(got[0, 4], 0.5)

    def test_first_in_first_out_follows_the_order_of_inputs(self):
        got = self.run_rule("fifo", self.MERGE)["received"]
        self.assertEqual(got, {(0, 3): 1.0})

    def test_change_is_not_a_move_and_a_fee_takes_its_part(self):
        txs = [([(-1, 10, 0)], [(10, 1)]),
               ([(0, 10, 1)], [(4, 2), (4, 1)]),        # pays 4, takes 4 back, fee 2
               ([(2, 4, 1)], [(4, 5)])]
        for rule in ("proportional", "fifo"):
            out = self.run_rule(rule, txs)
            self.assertAlmostEqual(out["burned"][0], 0.2)
            self.assertAlmostEqual(out["resting"][0, 0], 0.8)
            self.assertAlmostEqual(out["arrived"][0, 1].sum(), 0.8)
            self.assertAlmostEqual(out["arrived"][0, 2].sum(), 0.0)

    def test_hubs_keep_what_they_receive(self):
        out = self.run_rule("proportional", self.MERGE, stop=(3,))
        self.assertAlmostEqual(out["pooled"][0, 0], 0.5)

    def test_shares_are_conserved_on_random_graphs(self):
        rnd = random.Random(11)
        for _ in range(30):
            unspent, txs, n_out = [], [], 0
            for _ in range(60):
                take = rnd.sample(unspent, min(len(unspent), rnd.randint(0, 3)))
                for o in take:
                    unspent.remove(o)
                inputs = [(o[0], o[1], o[2]) for o in take] + [(-1, rnd.randint(1, 50), rnd.randrange(8))]
                total = sum(i[1] for i in inputs)
                outputs = []
                for _ in range(rnd.randint(1, 3)):
                    v = rnd.randint(0, total)
                    outputs.append((v, rnd.choice([-1] + list(range(8)))))
                    total -= v
                for v, a in outputs:
                    if v:
                        unspent.append((n_out, v, a))
                    n_out += 1
                txs.append((inputs, outputs))
            g = outputs_graph(txs)
            stop = np.array([False] * 7 + [True])
            made = [int(o) for o in np.flatnonzero((g.out_value > 0) & (g.out_tx < 20))]
            seeds = [(o, n % 3) for n, o in enumerate(made[:12])]
            for rule in ("proportional", "fifo"):
                out = utxo.Trace(g, stop, rule).run(seeds, 3)
                self.assertLess(flow.check(out, np.bincount([g_ for _, g_ in seeds], minlength=3)), 1e-9)

    def test_an_output_spent_before_it_is_made_is_refused(self):
        with self.assertRaises(ValueError):
            outputs_graph([([(0, 1, 0)], [(1, 1)])])


class FirstMoveTimes(unittest.TestCase):
    def test_each_receipt_is_timed_from_its_own_arrival(self):
        # account 1 is paid at 0 and again at 5000 seconds, then pays out at 5100
        src, dst = np.array([0, 0, 1]), np.array([1, 1, 2])
        tx, amount = np.array([0, 1, 2]), np.array([10.0, 10.0, 20.0])
        legs = ledger.Legs(tx, np.zeros(3, dtype=np.int64), src, dst, amount, 3, 1)
        first = [int(i) for i in np.flatnonzero((legs.key == 1) & (legs.delta > 0))]
        for rule in ("proportional", "fifo"):
            trace = flow.Trace(legs, np.array([0, 5000, 5100]), np.array([0, 0, 1]), np.zeros(3, dtype=bool), rule)
            got = trace.run([(leg, 0) for leg in first], 1)
            self.assertAlmostEqual(got["arrived"][0, 1, 0], 1.0)      # the second one, within ten minutes
            self.assertAlmostEqual(got["arrived"][0, 1].sum(), 2.0)
            self.assertAlmostEqual(got["arrived"][0, 1, 2], 1.0)      # the first one, within six hours


class OtherLedgers(unittest.TestCase):
    def test_transfer_logs_become_arrays(self):
        a, b = "0x" + "11" * 20, "0x" + "22" * 20
        word = lambda x: "0x" + "0" * 24 + x[2:]
        tokens = {"0x" + "aa" * 20: (0, 6)}
        log = {"address": "0x" + "AA" * 20, "topics": [rpclogs.TRANSFER, word(a), word(b)],
               "data": "0x" + "%064x" % 2500000, "blockNumber": "0x10", "logIndex": "0x2",
               "transactionHash": "0xh"}
        odd = dict(log, topics=log["topics"] + [word(a)])
        out = rpclogs.rows([log, odd], tokens)
        self.assertEqual((out["src"], out["dst"], out["amount"], out["block"]), ([a], [b], [2.5], [16]))

    def test_the_first_payer_stands_for_the_sender(self):
        import pyarrow as pa
        t = pa.table({"block": [1, 1, 2], "log_index": [0, 1, 0], "hash": ["h2", "h2", "h1"],
                      "asset": [0, 1, 0], "src": ["a", "b", "c"], "dst": ["b", "a", "a"],
                      "amount": [1.0, 2.0, 3.0], "time": [10, 10, 20]})
        w = rpclogs.assemble(t)
        self.assertEqual(w["tx"].tolist(), [0, 0, 1])
        self.assertEqual(w["time"].tolist(), [10, 20])
        self.assertEqual(w["sender"].tolist(), [w["src"][0], w["src"][2]])

    def test_xrp_movements_are_grouped_by_transaction(self):
        import pyarrow as pa
        from realflow import xrp
        day = pa.table({"LEDGER_INDEX": [5, 5, 6], "TRANSACTION_INDEX": [0, 0, 1], "TRANSFER_INDEX": [1, 0, 0],
                        "TIMESTAMP": [1800000000, 1800000000, 1800000004], "TRANSACTION_HASH": ["x", "x", "y"],
                        "TRANSFER_TYPE": ["path_payment"] * 3, "FROM_ADDRESS": ["a", "b", "b"],
                        "TO_ADDRESS": ["b", "a", "c"], "TOKEN_ADDRESS": ["n", xrp.RLUSD_ISSUER, "n"],
                        "SYMBOL": ["XRP", xrp.RLUSD, "XRP"], "VALUE": [1.0, 2.0, 3.0]})
        w = xrp.assemble([xrp.in_order(day)])
        self.assertEqual(w["tx"].tolist(), [0, 0, 1])
        self.assertEqual(w["asset"].tolist(), [1, 0, 0])
        self.assertEqual(w["time"].tolist(), [1800000000, 1800000004])
        self.assertNotIn(w["zero"], w["src"].tolist() + w["dst"].tolist())


if __name__ == "__main__":
    unittest.main()
