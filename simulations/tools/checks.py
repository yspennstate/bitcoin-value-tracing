"""Print the numbers quoted in RESULTS.md from the pooled tables in results/."""
import math
import os
import statistics

from figures import ROOT, shrink, table

TABLES = ["decay", "decaycheck", "rules", "theta", "equal", "fifoc", "fifolong",
          "pool", "rot", "acct", "acctone", "source", "sourcefine"]
T = {name: table(name) for name in TABLES}


def at(name, group, rule, metric, time):
    for t, m, s in T[name][group][rule, metric]:
        if abs(t - time) < 1e-6:
            return m, s
    raise KeyError((name, group, rule, metric, time))


def slope(x, y):
    mx, my = statistics.fmean(x), statistics.fmean(y)
    return sum((a - mx) * (b - my) for a, b in zip(x, y)) / sum((a - mx) ** 2 for a in x)


def replicas():
    import csv
    print("\n== replicas per table, and relative standard error of the last mean of E or D")
    for name in TABLES:
        with open(os.path.join(ROOT, "results", name + ".csv"), encoding="utf-8") as f:
            ns = sorted({int(r["n"]) for r in csv.DictReader(f) if r["metric"] != "check"})
        rel = []
        for g, rows in T[name].items():
            for (rule, metric), pts in rows.items():
                if metric in ("energy", "D") and pts[-1][1] > 1e-20:
                    rel.append(pts[-1][2] / pts[-1][1])
        extra = ""
        if rel:
            extra = "median %.3g, largest %.3g" % (statistics.median(rel), max(rel))
        print(name, "n =", ns, extra)


def decay():
    print("\n== designed decay tests: simulated mean D over D0 lambda^t")
    for name in ("decay", "decaycheck"):
        for g, rows in sorted(T[name].items()):
            _, N, k, a = g.split("_")
            lam = shrink(int(N[1:]), int(k[1:]), float(a[1:]))
            pts = rows["prop", "D"]
            d0 = pts[0][1]
            ratio = [m / (d0 * lam ** t) for t, m, _ in pts]
            z = [(m - d0 * lam ** t) / s for t, m, s in pts if t > 0]
            fit = math.exp(slope([p[0] for p in pts], [math.log(p[1]) for p in pts]))
            print("%s: ratio %.3f to %.3f, largest |z| %.1f, times %d, 1-lambda %.6g, fitted %.6g"
                  % (g, min(ratio), max(ratio), max(map(abs, z)), len(z), 1 - lam, 1 - fit))


def rules():
    print("\n== mixing model, proportional energy at tau=30 over exp(-30/3)")
    for N in (100, 1000, 10000, 100000, 1000000):
        g = "rules_N%d" % N
        m, s = at("rules", g, "prop", "energy", 30)
        print(N, "%.3f +- %.3f" % (m / math.exp(-10), s / math.exp(-10)))
    print("== tau E at tau=200 (FIFO, largest-first) and E of marked-to-largest at tau=200")
    for N in (100, 1000, 10000, 100000):
        g = "rules_N%d" % N
        row = []
        for rule, fac in (("fifo", 200), ("large", 200), ("tiho", 1)):
            m, s = at("rules", g, rule, "energy", 200)
            row.append("%s %.4f +- %.4f" % (rule, fac * m, fac * s))
        for rule in ("tiho", "fifo"):
            row.append("%s share_half %.4f" % (rule, at("rules", g, rule, "share_half", 200)[0]))
        print(N, ", ".join(row))
    print("== FIFO energy at tau=10 by N")
    print([round(at("rules", "rules_N%d" % N, "fifo", "energy", 10)[0], 4)
           for N in (100, 1000, 10000, 100000, 1000000)])
    print("== poison share of marked coins against y' = (1-y) - (1-y)^2, y(0)=0.1, N=1e5")
    pts = dict((t, m) for t, m, _ in T["rules"]["rules_N100000"]["poison", "holders"])
    for tau in (1, 2, 5, 10):
        y = 0.1
        for _ in range(tau * 1000):
            h = 0.001
            f = lambda v: (1 - v) - (1 - v) ** 2
            k1 = f(y)
            k2 = f(y + h * k1 / 2)
            k3 = f(y + h * k2 / 2)
            k4 = f(y + h * k3)
            y += h * (k1 + 2 * k2 + 2 * k3 + k4) / 6
        m, s = at("rules", "rules_N100000", "poison", "holders", tau)
        print(tau, "sim %.5f +- %.5f, limit %.5f" % (m, s, y))


