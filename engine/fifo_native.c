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
// build: cc -O3 -o fifo_native fifo_native.c
// run:   ./fifo_native --chain chain.bin --blocks DIR --xor HEX --last H [--ckpt DIR] [--resume FILE]
//        [--stop-after H] [--max-gb G] [--rows-out rows.jsonl]
#include "sha256.h"
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/resource.h>
#include <sys/time.h>
#include <unistd.h>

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
typedef struct { i64 *k, *val, *rst; int32_t *rc; u64 mask; i64 n; } OutT;
static u64 oslot(i64 k, u64 m) { return (mix((u64)k) >> 7) & m; }
static void out_init(OutT *t, int bits) {
  u64 n = 1ULL << bits; t->mask = n - 1; t->n = 0;
  t->k = xrealloc(0, n * 8); t->val = xrealloc(0, n * 8); t->rst = xrealloc(0, n * 8); t->rc = xrealloc(0, n * 4);
  for (u64 i = 0; i < n; i++) t->k[i] = -1;
}
static i64 out_find(OutT *t, i64 k) {
  u64 i = oslot(k, t->mask);
  for (;;) { if (t->k[i] == k) return (i64)i; if (t->k[i] == -1) return -1; i = (i + 1) & t->mask; }
}
static u64 out_put(OutT *t, i64 k) {
  u64 i = oslot(k, t->mask);
  for (;;) { if (t->k[i] == k) return i; if (t->k[i] == -1) { t->n++; return i; } i = (i + 1) & t->mask; }
}
static void out_del(OutT *t, u64 i) {
  u64 m = t->mask, j = i; t->k[i] = -1; t->n--;
  for (;;) {
    j = (j + 1) & m; i64 k = t->k[j]; if (k == -1) return;
    u64 h = oslot(k, m);
    if ((j > i && (h <= i || h > j)) || (j < i && (h <= i && h > j))) {
      t->k[i] = k; t->val[i] = t->val[j]; t->rst[i] = t->rst[j]; t->rc[i] = t->rc[j]; t->k[j] = -1; i = j;
    }
  }
}
static void out_grow(OutT *t) {
  OutT o = *t; int bits = 0; while ((1ULL << bits) <= o.mask) bits++;
  out_init(t, bits + 1);
  for (u64 s = 0; s <= o.mask; s++) if (o.k[s] != -1) {
    u64 i = out_put(t, o.k[s]); t->k[i] = o.k[s]; t->val[i] = o.val[s]; t->rst[i] = o.rst[s]; t->rc[i] = o.rc[s];
  }
  free(o.k); free(o.val); free(o.rst); free(o.rc);
}

// ---------------- tx table: txid -> out base, n out, live outputs ----------------
typedef struct { u8 (*id)[32]; u8 *used; i64 *base; int32_t *nout, *live; u64 mask; i64 n; } TxT;
static u64 tslot(const u8 *id, u64 m) { u64 x; memcpy(&x, id, 8); return (mix(x) >> 7) & m; }
static void tx_init(TxT *t, int bits) {
  u64 n = 1ULL << bits; t->mask = n - 1; t->n = 0;
  t->id = xrealloc(0, n * 32); t->used = calloc(n, 1); if (!t->used) die("oom");
  t->base = xrealloc(0, n * 8); t->nout = xrealloc(0, n * 4); t->live = xrealloc(0, n * 4);
}
static i64 tx_find(TxT *t, const u8 *id) {
  u64 i = tslot(id, t->mask);
  for (;;) { if (!t->used[i]) return -1; if (!memcmp(t->id[i], id, 32)) return (i64)i; i = (i + 1) & t->mask; }
}
static u64 tx_put(TxT *t, const u8 *id, int *fresh) {
  u64 i = tslot(id, t->mask);
  for (;;) {
    if (!t->used[i]) { t->used[i] = 1; memcpy(t->id[i], id, 32); t->n++; *fresh = 1; return i; }
    if (!memcmp(t->id[i], id, 32)) { *fresh = 0; return i; }
    i = (i + 1) & t->mask;
  }
}
static void tx_del(TxT *t, u64 i) {
  u64 m = t->mask, j = i; t->used[i] = 0; t->n--;
  for (;;) {
    j = (j + 1) & m; if (!t->used[j]) return;
    u64 h = tslot(t->id[j], m);
    if ((j > i && (h <= i || h > j)) || (j < i && (h <= i && h > j))) {
      memcpy(t->id[i], t->id[j], 32); t->used[i] = 1; t->base[i] = t->base[j]; t->nout[i] = t->nout[j];
      t->live[i] = t->live[j]; t->used[j] = 0; i = j;
    }
  }
}
static void tx_grow(TxT *t) {
  TxT o = *t; int bits = 0; while ((1ULL << bits) <= o.mask) bits++;
  tx_init(t, bits + 1);
  for (u64 s = 0; s <= o.mask; s++) if (o.used[s]) {
    int f; u64 i = tx_put(t, o.id[s], &f); t->base[i] = o.base[s]; t->nout[i] = o.nout[s]; t->live[i] = o.live[s];
  }
  free(o.id); free(o.used); free(o.base); free(o.nout); free(o.live);
}

