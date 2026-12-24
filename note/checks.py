"""Checks for every numbered statement of the note on random synthetic ledgers.

Run:  python checks.py            (exit code 0 means every check passed)
      python checks.py --table    (the table of Section 6)
No third-party packages. All arithmetic is exact (int and Fraction).

A ledger is a list of transactions (inputs, outputs): inputs is a list of
output names (t, j), outputs a list of integer values. A transaction without
inputs is a coinbase. The fee is what the outputs leave over and it stops there.
"""
import random
import sys
from fractions import Fraction
from itertools import product

# ---------------------------------------------------------------- ledger

def val(L, o):
    return L[o[0]][1][o[1]]

def vin(L, t):
    return sum(val(L, i) for i in L[t][0])

def parts(L, t):
    """values of the outputs, then of the fee (coinbase: outputs only)"""
    ins, outs = L[t]
    return list(outs) + ([vin(L, t) - sum(outs)] if ins else [])

def outputs(L):
    return [(t, j) for t in range(len(L)) for j in range(len(L[t][1]))]

def cone_of(L, o):
    """transactions from which o can be reached, its creator included"""
    seen, todo = set(), [o[0]]
    while todo:
        t = todo.pop()
        if t not in seen:
            seen.add(t)
            todo += [i[0] for i in L[t][0]]
    return seen

def ancestors(L, o):
    res, todo = set(), [o]
    while todo:
        x = todo.pop()
        for i in L[x[0]][0]:
            if i not in res:
                res.add(i)
                todo.append(i)
    return res

# ---------------------------------------------------------------- pro rata

