"""python -m unittest discover tests   (from the code folder; a few seconds, no third-party packages)"""
import csv
import json
import os
import random
import sys
import unittest
from fractions import Fraction

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import flowtrace as ft  # noqa: E402
import trace_blocks  # noqa: E402


def random_ledger(rng, n=14):
    """coinbase entries carry their new units as a third element, so both fee rules accept the ledger"""
    L, free, fees = [], [], 0
    for t in range(n):
        if not free or rng.random() < 0.3:
            new = rng.randrange(0, 12)
            room = new + fees
            outs = []
            for _ in range(rng.randrange(1, 3)):
                outs.append(rng.randrange(0, room + 1))
                room -= outs[-1]
            L.append(([], outs, new))
            fees = 0
        else:
            ins = rng.sample(free, rng.randrange(1, min(3, len(free)) + 1))
            left = sum(ft.value(L, i) for i in ins)
            outs = []
            for _ in range(rng.randrange(1, 4)):
                outs.append(rng.randrange(0, left + 1))
                left -= outs[-1]
            fees += left
            free = [o for o in free if o not in ins]
            L.append((ins, outs))
        free += [(t, j) for j in range(len(L[t][1]))]
    return L


def descendants(L, a):
    """outputs that can receive units of a, through spends or through carried fees"""
    seen, fee = {a}, False
    for t, tx in enumerate(L):
        if any(i in seen for i in tx[0]) or (not tx[0] and fee):
            seen.update((t, j) for j in range(len(tx[1])))
            fee = fee or bool(tx[0])
        if not tx[0]:
            fee = False
    return seen - {a}


def random_sources(rng, L):
    A = []
    for o in rng.sample(ft.outputs(L), min(3, len(ft.outputs(L)))):
        if not any(o in descendants(L, a) or a in descendants(L, o) for a in A):
            A.append(o)
    return A


def unit_by_unit(L, A, fees, from_back):
    """the FIFO and LIFO definitions applied to lists with one label per unit"""
    res, pending = {}, []
    for t, tx in enumerate(L):
        ins, outs = tx[0], tx[1]
        if ins:
            line = [a for i in ins for a in res[i]]
        elif fees == "carry":
            line = [None] * tx[2] + pending
            pending = []
        else:
            line = [None] * sum(outs)
        for j, w in enumerate(outs):
            cut = len(line) - w
            piece, line = (line[cut:], line[:cut]) if from_back else (line[:w], line[w:])
            res[(t, j)] = [(t, j)] * w if (t, j) in A else piece
        res[("fee", t)] = line
        if ins:
            pending += line
    return res


def expand(runs):
    return [label for label, n in runs for _ in range(n)]


def traced_left(L, A, res):
    """traced units in unspent outputs and in fees that no later coinbase takes"""
    total = sum(res[o] for o in ft.unspent(L))
    last_coinbase = max([t for t, tx in enumerate(L) if not tx[0]], default=-1)
    for t, tx in enumerate(L):
        if not tx[0] or t > last_coinbase:
            total += res[("fee", t)]
    return total


