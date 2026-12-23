"""Height-ordered locations of the most-work chain in a Bitcoin Core blocks directory.

    python3 chain_index.py BLOCKS_DIR out.bin out.json

Reads only the 80-byte header of every block in every blk*.dat file (de-XORed with xor.dat when present), keeps
hash -> (prev, bits, file, offset, length), and picks the chain with the most cumulative proof of work from genesis,
so stale blocks are left out. Needs a node whose block files are complete back to genesis (not pruned).

out.bin: one 16-byte record per height, little-endian (u32 blk file number, u32 offset of the block bytes, u32 length,
u32 reserved). out.json: tip height, tip hash, XOR key, blocks directory, number of headers indexed.
"""
import hashlib, json, os, struct, sys

MAGIC = bytes.fromhex("f9beb4d9")
GENESIS = "000000000019d6689c085ae165831e934ff763ae46a2a6c172b3f1b60a8ce26f"


def dsha(b):
    return hashlib.sha256(hashlib.sha256(b).digest()).digest()


class Xor:
    def __init__(self, blocks):
        p = os.path.join(blocks, "xor.dat")
        self.key = open(p, "rb").read() if os.path.exists(p) else b"\0" * 8

    def read(self, f, off, n):
        f.seek(off)
        data = f.read(n)
        if not any(self.key) or not data:
            return data
        k = self.key[off % 8:] + self.key[:off % 8]
        ks = (k * (len(data) // 8 + 1))[:len(data)]
        return (int.from_bytes(data, "little") ^ int.from_bytes(ks, "little")).to_bytes(len(data), "little")


def target(bits):
    return (bits & 0xFFFFFF) << (8 * ((bits >> 24) - 3))


def index_files(blocks, x):
    """hash -> (prev, bits, file, offset of the block, length)."""
    idx = {}
    for name in sorted(n for n in os.listdir(blocks) if n.startswith("blk") and n.endswith(".dat")):
        path = os.path.join(blocks, name)
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            off = 0
            while off + 88 <= size:
                rec = x.read(f, off, 88)
                if rec[:4] != MAGIC:
                    break   # zero padding at the end of a preallocated file
                n = struct.unpack("<I", rec[4:8])[0]
                hdr = rec[8:88]
                h = dsha(hdr)[::-1].hex()
                idx[h] = (hdr[4:36][::-1].hex(), struct.unpack("<I", hdr[72:76])[0], path, off + 8, n)
                off += 8 + n
    return idx


def main_chain(idx):
    """Heights 0..tip of the most-work chain from genesis, as a list of hashes."""
    if GENESIS not in idx:
        sys.exit("genesis block not found: the blocks directory must hold the chain from height 0 (no pruning)")
    kids = {}
    for h, (prev, *_r) in idx.items():
        kids.setdefault(prev, []).append(h)
    work, best, stack = {GENESIS: 2 ** 256 // (target(idx[GENESIS][1]) + 1)}, GENESIS, [GENESIS]
    while stack:
        h = stack.pop()
        for c in kids.get(h, []):
            work[c] = work[h] + 2 ** 256 // (target(idx[c][1]) + 1)
            if work[c] > work[best]:
                best = c
            stack.append(c)
    chain = []
    while best != "00" * 32:
        chain.append(best)
        best = idx[best][0] if best != GENESIS else "00" * 32
    return chain[::-1]


def main():
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    blocks, out_bin, out_json = sys.argv[1:]
    x = Xor(blocks)
    idx = index_files(blocks, x)
    chain = main_chain(idx)
    with open(out_bin + ".tmp", "wb") as f:
        for h in chain:
            prev, bits, path, off, n = idx[h]
            fno = int(os.path.basename(path)[3:8])
            f.write(struct.pack("<IIII", fno, off, n, 0))
    os.replace(out_bin + ".tmp", out_bin)
    with open(out_json, "w") as f:
        json.dump(dict(tip=len(chain) - 1, tip_hash=chain[-1], xor=x.key.hex(), blocks=os.path.abspath(blocks),
                       indexed=len(idx)), f, indent=1)
    print(f"{len(idx)} headers, chain 0-{len(chain) - 1}, tip {chain[-1]}")


if __name__ == "__main__":
    main()
