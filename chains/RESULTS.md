# Results

All numbers come from generated ledgers with known ground truth (see
[README.md](README.md)). They describe how the methods behave on this generator
and should not be read as error rates for any real chain.

## What was run

2440 ledgers in two sets.

- **Main set.** Six theft scripts with 40 calibration and 200 test ledgers each
  (240 and 1200 in all). A test ledger has about 7,400 transactions, 2,250
  accounts and 490 exchange deposit addresses. The median number of thief
  accounts per script runs from 9 to 48, and of cash-out addresses from 2 to 16.
- **One-factor sets.** 1000 more `combo` ledgers, 100 for each of ten changed
  settings.

Each method's threshold is the one with the best mean F1 on the calibration
ledgers; the tables use only the test ledgers. Precision, recall and F1 are
means over ledgers, so every theft counts once. Intervals are 95% bootstrap
intervals over ledgers. There are two targets: the thief's accounts, and the
exchange deposit addresses that received stolen value.

[results/tables.md](results/tables.md) has every method, view and script.

## Thief accounts, all scripts, 1200 ledgers

| method | precision | recall | F1 |
|---|---|---|---|
| proportional, full | 0.917 (0.910-0.923) | 0.786 (0.771-0.801) | 0.784 (0.770-0.798) |
| TTR, full | 0.864 (0.855-0.874) | 0.819 (0.805-0.833) | 0.779 (0.766-0.792) |
| local push, full | 0.923 (0.915-0.930) | 0.748 (0.733-0.763) | 0.764 (0.751-0.777) |
| LIFO, full | 0.932 (0.924-0.940) | 0.619 (0.600-0.638) | 0.655 (0.637-0.673) |
| FIFO, full | 0.943 (0.937-0.950) | 0.610 (0.591-0.630) | 0.652 (0.634-0.670) |
| marked-to-largest, full | 0.989 (0.984-0.993) | 0.497 (0.477-0.515) | 0.572 (0.554-0.591) |
| TTR, published | 0.535 (0.526-0.545) | 0.558 (0.545-0.571) | 0.509 (0.500-0.517) |
| proportional, raw | 0.867 (0.854-0.879) | 0.412 (0.405-0.420) | 0.438 (0.429-0.446) |
| FlowScope, seeded | 0.933 (0.920-0.946) | 0.283 (0.271-0.295) | 0.389 (0.376-0.402) |
| poison, full | 0.366 (0.347-0.384) | 0.658 (0.642-0.674) | 0.342 (0.327-0.356) |
| reachability, full | 0.222 (0.204-0.240) | 0.845 (0.829-0.860) | 0.185 (0.170-0.200) |
| FlowScope, whole | 0.875 (0.857-0.893) | 0.101 (0.093-0.109) | 0.157 (0.149-0.166) |

## Cash-out deposit addresses, all scripts, 1200 ledgers

Value recall is the share of the stolen value arriving at deposit addresses that
the flagged addresses account for, taking for each address no more than it
really received. Value precision is that amount over the amount the method
claims. Methods that give a score and no amount have neither.

