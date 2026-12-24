// Exact reach within H spends for a uniform sample of transactions, 64 sources per breadth-first pass (Section 6).
//   reach_exact64 <graph.sgf.gz> <out dir> [H=60] [sample=200] [seed=1]
//
// Node = transaction. Edge p -> c when c spends an output of p. Children always have a larger index than their
// parent. The output exact.tsv has one line per sampled source and hop count h <= H with the number of transactions
// reachable from the source by a spend chain of at most h steps, the source included.
//
// Graph file SGF1, gzip, little endian: magic "SGF1", u32 version, u32, 32 bytes tip hash, u32 number of blocks,
// then records: 'B' (u32, 32 bytes hash, u32), 'X' (u64), 'E' (u64 transactions, u64 inputs, u64 outputs),
// 'T' (u64 index, 32 bytes txid, u32 n_in, u32 n_out, u64, u64, u64 first output number, u8 flags (1 = coinbase),
// n_in u64 spent output numbers, n_out u64 values).
//
// Build: cc -O3 reach_exact64.c -o reach_exact64 -lz -lpthread -lm
// The HyperLogLog routines further down are not used by this program.

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>
#include <time.h>
#include <pthread.h>
// -DLANES32: 32 sources per pass in u32 bitsets, half the bitset memory (12 bytes per tx instead of 24);
// -DLANES16: 16 per pass, a quarter (6 bytes per tx)
#ifdef LANES16
typedef uint16_t lane_t;
#define NLANE 16
#define LCTZ __builtin_ctz
#elif defined(LANES32)
typedef uint32_t lane_t;
#define NLANE 32
#define LCTZ __builtin_ctz
#else
typedef uint64_t lane_t;
#define NLANE 64
#define LCTZ __builtin_ctzll
#endif
#include <zlib.h>
#include <sys/stat.h>

#ifndef M_REG
#define M_REG 32  // registers per sketch; 32 keeps the sketches small
#endif
#define M M_REG
#define P (M == 16 ? 4 : M == 32 ? 5 : 6)

static gzFile gz;
static void rd(void *b, size_t n) {
    size_t got = 0;
    while (got < n) {
        int r = gzread(gz, (char *)b + got, (unsigned)(n - got));
        if (r <= 0) { fprintf(stderr, "short read\n"); exit(1); }
        got += (size_t)r;
    }
}
static uint32_t r32(void) { uint32_t v; rd(&v, 4); return v; }
static uint64_t r64(void) { uint64_t v; rd(&v, 8); return v; }

static double now(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec + t.tv_nsec * 1e-9; }

static uint64_t mix(uint64_t x) {
    x += 0x9e3779b97f4a7c15ULL;
    x = (x ^ (x >> 30)) * 0xbf58476d1ce4e5b9ULL;
    x = (x ^ (x >> 27)) * 0x94d049bb133111ebULL;
    return x ^ (x >> 31);
}

// Ertl (2017), "New cardinality estimation algorithms for HyperLogLog sketches":
// the improved raw estimator, close to unbiased over the whole range for any m,
// with no empirical bias tables and no switch to linear counting.
#define Q (64 - P)
static double ertl_sigma(double x) {
    if (x == 1) return INFINITY;
    double y = 1, z = x, zp;
    do { x *= x; zp = z; z += x * y; y += y; } while (zp != z);
    return z;
}
static double ertl_tau(double x) {
    if (x == 0 || x == 1) return 0;
    double y = 1, z = 1 - x, zp;
    do { x = sqrt(x); zp = z; y *= 0.5; z -= (1 - x) * (1 - x) * y; } while (zp != z);
    return z / 3;
}
static double tau_t[M + 1], sigma_t[M + 1];  // m*tau(1 - k/m), m*sigma(k/m)
static void est_init(void) {
    for (int k = 0; k <= M; k++) { tau_t[k] = M * ertl_tau(1.0 - (double)k / M); sigma_t[k] = M * ertl_sigma((double)k / M); }
}
static double est(const uint8_t *r) {
    int C[Q + 2] = {0}, top = 0;
    for (int j = 0; j < M; j++) { int v = r[j] > Q + 1 ? Q + 1 : r[j]; C[v]++; if (v > top) top = v; }
    double z = tau_t[C[Q + 1]];
    for (int k = Q; k >= 1; k--) z = 0.5 * (z + C[k]);
    z += sigma_t[C[0]];
    return (M / (2.0 * log(2.0))) * M / z;
}


