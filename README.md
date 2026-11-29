# DECA-style weight decompressor: RTL + golden model

INT4 + bitmap tiles in, dense BF16 tiles out. Bluespec RTL parameterised by
W (elements per chunk) and L (INT4 values dequantised per cycle), a bit-exact
Python golden model, a cycle-accurate Python twin of the RTL, the analytical
bubble model, and the sweep / synthesis / place-and-route / plot scripts for E1-E4, E6.

## Status (read this first)

| Piece | State |
|---|---|
| Python golden model, analytical model, cycle twin | tested: `make test` (69 tests), `make smoke` |
| Sweeps, plots, Yosys flow, stat parser | tested (Yosys 0.33, on stand-in Verilog) |
| Bluespec (`bsv/*.bsv`) | compiles with bsc 2026.01; Bluesim bit-exact and counter-exact (incl. latency counters) vs. the twin at all nine (W, L) points (20 Nov) |
| `setup_fedora.sh native`, OPT-125M download | untested (package names / network) |

The cycle twin (`python/deca/cyclesim.py`) mirrors `Decompressor.bsv` rule by
rule and passes every test, so the *design* is validated; what is unverified
is that the Bluespec text says the same thing. First job on Day 1:

    make sim W=8 L=8 && make smoke BACKEND=both

`BACKEND=both` runs Bluesim and the twin on the same tiles and stops at the
first output or counter difference.

## Setup

    Ubuntu:  ./setup/setup_ubuntu.sh
    Fedora:  ./setup/setup_fedora.sh        # Ubuntu 24.04 distrobox (recommended)
             ./setup/setup_fedora.sh native # build bsc from source instead

Use the distrobox on Fedora so both of you run the same bsc and Yosys; LUT
counts change between Yosys versions, so do the whole E4 sweep on one setup.
`NO_TORCH=1` skips torch/transformers for whoever does not run E2.

## Daily commands

    source .venv/bin/activate
    make test                         # golden + cycle-model tests
    make sim W=32 L=8                 # one Bluesim binary  -> build/W32_L8_D2/simTb
    make sims                         # all nine (W, L) points
    make smoke BACKEND=both           # the Nov bit-exact gate
    make e1 BACKEND=bluesim           # E1 -> results/results.csv
    PYTHONPATH=python python -m deca.real_weights --layer 5 --proj fc1 --density 0.5 0.3
    make e2 BACKEND=bluesim           # E2 on results/tiles_*.npz (clustered proxy if none)
    make synth-all                    # E4 -> results/synth.csv
    make e6-sims && make e6 BACKEND=both   # E6 output buffering, NOUT 1/2/3 -> results/results.csv
    make synth-buf SYNTH_CSV=build/synth_buf_all.csv   # area of NOUT 1/2/3 at the E6 points
    make smoke1 W=32 L=8 NOUT=1 BACKEND=both           # gate for a non-default buffer count
    make sims && make e3 BACKEND=both                  # E3 Roof-Surface regions -> results/results.csv
    make e6in-sims && make e6in BACKEND=both           # input buffering: memory latency x queue depth
    make fmax-all JOBS=4              # ECP5 place and route, all nine points -> results/fmax/fmax.csv
    make fmax W=16 L=16               # one point (needs yowasp-nextpnr-ecp5: pipx install yowasp-nextpnr-ecp5)
    make plots                        # plots 1-10 -> results/*.png

Every target also works with `BACKEND=cyclesim` (the default), so the Python
person is never blocked on the RTL.

## Layout

    bsv/DecaTypes.bsv      parameters, types, dequant LUT, crossbar, scale, aligner shifters
    bsv/CFFifo.bsv         conflict-free FIFO with explicit status (why: see file header)
    bsv/Decompressor.bsv   the three-stage pipeline + counters
    bsv/Tb.bsv             memory model (B bits/cycle), consumer model (T), CSV line
    python/deca/fmt.py     THE SPEC: format, quantiser, compressor, golden decompressor
    python/deca/model.py   binomial model, DECA Sec. 6.2 formula, exact counter, dispersion
    python/deca/cyclesim.py  cycle twin of Decompressor.bsv + Tb.bsv
    python/deca/vectors.py   hex files in, Bluesim stdout out
    python/deca/sweep.py     smoke / e1 / e2 / e6
    python/deca/real_weights.py  OPT-125M -> pruned, quantised tiles
    synth/                 Yosys script + per-block area parser
    synth/fmax/            ECP5 Fmax flow: 3-pin register harness, synth_ecp5 + nextpnr, report parser