// ---------------- state ----------------
static OutT OT; static TxT TT;
static int32_t *RS; static i64 *RL; static i64 RTOP, RCAP;          // run arena
static int32_t *GS; static i64 *GL; static i64 GCAP;                 // gather buffer
// C: 0 nsrc 1 live_out 2 live_runs 3 missing 4 value_mismatch 5 dup_outputs 6 txs 7 in_runs
static i64 C[8]; static i64 OBASE; static i64 NEXT_H;

static void compact(i64 need) {
  i64 ncap = (i64)(C[2] * 1.6) + 2 * need + (1 << 20); if (ncap < RCAP) ncap = RCAP;
  int32_t *rs2 = xrealloc(0, ncap * 4); i64 *rl2 = xrealloc(0, ncap * 8); i64 top = 0;
  for (u64 s = 0; s <= OT.mask; s++) if (OT.k[s] != -1) {
    i64 a = OT.rst[s], n = OT.rc[s];
    memcpy(rs2 + top, RS + a, n * 4); memcpy(rl2 + top, RL + a, n * 8); OT.rst[s] = top; top += n;
  }
  free(RS); free(RL); RS = rs2; RL = rl2; RTOP = top; RCAP = ncap;
}
static void ensure_runs(i64 need) { if (RTOP + need > RCAP) compact(need); }
static void ensure_gather(i64 need) {
  if (need <= GCAP) return;
  while (GCAP < need) GCAP *= 2;
  GS = xrealloc(GS, GCAP * 4); GL = xrealloc(GL, GCAP * 8);
}
static void ensure_tables(i64 more_out, i64 more_tx) {
  while (OT.n + more_out > 0.75 * (OT.mask + 1)) out_grow(&OT);
  while (TT.n + more_tx > 0.75 * (TT.mask + 1)) tx_grow(&TT);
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
      for (int j = 0; j < TT.nout[e]; j++) {
        i64 s = out_find(&OT, TT.base[e] + j);
        if (s >= 0) { C[5]++; C[1]--; C[2] -= OT.rc[s]; out_del(&OT, s); }
      }
    }
    ensure_runs(nout);
    int stored = 0;
    for (u64 j = 0; j < nout; j++) {
      i64 v = OV[j];
      if (v > 0) {
        u64 s = out_put(&OT, ob + j); OT.k[s] = ob + j; OT.val[s] = v; OT.rst[s] = RTOP; OT.rc[s] = 1;
        RS[RTOP] = (int32_t)C[0]; RL[RTOP] = v; RTOP++; C[1]++; C[2]++; stored++;
      }
      C[0]++;
    }
    if (stored > 0) {
      int f; if (e < 0) e = (i64)tx_put(&TT, txid, &f);
      TT.base[e] = ob; TT.nout[e] = (int32_t)nout; TT.live[e] = stored;
    } else if (e >= 0) tx_del(&TT, e);
    C[6]++;
    return;
  }
  // size the gather, then pop inputs and gather runs (coalescing at input joins)
  i64 need = 0;
  for (u64 i = 0; i < nin; i++) {
    i64 e = tx_find(&TT, INS[i].prev);
    if (e >= 0 && INS[i].vout < (u32)TT.nout[e]) { i64 s = out_find(&OT, TT.base[e] + INS[i].vout); if (s >= 0) need += OT.rc[s]; }
  }
  ensure_gather(need + 1);
  i64 V = 0, g = 0;
  for (u64 i = 0; i < nin; i++) {
    i64 e = tx_find(&TT, INS[i].prev), s = -1;
    if (e >= 0 && INS[i].vout < (u32)TT.nout[e]) s = out_find(&OT, TT.base[e] + INS[i].vout);
    if (s < 0) { C[3]++; continue; }
    V += OT.val[s];
    i64 a = OT.rst[s], n = OT.rc[s];
    for (i64 r = 0; r < n; r++) {
      int32_t src = RS[a + r]; i64 ln = RL[a + r];
      if (g > 0 && GS[g - 1] == src) GL[g - 1] += ln; else { GS[g] = src; GL[g] = ln; g++; }
    }
    C[1]--; C[2] -= n; out_del(&OT, s);
    if (--TT.live[e] == 0) tx_del(&TT, e);
  }
  C[7] += g;
  i64 osum = 0; for (u64 j = 0; j < nout; j++) osum += OV[j];
  if (V < osum) C[4]++;                                    // outputs exceed the inputs found (fee is V - osum)
  C[6]++;
  if (V <= 0) return;
  ensure_runs(g + nout);
  i64 k = 0, off = 0; int stored = 0;
  for (u64 j = 0; j < nout; j++) {
    i64 v = OV[j]; if (v <= 0) continue;
    i64 start = RTOP, cnt = 0, rem = v;
    while (rem > 0 && k < g) {
      i64 take = GL[k] - off; if (take > rem) take = rem;
      if (cnt > 0 && RS[start + cnt - 1] == GS[k]) RL[start + cnt - 1] += take;
      else { RS[start + cnt] = GS[k]; RL[start + cnt] = take; cnt++; }
      rem -= take; off += take; if (off == GL[k]) { k++; off = 0; }
    }
    RTOP += cnt;
    u64 s = out_put(&OT, ob + j); OT.k[s] = ob + j; OT.val[s] = v; OT.rst[s] = start; OT.rc[s] = (int32_t)cnt;
    C[1]++; C[2] += cnt; stored++;
  }
  if (stored > 0) {
    int f; u64 e = tx_put(&TT, txid, &f);
    if (!f) C[5]++;                                        // txid already live: earlier outputs orphaned
    TT.base[e] = ob; TT.nout[e] = (int32_t)nout; TT.live[e] = stored;
  }
}

