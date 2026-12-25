# How far and how fast value travels on public chains

This is a measurement on public chain data of the quantities that taint
analysis uses: start from a set of received amounts, follow them forward under
an accounting rule, and record how many times they change hands, how soon they
first move, and where they are when the window ends. All numbers are totals over
many receipts. No address is listed or identified, and the receipts are chosen
at random, not because of anything known about them.

## Data

| chain | source | window | assets followed | assets traced |
|---|---|---|---|---|
| Bitcoin | AWS Public Blockchain Data: transactions | 7 days from 2026-12-01 | BTC | BTC |
| Ethereum | AWS: transactions, traces, token transfers | 7 days from 2026-12-01 | ETH (with wrapped ether), USDC, USDT | ETH, USDC, USDT |
| BNB Chain | AWS: transactions | 7 days from 2026-12-01 | BNB | BNB |
| XRP Ledger | AWS (SonarX): transfers | 7 days from 2026-12-01 | XRP, RLUSD | XRP, RLUSD |
| Arbitrum | AWS (SonarX): transactions, transfers | 7 days from 2026-12-01 | wrapped ether, USDC, USDT | USDC, USDT |
| Base | AWS (SonarX): transactions, transfers | 3 days from 2026-12-01 | wrapped ether, USDC | USDC |
| Tron | Transfer logs from a public node | the last 72 hours before the run | USDT | USDT |

