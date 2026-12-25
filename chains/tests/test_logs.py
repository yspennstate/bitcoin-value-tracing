import pathlib
import tempfile
import unittest
from unittest import mock

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.fs as fs
import pyarrow.parquet as pq

from realflow import data, bridges, logs
from tests.test_bridges import ALICE, BOB, burn_v1


class Readers(unittest.TestCase):
    def test_missing_topics_are_dropped(self):
        for value in (["0xa", "0xb"], ("0xa", "0xb", "None", None)):
            self.assertEqual(logs.topic_list(value), ["0xa", "0xb"])

    def test_the_day_reader_on_both_table_shapes(self):
        topics, data = burn_v1("base", 3, 2_000_000, ALICE, BOB, 0)
        sonar = pa.table({"ADDRESS": [logs.MESSENGERS["base"][0]] * 2, "DATA": [data] * 2,
                          "TRANSACTION_HASH": ["0x1"] * 2, "TIMESTAMP": [50] * 2,
                          **{"TOPIC%d" % (i + 1): [v] * 2 for i, v in enumerate(topics)}})
        topics2, data2 = burn_v1("ethereum", 4, 2_000_000, ALICE, BOB, 6)
        eth = pa.table({"address": [logs.MESSENGERS["ethereum"][0], BOB], "data": [data2, "0x"],
                        "transaction_hash": ["0x2", "0x3"], "block_timestamp": [60, 61],
                        "topics": pa.array([topics2, []], type=pa.list_(pa.string()))})
        for chain, table in (("base", sonar), ("ethereum", eth)):
            with mock.patch.object(logs.data, "read", lambda s3, t, day, cols, keep, evm: table.filter(keep(table))):
                burns, mints, others = logs.read_cctp(None, chain, "d")
            self.assertEqual((len(burns), len(mints), others), (1, 0, 0))

    def test_ledger_notes_are_read_from_hex(self):
        text = '[{"Memo": {"MemoData": "%s"}}]' % ("OUT:" + "cd" * 32).encode().hex()
        rows = [("AB", 5, logs.memo_bytes(text))]
        self.assertEqual(logs.memo_records("xrp", rows), [("xrp", "AB", 5, "out", "cd" * 32)])

    def test_only_the_messaging_contracts_are_believed(self):
        topics, data = burn_v1("ethereum", 7, 5_000_000, ALICE, BOB, 6)
        rows = [(logs.MESSENGERS["ethereum"][0], topics, data, "0xAA", 10), (BOB, topics, data, "0xbb", 11),
                (BOB, ["0x" + "00" * 32], "0x", "0xcc", 12)]
        burns, mints, others = logs.cctp_events("ethereum", rows)
        self.assertEqual((len(burns), len(mints), others), (1, 0, 1))
        self.assertEqual((burns[0]["destination"], burns[0]["hash"], burns[0]["time"]), ("base", "0xaa", 10))

    def test_memo_records(self):
        rows = [("0x1", 5, b"..OUT:" + b"ab" * 32 + b".."), ("0x2", 6, b"nothing here")]
        self.assertEqual(logs.memo_records("ethereum", rows), [("ethereum", "0x1", 5, "out", "ab" * 32)])


if __name__ == "__main__":
    unittest.main()


class DayReader(unittest.TestCase):
    def test_files_are_read_in_order_and_filtered(self):
        with tempfile.TemporaryDirectory() as root:
            day = pathlib.Path(root, "t", "date=d")
            day.mkdir(parents=True)
            for i in range(20):
                pq.write_table(pa.table({"n": [2 * i, 2 * i + 1]}), day / ("part-%02d" % i), row_group_size=1)
            with mock.patch.object(data, "ROOT", root.replace("\\", "/") + "/"):
                t = data.read(fs.LocalFileSystem(), "t", "d", ["n"],
                              lambda t: pc.not_equal(t["n"], 3), evm=False)
        self.assertEqual(t["n"].to_pylist(), [n for n in range(40) if n != 3])
