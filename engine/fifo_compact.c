// fifo_compact: fifo_native.c with the run arena coded. Same rule, same rows, same checkpoint format.
// An output with one run keeps it in its table slot (rst = source; its sats equal the value), so it uses no arena.
// An output with two or more runs keeps them in a byte arena as varints: zigzag source deltas (the first against 0)
// and sats, with the last run's sats left out because the runs add up to the output's value. On the state at height 378,749
// that is 0.70 GB of arena against 1.74 GB at 12 bytes a run. Outputs whose runs do not
// add up to their value (value_mismatch) are refused with a fatal error rather than coded wrong.
//
// Whole-chain all-source fee-last FIFO over the node's own blk files, native, with atomic restartable checkpoints.
//
// Same rule as ../trace_blocks.py: every coinbase
// output is a source (zero-value ones counted, not stored); each live positive output carries its FIFO runs
// [(source, sats)], adjacent runs of one source coalesced; a tx lays its inputs' runs end to end in input order,
// cuts its positive outputs off the front in output order, and the remainder (the fee) stops. A spend of an outpoint
// that is not live (zero-value outputs, which are never stored) counts as `missing`. BIP30: a coinbase whose txid is
// already live kills the earlier outputs (dup_outputs). Txids are full 256-bit.
//
// Input: chain.bin from chain_index.py (height -> blk file, offset, length) and the blk files, de-XORed with xor.dat.
// Rows are written every 10,000 blocks. --ckpt DIR writes DIR/ckpt_<h>.bin atomically (tmp, fsync, rename) at
// every row; --resume FILE continues from one. Each row carries an order-free state digest over every live output
// (ordinal, value, runs) and every live tx (txid, base, nout, live), so an interrupted+resumed run can be compared
// with an uninterrupted one row by row.
//
// build: cc -O3 -o fifo_compact fifo_compact.c -lz
// run:   ./fifo_compact --chain chain.bin --blocks DIR --xor HEX --last H [--ckpt DIR] [--resume FILE]
//        [--stop-after H] [--max-gb G] [--rows-out rows.jsonl] [--zck 1]
// --zck 1 writes checkpoints through zlib level 1 (same file names); --resume reads either kind.
#include "sha256.h"
#include <errno.h>
#include <signal.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/resource.h>
#include <sys/time.h>
#include <unistd.h>
#include <zlib.h>

typedef int64_t i64; typedef uint64_t u64; typedef uint32_t u32; typedef uint8_t u8;

static void die(const char *m) { fprintf(stderr, "fatal: %s (errno %d)\n", m, errno); exit(2); }
static double now(void) { struct timeval t; gettimeofday(&t, 0); return t.tv_sec + t.tv_usec * 1e-6; }
#ifdef __APPLE__
#define RSS_UNIT 1073741824.0   /* ru_maxrss is in bytes on macOS */
#else
#define RSS_UNIT 1048576.0      /* and in kilobytes on Linux */
#endif
static double rss_gb(void) { struct rusage r; getrusage(RUSAGE_SELF, &r); return r.ru_maxrss / RSS_UNIT; }
static void *xrealloc(void *p, size_t n) { void *q = realloc(p, n ? n : 1); if (!q) die("out of memory"); return q; }

static u64 mix(u64 x) { x ^= x >> 33; x *= 0xff51afd7ed558ccdULL; x ^= x >> 33; x *= 0xc4ceb9fe1a85ec53ULL; x ^= x >> 33; return x; }

// ---------------- output table: ordinal -> value, run start, run count ----------------
// one 24-byte record a slot (40-bit ordinal and 24-bit run count share a word), any capacity (slot = high half of
// hash * cap), grown by 1.5x at load 0.8. fifo_native used four arrays (28 B a slot) at power-of-two sizes and load 0.75.
#define EK ((1ULL << 40) - 1)          // empty slot
#define RCMAX ((1LL << 24) - 1)
typedef struct { u64 k : 40; u64 rc : 24; i64 val; i64 rst; } OSlot;
typedef struct { OSlot *o; u64 cap; i64 n; } OutT;
static inline u64 fr(u64 h, u64 cap) { return (u64)(((__uint128_t)h * cap) >> 64); }
static inline u64 oslot(i64 k, u64 cap) { return fr(mix((u64)k), cap); }
static inline u64 nxt(u64 i, u64 cap) { return i + 1 == cap ? 0 : i + 1; }
static void out_init(OutT *t, u64 cap) {
  t->cap = cap; t->n = 0; t->o = xrealloc(0, cap * sizeof(OSlot));
  for (u64 i = 0; i < cap; i++) { t->o[i].k = EK; t->o[i].rc = 0; }
}
static i64 out_find(OutT *t, i64 k) {
  u64 i = oslot(k, t->cap);
  for (;;) { if (t->o[i].k == (u64)k) return (i64)i; if (t->o[i].k == EK) return -1; i = nxt(i, t->cap); }
}
static u64 out_put(OutT *t, i64 k) {
  u64 i = oslot(k, t->cap);
  for (;;) { if (t->o[i].k == (u64)k) return i; if (t->o[i].k == EK) { t->n++; return i; } i = nxt(i, t->cap); }
}
static void out_del(OutT *t, u64 i) {
  u64 m = t->cap, j = i; t->o[i].k = EK; t->n--;
  for (;;) {
    j = nxt(j, m); if (t->o[j].k == EK) return;
    u64 h = oslot((i64)t->o[j].k, m);
    if ((j > i && (h <= i || h > j)) || (j < i && (h <= i && h > j))) { t->o[i] = t->o[j]; t->o[j].k = EK; i = j; }
  }
}
static void out_grow(OutT *t, u64 ncap) {
  OutT o = *t; out_init(t, ncap);
  for (u64 s = 0; s < o.cap; s++) if (o.o[s].k != EK) { u64 i = out_put(t, (i64)o.o[s].k); t->o[i] = o.o[s]; }
  free(o.o);
}

