"""A FIFO ledger state kept on disk in shards, so it can be read and queried without loading it into memory.

  python3 store2.py init CKPT DIR [NSHARD]     split a FIFOCK1 checkpoint (default 64 equal ranges)
  python3 store2.py export DIR OUT|-           write the state as one FIFOCK1 file (- = uncompressed to stdout)
  python3 store2.py stat DIR
  python3 store2.py convert DIR gz|p           rewrite the output shards in another format
  python3 store2.py query DIR FILE              FIFO runs of the outputs in FILE ("txid:vout" lines), as the engine's --query

Outputs are sharded by ordinal range k; a tx record is keyed by its base (the ordinal of its first output, unique per
tx), so txs shard by base range in the same way.

Files: meta.json (header, output and tx shard lists, replaced last and atomically), o_LO_HI_G.gz + d_LO_HI_G.bin
(output records and the k's of outputs no longer live), t_LO_HI_G.gz (48-byte tx records with LO <= base < HI, gzip 1)
and u_LO_HI_G.bin (log of (base i64, live i32), the last entry for a base wins)."""
import bisect, gzip, json, os, struct, sys, zlib

MAG = b"FIFOCK1\0"

# ---- output shard formats ----
# "gz" (the default): the fixed records (k i64, value i64, rc i32,
# rc x source i32, rc x sats i64) through gzip level 1, file o_LO_HI_G.gz.
# "p": the same records cut into frames of about FRAME raw bytes; each frame stores its columns (k, value, rc, sources,
# sats) as byte planes (all first bytes, then all second bytes...), each column zlib level 1, file o_LO_HI_G.op. On a
# real shard at 383,749 (7.0M runs) it is 22.5% smaller than "gz" (40.2 vs 51.9 MB) and rebuilds byte-exact in numpy.
# A store's new shards take meta["out_fmt"] (absent = "gz"), so old shards keep their format until a rewrite.
FRAME = 8 << 20
PMAG = b"OCP1"
PHEAD = struct.Struct("<4sIQ5I")   # magic, outputs, runs, five compressed column lengths


def _np():
    import numpy
    return numpy


def _run_pos(np, off, rc, width, base_add):
    """Byte offset of every run's field: record start + base_add(rc) + width * (run index within the record)."""
    R = int(rc.sum())
    first = np.cumsum(rc) - rc
    return np.repeat(off + base_add, rc) + width * (np.arange(R, dtype=np.int64) - np.repeat(first, rc))


def _planes_out(np, b, pos, width):
    return b"".join(b[pos + j].tobytes() for j in range(width))


def encode_frame(raw, offs, rcs):
    np = _np()
    b = np.frombuffer(raw, dtype=np.uint8)
    off = np.asarray(offs, dtype=np.int64)
    rc = np.asarray(rcs, dtype=np.int64)
    cols = [_planes_out(np, b, off, 8), _planes_out(np, b, off + 8, 8), _planes_out(np, b, off + 16, 4),
            _planes_out(np, b, _run_pos(np, off, rc, 4, 20), 4),
            _planes_out(np, b, _run_pos(np, off, rc, 8, 20 + 4 * rc), 8)]
    z = [zlib.compress(c, 1) for c in cols]
    return PHEAD.pack(PMAG, len(off), int(rc.sum()), *[len(x) for x in z]) + b"".join(z)


def decode_frame(f):
    """Read one frame from f and return its fixed records as bytes, or None at the end of the file."""
    h = f.read(PHEAD.size)
    if not h:
        return None
    mag, N, R, *ln = PHEAD.unpack(h)
    assert mag == PMAG and len(h) == PHEAD.size, "bad frame header"
    np = _np()
    cols = [np.frombuffer(zlib.decompress(f.read(n)), dtype=np.uint8) for n in ln]
    rcp = cols[2].reshape(4, N)
    rc = (rcp[0].astype(np.int64) | rcp[1].astype(np.int64) << 8 | rcp[2].astype(np.int64) << 16
          | rcp[3].astype(np.int64) << 24)
    rc = rc.astype(np.int32).astype(np.int64)
    assert int(rc.sum()) == R, "frame run count"
    size = 20 * N + 12 * R
    off = np.cumsum(20 + 12 * rc) - (20 + 12 * rc)
    out = np.empty(size, dtype=np.uint8)
    for col, pos, w in ((cols[0], off, 8), (cols[1], off + 8, 8), (cols[2], off + 16, 4),
                        (cols[3], _run_pos(np, off, rc, 4, 20), 4), (cols[4], _run_pos(np, off, rc, 8, 20 + 4 * rc), 8)):
        p = col.reshape(w, -1)
        for j in range(w):
            out[pos + j] = p[j]
    return out.tobytes()


