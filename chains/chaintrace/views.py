"""What the tracer knows about services, and how it rewrites the ledger.

The raw view treats every contract as an ordinary account.  A resolved view
uses what is public on a chain:

* swaps: a pool call gives one asset and returns another in one transaction, so
  the mark follows the returned asset (LOCK then RELEASE under one link);
* bridges: a deposit on one chain and a release on the other are joined by the
  transfer id when the bridge publishes one, otherwise by amount and time;
* mixers: deposits and withdrawals are joined only when behaviour gives them
  away (address reuse, earlier direct contact, matching note counts);
* services: pools, bridges, mixers and exchange hot wallets never pass a mark
  on by themselves.

Nothing here uses the generator's private record of who owns what.
"""
from collections import defaultdict

from .model import LOCK, PLAIN, RELEASE, Tx

SERVICES = ("pool", "bridge", "mixer", "hot", "relayer")


def services(ledger):
    return {a for a, k in enumerate(ledger.kinds) if k in SERVICES}


def hidden_accounts(ledger):
    """Contracts and service wallets: public, and never reported as suspects."""
    return frozenset(services(ledger) | {a for a, k in enumerate(ledger.kinds) if k == "contract"})


def deposit_addresses(ledger):
    """Addresses whose every outgoing transfer goes to an exchange hot wallet
    (the deposit-address pattern of Victor, FC 2020, without its amount and
    delay conditions)."""
    hot = {a for a, k in enumerate(ledger.kinds) if k == "hot"}
    to_hot, other = set(), set()
    for tx in ledger.txs:
        for src, dst, *_ in tx.ops:
            (to_hot if dst in hot else other).add(src)
    return to_hot - other - services(ledger)


def bridge_events(ledger):
    """Lists of (tx index, op index, account, asset, amount, time, ref)."""
    out, back = [], []
    for i, tx in enumerate(ledger.txs):
        if tx.kind == "bridge_out":
            src, _, s, n = tx.ops[0][:4]
            out.append((i, 0, src, s, n, tx.t, tx.ref))
        elif tx.kind == "bridge_in":
            _, dst, s, n = tx.ops[0][:4]
            back.append((i, 0, dst, s, n, tx.t, tx.ref))
    return out, back


def match_bridges(ledger, use_ids=True, tolerance=0.004, window=40):
    """Pairs of (deposit event, release event).

    Releases that carry the id of a deposit are matched by id.  The others are
    matched greedily in deposit order: among unused releases within `window`
    time units whose amount lies within `tolerance` below the deposit, take the
    closest amount, then the earliest.  Assets on the two chains pair up as the
    stable token of each."""
    out, back = bridge_events(ledger)
    pairs, used = [], set()
    by_ref = {e[6]: j for j, e in enumerate(back) if e[6] is not None}
    rest = []
    for d in out:
        if use_ids and d[6] is not None and d[6] in by_ref:
            j = by_ref[d[6]]
            used.add(j)
            pairs.append((d, back[j]))
        else:
            rest.append(d)
    start = 0
    for d in rest:
        t, n = d[5], d[4]
        while start < len(back) and back[start][5] <= t:
            start += 1
        best = None
        for j in range(start, len(back)):
            r = back[j]
            if r[5] > t + window:
                break
            if j in used or (use_ids and r[6] is not None):
                continue
            gap = n - r[4]
            if 0 <= gap <= tolerance * n and (best is None or gap < best[0]):
                best = (gap, j)
        if best:
            used.add(best[1])
            pairs.append((d, back[best[1]]))
    return pairs


def mixer_events(ledger):
    """Deposits (i, account, asset, note, time) and withdrawals to recipients."""
    deps, wds = [], []
    for i, tx in enumerate(ledger.txs):
        if tx.kind == "mix_dep":
            src, _, s, n = tx.ops[0][:4]
            deps.append((i, src, s, n, tx.t))
        elif tx.kind == "mix_wd":
            _, dst, s, n = tx.ops[0][:4]
            wds.append((i, dst, s, tx.ref, tx.t))     # ref holds the note size
    return deps, wds