// ---------------- tx table: txid -> out base, n out, live outputs ----------------
// one packed 44-byte record a slot (txid, 40-bit base, 24-bit n out, live count; live 0 = empty), same sizing
// as the output table. fifo_native used five arrays, 49 B a slot.
typedef struct __attribute__((packed)) { u8 id[32]; u64 base : 40; u64 nout : 24; u32 live; } TSlot;
typedef struct { TSlot *t; u64 cap; i64 n; } TxT;
static inline u64 tslot(const u8 *id, u64 cap) { u64 x; memcpy(&x, id, 8); return fr(mix(x), cap); }
static void tx_init(TxT *t, u64 cap) { t->cap = cap; t->n = 0; t->t = calloc(cap, sizeof(TSlot)); if (!t->t) die("oom"); }
static i64 tx_find(TxT *t, const u8 *id) {
  u64 i = tslot(id, t->cap);
  for (;;) { if (!t->t[i].live) return -1; if (!memcmp(t->t[i].id, id, 32)) return (i64)i; i = nxt(i, t->cap); }
}
static u64 tx_put(TxT *t, const u8 *id, int *fresh) {   // a fresh slot gets live = 1 until the caller sets it
  u64 i = tslot(id, t->cap);
  for (;;) {
    if (!t->t[i].live) { t->t[i].live = 1; memcpy(t->t[i].id, id, 32); t->n++; *fresh = 1; return i; }
    if (!memcmp(t->t[i].id, id, 32)) { *fresh = 0; return i; }
    i = nxt(i, t->cap);
  }
}
static void tx_del(TxT *t, u64 i) {
  u64 m = t->cap, j = i; t->t[i].live = 0; t->n--;
  for (;;) {
    j = nxt(j, m); if (!t->t[j].live) return;
    u64 h = tslot(t->t[j].id, m);
    if ((j > i && (h <= i || h > j)) || (j < i && (h <= i && h > j))) { t->t[i] = t->t[j]; t->t[j].live = 0; i = j; }
  }
}
static void tx_grow(TxT *t, u64 ncap) {
  TxT o = *t; tx_init(t, ncap);
  for (u64 s = 0; s < o.cap; s++) if (o.t[s].live) { int f; u64 i = tx_put(t, o.t[s].id, &f); t->t[i] = o.t[s]; }
  free(o.t);
}
static u64 cap_for(i64 n) { u64 c = (u64)(n / 0.6) + 1024; return c; }   // presize to load 0.6

// ---------------- state ----------------
static OutT OT; static TxT TT;
static u8 *RB; static i64 RTOP, RCAP;                                // coded run arena (bytes)
static int32_t *GS; static i64 *GL; static i64 GCAP;                 // gather buffer
// C: 0 nsrc 1 live_out 2 live_runs 3 missing 4 value_mismatch 5 dup_outputs 6 txs 7 in_runs
static i64 C[8]; static i64 OBASE; static i64 NEXT_H;
// Spend ages (stderr only, rows unchanged): the first output ordinal of every block this run processed, so a spent
// output's creating height is found by binary search; outputs older than the run's first block count as pre-run.
// same_stretch: created and spent in the same --stretch block window (aligned to multiples of it), the share an in-memory hash per stretch would resolve without the on-disk index.
static i64 *BORD, BN, BCAP2, BH0 = -1, CURH, STRETCH = 1250, AGE[8], SAMESTR, SPENDS;
static void age_note(i64 k) {
  SPENDS++;
  if (BN == 0 || k < BORD[0]) { AGE[7]++; return; }
  i64 lo = 0, hi = BN - 1; while (lo < hi) { i64 m = (lo + hi + 1) / 2; if (BORD[m] <= k) lo = m; else hi = m - 1; }
  i64 ch = BH0 + lo, a = CURH - ch;
  AGE[a == 0 ? 0 : a == 1 ? 1 : a <= 6 ? 2 : a <= 36 ? 3 : a <= 144 ? 4 : a <= 1008 ? 5 : 6]++;
  if (ch / STRETCH == CURH / STRETCH) SAMESTR++;
}
static void age_report(i64 h) {
  fprintf(stderr, "spend_age block %lld spends %lld same_stretch %lld (%.2f%%, stretch %lld) age 0:%lld 1:%lld 2-6:%lld "
          "7-36:%lld 37-144:%lld 145-1008:%lld 1009+:%lld pre_run:%lld\n", (long long)h, (long long)SPENDS,
          (long long)SAMESTR, SPENDS ? 100.0 * SAMESTR / SPENDS : 0.0, (long long)STRETCH, (long long)AGE[0],
          (long long)AGE[1], (long long)AGE[2], (long long)AGE[3], (long long)AGE[4], (long long)AGE[5], (long long)AGE[6],
          (long long)AGE[7]);
}
static int NPART = 1, IPART = 0;   // --npart/--ipart: only sources with id % NPART == IPART are labelled, others are gap -1

