# Tracing value on public chains

The repository has two parts.

1. A simulation study of how well different methods follow stolen funds on
   Ethereum-style ledgers, with several assets, swaps, bridges and mixers. All
   ledgers are generated, so the right answer is known. The numbers are
   properties of the generator and the methods, not of any chain. Results are in
   [RESULTS.md](RESULTS.md).
2. A measurement of how far and how fast value travels on public chains (Bitcoin,
   Ethereum, BNB Chain, XRP Ledger, Arbitrum, Base, Tron and ten further
   chains), and across three bridge protocols
   that join Ethereum, Arbitrum and Base. It reports totals only. Nothing here
   identifies or describes a real address, owner or transaction. Results are in
   [RESULTS_REAL.md](RESULTS_REAL.md).

The survey of published work is in [LITERATURE.md](LITERATURE.md).

## The ledger model

A ledger is a list of accounts and a time-ordered list of transactions. A
transaction holds one or more transfers (so a contract's internal transfers are
represented), possibly in different assets, and a fee in the chain's native coin.
There are two chains, each with a native coin and a stable token. Amounts are
integers in the smallest unit, and every ledger is replayed to check that no
account is ever overdrawn. Marked value is counted in a common unit at fixed
prices, so no price data enters.

## The five marking rules on accounts

The rules were written for transactions with several inputs and outputs. On an
account ledger we read them as follows.

| rule | what an outgoing payment carries |
|---|---|
| poison | everything, once the account has received anything marked |
| proportional | the marked fraction of the balance |
| first in, first out | the oldest units of the balance |
| last in, first out | the newest units of the balance |
| marked-to-largest | marked units go to the largest output first, where the outputs are the consecutive payments of one account and asset in one transaction, the fee, and the balance that stays |

Units moving together keep their order, so under the two queue rules a
forwarding contract does not reshuffle them. For every rule except poison the
marked value is conserved exactly: held, paid as fees, locked in transit and
lost to conversion fees or rounding add up to the value stolen. Every run of the
sweeps checks this identity.

Each rule is run on several *views* of the same ledger:

- `raw`: every contract is an ordinary account, so marks sit in pools;
- `swaps`: a swap turns the caller's input into the caller's output;
- `bridges`: in addition, a lock on one chain is joined to its release on the
  other by the bridge's transfer id;
- `full`: in addition, mixer deposits and withdrawals are linked where the user
  was careless (same address, direct contact, or matching counts);
- `noids`: as `full`, but bridge transfers are matched by amount and time only.

In every view but `raw`, a service contract passes no mark on by itself: marks
cross it only through a resolved swap, bridge transfer or mixer link.
No view reads the generator's ground truth.

## Other methods

- **TTR** (Wu et al., TRacer): local push from the theft that respects time and
  asset and redirects the score through swaps, with the paper's constants
  (alpha 0.15, beta 0.7, epsilon 0.001). `ttr/published` is that algorithm
  with swaps only; `ttr/full` runs it on the `full` view.
- **Local push** (approximate personalised PageRank) from the victim, as a
  baseline that ignores time and asset.
- **FlowScope** (Li et al.): greedy search for a dense source-middle-destination
  flow, with lambda 4, on the whole graph and on the part reachable from the
  theft.
- **Temporal maximum flow** from the victim to each exchange deposit address,
  by augmenting paths on the time-expanded graph. It is an upper bound on what
  can have arrived there.
- **Reachability**: everything that can be reached forward in time.

## The generated ledgers

Ordinary users trade, pay each other, swap, bridge, use a mixer and deposit at
exchanges. One of them is robbed. The thief then follows one of six scripts:
`peel` (a chain of wallets peeling off small deposits), `fan` (split and
regroup), `swap` (change assets on the way), `bridge` (move to the second
chain), `mix` (go through the mixer) and `combo` (all of these). Some thief
wallets already hold clean money, some receive it later, some spend part of it,
and some send decoy payments.

**Ground truth.** The positive accounts are the thief's wallets that handled
stolen funds and the thief's exchange deposit addresses. The cash-out truth is
the amount of stolen value each deposit address received, by the thief's own
bookkeeping. That is a statement about intent, which a mixed wallet does not
reveal on the ledger; no method can be expected to match it in every case. The
victim, service accounts and the thief's clean collection wallet are left out of
the scoring.

