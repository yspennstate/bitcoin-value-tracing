import sys
import unittest
from pathlib import Path

import numpy as np
import pyarrow as pa

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from realflow import blockchair, utxo  # noqa: E402


class Build(unittest.TestCase):
    def test_graph_from_daily_tables(self):
        # "c" pays 90 of its 100 to x and y; "b" spends x's output in the same block and is listed first
        made = pa.table({"block_id": [1, 2, 2], "transaction_hash": ["c", "b", "a"], "index": [0, 0, 0],
                         "time": ["2026-12-01 00:00:00", "2026-12-01 00:10:00", "2026-12-01 00:10:00"],
                         "value": [100, 55, 60], "recipient": ["w", "z", "x"]})
        made = pa.concat_tables([made, pa.table({"block_id": [2], "transaction_hash": ["a"], "index": [1],
                                                 "time": ["2026-12-01 00:10:00"], "value": [30],
                                                 "recipient": ["y"]})])
        spent = pa.table({"transaction_hash": ["a", "c", "old"], "index": [0, 0, 3], "value": [60, 100, 7],
                          "recipient": ["x", "w", "v"], "spending_block_id": [2, 2, 2],
                          "spending_transaction_hash": ["b", "a", "shield"], "spending_index": [0, 0, 0]})
        g, n_addresses, _ = blockchair.build(made, spent)
        self.assertEqual(len(g.time), 4)
        self.assertEqual(int(g.out_value.sum()), 245)
        self.assertEqual(int((g.in_src >= 0).sum()), 2)
        self.assertEqual(n_addresses, 5)
        trace = utxo.Trace(g, np.zeros(n_addresses, dtype=bool), "proportional")
        seed = int(np.flatnonzero(g.out_value == 100)[0])
        out = trace.run([(seed, 0)], 1)
        total = out["resting"].sum() + out["pooled"].sum() + out["burned"].sum() + out["lost"].sum() + out["dust"].sum()
        self.assertAlmostEqual(float(total), 1.0)

    def test_repeated_rows_count_once(self):
        t = pa.table({"tx": ["1", "2", "1", "2", "3"], "i": [0, 1, 0, 1, 0], "v": [5, 6, 5, 6, 7]})
        out = blockchair.first_copies(t, "tx", "i", ("v",), "test", log=lambda *a: None)
        self.assertEqual(out["tx"].to_pylist(), ["1", "2", "3"])
        bad = pa.table({"tx": ["1", "1"], "i": [0, 0], "v": [5, 6]})
        with self.assertRaises(ValueError):
            blockchair.first_copies(bad, "tx", "i", ("v",), "test", log=lambda *a: None)

    def test_hashes_keep_their_number_across_files(self):
        numbers = {}
        a = blockchair.short(pa.chunked_array([["x", "y", "x"]]), numbers)
        b = blockchair.short(pa.chunked_array([["y", "z"]]), numbers)
        self.assertEqual(a.to_pylist(), ["0", "1", "0"])
        self.assertEqual(b.to_pylist(), ["1", "2"])

    def test_same_block_chain(self):
        order = blockchair.chain_order(np.array([5, 5, 5, 4]), np.array([2, 1]), np.array([1, 0]))
        self.assertEqual(order.tolist(), [3, 2, 1, 0])


if __name__ == "__main__":
    unittest.main()
