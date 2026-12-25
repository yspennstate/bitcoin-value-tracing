"""Read the event logs and memo fields the cross-chain study needs.

Circle's and Across's events are used only when their own contracts emit them,
so that another contract cannot pass off a look-alike event; look-alikes are
counted, not used.  LayerZero token events come from each token's own contract,
and count only where both ends and both token transfers agree.
"""
import binascii
import re

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.fs as fs
import pyarrow.parquet as pq

from realflow import bridges, data

# Circle's public contract addresses.  Burns are announced by the token
# messenger, arrivals by the message transmitter.
MESSENGERS = {
    "ethereum": ("0xbd3fa81b58ba92a82136038b25adec7066af3155", "0x28b5a0e9c621a5badaa536219b3a228c8168cf5d"),
    "arbitrum": ("0x19330d10d9cc8751218eaf51e8885d058642e08a", "0x28b5a0e9c621a5badaa536219b3a228c8168cf5d"),
    "base": ("0x1682ae6375c4e4a97e4b583bc394c861a46d8962", "0x28b5a0e9c621a5badaa536219b3a228c8168cf5d"),
}
TRANSMITTERS = {
    "ethereum": ("0x0a992d191deec32afe36203ad87d7d289a738f81", "0x81d40f21f12a8f0e3252bccb954d722d4c464b64"),
    "arbitrum": ("0xc30362313fbba5cf9163f0bb16a0e01f01a896ca", "0x81d40f21f12a8f0e3252bccb954d722d4c464b64"),
    "base": ("0xad09780d193884d503182ad4588450c416d6f9d4", "0x81d40f21f12a8f0e3252bccb954d722d4c464b64"),
}
# log tables: path, emitter, topic columns, data, transaction hash, time.  The
# layer-2 tables hold the topics in TOPIC1 (the event signature) to TOPIC4.
SONAR = ("ADDRESS", ("TOPIC1", "TOPIC2", "TOPIC3", "TOPIC4"), "DATA", "TRANSACTION_HASH", "TIMESTAMP")
LOGS = {
    "ethereum": ("v1.0/eth/logs", "address", ("topics",), "data", "transaction_hash", "block_timestamp"),
    "arbitrum": ("v1.1/sonarx/arbitrum/logs",) + SONAR,
    "base": ("v1.1/sonarx/base/logs",) + SONAR,
}
OUT_HEX = binascii.hexlify(b"OUT:").decode()
REFUND_HEX = binascii.hexlify(b"REFUND:").decode()
SWAP_HEX = binascii.hexlify(b"=:").decode()


def topic_list(value):
    """The topics of one log: a list, or one column per position with "None"
    where there is no topic."""
    return [v for v in value if v and v != "None"]


def cctp_events(chain, rows):
    """rows: (emitter, topics, data, hash, time).  Returns (burns, mints,
    number of matching events from other contracts)."""
    burns, mints, others = [], [], 0
    for emitter, topics, payload, tx_hash, time in rows:
        topics = topic_list(topics)
        if not topics or topics[0].lower() not in bridges.CCTP_TOPICS:
            continue
        burn = topics[0].lower() in (bridges.BURN_V1, bridges.BURN_V2)
        if emitter.lower() not in (MESSENGERS if burn else TRANSMITTERS)[chain]:
            others += 1
            continue
        event = bridges.cctp_event(chain, topics, payload)
        if event is None:
            continue
        kind, fields = event
        fields.update(hash=tx_hash.lower(), time=time)
        (burns if kind == "burn" else mints).append(fields)
    return burns, mints, others


def bridge_events(chain, rows):
    """rows as for cctp_events.  Returns the CCTP burns and mints, the Across
    deposits and fills, the LayerZero sends and arrivals, and the count of
    look-alike events from other contracts."""
    burns, mints, others = cctp_events(chain, rows)
    out = {"burns": burns, "mints": mints, "deposits": [], "fills": [], "sent": [], "received": [],
           "others": {"cctp": others, "across": 0}}
    for emitter, topics, payload, tx_hash, time in rows:
        topics = topic_list(topics)
        if not topics:
            continue
        name = topics[0].lower()
        if name in (bridges.ACROSS_DEPOSIT, bridges.ACROSS_FILL):
            if emitter.lower() != bridges.SPOKE_POOLS[chain]:
                out["others"]["across"] += 1
                continue
            event = bridges.across_event(chain, topics, payload)
        elif name in (bridges.OFT_SENT, bridges.OFT_RECEIVED):
            event = bridges.oft_event(chain, topics, payload)
        else:
            continue
        if event is None:
            continue
        kind, fields = event
        fields.update(hash=tx_hash.lower(), time=time, emitter=emitter.lower())
        out[{"deposit": "deposits", "fill": "fills"}.get(kind, kind)].append(fields)
    return out


def read_cctp(s3, chain, day):
    """One day of CCTP events of one chain."""
    return cctp_events(chain, read_rows(s3, chain, day, bridges.CCTP_TOPICS))


def read_bridges(s3, chain, day):
    """One day of the events of the three bridge protocols on one chain."""
    return bridge_events(chain, read_rows(s3, chain, day, bridges.BRIDGE_TOPICS))