def theta():
    print("\n== marked fraction: E at the last time, by rule")
    for g, rows in sorted(T["theta"].items()):
        out = []
        for (rule, metric), pts in sorted(rows.items()):
            if metric == "energy":
                out.append("%s %.3g (t=%g)" % (rule, pts[-1][1], pts[-1][0]))
        print(g, "; ".join(out))


def equal():
    print("\n== equal values")
    for g, rows in sorted(T["equal"].items()):
        for rule in ("fifo", "large", "tiho"):
            if (rule, "energy") in rows:
                e = [m for _, m, _ in rows[rule, "energy"]]
                print(g, rule, "E in [%.15f, %.15f]" % (min(e), max(e)))


def late():
    print("\n== all proportional D series against the formula (times with D/D0 > 1e-30)")
    for name in ("rules", "theta", "equal"):
        for g, rows in sorted(T[name].items()):
            if ("prop", "D") not in rows:
                continue
            N, k, a = 10000, 2, 1.0
            if name == "rules":
                N = int(g.split("_N")[1])
            if name == "equal":
                k, a = int(g.split("_k")[1]), 0.0
            lam = shrink(N, k, a)
            pts = rows["prop", "D"]
            d0 = pts[0][1]
            res = []
            for tau, m, se in pts[1:]:
                pred = d0 * lam ** math.floor(tau * N / k + 0.5)
                if pred / d0 > 1e-30 and se > 0:
                    res.append(((m - pred) / se, tau, m / pred, pred / d0))
            z, tau, ratio, depth = max(res, key=lambda r: abs(r[0]))
            print("%s %s: largest |z| %.1f at tau=%g (ratio %.4g, D/D0 %.2g), up to tau=%g"
                  % (name, g, abs(z), tau, ratio, depth, res[-1][1]))


def fifo_constant():
    print("\n== FIFO tau E(tau); conjectured limit 2k/(k-1)")
    for g, rows in sorted(T["fifoc"].items()):
        m, s = at("fifoc", g, "fifo", "energy", 300)
        line = "%s: tau=300 %.3f +- %.3f" % (g.replace("fifoc_", ""), 300 * m, 300 * s)
        long = g.replace("fifoc", "fifolong")
        if long in T["fifolong"]:
            for tau in (1000, 3000):
                m, s = at("fifolong", long, "fifo", "energy", tau)
                line += "; N=1e4 tau=%d %.3f +- %.3f" % (tau, tau * m, tau * s)
        k = int(g.split("_")[1][1:])
        print(line, "; limit %.3f" % (2 * k / (k - 1)))


def accounts():
    print("\n== account model, E at 50 transfers per account")
    for g in sorted(T["acct"]):
        out = []
        for rule in ("fifo", "lifo", "large", "prop"):
            if (rule, "energy") not in T["acct"][g]:
                continue
            m, s = at("acct", g, rule, "energy", 50)
            out.append("%s %.4g +- %.2g" % (rule, m, s))
        print(g, "; ".join(out))
    print("== one marked account, last time")
    for g, rows in sorted(T["acctone"].items()):
        for (rule, metric), pts in sorted(rows.items()):
            if metric in ("holders", "value_share"):
                print(g, rule, metric, "t=%g %.4g" % (pts[-1][0], pts[-1][1]))


