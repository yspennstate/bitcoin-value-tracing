"""Graph methods: temporal reach, personalized PageRank, TTR, dense flow and
temporal maximum flow.

All of them read an edge list taken from a view (views.py).  Amounts are turned
into integer value units so that assets can be added.
"""
import heapq
from bisect import bisect_left, bisect_right
from collections import defaultdict, deque, namedtuple

from .model import LOCK, RELEASE, value

# u pays v: u gives asset su at time tu, v gets asset sv at time tv.
# A swap is the edge with u == v.
Edge = namedtuple("Edge", "u v su sv tu tv amount value")


def stamp(tx, op=0):
    """Time of one transfer: transactions in order, then transfers inside one."""
    return tx * 1000 + op


def edges(view):
    """Transfers of a view.  A LOCK and its RELEASE become a single edge, and a
    forwarding contract is replaced by direct edges from the caller to the
    recipients of its internal transfers."""
    out, locked = [], {}
    for i, tx in enumerate(view.txs):
        ops = tx.ops
        if tx.kind == "disperse":
            ops = [(ops[0][0],) + op[1:] for op in ops[1:]]
        for k, (src, dst, s, n, role, link) in enumerate(ops):
            now = stamp(i, k)
            if role == LOCK:
                locked[link] = (now, src, s, n)
            elif role == RELEASE and link in locked:
                t, u, su, nu = locked.pop(link)
                # a swap is a move inside the caller's own wallet
                v = u if link[0] == "swap" else dst
                out.append(Edge(u, v, su, s, t, now, n, value(s, n)))
            else:
                out.append(Edge(src, dst, s, s, now, now, n, value(s, n)))
    for link, (t, u, su, nu) in locked.items():      # never released
        out.append(Edge(u, u, su, su, t, t, nu, value(su, nu)))
    out.sort(key=lambda e: (e.tu, e.tv))
    return out


def reach(es, source, t0, terminal):
    """Accounts that can have received something that left `source` after t0,
    with the earliest time each was reached."""
    first = {source: t0}
    for e in es:                                      # already in time order
        if e.u != e.v and e.u in first and e.tu > first[e.u] and e.u not in terminal:
            if e.tv < first.get(e.v, 1 << 60):
                first[e.v] = e.tv
    return first


def cone(es, source, t0, terminal):
    """Edges that can carry money from the source, in time order."""
    first = reach(es, source, t0, terminal)
    return [e for e in es if e.u in first and e.tu > first[e.u] and e.u not in terminal and e.u != e.v]


# -- personalized PageRank ----------------------------------------------------
def appr(es, source, alpha=0.15, eps=1e-5, terminal=frozenset()):
    """Andersen-Chung-Lang forward push on the value-weighted directed graph,
    ignoring time and asset."""
    w = defaultdict(float)
    for e in es:
        if e.u != e.v:
            w[(e.u, e.v)] += e.value
    nbr = defaultdict(list)
    for (u, v), x in w.items():
        nbr[u].append((v, x))
    total = {u: sum(x for _, x in l) for u, l in nbr.items()}
    p, r = defaultdict(float), defaultdict(float)
    r[source] = 1.0
    queue, queued = deque([source]), {source}
    while queue:
        u = queue.popleft()
        queued.discard(u)
        x, r[u] = r[u], 0.0
        if u in terminal or u not in nbr:
            p[u] += x
            continue
        p[u] += alpha * x
        for v, weight in nbr[u]:
            r[v] += (1 - alpha) * x * weight / total[u]
            if r[v] > eps and v not in queued:
                queue.append(v)
                queued.add(v)
    return dict(p)


class _Side:
    """The edges of one account in one asset and direction, sorted by time."""

    def __init__(self, items):
        items.sort()
        self.times = [t for t, _ in items]
        self.edges = [e for _, e in items]


