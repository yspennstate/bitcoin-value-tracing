# Results

All data here are synthetic. The statements are about the models of
[README.md](README.md) and say nothing about real Bitcoin or about any real
address, owner or transaction.

Each statement is marked **Proved**, with the section of [THEORY.md](THEORY.md)
that contains the argument, **Observed**, meaning seen in simulation at the sizes
and times stated, or **Conjectured**. The quoted numbers are printed by
`tools/checks.py` from the tables in `results/`. Values after "±" are one
standard error over replicas; the error bars in the figures are two.

## Replicas

| table | what varies | replicas per row |
|---|---|---|
| decay.csv | N, k, a; proportional only | 100,000 (N = 10), 40,000 (N = 100), 2,000 (N = 1,000) |
| decaycheck.csv | second set for N = 1,000, new seeds | 20,000 |
| rules.csv | N = 100 to 1,000,000 | 1,000, 200, 40, 12, 3 |
| theta.csv | share marked at the start | 4 (40 for one marked coin) |
| equal.csv | equal values | 20 |
| fifoc.csv | k and a, N = 100,000, to tau = 300 | 3 |
| fifolong.csv | k and a, N = 10,000, to tau = 3,000 | 4 |
| pool.csv | pooled service | 4 |
| rot.csv | rotated FIFO | 4 |
| acct.csv | account model, N = 1,000 to 1,000,000 | 100, 20, 4, 2 |
| acctone.csv | one marked account | 100 |
| source.csv, sourcefine.csv | source model | 4,000 to 40,000 |

With three or four replicas a standard error is itself only a rough estimate, and
a 95 per cent interval is about three to four standard errors on each side.

## Exact decay of the proportional rule

![Decay of D under the proportional rule](figures/decay.png)

- **Proved (section 5).** E[D_t] = D_0 lambda^t at every finite N, where D is the
  spread of the marked fractions over coins.
- **Observed.** Down to D/D_0 = 0.001 the seven settings of `decay.csv` (N = 10,
  100 and 1,000, including equal shares) and the second set of 20,000 replicas
  agree with the formula. The largest deviation is 2.5 standard errors. For
  N = 1,000 with 2,000 replicas the ratio to the formula reaches 1.18, while the
  second set stays between 0.956 and 1.040, within 1.2 standard errors.
- **Proved (section 5).** D_t / lambda^t is a nonnegative martingale. The formula
  is a statement about the mean, not about a typical run.
- **Observed.** At late times the mean over a few replicas often falls well below
  the formula: 0.91 ± 0.02 of it for N = 100,000 at tau = 130 (12 replicas), 0.45
  for one marked coin among 100,000 at tau = 100 (40 replicas), and 0.17 for
  equal values with k = 5 and N = 10,000 at tau = 60 (20 replicas). This is what one expects if
  the mean is carried by rare runs, but that explanation has not been tested by
  itself. Below about D/D_0 = 10^-30 double precision no longer resolves the
  marked fractions, and the simulated D has no meaning.

## The rules side by side

theta = 0.1, k = 2, a = 1 unless stated.

![Rules side by side](figures/rules.png)

- **Proved (section 1).** Under the proportional rule every convex measure of the
  spread of marked fractions, weighted by value, can only go down.
- **Observed.** For N of at least 10,000 the energy under the proportional rule is
  within 3 per cent of exp(-tau/3), the large-N rate of D, up to tau = 30. At
  N = 100 it is 28 per cent lower at tau = 30. The exact formula is for D; its
  agreement with the energy E is an observation.
- **Observed.** The FIFO energy depends little on N from N = 1,000 on: at
  tau = 10 it is 0.290, 0.292, 0.292 and 0.293 for N = 1,000 to 1,000,000.
- **Observed.** At tau = 200 and N = 100,000, tau E is 3.89 ± 0.01 under FIFO and
  4.13 ± 0.01 under largest-first.
- **Observed.** Marked-to-largest stops mixing. At tau = 200, E is 0.53, and 57
  per cent of the marked value sits in coins that are at least half marked,
  against 0.15 per cent under FIFO. The level of E depends on the share marked at
  the start: at tau = 100 it is 0.21 for one marked coin, 0.33 for theta = 0.01
  and 0.65 for theta = 0.5. FIFO stays between 0.037 and 0.043 over the same
  range.
