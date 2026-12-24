// flowsim: how marked ("tainted") value spreads through synthetic transaction
// graphs under several tracing rules.  Everything here is a random model; no
// real chain data is read.
//
//   flowsim mix    N= k= a= theta= tau= seed= reps= [pool= pi=] [rules=]
//   flowsim acct   N= b= s= theta= tau= burn= seed= reps= [rules=]
//   flowsim source b= T= steps= reps= seed=
//   flowsim rot    N= k= a= theta= tx= M= seed=
//   flowsim replay            (transaction list on stdin, used by the tests)
//
// Output is CSV: time,rule,metric,n,mean,m2   (m2 = sum of squared deviations,
// so that files from different processes can be pooled).

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <map>
#include <string>
#include <tuple>
#include <vector>

typedef int64_t i64;
typedef uint64_t u64;

struct Rng {  // xoshiro256++ seeded by splitmix64
  u64 s[4];
  explicit Rng(u64 seed) {
    for (int i = 0; i < 4; i++) {
      u64 z = (seed += 0x9e3779b97f4a7c15ULL);
      z = (z ^ (z >> 30)) * 0xbf58476d1ce4e5b9ULL;
      z = (z ^ (z >> 27)) * 0x94d049bb133111ebULL;
      s[i] = z ^ (z >> 31);
    }
  }
  static u64 rotl(u64 x, int k) { return (x << k) | (x >> (64 - k)); }
  u64 next() {
    u64 r = rotl(s[0] + s[3], 23) + s[0], t = s[1] << 17;
    s[2] ^= s[0]; s[3] ^= s[1]; s[1] ^= s[2]; s[0] ^= s[3];
    s[2] ^= t; s[3] = rotl(s[3], 45);
    return r;
  }
  double unif() { return ((next() >> 11) + 0.5) * (1.0 / 9007199254740992.0); }
  u64 below(u64 n) { return (u64)(((__uint128_t)next() * n) >> 64); }
  double expo() { return -std::log(unif()); }
  double normal() {
    for (;;) {
      double x = 2 * unif() - 1, y = 2 * unif() - 1, r = x * x + y * y;
      if (r < 1 && r > 0) return x * std::sqrt(-2 * std::log(r) / r);
    }
  }
  double gamma(double a) {  // Marsaglia and Tsang
    if (a == 1.0) return expo();
    if (a < 1.0) return gamma(a + 1) * std::pow(unif(), 1 / a);
    double d = a - 1.0 / 3, c = 1 / std::sqrt(9 * d);
    for (;;) {
      double x = normal(), v = 1 + c * x;
      if (v <= 0) continue;
      v = v * v * v;
      if (std::log(unif()) < 0.5 * x * x + d - d * v + d * std::log(v)) return d * v;
    }
  }
};

// ---------------------------------------------------------------- statistics
struct Acc { double n = 0, mean = 0, m2 = 0; };
typedef std::tuple<double, std::string, std::string> Key;
static std::map<Key, Acc> g_stat;
static void note(double t, const char* rule, const char* metric, double x) {
  Acc& a = g_stat[Key(t, rule, metric)];
  a.n += 1;
  double d = x - a.mean;
  a.mean += d / a.n;
  a.m2 += d * (x - a.mean);
}
static void dump() {
  printf("time,rule,metric,n,mean,m2\n");
  for (auto& kv : g_stat)
    printf("%.10g,%s,%s,%.0f,%.12g,%.12g\n", std::get<0>(kv.first),
           std::get<1>(kv.first).c_str(), std::get<2>(kv.first).c_str(),
           kv.second.n, kv.second.mean, kv.second.m2);
}

// ---------------------------------------------------------------- arguments
static std::map<std::string, std::string> g_arg;
static double num(const char* k, double d) {
  auto it = g_arg.find(k);
  return it == g_arg.end() ? d : atof(it->second.c_str());
}
static bool has_rule(const char* r) {
  auto it = g_arg.find("rules");
  if (it == g_arg.end()) return true;
  return ("," + it->second + ",").find(std::string(",") + r + ",") != std::string::npos;
}
static std::vector<double> checkpoints(double tau) {
  static const double base[] = {0, 0.25, 0.5, 1, 1.5, 2, 3, 4, 5, 6, 8, 10, 12, 15, 20,
      25, 30, 40, 50, 60, 80, 100, 130, 160, 200, 250, 300, 400, 500, 650, 800, 1000,
      1500, 2000, 3000, 5000, 10000, 20000, 50000, 100000};
  std::vector<double> c;
  for (double x : base)
    if (x <= tau) c.push_back(x);
  return c;
}