def ttr(es, start, alpha=0.15, beta=0.7, eps=1e-3, terminal=frozenset(), max_push=200000):
    """Transaction Tracing Rank of Wu et al. (TRacer, Algorithm 1): a local
    push that follows time, weights neighbours by amount, looks forward with
    weight beta and backward with 1 - beta, and follows swaps into the asset
    received.  `start` maps (account, time, asset) to a share of the initial
    residual.  Returns {account: rank}."""
    out_items, in_items = defaultdict(list), defaultdict(list)
    for e in es:
        out_items[(e.u, e.su)].append((e.tu, e))
        in_items[(e.v, e.sv)].append((e.tv, e))
    out = {k: _Side(v) for k, v in out_items.items()}
    inn = {k: _Side(v) for k, v in in_items.items()}
    # weight of the edges from position i onward (out) / before position i (in),
    # counting a swap edge once on the asset it starts from
    out_sum, in_sum = {}, {}
    for k, side in out.items():
        acc = [0] * (len(side.edges) + 1)
        for i in range(len(side.edges) - 1, -1, -1):
            acc[i] = acc[i + 1] + side.edges[i].value
        out_sum[k] = acc
    for k, side in inn.items():
        acc = [0]
        for e in side.edges:
            acc.append(acc[-1] + e.value)
        in_sum[k] = acc

    p = defaultdict(float)
    res = defaultdict(dict)                  # account -> {(time, asset): residual}
    mass = defaultdict(float)
    heap = []

    def add(u, t, s, x):
        res[u][(t, s)] = res[u].get((t, s), 0.0) + x
        mass[u] += x
        if mass[u] >= eps:
            heapq.heappush(heap, (-mass[u], u))

    def deliver(e, x, forward, seen):
        """Push x through edge e, following a swap to the other asset."""
        if e.u != e.v:
            if forward:
                add(e.v, e.tv, e.sv, x)
            else:
                add(e.u, e.tu, e.su, x)
            return
        u, s, t = (e.u, e.sv, e.tv) if forward else (e.u, e.su, e.tu)
        side = (out if forward else inn).get((u, s))
        nxt = []
        if side is not None:
            nxt = side.edges[bisect_right(side.times, t):] if forward else side.edges[:bisect_left(side.times, t)]
        if not nxt or seen >= 3:
            add(u, t, s, x)
            return
        for f in nxt:
            deliver(f, x / len(nxt), forward, seen + 1)

    for (u, t, s), x in start.items():
        add(u, t, s, x)
    pushes = 0
    while heap and pushes < max_push:
        neg, u = heapq.heappop(heap)
        if mass[u] < eps or -neg != mass[u]:
            continue
        pushes += 1
        items, res[u], mass[u] = res[u], {}, 0.0
        p[u] += alpha * sum(items.values())
        if u in terminal:
            p[u] += (1 - alpha) * sum(items.values())
            continue
        start_at = defaultdict(float)        # (asset, direction, position) -> weight
        for (t, s), x in items.items():
            for forward, coeff in ((True, (1 - alpha) * beta), (False, (1 - alpha) * (1 - beta))):
                side = (out if forward else inn).get((u, s))
                if side is not None:
                    i = bisect_right(side.times, t) if forward else bisect_left(side.times, t)
                    total = out_sum[(u, s)][i] if forward else in_sum[(u, s)][i]
                else:
                    total = 0
                if total:
                    start_at[(s, forward, i)] += coeff * x / total
                else:
                    add(u, t, s, coeff * x)
        # one pass per side: edge e receives value(e) * (sum of the factors of
        # every residual whose edge set contains e)
        groups = defaultdict(dict)
        for (s, forward, i), a in start_at.items():
            groups[(s, forward)][i] = a
        for (s, forward), at in groups.items():
            side = (out if forward else inn)[(u, s)]
            order = range(min(at), len(side.edges)) if forward else range(max(at) - 1, -1, -1)
            running = 0.0
            for k in order:
                running += at.get(k if forward else k + 1, 0.0)
                e = side.edges[k]
                if running:
                    deliver(e, running * e.value, forward, 0)
    for u, x in mass.items():
        p[u] += alpha * x
    return dict(p)


# -- dense flow ---------------------------------------------------------------
def flowscope(es, hidden, lam=4.0):
    """FlowScope (Li et al., AAAI 2020) with three layers: senders A, middle
    accounts M, receivers C.  Greedy peeling of the lightest node; returns the
    best (senders, middle, receivers)."""
    w = defaultdict(int)
    for e in es:
        if e.u != e.v and e.u not in hidden and e.v not in hidden:
            w[(e.u, e.v)] += e.value
    if not w:
        return set(), set(), set()
    nbr = {"A": defaultdict(dict), "Mi": defaultdict(dict), "Mo": defaultdict(dict), "C": defaultdict(dict)}
    for (u, v), x in w.items():
        # A -> M and M -> C carry the same transfers
        nbr["A"][u][v] = x
        nbr["Mi"][v][u] = x
        nbr["Mo"][u][v] = x
        nbr["C"][v][u] = x
    mids = set(nbr["Mi"]) | set(nbr["Mo"])
    alive = {("A", u) for u in nbr["A"]} | {("M", u) for u in mids} | {("C", u) for u in nbr["C"]}
    inflow = {u: sum(nbr["Mi"].get(u, {}).values()) for u in mids}
    outflow = {u: sum(nbr["Mo"].get(u, {}).values()) for u in mids}
    deg = {("A", u): sum(d.values()) for u, d in nbr["A"].items()}
    deg.update({("C", u): sum(d.values()) for u, d in nbr["C"].items()})

    def mid_score(u):
        f, q = min(inflow[u], outflow[u]), max(inflow[u], outflow[u])
        return (1 + lam) * f - lam * q

    def priority(node):
        layer, u = node
        if layer == "M":
            f, q = min(inflow[u], outflow[u]), max(inflow[u], outflow[u])
            return f - lam / (1 + lam) * q
        return deg[node]

    heap = [(priority(n), n) for n in alive]
    heapq.heapify(heap)
    total = sum(mid_score(u) for u in mids)
    best, best_step = total / len(alive), 0
    removed = []
    start = set(alive)

    def drop_weight(node, x):
        deg[node] -= x

    while len(alive) > 1:
        pr, node = heapq.heappop(heap)
        if node not in alive or pr != priority(node):
            continue
        alive.discard(node)
        removed.append(node)
        layer, u = node
        touched = []
        if layer == "M":
            total -= mid_score(u)
            for a, x in nbr["Mi"].get(u, {}).items():
                if ("A", a) in alive:
                    drop_weight(("A", a), x)
                    touched.append(("A", a))
            for c, x in nbr["Mo"].get(u, {}).items():
                if ("C", c) in alive:
                    drop_weight(("C", c), x)
                    touched.append(("C", c))
        else:
            side, flow = ("A", inflow) if layer == "A" else ("C", outflow)
            for m, x in nbr[side].get(u, {}).items():
                if ("M", m) in alive:
                    total -= mid_score(m)
                    flow[m] -= x
                    total += mid_score(m)
                    touched.append(("M", m))
        for n in touched:
            heapq.heappush(heap, (priority(n), n))
        score = total / len(alive)
        if score > best:
            best, best_step = score, len(removed)
    keep = start - set(removed[:best_step])
    layers = tuple({u for layer, u in keep if layer == x} for x in "AMC")
    return layers


