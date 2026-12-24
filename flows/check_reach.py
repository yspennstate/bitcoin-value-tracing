"""Reach within 60 spends: estimates from the sampled transactions.
Writes out/reach_series.csv and out/reach_growth.csv."""
import numpy as np

from common import data, save_csv

HOPS = [1, 5, 10, 20, 30, 40, 50, 60]
BW, NBOOT, NGRID = 1e6, 1000, 1001

samples = {}
for r in data("reach_samples.csv"):
    s = samples.setdefault(int(r["height"]), dict(n=int(r["transactions_to_height"]), src=[], reach=[], hop=[]))
    s["src"].append(int(r["source_index"]))
    s["reach"].append([int(r["r%d" % h]) for h in HOPS])
    s["hop"].append(int(r["last_hop_reported"]))

rng = np.random.default_rng(1)
out, growth = [], []
for height, s in samples.items():
    n = s["n"]
    src = np.array(s["src"], float)
    reach = np.array(s["reach"], float)
    k = len(src)
    y = reach[:, HOPS.index(60)]
    plain = y.mean()
    se = y.std(ddof=1) / np.sqrt(k)
    # kernel mean of reach over chain position, averaged over positions; bootstrap over the sampled transactions
    grid = np.linspace(0, n - 1, NGRID)
    w = np.exp(-0.5 * ((grid[:, None] - src[None, :]) / BW) ** 2)
    counts = rng.multinomial(k, np.full(k, 1.0 / k), size=NBOOT).T.astype(float)
    counts = np.column_stack([np.ones(k), counts])
    den = w @ counts
    vals = np.trapezoid((w @ (counts * y[:, None])) / np.maximum(den, 1e-300), grid, axis=0) / (n - 1)
    kern, boot = vals[0], vals[1:]
    lo, hi = np.percentile(boot, [2.5, 97.5])
    later = n * (n - 1) / 2  # ordered (earlier, later) pairs; reach counts the source itself
    r = dict(height=height, transactions=n, sources=k, src_min=src.min() / n, src_mean=src.mean() / n,
             src_max=src.max() / n, rows_min=min(s["hop"]), rows_max=max(s["hop"]), plain_mean=plain,
             plain_ci=1.96 * se, kernel_mean=kern, kern_lo=lo, kern_hi=hi, ordered_pairs=n * kern,
             frac_of_later=n * (kern - 1) / later, frac_lo=n * (lo - 1) / later, frac_hi=n * (hi - 1) / later,
             min_den=den[:, 0].min())
    out.append(r)
    for i, h in enumerate(HOPS):
        growth.append(dict(height=height, hops=h, mean_reach=reach[:, i].mean(),
                           median_reach=float(np.median(reach[:, i])), share_of_all=reach[:, i].mean() / n))
    print("block %d: %d transactions, %d sampled, share of later pairs joined %.1f%% [%.1f, %.1f]; "
          "mean reach at 10, 20, 60 spends %.3g, %.3g, %.3g" %
          (height, n, k, 100 * r["frac_of_later"], 100 * r["frac_lo"], 100 * r["frac_hi"],
           reach[:, HOPS.index(10)].mean(), reach[:, HOPS.index(20)].mean(), y.mean()))

save_csv("reach_series.csv", out)
save_csv("reach_growth.csv", growth)
