#!/bin/sh
# End-to-end test of the C engines (POSIX system, C compiler, zlib, Python with numpy) on the first 10,000 blocks (heights 0..9,999).
#   tests/test_first_10k.sh BLOCKS_DIR [WORK_DIR]
# BLOCKS_DIR holds blk files with blocks 0..9,999 (a full node's blocks directory works). tests/data/blk00000.dat holds
# exactly these blocks in the node's file format, with no XOR key: tests/test_first_10k.sh tests/data
# Builds both engines, runs them to 9,999, and checks:
#   1. both engines print the same state digest, and it equals the expected one below;
#   2. ck_digest reads the same digest back from each engine's checkpoint;
#   3. store2 init + origin_mix count the same live outputs, runs and sats as the checkpoint;
#   4. the live total equals 10,000 x 50 BTC minus what subsidy_audit lists block by block.
# On macOS it also builds fifo_compact against CommonCrypto (-DUSE_COMMONCRYPTO) and checks it gives the same digest.
set -e
[ -n "$1" ] || { echo "usage: $0 BLOCKS_DIR [WORK_DIR]"; exit 2; }
B=$(cd "$1" && pwd); W=${2:-$(mktemp -d)}; S=$(cd "$(dirname "$0")/../engine" && pwd)
EXPECT=80e12550bcd736b3423665e4284dda63   # height 9,999: live_out 9494, runs 10021, live_tx 9489
mkdir -p "$W"; cd "$W"
cc -O2 -Wall -o fifo_compact "$S/fifo_compact.c" -lz
cc -O2 -Wall -o fifo_native "$S/fifo_native.c"
cc -O2 -Wall -o ck_digest "$S/ck_digest.c" -lz
cc -O2 -o test_sha256 "$S/test_sha256.c" && ./test_sha256
python3 "$S/chain_index.py" "$B" chain.bin chain.json
XOR=$(python3 -c "import json;print(json.load(open('chain.json'))['xor'])")
python3 "$S/srcmap.py" chain.json chain.bin srcmap.bin 9999
fail=0
dig() { python3 -c "import json,sys;r=[json.loads(l) for l in open(sys.argv[1]) if l.startswith('{')];r=[x for x in r if x.get('block')==9999][-1];print(r['digest'],r['live_out'],r['runs'],r['live_tx'])" "$1"; }
run() {  # name binary
  rm -rf "ck_$1"; mkdir "ck_$1"
  "./$2" --chain chain.bin --blocks "$B" --xor "$XOR" --last 9999 --ckpt "ck_$1" --rows-out "rows_$1.jsonl" > /dev/null
  set -- $1 $(dig "rows_$1.jsonl")
  echo "$1: digest $2 live_out $3 runs $4 live_tx $5"
  [ "$2" = "$EXPECT" ] || { echo "FAIL $1 digest"; fail=1; }
}
run compact fifo_compact
run native fifo_native
if [ "$(uname)" = Darwin ]; then
  cc -O2 -Wall -DUSE_COMMONCRYPTO -o fifo_compact_cc "$S/fifo_compact.c" -lz
  run compact_cc fifo_compact_cc
fi
for d in ck_compact ck_native ck_compact_cc; do
  [ -d "$d" ] || continue
  f=$(ls "$d"/ckpt_*9999.bin | head -1); ./ck_digest "$f" | tee -a ck.txt
  grep -q "digest $EXPECT value_mismatch 0" ck.txt || { echo "FAIL ck_digest $d"; fail=1; }
  : > ck.txt
done
rm -rf store; python3 "$S/store2.py" init "$(ls ck_compact/ckpt_*9999.bin | head -1)" store 4
python3 "$S/origin_mix.py" store srcmap.bin . | tee om.txt
grep -q -- "-> EQUAL" om.txt || { echo "FAIL origin_mix counts"; fail=1; }
python3 "$S/subsidy_audit.py" origin_src_9999.npy srcmap.bin 9999 | tee sa.txt
python3 -c "
import re,sys
om=open('om.txt').read(); sa=open('sa.txt').read()
issued=10000*5000000000
live=int(re.search(r'live outputs, \d+ runs, (\d+) sats', om).group(1))
short=round(float(re.search(r'total short: ([\d.]+) BTC', sa).group(1))*1e8)
print('issued %d, live %d, listed short %d -> %s' % (issued, live, short, 'EQUAL' if issued-live==short else 'DIFFERENT'))
sys.exit(0 if issued-live==short else 1)" || fail=1
# query: the engine (from its checkpoint) and the store give the same lines; srcblock maps every run to a block
CK=$(ls ck_compact/ckpt_*9999.bin | head -1)
./fifo_compact --chain chain.bin --blocks "$B" --xor "$XOR" --resume "$CK" --sample 300 > sample.txt
./fifo_compact --chain chain.bin --blocks "$B" --xor "$XOR" --resume "$CK" --query sample.txt > q_engine.jsonl
python3 "$S/store2.py" query store sample.txt > q_store.jsonl
echo "query: $(wc -l < sample.txt) outputs, $(grep -c '"live": true' q_store.jsonl) live in the store"
[ -s q_store.jsonl ] && cmp q_engine.jsonl q_store.jsonl && echo "query lines identical" || { echo "FAIL query"; fail=1; }
python3 "$S/srcblock.py" srcmap.bin < q_store.jsonl > q_at.jsonl
grep -q null q_at.jsonl && { echo "FAIL srcblock: a run with no block"; fail=1; } || echo "srcblock: every run has a block"
# export and convert: the store written back out as one checkpoint has the same digest, in either shard format
for fmt in gz p; do
  python3 "$S/store2.py" convert store $fmt > /dev/null
  python3 "$S/store2.py" export store exp_$fmt.ck
  ./ck_digest exp_$fmt.ck | grep -q "digest $EXPECT value_mismatch 0" && echo "export ($fmt shards): digest $EXPECT" \
    || { echo "FAIL export $fmt"; fail=1; }
done
[ $fail = 0 ] && echo "ALL OK" || { echo "SOME FAILED"; exit 1; }