// --mmap DIR: the run arena (the largest part of the state) lives in file-backed shared mappings in DIR instead of
// anonymous memory, so under pressure the kernel writes it back to that file rather than to swap. Each file is
// unlinked as soon as it is mapped: nothing is left behind after a crash, and the space goes back on unmap.
static const char *MMAP_DIR = 0; static int MGEN = 0, RBFD = -1;
static void *arena_alloc(size_t bytes, const char *tag) {
  if (!MMAP_DIR) return xrealloc(0, bytes);
  char p[1024]; snprintf(p, sizeof p, "%s/arena_%s_%d_%d.bin", MMAP_DIR, tag, (int)getpid(), MGEN++);
  int fd = open(p, O_RDWR | O_CREAT | O_TRUNC, 0600); if (fd < 0) die("arena open");
  if (ftruncate(fd, (off_t)bytes)) die("arena size");
  void *q = mmap(0, bytes, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
  RBFD = fd; unlink(p);   // the fd stays open, so the arena grows by ftruncate and a fresh mapping
  if (q == MAP_FAILED) die("arena map");
  return q;
}

// ---------------- run coding ----------------
#define MAXRUNB 15   // bytes one coded run can take: a 5-byte source delta and a 10-byte sats varint, at most
static inline int vput(u8 *o, u64 x) { int n = 0; while (x >= 128) { o[n++] = (u8)(x | 128); x >>= 7; } o[n++] = (u8)x; return n; }
static inline int vget(const u8 *o, u64 *x) {
  int n = 0, s = 0; u64 r = 0;
  for (;;) { u8 b = o[n++]; r |= (u64)(b & 127) << s; if (b < 128) break; s += 7; }
  *x = r; return n;
}
static inline u64 zz(i64 d) { return ((u64)d << 1) ^ (u64)(d >> 63); }
static inline i64 unzz(u64 u) { return (i64)(u >> 1) ^ -(i64)(u & 1); }
// code rc >= 2 runs whose sats add up to the value; returns bytes written
static i64 enc_runs(u8 *o, const int32_t *s, const i64 *l, i64 rc) {
  i64 n = 0, prev = 0;
  for (i64 i = 0; i < rc; i++) {
    n += vput(o + n, zz((i64)s[i] - prev)); prev = s[i];
    if (i < rc - 1) n += vput(o + n, (u64)l[i]);
  }
  return n;
}
// decode the runs of table slot s into (s_out, l_out); works for inline single runs too
static void dec_slot(u64 slot, int32_t *so, i64 *lo) {
  i64 rc = OT.o[slot].rc, val = OT.o[slot].val;
  if (rc == 1) { so[0] = (int32_t)OT.o[slot].rst; lo[0] = val; return; }
  const u8 *o = RB + OT.o[slot].rst; i64 n = 0, prev = 0, sum = 0; u64 x;
  for (i64 i = 0; i < rc; i++) {
    n += vget(o + n, &x); prev += unzz(x); so[i] = (int32_t)prev;
    if (i < rc - 1) { n += vget(o + n, &x); lo[i] = (i64)x; sum += (i64)x; } else lo[i] = val - sum;
  }
}
static i64 coded_len(const u8 *o, i64 rc) {   // 2 rc - 1 varints; a varint ends at a byte below 128
  i64 want = 2 * rc - 1, n = 0;
  while (want) { if (o[n++] < 128) want--; }
  return n;
}
// scratch for decoding one output (rows, digest, checkpoint, query)
static int32_t *DS; static i64 *DL; static i64 DCAP;
static void ensure_dec(i64 n) { if (n <= DCAP) return; while (DCAP < n) DCAP = DCAP ? DCAP * 2 : 1 << 16; DS = xrealloc(DS, DCAP * 4); DL = xrealloc(DL, DCAP * 8); }
static void dec_out(u64 slot) { ensure_dec(OT.o[slot].rc + 1); dec_slot(slot, DS, DL); }

// record header: HDR bytes in front of every coded record (rc >= 2). Live: the owning output's ordinal (bit 39
// clear; ordinals stay far below 2^39). Dead: bit 39 set and the low 39 bits give the record's body length, so the
// sweep can step over it without the slot that owned it. A record dies when its output is spent or killed (BIP30).
#define HDR 5
#define DEADBIT ((u64)1 << 39)
static inline u64 rd40(const u8 *p) { u64 x = 0; memcpy(&x, p, HDR); return x; }   // little-endian host
static inline void wr40(u8 *p, u64 x) { memcpy(p, &x, HDR); }
static void kill_rec(u64 s) {
  if (OT.o[s].rc > 1) { i64 a = OT.o[s].rst; wr40(RB + a - HDR, DEADBIT | (u64)coded_len(RB + a, OT.o[s].rc)); }
}
static i64 put_rec(u64 k, i64 rc) {   // codes DS/DL at the top behind a live header; returns the body's offset
  if (k >= DEADBIT) die("output ordinal past 2^39: the record header cannot hold it");
  wr40(RB + RTOP, k); i64 a = RTOP + HDR; RTOP = a + enc_runs(RB + a, DS, DL, rc); return a;
}
static void arena_grow(i64 ncap) {
  if (!MMAP_DIR) RB = xrealloc(RB, ncap);
  else {
    if (ftruncate(RBFD, (off_t)ncap)) die("arena grow");
    munmap(RB, RCAP); RB = mmap(0, ncap, PROT_READ | PROT_WRITE, MAP_SHARED, RBFD, 0);
    if (RB == MAP_FAILED) die("arena remap");
  }
  RCAP = ncap;
}
static i64 NCOMPACT, NGROW, SWEPT_DEAD;
// One pass from the bottom: every live record moves down to the write point (memmove, never up), its slot's rst
// follows, dead records are dropped. Every record that is not dead must belong to a live multi-run output whose rst
// points at it; anything else is a bug and stops the run. Then grow if the live part leaves too little room.
static void compact(i64 need) {
  i64 r = 0, w = 0;
  while (r < RTOP) {
    u64 h = rd40(RB + r);
    if (h & DEADBIT) { r += HDR + (i64)(h & (DEADBIT - 1)); SWEPT_DEAD++; continue; }
    i64 s = out_find(&OT, h);
    if (s < 0 || OT.o[s].rc < 2 || OT.o[s].rst != r + HDR) die("arena sweep: a record that no live output owns");
    i64 n = HDR + coded_len(RB + r + HDR, OT.o[s].rc);
    if (w != r) memmove(RB + w, RB + r, n);
    OT.o[s].rst = w + HDR; w += n; r += n;
  }
  if (r != RTOP) die("arena sweep overran the top");
  RTOP = w; NCOMPACT++;
  i64 ncap = (i64)(w * 1.6) + 2 * need + (1 << 22);
  if (ncap > RCAP) { arena_grow(ncap); NGROW++; }
}
static i64 COMPACT_EVERY = 0;   // --compact-every N: also sweep after every N blocks (tests the sweep on dead records)
static void ensure_runs(i64 need) { if (RTOP + need + HDR > RCAP) compact(need + HDR); }
static void ensure_gather(i64 need) {
  if (need <= GCAP) return;
  while (GCAP < need) GCAP *= 2;
  GS = xrealloc(GS, GCAP * 4); GL = xrealloc(GL, GCAP * 8);
}
static void ensure_tables(i64 more_out, i64 more_tx) {
  while (OT.n + more_out > 0.8 * OT.cap) out_grow(&OT, OT.cap + OT.cap / 2);
  while (TT.n + more_tx > 0.8 * TT.cap) tx_grow(&TT, TT.cap + TT.cap / 2);
}

// ---------------- block parsing ----------------
static u64 rdvar(const u8 *b, i64 *p) {
  u8 c = b[*p]; (*p)++;
  if (c < 0xfd) return c;
  if (c == 0xfd) { u64 v = b[*p] | (b[*p + 1] << 8); *p += 2; return v; }
  if (c == 0xfe) { u32 v; memcpy(&v, b + *p, 4); *p += 4; return v; }
  u64 v; memcpy(&v, b + *p, 8); *p += 8; return v;
}
static void dsha(const u8 *d, size_t n, u8 *out) {
  u8 h[32]; sha256(d, n, h); sha256(h, 32, out);
}

typedef struct { u8 prev[32]; u32 vout; } In;
static In *INS; static i64 INCAP; static i64 *OV; static i64 OVCAP; static u8 *STRIP; static i64 STRIPCAP;

static void process_tx(const u8 *b, i64 start, i64 *p, int coinbase) {
  i64 q = *p; q += 4;
  int segwit = 0;
  if (b[q] == 0 && b[q + 1] == 1) { segwit = 1; q += 2; }
  i64 ins_at = q;
  u64 nin = rdvar(b, &q);
  if ((i64)nin > INCAP) { INCAP = nin * 2; INS = xrealloc(INS, INCAP * sizeof(In)); }
  for (u64 i = 0; i < nin; i++) {
    memcpy(INS[i].prev, b + q, 32); memcpy(&INS[i].vout, b + q + 32, 4); q += 36;
    u64 sl = rdvar(b, &q); q += sl + 4;
  }
  u64 nout = rdvar(b, &q);
  if ((i64)nout > OVCAP) { OVCAP = nout * 2; OV = xrealloc(OV, OVCAP * 8); }
  for (u64 j = 0; j < nout; j++) { memcpy(&OV[j], b + q, 8); q += 8; u64 sl = rdvar(b, &q); q += sl; }
  i64 outs_end = q;
  if (segwit) for (u64 i = 0; i < nin; i++) { u64 ni = rdvar(b, &q); for (u64 k = 0; k < ni; k++) { u64 l = rdvar(b, &q); q += l; } }
  q += 4;  // locktime
  u8 txid[32];
  if (!segwit) dsha(b + start, q - start, txid);
  else {
    i64 n = 4 + (outs_end - ins_at) + 4;
    if (n > STRIPCAP) { STRIPCAP = n * 2; STRIP = xrealloc(STRIP, STRIPCAP); }
    memcpy(STRIP, b + start, 4); memcpy(STRIP + 4, b + ins_at, outs_end - ins_at); memcpy(STRIP + 4 + (outs_end - ins_at), b + q - 4, 4);
    dsha(STRIP, n, txid);
  }
  *p = q;
  i64 ob = OBASE; OBASE += nout;
  ensure_tables(nout, 1);
  if (coinbase) {
    i64 e = tx_find(&TT, txid);
    if (e >= 0) {                                          // BIP30 duplicate: the earlier outputs die
      for (int j = 0; j < TT.t[e].nout; j++) {
        i64 s = out_find(&OT, TT.t[e].base + j);
        if (s >= 0) { C[5]++; C[1]--; C[2] -= OT.o[s].rc; kill_rec(s); out_del(&OT, s); }
      }
    }
    int stored = 0;
    for (u64 j = 0; j < nout; j++) {
      i64 v = OV[j];
      if (v > 0) {   // one run, kept in the slot
        u64 s = out_put(&OT, ob + j); OT.o[s].k = ob + j; OT.o[s].val = v; OT.o[s].rc = 1;
        OT.o[s].rst = (C[0] % NPART == IPART) ? C[0] : -1; C[1]++; C[2]++; stored++;
      }
      C[0]++;
    }
    if (stored > 0) {
      int f; if (e < 0) e = (i64)tx_put(&TT, txid, &f);
      TT.t[e].base = ob; TT.t[e].nout = (int32_t)nout; TT.t[e].live = stored;
    } else if (e >= 0) tx_del(&TT, e);
    C[6]++;
    return;
  }
  // size the gather, then pop inputs and gather runs (coalescing at input joins)
  i64 need = 0;
  for (u64 i = 0; i < nin; i++) {
    i64 e = tx_find(&TT, INS[i].prev);
    if (e >= 0 && INS[i].vout < (u32)TT.t[e].nout) { i64 s = out_find(&OT, TT.t[e].base + INS[i].vout); if (s >= 0) need += OT.o[s].rc; }
  }
  ensure_gather(need + 1);
  i64 V = 0, g = 0;
  for (u64 i = 0; i < nin; i++) {
    i64 e = tx_find(&TT, INS[i].prev), s = -1;
    if (e >= 0 && INS[i].vout < (u32)TT.t[e].nout) s = out_find(&OT, TT.t[e].base + INS[i].vout);
    if (s < 0) { C[3]++; continue; }
    V += OT.o[s].val;
    i64 n = OT.o[s].rc;
    if (n == 1) {
      int32_t src = (int32_t)OT.o[s].rst; i64 ln = OT.o[s].val;
      if (g > 0 && GS[g - 1] == src) GL[g - 1] += ln; else { GS[g] = src; GL[g] = ln; g++; }
    } else {   // decode in place onto the end of the gather, then coalesce the join with what came before
      i64 g0 = g; dec_slot((u64)s, GS + g, GL + g); g += n;
      if (g0 > 0 && GS[g0 - 1] == GS[g0]) { GL[g0 - 1] += GL[g0]; memmove(GS + g0, GS + g0 + 1, (n - 1) * 4); memmove(GL + g0, GL + g0 + 1, (n - 1) * 8); g--; }
    }
    age_note((i64)TT.t[e].base + INS[i].vout);
    C[1]--; C[2] -= n; kill_rec(s); out_del(&OT, s);
    if (--TT.t[e].live == 0) tx_del(&TT, e);
  }
  C[7] += g;
  i64 osum = 0; for (u64 j = 0; j < nout; j++) osum += OV[j];
  if (V < osum) C[4]++;                                    // outputs exceed the inputs found (fee is V - osum)
  C[6]++;
  if (V <= 0) return;
  ensure_dec(g + 1);
  i64 k = 0, off = 0; int stored = 0;
  for (u64 j = 0; j < nout; j++) {
    i64 v = OV[j]; if (v <= 0) continue;
    i64 cnt = 0, rem = v;
    while (rem > 0 && k < g) {
      i64 take = GL[k] - off; if (take > rem) take = rem;
      if (cnt > 0 && DS[cnt - 1] == GS[k]) DL[cnt - 1] += take;
      else { DS[cnt] = GS[k]; DL[cnt] = take; cnt++; }
      rem -= take; off += take; if (off == GL[k]) { k++; off = 0; }
    }
    if (rem != 0) die("an output's runs do not add up to its value (value_mismatch): the coded arena cannot hold it");
    if (cnt > RCMAX) die("an output with more than 2^24 - 1 runs: the tables cannot hold it");
    if (cnt > 1) ensure_runs(cnt * MAXRUNB);   // may compact the arena, so before this output takes its slot
    u64 s = out_put(&OT, ob + j); OT.o[s].k = ob + j; OT.o[s].val = v; OT.o[s].rc = (int32_t)cnt;
    if (cnt == 1) OT.o[s].rst = DS[0];
    else OT.o[s].rst = put_rec(ob + j, cnt);
    C[1]++; C[2] += cnt; stored++;
  }
  if (stored > 0) {
    int f; u64 e = tx_put(&TT, txid, &f);
    if (!f) C[5]++;                                        // txid already live: earlier outputs orphaned
    TT.t[e].base = ob; TT.t[e].nout = (int32_t)nout; TT.t[e].live = stored;
  }
}

// ---------------- digest, rows, checkpoints ----------------
static void digest(u64 *d1, u64 *d2) {
  u64 a = 0, b = 0;
  for (u64 s = 0; s < OT.cap; s++) if (OT.o[s].k != EK) {
    u64 h = mix((u64)OT.o[s].k ^ 0x1234567ULL) ^ mix((u64)OT.o[s].val + 77);
    dec_out(s);
    for (i64 r = 0; r < OT.o[s].rc; r++) h = mix(h ^ mix((u64)DS[r] * 31 + (u64)DL[r]));
    a += h; b ^= mix(h + 0x9e3779b97f4a7c15ULL);
  }
  for (u64 s = 0; s < TT.cap; s++) if (TT.t[s].live) {
    u64 x; memcpy(&x, TT.t[s].id, 8); u64 y; memcpy(&y, TT.t[s].id + 24, 8);
    u64 h = mix(x ^ mix(y) ^ mix((u64)TT.t[s].base * 3 + (u64)TT.t[s].nout * 5 + (u64)TT.t[s].live));
    a += h; b ^= mix(h + 0x51ed27ULL);
  }
  *d1 = a; *d2 = b;
}

static FILE *ROWS; static double T0;

// numpy percentile (linear) then int(): value at fractional rank q*(n-1), from a histogram of counts 1..maxc
static i64 pctl(const i64 *hist, i64 maxc, i64 n, double q) {
  if (n == 0) return 0;
  double pos = q * (n - 1); i64 lo = (i64)pos, hi = lo + 1 < n ? lo + 1 : lo; double fr = pos - lo;
  i64 vlo = 0, vhi = 0, cum = 0;
  for (i64 c = 1; c <= maxc; c++) { cum += hist[c]; if (!vlo && cum > lo) vlo = c; if (cum > hi) { vhi = c; break; } }
  return (i64)(vlo + (vhi - vlo) * fr);
}

// own runs (labelled, src >= 0) per output, and an additive hash of every own run keyed by (output, sat offset, source,
// length). Offsets count gap runs too, so the 16 partition hashes sum (mod 2^64) to the unpartitioned trace's hash.
static i64 OWN_RUNS, OWN_OUT, OWN_P99, OWN_MAX; static double OWN_MEAN; static u64 RUNHASH;
static void own_stats(void) {
  i64 maxc = 0, n = 0, tot = 0; u64 rh = 0;
  for (u64 s = 0; s < OT.cap; s++) if (OT.o[s].k != EK) {
    dec_out(s); i64 c = 0, off = 0;
    for (i64 r = 0; r < OT.o[s].rc; r++) {
      int32_t src = DS[r]; i64 ln = DL[r];
      if (src >= 0) { c++; rh += mix(mix((u64)OT.o[s].k * 0x9E3779B97F4A7C15ULL + (u64)off) ^ mix((u64)src * 1000003ULL + (u64)ln)); }
      off += ln;
    }
    if (c > 0) { n++; tot += c; if (c > maxc) maxc = c; }
  }
  i64 *hist = calloc(maxc + 2, 8);
  for (u64 s = 0; s < OT.cap; s++) if (OT.o[s].k != EK) {
    dec_out(s); i64 c = 0; for (i64 r = 0; r < OT.o[s].rc; r++) if (DS[r] >= 0) c++;
    if (c > 0) hist[c]++;
  }
  OWN_RUNS = tot; OWN_OUT = n; OWN_MEAN = n ? (double)tot / n : 0; OWN_P99 = pctl(hist, maxc, n, 0.99); OWN_MAX = maxc;
  RUNHASH = rh; free(hist);
}

static void row(i64 h) {
  // run-count distribution over live outputs with runs
  i64 maxc = 0, n = 0, sats = 0; double sum = 0;
  for (u64 s = 0; s < OT.cap; s++) if (OT.o[s].k != EK) sats += OT.o[s].val;   // live value, for gettxoutsetinfo
  i64 ab = 0; for (u64 s = 0; s < OT.cap; s++) if (OT.o[s].k != EK && OT.o[s].rc > 1) ab += HDR + coded_len(RB + OT.o[s].rst, OT.o[s].rc);
  for (u64 s = 0; s < OT.cap; s++) if (OT.o[s].k != EK && OT.o[s].rc > 0) { n++; sum += OT.o[s].rc; if (OT.o[s].rc > maxc) maxc = OT.o[s].rc; }
  i64 *hist = calloc(maxc + 2, 8);
  for (u64 s = 0; s < OT.cap; s++) if (OT.o[s].k != EK && OT.o[s].rc > 0) hist[OT.o[s].rc]++;
  i64 pv[3]; double qs[3] = {0.5, 0.9, 0.99};
  for (int qi = 0; qi < 3; qi++) pv[qi] = pctl(hist, maxc, n, qs[qi]);
  free(hist);
  own_stats();
  if (NPART > 1)
    fprintf(ROWS, "{\"block\": %lld, \"part\": [%d, %d], \"own_runs\": %lld, \"own_outputs\": %lld, \"own\": {\"mean\": %.3f, "
            "\"p99\": %lld, \"max\": %lld}, \"runhash\": \"%016llx\", ", (long long)h, NPART, IPART, (long long)OWN_RUNS,
            (long long)OWN_OUT, OWN_MEAN, (long long)OWN_P99, (long long)OWN_MAX, (unsigned long long)RUNHASH);
  else fprintf(ROWS, "{\"block\": %lld, \"runhash\": \"%016llx\", ", (long long)h, (unsigned long long)RUNHASH);
  u64 d1, d2; digest(&d1, &d2);
  fprintf(ROWS, "\"live_out\": %lld, \"runs\": %lld, \"nsrc\": %lld, \"txs\": %lld, \"missing\": %lld, "
          "\"value_mismatch\": %lld, \"dup_outputs\": %lld, \"in_runs\": %lld, \"run\": {\"mean\": %.3f, \"p50\": %lld, "
          "\"p90\": %lld, \"p99\": %lld, \"max\": %lld}, \"live_tx\": %lld, \"digest\": \"%016llx%016llx\", "
          "\"live_sats\": %lld, \"arena_live_bytes\": %lld, \"arena_cap_bytes\": %lld, \"rss_gb\": %.2f, \"secs\": %.1f}\n",
          (long long)C[1], (long long)C[2], (long long)C[0], (long long)C[6], (long long)C[3], (long long)C[4],
          (long long)C[5], (long long)C[7], n ? sum / n : 0.0, (long long)pv[0], (long long)pv[1], (long long)pv[2],
          (long long)maxc, (long long)TT.n, (unsigned long long)d1, (unsigned long long)d2, (long long)sats, (long long)ab, (long long)RCAP, rss_gb(), now() - T0);
  fflush(ROWS);
}

static int ZCK = 0;      // --zck 1: checkpoints go through zlib level 1
static gzFile CKW = 0;  // the zlib writer while a compressed checkpoint is being written
static void wr(FILE *f, const void *p, size_t n) {
  if (!n) return;
  if (CKW) {
    const u8 *q = p;
    while (n) { unsigned k = n > (1u << 30) ? 1u << 30 : (unsigned)n; if (gzwrite(CKW, q, k) != (int)k) die("checkpoint write"); q += k; n -= k; }
  } else if (fwrite(p, 1, n, f) != n) die("checkpoint write");
}
static void rd(FILE *f, void *p, size_t n) { if (n && fread(p, 1, n, f) != n) die("checkpoint read"); }
static void rdz(gzFile f, void *p, size_t n) {   // checkpoint reads: zlib passes an uncompressed file through as is
  u8 *q = p;
  while (n) { unsigned k = n > (1u << 30) ? 1u << 30 : (unsigned)n; if (gzread(f, q, k) != (int)k) die("checkpoint read"); q += k; n -= k; }
}
static const char MAGIC[8] = "FIFOCK1";
static int KEEP = 0;   // --keep N: 0 keeps every checkpoint
static i64 DIE_AT = -1;   // test only: env FIFO_DIE_MIDCKPT=h kills the process halfway through writing checkpoint h

static void checkpoint(const char *dir, i64 h) {
  char tmp[1024], fin[1024];
  snprintf(fin, sizeof fin, "%s/ckpt_%07lld.bin", dir, (long long)h); snprintf(tmp, sizeof tmp, "%s.tmp", fin);
  FILE *f = 0; int zfd = -1;
  if (ZCK) {
    zfd = open(tmp, O_WRONLY | O_CREAT | O_TRUNC, 0644); if (zfd < 0) die("checkpoint open");
    CKW = gzdopen(dup(zfd), "wb1"); if (!CKW) die("checkpoint open"); gzbuffer(CKW, 1 << 20);
  } else { f = fopen(tmp, "wb"); if (!f) die("checkpoint open"); }
  wr(f, MAGIC, 8); i64 nh = h + 1; wr(f, &nh, 8); wr(f, &OBASE, 8); wr(f, C, sizeof C);
  wr(f, &OT.n, 8); wr(f, &TT.n, 8); wr(f, &C[2], 8);
  for (u64 s = 0; s < OT.cap; s++) if (OT.o[s].k != EK) {
    i64 kk = (i64)OT.o[s].k; int32_t rcc = (int32_t)OT.o[s].rc;
    wr(f, &kk, 8); wr(f, &OT.o[s].val, 8); wr(f, &rcc, 4);
    dec_out(s); wr(f, DS, OT.o[s].rc * 4); wr(f, DL, OT.o[s].rc * 8);
  }
  if (h == DIE_AT) {
    if (CKW) { gzflush(CKW, Z_SYNC_FLUSH); fsync(zfd); } else { fflush(f); fsync(fileno(f)); }
    raise(SIGKILL);
  }
  for (u64 s = 0; s < TT.cap; s++) if (TT.t[s].live) {
    i64 bb = (i64)TT.t[s].base; int32_t no_ = (int32_t)TT.t[s].nout, lv = (int32_t)TT.t[s].live;
    wr(f, TT.t[s].id, 32); wr(f, &bb, 8); wr(f, &no_, 4); wr(f, &lv, 4);
  }
  wr(f, MAGIC, 8);
  if (CKW) {
    if (gzclose(CKW) != Z_OK) die("checkpoint flush");
    CKW = 0;
    if (fsync(zfd) || close(zfd)) die("checkpoint flush");
  } else if (fflush(f) || fsync(fileno(f)) || fclose(f)) die("checkpoint flush");
  if (rename(tmp, fin)) die("checkpoint rename");
  int dfd = open(dir, O_RDONLY); if (dfd >= 0) { fsync(dfd); close(dfd); }
  if (KEEP > 0) {   // keep the newest KEEP checkpoints; older ones go only after the new one is durable
    char old[1024]; snprintf(old, sizeof old, "%s/ckpt_%07lld.bin", dir, (long long)(h - 10000LL * KEEP));
    unlink(old);
  }
}

static void resume(const char *path) {
  gzFile f = gzopen(path, "rb"); if (!f) die("resume open");
  gzbuffer(f, 1 << 20);
  char m[8]; rdz(f, m, 8); if (memcmp(m, MAGIC, 8)) die("bad checkpoint magic");
  i64 no, nt, nr, nruns = 0; rdz(f, &NEXT_H, 8); rdz(f, &OBASE, 8); rdz(f, C, sizeof C); rdz(f, &no, 8); rdz(f, &nt, 8); rdz(f, &nr, 8);
  out_init(&OT, cap_for(no)); tx_init(&TT, cap_for(nt));
  RCAP = (1 << 24); RB = arena_alloc(RCAP, "rb"); RTOP = 0;   // grows by compaction as runs are coded in
  for (i64 i = 0; i < no; i++) {
    i64 k, v; int32_t rc; rdz(f, &k, 8); rdz(f, &v, 8); rdz(f, &rc, 4);
    ensure_dec(rc + 1); rdz(f, DS, rc * 4); rdz(f, DL, rc * 8); nruns += rc;
    i64 sum = 0; for (i64 r = 0; r < rc; r++) sum += DL[r];
    if (rc < 1 || sum != v) die("checkpoint output whose runs do not add up to its value: the coded arena cannot hold it");
    if (rc > RCMAX || k < 0 || (u64)k >= EK) die("checkpoint output out of range for the tables");
    if (rc > 1) ensure_runs(rc * MAXRUNB);
    u64 s = out_put(&OT, k); OT.o[s].k = k; OT.o[s].val = v; OT.o[s].rc = rc;
    OT.o[s].rst = rc == 1 ? DS[0] : put_rec((u64)k, rc);
  }
  for (i64 i = 0; i < nt; i++) {
    u8 id[32]; int fr; rdz(f, id, 32); u64 s = tx_put(&TT, id, &fr);
    i64 bb; int32_t no_, lv; rdz(f, &bb, 8); rdz(f, &no_, 4); rdz(f, &lv, 4);
    if (lv < 1 || no_ < 1 || no_ > RCMAX || bb < 0 || (u64)bb >= EK) die("checkpoint tx record out of range for the tables");
    TT.t[s].base = (u64)bb; TT.t[s].nout = (u64)no_; TT.t[s].live = (u32)lv;
  }
  rdz(f, m, 8); if (memcmp(m, MAGIC, 8)) die("checkpoint tail missing");
  if (nruns != nr || C[2] != nr || OT.n != no || TT.n != nt) die("checkpoint counts disagree");
  gzclose(f);
  fprintf(stderr, "resumed at height %lld: %lld live outputs, %lld runs, %lld live txs\n",
          (long long)NEXT_H, (long long)no, (long long)nr, (long long)nt);
}

// ---------------- queries on a resumed state (no blocks read) ----------------
// --query FILE: one "txid:vout" per line (txid in the usual display order). Prints one JSON line per query with the
// output's value and its FIFO runs [[source, sats], ...]; source is the global coinbase-output ordinal (see srcmap.py).
// --sample N: prints N live outputs as "txid:vout", spread evenly over the tx table, for testing the query.
static void hex_disp(const u8 *id, char *o) { for (int i = 0; i < 32; i++) sprintf(o + 2 * i, "%02x", id[31 - i]); }
static void do_query(const char *path) {
  FILE *q = fopen(path, "r"); if (!q) die("query open");
  char line[256];
  while (fgets(line, sizeof line, q)) {
    char *c = strchr(line, ':'); if (!c || c - line != 64) continue;
    u8 id[32]; for (int i = 0; i < 32; i++) { unsigned v; sscanf(line + 2 * i, "%2x", &v); id[31 - i] = (u8)v; }
    long vout = atol(c + 1); line[64] = 0;
    i64 e = tx_find(&TT, id), s = -1;
    if (e >= 0 && vout < TT.t[e].nout) s = out_find(&OT, TT.t[e].base + vout);
    if (s < 0) { printf("{\"txid\": \"%s\", \"vout\": %ld, \"live\": false}\n", line, vout); continue; }
    i64 n = OT.o[s].rc, sum = 0; dec_out((u64)s);
    printf("{\"txid\": \"%s\", \"vout\": %ld, \"live\": true, \"ordinal\": %lld, \"value\": %lld, \"nruns\": %lld, \"runs\": [",
           line, vout, (long long)OT.o[s].k, (long long)OT.o[s].val, (long long)n);
    for (i64 r = 0; r < n; r++) { printf("%s[%d, %lld]", r ? ", " : "", DS[r], (long long)DL[r]); sum += DL[r]; }
    printf("], \"runs_sum\": %lld}\n", (long long)sum);
  }
  fclose(q);
}
static void do_sample(i64 n) {
  if (n <= 0 || TT.n == 0) return;
  u64 step = TT.cap / (u64)n; if (!step) step = 1;
  i64 got = 0; char hx[65];
  for (u64 i = 0; i < TT.cap && got < n; i += step) {
    u64 j = i; while (j < TT.cap && !TT.t[j].live) j++;
    if (j >= TT.cap) break;
    for (int v = 0; v < TT.t[j].nout; v++) if (out_find(&OT, TT.t[j].base + v) >= 0) {
      hex_disp(TT.t[j].id, hx); printf("%s:%d\n", hx, v); got++; break;
    }
  }
}

int main(int argc, char **argv) {
  const char *chain = 0, *bdir = 0, *xhex = "0000000000000000", *ck = 0, *res = 0, *rows = 0;
  const char *query = 0; i64 sample = 0;
  i64 last = 1LL << 40, stop_after = -1; double max_gb = 1e9;
  if (getenv("FIFO_DIE_MIDCKPT")) DIE_AT = atoll(getenv("FIFO_DIE_MIDCKPT"));
  for (int i = 1; i + 1 < argc; i += 2) {
    if (!strcmp(argv[i], "--chain")) chain = argv[i + 1];
    else if (!strcmp(argv[i], "--blocks")) bdir = argv[i + 1];
    else if (!strcmp(argv[i], "--xor")) xhex = argv[i + 1];
    else if (!strcmp(argv[i], "--last")) last = atoll(argv[i + 1]);
    else if (!strcmp(argv[i], "--ckpt")) ck = argv[i + 1];
    else if (!strcmp(argv[i], "--resume")) res = argv[i + 1];
    else if (!strcmp(argv[i], "--stop-after")) stop_after = atoll(argv[i + 1]);
    else if (!strcmp(argv[i], "--max-gb")) max_gb = atof(argv[i + 1]);
    else if (!strcmp(argv[i], "--rows-out")) rows = argv[i + 1];
    else if (!strcmp(argv[i], "--keep")) KEEP = atoi(argv[i + 1]);
    else if (!strcmp(argv[i], "--npart")) NPART = atoi(argv[i + 1]);
    else if (!strcmp(argv[i], "--ipart")) IPART = atoi(argv[i + 1]);
    else if (!strcmp(argv[i], "--query")) query = argv[i + 1];
    else if (!strcmp(argv[i], "--mmap")) MMAP_DIR = argv[i + 1];
    else if (!strcmp(argv[i], "--zck")) ZCK = atoi(argv[i + 1]);
    else if (!strcmp(argv[i], "--stretch")) STRETCH = atoll(argv[i + 1]);
    else if (!strcmp(argv[i], "--compact-every")) COMPACT_EVERY = atoll(argv[i + 1]);
    else if (!strcmp(argv[i], "--sample")) sample = atoll(argv[i + 1]);
    else { fprintf(stderr, "unknown arg %s\n", argv[i]); return 2; }
  }
  if (!chain || !bdir) { fprintf(stderr, "need --chain and --blocks\n"); return 2; }
  u8 key[8]; for (int i = 0; i < 8; i++) { unsigned v; sscanf(xhex + 2 * i, "%2x", &v); key[i] = (u8)v; }
  ROWS = rows ? fopen(rows, res ? "a" : "w") : stdout; if (!ROWS) die("rows open");
  T0 = now();
  FILE *cf = fopen(chain, "rb"); if (!cf) die("chain open");
  fseek(cf, 0, SEEK_END); i64 nblk = ftell(cf) / 16; fseek(cf, 0, SEEK_SET);
  u32 *loc = xrealloc(0, nblk * 16); rd(cf, loc, nblk * 16); fclose(cf);
  if (last > nblk - 1) last = nblk - 1;
  GCAP = 1 << 16; GS = xrealloc(0, GCAP * 4); GL = xrealloc(0, GCAP * 8);
  if (res) {
    resume(res);
  } else {
    out_init(&OT, 1 << 20); tx_init(&TT, 1 << 20); RCAP = 1 << 24; RB = arena_alloc(RCAP, "rb"); NEXT_H = 0;
  }
  if (res && (query || sample)) { if (sample) do_sample(sample); if (query) do_query(query); return 0; }
  int fds[100000]; for (int i = 0; i < 100000; i++) fds[i] = -1;
  u8 *buf = 0; i64 bcap = 0;
  const char *stop = "end of range";
  if (res && NEXT_H > last) row(NEXT_H - 1);   // a checkpoint at the end: report its state
  for (i64 h = NEXT_H; h <= last; h++) {
    u32 fno = loc[4 * h], off = loc[4 * h + 1], len = loc[4 * h + 2];
    if (len < 81) {   // an index that starts at a later block has zeros below it: resume from a checkpoint at or past it
      fprintf(stderr, "block %lld has no location in the chain index (below the first block of the index?)\n", (long long)h);
      die("chain index");
    }
    if (fds[fno] < 0) {
      char p[1024]; snprintf(p, sizeof p, "%s/blk%05u.dat", bdir, fno); fds[fno] = open(p, O_RDONLY);
      if (fds[fno] < 0) die("blk open");
    }
    if (len > bcap) { bcap = len * 2; buf = xrealloc(buf, bcap); }
    if (pread(fds[fno], buf, len, off) != (ssize_t)len) die("blk read");
    for (u32 i = 0; i < len; i++) buf[i] ^= key[(off + i) % 8];
    if (BN == BCAP2) { BCAP2 = BCAP2 ? BCAP2 * 2 : 4096; BORD = xrealloc(BORD, BCAP2 * 8); }
    if (BH0 < 0) BH0 = h;
    BORD[BN++] = OBASE; CURH = h;
    i64 p = 80; u64 ntx = rdvar(buf, &p);
    for (u64 t = 0; t < ntx; t++) { i64 st = p; process_tx(buf, st, &p, t == 0); }
    if (p != len) { fprintf(stderr, "block %lld: parsed %lld of %u bytes\n", (long long)h, (long long)p, len); die("parse"); }
    if (COMPACT_EVERY && (h + 1) % COMPACT_EVERY == 0) compact(0);
    if ((h + 1) % 10000 == 0 || h == last) {
      row(h);
      if (ck) checkpoint(ck, h);
      if (h == stop_after) { stop = "stop-after"; break; }
      if (rss_gb() > max_gb) { stop = "memory cap"; break; }
    }
  }
  if (SPENDS) age_report(CURH);
  fprintf(stderr, "arena: %lld sweeps, %lld grows, %lld dead records dropped, top %lld of cap %lld\n", (long long)NCOMPACT,
          (long long)NGROW, (long long)SWEPT_DEAD, (long long)RTOP, (long long)RCAP);
  fprintf(stderr, "stop: %s, %.1f s, peak rss %.2f GB\n", stop, now() - T0, rss_gb());
  return 0;
}