def read_rows(s3, chain, day, signatures):
    """One day of the logs with one of these first topics, in time order:
    (emitter, topics, data, hash, time)."""
    table, emitter, topics, payload, tx_hash, time = LOGS[chain]
    signature = pa.array(signatures)

    def keep(t):
        first = t[topics[0]]
        if pa.types.is_list(first.type):
            first = pc.list_element(pc.if_else(pc.greater(pc.list_value_length(first), 0), first,
                                               pa.scalar([""], type=first.type)), 0)
        return pc.fill_null(pc.is_in(first, value_set=signature), False)

    t = data.read(s3, table, day, [emitter, payload, tx_hash, time] + list(topics), keep, evm=False)
    if len(topics) == 1:
        words = t[topics[0]].to_pylist()
    else:
        words = list(zip(*[t[c].to_pylist() for c in topics]))
    stamp = data.seconds(t[time].cast(pa.int64()).to_numpy()).tolist()
    columns = [t[c].to_pylist() for c in (emitter, payload, tx_hash)]
    # a set, because some days hold two copies of the export
    rows = {(e, tuple(topic_list(tp)), p, h, int(when)) for e, p, h, tp, when in zip(*columns, words, stamp)}
    return sorted(rows, key=lambda r: (r[4], r[3], r[2], r[1]))


def memo_records(chain, rows):
    """rows: (hash, time, raw bytes).  Records for bridges.memo_links."""
    out = []
    for tx_hash, time, raw in rows:
        memo = bridges.parse_memo(raw)
        if memo:
            out.append((chain, tx_hash, time, memo[0], memo[2]))
    return out


def bitcoin_memos(s3, day):
    """Transactions of one day with an OP_RETURN note."""
    path = data.ROOT + "v1.0/btc/transactions/date=" + day
    files = sorted(i.path for i in s3.get_file_info(fs.FileSelector(path)) if i.type == fs.FileType.File)
    if not files:
        raise IOError("no files under " + path)
    rows = []
    for name in files:
        f = pq.ParquetFile(s3.open_input_file(name), pre_buffer=True)
        for g in range(f.num_row_groups):
            t = f.read_row_group(g, columns=["txid", "block_timestamp", "outputs"])
            outputs = t["outputs"].combine_chunks()
            script = outputs.flatten().field("script_hex")
            at = np.flatnonzero(pc.fill_null(pc.starts_with(script, "6a"), False).to_numpy(zero_copy_only=False))
            if not len(at):
                continue
            owner = pc.list_parent_indices(outputs).to_numpy()[at]
            txid = t["txid"].take(pa.array(owner)).to_pylist()
            when = data.seconds(t["block_timestamp"].cast(pa.int64()).to_numpy())[owner].tolist()
            rows += [(h, int(w), bytes.fromhex(s)) for h, w, s in zip(txid, when, script.take(pa.array(at)).to_pylist())]
    return memo_records("bitcoin", rows)


def ethereum_memos(s3, day):
    """Transactions of one day whose input carries a swap or payout note."""
    def keep(t):
        text = t["input"]
        hit = pc.or_(pc.match_substring(text, OUT_HEX), pc.match_substring(text, REFUND_HEX))
        hit = pc.or_(hit, pc.match_substring(text, SWAP_HEX))
        return pc.fill_null(hit, False)

    t = data.read(s3, "v1.0/eth/transactions", day, ["hash", "block_timestamp", "input"], keep, evm=False)
    stamp = data.seconds(t["block_timestamp"].cast(pa.int64()).to_numpy()).tolist()
    seen, rows = set(), []
    for tx_hash, when, text in zip(t["hash"].to_pylist(), stamp, t["input"].to_pylist()):
        if tx_hash in seen:
            continue
        seen.add(tx_hash)
        body = text[2:] if text.startswith("0x") else text
        rows.append((tx_hash, int(when), bytes.fromhex(body[:len(body) // 2 * 2])))
    return memo_records("ethereum", rows)


def memo_bytes(text):
    """The notes of one XRP Ledger transaction: every run of hex digits in the
    field, read as bytes, and the field itself."""
    out = [text.encode()]
    for run in re.findall(r"[0-9A-Fa-f]{16,}", text):
        out.append(bytes.fromhex(run[:len(run) // 2 * 2]))
    return b" ".join(out)


def xrp_memos(s3, day):
    """Successful XRP Ledger transactions of one day that carry a note."""
    def keep(t):
        ok = pc.and_(pc.is_valid(t["MEMOS"]), pc.not_equal(t["MEMOS"], "None"))
        return pc.fill_null(pc.and_(ok, t["SUCCESS"]), False)

    columns = ["TRANSACTION_HASH", "TIMESTAMP", "MEMOS", "SUCCESS"]
    t = data.read(s3, "v1.1/sonarx/xrp/transactions", day, columns, keep, evm=False)
    stamp = data.seconds(t["TIMESTAMP"].cast(pa.int64()).to_numpy())
    if len(stamp) and stamp[0] < 10 ** 9:          # the ledger's epoch starts on 2000-01-01
        stamp = stamp + 946684800
    seen = {}
    for tx_hash, when, text in zip(t["TRANSACTION_HASH"].to_pylist(), stamp.tolist(), t["MEMOS"].to_pylist()):
        seen.setdefault(tx_hash, (tx_hash, int(when), memo_bytes(text)))
    return memo_records("xrp", seen.values())
