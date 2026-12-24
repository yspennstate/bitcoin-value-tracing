# How value moves through the Bitcoin ledger: data and programs

Data and programs for the paper of this title by Yitzchak Shmalo, on the fragmentation of outputs by origin, the path
of value in outputs of 10 BTC and more, its depth, and the reach of a transaction in the spending graph.

The files are counts, sums and sampled reach counts computed from the public block chain. They contain no address
and no transaction hash. Only `reach_samples.csv` has rows for single transactions, the sampled ones, given by their
position in chain order.

## Reproducing the tables and figures

Python 3.10 or later.

    pip install -r requirements.txt
    python run_all.py

The run checks the data for consistency, writes the tables (`tab_*.tex`), the figures (`fig_*.pdf`) and the plotted
series (CSV) to `out/`, prints the numbers quoted in the text, and compares the tables with those printed in the
paper, which are kept in `expected/`. It stops at the first check that fails.

## Data

Section numbers are those of the paper.

### Fragmentation by origin (Sections 3 and 7)

The first three files of the table below come from transaction records of the public BigQuery dataset
`bigquery-public-data.crypto_bitcoin`, taken up to block 973,528. The other two were computed from raw blocks read
from our own node.

| File | Contents |
| --- | --- |
| `fragmentation_parts.csv` | The trace run in 16 parts, each labelling one sixteenth of the coinbase outputs: counters every 10,000 blocks, and the runs belonging to each part |
| `fragmentation_undivided.csv` | The same trace without the split, to block 549,999, with percentiles of the number of runs per output |
| `zero_value_spends.csv` | Cumulative number of inputs that spend an output of value zero |
| `fragmentation_own_node.csv` | A second program, to block 319,999 |
| `issuance_396249.csv` | Unspent value, shortfall from the scheduled issuance and overwritten coinbase value at height 396,249, from [bitcoin-supply-provenance](https://github.com/yspennstate/bitcoin-supply-provenance) |

Above block 320,000 the fragmentation figures rest on the BigQuery records alone.

### Large outputs (Sections 4 and 5)

These files come from a record of the spends and creations of outputs of 10 BTC and more, built from raw blocks read
from our own node or received from peers of the Bitcoin network and checked against the block headers. A stretch is
a run of 1,250 consecutive blocks, named by its last height.

| File | Contents |
| --- | --- |
| `large_stretches_program_a.csv` | Program A: value spent and shares into large outputs, small outputs and fees, for the stretches where every input value is known |
| `large_stretches_program_b.csv` | Program B, written separately: share into large outputs |
| `large_stretches_selfpay_b.csv` | Program B, self-paying and other transactions apart |
| `large_stretches_others_a.csv` | Program A, transactions that are not self-paying |
| `large_range_totals.csv` | Totals of one run over blocks 541,250 to 624,999 |
| `depth_tables.csv` | Shares of value by depth class (lower and upper bounds) and the shares deeper than 60, for each choice of last block |
| `depth_coverage.csv` | Value of the large outputs made by transactions that spend a large output, against all large outputs |
| `depth_second_program_754999.csv` | Shortest-path and longest-path shares from a second program |

A transaction is self-paying when one of its outputs goes to an address that one of its large inputs was spent from. The flag
is computed while the blocks are read; only the sums appear here.

### Reach (Section 6)

`reach_samples.csv` has one row for each sampled transaction: the height at which the graph was cut, the number of
transactions up to that height, the number of the sample (there are two at 500,000), the position of the transaction
in chain order, the number of transactions it reaches within 1, 5, 10, 20, 30, 40, 50 and 60 spends (itself
included), and the last hop at which the count grew. The graph was built from blocks read from our own node up to
height 320,000 and from peers above it, with the merkle roots checked. Heights up to 500,000 were computed with
`programs/reach_exact64.c`; heights 515,000 to 590,000 with a second program that samples in the same way and gave
byte-identical output to it at 350,000 and 500,000.

## Programs

`programs/` holds the measurement rules.

| File | Contents |
| --- | --- |
| `fifo_trace.py` | First-in-first-out trace of every satoshi to its coinbase output; the input format is in the file header. `numba` makes it practical on the whole chain, and each of the 16 parts used about 21 GB of memory |
| `large_fifo.py` | First-in-first-out transfer from large inputs to large outputs within one transaction (program A) |
| `depth_fifo.py` | Depth of value in large outputs, exact where every input value is known and bounded before |
| `reach_exact64.c` | Exact reach within 60 spends for a sample of transactions; needs zlib and pthreads |

The programs that download blocks and write the intermediate records are not included, so the files in `data/`
cannot be rebuilt from this folder alone. Comparisons made record by record (the blocks compared with a public block
explorer, the search for double spends, the byte comparison of the two reach programs) are described in Section 7 and
are not repeated by `run_all.py`.

## Licence

MIT, see `LICENSE`.
