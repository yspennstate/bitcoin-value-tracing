"""Run every method on one synthetic ledger and count hits and misses."""
import random
import time
from dataclasses import asdict

from . import methods, rules, views
from .synth import Config, generate

TAU_VALUE = (0.0, 1e-4, 5e-4, 1e-3, 3e-3, 1e-2, 3e-2, 1e-1)          # share of the stolen value
TAU_RANK = (0.0, 1e-6, 1e-5, 3e-5, 1e-4, 3e-4, 1e-3, 3e-3, 1e-2, 3e-2)

VIEWS = {
    "raw": {},
    "swaps": dict(swaps=True, bridges=None, mixer=False),
    "bridges": dict(swaps=True, bridges="id", mixer=False),
    "full": dict(swaps=True, bridges="id", mixer=True),
    "noids": dict(swaps=True, bridges="soft", mixer=True),
}


def make_view(ledger, name):
    return views.raw(ledger) if name == "raw" else views.resolved(ledger, **VIEWS[name])


def average_precision(scores, truth, order):
    ranked = sorted((a for a in scores if scores[a] > 0), key=lambda a: (-scores[a], order[a]))
    hit, total = 0, 0.0
    for i, a in enumerate(ranked, 1):
        if a in truth:
            hit += 1
            total += hit / i
    return total / len(truth) if truth else 0.0


class Judge:
    def __init__(self, ledger, truth, seed):
        hidden = views.hidden_accounts(ledger)
        skip = hidden | truth.neutral | {truth.source}
        self.universe = [a for a in range(len(ledger.kinds)) if a not in skip]
        self.truth = truth.accounts - skip
        self.cash = dict(truth.cash)
        self.cash_total = sum(self.cash.values())
        self.deposits = views.deposit_addresses(ledger) - truth.neutral - {truth.source}
        self.stolen = truth.value
        order = list(range(len(ledger.kinds)))
        random.Random(f"ties-{seed}").shuffle(order)
        self.order = order

    def counts(self, flagged, amounts=None):
        """[tp, fp, fn, cash tp, cash fp, cash fn, value found, value claimed]"""
        tp = len(flagged & self.truth)
        dep = flagged & self.deposits
        ctp = len(dep & self.cash.keys())
        row = [tp, len(flagged) - tp, len(self.truth) - tp, ctp, len(dep) - ctp, len(self.cash) - ctp]
        if amounts is None or not self.cash_total:     # no stolen money reached a service
            return row + [None, None]
        found = sum(min(amounts.get(d, 0), self.cash.get(d, 0)) for d in dep)
        return row + [found / self.cash_total, sum(amounts.get(d, 0) for d in dep) / self.cash_total]

    def scored(self, scores, taus, amounts=None, accounts=True):
        scores = {a: s for a, s in scores.items() if s > 0}
        allowed = set(self.universe)
        scores = {a: s for a, s in scores.items() if a in allowed}
        rows = {}
        for tau in taus:
            rows[str(tau)] = self.counts({a for a, s in scores.items() if s >= tau and s > 0}, amounts)
        out = {"rows": rows}
        if accounts:
            out["ap"] = average_precision(scores, self.truth, self.order)
        out["cash_ap"] = average_precision({a: s for a, s in scores.items() if a in self.deposits},
                                           set(self.cash), self.order)
        return out


def linking(ledger, truth):
    """Hits of the bridge and mixer heuristics against the planted pairs."""
    out = {}
    for name, use_ids in (("bridge_ids", True), ("bridge_noids", False)):
        pairs = {(d[0], r[0]) for d, r in views.match_bridges(ledger, use_ids=use_ids)}
        out[name] = [len(pairs & truth.bridge), len(pairs), len(truth.bridge)]
    deps, wds = views.mixer_events(ledger)
    owner = {i: a for i, a, *_ in deps}
    real = {w: owner[d] for d, w in truth.mixer}          # withdrawal -> true depositor
    thief = truth.accounts | {truth.source}
    for names in (("reuse",), ("contact",), ("count",), ("reuse", "contact", "count")):
        links = views.match_mixer(ledger, names)
        good = [(d, w) for d, w, _ in links if real.get(w[0]) == d[1]]
        out["mix_" + "+".join(names)] = [len(good), len(links), len(real),
                                         sum(d[1] in thief for d, _ in good),
                                         sum(a in thief for a in real.values())]
    return out