## Spec decisions made in code (confirm on Day 1)

1. Nibble stream is padded to a 32-bit word at the end of every tile; the
   aligner drops the pad with the tile's last chunk.
2. Scaling: zero stays +0.0; exponent underflow gives signed zero; overflow
   gives signed max finite (0x7F7F / 0xFF7F). No subnormals, no NaN/Inf.
3. Quantiser: per row, scale 2^k with k = ceil(log2(max|w| / 7)); weights that
   round to 0 lose their bitmap bit. **Densities in every plot are measured
   after quantisation**, not the nominal pruning density.
4. A chunk with K nonzeros takes max(1, ceil(K/L)) cycles in `rl_front`.
5. L is DECA's dequant capacity Lq. DECA's 4-bit baseline is Lq = 32 (bubble-free).
6. B is in bits per cycle (cfg.hex), T = 16, memory latency is a start-up delay.
   R (cfg.hex[6]) = cycles the consumer holds the output buffer after accepting
   a tile: 0 copies it out at once (the default, as before), R = T reads it in
   place for its whole operation. The buffer is released in cycle accept + R.
   M (cfg.hex[7]) = memory latency per request. A request issued in cycle c
   is put into the input queue in cycle c + M. Like DECA's load queue, it is
   only issued when its slot is free: in flight + queued < DEPTH (the
   decompressor exposes bmCount / scCount / nzCount). M = 0 is the old model.
   The bandwidth credit is capped at max(B, 40 + 32 * NzWords) bits: at
   least one request of every stream, so a full nz group can be requested.
   It was 72 bits, which is the same for L <= 8. At L >= 16 it only changes
   runs with B < 168; E1, E2 and E6 all use B = 4096.
7. Counters: every `rl_front` cycle with tiles outstanding is exactly one of
   busy / in_empty / out_full; bubble is a subset of busy.
8. Latency, per tile, from three timestamps: tIn (first bitmap word accepted),
   tStart (first rl_front cycle of the tile's first chunk), tDone (tile written
   to the output buffer). The CSV reports
   - `lat_front` = tDone - tStart: decompression latency. Unstalled it equals
     the tile's rl_front cycles + 1 (`model.tile_latency_front`).
   - `lat_in` = tDone - tIn: adds the wait in the input queues.
   - `lat_out` = release (tileDeq) - tDone: how long a finished tile occupies
     the output buffer, including the consumer's hold time R. It is 1 when the
     consumer keeps up and R = 0.
   - `lat_first` = lat_in of tile 0 (cold start).
   lat_in starts when the first bitmap word reaches the input queue, so it
   excludes memory latency. Averages and maxima are per run. The counters add about 540 FFs (seven 32-bit
   registers and three small timestamp FIFOs) to the RTL;
   E4 numbers synthesised before 20 Nov don't include them.
9. Output buffering, `NOUT` (make) / `DECA_NOUT` (bsc), default 2:
   - 1: the assembly register is the output. The back end can't write the
     next tile until the consumer releases the current one.
   - 2: DECA's double buffering. Assemble one tile while the consumer holds the other.
   - 3+: extra finished tiles queue behind the assembly register.
   Builds go to `build/W.._L.._D.._O<n>` (no suffix for 2). Synthesis rows
   carry a `nout` column; the E4 plots use only NOUT = 2.

## If the first bsc run complains

- A numeric-type mismatch on `concat(t)` or `pack(ws)`: add an explicit
  intermediate with the size bsc reports, or `unpack(pack(...))`.
- "Rule ... conflicts" warnings in the `-show-schedule` output: there should
  be none; if one appears, some rule reads a FIFO status after its commit.
- RegFile load warnings: the hex files are padded to the full index range
  (4096 / 16384 / 4096 / 16 lines); check the binary ran in the run directory.
