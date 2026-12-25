# Tracing value through Bitcoin transactions

A transaction takes some outputs of earlier transactions as inputs and makes new outputs. It does not say which input
paid for which output, so any statement about where the money went needs a rule. This repository has the common rules in
exact integer arithmetic, C programs that apply first-in-first-out to every coin in the chain, and a few tables computed
from the public chain.

## Rules

`flowtrace.py` works on a ledger you give it: a list of transactions, each with its inputs and the values of its
outputs. You mark some outputs as sources and ask how much of their value is in every later output.

| name | what a transaction does with traced value |
|---|---|
| `fifo` | inputs are laid end to end in order; outputs, then the fee, take consecutive stretches from the front |
| `lifo` | the same, but each takes its stretch from the back |
| `prorata` | the traced value is divided among the outputs and the fee in proportion to their values, in whole units by largest remainder |
| `poison` | if any traced unit goes in, everything that comes out is traced |

Under `--fees stop` a fee leaves the trace. Under `--fees carry` the next coinbase collects the fees paid since the one
before, and traced units move on into its outputs.

The module also has

- `hops`, the fewest and most transactions between a source and each output, and `shortest_path`;
- `certificate` and `check_certificate`, a short record showing that particular units of an output come from one source
  under FIFO, which can be checked without the rest of the ledger (the records it carries still have to be compared with
  the chain);
- `bounds`, lower and upper limits on the unrounded pro rata value using only some of the transactions;
- `prorata_by_source`, which keeps each source separate in a single pass.

`certificate` and `bounds` assume that fees stop. The library needs Python 3 and nothing else.

```
python flowtrace.py examples/small_ledger.json --rule fifo
```

```python
import flowtrace as ft
ledger = [([], [5]), ([], [5]), ([(0, 0), (1, 0)], [4, 5])]   # (inputs, output values)
ft.trace(ledger, [(0, 0)], "fifo")      # {(2, 0): 4, (2, 1): 1, ('fee', 2): 0, ...}
```

## Real blocks

`trace_blocks.py` reads a node's `blk*.dat` files and runs FIFO with every coinbase output as a source. It is plain
Python and keeps everything in memory, so it suits only the early chain.

```
python trace_blocks.py tests/data 9999 --out live.jsonl
```

`engine/` has the programs for long ranges. The C programs need a POSIX system, a C compiler and zlib. `store2.py`,
`origin_mix.py` and `subsidy_audit.py` need numpy (`pip install -r requirements.txt`). The blocks directory must be
complete back to the first block, so a pruned node will not do.

```
cc -O2 -o fifo_native engine/fifo_native.c
python3 engine/chain_index.py BLOCKS_DIR chain.bin chain.json
mkdir ck
./fifo_native --chain chain.bin --blocks BLOCKS_DIR --xor HEX --last 9999 --ckpt ck --rows-out rows.jsonl
```

`HEX` is the `xor` entry of `chain.json`. `fifo_compact.c` takes the same options and is built with
`cc -O2 -o fifo_compact engine/fifo_compact.c -lz`. Memory grows with the number of unspent outputs: `fifo_native`
peaked at about 3.2 GB in a run to height 320,043. `--max-gb` sets a limit.

| file | purpose |
|---|---|
| `chain_index.py` | finds the chain with most work in a blocks directory and records where each block is |
| `fifo_native.c` | FIFO over the whole chain, with checkpoints |
| `fifo_compact.c` | the same rule and output with a compressed store of runs |
| `ck_digest.c` | a digest of a checkpoint, for comparing two runs |
| `store2.py` | keeps a checkpoint on disk in shards and answers queries about single outputs |
| `srcmap.py`, `srcblock.py` | translate source numbers into block heights |
| `origin_mix.py`, `subsidy_audit.py` | unspent value by the block that first mined it, checked against the subsidy schedule |

## Checks for the note

`note/checks.py` tests the statements of a note on these rules on random synthetic ledgers, with exact arithmetic and
no third-party packages. `python note/checks.py` exits with code 0 when every check passes, and
`python note/checks.py --table` prints the table of random ledgers.

## Tests

```
python -m unittest discover tests
```

takes a few seconds and needs no extra packages. It compares FIFO and LIFO with a version that moves one unit at a time
on random ledgers, checks pro rata, hops, certificates and bounds, checks a few totals in `data/`, and recomputes
`data/live_outputs_9999.jsonl` from the block file in `tests/data` (blocks 0 to 9,999).

```
sh tests/test_first_10k.sh tests/data
```

builds the C programs and runs them on the same blocks. It needs a POSIX system, a C compiler, zlib and `python3` with
numpy. It compares the state digests of the two engines and of their checkpoints, then checks the sharded store, its
queries and the subsidy audit against them.

## What has not been tested

