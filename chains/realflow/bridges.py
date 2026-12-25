"""Find value that left one chain and arrived on another, from public records only.

Two kinds of exact link and one rule of thumb.

Memo links.  Exchange protocols that swap coins between chains write a short
text into the transaction: "=:ASSET:ADDRESS" asks for a swap, "OUT:<hash>" on
the paying transaction names the transaction it answers.  The hash makes the
link exact.

Circle's transfer protocol (CCTP) burns USDC on one chain and mints it on
another.  Version 1 numbers each message, so the burn and the mint share
(source chain, number).  Version 2 numbers are not in the burn record, so a mint
is matched to the earliest unused burn with the same source chain, destination
chain, sender, recipient and amount.

The rule of thumb (same address on both chains, nearly the same amount, a short
delay) is what is left when there is no protocol record.  score() measures how
often it agrees with the exact links, and shift_control() how often it finds a
partner when the arrival times are moved by a day, where no true partner can be.
"""
import bisect
import re

import numpy as np


# ---------------------------------------------------------------- Keccak-256
def _rol(value, n):
    return ((value << n) | (value >> (64 - n))) & 0xffffffffffffffff if n else value


def _permute(lanes):
    r = 1
    for _ in range(24):
        c = [lanes[x][0] ^ lanes[x][1] ^ lanes[x][2] ^ lanes[x][3] ^ lanes[x][4] for x in range(5)]
        d = [c[(x + 4) % 5] ^ _rol(c[(x + 1) % 5], 1) for x in range(5)]
        lanes = [[lanes[x][y] ^ d[x] for y in range(5)] for x in range(5)]
        x, y, current = 1, 0, lanes[1][0]
        for t in range(24):
            x, y = y, (2 * x + 3 * y) % 5
            current, lanes[x][y] = lanes[x][y], _rol(current, (t + 1) * (t + 2) // 2 % 64)
        for y in range(5):
            row = [lanes[x][y] for x in range(5)]
            for x in range(5):
                lanes[x][y] = row[x] ^ (~row[(x + 1) % 5] & row[(x + 2) % 5] & 0xffffffffffffffff)
        for j in range(7):
            r = ((r << 1) ^ ((r >> 7) * 0x71)) % 256
            if r & 2:
                lanes[0][0] ^= 1 << ((1 << j) - 1)
    return lanes


def keccak256(data):
    """The hash Ethereum uses for event signatures (not the NIST SHA-3)."""
    rate = 136
    data = bytearray(data)
    data.append(0x01)
    data.extend(b"\x00" * (-len(data) % rate))
    data[-1] |= 0x80
    lanes = [[0] * 5 for _ in range(5)]
    for start in range(0, len(data), rate):
        block = data[start:start + rate]
        for i in range(rate // 8):
            lanes[i % 5][i // 5] ^= int.from_bytes(block[8 * i:8 * i + 8], "little")
        lanes = _permute(lanes)
    return b"".join(lanes[i % 5][i // 5].to_bytes(8, "little") for i in range(4))


def topic(signature):
    return "0x" + keccak256(signature.encode()).hex()


# ---------------------------------------------------------------- memos
OUTBOUND = re.compile(rb"(OUT|REFUND):([0-9A-Fa-f]{64})")
SWAP = re.compile(rb"(?:=|SWAP|s):([A-Za-z0-9.\-/~]{1,60}):([A-Za-z0-9]{25,100})")


def parse_memo(raw):
    """(kind, asset asked for, destination or answered hash) of a memo found
    anywhere in raw bytes, or None.  kind is "out", "refund" or "swap"."""
    found = OUTBOUND.search(raw)
    if found:
        return found.group(1).decode().lower(), None, found.group(2).decode().lower()
    found = SWAP.search(raw)
    if found:
        return "swap", found.group(1).decode(), found.group(2).decode()
    return None


def memo_links(records):
    """records: (chain, hash, time, kind, target) for every memo transaction.
    An "out" or "refund" record is linked to the record of another chain whose
    hash it names.  Returns (source record, paying record, kind) triples."""
    by_hash = {}
    for r in records:
        by_hash.setdefault(plain(r[1]), []).append(r)
    links = []
    for r in records:
        if r[3] not in ("out", "refund"):
            continue
        for source in by_hash.get(r[4], ()):
            if source[0] != r[0] and source[3] == "swap":
                links.append((source, r, r[3]))
                break
    return links


def plain(h):
    """A transaction hash as lower-case hex without 0x."""
    h = h.lower()
    return h[2:] if h.startswith("0x") else h


# ---------------------------------------------------------------- CCTP
DOMAINS = {0: "ethereum", 3: "arbitrum", 6: "base"}
USDC = {"ethereum": "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48",
        "arbitrum": "0xaf88d065e77c8cc2239327c5edb3a432268e5831",
        "base": "0x833589fcd6edb6e08f4c7c32d4f71b54bda02913"}
BURN_V1 = topic("DepositForBurn(uint64,address,uint256,address,bytes32,uint32,bytes32,bytes32)")
BURN_V2 = topic("DepositForBurn(address,uint256,address,bytes32,uint32,bytes32,bytes32,uint256,uint32,bytes)")
MINT_V1 = topic("MessageReceived(address,uint32,uint64,bytes32,bytes)")
MINT_V2 = topic("MessageReceived(address,uint32,bytes32,bytes32,uint32,bytes)")
CCTP_TOPICS = (BURN_V1, BURN_V2, MINT_V1, MINT_V2)


def _words(data):
    data = data[2:] if data.startswith("0x") else data
    return [data[i:i + 64] for i in range(0, len(data), 64)]


def _address(word):
    return "0x" + word[-40:].lower()


def cctp_event(chain, topics, data):
    """One log as ("burn" | "mint", fields), or None if it is another event or
    is not about the USDC of this chain.  topics: list of 0x words."""
    if not topics:
        return None
    name, words = topics[0].lower(), _words(data)
    if name in (BURN_V1, BURN_V2):
        v1 = name == BURN_V1
        if len(topics) < 4 or len(words) < 3:
            return None
        if _address(topics[2 if v1 else 1]) != USDC[chain]:
            return None
        other = DOMAINS.get(int(words[2], 16))
        return "burn", {"version": 1 if v1 else 2, "source": chain, "destination": other,
                        "nonce": int(topics[1], 16) if v1 else None,
                        "sender": _address(topics[3 if v1 else 2]), "recipient": _address(words[1]),
                        "amount": int(words[0], 16) / 1e6}
    if name in (MINT_V1, MINT_V2):
        if len(words) < 4:
            return None
        v1 = name == MINT_V1
        at = int(words[2], 16) // 32            # where the message body starts
        length = int(words[at], 16)
        body = "".join(words[at + 1:])[:2 * length]
        # version (4 bytes), burn token, recipient, amount, sender; version 2 adds fees
        if length < 132:
            return None
        parts = [body[8 + 64 * i:72 + 64 * i] for i in range(4)]
        source = DOMAINS.get(int(words[0], 16))
        if source is None or _address(parts[0]) != USDC[source]:
            return None
        fee = int(body[8 + 64 * 5:72 + 64 * 5], 16) / 1e6 if not v1 and len(body) >= 392 else 0.0
        return "mint", {"version": 1 if v1 else 2, "source": source, "destination": chain,
                        "nonce": int(topics[2], 16) if v1 else None,
                        "sender": _address(parts[3]), "recipient": _address(parts[1]),
                        "amount": int(parts[2], 16) / 1e6, "fee": fee}
    return None


def match_cctp(burns, mints):
    """Pairs (burn number, mint number).  Each event is used at most once; a
    mint is never matched to a later burn."""
    def key(e):
        if e["version"] == 1:
            return (1, e["source"], e["nonce"])
        return (2, e["source"], e["destination"], e["sender"], e["recipient"], round(e["amount"] * 1e6))

    waiting = {}
    for i in sorted(range(len(burns)), key=lambda i: burns[i]["time"]):
        waiting.setdefault(key(burns[i]), []).append(i)
    pairs = []
    for j in sorted(range(len(mints)), key=lambda j: mints[j]["time"]):
        queue = waiting.get(key(mints[j]))
        if queue and burns[queue[0]]["time"] <= mints[j]["time"] + 5:   # block clocks differ by seconds
            pairs.append((queue.pop(0), j))
    return pairs


# ---------------------------------------------------------------- Across and LayerZero
# Across: a deposit on one chain is paid out on another by a relayer, and both
# events carry the origin chain and the deposit number.  LayerZero token
# transfers (OFT, which includes Stargate and USDT0): both events carry one
# message identifier.
CHAIN_IDS = {1: "ethereum", 42161: "arbitrum", 8453: "base"}
ENDPOINTS = {30101: "ethereum", 30110: "arbitrum", 30184: "base"}
SPOKE_POOLS = {"ethereum": "0x5c7bcd6e7de5423a257d81b442095a1a6ced35c5",
               "arbitrum": "0xe35e9842fceaca96570b734083f4a58e8f7c5f2a",
               "base": "0x09aea4b2242abc8bb4bb78d537a67a245a7bec64"}
STABLE = {("ethereum", USDC["ethereum"]): "USDC", ("arbitrum", USDC["arbitrum"]): "USDC",
          ("base", USDC["base"]): "USDC",
          ("ethereum", "0xdac17f958d2ee523a2206206994597c13d831ec7"): "USDT",
          ("arbitrum", "0xfd086bc7cd5c481dcc9c85ebe478a1c0b69fcbb9"): "USDT"}
ACROSS_DEPOSIT = topic("FundsDeposited(bytes32,bytes32,uint256,uint256,uint256,uint256,uint32,uint32,uint32,"
                       "bytes32,bytes32,bytes32,bytes)")
ACROSS_FILL = topic("FilledRelay(bytes32,bytes32,uint256,uint256,uint256,uint256,uint256,uint32,uint32,"
                    "bytes32,bytes32,bytes32,bytes32,bytes32,(bytes32,bytes32,uint256,uint8))")
OFT_SENT = topic("OFTSent(bytes32,uint32,address,uint256,uint256)")
OFT_RECEIVED = topic("OFTReceived(bytes32,uint32,address,uint256)")
BRIDGE_TOPICS = CCTP_TOPICS + (ACROSS_DEPOSIT, ACROSS_FILL, OFT_SENT, OFT_RECEIVED)


def across_event(chain, topics, data):
    """One log of a spoke pool as ("deposit" | "fill", fields) or None.  "asset"
    is set only where both ends are the same stablecoin that is followed."""
    name, words = topics[0].lower(), _words(data)
    if len(topics) < 4:
        return None
    if name == ACROSS_DEPOSIT and len(words) >= 8:
        other = CHAIN_IDS.get(int(topics[1], 16))
        asset = STABLE.get((chain, _address(words[0])))
        if asset != STABLE.get((other, _address(words[1]))):
            asset = None
        return "deposit", {"source": chain, "destination": other, "number": int(topics[2], 16),
                           "sender": _address(topics[3]), "recipient": _address(words[7]), "asset": asset,
                           "amount": int(words[2], 16) / 1e6}
    if name == ACROSS_FILL and len(words) >= 14:
        source = CHAIN_IDS.get(int(topics[1], 16))
        asset = STABLE.get((chain, _address(words[1])))
        if asset != STABLE.get((source, _address(words[0]))):
            asset = None
        return "fill", {"source": source, "destination": chain, "number": int(topics[2], 16),
                        "recipient": _address(words[11]), "asset": asset, "amount": int(words[13], 16) / 1e6}
    return None


def oft_event(chain, topics, data):
    """One log as ("sent" | "received", fields) or None.  Amounts are read as
    six-decimal; a token with other decimals will not match any transfer."""
    name, words = topics[0].lower(), _words(data)
    if len(topics) < 3:
        return None
    if name == OFT_SENT and len(words) >= 3:
        return "sent", {"source": chain, "destination": ENDPOINTS.get(int(words[0], 16)), "number": topics[1].lower(),
                        "sender": _address(topics[2]), "amount": int(words[1], 16) / 1e6}
    if name == OFT_RECEIVED and len(words) >= 2:
        return "received", {"source": ENDPOINTS.get(int(words[0], 16)), "destination": chain,
                            "number": topics[1].lower(), "recipient": _address(topics[2]),
                            "amount": int(words[1], 16) / 1e6}
    return None


def match_numbered(sends, arrivals):
    """Pairs (send number, arrival number) with the same source chain,
    destination chain and number.  Each event is used once, and an arrival more
    than 5 seconds before its send is not matched."""
    waiting = {}
    for i in sorted(range(len(sends)), key=lambda i: sends[i]["time"]):
        e = sends[i]
        waiting.setdefault((e["source"], e["destination"], e["number"]), []).append(i)
    pairs = []
    for j in sorted(range(len(arrivals)), key=lambda j: arrivals[j]["time"]):
        e = arrivals[j]
        queue = waiting.get((e["source"], e["destination"], e["number"]))
        if queue and sends[queue[0]]["time"] <= e["time"] + 5:
            pairs.append((queue.pop(0), j))
    return pairs


# ---------------------------------------------------------------- the rule of thumb
def heuristic(sends, arrivals, tolerance=0.005, window=1800):
    """sends: (chain, account, amount, time) leaving, arrivals: the same arriving.
    A send is matched to the earliest unused arrival to the same account on
    another chain, within `window` seconds after it, of at most its amount and
    at least 1 - tolerance of it.  Returns (send number, arrival number)."""
    index = {}
    for j, (chain, account, amount, t) in enumerate(arrivals):
        index.setdefault(account, []).append((t, j))
    for queue in index.values():
        queue.sort()
    used, pairs = set(), []
    for i in sorted(range(len(sends)), key=lambda i: sends[i][3]):
        chain, account, amount, t = sends[i]
        queue = index.get(account, ())
        for k in range(bisect.bisect_left(queue, (t, -1)), len(queue)):
            when, j = queue[k]
            if when > t + window:
                break
            other, _, got, _ = arrivals[j]
            if j not in used and other != chain and amount * (1 - tolerance) <= got <= amount * (1 + 1e-9):
                used.add(j)
                pairs.append((i, j))
                break
    return pairs


def score(found, truth):
    """Precision and recall of the pairs found against the exact ones."""
    found, truth = set(found), set(truth)
    right = len(found & truth)
    return {"found": len(found), "exact": len(truth), "right": right,
            "precision": right / len(found) if found else float("nan"),
            "recall": right / len(truth) if truth else float("nan")}


def shift_control(sends, arrivals, shift=86400, tolerance=0.005, window=1800):
    """The number of partners the rule finds when every arrival is moved later by
    `shift` seconds, so that no partner found can be the true one."""
    moved = [(c, a, v, t + shift) for c, a, v, t in arrivals]
    return len(heuristic(sends, moved, tolerance, window))


# ---------------------------------------------------------------- shared addresses
def shared(senders):
    """senders: chain -> set of addresses that sent a transaction there.  Counts
    only: how many addresses each pair of chains has in common."""
    names = sorted(senders)
    out = []
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            both = len(senders[a] & senders[b])
            out.append({"chains": [a, b], "senders": [len(senders[a]), len(senders[b])], "both": both,
                        "share_of_smaller": both / max(1, min(len(senders[a]), len(senders[b])))})
    return out


def percentiles(values, points=(10, 50, 90)):
    values = np.asarray(values, dtype=float)
    return {str(p): float(np.percentile(values, p)) for p in points} if len(values) else {}