## How the chain families map onto the model

| family | ledger model | what carries over |
|---|---|---|
| Bitcoin, Litecoin, Bitcoin Cash, Dogecoin | unspent outputs | Not the model of the simulation. A transaction consumes whole outputs and creates new ones, so the marking rules apply to outputs directly and clean and marked coins stay in separate objects until spent together. The measurement traces Bitcoin this way. |
| Ethereum and EVM chains (Arbitrum, Optimism, Base, BNB Chain, Polygon, Avalanche C-Chain) | accounts, tokens held in contracts | The model above: native transfers, token transfers, internal transfers from execution traces, swaps through pool contracts, fees in the native coin. |
| Tron | accounts, EVM-like contracts, TRC-20 tokens | The same model. Fees are often covered by staked or rented resources, so a transaction may carry no coin fee. |
| Solana | accounts, with a separate token account for each holder and token | Needs a preparation step: token accounts are joined to their owners, the instructions and inner instructions of a transaction become its transfers, and account creation and closing move small native balances. The fee payer need not be the sender. |
| Monero | ring signatures, one-time addresses, hidden amounts | The rules cannot be applied: the ledger does not say which earlier output a transaction spends, or how much it moves. Published attacks narrow the candidates statistically, mostly for older transactions. |
| Zcash, shielded pool | zero-knowledge transfers | Value entering and leaving the pool is visible; movements inside it are not. Transparent Zcash behaves like Bitcoin. Heuristics about timing and amounts can narrow the candidates but do not give a flow. |

A custodial exchange ends a trace on every chain: what happens to a deposit
inside the exchange is not on the ledger.

## Running the simulation

Python 3.9 or later; the package itself needs nothing else. Figures and tables
need numpy and matplotlib.

    python3 -m unittest discover tests      # hand-checked cases, seconds
    python3 run.py --workers 8              # all sweeps, resumable
    python3 report.py                       # tables and figures from results/

Seeds are fixed in `run.py`. Thresholds are chosen on calibration seeds and the
tables are computed on other seeds.

## Running the measurement

Needs numpy and pyarrow, and matplotlib for the figures. Most of the data is the
[AWS Public Blockchain Data](https://registry.opendata.aws/aws-public-blockchain/)
set, read in place without an account or a key; the logs for Tron, Polygon and Avalanche come from public nodes, and five coins from daily dumps. Run it on a machine in the region of the data
(us-east-2): a week of Ethereum is several tens of gigabytes of network traffic
and tens of gigabytes of memory.

    python3 run_real.py ethereum --first 2026-12-01 --days 7 --no-rank
    python3 run_real.py ethereum --first 2026-12-01 --days 1 --name day
    python3 run_cross.py --first 2026-12-01 --days 3
    python3 report_real.py --figures

Chains outside that set are fetched to a file first: token logs from a public
node (`realflow.rpclogs`, recent hours only) and the daily dumps of five
unspent-output coins (`realflow.blockchair`).

    python3 -m realflow.rpclogs polygon --hours 24 --out scratch/polygon.parquet
    python3 run_real.py polygon --file scratch/polygon.parquet --name more
    python3 -m realflow.blockchair litecoin --first 2026-12-01 --days 7 --out scratch/blockchair
    python3 run_real.py litecoin --file scratch/blockchair --first 2026-12-01 --days 7 --name more
    python3 report_real.py --more

The full list of commands is at the end of [RESULTS_REAL.md](RESULTS_REAL.md).
The code is in `realflow/`: `data.py` loads the chains, `flow.py` traces account
ledgers, `utxo.py` traces unspent outputs, `bridges.py`, `logs.py` and
`cross.py` connect chains. The tests in `tests/` check it on small ledgers by
hand, and `manifests/` lists the files each result was computed from.

## Limits of the simulation

- The generator is ours. A method that does well on it has met the behaviours we
  wrote down, and a real thief has others.
- Prices are fixed and the bridge and pool fees are small, so value matching is
  easier than on a real chain.
- Exchange deposit addresses are recognised from the ledger because they forward
  only to the exchange's hot wallet. Real labelling is incomplete.