// ---------------- digest, rows, checkpoints ----------------
static void digest(u64 *d1, u64 *d2) {
  u64 a = 0, b = 0;
  for (u64 s = 0; s <= OT.mask; s++) if (OT.k[s] != -1) {
    u64 h = mix((u64)OT.k[s] ^ 0x1234567ULL) ^ mix((u64)OT.val[s] + 77);
    for (i64 r = 0; r < OT.rc[s]; r++) h = mix(h ^ mix((u64)RS[OT.rst[s] + r] * 31 + (u64)RL[OT.rst[s] + r]));
    a += h; b ^= mix(h + 0x9e3779b97f4a7c15ULL);
  }
  for (u64 s = 0; s <= TT.mask; s++) if (TT.used[s]) {
    u64 x; memcpy(&x, TT.id[s], 8); u64 y; memcpy(&y, TT.id[s] + 24, 8);
    u64 h = mix(x ^ mix(y) ^ mix((u64)TT.base[s] * 3 + (u64)TT.nout[s] * 5 + (u64)TT.live[s]));
    a += h; b ^= mix(h + 0x51ed27ULL);
  }
  *d1 = a; *d2 = b;
}

static FILE *ROWS; static double T0;
static void row(i64 h) {
  // run-count distribution over live outputs with runs
  i64 maxc = 0, n = 0; double sum = 0;
  for (u64 s = 0; s <= OT.mask; s++) if (OT.k[s] != -1 && OT.rc[s] > 0) { n++; sum += OT.rc[s]; if (OT.rc[s] > maxc) maxc = OT.rc[s]; }
  i64 *hist = calloc(maxc + 2, 8);
  for (u64 s = 0; s <= OT.mask; s++) if (OT.k[s] != -1 && OT.rc[s] > 0) hist[OT.rc[s]]++;
  // numpy percentile (linear) then int(): value at fractional rank q*(n-1)
  i64 pv[3]; double qs[3] = {0.5, 0.9, 0.99};
  for (int qi = 0; qi < 3; qi++) {
    if (n == 0) { pv[qi] = 0; continue; }
    double pos = qs[qi] * (n - 1); i64 lo = (i64)pos, hi = lo + 1 < n ? lo + 1 : lo; double fr = pos - lo;
    i64 vlo = 0, vhi = 0, cum = 0;
    for (i64 c = 1; c <= maxc; c++) { cum += hist[c]; if (!vlo && cum > lo) vlo = c; if (cum > hi) { vhi = c; break; } }
    pv[qi] = (i64)(vlo + (vhi - vlo) * fr);
  }
  free(hist);
  u64 d1, d2; digest(&d1, &d2);
  fprintf(ROWS, "{\"block\": %lld, \"live_out\": %lld, \"runs\": %lld, \"nsrc\": %lld, \"txs\": %lld, \"missing\": %lld, "
          "\"value_mismatch\": %lld, \"dup_outputs\": %lld, \"in_runs\": %lld, \"run\": {\"mean\": %.3f, \"p50\": %lld, "
          "\"p90\": %lld, \"p99\": %lld, \"max\": %lld}, \"live_tx\": %lld, \"digest\": \"%016llx%016llx\", "
          "\"rss_gb\": %.2f, \"secs\": %.1f}\n",
          (long long)h, (long long)C[1], (long long)C[2], (long long)C[0], (long long)C[6], (long long)C[3], (long long)C[4],
          (long long)C[5], (long long)C[7], n ? sum / n : 0.0, (long long)pv[0], (long long)pv[1], (long long)pv[2],
          (long long)maxc, (long long)TT.n, (unsigned long long)d1, (unsigned long long)d2, rss_gb(), now() - T0);
  fflush(ROWS);
}