// ---------------------------------------------------------------- runs
// A coin is a list of runs of consecutive units; a positive length is marked,
// a negative length is unmarked.
typedef std::vector<i64> Runs;
static inline void push_run(Runs& s, i64 r) {
  if (!s.empty() && ((s.back() > 0) == (r > 0))) s.back() += r;
  else s.push_back(r);
}
static inline i64 marked(const Runs& r) {
  i64 t = 0;
  for (i64 x : r) if (x > 0) t += x;
  return t;
}
// cut the stream into consecutive pieces of sizes w[0..m-1]
static void cut(const Runs& stream, const i64* w, int m, Runs* const* out) {
  size_t p = 0;
  i64 left = stream.empty() ? 0 : std::llabs(stream[0]);
  for (int j = 0; j < m; j++) {
    out[j]->clear();
    i64 need = w[j];
    while (need > 0) {
      i64 take = std::min(need, left);
      out[j]->push_back(stream[p] > 0 ? take : -take);
      need -= take;
      left -= take;
      if (left == 0 && ++p < stream.size()) left = std::llabs(stream[p]);
    }
  }
}

static void split_values(Rng& g, i64 S, int m, double a, i64* w) {
  if (a <= 0) {  // equal shares
    for (int j = 0; j < m; j++) w[j] = S / m + (j < S % m ? 1 : 0);
    return;
  }
  double e[64], tot = 0;
  for (int j = 0; j < m; j++) tot += (e[j] = g.gamma(a));
  double c = 0;
  i64 prev = 0, rest = S - m;
  for (int j = 0; j < m; j++) {
    c += e[j];
    i64 q = (j == m - 1) ? rest : std::min(rest, (i64)((double)rest * (c / tot)));
    if (q < prev) q = prev;
    w[j] = 1 + q - prev;
    prev = q;
  }
}

