"""First-in-first-out trace of every satoshi to the coinbase output that created it (Sections 2 and 3).

Input: files <start height>.npz, one per evenly spaced block range, with the transactions of the range in chain order:
  height, n_in, n_out, fee        per transaction (amounts in satoshis)
  txid                            per transaction, 64 bits of the transaction identifier
  prev_k, prev_v                  per input: identifier of the spent transaction (64 bits) and output index
  out_val                         per output
Output: fifo_full.json, one row every 10,000 blocks (unspent outputs, runs, coinbase outputs, transactions, inputs
with no recorded output, repeated identifiers, percentiles of runs per output).

Settings (environment): F_IN input pattern (default shards/*.npz), F_OUT output folder (default .),
F_NPART and F_IPART to label one part of the coinbase outputs out of F_NPART, F_LAST last block,
F_RAM_STOP_GB memory limit, F_BUDGET_S time limit.
"""
import glob, json, os, sys, time
try:
    import resource
except ImportError:
    resource = None
import numpy as np

try:
    from numba import njit
except ImportError:                      # runs, slowly, without numba
    def njit(*a, **k):
        if a and callable(a[0]):
            return a[0]
        return lambda f: f

T0 = time.time()
BUDGET = float(os.environ.get("F_BUDGET_S", "40500"))
RAM_STOP_GB = float(os.environ.get("F_RAM_STOP_GB", "25"))
LAST = int(os.environ.get("F_LAST", "999999999"))
OUT = os.environ.get("F_OUT", ".")
IN_GLOB = os.environ.get("F_IN", "shards/*.npz")
SHRINK_EACH = os.environ.get("F_SHRINK_EACH") == "1"
HOLD_FORCE = os.environ.get("F_HOLD_FORCE") == "1"            # tests: hold every table until 0.9
SPILL_FORCE = os.environ.get("F_SPILL_FORCE") == "1"          # tests: always grow the arena through disk
HOLD_LOAD = float(os.environ.get("F_HOLD_LOAD", "0.9"))      # a table that cannot grow may fill to this load
SHRINK_MULT = float(os.environ.get("F_SHRINK_MULT", "1.6"))
NPART = int(os.environ.get("F_NPART", "1")); IPART = int(os.environ.get("F_IPART", "0"))

def say(*a):
    print(f"[{time.time()-T0:8.1f}s]", *a, flush=True)

def rss_gb():
    try:
        with open("/proc/self/status") as f:
            for ln in f:
                if ln.startswith("VmRSS:"):
                    return int(ln.split()[1]) / 1048576
    except OSError:
        pass
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1048576 if resource else 0.0

def fits(extra_bytes):
    return rss_gb() + extra_bytes / 2 ** 30 < RAM_STOP_GB

@njit
def hslot(key, mask):
    h = np.uint64(key) * np.uint64(0x9E3779B97F4A7C15)
    return np.int64((h >> np.uint64(17)) & np.uint64(mask))

@njit
def hfind(keys, key, mask):
    i = hslot(key, mask)
    while True:
        k = keys[i]
        if k == key:
            return i
        if k == -1:
            return -1
        i = (i + 1) & mask

@njit
def hput(keys, key, mask):
    i = hslot(key, mask)
    while True:
        k = keys[i]
        if k == key or k == -1:
            return i
        i = (i + 1) & mask

@njit
def hdel_out(keys, a1, a2, a3, i, mask):
    # backward-shift delete for the output table (key, value, run start, run count)
    keys[i] = -1
    j = i
    while True:
        j = (j + 1) & mask
        k = keys[j]
        if k == -1:
            return
        h = hslot(k, mask)
        if (j > i and (h <= i or h > j)) or (j < i and (h <= i and h > j)):
            keys[i] = k; a1[i] = a1[j]; a2[i] = a2[j]; a3[i] = a3[j]
            keys[j] = -1
            i = j