// ---- one batch of NLANE sources (bit-parallel BFS) ----
// Bit b of vis[v] says source b of the batch reaches v; fr holds the bits that arrived at
// the previous hop. One hop: every tx with frontier bits ORs them into its children, then
// the bits not yet visited become the next frontier. A tx in the shared giant reach set is
// read once per hop for all 64 sources instead of once per source.
// Sparse hops walk lists of the tx holding bits; a hop whose list would pass N/16 entries
// falls back to an ascending scan (children always sit above their parents).
// THREADS=<t> (env) runs t batches at once on the one graph, each thread with its own bitsets (3 lanes per tx
// plus the two lists); batches are independent, so exact.tsv is the same for any t. exact_partial.tsv then
// holds finished batches in the order they finish.
typedef struct { lane_t *vis, *fr, *nx; uint32_t *fl, *tl; uint64_t edge_reads, scan_hops, list_hops; } BS;
static uint32_t G_N, G_LCAP, *G_off, *G_ch, *G_src, *G_tg;
static int G_H, G_K, G_next;
static uint64_t *G_exact;
static size_t G_ntg;
static FILE *G_xp, *G_pf;
static pthread_mutex_t G_mu = PTHREAD_MUTEX_INITIALIZER;

static void batch(BS *s, int b0) {
    lane_t *vis = s->vis, *fr = s->fr, *nx = s->nx;
    uint32_t *fl = s->fl, *tl = s->tl, N = G_N, LCAP = G_LCAP, *off = G_off, *ch = G_ch, *src = G_src;
    int H = G_H, K = G_K;
    uint64_t *exact = G_exact, edge_reads = 0, scan_hops = 0, list_hops = 0;
    double tb = now();
    int nb = K - b0 < NLANE ? K - b0 : NLANE;
    memset(vis, 0, (size_t)N * sizeof(lane_t)); memset(fr, 0, (size_t)N * sizeof(lane_t));
    uint64_t cnt[64] = {0};
    uint32_t lo = UINT32_MAX, nfl = 0;  // lo: lowest tx holding frontier bits
    int fscan = 0;
    for (int b = 0; b < nb; b++) {
        uint32_t s = src[b0 + b];
        if (!fr[s]) fl[nfl++] = s;
        vis[s] |= (lane_t)1 << b; fr[s] |= (lane_t)1 << b; cnt[b] = 1;
        if (s < lo) lo = s;
    }
    for (int b = 0; b < nb; b++) exact[(size_t)(b0 + b) * (H + 1)] = cnt[b];
    for (int h = 1; h <= H; h++) {
        uint32_t nlo = UINT32_MAX, ntl = 0;
        int tscan = 0;
#define PUSH_CHILDREN(u) do { lane_t f = fr[u]; fr[u] = 0; \
            for (uint32_t e = off[u]; e < off[(u) + 1]; e++) { uint32_t v = ch[e]; \
                if (!tscan && !nx[v]) { if (ntl < LCAP) tl[ntl++] = v; else tscan = 1; } \
                nx[v] |= f; } \
            edge_reads += off[(u) + 1] - off[u]; } while (0)
        if (fscan) { for (uint32_t u = lo; u < N; u++) if (fr[u]) PUSH_CHILDREN(u); }
        else for (uint32_t i = 0; i < nfl; i++) PUSH_CHILDREN(fl[i]);
        nfl = 0; fscan = 0;
#define SETTLE(v) do { lane_t x = nx[v]; if (x) { nx[v] = 0; x &= ~vis[v]; if (x) { \
            vis[v] |= x; fr[v] = x; if ((v) < nlo) nlo = (v); \
            if (!fscan) { if (nfl < LCAP) fl[nfl++] = (v); else fscan = 1; } \
            while (x) { cnt[LCTZ(x)]++; x &= x - 1; } } } } while (0)
        if (tscan) { scan_hops++; for (uint32_t v = lo + 1; v < N; v++) SETTLE(v); }
        else { list_hops++; for (uint32_t i = 0; i < ntl; i++) SETTLE(tl[i]); }
        for (int b = 0; b < nb; b++) exact[(size_t)(b0 + b) * (H + 1) + h] = cnt[b];
        if (nlo == UINT32_MAX) {  // every frontier empty: reach is final
            for (int hh = h + 1; hh <= H; hh++) for (int b = 0; b < nb; b++) exact[(size_t)(b0 + b) * (H + 1) + hh] = cnt[b];
            break;
        }
        lo = nlo;
    }
    s->edge_reads += edge_reads; s->scan_hops += scan_hops; s->list_hops += list_hops;
    pthread_mutex_lock(&G_mu);
    if (G_pf) {
        fseeko(G_pf, (off_t)(b0 / NLANE) * G_ntg * 8, SEEK_SET);
        for (size_t i = 0; i < G_ntg; i++) { uint64_t m = vis[G_tg[i]]; fwrite(&m, 8, 1, G_pf); }
    }
    for (int k = b0; k < b0 + nb; k++) for (int h = 0; h <= H; h++)
        fprintf(G_xp, "%u\t%d\t%llu\n", src[k], h, (unsigned long long)exact[(size_t)k * (H + 1) + h]);
    fflush(G_xp);
    fprintf(stderr, "batch %d-%d in %.1fs (edge reads so far %.3e, scan/list hops %llu/%llu)\n", b0, b0 + nb - 1,
            now() - tb, (double)s->edge_reads, (unsigned long long)s->scan_hops, (unsigned long long)s->list_hops);
    pthread_mutex_unlock(&G_mu);
}