// ---------------------------------------------------------------- UTXO model
struct Utxo {
  bool f, rot, big, tiho, prop, pois;
  std::vector<i64> v;
  std::vector<Runs> F, R, B;
  std::vector<i64> H;
  std::vector<double> P;
  std::vector<char> Q;
  Runs st, tmp, buf[64];
  Utxo() {
    f = has_rule("fifo"); rot = has_rule("rot"); big = has_rule("large");
    tiho = has_rule("tiho"); prop = has_rule("prop"); pois = has_rule("poison");
  }
  void init(const std::vector<i64>& val, const std::vector<char>& mark) {
    v = val;
    size_t n = v.size();
    auto fill = [&](std::vector<Runs>& X) {
      X.assign(n, Runs());
      for (size_t i = 0; i < n; i++) X[i].assign(1, mark[i] ? v[i] : -v[i]);
    };
    if (f) fill(F);
    if (rot) fill(R);
    if (big) fill(B);
    if (tiho) { H.assign(n, 0); for (size_t i = 0; i < n; i++) if (mark[i]) H[i] = v[i]; }
    if (prop) { P.assign(n, 0); for (size_t i = 0; i < n; i++) if (mark[i]) P[i] = (double)v[i]; }
    if (pois) Q.assign(mark.begin(), mark.end());
  }
  // in[0..m-1]: coins spent (in listed order); their slots receive the outputs,
  // slot out[j] taking w[j] units, in listed order.
  void tx(const u64* in, const u64* out, const i64* w, int m, i64 S, Rng& rg) {
    Runs* o[64];
    for (int j = 0; j < m; j++) o[j] = &buf[j];
    auto apply = [&](std::vector<Runs>& X) {
      cut(st, w, m, o);
      for (int j = 0; j < m; j++) X[out[j]].swap(buf[j]);
    };
    if (f) {
      st.clear();
      for (int j = 0; j < m; j++) for (i64 r : F[in[j]]) push_run(st, r);
      apply(F);
    }
    if (rot) {  // FIFO started at a uniformly random point of the input circle
      tmp.clear();
      for (int j = 0; j < m; j++) for (i64 r : R[in[j]]) push_run(tmp, r);
      i64 off = (i64)rg.below((u64)S);
      st.clear();
      Runs head;
      size_t p = 0;
      i64 acc = 0;
      for (; p < tmp.size() && acc + std::llabs(tmp[p]) <= off; p++) {
        acc += std::llabs(tmp[p]);
        head.push_back(tmp[p]);
      }
      if (p < tmp.size()) {
        i64 before = off - acc, len = std::llabs(tmp[p]);
        int sg = tmp[p] > 0 ? 1 : -1;
        push_run(st, sg * (len - before));
        for (size_t q = p + 1; q < tmp.size(); q++) push_run(st, tmp[q]);
        for (i64 r : head) push_run(st, r);
        if (before > 0) push_run(st, sg * before);
      }
      apply(R);
    }
    if (big) {  // inputs by size, outputs by size, matched position for position
      u64 ii[64];
      int ord[64];
      for (int j = 0; j < m; j++) { ii[j] = in[j]; ord[j] = j; }
      std::stable_sort(ii, ii + m, [&](u64 x, u64 y) { return v[x] > v[y]; });
      std::stable_sort(ord, ord + m, [&](int x, int y) { return w[x] > w[y]; });
      st.clear();
      for (int j = 0; j < m; j++) for (i64 r : B[ii[j]]) push_run(st, r);
      i64 ws[64];
      for (int j = 0; j < m; j++) { ws[j] = w[ord[j]]; o[j] = &buf[ord[j]]; }
      cut(st, ws, m, o);
      for (int j = 0; j < m; j++) B[out[j]].swap(buf[j]);
      for (int j = 0; j < m; j++) o[j] = &buf[j];
    }
    if (tiho) {  // marked units go to the largest outputs first
      i64 T = 0;
      for (int j = 0; j < m; j++) T += H[in[j]];
      int ord[64];
      for (int j = 0; j < m; j++) ord[j] = j;
      std::stable_sort(ord, ord + m, [&](int x, int y) { return w[x] > w[y]; });
      for (int j = 0; j < m; j++) {
        i64 t = std::min(T, w[ord[j]]);
        H[out[ord[j]]] = t;
        T -= t;
      }
    }
    if (prop) {
      double T = 0;
      for (int j = 0; j < m; j++) T += P[in[j]];
      double frac = T / (double)S;
      for (int j = 0; j < m; j++) P[out[j]] = frac * (double)w[j];
    }
    if (pois) {
      char any = 0;
      for (int j = 0; j < m; j++) any |= Q[in[j]];
      for (int j = 0; j < m; j++) Q[out[j]] = any;
    }
    for (int j = 0; j < m; j++) v[out[j]] = w[j];
  }
  // metrics of one rule, given marked units t(i)
  template <class G>
  void measure(double time, const char* name, G t, double T0, double V, u64 pool) {
    size_t n = v.size();
    double th = T0 / V, T = 0, sq = 0, en = 0, sp = 0, sp2 = 0, half = 0, pure = 0, inpool = 0;
    size_t hold = 0, hold1 = 0;
    for (size_t i = 0; i < n; i++) {
      double ti = t(i), vi = (double)v[i], p = ti / vi, d = ti - th * vi;
      T += ti;
      sq += ti * ti;
      en += d * d / vi;
      sp += p - th;
      sp2 += (p - th) * (p - th);
      if (ti >= 1) hold++;
      if (p >= 0.01) hold1++;
      if (p >= 0.5) half += ti;
      if (p >= 0.999) pure += ti;
      if (i < pool) inpool += ti;
    }
    note(time, name, "total", T / T0);
    if (th > 0 && th < 1) note(time, name, "energy", en / (V * th * (1 - th)));
    note(time, name, "D", (double)n * sp2 - sp * sp);
    note(time, name, "holders", (double)hold / n);
    note(time, name, "holders1pct", (double)hold1 / n);
    note(time, name, "share_half", half / T0);
    note(time, name, "share_pure", pure / T0);
    note(time, name, "eff_holders", sq > 0 ? T * T / sq / n : 0);
    if (pool) note(time, name, "pool_share", inpool / T0);
  }
  void report(double time, double T0, u64 pool) {
    size_t n = v.size();
    double V = 0;
    for (i64 x : v) V += (double)x;
    auto runs = [&](std::vector<Runs>& X, const char* nm) {
      measure(time, nm, [&](size_t i) { return (double)marked(X[i]); }, T0, V, pool);
      size_t c = 0;
      for (auto& r : X) c += r.size();
      note(time, nm, "runs", (double)c / n);
    };
    if (f) runs(F, "fifo");
    if (rot) runs(R, "rot");
    if (big) runs(B, "large");
    if (tiho) measure(time, "tiho", [&](size_t i) { return (double)H[i]; }, T0, V, pool);
    if (prop) measure(time, "prop", [&](size_t i) { return P[i]; }, T0, V, pool);
    if (pois) {
      double val = 0;
      size_t c = 0;
      for (size_t i = 0; i < n; i++)
        if (Q[i]) { val += (double)v[i]; c++; }
      note(time, "poison", "total", val / T0);
      note(time, "poison", "value_share", val / V);
      note(time, "poison", "holders", (double)c / n);
    }
  }
};