class PlaneWriter:
    """Write fixed records (the same bytes a gzip shard holds) as "p" frames."""

    def __init__(self, path):
        self.f = open(path, "wb")
        self.buf, self.offs, self.rcs = bytearray(), [], []

    def write(self, rec):
        self.offs.append(len(self.buf))
        self.rcs.append(struct.unpack_from("<i", rec, 16)[0])
        self.buf += rec
        if len(self.buf) >= FRAME:
            self.flush_frame()

    def flush_frame(self):
        if self.offs:
            self.f.write(encode_frame(bytes(self.buf), self.offs, self.rcs))
        self.buf, self.offs, self.rcs = bytearray(), [], []

    def close(self):
        self.flush_frame()
        self.f.flush()
        os.fsync(self.f.fileno())
        self.f.close()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def out_writer(path, fmt):
    return PlaneWriter(path) if fmt == "p" else gzip.open(path, "wb", compresslevel=1)


def out_name(lo, hi, g, fmt):
    return "o_%d_%d_%d.%s" % (lo, hi, g, "op" if fmt == "p" else "gz")


def shard_chunks(path, fmt):
    """The shard's fixed records as byte chunks (record boundaries may fall inside a chunk for "gz")."""
    if fmt == "p":
        with open(path, "rb") as f:
            while True:
                c = decode_frame(f)
                if c is None:
                    return
                yield c
    else:
        with gzip.open(path, "rb") as f:
            while True:
                c = f.read(1 << 24)
                if not c:
                    return
                yield c


def shard_records(path, fmt):
    """Every record of a shard file, dead or not, as (k, rc, rec)."""
    hd = struct.Struct("<qqi")
    b = b""
    for c in shard_chunks(path, fmt):
        b = b + c if b else c
        p = 0
        while p + 20 <= len(b):
            k, v, rc = hd.unpack_from(b, p)
            e = p + 20 + 12 * rc
            if e > len(b):
                break
            yield k, rc, b[p:e]
            p = e
        b = b[p:]
    assert not b, "%s: %d bytes left after the last record" % (path, len(b))


def opener(p):
    with open(p, "rb") as f:
        gz = f.read(2) == b"\x1f\x8b"
    return gzip.open(p, "rb") if gz else open(p, "rb")


def head(f):
    assert f.read(8) == MAG, "bad magic"
    nh, obase = struct.unpack("<qq", f.read(16))
    C = list(struct.unpack("<8q", f.read(64)))
    no, nt, nr = struct.unpack("<qqq", f.read(24))
    return nh, obase, C, no, nt, nr


def read_outputs(f, n):
    for _ in range(n):
        hd = f.read(20)
        k, v, rc = struct.unpack("<qqi", hd)
        yield k, rc, hd + f.read(rc * 12)


def tx_base(r):
    return struct.unpack_from("<q", r, 32)[0]


class Ckpt:
    def __init__(self, p):
        self.p = p
        with opener(p) as f:
            self.nh, self.obase, self.C, self.no, self.nt, self.nr = head(f)

    def outputs(self):
        with opener(self.p) as f:
            head(f)
            yield from read_outputs(f, self.no)

    def txs(self):
        with opener(self.p) as f:
            head(f)
            for _ in read_outputs(f, self.no):
                pass
            for _ in range(self.nt):
                yield f.read(48)