@njit
def run_shard(t0, H, TX, NI, NO, FE, PK, PV, OV, IS, OS, obase0,
              tk, tb, tn, tr, tmask, ok, ov, ors, orc, omask,
              rs, rl, rtop, gs, gl, C, npart, ipart):
    # C: 0 nsrc 1 live_out 2 live_runs 3 missing 4 value_mismatch 5 dup_outputs 6 txs 7 in_runs 8 ntx_entries
    for t in range(t0, len(H)):
        ob = obase0 + OS[t]
        nout = NO[t]
        if NI[t] == 0:                                         # coinbase
            e = hfind(tk, TX[t], tmask)
            if e >= 0:                                         # BIP30 duplicate: the earlier outputs die
                for j in range(tn[e]):
                    s = hfind(ok, tb[e] + j, omask)
                    if s >= 0:
                        C[5] += 1; C[1] -= 1; C[2] -= orc[s]
                        hdel_out(ok, ov, ors, orc, s, omask)
            if rtop[0] + nout > len(rs):
                return 2, t
            stored = 0
            for j in range(nout):
                v = OV[OS[t] + j]
                if v > 0:
                    s = hput(ok, ob + j, omask)
                    ok[s] = ob + j; ov[s] = v; ors[s] = rtop[0]; orc[s] = 1
                    rs[rtop[0]] = C[0] if C[0] % npart == ipart else -1
                    rl[rtop[0]] = v; rtop[0] += 1
                    C[1] += 1; C[2] += 1; stored += 1
                C[0] += 1
            if stored > 0:
                if e < 0:
                    e = hput(tk, TX[t], tmask); C[8] += 1
                tk[e] = TX[t]; tb[e] = ob; tn[e] = nout; tr[e] = stored
            elif e >= 0:
                hdel_out(tk, tb, tn, tr, e, tmask); C[8] -= 1
            C[6] += 1
            continue
        # phase 1: size the gathered runs without touching state
        need = 0
        for i in range(IS[t], IS[t] + NI[t]):
            e = hfind(tk, PK[i], tmask)
            if e >= 0 and PV[i] < tn[e]:
                s = hfind(ok, tb[e] + PV[i], omask)
                if s >= 0:
                    need += orc[s]
        if need > len(gs):
            return 1, t
        if rtop[0] + need + nout > len(rs):
            return 2, t
        # phase 2: pop inputs, gather runs (coalesce at input joins)
        V = 0; g = 0
        for i in range(IS[t], IS[t] + NI[t]):
            e = hfind(tk, PK[i], tmask)
            s = -1
            if e >= 0 and PV[i] < tn[e]:
                s = hfind(ok, tb[e] + PV[i], omask)
            if s < 0:
                C[3] += 1
                continue
            V += ov[s]
            a = ors[s]; n = orc[s]
            for q in range(n):
                src = rs[a + q]; ln = rl[a + q]
                if g > 0 and gs[g - 1] == src:
                    gl[g - 1] += ln
                else:
                    gs[g] = src; gl[g] = ln; g += 1
            C[1] -= 1; C[2] -= n
            hdel_out(ok, ov, ors, orc, s, omask)
            tr[e] -= 1
            if tr[e] == 0:
                # drop the transaction entry (backward shift on the tx table)
                hdel_out(tk, tb, tn, tr, e, tmask); C[8] -= 1
        C[7] += g
        osum = 0
        for j in range(nout):
            osum += OV[OS[t] + j]
        if V != osum + FE[t]:
            C[4] += 1
        C[6] += 1
        if V <= 0:
            continue
        # phase 3: cut outputs in order; the fee slice (last) is dropped
        k = 0; off = 0; stored = 0
        for j in range(nout):
            v = OV[OS[t] + j]
            if v <= 0:
                continue
            start = rtop[0]; cnt = 0; rem = v
            while rem > 0 and k < g:
                take = gl[k] - off
                if take > rem:
                    take = rem
                if cnt > 0 and rs[start + cnt - 1] == gs[k]:
                    rl[start + cnt - 1] += take
                else:
                    rs[start + cnt] = gs[k]; rl[start + cnt] = take; cnt += 1
                rem -= take; off += take
                if off == gl[k]:
                    k += 1; off = 0
            rtop[0] += cnt
            s = hput(ok, ob + j, omask)
            ok[s] = ob + j; ov[s] = v; ors[s] = start; orc[s] = cnt
            C[1] += 1; C[2] += cnt; stored += 1
        if stored > 0:
            e = hput(tk, TX[t], tmask)
            if tk[e] == -1:
                C[8] += 1
            else:
                C[5] += 1                                      # txid64 already live: earlier outputs orphaned
            tk[e] = TX[t]; tb[e] = ob; tn[e] = nout; tr[e] = stored
    return 0, len(H)

@njit
def compact(ok, ors, orc, rs, rl, rs2, rl2):
    top = 0
    for s in range(len(ok)):
        if ok[s] != -1:
            a = ors[s]; n = orc[s]
            for q in range(n):
                rs2[top + q] = rs[a + q]; rl2[top + q] = rl[a + q]
            ors[s] = top; top += n
    return top