static const double MEAN_UNITS = 4294967296.0;  // mean coin value in units

static std::vector<i64> initial_values(Rng& g, size_t n, double a) {
  std::vector<i64> v(n, (i64)MEAN_UNITS);
  if (a > 0) {
    std::vector<double> e(n);
    double tot = 0;
    for (auto& x : e) tot += (x = g.gamma(a));
    for (size_t i = 0; i < n; i++) v[i] = std::max<i64>(1, (i64)(e[i] / tot * n * MEAN_UNITS));
  }
  return v;
}
// mark round(theta*n) slots in [lo,n); theta = 0 marks a single slot
static std::vector<char> initial_marks(Rng& g, size_t n, size_t lo, double theta) {
  std::vector<char> mark(n, 0);
  size_t want = theta > 0 ? (size_t)llround(theta * (n - lo)) : 1, got = 0;
  want = std::max<size_t>(1, std::min(want, n - lo));
  while (got < want) {
    size_t i = lo + g.below(n - lo);
    if (!mark[i]) { mark[i] = 1; got++; }
  }
  return mark;
}

static void draw_distinct(Rng& g, u64 lo, u64 n, u64* out, int m) {
  for (int j = 0; j < m; j++) {
    for (;;) {
      u64 x = lo + g.below(n);
      int q = 0;
      for (; q < j; q++) if (out[q] == x) break;
      if (q == j) { out[j] = x; break; }
    }
  }
}

static void run_mix() {
  size_t N = (size_t)num("N", 1000);
  int k = (int)num("k", 2);
  double a = num("a", 1), theta = num("theta", 0.1), tau = num("tau", 50), pi = num("pi", 0);
  size_t pool = (size_t)num("pool", 0);
  int reps = (int)num("reps", 1);
  u64 seed = (u64)num("seed", 1);
  size_t n = N + pool;
  if (k > 32 || (size_t)k > N) { fprintf(stderr, "bad k\n"); exit(1); }
  if (pool && pool < (size_t)k) { fprintf(stderr, "pool smaller than k\n"); exit(1); }
  double pergen = (double)n / k;
  std::vector<double> ck;  // checkpoints in transactions
  if (g_arg.count("tx")) {  // every=tx/points
    double total = num("tx", 0), pts = num("points", 20);
    for (int i = 0; i <= (int)pts; i++) ck.push_back(std::floor(total * i / pts));
  } else {
    for (double c : checkpoints(tau)) ck.push_back(std::floor(c * pergen));
  }
  for (int r = 0; r < reps; r++) {
    Rng g(seed * 1000003ULL + r), rg(seed * 7919ULL + 13 + r * 104729ULL);
    std::vector<i64> v = initial_values(g, n, a);
    std::vector<char> mark = initial_marks(g, n, pool, theta);
    Utxo U;
    U.init(v, mark);
    double T0 = 0;
    for (size_t i = 0; i < n; i++) if (mark[i]) T0 += (double)v[i];
    u64 done = 0;
    u64 in[64], out[64];
    i64 w[64];
    for (double c : ck) {
      for (; done < (u64)c; done++) {
        if (pool && g.unif() < pi) {
          // one user coin and k-1 pool coins; one output goes back to the user side
          draw_distinct(g, pool, N, in, 1);
          draw_distinct(g, 0, pool, in + 1, k - 1);
          for (int j = k - 1; j > 0; j--) std::swap(in[j], in[g.below(j + 1)]);
          for (int j = 0; j < k; j++) out[j] = in[j];
        } else {
          draw_distinct(g, pool, N, in, k);
          for (int j = 0; j < k; j++) out[j] = in[j];
        }
        i64 S = 0;
        for (int j = 0; j < k; j++) S += U.v[in[j]];
        split_values(g, S, k, a, w);
        U.tx(in, out, w, k, S, rg);
      }
      double t = g_arg.count("tx") ? c : (c == 0 ? 0 : std::floor(c / pergen * 1000 + 0.5) / 1000);
      U.report(t, T0, pool);
    }
  }
}