class Store:
    def __init__(self, d):
        self.d = d
        self.m = json.load(open(os.path.join(d, "meta.json")))
        m = self.m
        self.nh, self.obase, self.C, self.nt = m["nh"], m["obase"], m["C"], m["nt"]
        self.no = sum(s["n"] - s["dead_n"] for s in m["shards"])
        self.nr = sum(s["nr"] - s["dead_runs"] for s in m["shards"])

    def dead(self, s):
        if not s["dead_n"]:
            return set()
        b = open(os.path.join(self.d, s["dead"]), "rb").read()
        assert len(b) == 8 * s["dead_n"], "dead file %s length" % s["dead"]
        return set(struct.unpack("<%dq" % s["dead_n"], b))

    def upd(self, t):
        if not t["upd_n"]:
            return {}
        b = open(os.path.join(self.d, t["upd"]), "rb").read()
        assert len(b) == 12 * t["upd_n"], "log %s length" % t["upd"]
        return {bb: lv for bb, lv in struct.iter_unpack("<qi", b)}

    def outputs(self):
        # one decompress per shard, read in 16 MB pieces so a large shard does not set the memory peak
        for s in self.m["shards"]:
            dk = self.dead(s)
            n = 0
            for k, rc, rec in shard_records(os.path.join(self.d, s["file"]), s.get("fmt", "gz")):
                n += 1
                if k not in dk:
                    yield k, rc, rec
            assert n == s["n"], "shard %s: %d records, meta says %d" % (s["file"], n, s["n"])

    def tx_shard(self, t):
        u = self.upd(t)
        with gzip.open(os.path.join(self.d, t["file"]), "rb") as f:
            for _ in range(t["n"]):
                r = f.read(48)
                bb = tx_base(r)
                if bb in u:
                    if u[bb] <= 0:
                        continue
                    r = r[:44] + struct.pack("<i", u[bb])
                yield r

    def txs(self):
        for t in self.m["txshards"]:
            yield from self.tx_shard(t)


def open_state(p):
    """A FIFOCK1 file or a store2 directory."""
    return Store(p) if os.path.isdir(p) else Ckpt(p)


