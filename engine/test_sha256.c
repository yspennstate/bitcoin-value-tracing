/* test_sha256.c - checks sha256.h against the FIPS 180-4 example vectors, a Bitcoin block hash, and (on macOS, built with
 * -DCOMPARE_CC) the system CommonCrypto on random inputs of every length from 0 to 1,000 bytes plus random lengths to 100,000.
 * cc -O2 -o test_sha256 test_sha256.c [-DCOMPARE_CC] && ./test_sha256 */
#include <stdio.h>
#include <stdlib.h>
#include "sha256.h"
#ifdef COMPARE_CC
#include <CommonCrypto/CommonDigest.h>
#endif

static void hex(const uint8_t *h, char *s) { for (int i = 0; i < 32; i++) sprintf(s + 2 * i, "%02x", h[i]); }

static int check(const char *name, const void *d, size_t n, const char *want) {
  uint8_t h[32]; char s[65]; sha256(d, n, h); hex(h, s);
  int ok = strcmp(s, want) == 0; printf("%s %s\n", ok ? "ok  " : "FAIL", name); return ok;
}

static uint8_t hexbyte(const char *p) { unsigned v; sscanf(p, "%2x", &v); return (uint8_t)v; }

int main(void) {
  int ok = 1;
  ok &= check("empty", "", 0, "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855");
  ok &= check("abc", "abc", 3, "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad");
  ok &= check("448-bit", "abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq", 56,
              "248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1");
  /* Bitcoin genesis block header: double SHA-256, displayed byte-reversed */
  const char *gh = "0100000000000000000000000000000000000000000000000000000000000000000000003ba3edfd7a7b12b27ac72c3e67768f617fc81bc3888a51323a9fb8aa4b1e5e4a29ab5f49ffff001d1dac2b7c";
  uint8_t hdr[80], h1[32], h2[32]; char s[65], r[65];
  for (int i = 0; i < 80; i++) hdr[i] = hexbyte(gh + 2 * i);
  sha256(hdr, 80, h1); sha256(h1, 32, h2);
  for (int i = 0; i < 32; i++) sprintf(r + 2 * i, "%02x", h2[31 - i]);
  int g = strcmp(r, "000000000019d6689c085ae165831e934ff763ae46a2a6c172b3f1b60a8ce26f") == 0;
  printf("%s genesis block hash\n", g ? "ok  " : "FAIL"); ok &= g; (void)s;
#ifdef COMPARE_CC
  uint8_t *buf = malloc(100000), a[32], b[32]; srand(12345); long bad = 0, tot = 0;
  for (int i = 0; i < 100000; i++) buf[i] = (uint8_t)rand();
  for (int n = 0; n <= 1000; n++, tot++) { sha256(buf, n, a); CC_SHA256(buf, (CC_LONG)n, b); bad += memcmp(a, b, 32) != 0; }
  for (int t = 0; t < 20000; t++, tot++) {
    int n = rand() % 100001, off = rand() % 64; if (n + off > 100000) n = 100000 - off;
    sha256(buf + off, n, a); CC_SHA256(buf + off, (CC_LONG)n, b); bad += memcmp(a, b, 32) != 0;
  }
  printf("%s CommonCrypto agreement: %ld of %ld inputs differ\n", bad ? "FAIL" : "ok  ", bad, tot); ok &= bad == 0; free(buf);
#endif
  printf(ok ? "ALL OK\n" : "SOME FAILED\n"); return ok ? 0 : 1;
}