@njit
def compact_tag(ok, ors, orc, rs, rl, end):
    # in place, no scratch: each live block's first source is parked in ors and replaced by -(slot+2) (real sources
    # are >= -1); one sweep then slides every tagged block left over space already freed
    for s in range(len(ok)):
        if ok[s] != -1 and orc[s] > 0:
            a = ors[s]; ors[s] = rs[a]; rs[a] = -(s + 2)
    top = 0; p = 0
    while p < end:
        v = rs[p]
        if v <= -2:
            s = -v - 2; n = orc[s]
            rs[top] = ors[s]; rl[top] = rl[p]
            for q in range(1, n):
                rs[top + q] = rs[p + q]; rl[top + q] = rl[p + q]
            ors[s] = top; top += n; p += n
        else:
            p += 1
    return top

@njit
def own_counts(ok, ors, orc, rs, out):
    n = 0
    for s in range(len(ok)):
        if ok[s] != -1:
            c = 0
            for q in range(orc[s]):
                if rs[ors[s] + q] >= 0:
                    c += 1
            if c > 0:
                out[n] = c; n += 1
    return n

def own_row(outt, rs, live):
    cnt = np.zeros(max(1, live), np.int32)
    n = own_counts(outt.k, outt.a2, outt.a3, rs, cnt)
    c = cnt[:n]
    return dict(own_runs=int(c.sum()), own_outputs=int(n),
                own=dict(mean=round(float(c.mean()), 3) if n else None,
                         p99=int(np.percentile(c, 99)) if n else None, max=int(c.max()) if n else None))

@njit
def rehash4(ok, a1, a2, a3, nk, b1, b2, b3, nmask):
    for s in range(len(ok)):
        k = ok[s]
        if k != -1:
            i = hput(nk, k, nmask)
            nk[i] = k; b1[i] = a1[s]; b2[i] = a2[s]; b3[i] = a3[s]

@njit
def live_counts(ok, orc, out):
    n = 0
    for s in range(len(ok)):
        if ok[s] != -1 and orc[s] > 0:              # an output cut past its inputs keeps its value, no runs
            out[n] = orc[s]; n += 1
    return n

def shrink(outt, rs, rl, rtop, rcap, live, head):
    # give back arena the tables need: compact in place, then keep live * 1.6 + head (the grow rule's size)
    ncap = int(live * SHRINK_MULT) + head
    if ncap >= rcap * (1.0 if SHRINK_EACH else 0.9):
        return rs, rl, rcap
    rtop[0] = compact_tag(outt.k, outt.a2, outt.a3, rs, rl, int(rtop[0]))
    rs2 = rs[:ncap].copy(); rl2 = rl[:ncap].copy()
    say(f"arena shrunk: live runs {live}, cap {rcap} -> {ncap}")
    return rs2, rl2, ncap

class Table:
    def __init__(self, bits, dt2):
        self.bits = bits; self.mask = (1 << bits) - 1
        self.k = np.full(1 << bits, -1, np.int64)
        self.a1 = np.zeros(1 << bits, np.int64)
        self.a2 = np.zeros(1 << bits, dt2)
        self.a3 = np.zeros(1 << bits, np.int32)
        self.n = 0
    def grow(self):
        b = self.bits + 1
        nk = np.full(1 << b, -1, np.int64)
        b1 = np.zeros(1 << b, self.a1.dtype); b2 = np.zeros(1 << b, self.a2.dtype); b3 = np.zeros(1 << b, self.a3.dtype)
        rehash4(self.k, self.a1, self.a2, self.a3, nk, b1, b2, b3, (1 << b) - 1)
        self.k, self.a1, self.a2, self.a3 = nk, b1, b2, b3
        self.bits = b; self.mask = (1 << b) - 1

def shard_files():
    by = {}
    for f in glob.glob(IN_GLOB, recursive=True):
        b = os.path.basename(f)[:-4]
        if b.isdigit():
            by.setdefault(int(b), f)
    return [by[k] for k in sorted(by)]

