"""Source ids to coinbase outputs. The engine numbers every coinbase output in chain order (zero-value ones too), so
source s is output s - start[h] of block h's coinbase, where start[h] is the number of coinbase outputs before block h.
This reads only each block's coinbase from the blk files and writes OUT (u64 start[h] for h = 0..last+1).

  python3 srcmap.py CHAIN_JSON CHAIN_BIN OUT [LAST]

CHAIN_JSON and CHAIN_BIN are the two files chain_index.py writes; LAST defaults to the tip."""
import json, os, struct, sys
from array import array

if len(sys.argv) not in (4, 5):
    sys.exit(__doc__)
cj = json.load(open(sys.argv[1]))
key = bytes.fromhex(cj["xor"])
last = int(sys.argv[4]) if len(sys.argv) > 4 else int(cj["tip"])
loc = open(sys.argv[2], "rb").read()


def varint(b, p):
    x = b[p]
    if x < 0xfd: return x, p + 1
    if x == 0xfd: return struct.unpack_from("<H", b, p + 1)[0], p + 3
    if x == 0xfe: return struct.unpack_from("<I", b, p + 1)[0], p + 5
    return struct.unpack_from("<Q", b, p + 1)[0], p + 9


fds = {}
start = array("Q", [0])
for h in range(last + 1):
    fno, off, ln, _ = struct.unpack_from("<4I", loc, 16 * h)
    if fno not in fds:
        fds[fno] = os.open(os.path.join(cj["blocks"], f"blk{fno:05d}.dat"), os.O_RDONLY)
    n = min(ln, 4096)
    raw = os.pread(fds[fno], n, off)
    b = bytes(raw[i] ^ key[(off + i) % 8] for i in range(n))
    p = 80
    _, p = varint(b, p)          # tx count
    p += 4                       # version
    if b[p] == 0 and b[p + 1] == 1:
        p += 2                   # segwit marker and flag
    nin, p = varint(b, p)
    assert nin == 1, (h, nin)
    p += 36
    sl, p = varint(b, p); p += sl + 4
    nout, p = varint(b, p)
    start.append(start[-1] + nout)
open(sys.argv[3], "wb").write(start.tobytes())
print(json.dumps({"last": last, "sources": start[-1], "file": sys.argv[3]}))