def write_meta(d, m):
    t = os.path.join(d, "meta.json.tmp")
    with open(t, "w") as f:
        json.dump(m, f, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.replace(t, os.path.join(d, "meta.json"))


def gc(d, m):
    keep = {"meta.json"} | {s[x] for s in m["shards"] for x in ("file", "dead")} \
        | {t[x] for t in m["txshards"] for x in ("file", "upd")}
    for n in os.listdir(d):
        if n not in keep and n[:2] in ("o_", "d_", "t_", "u_"):
            os.remove(os.path.join(d, n))


def sz(d, n):
    return os.path.getsize(os.path.join(d, n))


def new_out(lo, hi, g, fmt="gz"):
    s = {"lo": lo, "hi": hi, "file": out_name(lo, hi, g, fmt), "dead": "d_%d_%d_%d.bin" % (lo, hi, g),
         "n": 0, "nr": 0, "dead_n": 0, "dead_runs": 0, "bytes": 0, "dead_bytes": 0}
    if fmt != "gz":
        s["fmt"] = fmt
    return s


def new_tx(lo, hi, g):
    return {"lo": lo, "hi": hi, "file": "t_%d_%d_%d.gz" % (lo, hi, g), "upd": "u_%d_%d_%d.bin" % (lo, hi, g),
            "n": 0, "live": 0, "upd_n": 0}


def init(ck, d, ns):
    st = Ckpt(ck)
    os.makedirs(d)
    ob, g = st.obase, 0
    bounds = [i * ob // ns for i in range(ns)] + [ob]
    shards = [new_out(bounds[i], bounds[i + 1], g) for i in range(ns)]
    txsh = [new_tx(bounds[i], bounds[i + 1], g) for i in range(ns)]
    outs = [gzip.open(os.path.join(d, s["file"]), "wb", compresslevel=1) for s in shards]
    for k, rc, rec in st.outputs():
        i = bisect.bisect_right(bounds, k) - 1
        assert 0 <= i < ns and bounds[i] <= k < bounds[i + 1], "k %d outside [0, OBASE)" % k
        outs[i].write(rec)
        s = shards[i]
        s["n"] += 1; s["nr"] += rc; s["bytes"] += len(rec)
    for f in outs:
        f.close()
    tos = [gzip.open(os.path.join(d, t["file"]), "wb", compresslevel=1) for t in txsh]
    for r in st.txs():
        bb = tx_base(r)
        i = bisect.bisect_right(bounds, bb) - 1
        assert 0 <= i < ns and bounds[i] <= bb < bounds[i + 1], "tx base %d outside [0, OBASE)" % bb
        tos[i].write(r)
        txsh[i]["n"] += 1; txsh[i]["live"] += 1
    for f in tos:
        f.close()
    for s in shards:
        open(os.path.join(d, s["dead"]), "wb").close()
    for t in txsh:
        open(os.path.join(d, t["upd"]), "wb").close()
    assert sum(t["n"] for t in txsh) == st.nt and sum(s["n"] for s in shards) == st.no \
        and sum(s["nr"] for s in shards) == st.nr
    m = {"nh": st.nh, "obase": ob, "C": st.C, "nt": st.nt, "gen": 0, "shards": shards, "txshards": txsh,
         "log": [{"gen": 0, "from": ck, "height": st.nh - 1}]}
    write_meta(d, m)
    print("init %s: height %d, %d shards, live_out %d, runs %d, live_tx %d, %.1f MB on disk"
          % (d, st.nh - 1, ns, st.no, st.nr, st.nt, sum(sz(d, n) for n in os.listdir(d)) / 1e6))


def export(d, out):
    S = Store(d)
    f = sys.stdout.buffer if out == "-" else gzip.open(out + ".tmp", "wb", compresslevel=1)
    f.write(MAG + struct.pack("<qq", S.nh, S.obase) + struct.pack("<8q", *S.C) + struct.pack("<qqq", S.no, S.nt, S.nr))
    n = t = 0
    for k, rc, rec in S.outputs():
        f.write(rec); n += 1
    for r in S.txs():
        f.write(r); t += 1
    f.write(MAG)
    assert (n, t) == (S.no, S.nt), "export counts %d %d vs header %d %d" % (n, t, S.no, S.nt)
    if out != "-":
        f.close()
        os.replace(out + ".tmp", out)
    else:
        f.flush()


def convert(d, fmt):
    """Rewrite every output shard not already in fmt into fmt (dead records dropped on the way), set the store's
    out_fmt, and switch meta.json in one replace; the old files go only after that, so a crash leaves the old store."""
    assert fmt in ("gz", "p")
    S = Store(d)
    m = S.m
    g = m["gen"]
    before = sum(sz(d, s["file"]) for s in m["shards"])
    for s in m["shards"]:
        if s.get("fmt", "gz") == fmt:
            continue
        dk = S.dead(s)
        nf = out_name(s["lo"], s["hi"], g, fmt)
        assert nf != s["file"]
        n = nr = by = 0
        with out_writer(os.path.join(d, nf), fmt) as fo:
            for k, rc, rec in shard_records(os.path.join(d, s["file"]), s.get("fmt", "gz")):
                if k not in dk:
                    fo.write(rec); n += 1; nr += rc; by += len(rec)
        assert n == s["n"] - s["dead_n"] and nr == s["nr"] - s["dead_runs"], "convert counts %s" % s["file"]
        df = "d_%d_%d_%d_c.bin" % (s["lo"], s["hi"], g)
        open(os.path.join(d, df), "wb").close()
        s.update(file=nf, dead=df, n=n, nr=nr, bytes=by, dead_n=0, dead_runs=0, dead_bytes=0)
        if fmt == "gz":
            s.pop("fmt", None)
        else:
            s["fmt"] = fmt
    m["out_fmt"] = fmt
    m["log"].append({"gen": g, "height": m["nh"] - 1, "convert": fmt, "out_bytes_before": before})
    write_meta(d, m)
    gc(d, m)
    after = sum(sz(d, s["file"]) for s in m["shards"])
    print("convert to %s: output shards %.1f MB -> %.1f MB" % (fmt, before / 1e6, after / 1e6))


TXDT = [("id", "V32"), ("base", "<i8"), ("nout", "<i4"), ("live", "<i4")]


def query(d, qfile):
    """fifo_compact --query from the store's files, without loading the state: one "txid:vout" per line (display
    order) in, one JSON line per query out, the same lines the engine prints. The txids are looked up by one pass
    over the tx shards (keyed by base, not txid); then k = base + vout picks the output shards to read. It reads
    meta.json once."""
    np = _np()
    S = Store(d)
    qs = []
    for line in open(qfile):
        line = line.strip()
        if len(line) > 65 and line[64] == ":":
            qs.append((line[:64], int(line[65:])))
    want = {}
    for i, (tx, _) in enumerate(qs):
        want.setdefault(bytes.fromhex(tx)[::-1], []).append(i)
    pre = np.array([np.frombuffer(w[:8], "<u8")[0] for w in want], dtype="<u8")
    found = {}                                  # internal txid -> (base, nout)
    for t in S.m["txshards"]:
        raw = gzip.open(os.path.join(d, t["file"]), "rb").read()
        a = np.frombuffer(raw, dtype=TXDT)
        assert len(a) == t["n"], "tx shard %s: %d records, meta says %d" % (t["file"], len(a), t["n"])
        hit = np.nonzero(np.isin(np.frombuffer(raw, "<u8").reshape(-1, 6)[:, 0], pre))[0]
        if not len(hit):
            continue
        u = S.upd(t)
        for j in hit:
            r = a[j]
            idb = r["id"].tobytes()
            if idb not in want:
                continue
            lv = u.get(int(r["base"]), int(r["live"]))
            if lv > 0:
                found[idb] = (int(r["base"]), int(r["nout"]))
    keys = {}                                   # k -> query indexes
    for idb, (base, nout) in found.items():
        for i in want[idb]:
            if qs[i][1] < nout:
                keys.setdefault(base + qs[i][1], []).append(i)
    recs = {}
    for s in S.m["shards"]:
        ks = [k for k in keys if s["lo"] <= k < s["hi"]]
        if not ks:
            continue
        ks, dk = set(ks), S.dead(s)
        for k, rc, rec in shard_records(os.path.join(d, s["file"]), s.get("fmt", "gz")):
            if k in ks and k not in dk:
                recs[k] = rec
    res = [None] * len(qs)
    for k, ii in keys.items():
        if k in recs:
            for i in ii:
                res[i] = recs[k]
    for (tx, vout), rec in zip(qs, res):
        if rec is None:
            print('{"txid": "%s", "vout": %d, "live": false}' % (tx, vout))
            continue
        k, v, rc = struct.unpack_from("<qqi", rec)
        src = struct.unpack_from("<%di" % rc, rec, 20)
        sats = struct.unpack_from("<%dq" % rc, rec, 20 + 4 * rc)
        print('{"txid": "%s", "vout": %d, "live": true, "ordinal": %d, "value": %d, "nruns": %d, "runs": [%s], '
              '"runs_sum": %d}' % (tx, vout, k, v, rc, ", ".join("[%d, %d]" % r for r in zip(src, sats)), sum(sats)))
    print("query: store height %d, %d queries, %d live" % (S.nh - 1, len(qs), sum(r is not None for r in res)),
          file=sys.stderr)


def stat(d):
    S = Store(d)
    print("height %d live_out %d runs %d live_tx %d gen %d" % (S.nh - 1, S.no, S.nr, S.nt, S.m["gen"]))
    for s in S.m["shards"]:
        print("o %d-%d n %d dead %d (%.3f of bytes) %.1f MB" % (s["lo"], s["hi"], s["n"], s["dead_n"],
              s["dead_bytes"] / max(1, s["bytes"]), sz(d, s["file"]) / 1e6))
    for t in S.m["txshards"]:
        print("t %d-%d n %d live %d log %d %.1f MB" % (t["lo"], t["hi"], t["n"], t["live"], t["upd_n"],
              sz(d, t["file"]) / 1e6))


if __name__ == "__main__":
    c = sys.argv[1] if len(sys.argv) > 1 else ""
    if c == "init":
        init(sys.argv[2], sys.argv[3], int(sys.argv[4]) if len(sys.argv) > 4 else 64)
    elif c == "export":
        export(sys.argv[2], sys.argv[3])
    elif c == "stat":
        stat(sys.argv[2])
    elif c == "convert":
        convert(sys.argv[2], sys.argv[3])
    elif c == "query":
        query(sys.argv[2], sys.argv[3])
    else:
        raise SystemExit(__doc__)