static void wr(FILE *f, const void *p, size_t n) { if (n && fwrite(p, 1, n, f) != n) die("checkpoint write"); }
static void rd(FILE *f, void *p, size_t n) { if (n && fread(p, 1, n, f) != n) die("checkpoint read"); }
static const char MAGIC[8] = "FIFOCK1";
static int KEEP = 0;   // --keep N: 0 keeps every checkpoint

static void checkpoint(const char *dir, i64 h) {
  char tmp[1024], fin[1024];
  snprintf(fin, sizeof fin, "%s/ckpt_%07lld.bin", dir, (long long)h); snprintf(tmp, sizeof tmp, "%s.tmp", fin);
  FILE *f = fopen(tmp, "wb"); if (!f) die("checkpoint open");
  wr(f, MAGIC, 8); i64 nh = h + 1; wr(f, &nh, 8); wr(f, &OBASE, 8); wr(f, C, sizeof C);
  wr(f, &OT.n, 8); wr(f, &TT.n, 8); wr(f, &C[2], 8);
  for (u64 s = 0; s <= OT.mask; s++) if (OT.k[s] != -1) {
    wr(f, &OT.k[s], 8); wr(f, &OT.val[s], 8); wr(f, &OT.rc[s], 4);
    wr(f, RS + OT.rst[s], OT.rc[s] * 4); wr(f, RL + OT.rst[s], OT.rc[s] * 8);
  }
  for (u64 s = 0; s <= TT.mask; s++) if (TT.used[s]) {
    wr(f, TT.id[s], 32); wr(f, &TT.base[s], 8); wr(f, &TT.nout[s], 4); wr(f, &TT.live[s], 4);
  }
  wr(f, MAGIC, 8);
  if (fflush(f) || fsync(fileno(f)) || fclose(f)) die("checkpoint flush");
  if (rename(tmp, fin)) die("checkpoint rename");
  int dfd = open(dir, O_RDONLY); if (dfd >= 0) { fsync(dfd); close(dfd); }
  if (KEEP > 0) {   // keep the newest KEEP checkpoints; older ones go only after the new one is durable
    char old[1024]; snprintf(old, sizeof old, "%s/ckpt_%07lld.bin", dir, (long long)(h - 10000LL * KEEP));
    unlink(old);
  }
}

