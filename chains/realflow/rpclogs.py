"""Token transfer logs of a chain from a public JSON-RPC node, no key.

    python -m realflow.rpclogs tron --hours 72 --out scratch/tron.parquet

Used where AWS Public Blockchain Data has no event logs.  A free node keeps only
recent history, so the window is the last --hours before the run.  Requests are
paced and backed off.  Each range answer is checked to lie inside its range; a
range that cannot be read ends the file at the block before it (the manifest
says so), so a file never has holes.  Block times are read every ANCHOR blocks
and interpolated in between.
"""
import argparse
import hashlib
import json
import pathlib
import time
import urllib.error
import urllib.request

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from realflow import data

TRANSFER = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
ANCHOR = 2000
AGENT = "ledger-study/1.0"
# token contract -> (asset number, decimals); public protocol constants
SOURCES = {
    # the node gives Tron accounts and contracts in their 20-byte form
    "tron": {"url": "https://tron-evm-rpc.publicnode.com", "assets": ("USDT",),
             "tokens": {"0xa614f803b6fd780986a42c78ec9c7f77e6ded13c": (0, 6)}},
    "polygon": {"url": "https://polygon-bor-rpc.publicnode.com", "assets": ("USDC", "USDT"),
                "tokens": {"0x3c499c542cef5e3811e1192ce70d8cc03d5c3359": (0, 6),
                           "0xc2132d05d31c914a87c6611c10748aeb04b58e8f": (1, 6)}},
    "optimism": {"url": "https://mainnet.optimism.io", "assets": ("USDC", "USDT"),
                 "tokens": {"0x0b2c639c533813f4aa9d7837caf62653d097ff85": (0, 6),
                            "0x94b008aa00579c1307b0ef2c499ad98a8ce58e58": (1, 6)}},
    "avalanche": {"url": "https://avalanche-c-chain-rpc.publicnode.com", "assets": ("USDC", "USDT"),
                  "tokens": {"0xb97ef9ef8734c71904d8002f8b6bc66dd9c48a6e": (0, 6),
                             "0x9702230a8ea53601f5cd2dc00fdbc13d4df4a8c7": (1, 6)}},
}


class TooLarge(Exception):
    pass


def call(url, method, params, tries=9, sleep=time.sleep):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    wait = 2.0
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, body, {"Content-Type": "application/json", "User-Agent": AGENT})
            answer = json.loads(urllib.request.urlopen(req, timeout=60).read())
        except (urllib.error.URLError, TimeoutError, ConnectionError, ValueError) as e:
            answer = {"error": {"message": "%s %s" % (type(e).__name__, e)}}
        if answer.get("result") is not None:
            return answer["result"]
        message = str(answer.get("error"))
        if any(s in message.lower() for s in ("too large", "response size", "more than", "block range")):
            raise TooLarge(message)
        if attempt == tries - 1:
            raise IOError("%s failed: %s" % (method, message[:200]))
        sleep(wait)
        wait = min(wait * 2, 60.0)


def logs(url, tokens, first, last):
    """Transfer logs of blocks first..last, halving the range if the node says
    the answer is too large."""
    try:
        got = call(url, "eth_getLogs", [{"address": sorted(tokens), "topics": [TRANSFER],
                                          "fromBlock": hex(first), "toBlock": hex(last)}])
    except TooLarge:
        if first == last:
            raise
        mid = (first + last) // 2
        return logs(url, tokens, first, mid) + logs(url, tokens, mid + 1, last)
    for row in got:
        if not first <= int(row["blockNumber"], 16) <= last or row.get("removed"):
            raise IOError("a log outside blocks %d..%d, or removed" % (first, last))
    return got


def rows(found, tokens):
    """Columns of the Transfer logs.  A log with another number of indexed
    fields (a different event under the same signature) is left out."""
    out = {"block": [], "log_index": [], "hash": [], "asset": [], "src": [], "dst": [], "amount": []}
    for row in found:
        topics = row["topics"]
        if len(topics) != 3 or len(row["data"]) < 66:
            continue
        asset, decimals = tokens[row["address"].lower()]
        out["block"].append(int(row["blockNumber"], 16))
        out["log_index"].append(int(row["logIndex"], 16))
        out["hash"].append(row["transactionHash"])
        out["asset"].append(asset)
        out["src"].append("0x" + topics[1][-40:].lower())
        out["dst"].append("0x" + topics[2][-40:].lower())
        out["amount"].append(int(row["data"][2:66], 16) / 10 ** decimals)
    return out


SCHEMA = pa.schema([("block", pa.int64()), ("log_index", pa.int64()), ("hash", pa.string()), ("asset", pa.int8()),
                    ("src", pa.string()), ("dst", pa.string()), ("amount", pa.float64()), ("time", pa.int64())])


def block_time(url, n):
    return int(call(url, "eth_getBlockByNumber", [hex(n), False])["timestamp"], 16)