// ------------------------------------------- proportional = mean of rotations
static void run_rot() {
  size_t N = (size_t)num("N", 50);
  int k = (int)num("k", 2);
  double a = num("a", 1), theta = num("theta", 0.2);
  u64 tx = (u64)num("tx", 200), M = (u64)num("M", 100000), seed = (u64)num("seed", 1);
  g_arg["rules"] = "rot,prop,fifo";
  std::vector<double> sum(N, 0), prop(N, 0), fifo(N, 0);
  double meanv = 0;
  u64 next = 10;
  for (u64 m = 1; m <= M; m++) {
    Rng g(seed), rg(seed * 31 + m * 2654435761ULL);  // same graph, new rotations
    std::vector<i64> v = initial_values(g, N, a);
    std::vector<char> mark = initial_marks(g, N, 0, theta);
    Utxo U;
    U.init(v, mark);
    u64 in[64], out[64];
    i64 w[64];
    for (u64 s = 0; s < tx; s++) {
      draw_distinct(g, 0, N, in, k);
      for (int j = 0; j < k; j++) out[j] = in[j];
      i64 S = 0;
      for (int j = 0; j < k; j++) S += U.v[in[j]];
      split_values(g, S, k, a, w);
      U.tx(in, out, w, k, S, rg);
    }
    for (size_t i = 0; i < N; i++) sum[i] += (double)marked(U.R[i]);
    if (m == 1) {
      for (size_t i = 0; i < N; i++) {
        prop[i] = U.P[i];
        fifo[i] = (double)marked(U.F[i]);
      }
      meanv = 0;
      for (i64 x : U.v) meanv += (double)x / N;
    }
    if (m == next || m == M) {
      double e = 0, ef = 0;
      for (size_t i = 0; i < N; i++) {
        double d = sum[i] / m - prop[i], df = fifo[i] - prop[i];
        e += d * d / N;
        ef += df * df / N;
      }
      note((double)m, "rot", "rmse_vs_prop", std::sqrt(e) / meanv);
      note((double)m, "fifo", "rmse_vs_prop", std::sqrt(ef) / meanv);
      next *= 10;
    }
  }
}

// ---------------------------------------------------------------- accounts
struct Fifo {
  std::vector<i64> q;
  size_t h = 0;
  void push(i64 r) {
    if (q.size() > h && ((q.back() > 0) == (r > 0))) q.back() += r;
    else q.push_back(r);
  }
  void send(i64 m, Fifo& to) {
    while (m > 0) {
      i64 len = std::llabs(q[h]), take = std::min(len, m);
      int sg = q[h] > 0 ? 1 : -1;
      to.push(sg * take);
      m -= take;
      if (take == len) h++;
      else q[h] = sg * (len - take);
    }
    if (h > 16 && h * 2 > q.size()) { q.erase(q.begin(), q.begin() + h); h = 0; }
  }
  i64 marked_() const {
    i64 t = 0;
    for (size_t i = h; i < q.size(); i++) if (q[i] > 0) t += q[i];
    return t;
  }
  size_t size() const { return q.size() - h; }
};
struct Lifo {
  std::vector<i64> s;  // back = newest
  void send(i64 m, Lifo& to, std::vector<i64>& moved) {
    moved.clear();
    while (m > 0) {
      i64 len = std::llabs(s.back()), take = std::min(len, m);
      int sg = s.back() > 0 ? 1 : -1;
      moved.push_back(sg * take);
      m -= take;
      if (take == len) s.pop_back();
      else s.back() = sg * (len - take);
    }
    for (size_t i = moved.size(); i-- > 0;) push_run(to.s, moved[i]);  // keeps their order
  }
  i64 marked_() const { return marked(s); }
};
static inline bool lot_less(i64 x, i64 y) { return std::llabs(x) < std::llabs(y); }
struct Heap {  // largest lot is spent first; lots are never merged
  std::vector<i64> s;
  void push(i64 r) { s.push_back(r); std::push_heap(s.begin(), s.end(), lot_less); }
  void send(i64 m, Heap& to) {
    while (m > 0) {
      std::pop_heap(s.begin(), s.end(), lot_less);
      i64 x = s.back();
      s.pop_back();
      i64 len = std::llabs(x), take = std::min(len, m);
      int sg = x > 0 ? 1 : -1;
      to.push(sg * take);
      m -= take;
      if (take < len) push(sg * (len - take));
    }
  }
  i64 marked_() const { return marked(s); }
};

