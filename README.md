# DECA-style weight decompressor: RTL + golden model

INT4 + bitmap tiles in, dense BF16 tiles out. Bluespec RTL parameterised by
W (elements per chunk) and L (INT4 values dequantised per cycle), a bit-exact
Python golden model, a cycle-accurate Python twin of the RTL, the analytical
bubble model, and the sweep / synthesis / place-and-route / plot scripts for
experiments E1-E4, E6 and E6in.

## Status

| Piece | State |
|---|---|
| Python golden model, analytical model, cycle twin | `make test`: 75 tests pass |
| Bluespec (`bsv/*.bsv`) | Compiles with bsc 2026.01, no warnings. Bluesim is bit-exact and counter-exact (incl. latency counters) vs. the twin at all nine (W, L) points |
| Experiments E1, E2, E3, E6, E6in | All rerun with `BACKEND=both` (Bluesim and twin agree on every run) from a clean clone, 2 Dec |
| E4 area | Resynthesised on the current RTL (with counters) with Yosys 0.68, 2 Dec: `results/synth.csv` |
| E4 Fmax | ECP5, nextpnr-ecp5 0.11.1, current RTL: `results/fmax/fmax.csv`; seeds 1-5 in `fmax_seeds_summary.csv` |
| E2 real weights | 18 OPT-125M tile sets committed as `results/tiles_*.npz`, so E2 reruns without a download |
| E5 loadable dequant table | `results/e5/`: ~85 LUTs per lane vs. 6 hard-wired |
| WP2 butterfly expand network | `EXP=1`: bit-exact at all nine points; area and Fmax in `results/wp2/` |
| Front-end precompute | `FE=1` or `FE=2` (with `EXP=1`): bit-exact at all nine points; W32/L32 32 -> 44 MHz, 1397 Mw/s (`results/wp2/README.md`) |

## Setup

    Ubuntu:  ./setup/setup_ubuntu.sh
    Fedora:  ./setup/setup_fedora.sh        # Ubuntu 24.04 distrobox (recommended)
             ./setup/setup_fedora.sh native # build bsc from source instead

Use the distrobox on Fedora so both of you run the same bsc and Yosys.
`NO_TORCH=1` skips torch/transformers for whoever does not run E2.

**Yosys version matters.** LUT counts change by up to about 35% per block
between Yosys releases. Ubuntu's packaged Yosys is 0.33; every result here uses
Yosys 0.68 and nextpnr-ecp5 0.11.1 from YoWASP. Once, inside the venv:

    pip install "yowasp-yosys==0.68.*" "yowasp-nextpnr-ecp5==0.11.1.*"
    mkdir -p ~/tools/bin
    printf '#!/bin/sh\nexec %s/.venv/bin/yowasp-yosys "$@"\n' "$PWD" > ~/tools/bin/yosys
    chmod +x ~/tools/bin/yosys

Every session:

    distrobox enter deca                     # Fedora only
    cd <repo> && source .venv/bin/activate
    export PATH=~/tools/bin:$PATH
    yosys -V                                 # must say 0.68