def match_mixer(ledger, heuristics=("reuse", "contact", "count")):
    """Links (deposit event, withdrawal event, heuristic) from careless use.

    reuse:   the withdrawal goes to the depositing address itself;
    contact: the recipient has a direct transfer with the depositor somewhere
             in the ledger (a tracer reads the whole record after the fact);
    count:   one address made k >= 3 deposits of a note size and one recipient
             later drew exactly k withdrawals of that size, and no other
             depositor made exactly k.
    Each deposit and each withdrawal is used at most once."""
    deps, wds = mixer_events(ledger)
    contact = defaultdict(set)
    for tx in ledger.txs:
        if tx.kind not in ("mix_dep", "mix_wd"):
            for src, dst, *_ in tx.ops:
                contact[src].add(dst)
                contact[dst].add(src)
    svc = services(ledger)
    free = defaultdict(list)                  # (note, depositor) -> deposits
    for d in deps:
        free[(d[3], d[1])].append(d)
    depositors = defaultdict(set)
    for note, a in free:
        depositors[note].add(a)
    links, used_d, used_w = [], set(), set()

    def take(note, a, w, why):
        for d in free[(note, a)]:
            if d[0] not in used_d and d[4] < w[4]:
                used_d.add(d[0])
                used_w.add(w[0])
                links.append((d, w, why))
                return

    for w in wds:
        _, r, _, note, t = w
        if "reuse" in heuristics and r in depositors[note]:
            take(note, r, w, "reuse")
        if w[0] not in used_w and "contact" in heuristics:
            near = sorted(a for a in contact[r] & depositors[note] if a not in svc)
            if len(near) == 1:
                take(note, near[0], w, "contact")
    if "count" in heuristics:
        by_count = defaultdict(list)
        for (note, a), ds in free.items():
            by_count[(note, len(ds))].append(a)
        got = defaultdict(list)
        for w in wds:
            got[(w[3], w[1])].append(w)
        for (note, r), ws in got.items():
            k = len(ws)
            who = by_count.get((note, k), [])
            if k >= 3 and len(who) == 1:
                for w in ws:
                    if w[0] not in used_w:
                        take(note, who[0], w, "count")
    return links


class View:
    """txs: the transactions the method reads; terminal: accounts that do not
    pass a mark on; hidden: accounts never reported as suspects."""

    def __init__(self, txs, terminal, hidden):
        self.txs, self.terminal, self.hidden = txs, terminal, hidden


def raw(ledger):
    return View(ledger.txs, frozenset(), hidden_accounts(ledger))


def resolved(ledger, swaps=True, bridges="id", mixer=True, cut=True):
    """bridges: 'id' (use published ids, else match by amount and time),
    'soft' (ignore ids), or None.  cut=False keeps service accounts ordinary
    (used with bridges and mixer off)."""
    edits = {}                                  # (tx, op) -> (role, link)
    if swaps:
        for i, tx in enumerate(ledger.txs):
            if tx.kind == "swap":
                edits[(i, 0)] = (LOCK, ("swap", i))
                edits[(i, 1)] = (RELEASE, ("swap", i))
    if bridges:
        for d, r in match_bridges(ledger, use_ids=bridges == "id"):
            edits[(d[0], d[1])] = (LOCK, ("bridge", d[0]))
            edits[(r[0], r[1])] = (RELEASE, ("bridge", d[0]))
    if mixer:
        for d, w, _ in match_mixer(ledger):
            if d[0] < w[0]:
                edits[(d[0], 0)] = (LOCK, ("mix", d[0]))
                edits[(w[0], 0)] = (RELEASE, ("mix", d[0]))
    txs = list(ledger.txs)
    by_tx = defaultdict(dict)
    for (i, j), e in edits.items():
        by_tx[i][j] = e
    for i, es in by_tx.items():
        tx = txs[i]
        ops = [op[:4] + es.get(j, (PLAIN, None)) if op[4] == PLAIN else op for j, op in enumerate(tx.ops)]
        txs[i] = Tx(tx.t, ops, tx.kind, tx.chain, tx.payer, tx.fee, tx.ref)
    return View(txs, frozenset(services(ledger)) if cut else frozenset(), hidden_accounts(ledger))
