"""Add block heights to query lines: each run's source becomes [height, coinbase output index] in "runs_at", or null
where the source map does not reach.

  python3 store2.py query DIR FILE | python3 srcblock.py SRCMAP

SRCMAP is the file srcmap.py writes."""
import bisect, json, sys
from array import array

if len(sys.argv) != 2:
    sys.exit(__doc__)
st = array("Q"); st.frombytes(open(sys.argv[1], "rb").read())   # st[h] = coinbase outputs before block h
S = list(st[:-1]); N = [st[h + 1] - st[h] for h in range(len(st) - 1)]


def at(src):
    i = bisect.bisect_right(S, src) - 1
    if i < 0 or src >= S[i] + N[i]:
        return None
    return [i, src - S[i]]


for line in sys.stdin:
    q = json.loads(line)
    if q.get("live"):
        q["runs_at"] = [at(s) for s, _ in q["runs"]]
    print(json.dumps(q))