def fetch(chain, hours, out, step=20, pause=0.3, log=print):
    source = SOURCES[chain]
    url, tokens = source["url"], source["tokens"]
    for address, (_, decimals) in tokens.items():
        got = int(call(url, "eth_call", [{"to": address, "data": "0x313ce567"}, "latest"]), 16)
        if got != decimals:
            raise ValueError("%s has %d decimals, expected %d" % (address, got, decimals))
        symbol = bytes.fromhex(call(url, "eth_call", [{"to": address, "data": "0x95d89b41"}, "latest"])[2:])
        log(chain, address, "symbol", symbol[64:].rstrip(b"\0").decode("utf-8", "replace"), flush=True)
    head = int(call(url, "eth_blockNumber", []), 16) - 100
    per_second = 10000 / (block_time(url, head) - block_time(url, head - 10000))
    first = head - int(hours * 3600 * per_second) + 1
    anchors = sorted(set(range(first, head + 1, ANCHOR)) | {head})
    stamps = []
    for n in anchors:
        stamps.append(block_time(url, n))
        time.sleep(pause)
    log("%s blocks %d..%d, %.2f blocks a second" % (chain, first, head, per_second), flush=True)
    path = pathlib.Path(out)
    path.parent.mkdir(parents=True, exist_ok=True)
    writer = pq.ParquetWriter(path, SCHEMA)
    batch, total, requests = [], 0, 0

    def flush():
        cols = rows(batch, tokens)
        cols["time"] = np.rint(np.interp(cols["block"], anchors, stamps)).astype(np.int64)
        writer.write_table(pa.table(cols, schema=SCHEMA))
        return len(cols["block"])

    done, stopped = first - 1, None
    for lo in range(first, head + 1, step):
        try:
            batch.extend(logs(url, tokens, lo, min(lo + step - 1, head)))
        except (IOError, TooLarge) as e:
            stopped = str(e)[:200]
            log("stopped at block %d: %s" % (lo, stopped), flush=True)
            break
        done = min(lo + step - 1, head)
        requests += 1
        if len(batch) > 200000:
            total += flush()
            batch = []
        if requests % 250 == 0:
            log("%s %d requests, at block %d, %d transfers" % (chain, requests, lo, total + len(batch)), flush=True)
        time.sleep(pause)
    total += flush()
    writer.close()
    manifest = {"chain": chain, "source": url, "method": "eth_getLogs Transfer", "tokens": sorted(tokens),
                "first_block": first, "last_block": done, "first_time": int(stamps[0]),
                "last_time": int(round(np.interp(done, anchors, stamps))), "requests": requests, "rows": total,
                "stopped_early": stopped,
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
    path.with_suffix(".manifest.json").write_text(json.dumps(manifest, indent=1))
    log("wrote", str(path), total, "rows", flush=True)
    return manifest


def window(chain, path, log=print):
    """Same result as data.window, from a fetched file."""
    t = pq.read_table(path)
    order = np.lexsort((t["log_index"].to_numpy(), t["block"].to_numpy()))
    t = t.take(pa.array(order)).combine_chunks()
    t = data.unique(t.select(SCHEMA.names), "rpc " + chain).combine_chunks()
    order = np.lexsort((t["log_index"].to_numpy(), t["block"].to_numpy()))
    return assemble(t.take(pa.array(order)))


def assemble(t):
    """Arrays for the trace.  The logs carry no transaction sender, so the payer
    of a transaction's first followed transfer stands in for it."""
    n = len(t)
    ids, n_accounts, zero = data.number_accounts([t["src"].combine_chunks(), t["dst"].combine_chunks()])
    codes = t["hash"].combine_chunks().dictionary_encode().indices.to_numpy(zero_copy_only=False)
    _, first_row, tx = np.unique(codes, return_index=True, return_inverse=True)
    rank = np.empty(len(first_row), dtype=np.int64)
    rank[np.argsort(first_row, kind="stable")] = np.arange(len(first_row))
    tx = rank[tx]
    start = np.sort(first_row)
    stamp = t["time"].to_numpy()
    first_day = stamp[start] < stamp[start[0]] + min(86400, max(1, (stamp[-1] - stamp[0]) // 4))
    src = ids[:n]
    return dict(src=src, dst=ids[n:], sender=src[start], tx=tx, asset=t["asset"].to_numpy().astype(np.int64),
                amount=t["amount"].to_numpy(), time=stamp[start], n_accounts=n_accounts, zero=zero,
                first_day_tx=int(first_day.sum()), hashes=t["hash"].combine_chunks().take(pa.array(start)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("chain", choices=sorted(SOURCES))
    ap.add_argument("--hours", type=float, required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--pause", type=float, default=0.3)
    args = ap.parse_args()
    fetch(args.chain, args.hours, args.out, pause=args.pause)


if __name__ == "__main__":
    main()
