import pathlib
import sys
import unittest

import numpy as np
import pyarrow as pa

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from realflow import data  # noqa: E402

USDT = "0:B113A994B5024A16719F69139328EB759596C38A25F59028B146FECDC3621DFE"

# (trace, time, logical time, direction, source, destination, nanoTON)
MESSAGES = [("t1", 10, 1, "in", None, "alice", 0),           # the outside message alice signs
            ("t1", 11, 2, "in", "alice", "bob", 5_000_000_000),
            ("t1", 11, 2, "out", "alice", "bob", 5_000_000_000),
            ("t2", 20, 5, "in", "bob", "carol", 2_000_000_000)]
JETTONS = [("t1", 12, 3, "transfer", False, USDT, "7000000", "bob", "carol"),
           ("t1", 12, 4, "transfer", True, USDT, "9000000", "bob", "carol"),
           ("t3", 30, 9, "mint", False, USDT, "1000000", None, "carol")]


def table(names, rows):
    return pa.table({n: [r[i] for r in rows] for i, n in enumerate(names)})


def fake_read(s3, name, day, columns, keep=None, evm=True):
    if name == "v1.1/ton/messages":
        t = table(["trace_id", "tx_now", "tx_lt", "direction", "source", "destination", "value"], MESSAGES)
    else:
        t = table(["trace_id", "utime", "tx_lt", "type", "tx_aborted", "jetton_master", "amount", "source",
                   "destination"], JETTONS)
    t = t.filter(keep(t)) if keep else t
    return t.select(columns)


class Ton(unittest.TestCase):
    def setUp(self):
        self.read, data.read = data.read, fake_read

    def tearDown(self):
        data.read = self.read

    def test_native_and_token_transfers_grouped_by_trace(self):
        day = data.ton_day(None, "d", data.CHAINS["ton"])
        self.assertEqual(day["hash"].to_pylist(), ["t1", "t2"])
        self.assertEqual(day["sender"].to_pylist(), ["alice", "bob"])
        np.testing.assert_array_equal(day["time"], [11, 20])
        np.testing.assert_array_equal(day["pos"], [0, 0, 1])
        np.testing.assert_array_equal(day["asset"], [0, 1, 0])
        np.testing.assert_allclose(day["amount"], [5.0, 7.0, 2.0])

    def test_amounts_beyond_2_to_the_53_are_rounded_not_refused(self):
        value = 48069911184201679
        np.testing.assert_allclose(data.as_float(pa.array([value])), [float(value)])


if __name__ == "__main__":
    unittest.main()
