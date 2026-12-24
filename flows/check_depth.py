"""Depth tables: consistency, the share of large-output value they cover, and the second program's totals."""
import math

from common import check, data

BUCKETS = ["1", "2", "3_5", "6_10", "11_30", "31_60", "over_60"]
tables = {int(r["last_block"]): r for r in data("depth_tables.csv")}
for tip, r in tables.items():
    for side in ("lower", "upper"):
        total = sum(float(r[side + "_" + b]) for b in BUCKETS)
        check("H=%d, %s bound: the seven classes add to 100 percent" % (tip, side), abs(total - 100) < 0.05)
    s = float(r["shortest_path_over_60_pct"])
    m = float(r["lower_bound_over_60_pct"])
    lo = float(r["longest_path_over_60_pct"])
    check("H=%d: shortest path <= first-in-first-out lower bound <= longest path, over 60" % tip, s <= m <= lo)

second = data("depth_second_program_754999.csv")[0]
t = tables[754999]
check("H=754999: value classified agrees with the second program",
      abs(float(second["value_btc"]) - float(t["value_btc"])) <= 0.01)
check("H=754999: shortest and longest path shares over 60 agree with the second program",
      abs(float(second["shortest_path_over_60_pct"]) - float(t["shortest_path_over_60_pct"])) < 0.01
      and abs(float(second["longest_path_over_60_pct"]) - float(t["longest_path_over_60_pct"])) < 0.01)

cover = data("depth_coverage.csv")
for tip in (624999, 754999):
    made = sum(float(r["made_by_large_spenders_btc"]) for r in cover if int(r["stretch_end"]) <= tip)
    total = sum(float(r["all_large_outputs_btc"]) for r in cover if int(r["stretch_end"]) <= tip)
    share = made / total
    print("to block %d the classified outputs hold %.1f%% of the value of all large outputs" % (tip, 100 * share))
    if tip == 754999:
        print("      with the others counted as depth 1, at least %.1f%% of all value has depth above 60"
              % (math.floor(10 * share * float(t["lower_over_60"])) / 10))
