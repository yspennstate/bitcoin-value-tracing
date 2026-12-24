"""Checks of the simulator against an independent unit-by-unit implementation
and against the identities it must satisfy.

    python tests/test_flowsim.py path/to/flowsim
"""
import csv
import io
import random
import subprocess
import sys


def run(binary, *args, stdin=None):
    return subprocess.run([binary, *args], input=stdin, capture_output=True,
                          text=True, check=True).stdout


def table(text):
    return {(float(r["time"]), r["rule"], r["metric"]): (float(r["mean"]), float(r["n"]), float(r["m2"]))
            for r in csv.DictReader(io.StringIO(text))}


def reference(values, marks, txs):
    """Coins as explicit lists of 0/1 units; same rules, written separately."""
    fifo = [[m] * v for v, m in zip(values, marks)]
    large = [list(c) for c in fifo]
    tiho = [v * m for v, m in zip(values, marks)]
    prop = [float(v * m) for v, m in zip(values, marks)]
    pois = list(marks)
    val = list(values)
    for ins, outs in txs:
        k = len(ins)
        stream = [u for i in ins for u in fifo[i]]
        pos = 0
        for i, w in zip(ins, outs):
            fifo[i] = stream[pos:pos + w]
            pos += w
        by_in = sorted(ins, key=lambda i: -val[i])
        by_out = sorted(range(k), key=lambda j: -outs[j])
        stream = [u for i in by_in for u in large[i]]
        pos = 0
        for j in by_out:
            large[ins[j]] = stream[pos:pos + outs[j]]
            pos += outs[j]
        T = sum(tiho[i] for i in ins)
        for j in by_out:
            tiho[ins[j]] = min(T, outs[j])
            T -= tiho[ins[j]]
        S = sum(val[i] for i in ins)
        T = sum(prop[i] for i in ins)
        any_marked = max(pois[i] for i in ins)
        for i, w in zip(ins, outs):
            prop[i] = T * w / S
            pois[i] = any_marked
            val[i] = w
    return val, [sum(c) for c in fifo], [sum(c) for c in large], tiho, prop, pois


def test_replay(binary, trials=300):
    rng = random.Random(20261223)
    for trial in range(trials):
        n = rng.randint(3, 12)
        values = [rng.randint(1, 40) for _ in range(n)]
        marks = [int(rng.random() < 0.35) for _ in range(n)]
        cur = list(values)
        txs = []
        for _ in range(rng.randint(1, 60)):
            k = rng.randint(2, min(4, n))
            ins = rng.sample(range(n), k)
            S = sum(cur[i] for i in ins)
            if S < k:
                continue
            cuts = sorted(rng.sample(range(1, S), k - 1))
            outs = [b - a for a, b in zip([0] + cuts, cuts + [S])]
            for i, w in zip(ins, outs):
                cur[i] = w
            txs.append((ins, outs))
        text = f"{n}\n" + "".join(f"{v} {m}\n" for v, m in zip(values, marks))
        text += "".join(f"{len(i)} {' '.join(map(str, i))} {' '.join(map(str, o))}\n" for i, o in txs)
        got = [line.split() for line in run(binary, "replay", stdin=text).split("\n") if line]
        val, f, b, h, p, q = reference(values, marks, txs)
        for i in range(n):
            assert [int(got[i][0]), int(got[i][1]), int(got[i][2]), int(got[i][3])] == [val[i], f[i], b[i], h[i]], (trial, i)
            assert abs(float(got[i][4]) - p[i]) < 1e-4, (trial, i)
            assert int(got[i][5]) == q[i], (trial, i)
    print(f"replay: {trials} random graphs agree with the unit-by-unit reference")


def account_reference(balances, marks, transfers, units=True):
    """Account queues over explicit 0/1 units (FIFO, LIFO) and lists of lots
    (largest first).  `tied` is set when the largest lot is not unique in its
    mark, so that largest-first is not determined."""
    fifo = [[m] * b if units else [] for b, m in zip(balances, marks)]
    lifo = [list(q) for q in fifo]
    lots = [[(b, m)] if b else [] for b, m in zip(balances, marks)]
    prop = [float(b * m) for b, m in zip(balances, marks)]
    pois = list(marks)
    bal = list(balances)
    tied = False
    for i, j, amount in transfers:
        if units:
            fifo[j] += fifo[i][:amount]
            del fifo[i][:amount]
            lifo[j] += lifo[i][-amount:]
            del lifo[i][-amount:]
        need = amount
        while need:
            top = max(size for size, _ in lots[i])
            kinds = {m for size, m in lots[i] if size == top}
            tied = tied or len(kinds) > 1
            mark = min(kinds)
            lots[i].remove((top, mark))
            take = min(top, need)
            lots[j].append((take, mark))
            if take < top:
                lots[i].append((top - take, mark))
            need -= take
        moved = prop[i] * amount / bal[i]
        prop[i] -= moved
        prop[j] += moved
        pois[j] = max(pois[i], pois[j])
        bal[i] -= amount
        bal[j] += amount
    large = [sum(size * m for size, m in c) for c in lots]
    return bal, [sum(q) for q in fifo], [sum(q) for q in lifo], large, prop, pois, tied