The [AWS Public Blockchain Data](https://registry.opendata.aws/aws-public-blockchain/)
set is read in place from us-east-2 without an account; its terms are those of
the registry entry, which points to an MIT-0 style
[licence](https://github.com/aws-samples/digital-assets-examples/blob/main/LICENSE).
AWS Public Blockchain Data was accessed in December 2026 from
<https://registry.opendata.aws/aws-public-blockchain>.
The set has no Tron or Solana. Tron is taken from a public node, which keeps only
recent history. We found no free source of Solana history large enough for this
measurement, so Solana is not covered. No copy of the data is kept in this
repository; the files in `results/` hold totals only, and `manifests/` lists
every file read: with size, ETag and row count for the AWS set, with address,
size and sha256 for the daily dumps, and with the block range for the public
nodes. The listed files with a known size come to about 218 GB as published, of
which the columnar ones are read only in the columns needed.

Who sent a transaction is read from the transaction tables for Ethereum, BNB
Chain, Arbitrum and Base. The logs from the public node (Tron),
and the XRP Ledger transfer table as it is read here, give no sender, so the
payer of the first followed transfer of a transaction stands in for it. That is
often the signer but need not be: the first transfer can be made by a pool, a
router or, on the XRP Ledger, the other side of an offer. The stand-in decides
which receipts count as sent by someone else and which transactions count as the
sender's own swap.

Three things in the raw tables change the results if they are not handled, and
the loader handles each.

- The Ethereum token transfer table gives an account as a 32-byte word of the
  event log, while the other tables give the 20-byte address. Joined as they
  stand, one account becomes two, and no swap is ever seen.
- Some daily folders hold two copies of the export, so every row appears twice.
  Repeated rows are removed.
- The Arbitrum and Base transfer tables have no transfers of the native coin
  made inside contract calls. Following native ether from them would lose most
  of its path, so on these two chains only tokens are followed. Wrapped ether is
  followed so that a swap into it is recognised, but no wrapped ether receipt is
  traced. A swap of a token for native ether is therefore not seen as a swap:
  the tokens count as moved to the pool or router that took them.

## Method

### Account ledgers

All transfers of the followed assets are netted within each transaction, per
account and asset, so a router that receives and passes on in the same
transaction drops out. Balances before the window are not known. Each holding is
given the smallest opening balance that never lets it go negative; the
alternative adds all its outgoing payments on top of that.

### Bitcoin

A traced share sits on an unspent output. When the output is spent, the share is
divided over the outputs of the spending transaction and its fee. An output paid
to an address that is also among the inputs is change and does not count as a
move; change sent to a new address cannot be told apart from a payment and
counts as one. There are no balances to assume.

### Rules, swaps and hubs

Under the proportional rule a payment carries the same marked fraction as the
balance it comes from (on Bitcoin, in proportion to output values). Under first
in, first out it carries the oldest units (on Bitcoin, along the order of inputs
and outputs). Both conserve the traced amount, and every run checks this.

A transaction whose sender gives one asset and receives another is a conversion:
the share moves to the asset received, stays with the same owner and does not
count as a move. A swap made for someone by a third party (a relayer or a
bundler) is not recognised.

An account that dealt with 1,000 or more different counterparties in the window
(on Bitcoin, an address in 1,000 or more transactions) is treated as a hub:
exchanges, liquidity pools, bridges and large contracts fall in this class, value
is pooled there, and it is not followed further. The limit is also set to 100 and
10,000. Value sent to the zero address is counted as destroyed. Gas fees on
account chains are not followed.

### Traced receipts and intervals

For each asset, up to 2,000 receipts are drawn at random from those received by
ordinary accounts early in the window, in a transaction someone else sent (on
Bitcoin, to an address that is not among the inputs): at least 10 ETH, 40 BNB,
1 BTC, 10,000 XRP or RLUSD, or 100,000 USDC or USDT. Early means the first day
for the data read from AWS in windows of several days. For the logs from public
nodes it means the first quarter of the window's time: the first 18 hours of the
three days on Tron. Each
receipt carries the same weight, whatever its size. The receipts of one batch
are added up on each account or output, separately for each number of moves, and
a part below a ten-thousandth of one receipt is set aside as dust. Moves beyond
the twelfth are counted as twelve.

The receipts are split into 20 batches. The figures after ± are 95 per cent
intervals from the spread of the batch means. They describe the sampling of
receipts within one window, not the variation between weeks.

On one day of Ethereum the same ether receipts are also traced with the local
push ranking of Wu et al. (alpha 0.15, beta 0.7, epsilon 0.001), to compare
which accounts the three methods single out.

## Connections between chains

Circle's transfer protocol (CCTP) burns USDC on one chain and mints it on
another, and both steps are logged, which gives exact links. A version 1 burn and
its mint carry the same source chain and nonce. A version 2 mint is matched to
the earliest unused burn with the same source, destination, sender, recipient and
amount. A mint is never matched to a later burn. These links are read for
Ethereum, Arbitrum and Base. Block clocks of two chains can disagree by a few
seconds; a mint stamped before its burn is moved to one second after it.

Two more bridges log both ends and are read the same way. Across takes a deposit
into a pool on one chain and pays the recipient from a relayer on the other; the
deposit and the fill carry the same deposit number and source chain. LayerZero
token transfers (used by Stargate and USDT0) log a sent and a received message
with the same identifier. A third ledger in which only the CCTP links are joined
shows what these two add.

Some cross-chain swap services write a note into the transaction: the incoming
payment states what it wants, and the payout names the hash of the payment it
answers. Such pairs are exact too. They are read on Bitcoin, Ethereum and the XRP
Ledger and counted, but not used in the tracing.

Without a bridge's record one can only guess. The rule tried here matches a send
on one chain to the earliest unused arrival to the same address on another chain,
within 30 minutes and no more than 0.5 per cent smaller. On the CCTP events it is
scored against the exact links. As a control, every arrival is moved a day later,
so that no match found can be true. We also count the addresses that sent a
transaction on two of the chains.

For tracing across chains the three ledgers are joined: a matched burn goes to an
account for value in transit, and the mint is paid from it, so a trace crosses
the bridge instead of ending at it. The same receipts are traced on the joined
ledger and on the three ledgers kept apart. Two sets are used: receipts on each
chain, and receipts that had just arrived over the bridge. The second set has no
minimum size and does not ask that someone else sent the transaction: it is drawn
from all receipts of USDC paid out by a matched bridge early in the window to an
account that is not a hub.

## Results

All tables are in `results/tables_real.md`, with intervals. The figures here are
rounded. Unless said otherwise they are for the proportional rule, hubs at 1,000
counterparties and the smallest opening balances.

### The first seven chains

Share of the traced value, in per cent.

| receipts on | window | moved at least once | first move within 1 h | made 5 moves | at a hub at the end |
|---|---|---|---|---|---|
| Bitcoin, BTC | 7 days | 87 | 48 | 40 | 32 |
| Ethereum, ETH | 7 days | 93 | 60 | 18 | 74 |
| Ethereum, USDC | 7 days | 98 | 70 | 24 | 83 |
| Ethereum, USDT | 7 days | 96 | 65 | 20 | 86 |
| BNB Chain, BNB | 7 days | 71 | 57 | 9 | 59 |
| Tron, USDT | 3 days | 94 | 55 | 49 | 46 |
| XRP Ledger, XRP | 7 days | 72 | 29 | 10 | 47 |
| XRP Ledger, RLUSD | 7 days | 97 | 57 | 49 | 45 |
| Arbitrum, USDC | 7 days | 93 | 66 | 4 | 48 |
| Arbitrum, USDT | 7 days | 96 | 58 | 7 | 80 |
| Base, USDC | 3 days | 100 | 97 | 58 | 63 |

- Most large receipts move on, and many move quickly. Within ten minutes of
  arrival 76 per cent of the Base value had made its first move, about half of
  the USDC on Ethereum and Arbitrum, and 18 per cent of the XRP.
- How far value gets differs much more than whether it moves. Five moves had
  been made by 58 per cent of the Base value and 49 per cent of the Tron value
  (both in three days) and 40 per cent of the Bitcoin value (in a week), against
  4 to 24 per cent for ether, BNB and the stablecoins on Ethereum and Arbitrum.
- On the account chains a large part ends at a hub. On Arbitrum another 41 per
  cent of the traced USDC ends at the zero address, which is where a bridge burn
  goes.
- One receipt can end in many places: on average 38 holdings of at least a
  thousandth of a receipt on Tron, 19 on Bitcoin, 7 for XRP, 5 for ether and
  fewer than 2 on Arbitrum and Base.

The windows are not the same length, and the three-day rows are not to be
compared closely with the weekly ones. The RLUSD row rests on 135 receipts.

### The accounting rule

The two rules agree closely on whether value moved (within 1 point). They
differ more on where it went.

- At a hub at the end: 63 against 79 per cent on Base (proportional against
  first in, first out), 59 against 51 for BNB, 45 against 39 for RLUSD, and
  within 5 points elsewhere.
- Proportional tracing cuts a receipt into pieces too small to follow more often:
  26 against 10 per cent ends as dust or unmatched on Base, 7 against 2 on Tron
  and 7 against 1 for ether.

On one day of Ethereum, 100 ether receipts traced three ways reach a median of
496 accounts under the proportional rule, 3 under first in, first out and 7,103
under the ranking of Wu et al. The twenty largest accounts of any two of the
three methods share 68 to 83 per cent (of the shorter list where there are fewer
than twenty). A quarter of the ranking's score falls on accounts that the
proportional trace never reaches.

### The two assumptions

These move the results more than the choice of rule does, and any figure for how
far value travels should be read with them.

- Opening balances. With the larger balances the share that moved falls to about
  half (ether 93 to 53, USDC on Ethereum 98 to 54, Tron 94 to 50), and under one
  per cent makes five moves on every account chain. An account that only passes
  money on then still holds as much as it paid, so about half of a receipt stays
  behind at every step. Under first in, first out nothing moves at all, by
  construction. The smaller balances are the choice that gives the most movement.
- Hubs. Whether value moves at all depends little on the limit (at most 8 points
  for BNB and 12 for XRP, less for most). How far it gets depends on it a lot:
  with the limit at 100 and at 10,000 counterparties, the share making five
  moves is 3 and 41 per cent for ether, 38 and 56 for Tron, 6 and 53 for XRP and
  24 and 88 for Base.

Bitcoin has no opening balances to assume, only the hub limit (31 and 49 per cent
making five moves).

### Swaps

At most 4 per cent of any set ends in another asset. Value does pass through
swaps and back: RLUSD receipts go through 2.5 swaps each on average, XRP
receipts 0.26. On Base the count is 11 per 100 receipts under first in, first
out and close to none under the proportional rule. Only swaps made by the sender
of the transaction are recognised.

### Across chains

Ethereum, Arbitrum and Base, three days, USDC.

- Of 9,447 Circle burns bound for one of the three chains and made at least an
  hour before the window closed, 9,403 found their mint. Another 44,343 burns
  went to chains that were not read.
- Over the three days 9,491 Circle, 9,679 Across and 3,055 LayerZero pairs are
  matched. All of the first two and 1,122 of the LayerZero pairs are found among
  the followed transfers and joined.
- The rule of thumb, applied to Circle's events, is right in 99.5 per cent of the
  matches it makes and finds 27 per cent of the true pairs. The shifted control
  gives 14 matches against 2,616. Recall is low because the address is the same
  on both sides in only 30 per cent of the pairs.
- Applied to all dollar transfers of at least 1,000 USDC by ordinary accounts,
  the same rule makes 32,360 matches, and the control still makes 13,765. A large
  part of such matches is chance, and there is no record to say which.
- Joining the ledgers matters most for receipts that had just come over a bridge.
  The share making five moves is 8 per cent with the chains kept apart, 9 with
  Circle's links alone and 12 with all three protocols, and the share at a hub
  is 59, 60 and 43 per cent. Most of the difference comes from Across and
  LayerZero: without their links a trace stops at the bridge. For receipts on Arbitrum, 5 per cent of the value turns out to be
  on Ethereum at the end, which the chain-by-chain trace loses. Receipts on
  Ethereum and Base barely change. The receipts that came over a bridge have no
  minimum size, unlike the other sets, which start at 100,000 USDC. Many are
  small: by route, the Across transfers average 850 to 4,600 USDC and the Circle
  transfers between Arbitrum and Base 6,300 to 9,700, though the Circle
  transfers to or from Ethereum average 69,000 to 143,000. The change from 59 to
  43 per cent is a statement about receipts of this kind and says little about
  large ones.
- Between 6 and 11 per cent of the senders on the smaller of two chains also sent
  a transaction on the other.
- Transaction notes give 3,760 exact swap pairs among Bitcoin, Ethereum and the
  XRP Ledger, 3,027 of them from ether to bitcoin.

### Further chains

The same measurement on ten more chains. The windows come from three kinds of
source and are of different lengths.

| chain | source | window | assets traced |
|---|---|---|---|
| Litecoin, Dogecoin, Bitcoin Cash, Dash, Zcash (transparent) | [Blockchair daily dumps](https://gz.blockchair.com/) | 7 days from 2026-12-01 | the coin |
| Polygon, Avalanche | transfer logs from a public node | about one day from 2026-12-23 | USDC, USDT |
| TON | AWS Public Blockchain Data | 1 day from 2026-12-01 | TON |
| Provenance | AWS (SonarX) | 7 days from 2026-12-01 | HASH, USDC |
| Aptos | AWS (SonarX) | 2 days from 2025-07-01 | APT |

Receipts are drawn as above, with smallest amounts of 100 LTC, 100,000 DOGE,
50 BCH, 500 DASH, 50 ZEC, 10,000 TON, 1,000 APT and 10,000 HASH. They come from
the first day for the five coins, Aptos and Provenance, from the first quarter
of the day's transactions for TON, and from the first quarter of the window for
Polygon and Avalanche, about six hours. On Polygon, Avalanche, Aptos and Provenance the sender of a transaction is the payer of its
first followed transfer; on TON it is the wallet that received the outside
message, or that payer where there is none.

The five coins are read from the daily dumps that Blockchair publishes. The
download page states no licence, so only counts and totals computed from those
files are kept here. The nodes used are
polygon-bor-rpc.publicnode.com and
avalanche-c-chain-rpc.publicnode.com. On the five coins the change rule,
the hub limit and the fee are treated as on Bitcoin. Some rows are listed more
than once in the daily files; one row is kept for each output and each spend.
On 3 and 4 December the Dash files hold about 20 million outputs of 546 duffs
(the smallest amount the network relays), made by some 7,000 transactions. They
carry less than 0.01 per cent of the value of those days and are kept.

Share of the traced value, in per cent, proportional rule.

| receipts on | receipts | moved at least once | first move within 1 h | made 5 moves | at a hub at the end |
|---|---|---|---|---|---|
| Litecoin, LTC | 2,000 | 96 | 67 | 65 | 58 |
| Dogecoin, DOGE | 963 | 78 | 31 | 18 | 42 |
| Bitcoin Cash, BCH | 276 | 87 | 23 | 24 | 23 |
| Zcash, ZEC | 463 | 82 | 36 | 25 | 31 |
| Dash, DASH | 56 | 89 | 30 | 30 | 17 |
| Polygon, USDC | 409 | 98 | 82 | 60 | 22 |
| Polygon, USDT | 92 | 90 | 66 | 21 | 42 |
| Avalanche, USDC | 116 | 93 | 72 | 11 | 0 |
| Avalanche, USDT | 29 | 86 | 50 | 39 | 7 |
| TON, TON | 135 | 89 | 35 | 20 | 32 |
| Provenance, HASH | 30 | 47 | 13 | 4 | 0 |
| Provenance, USDC | 108 | 87 | 27 | 54 | 0 |
| Aptos, APT | 511 | 63 | 33 | 5 | 10 |

- Litecoin moves furthest of all series read over a week: 65 per cent made five
  moves, against 40 on Bitcoin. Of its inputs, 84 per cent spend outputs made
  inside the window.
- As on the first seven chains, the two rules agree on whether value moved
  (within 4 points). The widest gap further on is Avalanche USDT, where 39 per
  cent made five moves under the proportional rule and 56 under first in, first
  out, on 29 receipts.
- On Avalanche 69 per cent of the traced USDC ends at the zero address.

Full tables with intervals are in `results/tables_more.md`.

### One day in six years

Receipts from the first quarter of 1 December, followed to the end of the same
day, proportional rule with the smallest opening balances. Per cent.

| 1 December of | BTC moved | BTC made 5 moves | BTC at a hub | ETH moved | ETH made 5 moves | ETH at a hub |
|---|---|---|---|---|---|---|
| 2016 | 80 | 41 | 0 | 46 | 6 | 0 |
| 2018 | 82 | 47 | 0 | 79 | 25 | 27 |
| 2020 | 77 | 32 | 0 | 83 | 23 | 29 |
| 2022 | 73 | 28 | 20 | 79 | 10 | 50 |
| 2024 | 69 | 29 | 11 | 89 | 35 | 49 |
| 2026 | 76 | 31 | 4 | 90 | 24 | 59 |

Under first in, first out the figures differ by at most 4 points. These are
single days, so they do not separate a trend from the day chosen. A hub is an
address with 1,000 or more counterparties within the one day, which is a higher
bar than the same number over a week.

## Limits

- One window in December 2026. The intervals describe the sampling of receipts
  within it, not the variation between weeks, and the chains' windows differ in
  length.
- Balances before the window are unknown. The smallest opening balance gives the
  most movement of the two choices; the larger one is reported as a check.
- A hub ends a trace. On Arbitrum and Base, "at a hub" includes value swapped
  into tokens that are not followed or into native ether.
- Receipts are drawn from transactions someone else sent, so money that comes
  back from one's own swap or withdrawal is not sampled.
- For BNB only the transaction table is read, so failed transactions cannot be
  told apart and transfers made inside contract calls are missed.
- Hubs are found by counting counterparties, not from labels. Some large private
  accounts are counted as hubs and some small services are not.
- Cross-chain tracing follows three bridge protocols on three chains. Value that
  crosses by any other bridge ends at the bridge.
- The public-node window for Tron is short and ends at a different time from
  the AWS windows.
- A receipt taken late in a window has less time to move than one taken early,
  so the figures depend on the part of the window receipts are drawn from. This
  matters most for the short windows. On Polygon, drawing receipts from the
  whole day instead of its first quarter gives 93 per cent moved and 50 per cent
  making five moves for USDC (instead of 98 and 60), and 85 and 11 for USDT
  (instead of 90 and 21).
- Where the sender is stood in for by the first payer (see Data and Further
  chains), some receipts that the holder's own transaction brought back may be
  sampled, and some swaps missed.
- Native ether is not followed on Arbitrum and Base.
- A swap that returns several assets is split equally among them, whatever their
  values.
- A second, separately written program reproduced the figures for Bitcoin, Tron,
  the XRP asset of the XRP Ledger, Polygon and Avalanche. The RLUSD rows, the
  10,000-counterparty limit on the XRP Ledger, Ethereum, BNB, Arbitrum, Base,
  the other further chains (the five coins from Blockchair among them), the
  one-day history and the three-day run across chains have not been recomputed
  that way.

## Reproducing

    python3 -m unittest discover tests
    python3 run_real.py bitcoin --first 2026-12-01 --days 7
    python3 run_real.py ethereum --first 2026-12-01 --days 1 --name day
    python3 run_real.py ethereum --first 2026-12-01 --days 7 --no-rank
    python3 run_real.py bnb --first 2026-12-01 --days 7 --no-rank
    python3 run_real.py xrp --first 2026-12-01 --days 7 --no-rank
    python3 run_real.py arbitrum --first 2026-12-01 --days 7 --no-rank
    python3 run_real.py base --first 2026-12-01 --days 3 --no-rank
    python3 -m realflow.rpclogs tron --hours 72 --out scratch/tron.parquet
    python3 run_real.py tron --file scratch/tron.parquet --no-rank
    python3 run_cross.py --first 2026-12-01 --days 3 --child-load
    python3 -m realflow.blockchair litecoin dogecoin bitcoin-cash dash zcash --first 2026-12-01 --days 7 --out scratch/blockchair
    python3 run_real.py litecoin --first 2026-12-01 --days 7 --file scratch/blockchair --name more
    python3 -m realflow.rpclogs polygon --hours 24 --out scratch/polygon.parquet
    python3 run_real.py polygon --file scratch/polygon.parquet --no-rank --name more
    python3 run_real.py polygon --file scratch/polygon.parquet --no-rank --seed-share 1.0 --name seedall
    python3 run_real.py ton --first 2026-12-01 --days 1 --seed-share 0.25 --no-rank --name more
    python3 run_real.py ethereum --first 2018-12-01 --days 1 --seed-share 0.25 --no-rank --name hist2018
    python3 report_real.py --more
    python3 make_manifest.py --first 2026-12-01 --days 7 --chains bitcoin ethereum bnb arbitrum base xrp cross
    python3 report_real.py --figures

The manifest lists seven days of files for every table, including the event
tables of the run across chains, which reads only the first three.

Run it in the region of the data. A week of Ethereum is tens of gigabytes of
network traffic and tens of gigabytes of memory. The public-node windows are
relative to the time of the run, so their numbers cannot be reproduced exactly;
the fetched files' hashes are in the manifests.
