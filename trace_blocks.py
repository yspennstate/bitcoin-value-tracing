"""FIFO provenance of every coinbase output over the first blocks of the real chain, in plain Python.

  python trace_blocks.py BLOCKS_DIR LAST_HEIGHT [--out live.jsonl]

BLOCKS_DIR holds a node's blk*.dat files (with xor.dat if the node wrote one). Everything is kept in memory and every
block file is read whole, so this is for the early chain; engine/ holds the C programs for long ranges. It shares no code
with them.

Rule: every coinbase output is a source. A transaction lays the runs of its inputs end to end, its outputs take
consecutive stretches from the front, and the fee, which is what is left, stops. Zero-value outputs are not stored. A
coinbase whose transaction id is already live replaces the earlier outputs (the two BIP 30 cases).
"""
import argparse
import glob
import hashlib
import json
import os
import sys

MAGIC = bytes.fromhex("f9beb4d9")


def dsha(b):
    return hashlib.sha256(hashlib.sha256(b).digest()).digest()


def read_blocks(folder):
    """{block hash: (previous hash, raw block)} for every record in the blk files"""
    xor = os.path.join(folder, "xor.dat")
    key = open(xor, "rb").read() if os.path.exists(xor) else b""
    blocks = {}
    for path in sorted(glob.glob(os.path.join(folder, "blk*.dat"))):
        with open(path, "rb") as f:
            data = f.read()
        if any(key):
            n = len(data)
            pad = (key * (n // len(key) + 1))[:n]
            data = (int.from_bytes(data, "little") ^ int.from_bytes(pad, "little")).to_bytes(n, "little")
        at = 0
        while at + 8 <= len(data) and data[at : at + 4] == MAGIC:
            size = int.from_bytes(data[at + 4 : at + 8], "little")
            raw = data[at + 8 : at + 8 + size]
            if len(raw) < size:
                break
            blocks[dsha(raw[:80])] = (raw[4:36], raw)
            at += 8 + size
    return blocks


def best_chain(blocks):
    """raw blocks in height order, from the genesis block to the tip with the most blocks (enough for the early chain)"""
    height = {bytes(32): -1}
    for h in blocks:
        todo = []
        while h not in height and h in blocks:
            todo.append(h)
            h = blocks[h][0]
        if h in height:
            for x in reversed(todo):
                height[x] = height[h] + 1
                h = x
    tip = max((h for h in height if h in blocks), key=height.get)
    chain = []
    while tip in blocks:
        chain.append(blocks[tip][1])
        tip = blocks[tip][0]
    return chain[::-1]


def varint(b, at):
    n = b[at]
    if n < 0xFD:
        return n, at + 1
    width = {0xFD: 2, 0xFE: 4, 0xFF: 8}[n]
    return int.from_bytes(b[at + 1 : at + 1 + width], "little"), at + 1 + width


def transactions(raw):
    """(txid, [(previous txid, index)], [values]) for each transaction of a block; a coinbase has no inputs"""
    count, at = varint(raw, 80)
    for number in range(count):
        start = at
        at += 4
        witness = raw[at] == 0 and raw[at + 1] != 0
        if witness:
            at += 2
        body = at
        ins, outs = [], []
        n, at = varint(raw, at)
        for _ in range(n):
            ins.append((raw[at : at + 32], int.from_bytes(raw[at + 32 : at + 36], "little")))
            size, at = varint(raw, at + 36)
            at += size + 4
        m, at = varint(raw, at)
        for _ in range(m):
            outs.append(int.from_bytes(raw[at : at + 8], "little"))
            size, at = varint(raw, at + 8)
            at += size
        end = at
        if witness:
            for _ in range(n):
                items, at = varint(raw, at)
                for _ in range(items):
                    size, at = varint(raw, at)
                    at += size
        stripped = raw[start : start + 4] + raw[body:end] + raw[at : at + 4]
        at += 4
        yield dsha(stripped), ([] if number == 0 else ins), outs


def fifo_chain(chain, last):
    """{(txid, vout): (value, [(height, coinbase output, units), ...])} of the live outputs after block `last`"""
    if last >= len(chain):
        raise ValueError("the block files reach height %d only" % (len(chain) - 1))
    live = {}
    for height in range(last + 1):
        for txid, ins, outs in transactions(chain[height]):
            if ins:
                line = []
                for i in ins:
                    if i in live:  # an input spending a zero-value output is not in the table and adds nothing
                        for h, v, n in live.pop(i)[1]:
                            if line and line[-1][0] == h and line[-1][1] == v:
                                line[-1][2] += n
                            else:
                                line.append([h, v, n])
                pos = 0
                left = line[0][2] if line else 0
                for vout, value in enumerate(outs):
                    if not value:
                        continue
                    runs, need = [], value
                    while need:
                        n = min(need, left)
                        runs.append((line[pos][0], line[pos][1], n))
                        need -= n
                        left -= n
                        if not left and pos + 1 < len(line):
                            pos += 1
                            left = line[pos][2]
                        elif not left and need:
                            raise ValueError("outputs exceed inputs at height %d" % height)
                    live[(txid, vout)] = (value, runs)
            else:
                # the earlier outputs of a repeated coinbase id are lost
                for key in [k for k in ((txid, v) for v in range(len(outs))) if k in live]:
                    del live[key]
                for vout, value in enumerate(outs):
                    if value:
                        live[(txid, vout)] = (value, [(height, vout, value)])
    return live


def lines(live):
    """one dict per live output, transaction id written the usual way round"""
    for (txid, vout), (value, runs) in live.items():
        yield {"txid": txid[::-1].hex(), "vout": vout, "value": value, "runs": [list(r) for r in runs]}


def main():
    ap = argparse.ArgumentParser(description="FIFO provenance over the first blocks of the chain.")
    ap.add_argument("blocks_dir")
    ap.add_argument("last_height", type=int)
    ap.add_argument("--out", help="write one JSON line per unspent output")
    args = ap.parse_args()
    live = fifo_chain(best_chain(read_blocks(args.blocks_dir)), args.last_height)
    runs = sum(len(r) for _, r in live.values())
    total = sum(v for v, _ in live.values())
    print("height %d: %d unspent outputs, %d runs, %.8f BTC" % (args.last_height, len(live), runs, total / 1e8))
    if args.out:
        with open(args.out, "w", encoding="utf-8", newline="\n") as f:
            for row in lines(live):
                f.write(json.dumps(row) + "\n")


if __name__ == "__main__":
    sys.exit(main())