struct Alias {
  std::vector<double> p;
  std::vector<uint32_t> al;
  void init(const std::vector<double>& w) {
    size_t n = w.size();
    p.assign(n, 1);
    al.assign(n, 0);
    double tot = 0;
    for (double x : w) tot += x;
    std::vector<double> q(n);
    std::vector<uint32_t> lo, hi;
    for (size_t i = 0; i < n; i++) {
      q[i] = w[i] * n / tot;
      (q[i] < 1 ? lo : hi).push_back((uint32_t)i);
    }
    while (!lo.empty() && !hi.empty()) {
      uint32_t l = lo.back(), h = hi.back();
      lo.pop_back();
      p[l] = q[l];
      al[l] = h;
      q[h] -= 1 - q[l];
      if (q[h] < 1) { hi.pop_back(); lo.push_back(h); }
    }
  }
  size_t draw(Rng& g) const {
    size_t i = g.below(p.size());
    return g.unif() < p[i] ? i : al[i];
  }
};

static void run_acct() {
  size_t N = (size_t)num("N", 1000);
  double b = num("b", 1), s = num("s", 0), theta = num("theta", 0.1), tau = num("tau", 30),
         burn = num("burn", 30);
  int reps = (int)num("reps", 1);
  u64 seed = (u64)num("seed", 1);
  bool uf = has_rule("fifo"), ul = has_rule("lifo"), uh = has_rule("large"),
       up = has_rule("prop"), uq = has_rule("poison");
  std::vector<double> ww(N);
  for (size_t i = 0; i < N; i++) ww[i] = std::pow((double)(i + 1), -s);
  Alias al;
  al.init(ww);
  for (int r = 0; r < reps; r++) {
    Rng g(seed * 1000003ULL + r);
    std::vector<i64> bal(N, (i64)MEAN_UNITS);
    double V = MEAN_UNITS * N;
    auto step = [&](size_t& i, size_t& j, i64& m) {
      i = al.draw(g);
      do { j = al.draw(g); } while (j == i);
      double beta = 1 - std::pow(g.unif(), 1 / b);
      m = (i64)((double)bal[i] * beta);
    };
    size_t i, j;
    i64 m;
    for (u64 t = 0; t < (u64)(burn * N); t++) {
      step(i, j, m);
      bal[i] -= m;
      bal[j] += m;
    }
    std::vector<char> mark = initial_marks(g, N, 0, theta);
    size_t src = 0;
    while (!mark[src]) src++;
    std::vector<Fifo> F(uf ? N : 0);
    std::vector<Lifo> L(ul ? N : 0);
    std::vector<Heap> H(uh ? N : 0);
    std::vector<double> P(up ? N : 0, 0);
    std::vector<char> Q(mark);
    std::vector<i64> moved;
    double T0 = 0;
    for (size_t x = 0; x < N; x++) {
      i64 q = mark[x] ? bal[x] : -bal[x];
      if (mark[x]) T0 += (double)bal[x];
      if (!bal[x]) continue;
      if (uf) F[x].push(q);
      if (ul) L[x].s.push_back(q);
      if (uh) H[x].push(q);
      if (up && mark[x]) P[x] = (double)bal[x];
    }
    double src0 = (double)bal[src];
    u64 done = 0;
    for (double c : checkpoints(tau)) {
      for (; done < (u64)(c * N); done++) {
        step(i, j, m);
        if (m <= 0) continue;
        if (uf) F[i].send(m, F[j]);
        if (ul) L[i].send(m, L[j], moved);
        if (uh) H[i].send(m, H[j]);
        if (up) {
          double x = P[i] * ((double)m / (double)bal[i]);
          P[i] -= x;
          P[j] += x;
        }
        if (uq) Q[j] |= Q[i];
        bal[i] -= m;
        bal[j] += m;
      }
      double th = T0 / V;
      auto measure = [&](const char* name, auto t) {
        double T = 0, sq = 0, en = 0, half = 0, pure = 0;
        size_t hold = 0, hold1 = 0;
        for (size_t x = 0; x < N; x++) {
          double ti = t(x), vi = (double)bal[x];
          T += ti;
          sq += ti * ti;
          if (vi > 0) {
            double p = ti / vi, d = ti - th * vi;
            en += d * d / vi;
            if (p >= 0.01) hold1++;
            if (p >= 0.5) half += ti;
            if (p >= 0.999) pure += ti;
          }
          if (ti >= 1) hold++;
        }
        note(c, name, "total", T / T0);
        if (th > 0 && th < 1) note(c, name, "energy", en / (V * th * (1 - th)));
        note(c, name, "holders", (double)hold / N);
        note(c, name, "holders1pct", (double)hold1 / N);
        note(c, name, "share_half", half / T0);
        note(c, name, "share_pure", pure / T0);
        note(c, name, "eff_holders", sq > 0 ? T * T / sq / N : 0);
        note(c, name, "source_left", t(src) / src0);
      };
      if (uf) measure("fifo", [&](size_t x) { return (double)F[x].marked_(); });
      if (ul) measure("lifo", [&](size_t x) { return (double)L[x].marked_(); });
      if (uh) measure("large", [&](size_t x) { return (double)H[x].marked_(); });
      if (up) measure("prop", [&](size_t x) { return P[x]; });
      if (uq) {
        double val = 0;
        size_t cnt = 0;
        for (size_t x = 0; x < N; x++)
          if (Q[x]) { val += (double)bal[x]; cnt++; }
        note(c, "poison", "total", val / T0);
        note(c, "poison", "value_share", val / V);
        note(c, "poison", "holders", (double)cnt / N);
      }
    }
  }
}

