"""Per-block balance of the FIFO state against the subsidy. The engine stops a transaction's fee (its sats end there)
and gives each coinbase output one run of its own source for its whole value, subsidy plus fees, so the live sats of
block h's sources are subsidy(h) + fees h collected - fees later paid out of h's coins: not equal to the subsidy in
general. Exact cases: of the two duplicate coinbase pairs BIP30 covers (91,722/91,880 and 91,812/91,842), the
overwritten coinbase of each pair holds 0. The total difference from the issued subsidy is listed block by block.

  python3 subsidy_audit.py ORIGIN_NPY SRCMAP H

ORIGIN_NPY is the per-source file origin_mix.py writes for height H; SRCMAP is the file srcmap.py writes. Prints how
many blocks hold exactly their subsidy and lists the largest differences."""
import sys
import numpy as np

if len(sys.argv) != 4:
    sys.exit(__doc__)
tot = np.load(sys.argv[1])
b = np.fromfile(sys.argv[2], dtype="<u8").astype(np.int64)
H = int(sys.argv[3])
assert len(b) - 2 >= H, "the source map ends at height %d, before %d" % (len(b) - 2, H)
cs = np.concatenate([[0], np.cumsum(np.pad(tot, (0, max(0, int(b[H + 1]) - len(tot)))))])
eq = under = over = 0
odd = []
for h in range(H + 1):
    s, e = int(b[h]), int(b[h + 1])
    got = int(cs[e] - cs[s])
    sub = 5000000000 >> (h // 210000)
    if got == sub:
        eq += 1
    else:
        under += got < sub; over += got > sub
        odd.append((h, got - sub))
print("height %d: %d blocks; %d hold exactly their subsidy, %d less, %d more" % (H, eq + under + over, eq, under, over))
print("total short: %.8f BTC" % (-sum(x for _, x in odd) / 1e8))
for h, dlt in sorted(odd, key=lambda x: x[1])[:12]:
    print("  block %d: %+.8f BTC" % (h, dlt / 1e8))