def one_coin():
    print("\n== single marked coin, mixing model: share of coins holding marked value")
    for name in ("theta",):
        rows = T[name]["theta_0"]
        for (rule, metric), pts in sorted(rows.items()):
            if metric == "holders":
                print(rule, {t: round(m, 6) for t, m, _ in pts if t in (10, 25, 100)})


def source():
    print("\n== source model")
    cases = [("source", "source_b1"), ("source", "source_long_b1"), ("source", "source_T5_b1"),
             ("source", "source_b1.5"), ("sourcefine", "sourcefine_b0.5")]
    for name, g in cases:
        b = float(g.split("_b")[1])
        kappa = 2 ** (-b / 2) / math.gamma(1 + b / 2)
        lim = math.gamma(1 + 2 / b) * (4 / kappa) ** (2 / b)
        t, m, s = T[name][g]["lifo", "scaled_left"][-1]
        print(g, "LIFO mean t^(2/b) R_t = %.4g +- %.2g at t=%g; limit %.4g" % (m, s, t, lim))
        tails = []
        for x in (1, 4, 16, 64, 256, 1024):
            v = T[name][g]["lifo", "tail_%d" % x][-1][1]
            tails.append("%.4f/%.4f" % (v, math.exp(-kappa * x ** (b / 2) / 4)))
        print("   tails (simulated/limit) at x=1,4,...,1024:", " ".join(tails))
    for name in ("source", "sourcefine"):
        for g, rows in T[name].items():
            for (rule, metric), pts in rows.items():
                if metric.endswith(("violations", "failures")):
                    print(g, rule, metric, sum(m for _, m, _ in pts))
    for rule in ("fifo", "large", "prop", "lifo"):
        print("b=1", rule, "left", {t: float("%.3g" % m) for t, m, _ in T["source"]["source_b1"][rule, "left"]
                                  if t in (10, 30, 50, 100, 1000)})


def source_mean():
    print("\n== proportional rule at a source: mean share left against ((2b+1)/(2b+2))^t")
    for g in ("source_b0.5", "source_b1", "source_b1.5"):
        b = float(g.split("_b")[1])
        row = []
        for t, m, se in T["source"][g]["prop", "left"]:
            if t in (1, 5, 10, 20, 30, 50):
                pred = ((2 * b + 1) / (2 * b + 2)) ** t
                row.append("t=%g ratio %.3f +- %.3f" % (t, m / pred, se / pred))
        print(g, "; ".join(row))
        t, m, se = T["source"][g]["prop", "log_left_per_step"][-1]
        print(g, "mean of (1/t) log share left %.7f +- %.2g at t=%g; -1/(2b) = %.7f" % (m, se, t, -1 / (2 * b)))


def rotation():
    print("\n== rotated FIFO, rms distance to proportional over the mean coin")
    for g, rows in sorted(T["rot"].items()):
        print(g, ["M=%g %.3g (x sqrt M %.3f)" % (t, m, m * math.sqrt(t)) for t, m, _ in rows["rot", "rmse_vs_prop"]])
        t, m, s = rows["fifo", "rmse_vs_prop"][-1]
        print(g, "unrotated FIFO %.3f +- %.3f" % (m, s))


def pool():
    print("\n== pooled service, last time")
    for g, rows in sorted(T["pool"].items()):
        out = ["pool share %.3g" % rows["fifo", "pool_share"][-1][1],
               "E fifo %.4f" % rows["fifo", "energy"][-1][1]]
        e10 = dict((t, m) for t, m, _ in rows["prop", "energy"]).get(10)
        out.append("E prop(10) %.4f" % e10)
        print(g, ", ".join(out))


if __name__ == "__main__":
    for fn in (replicas, decay, late, rules, theta, equal, one_coin, fifo_constant, pool,
               accounts, source, source_mean, rotation):
        try:
            fn()
        except KeyError as err:
            print("missing:", err)