- **Proved in the limit (section 7).** The share of coins marked by poison tends
  to the solution of y' = (1 - y) - (1 - y)^k.
  **Observed.** At N = 100,000 the simulation differs from that solution by less
  than 0.001 at tau = 1, 2, 5 and 10, and 99.96 per cent of coins are marked at
  tau = 10.
- **Observed.** From one marked coin among 100,000, at tau = 25 the proportional
  rule has put at least one unit of marked value in 99.97 per cent of the coins
  and poison in 99.999 per cent. At tau = 100, FIFO has reached 0.053 per cent.

## Equal values

- **Proved (section 6).** When all coins have the same value, are split equally
  and start wholly marked or wholly unmarked, FIFO, largest-first and
  marked-to-largest never mix: every output is a whole input coin, or is filled
  completely, so E = 1 for ever.
- **Observed.** E equals 1 to fifteen digits in all these runs (N = 10,000, k = 2
  and 5).

## FIFO and the constant 2k/(k-1)

- **Conjectured (section 6).** tau E tends to 2k/(k-1) for every finite a > 0, as
  N and then tau go to infinity.
- **Observed.** tau E in runs with theta = 0.5, in the figure and table below.

![tau times energy under FIFO](figures/fifo_constant.png)

| k | limit | a | N = 100,000, tau = 300 | N = 10,000, tau = 3,000 |
|---|---|---|---|---|
| 2 | 4.000 | 0.3 | 4.599 ± 0.008 | 4.220 ± 0.018 |
| 2 | 4.000 | 1 | 3.898 ± 0.011 | 3.990 ± 0.027 |
| 2 | 4.000 | 3 | 3.954 ± 0.008 | not run |
| 3 | 3.000 | 0.3 | 3.117 ± 0.010 | 3.013 ± 0.020 |
| 3 | 3.000 | 1 | 2.931 ± 0.002 | 2.981 ± 0.025 |
| 3 | 3.000 | 3 | 2.968 ± 0.002 | not run |
| 5 | 2.500 | 0.3 | 2.432 ± 0.004 | 2.454 ± 0.026 |
| 5 | 2.500 | 1 | 2.463 ± 0.004 | 2.502 ± 0.009 |
| 5 | 2.500 | 3 | 2.480 ± 0.004 | not run |
| 10 | 2.222 | 0.3 | 2.119 ± 0.004 | 2.153 ± 0.010 |
| 10 | 2.222 | 1 | 2.191 ± 0.005 | 2.197 ± 0.018 |
| 10 | 2.222 | 3 | 2.209 ± 0.002 | not run |

For a = 1 the long runs agree with the conjectured constant within their
uncertainty. For a = 0.3 the case is open. With k = 2 the value is still falling
at tau = 3,000. With k = 10 it moves between 2.08 and 2.19 in the long runs from
tau = 100 to 3,000, by more than the standard errors, and remains below 2.222. The long runs
have N = 10,000, so tau/N reaches 0.3 and finite size may matter.

## A pooled service

100,000 user coins and P = 2 to 10,000 pool coins, the pool taking part in 10 or
50 per cent of the transactions. The user's output stands in the same place in the
list as the user's input, so under FIFO it takes as many of the units the user
brought as the two values allow. All statements about the runs below are
**observed**.

![Pooled service](figures/pool.png)

- At tau = 100 the FIFO energy is between 0.038 and 0.039 in all ten settings.
- The pool holds about P/(100,000 + P) of the marked value: 0.091 for P = 10,000
  and 0.010 for P = 1,000.
- The proportional rule is slower when half of the transactions go through the
  pool: at tau = 10 its energy is 0.045 to 0.055, against 0.036 to 0.039 at 10
  per cent.

The pool consists of coins of ordinary size. A service with a large standing
reserve is a different model and was not simulated.

## Account model

theta = 0.1, 30 transfers per account before marking. All statements in this
section are **observed**, and energies are at 50 transfers per account.

![Account model](figures/accounts.png)

![Account model, dependence on N](figures/accounts_size.png)

FIFO energy with b = 1:

