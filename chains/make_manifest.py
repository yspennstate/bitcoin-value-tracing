"""Record which public files a study read.

    python make_manifest.py --first 2026-12-01 --days 7 --chains bitcoin ethereum

For every file of every table: key, size, the store's ETag and the number of
rows (from the file's own footer).  Also the sha256 of every file under
results/.  Writes manifests/sources_<first>_<days>.json.
"""
import argparse
import hashlib
import json
import pathlib
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor

import pyarrow.parquet as pq

from realflow import data

BUCKET = "https://aws-public-blockchain.s3.us-east-2.amazonaws.com/"
NS = "{http://s3.amazonaws.com/doc/2006-03-01/}"
TABLES = {
    "bitcoin": ("v1.0/btc/transactions",),
    "ethereum": ("v1.0/eth/transactions", "v1.0/eth/traces", "v1.0/eth/token_transfers"),
    "bnb": ("v1.1/bnb/transactions",),
    "arbitrum": ("v1.1/sonarx/arbitrum/transfers", "v1.1/sonarx/arbitrum/transactions"),
    "base": ("v1.1/sonarx/base/transfers", "v1.1/sonarx/base/transactions"),
    "xrp": ("v1.1/sonarx/xrp/transfers",),
    "ton": ("v1.1/ton/messages", "v1.1/ton/jetton_events"),
    "aptos": ("v1.1/sonarx/aptos/transfers",),
    "provenance": ("v1.1/sonarx/provenance/transfers",),
    "cross": ("v1.0/eth/logs", "v1.1/sonarx/arbitrum/logs", "v1.1/sonarx/base/logs",
              "v1.1/sonarx/xrp/transactions"),
}


def listing(prefix):
    """Every object under a prefix, by anonymous ListObjectsV2."""
    token = None
    while True:
        query = {"list-type": "2", "prefix": prefix}
        if token:
            query["continuation-token"] = token
        request = urllib.request.Request(BUCKET + "?" + urllib.parse.urlencode(query),
                                         headers={"User-Agent": "ledger-study/1.0"})
        with urllib.request.urlopen(request, timeout=60) as reply:
            root = ET.fromstring(reply.read())
        for item in root.findall(NS + "Contents"):
            yield {"key": item.find(NS + "Key").text, "bytes": int(item.find(NS + "Size").text),
                   "etag": item.find(NS + "ETag").text.strip('"')}
        more = root.find(NS + "NextContinuationToken")
        if more is None:
            return
        token = more.text


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--first", required=True)
    ap.add_argument("--days", type=int, required=True)
    ap.add_argument("--chains", nargs="+", choices=sorted(TABLES), required=True)
    args = ap.parse_args()
    s3 = data.filesystem()

    def rows(item):
        item["rows"] = pq.ParquetFile(s3.open_input_file("aws-public-blockchain/" + item["key"])).metadata.num_rows
        return item

    out = {"bucket": "s3://aws-public-blockchain (us-east-2, anonymous)", "first_day": args.first, "days": args.days,
           "tables": []}
    with ThreadPoolExecutor(8) as pool:
        for chain in args.chains:
            for table in TABLES[chain]:
                for day in data.days(args.first, args.days):
                    files = list(pool.map(rows, listing("%s/date=%s/" % (table, day))))
                    out["tables"].append({"chain": chain, "table": table, "day": day,
                                          "rows": sum(f["rows"] for f in files),
                                          "bytes": sum(f["bytes"] for f in files), "files": files})
                    print(chain, table, day, len(files), "files", out["tables"][-1]["rows"], "rows", flush=True)
    results = pathlib.Path("results")
    out["results_sha256"] = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                             for p in sorted(results.glob("*")) if p.is_file()}
    path = pathlib.Path("manifests")
    path.mkdir(exist_ok=True)
    name = path / ("sources_%s_%dd_%s.json" % (args.first, args.days, "-".join(args.chains)))
    name.write_text(json.dumps(out, separators=(",", ":")))
    print("wrote", name)


if __name__ == "__main__":
    main()
