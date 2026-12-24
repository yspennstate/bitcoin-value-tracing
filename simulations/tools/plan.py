"""The run plan: every job is (group, seed, subcommand, parameters, memory cap in GB).

Jobs of one group differ only in the seed and are pooled by merge.py.
"""


def decay_tx(N, k, a, drop=1e-3):
    """Transactions needed for the proportional-rule spread to fall by `drop`."""
    import math
    lam = 1 - (k - 1) / (N - 1) if a == 0 else 1 - k * (k - 1) * (N * a + 1) / ((k * a + 1) * N * (N - 1))
    return int(math.ceil(math.log(drop) / math.log(lam))) if lam > 0 else 10


def plan():
    jobs = []

    def add(group, cmd, params, seeds, cap=2):
        for s in range(1, seeds + 1):
            jobs.append((group, s, cmd, dict(params, seed=1000 + s), cap))

    # E1. exact decay under the proportional rule (small systems, many replicas)
    for N, k, a, reps in ((10, 2, 1, 25000), (100, 2, 1, 10000), (100, 2, 0.3, 10000),
                          (100, 2, 4, 10000), (100, 5, 1, 10000), (100, 2, 0, 10000),
                          (1000, 3, 0.5, 500)):
        add(f"decay_N{N}_k{k}_a{a}", "mix",
            dict(N=N, k=k, a=a, theta=0, rules="prop", tx=decay_tx(N, k, a), points=20, reps=reps), 4)
    # E2. rules side by side, growing system size
    for N, tau, reps, seeds in ((100, 200, 250, 4), (1000, 200, 50, 4), (10000, 200, 10, 4),
                                (100000, 200, 3, 4)):
        add(f"rules_N{N}", "mix", dict(N=N, k=2, a=1, theta=0.1, tau=tau, reps=reps,
                                       rules="fifo,large,tiho,prop,poison"), seeds)
    add("rules_N1000000", "mix", dict(N=1000000, k=2, a=1, theta=0.1, tau=100, reps=1,
                                      rules="fifo,large,tiho,prop,poison"), 3, cap=6)
    # E3. the late-time FIFO constant: fan-in k and split shape a
    for k in (2, 3, 5, 10):
        for a in (0.3, 1, 3):
            add(f"fifoc_k{k}_a{a}", "mix",
                dict(N=100000, k=k, a=a, theta=0.5, tau=300, reps=1, rules="fifo,prop"), 3)
    # E4. size of the initial mark, including a single coin
    for theta, reps in ((0, 10), (0.001, 1), (0.01, 1), (0.5, 1)):
        add(f"theta_{theta}", "mix", dict(N=100000, k=2, a=1, theta=theta, tau=100, reps=reps,
                                          rules="fifo,large,tiho,prop,poison"), 4)
    # E5. equal denominations
    for k in (2, 5):
        add(f"equal_k{k}", "mix", dict(N=10000, k=k, a=0, theta=0.1, tau=100, reps=5,
                                       rules="fifo,large,tiho,prop,poison"), 4)
    # E6. a pooled service holding P coins, used in a share pi of transactions
    for P in (2, 10, 100, 1000, 10000):
        for pi in (0.1, 0.5):
            add(f"pool_P{P}_pi{pi}", "mix",
                dict(N=100000, k=2, a=1, theta=0.1, tau=100, reps=1, pool=P, pi=pi,
                     rules="fifo,large,tiho,prop,poison"), 4)
    # E7. proportional equals the mean over rotated FIFO
    add("rot_N50", "rot", dict(N=50, k=2, a=1, theta=0.2, tx=200, M=1000000), 4)
    add("rot_N500", "rot", dict(N=500, k=3, a=0.5, theta=0.1, tx=2000, M=10000), 4)
    # E8. account model
    for N, seeds, reps, tau in ((1000, 4, 25, 200), (10000, 4, 5, 200), (100000, 4, 1, 100)):
        for s in (0, 0.8, 1.2):
            for b in (1, 4):
                add(f"acct_N{N}_s{s}_b{b}", "acct",
                    dict(N=N, s=s, b=b, theta=0.1, tau=tau, burn=30, reps=reps), seeds, cap=4)
    add("acct_N1000000_s0.8_b1", "acct", dict(N=1000000, s=0.8, b=1, theta=0.1, tau=50, burn=30, reps=1,
                                              rules="fifo,lifo,prop,poison"), 2, cap=6)
    for s in (0, 0.8):
        add(f"acctone_N10000_s{s}", "acct", dict(N=10000, s=s, b=1, theta=0, tau=200, burn=30, reps=25), 4, cap=4)
    # E9. one account receiving clean money and paying out
    for b in (0.5, 1, 1.5):
        add(f"source_b{b}", "source", dict(b=b, T=1, steps=10000, reps=5000), 4)
    add("source_long_b1", "source", dict(b=1, T=1, steps=100000, reps=1000), 4)
    add("source_T5_b1", "source", dict(b=1, T=5, steps=10000, reps=2000), 4)
    # E1 again for N = 1000, with new seeds and ten times the replicas
    for s in range(1, 11):
        jobs.append(("decaycheck_N1000_k3_a0.5", s, "mix",
                     dict(N=1000, k=3, a=0.5, theta=0, rules="prop", tx=decay_tx(1000, 3, 0.5),
                          points=20, reps=2000, seed=2000 + s), 4))
    # E3 to tau = 3000 on a system ten times smaller
    for k in (2, 3, 5, 10):
        for a in (0.3, 1):
            add(f"fifolong_k{k}_a{a}", "mix",
                dict(N=10000, k=k, a=a, theta=0.5, tau=3000, reps=1, rules="fifo"), 4, cap=4)
    # b = 1/2 again with units fine enough for t <= 1000 (t^4 <= 1e12 units)
    add("sourcefine_b0.5", "source", dict(b=0.5, T=1, steps=1000, reps=10000, unit=1e16), 4, cap=4)
    return jobs
