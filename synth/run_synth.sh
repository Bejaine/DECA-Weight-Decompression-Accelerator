#!/usr/bin/env bash
# Synthesise one (W, L) point with Yosys and append per-block area to
# results/synth.csv.   synth/run_synth.sh W L [DEPTH] [NOUT] [DEQ] [EXP] [FE]
#
# Two passes over the same Verilog:
#   area : synth_xilinx (7-series LUT6/FDRE/CARRY4), hierarchy kept, so each
#          (* noinline *) block is its own module in the report.
#   depth: generic flatten + abc -lut 6, then `ltp -noff` = LUT levels on the
#          longest register-to-register path (a proxy for Fmax), and `check`
#          to catch any REAL combinational loop. Running ltp on the Xilinx
#          netlist does not work: it doesn't treat FDRE cells as registers and
#          reports every counter as a "loop".
set -euo pipefail
W=${1:?W}; L=${2:?L}; DEPTH=${3:-2}; NOUT=${4:-2}; DEQ=${5:-0}; EXP=${6:-0}; FE=${7:-0}
ROOT=$(cd "$(dirname "$0")/.." && pwd)
B="$ROOT/build/W${W}_L${L}_D${DEPTH}"; [ "$NOUT" = 2 ] || B="${B}_O${NOUT}"; [ "$DEQ" = 1 ] && B="${B}_LUT"; [ "$EXP" = 1 ] && B="${B}_BF"; [ "$FE" = 1 ] && B="${B}_FE"; [ "$FE" = 2 ] && B="${B}_FE2"
V="$B/verilog"
[ -f "$V/mkDecompressor.v" ] || { echo "missing $V/mkDecompressor.v - run: make verilog W=$W L=$L"; exit 1; }
mkdir -p "$B/synth" "$ROOT/results"
SRCS=$(ls "$V"/mkDecompressor.v "$V"/module_*.v | tr '\n' ' ')

cat > "$B/synth/area.ys" <<YS
read_verilog -sv $SRCS
synth_xilinx -top mkDecompressor -noiopad
tee -o $B/synth/stat.json stat -json
YS
cat > "$B/synth/flat.ys" <<YS
read_verilog -sv $SRCS
synth_xilinx -top mkDecompressor -noiopad -flatten
tee -o $B/synth/flat.json stat -json
YS
cat > "$B/synth/depth.ys" <<YS
read_verilog -sv $SRCS
synth -top mkDecompressor -flatten
abc -lut 6
opt_clean
tee -o $B/synth/check.txt check
tee -o $B/synth/ltp.txt ltp -noff
YS
ts() { date +%H:%M:%S; }
echo "[$(ts)] W=$W L=$L area pass  (progress: tail -f $B/synth/area.log)"
t0=$SECONDS; yosys -q -l "$B/synth/area.log"  "$B/synth/area.ys"
echo "[$(ts)] W=$W L=$L area done in $((SECONDS - t0)) s; depth pass"
t0=$SECONDS; yosys -q -l "$B/synth/depth.log" "$B/synth/depth.ys"
echo "[$(ts)] W=$W L=$L depth done in $((SECONDS - t0)) s; flat pass"
t0=$SECONDS; yosys -q -l "$B/synth/flat.log"  "$B/synth/flat.ys"
echo "[$(ts)] W=$W L=$L flat done in $((SECONDS - t0)) s"
if grep -qi "found logic loop" "$B/synth/check.txt"; then
  echo "!! W=$W L=$L: REAL combinational loop, see $B/synth/check.txt"
fi
# per-point rows; `make synth-merge` gathers them into results/synth.csv
# (separate files so parallel runs never write the same CSV)
rm -f "$B/synth/rows.csv"
python3 "$ROOT/synth/parse_stat.py" "$W" "$L" "$B/synth/stat.json" "$B/synth/ltp.txt" "$B/synth/rows.csv" "$B/synth/flat.json" "$NOUT" "$DEQ" "$EXP" "$FE"