def test_account_replay(binary, trials=300):
    """Small balances are checked unit by unit (FIFO, LIFO, proportional,
    poison).  Small integer lots often tie in size, where largest-first is not
    determined, so largest-first is checked on large balances."""
    rng = random.Random(20261224)
    for units, top in ((True, 3000), (False, 10 ** 12)):
        ties = 0
        for trial in range(trials):
            n = rng.randint(2, 9)
            balances = [rng.randint(0, top) for _ in range(n)]
            marks = [int(rng.random() < 0.35) for _ in range(n)]
            cur = list(balances)
            transfers = []
            for _ in range(rng.randint(1, 120)):
                i, j = rng.sample(range(n), 2)
                if not cur[i]:
                    continue
                amount = rng.randint(1, cur[i])
                cur[i] -= amount
                cur[j] += amount
                transfers.append((i, j, amount))
            text = f"{n}\n" + "".join(f"{b} {m}\n" for b, m in zip(balances, marks))
            text += "".join(f"{i} {j} {x}\n" for i, j, x in transfers)
            got = [line.split() for line in run(binary, "areplay", stdin=text).split("\n") if line]
            bal, f, l, h, p, q, tied = account_reference(balances, marks, transfers, units)
            ties += tied
            for i in range(n):
                assert int(got[i][0]) == bal[i], (trial, i)
                if units:
                    assert [int(got[i][1]), int(got[i][2])] == [f[i], l[i]], (trial, i)
                assert tied or int(got[i][3]) == h[i], (trial, i)
                assert abs(float(got[i][4]) - p[i]) <= 1e-4 + 1e-9 * bal[i], (trial, i)
                assert int(got[i][5]) == q[i], (trial, i)
        if not units:
            assert ties < trials // 10, ties
        print(f"account replay, balances up to {top}: {trials} random histories agree "
              f"(largest-first compared on {trials - ties} without ties)")


def test_conservation(binary):
    t = table(run(binary, "mix", "N=500", "k=3", "a=0.7", "theta=0.05", "tau=20", "seed=5"))
    for rule in ("fifo", "rot", "large", "tiho", "prop"):
        for (time, r, m), (mean, _, _) in t.items():
            if r == rule and m == "total":
                assert abs(mean - 1) < 1e-9, (rule, time, mean)
    t = table(run(binary, "acct", "N=300", "b=2", "s=1", "theta=0.05", "tau=20", "seed=5"))
    for (time, r, m), (mean, _, _) in t.items():
        if r != "poison" and m == "total":
            assert abs(mean - 1) < 1e-9, (r, time, mean)
    print("conservation: conserving rules keep the marked total in both models")


def test_equal_denominations(binary):
    t = table(run(binary, "mix", "N=200", "k=2", "a=0", "theta=0.1", "tau=20", "seed=3", "rules=fifo,prop"))
    assert abs(t[(20.0, "fifo", "energy")][0] - 1) < 1e-9
    assert t[(20.0, "prop", "energy")][0] < 1e-3
    print("equal denominations: FIFO never mixes, proportional does")


def test_source(binary):
    t = table(run(binary, "source", "b=1", "T=3", "steps=300", "reps=400", "seed=9"))
    assert t[(0.0, "check", "envelope_violations")][0] == 0
    assert t[(0.0, "check", "lifo_identity_failures")][0] == 0
    assert t[(0.0, "check", "fifo_identity_failures")][0] == 0
    print("source account: FIFO <= proportional, largest-first <= LIFO on every path")


if __name__ == "__main__":
    b = sys.argv[1]
    test_replay(b)
    test_account_replay(b)
    test_conservation(b)
    test_equal_denominations(b)
    test_source(b)
    print("ALL PASS")
