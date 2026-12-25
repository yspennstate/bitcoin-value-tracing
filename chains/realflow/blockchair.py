"""Litecoin, Dogecoin, Bitcoin Cash, Dash and Zcash from the daily dumps that
Blockchair publishes at https://gz.blockchair.com/ .

    python -m realflow.blockchair litecoin --first 2026-12-01 --days 7 --out scratch/blockchair

The download page states no licence, so the files are not copied into this
repository: only counts and totals computed from them are.  Free downloads are
slow and are fetched one at a time.

For each day there is a table of the outputs made that day and a table of the
outputs spent that day, the second naming the spending transaction.  Together
they give the same graph of outputs that realflow.utxo builds for Bitcoin.  On
Zcash only the transparent part of the ledger is visible: value that moves into
the shielded pool looks like a fee, and value that comes out of it looks like a
new output with no inputs.
"""
import argparse
import datetime
import hashlib
import json
import pathlib
import time
import urllib.error
import urllib.request

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.csv as csv

from realflow import data, utxo

BASE = "https://gz.blockchair.com/"
AGENT = "ledger-study/1.0"
CHAINS = {"litecoin": "LTC", "dogecoin": "DOGE", "bitcoin-cash": "BCH", "dash": "DASH", "zcash": "ZEC"}
TABLES = ("outputs", "inputs")


def name(chain, table, day):
    return "blockchair_%s_%s_%s.tsv.gz" % (chain, table, day.replace("-", ""))


def download(url, path, tries=6, log=print):
    """Fetch url into path, continuing a partial file.  Returns its sha256."""
    part = path.with_name(path.name + ".part")
    for attempt in range(tries):
        if path.exists():
            break
        have = part.stat().st_size if part.exists() else 0
        headers = {"User-Agent": AGENT}
        if have:
            headers["Range"] = "bytes=%d-" % have
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=120) as r:
                if have and r.status != 206:
                    have = 0
                length = r.headers.get("Content-Length")
                with part.open("ab" if have else "wb") as f:
                    while True:
                        block = r.read(1 << 16)
                        if not block:
                            break
                        f.write(block)
            if length is not None and part.stat().st_size != have + int(length):
                raise IOError("got %d of %d bytes" % (part.stat().st_size, have + int(length)))
            part.rename(path)
        except (urllib.error.URLError, TimeoutError, ConnectionError, IOError) as e:
            log("retry", url.rsplit("/", 1)[-1], type(e).__name__, str(e)[:120], flush=True)
            time.sleep(30 * (attempt + 1))
    if not path.exists():
        raise IOError("could not fetch " + url)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def fetch(chain, first, count, out, log=print):
    out = pathlib.Path(out)
    out.mkdir(parents=True, exist_ok=True)
    files = []
    for day in data.days(first, count):
        for table in TABLES:
            url = "%s%s/%s/%s" % (BASE, chain, table, name(chain, table, day))
            path = out / name(chain, table, day)
            sha = download(url, path, log=log)
            files.append({"url": url, "bytes": path.stat().st_size, "sha256": sha})
            log("have", path.name, path.stat().st_size, flush=True)
    manifest = {"chain": chain, "first_day": first, "days": count, "files": files,
                "fetched": datetime.date.today().isoformat()}
    (out / ("%s_%s_%dd.manifest.json" % (chain, first, count))).write_text(json.dumps(manifest, indent=1))


def read(path, columns):
    types = {c: pa.int64() for c in ("block_id", "index", "value", "spending_block_id", "spending_index")}
    types.update({c: pa.string() for c in ("transaction_hash", "spending_transaction_hash", "recipient", "time")})
    return csv.read_csv(path, parse_options=csv.ParseOptions(delimiter="\t", quote_char=False),
                        convert_options=csv.ConvertOptions(include_columns=columns,
                                                           column_types={c: types[c] for c in columns}))


def chain_order(block, parent, child):
    """A permutation that keeps blocks in order and, inside a block, puts every
    transaction after the ones whose outputs it spends.  parent and child list
    those pairs by transaction number."""
    depth = np.zeros(len(block), dtype=np.int64)
    same = block[parent] == block[child]
    parent, child = parent[same], child[same]
    while len(parent):
        new = depth.copy()
        np.maximum.at(new, child, depth[parent] + 1)
        if (new == depth).all():
            break
        depth = new
    return np.lexsort((depth, block))