| method | precision | recall | F1 | value recall | value precision |
|---|---|---|---|---|---|
| TTR, full | 0.917 (0.909-0.925) | 0.837 (0.822-0.851) | 0.817 (0.802-0.830) | - | - |
| proportional, full | 0.950 (0.942-0.956) | 0.808 (0.793-0.825) | 0.808 (0.793-0.823) | 0.467 (0.452-0.482) | 0.980 (0.975-0.984) |
| local push, full | 0.942 (0.934-0.950) | 0.793 (0.777-0.808) | 0.794 (0.780-0.809) | - | - |
| temporal max flow, full | 0.926 (0.918-0.935) | 0.778 (0.762-0.794) | 0.776 (0.761-0.791) | 0.873 (0.861-0.885) | 0.960 (0.954-0.966) |
| LIFO, full | 0.942 (0.933-0.951) | 0.540 (0.519-0.561) | 0.584 (0.564-0.604) | 0.511 (0.491-0.529) | 0.974 (0.967-0.980) |
| FIFO, full | 0.972 (0.965-0.978) | 0.517 (0.495-0.538) | 0.569 (0.548-0.590) | 0.495 (0.475-0.514) | 0.980 (0.974-0.986) |
| TTR, published | 0.729 (0.716-0.743) | 0.453 (0.438-0.468) | 0.477 (0.465-0.489) | - | - |
| marked-to-largest, full | 0.991 (0.986-0.996) | 0.361 (0.341-0.381) | 0.426 (0.406-0.448) | 0.387 (0.367-0.407) | 0.976 (0.967-0.984) |
| poison, full | 0.477 (0.459-0.495) | 0.574 (0.557-0.591) | 0.415 (0.401-0.430) | 0.747 (0.733-0.762) | 0.484 (0.468-0.501) |
| proportional, raw | 0.840 (0.824-0.855) | 0.367 (0.360-0.374) | 0.373 (0.365-0.381) | 0.215 (0.205-0.225) | 0.896 (0.883-0.910) |
| reachability, full | 0.252 (0.234-0.270) | 0.842 (0.827-0.857) | 0.239 (0.224-0.254) | - | - |
| FlowScope, seeded | 0.985 (0.974-0.995) | 0.111 (0.099-0.125) | 0.141 (0.127-0.154) | - | - |
| FlowScope, whole | 0.706 (0.608-0.790) | 0.022 (0.016-0.030) | 0.026 (0.019-0.034) | - | - |

Proportional marking finds four in five of the cash-out addresses but accounts
for less than half of the value that arrived at them, probably because the
marked fraction is diluted by clean money on the way. The maximum flow to each address
is an upper bound, and it recovers most of the value.

![F1 by theft script](figures/f1_by_scenario.png)

## Which differences are real

F1 of each method minus F1 of proportional marking on the full view, ledger by
ledger:

| method | thief accounts | cash-out addresses |
|---|---|---|
| TTR, full | -0.005 (-0.011 to 0.001) | 0.009 (0.002 to 0.015) |
| local push, full | -0.020 (-0.024 to -0.016) | -0.014 (-0.019 to -0.009) |
| temporal max flow, full | - | -0.032 (-0.038 to -0.027) |
| LIFO, full | -0.129 (-0.142 to -0.117) | -0.224 (-0.242 to -0.206) |
| FIFO, full | -0.132 (-0.146 to -0.118) | -0.239 (-0.259 to -0.218) |
| marked-to-largest, full | -0.212 (-0.227 to -0.196) | -0.382 (-0.403 to -0.360) |

TTR and proportional marking are close. Proportional marking has the higher
precision, TTR the higher recall, and the gap in F1 is under 0.01 over all
scripts. TTR is ahead on the mixer script (by 0.03 on accounts and 0.07 on
cash-out addresses). The queue rules and marked-to-largest are well behind: they
are very precise and miss much of the route once a thief wallet holds clean
money as well.

## What it matters to resolve

The same proportional rule on richer views of the same ledgers:

| view | thief accounts, F1 | cash-out addresses, F1 |
|---|---|---|
| raw | 0.438 | 0.373 |
| swaps resolved | 0.587 | 0.551 |
| and bridges joined by transfer id | 0.755 | 0.775 |
| and careless mixer use linked | 0.784 | 0.808 |
| bridges matched by amount and time instead | 0.778 | 0.800 |

Resolving swaps and bridges gains far more than the choice among the better
tracing methods does. The same holds for TTR: with the swap rule of the
published algorithm alone it loses the trail at a bridge (F1 0.07 on the bridge
script, and no cash-out address found).

## Scripts

F1 on cash-out addresses:

