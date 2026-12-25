"""XRP Ledger windows from the SonarX tables of AWS Public Blockchain Data.

The transfers table has one row per movement of value: XRP or an issued token,
from one account to another.  Two assets are followed, XRP itself and RLUSD (the
largest dollar token on the ledger).  A conversion through the order books shows
up inside one transaction as a sender giving one asset and receiving another,
which is how swaps are recognised on the other chains too.  Offer matches that
move value between third parties are kept as the rows report them.
"""
import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from realflow import data

RLUSD = "524C555344000000000000000000000000000000"
RLUSD_ISSUER = "rMxCKbEDwqr76QuheSUMdEGf4B9xJ8m5De"
ZERO = "no account"
CHAIN = dict(assets=("XRP", "RLUSD"), seeded=("XRP", "RLUSD"), wrapped=(), threshold={"XRP": 1e4, "RLUSD": 1e5})
COLUMNS = ["LEDGER_INDEX", "TRANSACTION_INDEX", "TRANSFER_INDEX", "TIMESTAMP", "TRANSACTION_HASH",
           "TRANSFER_TYPE", "FROM_ADDRESS", "TO_ADDRESS", "TOKEN_ADDRESS", "SYMBOL", "VALUE"]


def legs_of_day(s3, day):
    """Followed movements of one day."""
    def keep(t):
        dollar = pc.and_kleene(pc.equal(t["SYMBOL"], RLUSD), pc.equal(t["TOKEN_ADDRESS"], RLUSD_ISSUER))
        return pc.fill_null(pc.or_kleene(pc.equal(t["SYMBOL"], "XRP"), dollar), False)

    t = data.read(s3, "v1.1/sonarx/xrp/transfers", day, COLUMNS, keep, evm=False)
    ok = pc.and_(pc.is_valid(t["FROM_ADDRESS"]), pc.is_valid(t["TO_ADDRESS"]))
    return t.filter(ok)


def in_order(t):
    """Ledger order: ledger, transaction, movement."""
    order = np.lexsort((data.as_float(t["TRANSFER_INDEX"]), data.as_float(t["TRANSACTION_INDEX"]),
                        data.as_float(t["LEDGER_INDEX"])))
    return t.take(pa.array(order))


def seconds(column):
    """Ledger close times as Unix seconds, whatever the parquet type."""
    if pa.types.is_timestamp(column.type):
        unit = {"s": 1, "ms": 1000, "us": 10 ** 6, "ns": 10 ** 9}[column.type.unit]
        return column.cast(pa.int64()).to_numpy() // unit
    t = data.as_float(column).astype(np.int64)
    # the ledger's own epoch starts on 2000-01-01
    return t + 946684800 if t[0] < 10 ** 9 else t


def window(chain, first, count, log=print):
    """Same result as data.window."""
    s3 = data.filesystem()
    parts = []
    for day in data.days(first, count):
        t = legs_of_day(s3, day)
        t = in_order(data.unique(t, "xrp " + day))
        parts.append(t)
        log("xrp %s: %d movements" % (day, len(t)))
    return assemble(parts)


def assemble(parts):
    """Number accounts and transactions of day tables."""
    t = pa.concat_tables(parts).combine_chunks()
    first_count = len(parts[0])
    ids, n_accounts, _ = data.number_accounts([t["FROM_ADDRESS"].combine_chunks(),
                                                t["TO_ADDRESS"].combine_chunks(), pa.array([ZERO])])
    n = len(t)
    src, dst, zero = ids[:n], ids[n:2 * n], int(ids[-1])
    hashes = t["TRANSACTION_HASH"].combine_chunks()
    codes = hashes.dictionary_encode().indices.to_numpy(zero_copy_only=False).astype(np.int64)
    _, first_row, tx = np.unique(codes, return_index=True, return_inverse=True)
    # transactions numbered in the order they appear
    rank = np.empty(len(first_row), dtype=np.int64)
    rank[np.argsort(first_row, kind="stable")] = np.arange(len(first_row))
    tx = rank[tx]
    start = np.sort(first_row)
    time = seconds(t["TIMESTAMP"].combine_chunks())
    asset = pc.equal(t["SYMBOL"], "XRP").to_numpy(zero_copy_only=False)
    return dict(src=src, dst=dst, sender=src[start], tx=tx, asset=np.where(asset, 0, 1),
                amount=data.as_float(t["VALUE"]), time=time[start], n_accounts=n_accounts, zero=zero,
                first_day_tx=int((start < first_count).sum()), hashes=hashes.take(pa.array(start)))