// ---------------------------------------- one account, clean money in and out
static void run_source() {
  double b = num("b", 1), T = num("T", 1);
  u64 steps = (u64)num("steps", 1000), seed = (u64)num("seed", 1);
  int reps = (int)num("reps", 1000);
  // units per mean deposit; a remainder below one unit cannot be resolved, so
  // unit must be large against t^(2/b)
  const double unit = num("unit", 1e12);
  std::vector<u64> ck;
  for (double c : checkpoints((double)steps))
    if (c == std::floor(c)) ck.push_back((u64)c);
  double viol = 0, checks = 0, lifo_id = 0, fifo_id = 0;
  for (int r = 0; r < reps; r++) {
    Rng g(seed * 1000003ULL + r);
    i64 T0 = (i64)(T * unit), bal = T0, low = T0;
    __int128 out = 0;  // total paid; grows with the number of steps
    Fifo F, sinkF;
    Lifo L, sinkL;
    Heap H, sinkH;
    F.push(T0);
    L.s.push_back(T0);
    H.push(T0);
    double P = (double)T0, logP = 0;  // log of the proportional share left
    std::vector<i64> moved;
    u64 done = 0;
    for (u64 c : ck) {
      for (; done < c; done++) {
        if (g.unif() < 0.5) {
          i64 d = (i64)(g.expo() * unit);
          if (d <= 0) continue;
          F.push(-d);
          push_run(L.s, -d);
          H.push(-d);
          bal += d;
        } else {
          double u = g.unif(), beta = 1 - std::pow(u, 1 / b);
          i64 m = (i64)((double)bal * beta);
          if (m <= 0) continue;
          logP += std::log(u) / b;
          sinkF.q.clear(); sinkF.h = 0;
          sinkL.s.clear();
          sinkH.s.clear();
          F.send(m, sinkF);
          L.send(m, sinkL, moved);
          H.send(m, sinkH);
          P -= P * ((double)m / (double)bal);
          bal -= m;
          out += m;
          low = std::min(low, bal);
        }
      }
      double f = (double)F.marked_(), l = (double)L.marked_(), h = (double)H.marked_();
      double tol = 1e-9 * T0 + 2;
      checks += 1;
      if (f > P + tol || P > l + tol || h > l + tol || f > h + tol) viol += 1;
      if (L.marked_() != low) lifo_id += 1;
      if (F.marked_() != (i64)std::max<__int128>(0, T0 - out)) fifo_id += 1;
      note((double)c, "fifo", "left", f / T0);
      note((double)c, "lifo", "left", l / T0);
      note((double)c, "large", "left", h / T0);
      note((double)c, "prop", "left", P / T0);
      // the LIFO remainder on the scale t^(2/b), in units of the mean deposit
      double w = std::pow((double)c, 2 / b) * l / unit;
      note((double)c, "lifo", "scaled_left", w);
      note((double)c, "prop", "log_left_per_step", c ? logP / (double)c : 0);
      note((double)c, "lifo", "positive", l > 0);
      note((double)c, "fifo", "positive", f > 0);
      // empirical distribution of the scaled remainder, thresholds x
      const double xs[] = {1, 4, 16, 64, 256, 1024};
      for (double x : xs) {
        char nm[32];
        snprintf(nm, sizeof nm, "tail_%g", x);
        note((double)c, "lifo", nm, w > x);
      }
    }
  }
  note(0, "check", "envelope_violations", viol);
  note(0, "check", "checks", checks);
  note(0, "check", "lifo_identity_failures", lifo_id);
  note(0, "check", "fifo_identity_failures", fifo_id);
}

