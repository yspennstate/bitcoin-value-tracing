"""Large outputs (10 BTC and more): the two programs compared stretch by stretch and the totals recomputed.
Writes out/flow_series.csv and out/selfpay_totals.csv."""
from common import check, data, save_csv

# program A, the stretches in which every input value is known
p1 = {int(r["stretch_end"]): dict(spent=float(r["spent_btc"]), large=float(r["into_large_pct"]),
                                  small=float(r["into_small_pct"]), fee=float(r["fee_pct"]))
      for r in data("large_stretches_program_a.csv")}

# program B, written separately; from 575,000 it splits each stretch by the self-paying flag
p2 = {int(r["stretch_end"]): dict(large=float(r["into_large_pct"]),
                                  spent=float(r["spent_btc"]) if r["spent_btc"] else None)
      for r in data("large_stretches_program_b.csv")}
flag = {}
for r in data("large_stretches_selfpay_b.csv"):
    flag.setdefault(int(r["stretch_end"]), {})[int(r["self_paying"])] = (
        int(r["transactions"]), float(r["spent_btc"]), float(r["into_large_pct"]))
for h, d in flag.items():
    spent = d[0][1] + d[1][1]
    p2.setdefault(h, dict(large=(d[0][1] * d[0][2] + d[1][1] * d[1][2]) / spent, spent=spent))

both = sorted(set(p1) & set(p2))
dl = max(abs(p1[h]["large"] - p2[h]["large"]) for h in both)
ds = max(abs(p1[h]["spent"] - p2[h]["spent"]) for h in both if p2[h]["spent"] is not None)
print("programs A and B share %d stretches, to block %d; share differs by at most %.4f points, "
      "amount by at most %.2f BTC" % (len(both), both[-1], dl, ds))
check("shares of the two programs agree to 0.0005 points", dl <= 0.0005 + 1e-9)
grid = list(range(542499, max(p2) + 1, 1250))
check("no stretch is missing from 541,250 to %d" % max(p2), all(h in p2 for h in grid))
check("large, small and fee add to 100 percent in every row of program A",
      max(abs(p1[h]["large"] + p1[h]["small"] + p1[h]["fee"] - 100) for h in p1) < 0.01)

# totals for blocks 541,250 to 624,999: the sum of the stretches against the single run over the whole range
t = data("large_range_totals.csv")[0]
total, into = float(t["spent_btc"]), float(t["into_large_btc"])
other, same = float(t["other_address_btc"]), float(t["same_address_btc"])
rng = [h for h in grid if h <= 624999]
spent = sum(p2[h]["spent"] if p2[h]["spent"] is not None else p1[h]["spent"] for h in rng)
into_s = sum((p2[h]["spent"] if p2[h]["spent"] is not None else p1[h]["spent"]) * p2[h]["large"] / 100 for h in rng)
print("%d stretches to 624,999: spent %.0f BTC, into large outputs %.0f BTC, share %.2f%%"
      % (len(rng), total, into, 100 * into / total))
check("sum of the stretches agrees with the whole-range run",
      abs(spent / total - 1) < 1e-6 and abs(into_s / spent - into / total) < 1e-5)
check("same address plus different address equals the part into large outputs", abs(other + same - into) < 0.02)
print("same address %.1f%% and another address %.1f%% of the value spent; %.1f%% to small outputs or fees"
      % (100 * same / total, 100 * other / total, 100 * (1 - into / total)))

# self-paying split, 575,000 to 651,249 (the table of Section 4)
split = []
for k, name in ((1, "self-paying"), (0, "others")):
    split.append(dict(transactions_kind=name, number=sum(flag[h][k][0] for h in flag),
                      spent_btc=sum(flag[h][k][1] for h in flag),
                      into_large_btc=sum(flag[h][k][1] * flag[h][k][2] for h in flag) / 100))
split.append(dict(transactions_kind="all", number=sum(r["number"] for r in split),
                  spent_btc=sum(r["spent_btc"] for r in split),
                  into_large_btc=sum(r["into_large_btc"] for r in split)))
for r in split:
    r["share_pct"] = 100 * r["into_large_btc"] / r["spent_btc"]
    print("%-12s %9d transactions, %.0f BTC, %.2f%%" % (r["transactions_kind"], r["number"], r["spent_btc"],
                                                        r["share_pct"]))
print("self-paying part of the value spent: %.1f%%" % (100 * split[0]["spent_btc"] / split[2]["spent_btc"]))
for k, name in ((1, "self-paying"), (0, "others")):
    s = [flag[h][k][2] for h in flag]
    print("per stretch, %s: %.1f%% to %.1f%%, %d stretches" % (name, min(s), max(s), len(flag)))
al = [p2[h]["large"] for h in grid]
print("per stretch, all transactions, blocks 541,250 to %d: %.1f%% to %.1f%%, %d stretches"
      % (max(p2), min(al), max(al), len(al)))
h = 591249
print("stretch ending %d: %.1f million BTC spent, %.1f million by self-paying transactions"
      % (h, p2[h]["spent"] / 1e6, flag[h][1][1] / 1e6))

# the second program's own split of the other transactions, 576,249 to 623,749
n, worst, btc = 0, 0.0, 0
for r in data("large_stretches_others_a.csv"):
    h = int(r["stretch_end"])
    if h in flag:
        n += 1
        btc += abs(float(r["spent_btc"]) - flag[h][0][1]) > 0.01
        worst = max(worst, abs((100 - float(r["into_small_pct"]) - float(r["fee_pct"])) - flag[h][0][2]))
print("other transactions, programs A and B: %d stretches, largest share difference %.4f points" % (n, worst))
check("the two programs agree on the split by self-payment to 0.0008 points", btc == 0 and worst <= 0.0008 + 1e-9)
check("self-paying plus others equals all transactions in every stretch",
      max(abs(flag[h][0][1] + flag[h][1][1] - p2[h]["spent"]) for h in flag) < 0.02)

out = []
for h in grid:
    s = p2[h]["spent"] if p2[h]["spent"] is not None else p1[h]["spent"]
    f = flag.get(h)
    out.append(dict(stretch_end=h, spent_btc="%.2f" % s, share_into_large_pct="%.4f" % p2[h]["large"],
                    other_txs_btc="%.2f" % f[0][1] if f else "",
                    other_txs_share_pct="%.4f" % f[0][2] if f else "",
                    selfpay_txs_btc="%.2f" % f[1][1] if f else "",
                    selfpay_txs_share_pct="%.4f" % f[1][2] if f else ""))
save_csv("flow_series.csv", out)
save_csv("selfpay_totals.csv", split)
