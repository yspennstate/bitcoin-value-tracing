"""Where the live coins came from: the sats of every live output, summed per FIFO source (a coinbase output), at the
store's height. Writes origin_src_H.npy (int64 sats per source id) and prints the live sats by the block their source
was mined in (10,000-block buckets and halving eras), using the source map that srcblock.py reads.

  python3 origin_mix.py STORE_DIR SRCMAP [OUT_DIR]

STORE_DIR is a store2.py store, SRCMAP the file srcmap.py writes; origin_src_H.npy goes to OUT_DIR (default: the
current directory). Checks: runs counted = the store's run count; sats summed = the live values."""
import os, sys, time
import numpy as np

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
import store2

if len(sys.argv) not in (3, 4):
    sys.exit(__doc__)
d, SRCMAP = sys.argv[1], sys.argv[2]
OUT = sys.argv[3] if len(sys.argv) > 3 else "."
S = store2.Store(d)
H = S.nh - 1
t0 = time.time()
tot = np.zeros(int(np.fromfile(SRCMAP, dtype="<u8")[-1]) + 1, dtype=np.int64)   # one slot per coinbase output
nruns = nouts = vsum = 0
for s in S.m["shards"]:
    dk = S.dead(s)
    dka = np.fromiter(dk, dtype=np.int64, count=len(dk)) if dk else None
    raw = b"".join(store2.shard_chunks(os.path.join(d, s["file"]), s.get("fmt", "gz")))
    if not raw:
        continue
    offs, rcl, p, mv = [], [], 0, memoryview(raw)
    while p < len(raw):                          # the one per-record loop: header walk
        rc = int.from_bytes(mv[p + 16:p + 20], "little", signed=True)
        offs.append(p); rcl.append(rc)
        p += 20 + 12 * rc
    assert p == len(raw) and len(offs) == s["n"], "shard %s: %d records, meta says %d" % (s["file"], len(offs), s["n"])
    bu = np.frombuffer(raw, dtype=np.uint8)
    off = np.array(offs, dtype=np.int64); rcs = np.array(rcl, dtype=np.int64)
    ks = bu[off[:, None] + np.arange(8)].copy().view("<i8").ravel()
    live = np.ones(len(ks), dtype=bool) if dka is None else ~np.isin(ks, dka)
    vals = bu[off[:, None] + 8 + np.arange(8)].copy().view("<i8").ravel()
    vsum += int(vals[live].sum())
    cr = np.cumsum(rcs)
    a = 0
    while a < len(off):                          # slices of about 4M runs keep the index arrays small
        e = int(np.searchsorted(cr, (cr[a - 1] if a else 0) + (4 << 20), side="right"))
        e = max(e, a + 1)
        o, r, lv = off[a:e], rcs[a:e], live[a:e]
        if r.sum():
            ps = store2._run_pos(np, o, r, 4, 20)
            pl = store2._run_pos(np, o, r, 8, 20 + 4 * r)
            src = bu[ps[:, None] + np.arange(4)].copy().view("<i4").ravel()
            sat = bu[pl[:, None] + np.arange(8)].copy().view("<i8").ravel()
            keep = np.repeat(lv, r)
            src, sat = src[keep], sat[keep]
            if len(src):
                assert src.min() >= 0, "negative source in shard %s" % s["file"]
                np.add.at(tot, src, sat)
            nruns += len(src)
        a = e
    nouts += int(live.sum())
T = int(tot.sum())
print("height %d: %d live outputs, %d runs, %d sats in %.0f s" % (H, nouts, nruns, T, time.time() - t0))
issued = sum(min(max(H + 1 - 210000 * e, 0), 210000) * (5000000000 >> e) for e in range(33))
ok = nouts == S.no and nruns == S.nr and T == vsum
print("store live_out %d runs %d; runs sum to the live values (%d) -> %s" % (S.no, S.nr, vsum, "EQUAL" if ok else "DIFFERENT"))
print("subsidy issued through %d: %d sats; live total is %.8f BTC less%s" % (H, issued, (issued - T) / 1e8,
      " (100 BTC of it are the two coinbases overwritten by their BIP30 duplicates, blocks 91,722 and 91,812; "
      "subsidy_audit.py lists the rest by block)" if H >= 91880 else " (subsidy_audit.py lists it by block)"))
np.save(os.path.join(OUT, "origin_src_%d.npy" % H), tot[:max(1, int(np.nonzero(tot)[0].max()) + 1)])

# source -> block height
b = np.fromfile(SRCMAP, dtype="<u8").astype(np.int64)
Hs, Ss, Ns = np.arange(len(b) - 1), b[:-1], np.diff(b)
ids = np.nonzero(tot)[0]
i = np.searchsorted(Ss, ids, side="right") - 1
mapped = (i >= 0) & (ids < Ss[np.maximum(i, 0)] + Ns[np.maximum(i, 0)])
hgt = np.where(mapped, Hs[np.maximum(i, 0)], -1)
w = tot[ids]
T = w.sum()
print("mapped to a block: %.2f%% of live sats (%d of %d sources with live sats)" % (100 * w[mapped].sum() / T, mapped.sum(), len(ids)))
print("\nlive sats by the era their coins were mined (FIFO), height %d:" % H)
for lo, hi, name in [(210000 * e, 210000 * (e + 1), "era %d, %g BTC (%d-%d)" % (e + 1, 50 / 2 ** e, 210000 * e, 210000 * (e + 1) - 1))
                     for e in range(H // 210000 + 1)]:
    m = mapped & (hgt >= lo) & (hgt < hi)
    print("  %-28s %6.2f%%  %16.8f BTC" % (name, 100 * w[m].sum() / T, w[m].sum() / 1e8))
print("  %-28s %6.2f%%  %16.8f BTC" % ("not mapped yet", 100 * w[~mapped].sum() / T, w[~mapped].sum() / 1e8))
print("\nby 10,000 blocks (share of live sats):")
for lo in range(0, H + 1, 10000):
    m = mapped & (hgt >= lo) & (hgt < lo + 10000)
    print("  %6d-%6d %6.2f%%" % (lo, min(lo + 9999, H), 100 * w[m].sum() / T))
