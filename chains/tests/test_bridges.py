import json
import os
import sys
import tempfile
import unittest
from unittest import mock

import numpy as np
import pyarrow as pa

import run_cross
from realflow import bridges, cross, flow, ledger

TRANSFER = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"


def word(value):
    return "%064x" % value


def address_word(a):
    return "0" * 24 + a[2:]


ALICE, BOB = "0x" + "11" * 20, "0x" + "22" * 20


def burn_v1(chain, nonce, amount, sender, recipient, domain):
    topics = [bridges.BURN_V1, "0x" + word(nonce), "0x" + address_word(bridges.USDC[chain]), "0x" + address_word(sender)]
    data = "0x" + word(amount) + address_word(recipient) + word(domain) + word(0) + word(0)
    return topics, data


def mint(version, source, nonce, amount, sender, recipient, domain, fee=0):
    body = "00000000" + address_word(bridges.USDC[source]) + address_word(recipient) + word(amount) + address_word(sender)
    if version == 2:
        body += word(fee) + word(fee) + word(0)
    size = len(body) // 2
    body += "0" * (-len(body) % 64)
    if version == 1:
        topics = [bridges.MINT_V1, "0x" + address_word(ALICE), "0x" + word(nonce)]
    else:
        topics = [bridges.MINT_V2, "0x" + address_word(ALICE), "0x" + word(99), "0x" + word(2000)]
    data = "0x" + word(domain) + word(0) + word(96) + word(size) + body
    return topics, data


class Hashing(unittest.TestCase):
    def test_known_values(self):
        self.assertEqual(bridges.keccak256(b"").hex(),
                         "c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470")
        self.assertEqual(bridges.topic("Transfer(address,address,uint256)"), TRANSFER)
        self.assertEqual(len(bridges.keccak256(b"a" * 500)), 32)


class Memos(unittest.TestCase):
    def test_parse(self):
        h = "AB" * 32
        self.assertEqual(bridges.parse_memo(b"\x00OUT:" + h.encode()), ("out", None, h.lower()))
        kind, asset, to = bridges.parse_memo(b"=:ETH.USDC:" + BOB.encode() + b":123/1/0")
        self.assertEqual((kind, asset, to), ("swap", "ETH.USDC", BOB))
        self.assertIsNone(bridges.parse_memo(b"hello world"))

    def test_links_need_another_chain_and_a_request(self):
        h = "cd" * 32
        records = [("bitcoin", h, 10, "swap", BOB), ("ethereum", "0x" + "ef" * 32, 20, "out", h),
                   ("bitcoin", "12" * 32, 30, "out", h)]
        links = bridges.memo_links(records)
        self.assertEqual([(a[0], b[0]) for a, b, _ in links], [("bitcoin", "ethereum")])


class Cctp(unittest.TestCase):
    def test_version_one_round_trip(self):
        topics, data = burn_v1("ethereum", 7, 5_000_000, ALICE, BOB, 3)
        kind, burn = bridges.cctp_event("ethereum", topics, data)
        self.assertEqual((kind, burn["destination"], burn["amount"], burn["recipient"]), ("burn", "arbitrum", 5.0, BOB))
        kind, got = bridges.cctp_event("arbitrum", *mint(1, "ethereum", 7, 5_000_000, ALICE, BOB, 0))
        self.assertEqual((kind, got["source"], got["nonce"], got["amount"], got["sender"]),
                         ("mint", "ethereum", 7, 5.0, ALICE))
        burn["time"], got["time"] = 100, 900
        self.assertEqual(bridges.match_cctp([burn], [got]), [(0, 0)])
        got["time"] = 50
        self.assertEqual(bridges.match_cctp([burn], [got]), [])

    def test_version_two_uses_each_burn_once(self):
        mints = [bridges.cctp_event("base", *mint(2, "arbitrum", 0, 3_000_000, ALICE, BOB, 3, fee=1000))[1]
                 for _ in range(2)]
        self.assertAlmostEqual(mints[0]["fee"], 0.001)
        burn = dict(version=2, source="arbitrum", destination="base", nonce=None, sender=ALICE, recipient=BOB,
                    amount=3.0, time=10)
        mints[0]["time"], mints[1]["time"] = 20, 30
        self.assertEqual(bridges.match_cctp([burn], mints), [(0, 0)])

    def test_other_tokens_and_events_are_ignored(self):
        topics, data = burn_v1("ethereum", 7, 5, ALICE, BOB, 3)
        self.assertIsNone(bridges.cctp_event("base", topics, data))
        self.assertIsNone(bridges.cctp_event("base", [TRANSFER], "0x"))


class Rule(unittest.TestCase):
    def test_match_score_and_shift(self):
        sends = [("ethereum", ALICE, 100.0, 1000), ("ethereum", BOB, 50.0, 1000)]
        arrivals = [("base", ALICE, 99.9, 1100), ("ethereum", BOB, 50.0, 1100), ("base", BOB, 40.0, 1100)]
        found = bridges.heuristic(sends, arrivals)
        self.assertEqual(found, [(0, 0)])
        self.assertEqual(bridges.score(found, [(0, 0)])["precision"], 1.0)
        self.assertEqual(bridges.shift_control(sends, arrivals), 0)

    def test_shared_addresses_are_counted(self):
        out = bridges.shared({"a": {ALICE, BOB}, "b": {BOB}})
        self.assertEqual((out[0]["both"], out[0]["share_of_smaller"]), (1, 1.0))


