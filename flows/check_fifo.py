"""First-in-first-out fragmentation: agreement of the 16 parts, totals, and comparison with the other two traces.
Writes out/fifo_series.csv."""
from common import check, data, save_csv


def scheduled_subsidy(h):
    """Scheduled subsidy of blocks 0..h inclusive, in satoshis."""
    total, e = 0, 0
    while True:
        lo, hi = e * 210000, min(h, (e + 1) * 210000 - 1)
        if lo > h:
            return total
        total += (hi - lo + 1) * (50 * 10**8 >> e)
        e += 1


parts = [{} for _ in range(16)]
for r in data("fragmentation_parts.csv"):
    parts[int(r["part"])][int(r["block"])] = {k: int(v) for k, v in r.items()}
blocks = sorted(parts[0])
check("all 16 parts have the same checkpoints", all(sorted(p) == blocks for p in parts))
print("      %d checkpoints, the last at block %d" % (len(blocks), blocks[-1]))
common = ["unspent_outputs", "inputs_without_output", "transactions", "coinbase_outputs", "value_mismatch",
          "repeated_id_outputs", "live_transactions"]
for k in common:
    check("the 16 parts agree on " + k, all(len({p[b][k] for p in parts}) == 1 for b in blocks))
check("no transaction has inputs different from outputs plus fee", all(parts[0][b]["value_mismatch"] == 0 for b in blocks))

full = {int(r["block"]): {k: int(v) for k, v in r.items()} for r in data("fragmentation_undivided.csv")}
rows, shared = [], 0
for b in blocks:
    p = parts[0][b]
    runs = sum(q[b]["runs_of_this_part"] for q in parts)
    row = dict(block=b, live_out=p["unspent_outputs"], runs=runs, mean_runs=runs / p["unspent_outputs"],
               txs=p["transactions"], coinbase_outputs=p["coinbase_outputs"],
               zero_value_spends=p["inputs_without_output"], value_mismatch=p["value_mismatch"],
               dup=p["repeated_id_outputs"], run_p50="", run_p90="", run_p99="", run_max="")
    f = full.get(b)
    if f:
        shared += 1
        same = (f["runs"], f["unspent_outputs"], f["coinbase_outputs"], f["transactions"], f["inputs_without_output"])
        if same != (runs, row["live_out"], row["coinbase_outputs"], row["txs"], row["zero_value_spends"]):
            raise SystemExit("parts and undivided trace differ at block %d" % b)
        for k in ("run_p50", "run_p90", "run_p99", "run_max"):
            row[k] = f[k]
    rows.append(row)
check("runs of the 16 parts add up to the undivided trace at its %d checkpoints" % shared, shared == len(full))

zero = {int(r["block"]): int(r["zero_value_spends_to_block"]) for r in data("zero_value_spends.csv")}
check("spends of zero-value outputs equal the inputs with no recorded output (%d checkpoints)" % len(zero),
      all(parts[0][b]["inputs_without_output"] == n for b, n in zero.items()))

by_block = {r["block"]: r for r in rows}
native = [{k: int(v) for k, v in r.items()} for r in data("fragmentation_own_node.csv")]
pairs = [(n, by_block[n["block"]]) for n in native if n["block"] in by_block]
keys = (("unspent_outputs", "live_out"), ("runs", "runs"), ("coinbase_outputs", "coinbase_outputs"),
        ("transactions", "txs"), ("inputs_without_output", "zero_value_spends"), ("repeated_id_outputs", "dup"))
check("second program on raw blocks agrees at %d shared checkpoints, the last at block %d"
      % (len(pairs), max(n["block"] for n, _ in pairs)), all(n[a] == m[c] for n, m in pairs for a, c in keys))

i = data("issuance_396249.csv")[0]
short, lost = int(i["shortfall_satoshis"]), int(i["overwritten_coinbase_satoshis"])
check("height %s: unspent value plus shortfall equals the scheduled issuance" % i["height"],
      scheduled_subsidy(int(i["height"])) == int(i["unspent_satoshis"]) + short)
print("      shortfall %.2f BTC, of which %.2f BTC overwritten coinbase outputs" % (short / 1e8, lost / 1e8))

q = [r for r in rows if r["block"] in full]
check("median 1 run per output and 90th percentile at most 2 at every checkpoint to %d" % q[-1]["block"],
      all(r["run_p50"] == 1 and r["run_p90"] <= 2 for r in q))
print("      largest number of runs in one output at block %d: %d" % (q[-1]["block"], q[-1]["run_max"]))

save_csv("fifo_series.csv", rows)
a, b = by_block[779999], by_block[849999]
print("runs per output: %.2f at 9,999; %.2f at %s" % (by_block[9999]["mean_runs"], rows[-1]["mean_runs"], blocks[-1]))
print("largest recorded value %.2f at block %d" % max((r["mean_runs"], r["block"]) for r in rows))
print("779,999 to 849,999: runs per output %.2f to %.2f, unspent outputs x%.2f, runs x%.2f"
      % (a["mean_runs"], b["mean_runs"], b["live_out"] / a["live_out"], b["runs"] / a["runs"]))
print("runs at block %d: %d" % (blocks[-1], rows[-1]["runs"]))
print("inputs with no recorded output to %s: %d" % (blocks[-1], rows[-1]["zero_value_spends"]))
print("outputs replaced by a repeated identifier: %d" % rows[-1]["dup"])
