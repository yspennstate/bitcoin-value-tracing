import pathlib
import sys
import unittest

import numpy as np
import pyarrow as pa

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from realflow import bridges, cross, logs  # noqa: E402

ALICE, BOB, CAROL = ("0x" + c * 40 for c in "abc")
ZERO = "0x" + "0" * 40
USDC = bridges.USDC


def word(value):
    if isinstance(value, str):
        return value[2:].rjust(64, "0")
    return "%064x" % value


def log_row(emitter, signature, topics, words, tx, stamp):
    return (emitter, [signature] + ["0x" + word(t) for t in topics], "0x" + "".join(word(w) for w in words),
            tx, stamp)


def deposit_row(tx, stamp, number=7, amount=5_000_000, out=4_990_000):
    return log_row(bridges.SPOKE_POOLS["ethereum"], bridges.ACROSS_DEPOSIT, [8453, number, ALICE],
                   [USDC["ethereum"], USDC["base"], amount, out, 0, 0, 0, BOB, 0, 12 * 32, 0], tx, stamp)


def fill_row(tx, stamp, number=7, out=4_990_000):
    return log_row(bridges.SPOKE_POOLS["base"], bridges.ACROSS_FILL, [1, number, CAROL],
                   [USDC["ethereum"], USDC["base"], 5_000_000, out, 1, 0, 0, 0, ALICE, BOB, 0, BOB, 0, out, 0],
                   tx, stamp)


def part(transfers, zero_present=True):
    """transfers: (from, to, amount), one transaction each."""
    names = sorted({x for t in transfers for x in t[:2]} | ({ZERO} if zero_present else set()))
    ids = {a: i for i, a in enumerate(names)}
    n = len(transfers)
    return {"assets": ("USDC",), "n_accounts": len(names), "zero": ids.get(ZERO, -1),
            "names": pa.array(names), "hashes": pa.chunked_array([["0x%d" % i for i in range(n)]]),
            "src": np.array([ids[t[0]] for t in transfers]), "dst": np.array([ids[t[1]] for t in transfers]),
            "amount": np.array([float(t[2]) for t in transfers]), "asset": np.zeros(n, dtype=np.int64),
            "tx": np.arange(n), "time": np.arange(100, 100 + n), "sender": np.array([ids[t[0]] for t in transfers])}


class Events(unittest.TestCase):
    def test_a_deposit_and_its_fill_are_read_and_matched(self):
        got = logs.bridge_events("ethereum", [deposit_row("0xA", 10)])
        fills = logs.bridge_events("base", [fill_row("0xB", 20)])["fills"]
        d, f = got["deposits"][0], fills[0]
        self.assertEqual((d["destination"], d["number"], d["sender"], d["recipient"], d["asset"], d["amount"]),
                         ("base", 7, ALICE, BOB, "USDC", 5.0))
        self.assertEqual((f["source"], f["number"], f["recipient"], f["asset"], f["amount"]),
                         ("ethereum", 7, BOB, "USDC", 4.99))
        self.assertEqual(bridges.match_numbered([d], [f]), [(0, 0)])

    def test_a_look_alike_from_another_contract_is_only_counted(self):
        row = (BOB,) + deposit_row("0xA", 10)[1:]
        got = logs.bridge_events("ethereum", [row])
        self.assertEqual((got["deposits"], got["others"]["across"]), ([], 1))

    def test_token_messages_are_matched_by_identifier(self):
        guid = int("1" * 64, 16)
        sent = logs.bridge_events("ethereum", [log_row(CAROL, bridges.OFT_SENT, [guid, ALICE],
                                                       [30110, 2_000_000, 2_000_000], "0x1", 5)])["sent"]
        arrived = logs.bridge_events("arbitrum", [log_row(CAROL, bridges.OFT_RECEIVED, [guid, BOB],
                                                          [30101, 2_000_000], "0x2", 9)])["received"]
        self.assertEqual((sent[0]["destination"], arrived[0]["source"]), ("arbitrum", "ethereum"))
        self.assertEqual(bridges.match_numbered(sent, arrived), [(0, 0)])
        self.assertEqual(bridges.match_numbered(sent, [dict(arrived[0], time=-10)]), [])


class Joining(unittest.TestCase):
    def test_across_and_token_transfers_are_joined_through_transit(self):
        pool = bridges.SPOKE_POOLS["ethereum"]
        parts = {"ethereum": part([(ALICE, pool, 5.0), (ALICE, CAROL, 2.0)]),
                 "base": part([(CAROL, BOB, 4.99), (ZERO, BOB, 2.0)])}
        links = [{"protocol": "across", "source": "ethereum", "destination": "base", "burn_hash": "0x0",
                  "mint_hash": "0x0", "sender": ALICE, "recipient": BOB, "pool": pool, "asset": "USDC",
                  "amount": 5.0, "minted": 4.99},
                 {"protocol": "oft", "source": "ethereum", "destination": "base", "burn_hash": "0x1",
                  "mint_hash": "0x1", "sender": ALICE, "recipient": BOB, "pool": None, "asset": None,
                  "amount": 2.0, "minted": 2.0}]
        w = cross.merge(parts, links)
        self.assertEqual(w["linked"], [0, 1])
        first = w["account"]["ethereum"][list(parts["ethereum"]["names"].to_pylist()).index(ALICE)]
        out = w["dst"][w["src"] == first]
        self.assertTrue(all(w["through"][out]))
        bob = w["account"]["base"][list(parts["base"]["names"].to_pylist()).index(BOB)]
        self.assertTrue(all(w["through"][w["src"][w["dst"] == bob]]))


if __name__ == "__main__":
    unittest.main()
