import pathlib
import sys
import unittest

import numpy as np
import pyarrow as pa

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import run_cross  # noqa: E402
from realflow import data  # noqa: E402


def one_day(function, chain, day):
    """Stands in for the other process: one transaction with one transfer."""
    return {"hash": pa.array([day]), "time": np.array([int(day[-2:])]), "sender": pa.array(["alice"]),
            "src": pa.array(["alice"]), "dst": pa.array(["bob"]), "pos": np.array([0]),
            "asset": np.array([0]), "amount": np.array([1.0])}


class Processes(unittest.TestCase):
    def test_a_call_in_another_process_returns_its_result(self):
        self.assertEqual(run_cross.in_child(pow, 2, 5), 32)

    def test_window_reads_each_day_through_run(self):
        w = data.window("ethereum", "2026-12-01", 2, log=lambda *a: None, text=True, run=one_day)
        self.assertEqual(w["hashes"].to_pylist(), ["2026-12-01", "2026-12-02"])
        np.testing.assert_array_equal(w["tx"], [0, 1])
        self.assertEqual(w["n_accounts"], 2)


if __name__ == "__main__":
    unittest.main()