static void resume(const char *path) {
  FILE *f = fopen(path, "rb"); if (!f) die("resume open");
  char m[8]; rd(f, m, 8); if (memcmp(m, MAGIC, 8)) die("bad checkpoint magic");
  i64 no, nt, nr; rd(f, &NEXT_H, 8); rd(f, &OBASE, 8); rd(f, C, sizeof C); rd(f, &no, 8); rd(f, &nt, 8); rd(f, &nr, 8);
  int bits = 10; while ((1LL << bits) * 0.75 < no * 1.3) bits++; out_init(&OT, bits);
  bits = 10; while ((1LL << bits) * 0.75 < nt * 1.3) bits++; tx_init(&TT, bits);
  RCAP = nr + (nr >> 1) + (1 << 20); RS = xrealloc(0, RCAP * 4); RL = xrealloc(0, RCAP * 8); RTOP = 0;
  for (i64 i = 0; i < no; i++) {
    i64 k, v; int32_t rc; rd(f, &k, 8); rd(f, &v, 8); rd(f, &rc, 4);
    u64 s = out_put(&OT, k); OT.k[s] = k; OT.val[s] = v; OT.rc[s] = rc; OT.rst[s] = RTOP;
    rd(f, RS + RTOP, rc * 4); rd(f, RL + RTOP, rc * 8); RTOP += rc;
  }
  for (i64 i = 0; i < nt; i++) {
    u8 id[32]; int fr; rd(f, id, 32); u64 s = tx_put(&TT, id, &fr);
    rd(f, &TT.base[s], 8); rd(f, &TT.nout[s], 4); rd(f, &TT.live[s], 4);
  }
  rd(f, m, 8); if (memcmp(m, MAGIC, 8)) die("checkpoint tail missing");
  if (RTOP != nr || OT.n != no || TT.n != nt) die("checkpoint counts disagree");
  fclose(f);
  fprintf(stderr, "resumed at height %lld: %lld live outputs, %lld runs, %lld live txs\n",
          (long long)NEXT_H, (long long)no, (long long)nr, (long long)nt);
}

int main(int argc, char **argv) {
  const char *chain = 0, *bdir = 0, *xhex = "0000000000000000", *ck = 0, *res = 0, *rows = 0;
  i64 last = 1LL << 40, stop_after = -1; double max_gb = 1e9;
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
  if (res) resume(res);
  else { out_init(&OT, 20); tx_init(&TT, 20); RCAP = 1 << 22; RS = xrealloc(0, RCAP * 4); RL = xrealloc(0, RCAP * 8); NEXT_H = 0; }
  int fds[100000]; for (int i = 0; i < 100000; i++) fds[i] = -1;
  u8 *buf = 0; i64 bcap = 0;
  const char *stop = "end of range";
  for (i64 h = NEXT_H; h <= last; h++) {
    u32 fno = loc[4 * h], off = loc[4 * h + 1], len = loc[4 * h + 2];
    if (fds[fno] < 0) {
      char p[1024]; snprintf(p, sizeof p, "%s/blk%05u.dat", bdir, fno); fds[fno] = open(p, O_RDONLY);
      if (fds[fno] < 0) die("blk open");
    }
    if (len > bcap) { bcap = len * 2; buf = xrealloc(buf, bcap); }
    if (pread(fds[fno], buf, len, off) != (ssize_t)len) die("blk read");
    for (u32 i = 0; i < len; i++) buf[i] ^= key[(off + i) % 8];
    i64 p = 80; u64 ntx = rdvar(buf, &p);
    for (u64 t = 0; t < ntx; t++) { i64 st = p; process_tx(buf, st, &p, t == 0); }
    if (p != len) { fprintf(stderr, "block %lld: parsed %lld of %u bytes\n", (long long)h, (long long)p, len); die("parse"); }
    if ((h + 1) % 10000 == 0 || h == last) {
      row(h);
      if (ck) checkpoint(ck, h);
      if (h == stop_after) { stop = "stop-after"; break; }
      if (rss_gb() > max_gb) { stop = "memory cap"; break; }
    }
  }
  fprintf(stderr, "stop: %s, %.1f s, peak rss %.2f GB\n", stop, now() - T0, rss_gb());
  return 0;
}