def evaluate(seed, scenario, cfg=None, only=None):
    cfg = cfg or Config()
    ledger, truth = generate(seed, scenario, cfg)
    judge = Judge(ledger, truth, seed)
    results, broken = {}, []

    def record(name, fn):
        if only and not any(name.startswith(p) for p in only):
            return
        t = time.perf_counter()
        results[name] = fn()
        results[name]["sec"] = round(time.perf_counter() - t, 4)

    cache = {}

    def view(name):
        if name not in cache:
            v = make_view(ledger, name)
            cache[name] = (v, methods.edges(v))
        return cache[name]

    def rule(kind, vname):
        v = view(vname)[0]
        r = rules.run(kind, ledger.genesis, v.txs, v.terminal)
        if kind != "poison" and r.stolen != r.held + r.fees + r.pending + r.lost:
            broken.append(f"{kind}/{vname}")
        amounts = dict(r.inflow)
        return judge.scored({a: x / judge.stolen for a, x in r.inflow.items()}, TAU_VALUE, amounts)

    built = {}
    for vname in VIEWS:                       # built here so method times exclude it
        t = time.perf_counter()
        view(vname)
        built[vname] = round(time.perf_counter() - t, 4)

    for vname in VIEWS:
        for kind in rules.RULES:
            record(f"{kind}/{vname}", lambda k=kind, n=vname: rule(k, n))

    at = methods.stamp(ledger.theft_index())
    source = truth.source
    start = {}
    for a, s, n in ledger.stolen():
        start[(a, at, s)] = n * 1.0
    total = sum(start.values())
    start = {k: n / total for k, n in start.items()}

    def rank(fn):
        return lambda: judge.scored(fn(), TAU_RANK)

    full = lambda: view("full")
    # the published TTR: the same-transaction swap rule, no knowledge of services
    record("ttr/published", rank(lambda: methods.ttr(
        methods.edges(views.resolved(ledger, swaps=True, bridges=None, mixer=False, cut=False)), start)))
    record("ttr/full", rank(lambda: methods.ttr(full()[1], start, terminal=full()[0].terminal)))
    record("appr/raw", rank(lambda: methods.appr(view("raw")[1], source)))
    record("appr/full", rank(lambda: methods.appr(full()[1], source, terminal=full()[0].terminal)))

    def reach():
        first = methods.reach(full()[1], source, at, full()[0].terminal)
        return {"rows": {"0.0": judge.counts(set(first) - full()[0].hidden - judge_skip)}}

    judge_skip = truth.neutral | {source}
    record("reach/full", reach)

    def dense(seeded):
        v, es = full()
        if seeded:
            es = methods.cone(es, source, at, v.terminal)
        found = set().union(*methods.flowscope(es, v.hidden))
        return {"rows": {"0.0": judge.counts(found - judge_skip)}}

    record("flowscope/whole", lambda: dense(False))
    record("flowscope/seeded", lambda: dense(True))

    def maxflow():
        v, es = full()
        net = methods.TemporalFlow(es, source, at, v.terminal, judge.stolen)
        flows = {d: net.into(d) for d in judge.deposits}
        out = judge.scored({a: x / judge.stolen for a, x in flows.items()}, TAU_VALUE, flows, accounts=False)
        out["cash_only"] = True
        return out

    record("maxflow/full", maxflow)

    return {"seed": seed, "scenario": scenario, "cfg": asdict(cfg), "txs": len(ledger.txs),
            "accounts": len(ledger.kinds), "truth": len(judge.truth), "cash": len(judge.cash),
            "deposits": len(judge.deposits), "methods": results, "links": linking(ledger, truth),
            "view_sec": built, "conservation_failures": broken}