def build(made, spent, log=print):
    """Graph from the outputs made and the outputs spent in the window."""
    text = pa.string()
    made_hash = made["transaction_hash"].combine_chunks()
    spender_hash = spent["spending_transaction_hash"].combine_chunks()
    every = pc.unique(pa.concat_arrays([made_hash, spender_hash]))
    n_tx = len(every)
    number = lambda a: pc.index_in(a, value_set=every).to_numpy().astype(np.int64)
    out_tx, in_tx = number(made_hash), number(spender_hash)
    block = np.zeros(n_tx, dtype=np.int64)
    block[out_tx] = made["block_id"].to_numpy()
    block[in_tx] = spent["spending_block_id"].to_numpy()
    stamp = np.zeros(n_tx, dtype=np.int64)
    when = pc.strptime(made["time"], format="%Y-%m-%d %H:%M:%S", unit="s").cast(pa.int64()).to_numpy()
    stamp[out_tx] = when
    # a spending transaction with no transparent output takes the time of its block
    by_block = np.zeros(int(block.max() - block.min()) + 1, dtype=np.int64)
    by_block[made["block_id"].to_numpy() - block.min()] = when
    stamp = np.where(stamp > 0, stamp, by_block[block - block.min()])

    previous = pc.index_in(spent["transaction_hash"].combine_chunks(), value_set=every)
    previous = np.nan_to_num(previous.to_numpy(zero_copy_only=False), nan=-1).astype(np.int64)
    inside = previous >= 0
    order = chain_order(block, previous[inside], in_tx[inside])
    rank = np.empty(n_tx, dtype=np.int64)
    rank[order] = np.arange(n_tx)

    out_tx, in_tx = rank[out_tx], rank[in_tx]
    out_index = made["index"].to_numpy()
    o = np.lexsort((out_index, out_tx))
    n_out = np.bincount(out_tx, minlength=n_tx)
    out_start = np.r_[0, np.cumsum(n_out)]
    if (out_index[o] != np.arange(len(o)) - out_start[out_tx[o]]).any():
        raise ValueError("an output is missing or listed twice")
    i = np.lexsort((spent["spending_index"].to_numpy(), in_tx))
    n_in = np.bincount(in_tx, minlength=n_tx)
    address = pa.concat_arrays([made["recipient"].combine_chunks().take(pa.array(o)),
                                spent["recipient"].combine_chunks().take(pa.array(i))]).cast(text)
    ids, n_addresses, _ = data.number_accounts([address])
    n_o = len(o)
    previous = np.where(inside, rank[np.maximum(previous, 0)], -1)[i]
    # outputs of a transaction made before the window have no number here
    made_inside = (previous >= 0) & (n_out[np.maximum(previous, 0)] > 0)
    src = np.where(made_inside, out_start[np.maximum(previous, 0)] + spent["index"].to_numpy()[i], -1)
    graph = utxo.Graph(stamp[order], n_out, made["value"].to_numpy()[o], ids[:n_o], n_in, src,
                       spent["value"].to_numpy()[i], ids[n_o:])
    if (graph.out_value[src[src >= 0]] != graph.in_value[src >= 0]).any():
        raise ValueError("a spent output does not have the value it was made with")
    return graph, n_addresses, stamp[order]


def short(column, numbers):
    """Replace transaction hashes by short numbers, the same number for the same
    hash in every file.  A day can hold millions of outputs, and the hashes are
    only used as names."""
    column = column.combine_chunks()
    seen = pc.unique(column)
    of_seen = np.array([numbers.setdefault(h, len(numbers)) for h in seen.to_pylist()], dtype=np.int64)
    return pa.array(of_seen[pc.index_in(column, value_set=seen).to_numpy()]).cast(pa.string())


def first_copies(t, tx, index, same, what, log=print):
    """Keep one row for each (transaction, index).  The daily files list some
    rows several times; the copies must agree in the columns named in same."""
    if not len(t):
        return t
    number = t[tx].cast(pa.int64()).to_numpy()
    position = t[index].to_numpy()
    if position.max() >= 1 << 32:
        raise ValueError("%s: index out of range" % what)
    _, first, group = np.unique((number << 32) + position, return_index=True, return_inverse=True)
    if len(first) == len(t):
        return t
    like = pa.array(first[group.ravel()])
    for column in same:
        values = t[column].combine_chunks()
        if not pc.all(pc.equal(values, values.take(like)), skip_nulls=False).as_py():
            raise ValueError("%s: rows for one (transaction, index) differ in %s" % (what, column))
    log("  %s: %d rows, %d after dropping repeats" % (what, len(t), len(first)))
    return t.take(pa.array(np.sort(first)))


def renumber(t, column, numbers):
    return t.set_column(t.schema.get_field_index(column), column, short(t[column], numbers))


def window(chain, directory, first, count, log=print):
    """Same result as utxo.window, from fetched files."""
    directory = pathlib.Path(directory)
    made, spent, numbers = [], [], {}
    for day in data.days(first, count):
        out = read(directory / name(chain, "outputs", day),
                   ["block_id", "transaction_hash", "index", "time", "value", "recipient"])
        inp = read(directory / name(chain, "inputs", day),
                   ["transaction_hash", "index", "value", "recipient", "spending_block_id",
                    "spending_transaction_hash", "spending_index"])
        log("%s %s: %d outputs made, %d spent" % (chain, day, len(out), len(inp)))
        out = renumber(out, "transaction_hash", numbers)
        inp = renumber(renumber(inp, "transaction_hash", numbers), "spending_transaction_hash", numbers)
        # a repeated row stays inside its day's file, and dropping it here keeps memory down
        made.append(first_copies(out, "transaction_hash", "index", ("value", "recipient", "block_id"),
                                 "outputs made", log))
        spent.append(first_copies(inp, "spending_transaction_hash", "spending_index",
                                  ("transaction_hash", "index", "value"), "outputs spent", log))
        del out, inp
    del numbers
    made = pa.concat_tables(made).combine_chunks()
    spent = pa.concat_tables(spent).combine_chunks()
    graph, n_addresses, stamp = build(made, spent, log)
    start = stamp[0] - stamp[0] % 86400 + 86400
    first_day_tx = int(np.searchsorted(stamp, start)) if count > 1 else len(stamp)
    return {"graph": graph, "n_addresses": n_addresses, "first_day_tx": first_day_tx}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("chain", choices=sorted(CHAINS), nargs="+")
    ap.add_argument("--first", required=True)
    ap.add_argument("--days", type=int, required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    failed = 0
    for chain in args.chain:
        try:
            fetch(chain, args.first, args.days, args.out)
        except IOError as e:
            print("FAILED", chain, e, flush=True)
            failed = 1
    raise SystemExit(failed)


if __name__ == "__main__":
    main()