| s | N = 1,000 | N = 10,000 | N = 100,000 | N = 1,000,000 |
|---|---|---|---|---|
| 0 | 0.045 | 0.045 | 0.045 | not run |
| 0.8 | 0.049 | 0.050 | 0.051 | 0.051 |
| 1.2 | 0.096 | 0.159 | 0.252 | not run |

- For s = 0 and s = 0.8 the FIFO energy changes little with N. For s = 1.2 it grows
  with N, so no value for a large system can be read from these runs.
- At N = 100,000 and b = 1 the proportional energy is 6 x 10^-8 for s = 0,
  3 x 10^-4 for s = 0.8 and 0.22 for s = 1.2.
- With payments that are usually small (b = 4), s = 0.8 and N = 100,000, LIFO is
  clearly the slowest: 0.145, against 0.051 for FIFO, 0.036 for largest-first and
  0.007 for proportional.
- The proportional rule does not always have the lowest energy. With b = 4,
  s = 1.2 and N = 100,000 it gives 0.400, against 0.385 for FIFO and 0.383 for
  largest-first.
- With a single marked account among 10,000, FIFO, LIFO and largest-first have
  reached under 2 per cent of the accounts after 200 transfers per account, the
  proportional rule 99 per cent.

## One account receiving clean money

The account starts with marked money, then receives only unmarked deposits and
makes payments.

![Source model](figures/source.png)

- **Proved (section 3).** For every rule that only moves marked value out, the
  marked value left lies between what FIFO leaves and what LIFO leaves, on every
  path. **Observed:** no checked time of any path broke a bound or either of the
  two identities for FIFO and LIFO.
- **Proved (section 4).** FIFO releases everything in finite time. **Observed:**
  for b = 1 and T = 1 no run has marked value left at step 50. The growth of the
  release time like 2b log T was not tested.
- **Proved (section 4).** Under the proportional rule (1/t) log R_t tends to
  -1/(2b). **Observed:** -0.9995, -0.5000 and -0.3333 for b = 0.5, 1 and 1.5 at
  10,000 steps.
- **Proved (section 4).** The mean of R_t/T is ((2b+1)/(2b+2))^t, a slower rate.
  **Observed:** the simulated mean agrees within 1.5 standard errors at t = 1, 5,
  10, 20 and 30. At t = 50 it is far lower for b = 0.5 and b = 1, as one expects
  when the mean is carried by rare paths.
- **Proved (section 4).** Under LIFO, t^(2/b) R_t has an explicit limit law.
  **Observed:** for b = 1 and t = 100,000 the mean is 51.0 ± 1.7 against the limit
  16 pi = 50.27. Other sets give 49.3 ± 0.8 (b = 1, t = 10,000), 13.38 ± 0.13
  against 13.51 (b = 1.5, t = 10,000) and 7,682 ± 280 against 8,294 (b = 0.5,
  t = 1,000). The last is still rising with t, while its tail probabilities at
  x = 1, 4, 16, 64, 256 and 1,024 are already within 0.004 of the limit law.
- For b = 0.5 the amount left under LIFO soon falls below the integer unit of
  `source.csv`, so only `sourcefine.csv`, which uses a much finer unit and stops
  at t = 1,000, is used for the limit law.

## Proportional as an average of FIFO

- **Proved (section 2).** The mean of FIFO with independent random rotations is
  the proportional rule.
- **Observed.** The root mean square difference between
  the average of M rotated runs and the proportional rule, divided by the mean
  coin, falls from 0.054 at M = 10 to 0.00015 at M = 1,000,000 (N = 50), close to
  M^(-1/2). FIFO without rotation stays at 0.26 ± 0.07 (N = 50) and 0.19
  (N = 500).

![Rotated FIFO against the proportional rule](figures/rotation.png)

## Not settled

The following would need further simulation and were not run.

- Many replicas at late times under the proportional rule (for example
  N = 1,000, at least 100,000 replicas, recording the median and the mean of
  log D), to test the explanation of the low late-time means.
- FIFO with a = 0.3 and k = 2 and 10 at larger tau and N.
- The account model with s = 1.2 at larger N.
- The source model over a wide range of T, for the release time 2b log T.