# -- temporal maximum flow ----------------------------------------------------
class TemporalFlow:
    """Time-expanded network of the cone of the source.  Each receipt opens a
    new state of the receiving account; money waits in an account at no cost and
    a transfer can draw only on what arrived before it (the temporal flow model
    of Kosyfaki et al.).  Value is measured in value units."""

    INF = 1 << 120

    def __init__(self, es, source, t0, terminal, supply):
        self.head, self.cap, self.adj = [], [], []
        self.states = defaultdict(list)           # account -> [(time, node)]
        self.S = self.node()
        first = self.node()
        self.states[source].append((t0, first))
        self.arc(self.S, first, supply)
        for e in cone(es, source, t0, terminal):
            have = self.states.get(e.u)
            if not have:
                continue
            i = bisect_left(have, (e.tu, -1)) - 1
            if i < 0:
                continue
            tail = have[i][1]
            node = self.node()
            seq = self.states[e.v]
            if seq and seq[-1][0] <= e.tv:
                self.arc(seq[-1][1], node, self.INF)
                seq.append((e.tv, node))
            elif seq:                              # a late release: splice it in
                j = bisect_right(seq, (e.tv, self.INF))
                if j:
                    self.arc(seq[j - 1][1], node, self.INF)
                self.arc(node, seq[j][1], self.INF)
                seq.insert(j, (e.tv, node))
            else:
                seq.append((e.tv, node))
            self.arc(tail, node, e.value)

    def node(self):
        self.adj.append([])
        return len(self.adj) - 1

    def arc(self, u, v, c):
        self.adj[u].append(len(self.head))
        self.head.append(v)
        self.cap.append(c)
        self.adj[v].append(len(self.head))
        self.head.append(u)
        self.cap.append(0)

    def into(self, sink):
        """Largest amount that can have travelled from the source to `sink`."""
        ends = [n for _, n in self.states.get(sink, ())]
        if not ends:
            return 0
        head, adj = self.head, self.adj
        T = len(adj)                               # virtual sink
        is_end = set(ends)
        # only nodes that can still reach the sink matter
        useful = set(ends)
        stack = list(ends)
        while stack:
            v = stack.pop()
            for a in adj[v]:
                if a & 1:                          # reverse arc: head is a predecessor
                    u = head[a]
                    if u not in useful:
                        useful.add(u)
                        stack.append(u)
        if self.S not in useful:
            return 0
        cap = self.cap[:]
        total = 0
        while True:
            level = {self.S: 0}
            queue = deque([self.S])
            found = False
            while queue:
                u = queue.popleft()
                if u in is_end:
                    found = True
                    continue
                for a in adj[u]:
                    v = head[a]
                    if cap[a] and v in useful and v not in level:
                        level[v] = level[u] + 1
                        queue.append(v)
            if not found:
                return total
            it = dict.fromkeys(level, 0)
            while True:                            # augment along level paths
                path, u = [], self.S
                while u not in is_end:
                    arcs, i = adj[u], it[u]
                    while i < len(arcs):
                        a = arcs[i]
                        v = head[a]
                        if cap[a] and level.get(v) == level[u] + 1:
                            break
                        i += 1
                    it[u] = i
                    if i == len(arcs):
                        if not path:
                            break
                        level[u] = -1              # dead end
                        a = path.pop()
                        u = head[a ^ 1]
                        it[u] += 1
                        continue
                    path.append(arcs[i])
                    u = head[arcs[i]]
                if u not in is_end:
                    break
                f = min(cap[a] for a in path)
                for a in path:
                    cap[a] -= f
                    cap[a ^ 1] += f
                total += f