| method | peel | fan | swap | bridge | mix | combo |
|---|---|---|---|---|---|---|
| proportional, full | 0.89 | 0.97 | 0.98 | 0.91 | 0.44 | 0.66 |
| TTR, full | 0.94 | 0.95 | 0.95 | 0.88 | 0.51 | 0.66 |
| temporal max flow, full | 0.90 | 0.93 | 0.92 | 0.88 | 0.43 | 0.59 |
| LIFO, raw | 0.46 | 0.67 | 0.00 | 0.00 | 0.66 | 0.06 |

The mixer is the hard case. Two methods on the raw view do better on the mixer
script than anything that uses the mixer links: last in, first out (0.66) and
local push (0.57). Last in, first out follows the pool by order of arrival, and
it probably works here because the generated thief withdraws fairly soon after
depositing, before much other money has passed through. That depends on the pool
traffic the generator sets and is not a rule to rely on.

Recall counted over all accounts together is much lower than the mean over
ledgers: 0.47 against 0.79 for proportional marking and 0.51 against 0.82 for
TTR (precision 0.92 and 0.85). The thefts with the most accounts are the ones
traced least completely.

## Linking heuristics

Test ledgers pooled.

| heuristic | precision | recall |
|---|---|---|
| bridge lock to release, ids used where present | 0.999 | 0.975 |
| bridge lock to release, amount and time only | 0.998 | 0.948 |
| mixer, same address | 1.000 | 0.141 |
| mixer, earlier direct contact | 0.861 | 0.105 |
| mixer, matching counts | 0.960 | 0.019 |
| mixer, all three | 0.998 | 0.251 |

The three mixer heuristics together link 36% of the thief's withdrawals (4228 of
11779). These figures are upper limits of a kind: the careless habits in the
generator are exactly the ones the heuristics look for, address reuse is exact by
construction, and the bridges run on fixed prices and small fees.

## Changing one setting at a time

![Sensitivity of F1 on thief accounts](figures/sensitivity.png)

100 `combo` ledgers at each new value, thresholds unchanged.

- **Clean money in thief wallets** (chance 0 to 0.8). On accounts, F1 falls from
  0.66 to 0.39 for first in, first out and from 0.68 to 0.28 for
  marked-to-largest, against 0.66 to 0.58 for proportional marking. With no
  clean money the queue rules and proportional marking agree on F1.
- **Careless mixer habits** (chance 0 to 1). This is the largest effect on the
  better methods: proportional marking goes from 0.53 to 0.84 and TTR from 0.55
  to 0.83.
- **Bridge ids** (share 0 to 1). Proportional marking goes from 0.57 to 0.64.
- **Other transactions** (2,000 to 18,000). Poison falls from 0.43 to 0.15; the
  others change little.
- **Decoy payments** (chance 0 to 0.9). No visible effect except on poison.

The intervals in these sets are wide, about 0.08 either side.

## Where the methods fail

- The mixer is not solved. No method exceeds F1 0.66 on the cash-out addresses
  of the mixer script, and the linking heuristics miss most of the thief's
  careful withdrawals by design.
- Poison flags a large part of the ledger, and so does plain reachability.
- FlowScope looks for one dense flow with many middle accounts. A single theft in
  a busy ledger is mostly not that shape: it finds few of the accounts, more when
  the search is restricted to what the theft can reach.
- Without swap and bridge resolution, the proportional, FIFO, LIFO and
  marked-to-largest rules find no cash-out address on the swap and bridge
  scripts.
- A ledger in which no stolen value reaches any deposit address has no cash-out
  figure and is left out of the cash-out averages. There is one, in the set with
  careless habits at 1; the test ledgers of the main set have none.

Not covered: learned classifiers and language-model agents, real chain data,
unspent-output ledgers, and separate generators for Tron or Solana. The remarks
on those chains in the README follow from their data models and were not tested.

## Checks

Every ledger is replayed without an overdraft. For the four rules that conserve
value, marked value held, paid as fees, in transit and lost adds up to the value
stolen, exactly, in every view of all 2440 ledgers. Hand-worked cases are in
[tests/](tests/). On a shared Linux server the median time per ledger was under
0.2 s for every method.
