# How marked value spreads through synthetic transaction graphs

This is a simulation study of bookkeeping rules that follow "marked" (tainted)
value through a graph of transactions: first-in-first-out, last-in-first-out,
proportional, largest-first, marked-to-largest and poison. All graphs are
synthetic. No chain data is read, and nothing here identifies or describes any
real address, owner or transaction. The numbers are properties of the models and
are not claims about real Bitcoin.

- [THEORY.md](THEORY.md): definitions of the rules, the statements that are
  proved and the one conjecture.
- [RESULTS.md](RESULTS.md): the simulation results, with replica counts and
  standard errors, each statement marked as proved, observed or conjectured.

## Models

**Mixing model (unspent outputs).** N coins. Each step chooses k coins uniformly,
pools them and splits the total into k new coins with Dirichlet(a, ..., a)
shares; "equal shares" (a = 0 in the code, the limit a to infinity) gives every
coin the same value. A share theta of the coins is marked at the start. Time is
counted in generations tau, one generation being N/k transactions. A variant adds
a pool of P coins that takes part in a fraction pi of the transactions, one user
coin with k-1 pool coins, listed in random order; the user's output stands in the
same place in the list as the user's input, and a generation is (N + P)/k
transactions. LIFO is not run separately: without the pool it has the law of
FIFO.

**Account model.** N accounts with equal starting balances. Sender and receiver
are drawn with probability proportional to rank^(-s); the sender pays a fraction
beta of its balance, with 1 - beta = U^(1/b) and U uniform, so that b = 1 is a
uniform fraction and payments are usually small for b = 4. The graph runs for 30
transfers per account before a share theta of the accounts is marked. Time is
counted in transfers per account.

**Source model.** One account holding marked money, which afterwards receives only
unmarked deposits and makes payments.

## Measured quantities

For a rule that gives coin i of value v_i the marked value t_i, with total value V
and marked share theta:

- energy E = sum (t_i - theta v_i)^2 / v_i / (V theta (1 - theta));
- D = n sum (p_i - theta)^2 - (sum (p_i - theta))^2 for the marked fractions p_i
  of n coins;
- holders, holders1pct: share of coins with any marked unit, or a marked fraction
  of at least 1 per cent;
- share_half, share_pure: share of the marked value sitting in coins that are at
  least half marked, or at least 99.9 per cent marked;
- eff_holders: (sum t)^2 / sum t^2, divided by N.

## Main results

- In the mixing model the expected spread of marked fractions under the
  proportional rule has an exact formula at every size (proved), and the
  simulations agree with it down to a thousandth of the starting value (observed).
- The choice of rule changes the picture qualitatively (observed). After the same
  transactions the proportional rule has spread the marked value evenly, FIFO and
  largest-first still hold it unevenly, with energy falling like 1/tau, and
  marked-to-largest has stopped mixing.
- Under FIFO the energy times tau appears to approach 2k/(k-1) (conjectured; open
  for very uneven splits, a = 0.3).
- For an account that receives only clean money, FIFO and LIFO leave the smallest
  and largest marked amounts that any conserving rule can leave (proved). In a
  random model of deposits and payments LIFO releases only polynomially, with an
  explicit limit law (proved; matched in simulation).

![Energy and coverage under the rules](figures/rules.png)

## Limits

These are models chosen to be simple enough to analyse. Real transaction graphs
have fees, change outputs, very uneven values, repeated counterparties and
services with large reserves, and none of that is represented. No conclusion about
any real tracing case follows from the numbers here.

## References

- D. Aldous and D. Lanoue, A lecture on the averaging process, *Probability
  Surveys* 9 (2012) 90-102.
- S. Chatterjee, P. Diaconis, A. Sly and L. Zhang, A phase transition for
  repeated averages, *Annals of Probability* 50 (2022) 1-17.
- M. Moser, R. Bohme and D. Breuker, Towards risk scoring of Bitcoin
  transactions, in *Financial Cryptography and Data Security Workshops*, LNCS
  8438 (2014) 16-32.
- R. Anderson, I. Shumailov and M. Ahmed, Making Bitcoin legal, in *Security
  Protocols XXVI*, LNCS 11286 (2018) 243-253.
- T. Tironsakkul, M. Maarek, A. Eross and M. Just, Probing the mystery of
  cryptocurrency theft: an investigation into methods for taint analysis,
  arXiv:1906.05754 (2019).

## Reproducing

A C++17 compiler with 128-bit integers (GCC or Clang) and Python 3 (matplotlib
for the figures).

    c++ -O3 -std=c++17 -o flowsim src/flowsim.cpp
    python3 tests/test_flowsim.py ./flowsim
    python3 tools/jobs.py        # all runs of tools/plan.py, resumable
    python3 tools/merge.py       # pooled tables in results/
    python3 tools/figures.py     # figures/, PDF and PNG
    python3 tools/checks.py      # the numbers quoted in RESULTS.md

The test compares the simulator with an independent unit-by-unit implementation
of the rules on small random graphs, and checks conservation and the identities
of the source model. Rotated FIFO, whose offsets are random, is checked for
conservation only. Seeds are fixed in tools/plan.py and every run is recorded in
results/runs.jsonl.

tools/jobs.py runs on Linux only. It uses WORKERS processes (6 by default), starts
a job only while more than 30 GB of memory is available, and stops launching if a
file named STOP appears in the working folder.

## Open

- A proof of the FIFO constant 2k/(k-1) (section 6 of THEORY.md). For very uneven
  splits, a = 0.3, the runs do not settle whether it holds.
- Whether rare runs explain the low late-time means under the proportional rule.
- Whether the FIFO energy of the account model with s = 1.2 has a limit as N
  grows.
- The release time 2b log T of the source model is proved but was not tested in
  simulation.
- LIFO, and other ways of ordering the outputs, in the model with a pool.
- Fees, change outputs, very uneven values and services with large reserves are
  outside these models.