class Rules(unittest.TestCase):
    def test_two_coins(self):
        L = [([], [5]), ([], [5]), ([(0, 0), (1, 0)], [4, 5])]
        A = [(0, 0)]
        parts = [(2, 0), (2, 1), ("fee", 2)]
        for rule, want in [("fifo", [4, 1, 0]), ("lifo", [0, 4, 1]), ("prorata", [2, 3, 0]), ("poison", [4, 5, 1])]:
            res = ft.trace(L, A, rule)
            self.assertEqual([res[k] for k in parts], want, rule)

    def test_split(self):
        self.assertEqual(ft.split(1, [1, 1, 1]), [1, 0, 0])
        self.assertEqual(ft.split(0, []), [])
        rng = random.Random(1)
        for _ in range(500):
            w = [rng.randrange(0, 9) for _ in range(rng.randrange(1, 6))]
            T = rng.randrange(0, sum(w) + 1)
            got = ft.split(T, w)
            self.assertEqual(sum(got), T)
            for g, x in zip(got, w):
                self.assertLessEqual(abs(Fraction(g) - (Fraction(T * x, sum(w)) if sum(w) else 0)), 1)
                self.assertTrue(0 <= g <= x)

    def test_fifo_lifo_against_unit_lists(self):
        rng = random.Random(2)
        for _ in range(300):
            L = random_ledger(rng)
            A = random_sources(rng, L)
            for fees in ft.FEES:
                for fn, from_back in ((ft.fifo, False), (ft.lifo, True)):
                    got = fn(L, A, fees)
                    want = unit_by_unit(L, set(A), fees, from_back)
                    for k in want:
                        self.assertEqual(expand(got[k]), want[k], (L, A, fees, k))

    def test_nothing_is_lost(self):
        rng = random.Random(3)
        for _ in range(300):
            L = random_ledger(rng)
            A = random_sources(rng, L)
            total = sum(ft.value(L, a) for a in A)
            for fees in ft.FEES:
                for rule in ("fifo", "lifo", "prorata"):
                    res = ft.trace(L, A, rule, fees)
                    if fees == "carry":
                        self.assertEqual(traced_left(L, A, res), total, (L, A, rule))
                    else:
                        left = sum(res[o] for o in ft.unspent(L))
                        left += sum(res[("fee", t)] for t in range(len(L)))
                        self.assertEqual(left, total, (L, A, rule))
                dirty = ft.poison(L, A, fees)
                for k, v in ft.trace(L, A, "fifo", fees).items():
                    self.assertLessEqual(v, dirty[k])

    def test_prorata_by_source(self):
        rng = random.Random(4)
        for _ in range(200):
            L = random_ledger(rng)
            A = random_sources(rng, L)
            for fees in ft.FEES:
                joint = ft.prorata_by_source(L, A, fees)
                for a in A:
                    alone = ft.prorata(L, [a], fees)
                    for k, got in joint.items():
                        self.assertEqual(got.get(a, 0), alone[k], (L, A, a, k))

    def test_carried_fee_needs_new_units(self):
        L = [([], [10]), ([(0, 0)], [7]), ([], [12])]
        self.assertEqual(ft.fifo(L, [(0, 0)], "carry")[(2, 0)], [[None, 9], [(0, 0), 3]])
        with self.assertRaises(ValueError):
            ft.fifo([([], [10]), ([(0, 0)], [1]), ([], [2])], [(0, 0)], "carry")

    def test_bad_ledgers(self):
        for L in ([([], [5]), ([(0, 0)], [6])],
                  [([], [5]), ([(0, 0)], [1]), ([(0, 0)], [1])],
                  [([], [5]), ([(3, 0)], [1])],
                  [([], [-1])]):
            with self.assertRaises(ValueError):
                ft.fifo(L, [])


class Paths(unittest.TestCase):
    def test_hops(self):
        rng = random.Random(5)
        for _ in range(200):
            L = random_ledger(rng, 10)
            A = random_sources(rng, L)

            def lengths(o):
                if o in A:
                    return [0]
                return [1 + n for i in L[o[0]][0] for n in lengths(i)]

            got = ft.hops(L, A)
            for o in ft.outputs(L):
                n = lengths(o)
                self.assertEqual(got.get(o), (min(n), max(n)) if n else None, (L, A, o))
                path = ft.shortest_path(L, A, o)
                if n:
                    self.assertEqual(len(path) - 1, min(n))
                    self.assertIn(path[0], A)
                    for a, b in zip(path, path[1:]):
                        self.assertIn(a, L[b[0]][0])
                else:
                    self.assertIsNone(path)