- The tests use real blocks only up to height 9,999. Those blocks contain no segwit transactions, so the segwit parsing
  in `trace_blocks.py` and in the C programs is untested here. Nor do they reach the two repeated coinbase identifiers
  (heights 91,842 and 91,880), and the test block file has no XOR key.
- The C programs have been built and run on macOS only (arm64, Apple clang). Nothing has been tried on Linux.

## Data

All tables come from the public block chain and list no addresses or owners. Heights are block heights and amounts are
satoshis unless a column name says BTC (1 BTC is 100,000,000 satoshis). Dates are approximate except where given to the
day. Every table uses FIFO, with the fee taking the end of the line and then stopping. Under that rule each coinbase
output is a source for its whole value, subsidy and fees together.

### `data/live_outputs_9999.jsonl`

Every unspent output of positive value after blocks 0 to 9,999 (3 January to 6 April 2009), one per line:

```
{"txid": ..., "vout": ..., "value": ..., "runs": [[height, coinbase_output, sats], ...]}
```

Each run is a stretch of the output's satoshis, in order, with the block and coinbase output that first produced them.
There are 9,494 outputs and 10,021 runs, adding up to 500,000 BTC. The output of the first block is listed, although a
node does not count it as spendable.

### `data/multihop_57043.json`

Output 0 of transaction `a1075db55d416d3ca199f55b6084e2115b9345e16c5cf302fc80e9d5fbf5d48d` (height 57,043, May 2010),
10,000 BTC paid from 131 inputs. `runs` gives `[height, sats]` in FIFO order: 952 runs from the coinbases of 211 blocks
mined between heights 24,097 and 56,787. Before neighbouring runs from one block are joined there are 1,152 pieces,
each with its own path of spends; `hops` summarises the number of transactions on those paths (median 204, longest
1,005). The longest one runs through 12 blocks, heights 51,646 to 57,043. The program that followed the individual
paths is not included here.

### `data/ledger_state_to_320043.csv`

The size of the FIFO state at heights 9,999, 19,999, up to 319,999, and at 320,043 (April 2009 to about September 2014),
computed with `fifo_native.c`. Columns are unspent outputs of positive value, runs, coinbase outputs so far (including
those of zero value), transactions so far, transactions with an unspent output, the mean, 99th percentile and maximum
number of runs in one output, and a digest of the whole state. The digest does not depend on the order of storage, so
you can compare your own run with these rows. A separately written program agreed on every count at the 32 heights up
to 319,999; its rows are with the supply data linked below.

### `data/supply_by_mining_height_396249.csv`

For each range of 1,000 block heights (the last one is shorter), the subsidy scheduled for those blocks (`subsidy_sat`)
and the satoshis unspent at height 396,249 (early 2016) whose source is one of their coinbase outputs (`live_sat`).

The two columns are not a survival rate. A fee paid out of a block's coins goes into a later block's coinbase and is
counted there, so a range can hold more or less than its subsidy. The totals are comparable: 15,156,139.80231182 BTC is
unspent, which is 110.19768818 BTC below the schedule. 100 BTC of that is the coinbases of blocks 91,722 and 91,812,
overwritten by later transactions with the same identifier, and the rest was never claimed by miners. The full table by
source is at https://github.com/yspennstate/bitcoin-supply-provenance.

### `data/large_output_flows_541250_624999.csv`

Call an output large if it is worth at least 10 BTC. For every run of 1,250 blocks from 541,250 to 624,999 (about autumn
2018 to April 2020) the table gives the BTC that transactions spent from large outputs (`spent_from_large_btc`) and the
percentage of it that FIFO places in large outputs of the same transaction
(`fifo_share_into_large_percent`). The remainder went to smaller outputs or fees. Over the whole range this is 97.64% of
622,139,804 BTC.

Limits:

- It looks one transaction ahead and does not follow coins further.
- The amounts are gross. Coins are counted every time they move, including change and payments from an owner to
  themselves, and nothing here says who owns anything.
- Other thresholds than 10 BTC give other figures.
- Two programs computed the shares from the same extracted records. `compared_by_stretch` is `yes` where they were
  compared row by row; for the other rows only the total was compared.
- The programs that built this table are not included here.

## Other chains

The folder [chains](chains) has a simulation study of how well marking rules follow stolen funds on
account ledgers, and totals on how far and how fast value moves on Ethereum, BNB Chain, the XRP Ledger,
Arbitrum, Base, Tron and other chains, including across three bridge protocols. It has its own
[README](chains/README.md).

## Licence

MIT, see `LICENSE`.

## Data for the flow measurements

The tables and programs of "How value moves through the Bitcoin ledger" are in [flows/](flows/).

## Simulations of the marking rules

The folder [simulations](simulations/) has a study of how marked value spreads under first-in-first-out,
last-in-first-out, proportional, largest-first and poison bookkeeping on synthetic transaction graphs: the
definitions and proofs, the result tables, the figures and the C++ program. No chain data is used in it.