def chain(names, rows, hashes):
    """A tiny window: rows are (tx, sender of the transfer, recipient, amount)."""
    who = {n: i for i, n in enumerate(names)}
    n_tx = len(hashes)
    first = [next(r for r in rows if r[0] == t) for t in range(n_tx)]
    return {"src": np.array([who[r[1]] for r in rows]), "dst": np.array([who[r[2]] for r in rows]),
            "amount": np.array([r[3] for r in rows], dtype=float), "tx": np.array([r[0] for r in rows]),
            "asset": np.zeros(len(rows), dtype=np.int64), "assets": ("USDC",),
            "time": np.array([100 * (t + 1) for t in range(n_tx)]),
            "sender": np.array([who[r[1]] for r in first]), "n_accounts": len(names), "zero": who[bridges_zero],
            "names": pa.array(names), "hashes": pa.array(hashes)}


bridges_zero = "0x" + "00" * 20


class Joined(unittest.TestCase):
    def parts(self):
        carol, dan = "0x" + "33" * 20, "0x" + "44" * 20
        # on the first chain Alice is paid 10 and burns 10
        first = chain([bridges_zero, carol, ALICE], [(0, carol, ALICE, 10.0), (1, ALICE, bridges_zero, 10.0)],
                      ["0xa0", "0xa1"])
        # on the second chain 9.9 is minted to Bob, 0.1 to a fee account, and Bob pays Dan
        second = chain([bridges_zero, BOB, dan, carol],
                       [(0, carol, dan, 1.0), (1, carol, dan, 1.0), (2, bridges_zero, BOB, 9.9),
                        (2, bridges_zero, carol, 0.1), (3, BOB, dan, 9.9)], ["0xb0", "0xb1", "0xb2", "0xb3"])
        return {"ethereum": first, "base": second}

    def follow(self, w, rule):
        legs = ledger.Legs(w["tx"], w["asset"], w["src"], w["dst"], w["amount"], w["n_accounts"], 1)
        stop = np.zeros(w["n_accounts"], dtype=bool)
        seed = int(np.flatnonzero((legs.delta == 10.0) & (legs.key != w["zero"]))[0])
        trace = flow.Trace(legs, w["time"], w["sender"], stop, rule, "min", w["zero"],
                           through=w["through"], label=w["chain_of"])
        r = trace.run([(seed, 0)], 1)
        self.assertLess(flow.check(r, np.array([1.0])), 1e-9)
        return r

    def test_without_a_link_the_value_ends_at_the_zero_address(self):
        r = self.follow(cross.merge(self.parts()), "fifo")
        self.assertAlmostEqual(r["burned"][0], 1.0)

    def test_with_a_link_it_is_followed_to_the_other_chain(self):
        link = {"source": "ethereum", "destination": "base", "burn_hash": "0xA1", "mint_hash": "0xb2",
                "recipient": BOB, "amount": 10.0, "minted": 9.9}
        for rule in ("proportional", "fifo"):
            w = cross.merge(self.parts(), [link])
            self.assertEqual(w["linked"], [0])
            r = self.follow(w, rule)
            self.assertAlmostEqual(r["burned"][0], 0.0)
            self.assertAlmostEqual(r["ended"][0, 1], 1.0)          # all of it on the second chain
            self.assertAlmostEqual(r["arrived"][0, 2].sum(), 0.99)  # Bob, then Dan: the transit is not a step

    def test_a_link_without_its_transfers_is_not_placed(self):
        link = {"source": "ethereum", "destination": "base", "burn_hash": "0xa1", "mint_hash": "0xb2",
                "recipient": ALICE, "amount": 10.0, "minted": 9.9}
        self.assertEqual(cross.merge(self.parts(), [link])["linked"], [])


class CrossRunner(unittest.TestCase):
    def test_the_cross_study_runs_end_to_end(self):
        parts = Joined().parts()
        parts["arbitrum"] = chain([bridges_zero, ALICE, BOB], [(0, ALICE, BOB, 2000.0)], ["0xc0"])
        for c, w in parts.items():
            w["assets"] = ("USDC",)
        burn = {"source": "ethereum", "destination": "base", "version": 1, "nonce": 5, "sender": ALICE,
                "recipient": BOB, "amount": 10.0, "hash": "0xa1", "time": 200}
        paid = {"source": "ethereum", "destination": "base", "version": 1, "nonce": 5, "sender": ALICE,
                "recipient": BOB, "amount": 10.0, "fee": 0.1, "hash": "0xb2", "time": 300}
        here = os.getcwd()
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(sys, "argv", ["run_cross.py", "--first", "2026-12-01", "--days", "1"]), \
                mock.patch.multiple(run_cross, load=lambda c, args: parts[c], MINIMUM=1.0,
                                    events=lambda args: (dict(burns=[burn], mints=[paid], deposits=[], fills=[],
                                                             sent=[], received=[]), {}),
                                    notes=lambda args: {},
                                    log=lambda *a: None):
            os.chdir(d)
            try:
                run_cross.main()
                with open(os.path.join("results", "real_cross.json")) as f:
                    got = json.load(f)
            finally:
                os.chdir(here)
        self.assertEqual(got["links"]["pairs"], 1)
        self.assertEqual(got["meta"]["links_placed_in_the_joined_ledger"], 1)
        self.assertEqual(got["rule_on_bridge_events"]["right"], 0)     # sender and recipient differ
        self.assertEqual({r["seed_set"] for r in got["runs"]}, {"ethereum", "base", "arbitrum",
                                                              "arrivals over the bridge"})
        for r in got["runs"]:
            self.assertLess(r["conservation_error"], 1e-9)


if __name__ == "__main__":
    unittest.main()