class Proofs(unittest.TestCase):
    def test_certificates(self):
        rng = random.Random(6)
        made = 0
        for _ in range(200):
            L = random_ledger(rng)
            A = random_sources(rng, L)
            units = unit_by_unit(L, set(A), "stop", False)
            for o in ft.outputs(L):
                for x in range(ft.value(L, o)):
                    cert = ft.certificate(L, A, o, x)
                    self.assertEqual(cert is not None, units[o][x] is not None, (L, A, o, x))
                    if cert:
                        made += 1
                        self.assertEqual(cert["chain"][-1][0], units[o][x])
                        self.assertTrue(ft.check_certificate(cert, A, o, x))
                        self.assertFalse(ft.check_certificate(cert, [], o, x))
                        self.assertFalse(ft.check_certificate(cert, A, o, x + 1))
                        self.assertFalse(ft.check_certificate(dict(cert, records={}), A, o, x))
                        if len(cert["chain"]) > 1:
                            c, y = cert["chain"][-1]
                            moved = cert["chain"][:-1] + [(c, y + 1)]
                            self.assertFalse(ft.check_certificate(dict(cert, chain=moved), A, o, x))
        self.assertGreater(made, 100)

    def test_bounds(self):
        rng = random.Random(7)
        for _ in range(300):
            L = random_ledger(rng)
            A = random_sources(rng, L)
            exact = {}
            for t, tx in enumerate(L):
                ins, outs = tx[0], tx[1]
                V = sum(ft.value(L, i) for i in ins)
                share = sum(exact[i] for i in ins) / V if V else Fraction(0)
                for j, w in enumerate(outs):
                    exact[(t, j)] = Fraction(w) if (t, j) in A else w * share
            known = {t for t in range(len(L)) if rng.random() < 0.6}
            records = {t: (tx[0], tx[1]) for t, tx in enumerate(L)}
            low, high = ft.bounds(records, A, known)
            for o in low:
                self.assertLessEqual(low[o], exact[o], (L, A, known, o))
                self.assertGreaterEqual(high[o], exact[o], (L, A, known, o))


class Files(unittest.TestCase):
    def test_example_ledger(self):
        L, A = ft.load(os.path.join(ROOT, "examples", "small_ledger.json"))
        res = ft.trace(L, A, "fifo")
        self.assertEqual([res[o] for o in ft.unspent(L)], [10, 20, 16, 0])

    def test_first_10000_blocks(self):
        chain = trace_blocks.best_chain(trace_blocks.read_blocks(os.path.join(HERE, "data")))
        got = {(r["txid"], r["vout"]): r for r in trace_blocks.lines(trace_blocks.fifo_chain(chain, 9999))}
        with open(os.path.join(ROOT, "data", "live_outputs_9999.jsonl"), encoding="utf-8") as f:
            want = {(r["txid"], r["vout"]): r for r in map(json.loads, f)}
        self.assertEqual(got, want)
        self.assertEqual(len(got), 9494)
        self.assertEqual(sum(len(r["runs"]) for r in got.values()), 10021)
        self.assertEqual(sum(r["value"] for r in got.values()), 500000 * 10**8)

    def test_tables(self):
        def table(name):
            with open(os.path.join(ROOT, "data", name), encoding="utf-8", newline="") as f:
                return list(csv.DictReader(f))

        supply = table("supply_by_mining_height_396249.csv")
        self.assertEqual(sum(int(r["live_sat"]) for r in supply), 1515613980231182)
        self.assertTrue(all(int(a["last_height"]) + 1 == int(b["first_height"]) for a, b in zip(supply, supply[1:])))
        flows = table("large_output_flows_541250_624999.csv")
        spent = sum(float(r["spent_from_large_btc"]) for r in flows)
        into = sum(float(r["spent_from_large_btc"]) * float(r["fifo_share_into_large_percent"]) / 100 for r in flows)
        self.assertEqual(len(flows), 67)
        self.assertAlmostEqual(spent, 622139804.42, places=1)
        self.assertAlmostEqual(100 * into / spent, 97.64, places=2)
        with open(os.path.join(ROOT, "data", "multihop_57043.json"), encoding="utf-8") as f:
            m = json.load(f)
        self.assertEqual(sum(v for _, v in m["runs"]), m["value"])
        self.assertEqual(len(m["runs"]), m["nruns"])


if __name__ == "__main__":
    unittest.main()