def hamilton(T, w):
    V = sum(w)
    if V == 0:
        assert T == 0
        return [0] * len(w)
    q = [T * x // V for x in w]
    r = [T * x % V for x in w]
    extra = T - sum(q)
    for j in sorted(range(len(w)), key=lambda j: (-r[j], j))[:extra]:
        q[j] += 1
    return q

def prorata(L, A, only=None):
    """integer pro rata; returns (tau of outputs, fee shares, T per transaction)"""
    tau, fee, Tt = {}, {}, {}
    for t in (range(len(L)) if only is None else sorted(only)):
        ins, outs = L[t]
        T = sum(tau[i] for i in ins)
        sh = hamilton(T, parts(L, t)) if ins else [0] * len(outs)
        Tt[t] = T
        for j in range(len(outs)):
            tau[(t, j)] = val(L, (t, j)) if (t, j) in A else sh[j]
        fee[t] = sh[-1] if ins else 0
    return tau, fee, Tt

def prorata_q(L, A):
    tau, fee = {}, {}
    for t, (ins, outs) in enumerate(L):
        T = sum((tau[i] for i in ins), Fraction(0))
        V = vin(L, t)
        w = parts(L, t)
        sh = [T * x / V if V else Fraction(0) for x in w] if ins else [Fraction(0)] * len(outs)
        for j in range(len(outs)):
            tau[(t, j)] = Fraction(val(L, (t, j))) if (t, j) in A else sh[j]
        fee[t] = sh[-1] if ins else Fraction(0)
    return tau, fee

# ---------------------------------------------------------------- FIFO

def fifo(L, A):
    """label of every satoshi: a source name or None"""
    lab, fee = {}, {}
    for t, (ins, outs) in enumerate(L):
        line = [x for i in ins for x in lab[i]]
        at = 0
        for j, v in enumerate(outs):
            cut = line[at:at + v] if ins else [None] * v
            at += v
            lab[(t, j)] = [(t, j)] * v if (t, j) in A else cut
        fee[t] = line[at:] if ins else []
    return lab, fee

def nruns(seq):
    """number of maximal runs of one source label; unlabelled stretches do not count"""
    return sum(1 for k, x in enumerate(seq) if x is not None and (k == 0 or x != seq[k - 1]))

def cut_runs(line, sizes):
    """line is a list of [label, length]; cut it into consecutive pieces"""
    it, cur, left, res = iter(line), None, 0, []
    for v in sizes:
        piece = []
        while v:
            if not left:
                cur, left = next(it)
            k = min(v, left)
            if piece and piece[-1][0] == cur:
                piece[-1][1] += k
            else:
                piece.append([cur, k])
            v -= k
            left -= k
        res.append(piece)
    return res

def fifo_runs(L, A):
    """the same labels as fifo(), stored as runs"""
    st, fee = {}, {}
    for t, (ins, outs) in enumerate(L):
        line = [r for i in ins for r in st[i]] if ins else ([[None, sum(outs)]] if sum(outs) else [])
        cut = cut_runs(line, parts(L, t))
        for j, v in enumerate(outs):
            st[(t, j)] = ([[(t, j), v]] if v else []) if (t, j) in A else cut[j]
        fee[t] = cut[-1] if ins else []
    return st, fee

def expand(runs):
    return [lab for lab, k in runs for _ in range(k)]

# ---------------------------------------------------------------- certificates

def make_cert(L, A, o, x, m):
    """walk satoshis x..x+m-1 of o back to the first source; None if they
    split between inputs or reach a coinbase that is not a source"""
    chain = [(o, x)]
    while o not in A:
        t = o[0]
        ins, outs = L[t]
        if not ins:
            return None
        g = sum(outs[:o[1]]) + x
        a = 0
        for i in ins:
            if a <= g < a + val(L, i):
                break
            a += val(L, i)
        if g + m > a + val(L, i):
            return None
        o, x = i, g - a
        chain.append((o, x))
    need = {o[0]}
    for (p, _), (c, _) in zip(chain, chain[1:]):
        t = p[0]
        need.add(t)
        ins = L[t][0]
        need |= {i[0] for i in ins[:ins.index(c) + 1]}
    return {"chain": chain, "m": m, "records": {t: L[t] for t in need}}

def check_cert(cert, A, o, x, m, s, xs):
    """the verifier of the FIFO certificate; it sees only cert and A"""
    R, chain = cert["records"], cert["chain"]
    def value(q):
        return R[q[0]][1][q[1]]
    try:
        if m < 1 or chain[0] != (o, x) or chain[-1] != (s, xs) or s not in A:
            return False
        if x < 0 or x + m > value(o) or xs < 0 or xs + m > value(s):
            return False
        for (p, xp), (c, xc) in zip(chain, chain[1:]):
            if p in A:
                return False
            ins, outs = R[p[0]]
            k = ins.index(c)
            a = sum(value(i) for i in ins[:k])
            g = sum(outs[:p[1]]) + xp
            if not (a <= g and g + m <= a + value(c) and xc == g - a):
                return False
        return True
    except (KeyError, IndexError, ValueError):
        return False

def interval(R, A, K):
    """floor/ceil bounds from the records of K; R holds K and the creators of
    all inputs of members of K"""
    lo, hi = {}, {}
    def value(q):
        return R[q[0]][1][q[1]]
    def get(i):
        if i in A:
            return value(i), value(i)
        if i[0] in K:
            return lo[i], hi[i]
        return 0, value(i)
    for t in sorted(K):
        ins, outs = R[t]
        Lam = sum(get(i)[0] for i in ins)
        U = sum(get(i)[1] for i in ins)
        V = sum(value(i) for i in ins)
        for j, w in enumerate(outs):
            o = (t, j)
            if o in A:
                lo[o] = hi[o] = w
            elif ins and V:
                lo[o] = w * Lam // V
                hi[o] = -(-w * U // V)
            else:
                lo[o] = hi[o] = 0
    return lo, hi

def joint(L, A):
    live = {}
    for t, (ins, outs) in enumerate(L):
        T = {}
        for i in ins:
            for s, a in live[i].items():
                T[s] = T.get(s, 0) + a
        cache = {}
        new = [dict() for _ in outs]
        for s, a in T.items():
            if a not in cache:
                cache[a] = [(j, x) for j, x in enumerate(hamilton(a, parts(L, t))) if x]
            for j, x in cache[a]:
                if j < len(outs):
                    new[j][s] = x
        for j, v in enumerate(outs):
            live[(t, j)] = ({(t, j): v} if v else {}) if (t, j) in A else new[j]
    return live

# ---------------------------------------------------------------- random ledgers

def random_ledger(rng, zero=True, ntx=None):
    L, unspent = [], []
    def add(ins, outs):
        t = len(L)
        L.append((ins, outs))
        unspent.extend((t, j) for j in range(len(outs)))
    for _ in range(rng.randint(2, 5)):
        add([], [rng.randint(1, 20) for _ in range(rng.randint(1, 2))])
    for _ in range(ntx if ntx is not None else rng.randint(3, 25)):
        if not unspent:
            add([], [rng.randint(1, 20)])
            continue
        k = min(len(unspent), rng.choice([1, 1, 2, 2, 3, 4]))
        ins = rng.sample(unspent, k)
        for i in ins:
            unspent.remove(i)
        V = sum(val(L, i) for i in ins)
        kept = V - (rng.randint(0, V // 4) if rng.random() < 0.5 else 0)
        n = rng.choice([1, 2, 2, 3, 4])
        if not zero:
            n = min(n, max(kept, 1))
            cuts = sorted(rng.sample(range(1, kept), n - 1)) if kept > 1 else []
        else:
            cuts = sorted(rng.randint(0, kept) for _ in range(n - 1))
        edges = [0] + cuts + [kept]
        outs = [b - a for a, b in zip(edges, edges[1:])]
        if not zero and kept == 0:
            outs = [V]
        add(ins, outs)
    return L

def random_sources(rng, L):
    cand = list(outputs(L))
    rng.shuffle(cand)
    want, A, anc = rng.randint(1, 4), set(), set()
    for o in cand:
        if len(A) == want:
            break
        a = ancestors(L, o)
        if not (a & A) and o not in anc:
            A.add(o)
            anc |= a
    return A

# ---------------------------------------------------------------- the checks

COUNT = {}

def tick(name, n=1):
    COUNT[name] = COUNT.get(name, 0) + n

def check_one(rng, L, A, controls):
    N = len(L)
    w = [parts(L, t) for t in range(N)]
    pos = [sum(1 for x in w[t] if x) if L[t][0] else 0 for t in range(N)]
    spent = {i for ins, _ in L for i in ins}
    live = [o for o in outputs(L) if o not in spent]
    src_total = sum(val(L, a) for a in A)

    # exactness of integer pro rata
    tau, fee, Tt = prorata(L, A)
    for t, (ins, outs) in enumerate(L):
        if ins:
            T, V = Tt[t], vin(L, t)
            sh = hamilton(T, w[t])
            assert sum(sh) == T
            for x, y in zip(sh, w[t]):
                assert 0 <= x <= y
                if V:
                    assert abs(x - Fraction(T * y, V)) < 1
                    assert T * y // V <= x <= -(-T * y // V)
            tick("pro rata, transactions")
    assert all(0 <= tau[o] <= val(L, o) for o in outputs(L))
    assert sum(tau[o] for o in live) + sum(fee.values()) == src_total
    tick("pro rata, outputs", len(tau))

    # no source behind an output means nothing traced
    lab, ffee = fifo(L, A)
    for o in outputs(L):
        if o not in A and not (ancestors(L, o) & A):
            assert tau[o] == 0 and not any(z is not None for z in lab[o])

    # the run-length form of FIFO gives the same labels
    rl, rlfee = fifo_runs(L, A)
    assert all(expand(rl[o]) == lab[o] for o in outputs(L))
    assert all(expand(rlfee[t]) == ffee[t] for t in ffee)

    # FIFO and rational pro rata are additive over sources
    qA = prorata_q(L, A)[0]
    singles = {s: (prorata_q(L, {s})[0], fifo(L, {s})[0]) for s in A}
    for o in outputs(L):
        assert qA[o] == sum((singles[s][0][o] for s in A), Fraction(0))
        for s in A:
            assert [z == s for z in lab[o]] == [z == s for z in singles[s][1][o]]

    # conservation
    assert sum(1 for o in live for x in lab[o] if x) + sum(1 for t in ffee for x in ffee[t] if x) == src_total
    for o in outputs(L):
        assert len(lab[o]) == val(L, o)
    for s in A:
        assert sum(x == s for o in live for x in lab[o]) + sum(x == s for t in ffee for x in ffee[t]) == val(L, s)

    # number of shares rounded up
    for t, (ins, _) in enumerate(L):
        if ins and vin(L, t):
            up = sum(x - Tt[t] * y // vin(L, t) for x, y in zip(hamilton(Tt[t], w[t]), w[t]))
            assert 0 <= up <= max(pos[t] - 1, 0)

    # rational pro rata as a sum over paths
    qr = prorata_q(L, A)[0]
    for o in rng.sample(outputs(L), min(4, len(outputs(L)))):
        total, todo, steps = Fraction(0), [(o, Fraction(1))], 0
        while todo and steps < 3000:
            y, weight = todo.pop()
            steps += 1
            if y in A:
                total += val(L, y) * weight
            V = vin(L, y[0]) if L[y[0]][0] else 0
            if V:
                todo += [(i, weight * Fraction(val(L, y), V)) for i in L[y[0]][0]]
        if not todo:
            assert total == qr[o]
            tick("path sums")

    # rounding bound
    q, qfee = prorata_q(L, A)
    err = sum(abs(tau[o] - q[o]) for o in live) + sum(abs(fee[t] - qfee[t]) for t in range(N))
    bound = sum(Fraction(pos[t], 2) for t in range(N) if Tt[t] > 0)
    assert err <= bound
    for t, (ins, _) in enumerate(L):
        if ins and vin(L, t):
            T, V = Tt[t], vin(L, t)
            sh = hamilton(T, w[t])
            e = sum(abs(x - Fraction(T * y, V)) for x, y in zip(sh, w[t]))
            m = sum(x - T * y // V for x, y in zip(sh, w[t]))
            assert e <= Fraction(2 * m * (pos[t] - m), pos[t]) <= Fraction(pos[t], 2)
    tick("rounding bound, ledgers")

    # how errors travel: identity and bounds for random sets of ends
    spent = {i for ins, _ in L for i in ins}
    ends = [o for o in outputs(L) if o not in spent] + [("fee", t) for t in range(N) if L[t][0]]
    err_of = lambda c: (fee[c[1]] - qfee[c[1]]) if c[0] == "fee" else tau[c] - q[c]
    ups = [sum(x - Tt[t] * y // vin(L, t) for x, y in zip(hamilton(Tt[t], w[t]), w[t]))
           if L[t][0] and vin(L, t) else 0 for t in range(N)]
    sharp = sum(Fraction(ups[t] * (pos[t] - ups[t]), pos[t]) for t in range(N) if Tt[t] > 0)
    assert err <= 2 * sharp <= bound
    for _ in range(4):
        S = set(rng.sample(ends, rng.randint(1, len(ends))))
        pi, total = {}, Fraction(0)
        for t in range(N - 1, -1, -1):
            ins, outs = L[t]
            if not ins:
                continue
            V = vin(L, t)
            cs = [(t, j) for j in range(len(outs))] + [("fee", t)]
            share = [pi.get(c, Fraction(int(c in S))) for c in cs]
            for i in ins:
                pi[i] = sum((s * Fraction(y, V) for s, y in zip(share, w[t])), Fraction(0)) if V else Fraction(0)
            if V:
                sh = hamilton(Tt[t], w[t])
                total += sum(s * (x - Fraction(Tt[t] * y, V)) for s, x, y in zip(share, sh, w[t]))
        left = sum(err_of(c) for c in S)
        assert total == left and abs(left) <= sharp <= bound / 2
        tick("travel identity, sets of ends")

    # cone: restricted pass, per output bounds
    for o in rng.sample(outputs(L), min(6, len(outputs(L)))):
        C = cone_of(L, o)
        rtau = prorata(L, A, only=C)[0]
        assert rtau[o] == tau[o]
        assert abs(tau[o] - q[o]) <= sum(Fraction(pos[t], 4) for t in C if Tt[t] > 0)
        lo, hi = interval(L_dict(L), A, C)
        width = sum(max(pos[t] - 1, 0) for t in C if Tt[t] > 0)
        assert 0 <= tau[o] - lo[o] <= width
        width_hi = sum(max(pos[t] - 1, 0) for t in C)
        assert 0 <= hi[o] - tau[o] <= width_hi
        assert lo[o] <= q[o] <= hi[o]
        tick("cone outputs")
        if tau[o] - lo[o] > 0:
            tick("cone outputs with a gap below")
        if tau[o] > 0:
            tick("cone outputs with positive tau")
            if lo[o] > 0:
                tick("cone outputs with positive lower bound")

    # interval from an arbitrary set K
    K = {t for t in range(N) if rng.random() < 0.6}
    need = set(K) | {i[0] for t in K for i in L[t][0]}
    lo, hi = interval({t: L[t] for t in need}, A, K)
    for o in lo:
        assert lo[o] <= tau[o] <= hi[o] <= val(L, o)
        assert lo[o] <= q[o] <= hi[o]
        tick("partial-set outputs")

    # FIFO certificates, for every maximal run that shares a path
    for o in rng.sample(outputs(L), min(6, len(outputs(L)))):
        x, total = 0, 0
        while x < val(L, o):
            c = make_cert(L, A, o, x, 1)
            if c is None:
                assert lab[o][x] is None
                x += 1
                continue
            s, xs = c["chain"][-1]
            assert lab[o][x] == s
            m = 1
            while x + m < val(L, o):
                c2 = make_cert(L, A, o, x, m + 1)
                if c2 is None:
                    break
                c, m = c2, m + 1
            s, xs = c["chain"][-1]
            assert check_cert(c, A, o, x, m, s, xs)
            assert all(lab[o][x + k] == s for k in range(m))
            path = [p for p, _ in c["chain"]]
            r = len(path) - 1
            limit = r + 1 + sum(L[p[0]][0].index(nx) for p, nx in zip(path, path[1:]))
            assert len(c["records"]) <= limit
            tick("FIFO certificates")
            # negative controls: the verifier must reject altered claims
            bad = 0
            bad += check_cert(c, A, o, x, m + 1, s, xs) and not all(
                x + k < val(L, o) and lab[o][x + k] == s for k in range(m + 1))
            bad += check_cert(c, A, o, x, m, s, xs + 1)
            if len(c["chain"]) > 1:
                alt = dict(c, chain=c["chain"][:-1] + [(s, xs + 1)])
                bad += check_cert(alt, A, o, x, m, s, xs + 1)
            assert not bad
            total += m
            x += m
        assert total == sum(1 for z in lab[o] if z is not None)
        tick("outputs covered exactly")

    # iterated floor along a random path back to a source; certificate soundness
    for _ in range(12):
        o = rng.choice(outputs(L))
        path = [o]
        while path[-1] not in A and L[path[-1][0]][0]:
            path.append(rng.choice(L[path[-1][0]][0]))
        s = path[-1]
        if s not in A:
            continue
        z = val(L, s)
        for p in reversed(path[:-1]):
            V = vin(L, p[0])
            z = val(L, p) * z // V if V else 0
        assert z <= tau[o]
        tick("path bounds")
        for _ in range(20):
            if not val(L, o):
                break
            x = rng.randrange(val(L, o))
            m = rng.randint(1, val(L, o) - x)
            chain, y = [(o, x)], x
            for p, c in zip(path, path[1:]):
                ins, outs = L[p[0]]
                y = sum(outs[:p[1]]) + y - sum(val(L, i) for i in ins[:ins.index(c)])
                chain.append((c, y))
            cert = {"chain": chain, "m": m, "records": dict(enumerate(L))}
            if check_cert(cert, A, o, x, m, s, chain[-1][1]):
                assert all(lab[o][x + k] == s for k in range(m))
                tick("random certificates accepted")
            else:
                tick("random certificates rejected")

    # joint pass equals the separate traces
    J = joint(L, A)
    for s in A:
        one = prorata(L, {s})[0]
        for o in outputs(L):
            assert J[o].get(s, 0) == one[o]
    tick("joint pass, ledgers")

    # FIFO run bound
    bound_runs = len(A)
    cur = set()
    for t, (ins, outs) in enumerate(L):
        cur -= set(ins)
        cur |= {(t, j) for j in range(len(outs))}
        bound_runs += max(pos[t] - 1, 0)
        assert sum(nruns(lab[o]) for o in cur) <= bound_runs
        tick("run bound, steps")

    # controls: stronger statements that are false must fail somewhere
    lo, hi = interval(L_dict(L), A, set(range(N)))
    for o in outputs(L):
        t = o[0]
        ins = L[t][0]
        if ins and o not in A and vin(L, t):
            U = sum(lo[i] for i in ins)
            if -(-val(L, o) * U // vin(L, t)) > tau[o]:
                controls["ceil is not a lower bound"] = True
    if any(sum(prorata(L, {s})[0][o] for s in A) > val(L, o) for o in outputs(L)):
        controls["separate traces overfill an output"] = True

def L_dict(L):
    return dict(enumerate(L))

def check_examples():
    # non-monotonicity
    assert hamilton(3, [1, 3, 3]) == [1, 1, 1] and hamilton(4, [1, 3, 3]) == [0, 2, 2]
    # bound attained
    assert hamilton(1, [1, 1]) == [1, 0]
    # separate traces overfill
    L = [([], [1, 1]), ([(0, 0), (0, 1)], [1, 1])]
    a, b = prorata(L, {(0, 0)})[0], prorata(L, {(0, 1)})[0]
    assert a[(1, 0)] + b[(1, 0)] == 2
    # path weights are not the rule's attribution
    L = [([], [100]), ([(0, 0)], [50, 50]), ([(1, 0), (1, 1)], [50, 50])]
    tau = prorata(L, {(0, 0)})[0]
    assert tau[(1, 0)] == 50 and tau[(2, 0)] == 50
    assert Fraction(100 * 50, 100) * Fraction(50, 100) == 25
    # indistinguishable records
    for h in range(1, 6):
        def led(first):
            L = [([], [2]), ([], [2]), ([], [2]), ([first], [2])]
            for _ in range(h):
                L.append(([(len(L) - 1, 0)], [2]))
            L.append(([(0, 0), (len(L) - 1, 0)], [4]))
            return L
        A = {(0, 0), (1, 0)}
        L1, L2 = led((1, 0)), led((2, 0))
        end = (len(L1) - 1, 0)
        assert [t for t in range(len(L1)) if L1[t] != L2[t]] == [3]
        assert prorata(L1, A)[0][end] == 4 and prorata(L2, A)[0][end] == 2
        assert len(L1) - 1 - 3 == h + 1
        for L in (L1, L2):
            c = make_cert(L, A, end, 0, 2)
            assert 3 not in c["records"] and check_cert(c, A, end, 0, 2, (0, 0), 0)
            K = {len(L) - 1}
            lo, hi = interval(L_dict(L), A, K)
            assert lo[end] == 2 and hi[end] == 4
    tick("constructions")
    # rounding errors along a chain come close to the bound
    for h in (1, 2, 5, 40, 1000):
        for k in (1, 2, 7, 30):
            L = [([], [h]), ([], [h]), ([(0, 0), (1, 0)], [2 * h])]
            g = (2, 0)
            for _ in range(k):
                L.append(([], [1]))
                L.append(([g, (len(L) - 1, 0)], [2 * h, 1]))
                g = (len(L) - 1, 0)
            A = {(0, 0)}
            tau, _, Tt = prorata(L, A)
            gap = tau[g] - prorata_q(L, A)[0][g]
            assert gap == h * (1 - Fraction(2 * h, 2 * h + 1) ** k)
            assert sum(1 for i, o in L if i and len(o) == 2) == k
            assert sum(1 for i, o in L if i) == k + 1
            tick("accumulation chains")
        assert abs(Fraction(10 ** 9) * (1 - Fraction(2 * 10 ** 9, 2 * 10 ** 9 + 1) ** k) - Fraction(k, 2)) < Fraction(1, 1000)
    # more traced input, less at an output
    L = [([], [3]), ([], [1]), ([], [3]), ([(0, 0), (1, 0), (2, 0)], [1, 3, 3])]
    assert prorata(L, {(0, 0)})[0][(3, 0)] == 1
    assert prorata(L, {(0, 0), (1, 0)})[0][(3, 0)] == 0
    # positive traced value, lower bound zero
    L = [([], [1]), ([], [1]), ([(0, 0), (1, 0)], [1, 1])]
    lo, hi = interval(L_dict(L), {(0, 0)}, {0, 1, 2})
    assert prorata(L, {(0, 0)})[0][(2, 0)] == 1 and lo[(2, 0)] == 0 and hi[(2, 0)] == 1
    # one transaction of the figure
    L = [([], [4]), ([], [4]), ([(0, 0), (1, 0)], [5, 3])]
    assert prorata(L, {(0, 0)})[0][(2, 0)] == 3 and prorata(L, {(0, 0)})[0][(2, 1)] == 1
    lab = fifo(L, {(0, 0)})[0]
    assert [sum(z is not None for z in lab[(2, j)]) for j in (0, 1)] == [4, 0]
    # worked ledger of section 6
    g1, g2, t1, t2, t3 = range(5)
    s, d, e = (g1, 0), (g2, 0), (g2, 1)
    a, b, c, hh, o, p = (t1, 0), (t1, 1), (t2, 0), (t2, 1), (t3, 0), (t3, 1)
    L = [([], [10]), ([], [7, 5]), ([s, d], [8, 6]), ([b, e], [9, 2]), ([a, c], [12, 4])]
    A = {s}
    tau, fee, _ = prorata(L, A)
    assert [tau[x] for x in (a, b, c, hh, o, p)] == [5, 3, 2, 1, 5, 2]
    assert [fee[t] for t in (t1, t2, t3)] == [2, 0, 0]
    q = prorata_q(L, A)[0]
    assert q[a] == Fraction(80, 17) and q[b] == Fraction(60, 17) and q[c] == Fraction(540, 187)
    assert q[hh] == Fraction(120, 187) and q[o] == Fraction(17040, 3179) and q[p] == Fraction(5680, 3179)
    lab, _ = fifo(L, A)
    assert [sum(z is not None for z in lab[x]) for x in (a, b, c, hh, o, p)] == [8, 2, 2, 0, 10, 0]
    cert = make_cert(L, A, o, 8, 2)
    assert cert["chain"] == [(o, 8), (c, 0), (b, 0), (s, 8)] and check_cert(cert, A, o, 8, 2, s, 8)
    assert set(cert["records"]) == {g1, t1, t2, t3}
    lo, hi = interval(L_dict(L), A, set(range(5)))
    assert [(lo[x], hi[x]) for x in (a, b, c, hh, o, p)] == [(4, 5), (3, 4), (2, 4), (0, 1), (4, 7), (1, 3)]
    lo, hi = interval(L_dict(L), A, {g1, g2, t1, t3})
    assert (lo[o], hi[o]) == (2, 10)
    tick("worked ledger")

def check_quadratic():
    for n in range(2, 41):
        L = [([], [n + 1]) for _ in range(n)]
        L.append(([(k, 0) for k in range(n)], [n * (n + 1)]))
        carry = (n, 0)
        pays = []
        for k in range(1, n + 1):
            t = len(L)
            L.append(([carry], [n, n * (n + 1 - k)]))
            pays.append((t, 0))
            carry = (t, 1)
        A = {(k, 0) for k in range(n)}
        J = joint(L, A)
        assert all(J[p] == {s: 1 for s in A} for p in pays)
        assert J[carry] == {s: 1 for s in A}
        assert sum(len(J[o]) for o in pays + [carry]) == n * n + n
        lab, _ = fifo(L, A)
        assert sum(nruns(lab[o]) for o in pays + [carry]) <= 2 * n
        tick("quadratic family, sizes")
    for n, m in ((3, 5), (7, 2), (20, 20)):
        L = [([], [m]) for _ in range(n)]
        L.append(([(k, 0) for k in range(n)], [n] * m))
        J = joint(L, {(k, 0) for k in range(n)})
        assert sum(len(J[(n, j)]) for j in range(m)) == n * m
        tick("one-transaction family")

def check_fooling():
    """the two-stage family behind the memory lower bound"""
    for n, M, B in ((1, 3, 4), (2, 2, 3), (3, 2, 2), (2, 3, 2)):
        seen, last = set(), set()
        for amounts in product(range(1, B + 1), repeat=n * M):
            a = [amounts[k * M:(k + 1) * M] for k in range(n)]
            L = [([], [M * B]) for _ in range(n)]
            L.append(([], [n * B - sum(a[k][j] for k in range(n)) for j in range(M)]))
            for k in range(n):
                L.append(([(k, 0)], list(a[k]) + [M * B - sum(a[k])]))
            for j in range(M):
                L.append(([(n, j)] + [(n + 1 + k, j) for k in range(n)], [n * B]))
            first = len(L)
            for j in range(M):
                L.append(([(first - M + j, 0)], [n * B]))
            A = {(k, 0) for k in range(n)}
            J = joint(L, A)
            lab = fifo(L, A)[0]
            ans = tuple(J[(first + j, 0)].get((k, 0), 0) for k in range(n) for j in range(M))
            assert ans == amounts
            assert ans == tuple(lab[(first + j, 0)].count((k, 0)) for k in range(n) for j in range(M))
            seen.add(ans)
            last.add(repr((L[first:], [val(L, i) for t in L[first:] for i in t[0]])))
        assert len(seen) == B ** (n * M) and len(last) == 1
        tick("fooling-set choices", len(seen))
    # separate traces can overshoot by a factor of two
    for n in range(1, 8):
        L = [([], [1]) for _ in range(2 * n)]
        L.append(([(k, 0) for k in range(2 * n)], [n, n]))
        J = joint(L, {(k, 0) for k in range(2 * n)})
        assert sum(J[(2 * n, 0)].values()) == 2 * n and not J[(2 * n, 1)]
        tick("overshoot family")

def big_ledger(rng, ncoin, ntx):
    """ncoin large coins; every transaction merges two unspent outputs and splits in two"""
    L = [([], [rng.randint(10**5, 10**6)]) for _ in range(ncoin)]
    unspent = [(t, 0) for t in range(ncoin)]
    for _ in range(ntx):
        ins = rng.sample(unspent, 2)
        for i in ins:
            unspent.remove(i)
        V = sum(val(L, i) for i in ins)
        kept = V - rng.randint(0, V // 1000)
        a = rng.randint(1, kept - 1)
        t = len(L)
        L.append((ins, [a, kept - a]))
        unspent += [(t, 0), (t, 1)]
    return L, unspent

def table(seeds=10, ncoin=40, nsrc=8):
    """the table of Section 6"""
    print("transactions & FIFO runs & bound & pro rata pairs & error/bound & lower/exact")
    for ntx in (25, 50, 100, 200, 400):
        runs = pairs = 0
        worst, low = Fraction(0), Fraction(1)
        for seed in range(seeds):
            L, unspent = big_ledger(random.Random(seed), ncoin, ntx)
            A = {(t, 0) for t in range(nsrc)}
            rl = fifo_runs(L, A)[0]
            nr = sum(sum(1 for lab, _ in rl[o] if lab is not None) for o in unspent)
            assert nr <= nsrc + sum(sum(1 for x in parts(L, t) if x) - 1 for t in range(ncoin, len(L)))
            runs += nr
            J = joint(L, A)
            pairs += sum(len(J[o]) for o in unspent)
            tau, fee, Tt = prorata(L, A)
            q, qfee = prorata_q(L, A)
            err = sum(abs(tau[o] - q[o]) for o in unspent) + sum(abs(fee[t] - qfee[t]) for t in fee)
            bound = sum(Fraction(sum(1 for x in parts(L, t) if x), 2)
                        for t in range(ncoin, len(L)) if Tt[t])
            assert err <= bound
            worst = max(worst, err / bound)
            lo = interval(L_dict(L), A, set(range(len(L))))[0]
            for o in unspent:
                if tau[o]:
                    low = min(low, Fraction(lo[o], tau[o]))
        print("%d & %.1f & %d & %.1f & %.3f & %.6f" % (
            ntx, runs / seeds, nsrc + 2 * ntx, pairs / seeds, float(worst), float(low)))

def main():
    if "--table" in sys.argv:
        table()
        return
    check_examples()
    check_quadratic()
    check_fooling()
    controls = {}
    for seed in range(600):
        rng = random.Random(seed)
        L = random_ledger(rng)
        check_one(rng, L, random_sources(rng, L), controls)
        tick("random ledgers")
        tick("random transactions", len(L))
    assert len(controls) == 2, controls
    for k in sorted(COUNT):
        print("%-66s %d" % (k, COUNT[k]))
    print("all checks passed")

if __name__ == "__main__":
    main()