// ------------------------------------------------ replay, for the unit tests
// stdin: n, then n lines "value mark"; then lines "m i1..im w1..wm"
// (inputs in order; their slots take the outputs in the same order).
static void run_replay() {
  size_t n;
  if (scanf("%zu", &n) != 1) exit(1);
  std::vector<i64> v(n);
  std::vector<char> mark(n);
  for (size_t i = 0; i < n; i++) {
    long long x;
    int q;
    if (scanf("%lld %d", &x, &q) != 2) exit(1);
    v[i] = x;
    mark[i] = (char)q;
  }
  g_arg["rules"] = "fifo,large,tiho,prop,poison";
  Utxo U;
  U.init(v, mark);
  Rng rg(1);
  int m;
  while (scanf("%d", &m) == 1) {
    u64 in[64];
    i64 w[64], S = 0;
    for (int j = 0; j < m; j++) { unsigned long long x; if (scanf("%llu", &x) != 1) exit(1); in[j] = x; }
    for (int j = 0; j < m; j++) { long long x; if (scanf("%lld", &x) != 1) exit(1); w[j] = x; }
    for (int j = 0; j < m; j++) S += U.v[in[j]];
    U.tx(in, in, w, m, S, rg);
  }
  for (size_t i = 0; i < n; i++)
    printf("%lld %lld %lld %lld %.6f %d\n", (long long)U.v[i], (long long)marked(U.F[i]),
           (long long)marked(U.B[i]), (long long)U.H[i], U.P[i], (int)U.Q[i]);
}

// account form of the replay: n, then n lines "balance mark"; then lines
// "from to amount".  Output per account: balance fifo lifo large prop poison.
static void run_areplay() {
  size_t n;
  if (scanf("%zu", &n) != 1) exit(1);
  std::vector<i64> bal(n);
  std::vector<Fifo> F(n);
  std::vector<Lifo> L(n);
  std::vector<Heap> H(n);
  std::vector<double> P(n, 0);
  std::vector<char> Q(n, 0);
  for (size_t x = 0; x < n; x++) {
    long long b;
    int mk;
    if (scanf("%lld %d", &b, &mk) != 2) exit(1);
    bal[x] = b;
    Q[x] = (char)mk;
    if (!b) continue;
    i64 q = mk ? b : -b;
    F[x].push(q);
    L[x].s.push_back(q);
    H[x].push(q);
    if (mk) P[x] = (double)b;
  }
  std::vector<i64> moved;
  size_t i, j;
  long long m;
  while (scanf("%zu %zu %lld", &i, &j, &m) == 3) {
    if (m <= 0 || m > bal[i] || i == j) continue;
    F[i].send(m, F[j]);
    L[i].send(m, L[j], moved);
    H[i].send(m, H[j]);
    double x = P[i] * ((double)m / (double)bal[i]);
    P[i] -= x;
    P[j] += x;
    Q[j] |= Q[i];
    bal[i] -= m;
    bal[j] += m;
  }
  for (size_t x = 0; x < n; x++)
    printf("%lld %lld %lld %lld %.6f %d\n", (long long)bal[x], (long long)F[x].marked_(),
           (long long)L[x].marked_(), (long long)H[x].marked_(), P[x], (int)Q[x]);
}

int main(int argc, char** argv) {
  if (argc < 2) { fprintf(stderr, "usage: flowsim mix|acct|source|rot|replay key=value...\n"); return 1; }
  for (int i = 2; i < argc; i++) {
    char* eq = strchr(argv[i], '=');
    if (!eq) { fprintf(stderr, "bad argument %s\n", argv[i]); return 1; }
    g_arg[std::string(argv[i], eq - argv[i])] = eq + 1;
  }
  std::string cmd = argv[1];
  if (cmd == "replay") { run_replay(); return 0; }
  if (cmd == "areplay") { run_areplay(); return 0; }
  if (cmd == "mix") run_mix();
  else if (cmd == "acct") run_acct();
  else if (cmd == "source") run_source();
  else if (cmd == "rot") run_rot();
  else { fprintf(stderr, "unknown command\n"); return 1; }
  dump();
  return 0;
}
