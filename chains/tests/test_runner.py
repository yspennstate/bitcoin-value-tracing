"""run_real.main from end to end on small made-up windows, without a worker
pool (the runner forks, which not every system can)."""
import json
import os
import random
import sys
import tempfile
import unittest
from unittest import mock

import numpy as np

import run_real
from realflow import utxo


class Inline:
    def __init__(self, *a):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def map(self, f, jobs, chunksize=1):
        return [f(j) for j in jobs]

    def apply_async(self, f, args):
        out = f(*args)
        return type("Done", (), {"get": lambda self: out})()


def accounts_window():
    r = random.Random(5)
    n = 600
    src = np.array([r.randrange(1, 60) for _ in range(n)])
    dst = np.array([r.randrange(1, 60) for _ in range(n)])
    return {"src": src, "dst": dst, "tx": np.arange(n), "asset": np.array([r.randrange(2) for _ in range(n)]),
            "amount": np.array([r.choice((2e4, 5e4, 1e5, 2e5)) for _ in range(n)]), "sender": src.copy(),
            "time": np.arange(n) * 100, "n_accounts": 60, "zero": 0, "first_day_tx": 300}


def outputs_window():
    r = random.Random(6)
    out_value, out_address, in_src, in_value, in_address, n_out, n_in, unspent = [], [], [], [], [], [], [], []
    for t in range(300):
        spend = [unspent.pop(r.randrange(len(unspent))) for _ in range(min(len(unspent), r.randrange(3)))]
        total = sum(out_value[o] for o in spend)
        for o in spend:
            in_src.append(o), in_value.append(out_value[o]), in_address.append(out_address[o])
        if not spend:
            total = 5 * utxo.SATS
            in_src.append(-1), in_value.append(total), in_address.append(r.randrange(80))
        n_in.append(max(1, len(spend)))
        for share in (total * 2 // 3, total - total * 2 // 3):
            unspent.append(len(out_value))
            out_value.append(share), out_address.append(r.randrange(80))
        n_out.append(2)
    g = utxo.Graph(np.arange(300) * 600, np.array(n_out), np.array(out_value), np.array(out_address),
                   np.array(n_in), np.array(in_src), np.array(in_value), np.array(in_address))
    return {"graph": g, "n_addresses": 80, "first_day_tx": 200}


class Runner(unittest.TestCase):
    def run_main(self, argv, **patches):
        here = os.getcwd()
        with tempfile.TemporaryDirectory() as d, mock.patch.object(sys, "argv", ["run_real.py"] + argv), \
                mock.patch.object(run_real.mp, "get_context", lambda kind: type("C", (), {"Pool": Inline})), \
                mock.patch.object(run_real, "log", lambda *a, **k: None):
            os.chdir(d)
            try:
                with mock.patch.multiple(run_real, **patches):
                    run_real.main()
                with open(os.path.join("results", "t_%s.json" % argv[0])) as f:
                    return json.load(f)
            finally:
                os.chdir(here)

    def test_account_ledger(self):
        names = ("XRP", "RLUSD")
        got = self.run_main(["xrp", "--first", "2026-12-01", "--days", "1", "--name", "t", "--no-rank"],
                            load=lambda args: (accounts_window(), names, names))
        self.assertEqual(got["meta"]["assets"], list(names))
        self.assertEqual(len(got["runs"]), 8)

    def test_bitcoin(self):
        fake = mock.Mock(wraps=utxo)
        fake.window = lambda first, days, log: outputs_window()
        fake.SATS = utxo.SATS
        got = self.run_main(["bitcoin", "--first", "2026-12-01", "--days", "1", "--name", "t"], utxo=fake)
        self.assertEqual(got["meta"]["assets"], ["BTC"])
        self.assertEqual(len(got["runs"]), 6)
        self.assertIsNone(got["meta"]["swaps"])


if __name__ == "__main__":
    unittest.main()