static void *worker(void *a) {
    BS *s = a;
    for (;;) {
        int b0 = __atomic_fetch_add(&G_next, NLANE, __ATOMIC_RELAXED);
        if (b0 >= G_K) return 0;
        batch(s, b0);
    }
}

int main(int argc, char **argv) {
    if (argc < 3) { fprintf(stderr, "usage: reach_exact64 graph.sgf.gz outdir [H] [sample] [seed]\n"); return 2; }
    const char *out = argv[2];
    int H = argc > 3 ? atoi(argv[3]) : 60;
    int K = argc > 4 ? atoi(argv[4]) : 200;
    uint64_t seed = argc > 5 ? strtoull(argv[5], 0, 10) : 1;
    mkdir(out, 0755);
    est_init();
    char path[4096];
    double t0 = now();

    // ---- pass 1: stream the graph, collect (parent, child) pairs ----
    gz = gzopen(argv[1], "rb");
    if (!gz) { perror("gzopen"); return 1; }
    gzbuffer(gz, 1 << 20);
    char magic[4]; rd(magic, 4);
    if (memcmp(magic, "SGF1", 4)) { fprintf(stderr, "not SGF1\n"); return 1; }
    uint32_t ver = r32(); (void)ver; r32(); uint8_t tip[32]; rd(tip, 32);
    uint32_t nblocks = r32();

    size_t cap_out = 70000000, cap_e = 60000000;
    uint32_t *out2tx = malloc(cap_out * 4);
    // parents grouped by child, in child order as the stream gives them: tx v's parents are ep[pin[v] .. pin[v + 1])
    uint32_t *ep = malloc(cap_e * 4);
    size_t cap_t = 30000000;
    uint32_t *pin = malloc(cap_t * 4);
    uint64_t ntx = 0, ne = 0, nout = 0, nin_total = 0, nblk = 0, ncoinbase = 0, nself_dup = 0;
    uint64_t E_tx = 0, E_in = 0, E_out = 0; int sawE = 0;
    uint64_t *ins = malloc(8 * 1000000);
    for (;;) {
        int tag = gzgetc(gz);
        if (tag < 0) break;
        if (tag == 'B') { r32(); uint8_t h[32]; rd(h, 32); r32(); nblk++; }
        else if (tag == 'X') { r64(); }
        else if (tag == 'E') { E_tx = r64(); E_in = r64(); E_out = r64(); sawE = 1; break; }
        else if (tag == 'T') {
            uint64_t idx = r64(); uint8_t txid[32]; rd(txid, 32);
            uint32_t nin = r32(), no = r32(); r64(); r64(); uint64_t first = r64(); uint8_t fl; rd(&fl, 1);
            if (idx != ntx) { fprintf(stderr, "tx index gap at %llu\n", (unsigned long long)idx); return 1; }
            if (fl & 1) ncoinbase++;
            rd(ins, 8ull * nin);
            uint64_t vals[4096];
            for (uint32_t k = 0; k < no; k += 4096) { uint32_t n = no - k < 4096 ? no - k : 4096; rd(vals, 8ull * n); }
            if (first + no > cap_out) { cap_out = (first + no) * 5 / 4; out2tx = realloc(out2tx, cap_out * 4); }
            for (uint32_t k = 0; k < no; k++) out2tx[first + k] = (uint32_t)ntx;
            if (first + no > nout) nout = first + no;
            if (ntx + 1 >= cap_t) { cap_t = cap_t * 5 / 4; pin = realloc(pin, cap_t * 4); }
            pin[ntx] = (uint32_t)ne;
            uint32_t last = UINT32_MAX;
            for (uint32_t k = 0; k < nin; k++) {
                uint32_t p = out2tx[ins[k]];
                if (p == last) { nself_dup++; continue; }  // same parent as previous input
                last = p;
                if (ne == cap_e) { cap_e = cap_e * 5 / 4; ep = realloc(ep, cap_e * 4); }
                ep[ne++] = p;
            }
            nin_total += nin;
            ntx++;
        } else { fprintf(stderr, "bad tag %d\n", tag); return 1; }
    }
    gzclose(gz);
    free(out2tx); free(ins);
    if (!sawE || E_tx != ntx || E_in != nin_total || E_out != nout || nblk != nblocks) {
        fprintf(stderr, "E mismatch: tx %llu/%llu in %llu/%llu out %llu/%llu blocks %llu/%u\n",
                (unsigned long long)ntx, (unsigned long long)E_tx, (unsigned long long)nin_total, (unsigned long long)E_in,
                (unsigned long long)nout, (unsigned long long)E_out, (unsigned long long)nblk, nblocks);
        return 1;
    }
    double t1 = now();
    fprintf(stderr, "read %llu tx, %llu inputs, %llu edges (after adjacent dedup) in %.1fs\n",
            (unsigned long long)ntx, (unsigned long long)nin_total, (unsigned long long)ne, t1 - t0);

    // ---- CSR by parent; children appended in ascending child order, dedup adjacent ----
    // Filled from the last child down, each parent's list from its end, so no child array or fill cursors are
    // needed: off[p + 1] counts down to p's start, and the array is shifted by one at the end.
    uint32_t N = (uint32_t)ntx;
    if (ne > UINT32_MAX) { fprintf(stderr, "too many edges for 32-bit offsets\n"); return 1; }
    pin[N] = (uint32_t)ne;
    uint32_t *off = calloc((size_t)N + 1, 4);
    for (uint64_t e = 0; e < ne; e++) off[ep[e] + 1]++;
    for (uint32_t i = 0; i < N; i++) off[i + 1] += off[i];
    uint32_t *ch = malloc(ne * 4);
    for (uint32_t v = N; v-- > 0;)
        for (uint32_t e = pin[v]; e < pin[v + 1]; e++) {
            uint32_t p = ep[e];
            if (v <= p) { fprintf(stderr, "edge not forward %u->%u\n", p, v); return 1; }
            ch[--off[p + 1]] = v;
        }
    free(ep); free(pin);
    memmove(off, off + 1, (size_t)N * 4); off[N] = (uint32_t)ne;
    // compact duplicates (same child twice under one parent: adjacent because children ascend)
    uint64_t w = 0, ndup = 0;
    for (uint32_t i = 0; i < N; i++) {
        uint64_t a = off[i], b = off[i + 1]; off[i] = w;
        uint32_t last = UINT32_MAX;
        for (uint64_t e = a; e < b; e++) { if (ch[e] == last) { ndup++; continue; } last = ch[e]; ch[w++] = ch[e]; }
    }
    off[N] = w; ne = w;
    double t2 = now();
    fprintf(stderr, "CSR: %llu distinct parent->child edges (%llu dups dropped) in %.1fs\n", (unsigned long long)ne, (unsigned long long)ndup, t2 - t1);

    // ---- exact bounded reach for K sampled sources, NLANE at a time ----
    // Sources follow a fixed sequence, so the first K sources are the same in every run with the same seed.
    int T = getenv("THREADS") ? atoi(getenv("THREADS")) : 1;
    if (T < 1) T = 1;
    uint32_t LCAP = N / 16 + 64;
    BS *bs = calloc(T, sizeof(BS));
    for (int t = 0; t < T; t++) {
        bs[t].vis = calloc(N, sizeof(lane_t)); bs[t].fr = calloc(N, sizeof(lane_t)); bs[t].nx = calloc(N, sizeof(lane_t));
        bs[t].fl = malloc((size_t)LCAP * 4); bs[t].tl = malloc((size_t)LCAP * 4);
        if (!bs[t].vis || !bs[t].fr || !bs[t].nx || !bs[t].fl || !bs[t].tl) { fprintf(stderr, "no memory for bitsets\n"); return 1; }
    }
    uint32_t *src = malloc((size_t)K * 4);
    uint64_t *exact = calloc((size_t)K * (H + 1), 8);
    uint64_t rs = mix(seed ^ 0xa11ba115ULL);
    // SRC_LO / SRC_HI (env) restrict the uniform sample to tx ids [lo, hi): a stratum for the time-curve model
    uint64_t lo = getenv("SRC_LO") ? strtoull(getenv("SRC_LO"), 0, 10) : 0;
    uint64_t hi = getenv("SRC_HI") ? strtoull(getenv("SRC_HI"), 0, 10) : N;
    if (hi > N) hi = N;
    if (lo >= hi) { fprintf(stderr, "empty source range\n"); return 1; }
    for (int k = 0; k < K; k++) { rs = mix(rs); src[k] = (uint32_t)(lo + rs % (hi - lo)); }
    // TARGETS (env): file of u32 tx ids. After each batch of 64 sources, write each target's visit mask
    // (bit b = source b0+b reaches the target within H) to <out>/pairs.u64: batch-major, one u64 per target.
    uint32_t *tg = 0; size_t ntg = 0; FILE *pf = 0;
    if (getenv("TARGETS")) {
        FILE *tf = fopen(getenv("TARGETS"), "rb");
        if (!tf) { perror("TARGETS"); return 1; }
        fseek(tf, 0, SEEK_END); ntg = (size_t)ftell(tf) / 4; fseek(tf, 0, SEEK_SET);
        tg = malloc(ntg * 4 + 4);
        if (fread(tg, 4, ntg, tf) != ntg) { fprintf(stderr, "short TARGETS read\n"); return 1; }
        fclose(tf);
        for (size_t i = 0; i < ntg; i++) if (tg[i] >= N) { fprintf(stderr, "target %u out of range\n", tg[i]); return 1; }
        snprintf(path, sizeof path, "%s/pairs.u64", out);
        pf = fopen(path, "wb");
    }
    snprintf(path, sizeof path, "%s/exact_partial.tsv", out);
    FILE *xp = fopen(path, "w");
    fprintf(xp, "source_tx\th\texact_reach\n");
    G_N = N; G_LCAP = LCAP; G_off = off; G_ch = ch; G_src = src; G_tg = tg; G_H = H; G_K = K; G_next = 0;
    G_exact = exact; G_ntg = ntg; G_xp = xp; G_pf = pf;
    if (T == 1) worker(&bs[0]);
    else {
        pthread_t *th = malloc(T * sizeof(pthread_t));
        for (int t = 0; t < T; t++) pthread_create(&th[t], 0, worker, &bs[t]);
        for (int t = 0; t < T; t++) pthread_join(th[t], 0);
    }
    uint64_t edge_reads = 0;
    for (int t = 0; t < T; t++) edge_reads += bs[t].edge_reads;
    fclose(xp);
    double t3 = now();
    fprintf(stderr, "exact reach for %d sources in %.1fs (%d threads)\n", K, t3 - t2, T);

    snprintf(path, sizeof path, "%s/exact.tsv", out);
    FILE *xf = fopen(path, "w");
    fprintf(xf, "source_tx\th\texact_reach\n");
    for (int k = 0; k < K; k++) for (int h = 0; h <= H; h++)
        fprintf(xf, "%u\t%d\t%llu\n", src[k], h, (unsigned long long)exact[(size_t)k * (H + 1) + h]);
    fclose(xf);
    if (pf) fclose(pf);
    snprintf(path, sizeof path, "%s/summary.json", out);
    FILE *sf = fopen(path, "w");
    fprintf(sf, "{\"transactions\": %u, \"edges_distinct\": %llu, \"H\": %d, \"sample\": %d, \"seed\": %llu, "
                "\"edge_reads\": %llu, \"read_s\": %.1f, \"csr_s\": %.1f, \"exact_s\": %.1f}\n",
            N, (unsigned long long)ne, H, K, (unsigned long long)seed, (unsigned long long)edge_reads, t1 - t0, t2 - t1, t3 - t2);
    fclose(sf);
    return 0;
}