def main():
    files = shard_files()
    say(f"{len(files)} shards found, first {files[:1]}, last {files[-1:]}")
    outt = Table(int(os.environ.get("F_OBITS", "24")), np.int64)     # out id -> value, run start, run count
    txt = Table(int(os.environ.get("F_TBITS", "23")), np.int32)      # txid64 -> out base, n_out, live outputs
    rcap = int(float(os.environ.get("F_RCAP", "6e7")))
    rs = np.zeros(rcap, np.int32); rl = np.zeros(rcap, np.int64); rtop = np.zeros(1, np.int64)
    gcap = int(float(os.environ.get("F_GCAP", "4e6")))
    gs = np.zeros(gcap, np.int32); gl = np.zeros(gcap, np.int64)
    C = np.zeros(9, np.int64)
    obase = 0; rows = []; stop = None; last_h = -1
    for fi, f in enumerate(files):
        z = np.load(f)
        H = z["height"]
        if len(H) and H[0] > LAST:
            break
        NI = z["n_in"].astype(np.int64); NO = z["n_out"].astype(np.int64)
        IS = np.r_[0, np.cumsum(NI)[:-1]].astype(np.int64); OS = np.r_[0, np.cumsum(NO)[:-1]].astype(np.int64)
        TX = z["txid"].view(np.int64) if z["txid"].dtype == np.uint64 else z["txid"].astype(np.int64)
        PK = z["prev_k"].view(np.int64) if z["prev_k"].dtype == np.uint64 else z["prev_k"].astype(np.int64)
        PV = z["prev_v"].astype(np.int64); OV = z["out_val"].astype(np.int64); FE = z["fee"].astype(np.int64)
        H = H.astype(np.int64)
        # capacity: tables stay under 0.75 load for the worst case of this shard; never allocate past the guard
        while (C[1] + int(NO.sum())) > 0.75 * (outt.mask + 1):
            if not fits((outt.mask + 1) * 2 * 28):
                rs, rl, rcap = shrink(outt, rs, rl, rtop, rcap, int(C[2]), 2 * int(NO.sum()) + 2 * gcap)
            if (HOLD_FORCE or not fits((outt.mask + 1) * 2 * 28)) and (C[1] + int(NO.sum())) <= HOLD_LOAD * (outt.mask + 1):
                say(f"outt held at load {(C[1] + int(NO.sum())) / (outt.mask + 1):.3f} (grow does not fit)"); break
            if not fits((outt.mask + 1) * 2 * 28):
                stop = f"RAM guard: out table grow to 2^{outt.bits + 1} at block {int(H[0])}"; break
            outt.grow(); say(f"out table -> 2^{outt.bits}, rss {rss_gb():.1f} GB")
        while stop is None and (C[8] + len(H)) > 0.75 * (txt.mask + 1):
            if not fits((txt.mask + 1) * 2 * 24):
                rs, rl, rcap = shrink(outt, rs, rl, rtop, rcap, int(C[2]), 2 * int(NO.sum()) + 2 * gcap)
            if (HOLD_FORCE or not fits((txt.mask + 1) * 2 * 24)) and (C[8] + len(H)) <= HOLD_LOAD * (txt.mask + 1):
                say(f"txt held at load {(C[8] + len(H)) / (txt.mask + 1):.3f} (grow does not fit)"); break
            if not fits((txt.mask + 1) * 2 * 24):
                stop = f"RAM guard: tx table grow to 2^{txt.bits + 1} at block {int(H[0])}"; break
            txt.grow(); say(f"tx table -> 2^{txt.bits}, rss {rss_gb():.1f} GB")
        if stop:
            break
        if SHRINK_EACH:
            rs, rl, rcap = shrink(outt, rs, rl, rtop, rcap, int(C[2]), 2 * int(NO.sum()) + 2 * gcap)
        t = 0
        while True:
            st, t = run_shard(t, H, TX, NI, NO, FE, PK, PV, OV, IS, OS, obase,
                              txt.k, txt.a1, txt.a2, txt.a3, txt.mask,
                              outt.k, outt.a1, outt.a2, outt.a3, outt.mask,
                              rs, rl, rtop, gs, gl, C, NPART, IPART)
            if st == 0:
                break
            if st == 1:
                gcap *= 2; gs = np.zeros(gcap, np.int32); gl = np.zeros(gcap, np.int64)
                say(f"gather buffer -> {gcap}")
            else:
                live = int(C[2])
                head = 2 * int(NO.sum()) + 2 * gcap
                if live * 1.25 + head < rcap:                # a squeeze frees a fifth or more: compact in place
                    rtop[0] = compact_tag(outt.k, outt.a2, outt.a3, rs, rl, int(rtop[0]))
                    how = "in place"
                else:
                    ncap = max(rcap, int(live * 1.6) + head)
                    if fits(ncap * 12) and not SPILL_FORCE:
                        rs2 = np.zeros(ncap, np.int32); rl2 = np.zeros(ncap, np.int64)
                        rtop[0] = compact(outt.k, outt.a2, outt.a3, rs, rl, rs2, rl2)
                        rs, rl, rcap = rs2, rl2, ncap
                        del rs2, rl2
                        how = "grown"
                    elif fits((ncap - rcap) * 12):
                        # old and new arenas do not fit side by side: compact in place, park the live prefix on
                        # disk, free the old arena, then read the prefix straight into the new one (peak = new only)
                        top = int(compact_tag(outt.k, outt.a2, outt.a3, rs, rl, int(rtop[0])))
                        sp = os.environ.get("F_SPILL", "/tmp")
                        with open(sp + "/arena_rs.bin", "wb") as fh:
                            rs[:top].tofile(fh)
                        with open(sp + "/arena_rl.bin", "wb") as fh:
                            rl[:top].tofile(fh)
                        del rs, rl
                        rs = np.zeros(ncap, np.int32); rl = np.zeros(ncap, np.int64)
                        for nm, arr in (("rs", rs), ("rl", rl)):
                            with open(sp + f"/arena_{nm}.bin", "rb") as fh:
                                if fh.readinto(memoryview(arr[:top]).cast("B")) != arr[:top].nbytes:
                                    raise RuntimeError(f"short read of the spilled arena {nm}")
                            os.remove(sp + f"/arena_{nm}.bin")
                        rtop[0] = top; rcap = ncap
                        how = "grown through disk"
                    else:
                        stop = f"RAM guard: arena grow to {ncap} runs inside shard {int(H[0])} (rows end at the last 10k mark)"
                        break
                say(f"arena compacted {how}: live runs {live}, cap {rcap}, rss {rss_gb():.1f} GB")
        if stop:
            break
        obase += int(NO.sum())
        last_h = int(H[-1]) if len(H) else last_h
        if (last_h + 1) % 10000 == 0 or fi == len(files) - 1:
            cnt = np.zeros(int(C[1]), np.int32)
            n = live_counts(outt.k, outt.a3, cnt)
            cnt = cnt[:n]
            row = dict(block=last_h, live_out=int(C[1]), runs=int(C[2]), nsrc=int(C[0]), txs=int(C[6]),
                       missing=int(C[3]), value_mismatch=int(C[4]), dup_outputs=int(C[5]), in_runs=int(C[7]),
                       run=dict(mean=round(float(cnt.mean()), 3) if n else None,
                                p50=int(np.percentile(cnt, 50)) if n else None,
                                p90=int(np.percentile(cnt, 90)) if n else None,
                                p99=int(np.percentile(cnt, 99)) if n else None,
                                max=int(cnt.max()) if n else None),
                       part=[NPART, IPART], **own_row(outt, rs, int(C[1])),
                       live_tx=int((txt.k != -1).sum()), arena=int(rtop[0]), rss_gb=round(rss_gb(), 2),
                       hrs=round((time.time() - T0) / 3600, 3))
            rows.append(row)
            say(json.dumps(row))
            with open(os.path.join(OUT, "fifo_full.json"), "w") as fh:
                json.dump(dict(rows=rows, stop=stop), fh)
        if last_h >= LAST:
            stop = f"F_LAST {LAST}"; break
        if time.time() - T0 > BUDGET:
            stop = f"time budget after block {last_h}"; break
        if rss_gb() > RAM_STOP_GB:
            stop = f"RAM guard {RAM_STOP_GB} GB after block {last_h}"; break
    say("stop:", stop)
    if os.environ.get("F_DUMP"):                 # tests: every live output's runs, keyed txid:vout
        d = {}
        for e in np.nonzero(txt.k != -1)[0]:
            for j in range(int(txt.a2[e])):
                s = hfind(outt.k, int(txt.a1[e]) + j, outt.mask)
                if s >= 0 and outt.a3[s] > 0:
                    a, n = int(outt.a2[s]), int(outt.a3[s])
                    d[f"{int(txt.k[e])}:{j}"] = [[int(rs[a + q]), int(rl[a + q])] for q in range(n)]
        with open(os.environ["F_DUMP"], "w") as fh:
            json.dump(d, fh, sort_keys=True)
    with open(os.path.join(OUT, "fifo_full.json"), "w") as fh:
        json.dump(dict(rows=rows, stop=stop, last_block=last_h), fh)

if __name__ == "__main__":
    main()
