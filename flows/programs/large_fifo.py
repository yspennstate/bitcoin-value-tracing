"""First-in-first-out transfer from large inputs to large outputs within one transaction (Section 4).

A transaction lines up its inputs in order; the outputs take the value from the front of that line and the fee is the
end. tx_xfer returns how much of the value of the large inputs lands in large outputs. When the value of some small
input is not known, the result is a lower and an upper bound over every possible value below the threshold.
"""


def _ov(s, v, outs):
    e = s + v
    return sum(max(0, min(e, p + w) - max(s, p)) for p, w in outs)


def tx_xfer(nin, ins, outs, big, other=None):
    """nin inputs; ins = [(input index, value)] for the large ones, in order; outs = [(pos, value)] of the large
    outputs; other = {input index: value} for the small inputs whose values are known (xfer rows from 541,250 carry
    them). Returns (lo, hi, exact): lo == hi when every input's value is known."""
    vals = dict(ins)
    other = other or {}
    lo = hi = 0
    known_before = unk_before = 0
    for j in range(nin):
        if j in other:
            known_before += other[j]
        elif j in vals:
            v = vals[j]
            smin = known_before
            smax = known_before + unk_before * (big - 1)
            if smin == smax:
                o = _ov(smin, v, outs)
                lo += o; hi += o
            else:
                cand = {smin, smax}
                for p, w in outs:
                    for c in (p, p + w, p - v, p + w - v):
                        if smin < c < smax:
                            cand.add(c)
                os_ = [_ov(c, v, outs) for c in cand]
                lo += min(os_); hi += max(os_)
            known_before += v
        else:
            unk_before += 1
    cap = min(sum(v for _, v in ins), sum(w for _, w in outs))
    return lo, min(hi, cap), len(ins) + len(other) == nin
