// ck_digest: the row digest of a FIFOCK1 checkpoint, streamed, with no tables in memory.
//   ./ck_digest CKPT [CKPT ...]
// Prints, per file: next height, live outputs, runs, live txs and the same order-free digest fifo_native prints in
// its rows (sum and xor of one hash per live output and per live tx). It shares only the hash formula with the
// engines, so it checks a checkpoint written by either of them without a 3-5 GB resume.
// Also checks every output's runs add up to its value. Build: cc -O3 -o ck_digest ck_digest.c -lz
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <zlib.h>
typedef int64_t i64; typedef uint64_t u64;
static u64 mix(u64 x) { x ^= x >> 33; x *= 0xff51afd7ed558ccdULL; x ^= x >> 33; x *= 0xc4ceb9fe1a85ec53ULL; x ^= x >> 33; return x; }
static void rd(gzFile f, void *p, size_t n) {
  char *q = p;
  while (n) { unsigned k = n > (1u << 30) ? 1u << 30 : (unsigned)n; if (gzread(f, q, k) != (int)k) { fprintf(stderr, "short read\n"); exit(1); } q += k; n -= k; }
}
int main(int argc, char **argv) {
  int32_t *S = 0; i64 *L = 0; i64 cap = 0;
  for (int a = 1; a < argc; a++) {
    gzFile f = gzopen(argv[a], "rb"); if (!f) { perror(argv[a]); return 1; }
    gzbuffer(f, 1 << 20);
    char m[8]; rd(f, m, 8); if (memcmp(m, "FIFOCK1", 8)) { fprintf(stderr, "%s: bad magic\n", argv[a]); return 1; }
    i64 nh, obase, C[8], no, nt, nr, runs = 0, bad = 0; rd(f, &nh, 8); rd(f, &obase, 8); rd(f, C, 64); rd(f, &no, 8); rd(f, &nt, 8); rd(f, &nr, 8);
    u64 A = 0, B = 0;
    for (i64 i = 0; i < no; i++) {
      i64 k, v; int32_t rc; rd(f, &k, 8); rd(f, &v, 8); rd(f, &rc, 4);
      if (rc > cap) { cap = rc * 2; S = realloc(S, cap * 4); L = realloc(L, cap * 8); if (!S || !L) return 1; }
      rd(f, S, (size_t)rc * 4); rd(f, L, (size_t)rc * 8); runs += rc;
      u64 h = mix((u64)k ^ 0x1234567ULL) ^ mix((u64)v + 77); i64 sum = 0;
      for (i64 r = 0; r < rc; r++) { h = mix(h ^ mix((u64)S[r] * 31 + (u64)L[r])); sum += L[r]; }
      if (sum != v) bad++;
      A += h; B ^= mix(h + 0x9e3779b97f4a7c15ULL);
    }
    for (i64 i = 0; i < nt; i++) {
      unsigned char id[32]; i64 bb; int32_t n_, lv; rd(f, id, 32); rd(f, &bb, 8); rd(f, &n_, 4); rd(f, &lv, 4);
      u64 x, y; memcpy(&x, id, 8); memcpy(&y, id + 24, 8);
      u64 h = mix(x ^ mix(y) ^ mix((u64)bb * 3 + (u64)n_ * 5 + (u64)lv));
      A += h; B ^= mix(h + 0x51ed27ULL);
    }
    rd(f, m, 8); if (memcmp(m, "FIFOCK1", 8)) { fprintf(stderr, "%s: tail missing\n", argv[a]); return 1; }
    gzclose(f);
    printf("%s: height %lld live_out %lld runs %lld (header %lld) live_tx %lld digest %016llx%016llx value_mismatch %lld\n",
           argv[a], (long long)(nh - 1), (long long)no, (long long)runs, (long long)nr, (long long)nt,
           (unsigned long long)A, (unsigned long long)B, (long long)bad);
  }
  return 0;
}
