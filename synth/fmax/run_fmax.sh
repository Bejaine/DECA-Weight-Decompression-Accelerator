#!/usr/bin/env bash
# Place and route one design point on a Lattice ECP5 and record its Fmax.
#   synth/fmax/run_fmax.sh W L [DEPTH] [NOUT] [SEED] [EXP] [FE]
# Needs `make verilog W=.. L=.. [DEPTH=..] [NOUT=..]` first.
#
# Flow (open source, YoWASP builds): Yosys synth_ecp5 -> nextpnr-ecp5 on an
# LFE5U-85F (CABGA381, speed grade 6), unconstrained pins, target 100 MHz
# (only steers the placer; the achieved Fmax is what we record).
# The decompressor sits in a 3-pin harness (gen_harness.py) so every path is
# register-to-register. Results: build/<point>/fmax/rows.csv and report.json.
set -euo pipefail
W=${1:?W}; L=${2:?L}; DEPTH=${3:-2}; NOUT=${4:-2}; SEED=${5:-1}; EXP=${6:-0}; FE=${7:-0}
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
B="$ROOT/build/W${W}_L${L}_D${DEPTH}"; [ "$NOUT" = 2 ] || B="${B}_O${NOUT}"; [ "$EXP" = 1 ] && B="${B}_BF"; [ "$FE" = 1 ] && B="${B}_FE"; [ "$FE" = 2 ] && B="${B}_FE2"
V="$B/verilog"; F="$B/fmax"
# seed 1 keeps the original directory; other seeds get fmax_s<SEED> and reuse
# seed 1's synthesised netlist (synthesis does not depend on the seed)
[ "$SEED" = 1 ] || F="$B/fmax_s$SEED"
[ -f "$V/mkDecompressor.v" ] || { echo "missing $V/mkDecompressor.v - run: make verilog W=$W L=$L DEPTH=$DEPTH NOUT=$NOUT"; exit 1; }
YOSYS=${YOSYS:-yosys}
NEXTPNR=${NEXTPNR:-yowasp-nextpnr-ecp5}
mkdir -p "$F"
python3 "$ROOT/synth/fmax/gen_harness.py" "$V/mkDecompressor.v" "$F/fmax_top.v"
SRCS=$(ls "$V"/mkDecompressor.v "$V"/module_*.v | tr '\n' ' ')
cat > "$F/ecp5.ys" <<YS
read_verilog -sv $SRCS $F/fmax_top.v
synth_ecp5 -top fmax_top -json $F/fmax_top.json
tee -o $F/stat.txt stat
YS
ts() { date +%H:%M:%S; }
if [ "$SEED" != 1 ] && [ -f "$B/fmax/fmax_top.json" ]; then
  cp "$B/fmax/fmax_top.json" "$B/fmax/stat.txt" "$F/"
  echo "[$(ts)] W=$W L=$L D=$DEPTH NOUT=$NOUT seed=$SEED: reusing seed-1 netlist; nextpnr  (log: $F/nextpnr.log)"
else
  echo "[$(ts)] W=$W L=$L D=$DEPTH NOUT=$NOUT: synth_ecp5  (log: $F/yosys.log)"
  t0=$SECONDS; $YOSYS -q -l "$F/yosys.log" "$F/ecp5.ys"
  echo "[$(ts)] W=$W L=$L D=$DEPTH NOUT=$NOUT: synth done in $((SECONDS - t0)) s; nextpnr  (log: $F/nextpnr.log)"
fi
t0=$SECONDS
$NEXTPNR --85k --package CABGA381 --speed 6 --json "$F/fmax_top.json" --lpf-allow-unconstrained \
         --freq 100 --timing-allow-fail --seed "$SEED" --report "$F/report.json" \
         --log "$F/nextpnr.log" -q
echo "[$(ts)] W=$W L=$L D=$DEPTH NOUT=$NOUT: nextpnr done in $((SECONDS - t0)) s"
rm -f "$F/rows.csv"
python3 "$ROOT/synth/fmax/parse_fmax.py" "$W" "$L" "$DEPTH" "$NOUT" "$SEED" "$F" "$EXP" "$FE"