## Reproduce everything

    make test                                # 69 passed
    make sims                                # nine Bluesim binaries
    make smoke BACKEND=both                  # bit-exact gate: 9 x PASS

    # E4 area (about 15 min with JOBS=4)
    rm -f build/*/synth/rows.csv
    make synth-all JOBS=4                    # nine (W, L) points -> results/synth.csv
    make synth-buf JOBS=4                    # NOUT 1/2/3 at the E6 points, merged into the same CSV
    cp results/synth.csv results/yosys-0.68/synth.csv

    # Simulation experiments (start from an empty results/results.csv: sweeps append)
    make e6-sims && make e6in-sims
    make e1 BACKEND=both
    make e2 BACKEND=both                     # uses results/tiles_*.npz
    make e3 BACKEND=both
    make e6 BACKEND=both
    make e6in BACKEND=both

    # Fmax (optional, about 1 h with JOBS=9; W=32, L=32 alone takes about an hour)
    make fmax-all JOBS=9
    make fmax-seeds JOBS=4                   # seeds 2-5 per point -> results/fmax/fmax_seeds.csv + fmax_seeds_summary.csv

    # E5: loadable dequant table (DECA's LUT array) vs. hard-wired INT4
    make e5 JOBS=3                           # -> results/e5/synth_deq1.csv, results/e5/e5.csv
    make e5-sims && make smoke DEQ=1 BACKEND=both   # loadable build is bit-exact too

    # WP2: inverse-butterfly expand network vs. the W x W crossbar
    make wp2-sims && make smoke EXP=1 BACKEND=both   # bit-exact gate
    make wp2 JOBS=3                          # area -> results/wp2/area.csv
    make wp2-fmax JOBS=4                     # ECP5 Fmax, seeds 1-5 -> results/wp2/fmax_bfly.csv
    make wp2-fe-synth FE=2 JOBS=3            # front-end precompute area -> results/wp2/synth_exp1_fe2.csv
    make wp2-fmax FE=2 JOBS=4                # ... and Fmax -> results/wp2/fmax_bfly_fe2.csv

    make plots

To regenerate the E2 tiles from OPT-125M (about 250 MB download):

    PYTHONPATH=python python -m deca.real_weights --layer 0 5 11 --proj fc1 q_proj --density 0.3 0.5 0.7

## Single commands

    make sim W=32 L=8                 # one Bluesim binary -> build/W32_L8_D2/simTb
    make smoke1 W=32 L=8 NOUT=1 BACKEND=both   # gate for one point / buffer count
    make verilog W=32 L=8             # Verilog for synthesis
    make synth W=32 L=8               # one synthesis point
    make fmax W=16 L=16               # one place-and-route point
    make sim W=32 L=8 DEQ=1           # loadable-table build -> build/W32_L8_D2_LUT/simTb
    make sim W=32 L=8 EXP=1           # butterfly expand build -> build/W32_L8_D2_BF/simTb
    make sim W=32 L=8 EXP=1 FE=2      # + precomputed chunk plans -> build/W32_L8_D2_BF_FE2/simTb

Compile-time knobs: `W`, `L`, `DEPTH` (input queues), `NOUT` (output tile
buffers, 1-3), `DEQ` (0 hard-wired INT4, 1 loadable 16-entry table), `EXP` (0 W x W
crossbar, 1 inverse butterfly), `FE` (0 popcount in `rl_front`, 1 chunk popcounts
precomputed at `putBitmap`, 2 per-chunk last/take plans precomputed). For the
clusters see `slurm/README.md` and `setup/setup_cluster.sh`.

Every simulation target also works with `BACKEND=cyclesim` (the default), which
needs no Bluespec, and with `BACKEND=bluesim`.

## Layout

    bsv/DecaTypes.bsv      parameters, types, dequant LUT, crossbar + butterfly expand, scale, aligner shifters
    bsv/CFFifo.bsv         conflict-free FIFO with explicit status (why: see file header)
    bsv/Decompressor.bsv   the three-stage pipeline + counters
    bsv/Tb.bsv             memory model (B bits/cycle, latency M), consumer model (T, R), CSV line
    python/deca/fmt.py     THE SPEC: format, quantiser, compressor, golden decompressor
    python/deca/model.py   binomial model, DECA Sec. 6.2 formula, Roof-Surface + latency term,
                           exact counter, dispersion, beta-binomial
    python/deca/cyclesim.py  cycle twin of Decompressor.bsv + Tb.bsv
    python/deca/vectors.py   hex files in, Bluesim stdout out
    python/deca/sweep.py     smoke / e1 / e2 / e3 / e6 / e6in
    python/deca/real_weights.py  OPT-125M -> pruned, quantised tiles
    python/deca/plots.py     plots 1-10
    synth/                 Yosys script + per-block area parser
    synth/fmax/            ECP5 Fmax flow: 3-pin register harness, synth_ecp5 + nextpnr, report parser
    python/deca/e5.py      E5 table: loadable vs. hard-wired dequantiser area
    python/deca/bfly.py    butterfly expand network: derivation + reference model (tests/test_bfly.py)
    python/deca/wp2.py     WP2 table: butterfly vs. crossbar area
    python/deca/fmax_seeds.py  Fmax mean/std over place-and-route seeds
    slurm/                 SLURM array jobs (Fmax seeds, synthesis) for the Ada / Turing clusters
    results/               results.csv, synth.csv, fmax/, yosys-0.68/, tiles_*.npz, plots

## Spec decisions made in code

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
   a tile: 0 copies it out at once (the default), R = T reads it in
   place for its whole operation. The buffer is released in cycle accept + R.
   M (cfg.hex[7]) = memory latency per request. A request issued in cycle c
   is put into the input queue in cycle c + M. It is only issued when its
   queue slot is free: in flight + queued < DEPTH (the decompressor exposes
   bmCount / scCount / nzCount). M = 0 means no per-request latency.
   The bandwidth credit is capped at max(B, 40 + 32 * NzWords) bits: at
   least one request of every stream, so a full nz group can be requested.
   At L >= 16 this only changes runs with B < 168; E1, E2 and E6 all use B = 4096.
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
   excludes memory latency. Averages and maxima are per run. The counters add
   about 570 FFs (seven 32-bit registers and three small timestamp FIFOs);
   all area and Fmax numbers in `results/` include them.
9. Output buffering, `NOUT` (make) / `DECA_NOUT` (bsc), default 2:
   - 1: the assembly register is the output. The back end can't write the
     next tile until the consumer releases the current one.
   - 2: DECA's double buffering. Assemble one tile while the consumer holds the other.
   - 3+: extra finished tiles queue behind the assembly register.
   Builds go to `build/W.._L.._D.._O<n>` (no suffix for 2). Synthesis rows
   carry a `nout` column; the E4 plots use only NOUT = 2.

## Troubleshooting

- `simTb: bluetcl: not found` or `libtcl8.6.so` missing: put bsc's `bin` on
  PATH and install Tcl 8.6 (`tcl` on Ubuntu).
- Area numbers differ from `results/`: check `yosys -V` says 0.68.
- A numeric-type mismatch on `concat(t)` or `pack(ws)`: add an explicit
  intermediate with the size bsc reports, or `unpack(pack(...))`.
- "Rule ... conflicts" warnings in the `-show-schedule` output: there should
  be none; if one appears, some rule reads a FIFO status after its commit.
- RegFile load warnings: the hex files are padded to the full index range
  (4096 / 16384 / 4096 / 16 lines); check the binary ran in the run directory.
