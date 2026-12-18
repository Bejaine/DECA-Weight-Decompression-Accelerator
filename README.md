# DECA-RTL: An Open RTL Implementation of a Near-Core LLM Weight Decompressor

A parameterised, verified Bluespec implementation of the decompression pipeline
described in [DECA: A Near-Core LLM Decompression Accelerator Grounded on a 3D
Roofline Model](https://arxiv.org/abs/2505.19349) (Gerogiannis et al.). The design
takes compressed weight tiles (sparse bitmap + INT4 values + per row scales) and
turns them into dense BF16 tiles for a matrix engine.

The repository includes:

- the RTL;
- a bit-exact Python reference model;
- a cycle-accurate Python twin of the RTL;
- the analytical performance models;
- the scripts behind every experiment: simulation sweeps, synthesis, FPGA place
  and route, and plots.

All results in this README can be reproduced from the repository with open-source
tools.

---

## Contents

- [Motivation](#motivation)
- [What this project contributes](#what-this-project-contributes)
- [Compressed tile format](#compressed-tile-format)
- [Architecture](#architecture)
- [Verification](#verification)
- [Key results](#key-results)
- [Design options](#design-options)
- [Quick start](#quick-start)
- [Repository layout](#repository-layout)
- [Project status](#project-status)
- [Setup in detail](#setup-in-detail)
- [Reproduce everything](#reproduce-everything)
- [Spec decisions made in code](#spec-decisions-made-in-code)
- [Troubleshooting](#troubleshooting)
- [Reference](#reference)

---

## Motivation

LLM token generation (decode) is memory-bound: for every token, each weight
has to be read from memory, and the arithmetic per weight is small. Pruning (removing
weights) and quantisation (storing them in 4 or 8 bits) cut the bytes moved
per token. The matrix engine of a CPU, however, such as Intel AMX, needs dense
BF16 tiles. Something has to expand the compressed weights back to dense form
quickly enough that the matrix engine never waits.

DECA places a small decompression unit next to each core. It works in three steps:

1. **Dequantise** the packed low-bit values with lookup tables, L values per
   cycle.
2. **Expand**: put each value back in its original position according to the
   sparsity bitmap and insert zeros elsewhere. This uses a prefix sum and a
   W x W crossbar.
3. **Scale** each value by its group scale.

DECA's choices (W = 32 output elements per step, L lookups per cycle) come from
two analytical models:

- a *Roof-Surface* model: throughput is the minimum of the memory, decompression
  and matrix-engine rates;
- a *binomial bubble* model: the number of nonzeros in each window is assumed to
  be binomially distributed.

**DECA was evaluated in simulation, not built as hardware.** Its area comes from
CACTI and scaled literature figures. It assumes every stage closes timing in one
cycle at 2.5 GHz, and its bubble model assumes uniformly scattered nonzeros. This
project asks three questions that only hardware can answer:

1. What does the design cost in area and clock rate once it is synthesised and
   placed and routed?
2. Does the analytical throughput model predict the cycle-accurate hardware?
3. Does the model still hold for real pruned LLM weights, whose nonzeros are not
   uniformly scattered?

## What this project contributes

- **An open RTL implementation of a DECA-style decompressor.**
  - It is parameterised in datapath width W and dequantisation rate L.
  - It is checked bit-exact (outputs) and counter-exact (every stall and latency
    counter) against a Python twin.
- **A validation of DECA's models on real hardware and real weights.**
  - The Roof-Surface model is accurate when memory has no latency. It is 5.5x
    optimistic once memory latency is present; a Little's-law term fixes most
    of the gap.
  - On real pruned weights (OPT-125M), the binomial bubble model is off by up
    to 16%; a beta-binomial model corrects it.
- **Synthesis and FPGA timing results** that DECA's simulation could not provide.
  The W x W expand crossbar dominates area at W = 32. It is also the critical
  path: W = 32 clocks 2.3x slower than W = 16 on an ECP5 FPGA.
- **An O(W log W) expand network.**
  - Zero insertion is the bit-deposit operation (x86 `PDEP`). An inverse butterfly
    network, controlled by prefix popcounts, computes it exactly.
  - At W = 32, the expand block is 3.5x smaller and the whole design 39-45%
    smaller.
  - Fmax rises 2.3-2.6x.
  - With a re-timed front end, W32/L32 delivers 2.7x the throughput of the best
    crossbar design.

## Compressed tile format

The output tile is 16 x 32 = 512 BF16 elements, the size of an AMX tile. The
compressed tile has three streams, each read from its own input queue:

| Stream | Contents | Size per tile |
|---|---|---|
| Bitmap | 1 bit per element: 1 = nonzero. Word *w*, bit *j* is element 32*w* + *j*. | 16 x 32-bit words |
| Nonzeros | INT4 two's complement values in element order, 8 per 32-bit word, padded to a word boundary at the end of each tile. | 0-64 words |
| Scales | One 8-bit exponent per row of 32 elements: scale = 2^(e - 127), as in the MX formats. | 16 bytes |

Power-of-two scales turn the multiply into an add on the BF16 exponent field, so
the scaling stage needs no multiplier. The format is defined once, in
[`python/deca/fmt.py`](python/deca/fmt.py), together with the compressor and the
golden decompressor. The RTL matches it bit for bit.

## Architecture

```mermaid
flowchart LR
    subgraph IN["Input queues"]
        BM["bitmap words"]
        SC["scale bytes"]
        NZ["INT4 nonzero words"]
    end
    subgraph FRONT["rl_front"]
        AL["aligner<br/>(funnel shift)"]
        DQ["dequantise<br/>L lanes / cycle"]
        SD["SD register<br/>(packed chunk)"]
    end
    subgraph EXP["rl_expand"]
        X["zero insertion<br/>crossbar or butterfly"]
    end
    subgraph SCL["rl_scale"]
        S["exponent add"]
        A["tile assembly"]
    end
    BM --> FRONT
    NZ --> AL --> DQ --> SD
    SD -- expQ --> X -- sclQ --> S --> A
    SC --> SCL
    A -- "NOUT tile buffers" --> C["consumer<br/>(matrix engine model)"]
```

The tile is processed as 512 / W chunks of W elements. The pipeline has three
rules (Bluespec's unit of hardware behaviour), connected by FIFOs:

- **`rl_front`**:
  1. reads the chunk's bitmap slice;
  2. pulls that many INT4 values off the packed stream through an aligner;
  3. dequantises up to L of them per cycle into the SD register.

  A chunk with K nonzeros takes `max(1, ceil(K / L))` cycles. The cycles after
  the first are **bubbles**: the pipeline is busy, but no chunk comes out.
- **`rl_expand`** scatters the K packed values to the positions of the set
  bits in the mask and writes zeros elsewhere. It has two implementations:
  - the W x W crossbar described in DECA (`EXP=0`);
  - an inverse butterfly network with lg W stages (`EXP=1`).
- **`rl_scale`** adds the row's scale exponent to each element. It
  flushes underflow to signed zero, saturates overflow, and assembles the
  512-element tile into one of `NOUT` output buffers. Two buffers (the default)
  is DECA's double buffering.

Every `rl_front` cycle with tiles outstanding is counted as exactly one of
*busy*, *input-empty* or *output-full*; *bubble* is a subset of *busy*. Each tile
also gets per-tile latency timestamps. These counters let each run be labelled
memory-bound, decompression-bound or consumer-bound, as in the Roof-Surface model.

The testbench (`bsv/Tb.bsv`) models:

- memory with B bits per cycle of bandwidth and M cycles of per-request latency,
  with load-queue-style slot reservation;
- a consumer that accepts a tile and then stays busy for T cycles (T = 16
  mimics AMX), optionally holding the output buffer for R cycles.

## Verification

Correctness is enforced at three levels:

1. **Golden model.** [`fmt.py`](python/deca/fmt.py) is the executable spec.
   It includes a compressor, a reference decompressor and 12 hand-made edge-case
   tiles: empty, full, saturating scales, pad words and others.
2. **Cycle twin.** [`cyclesim.py`](python/deca/cyclesim.py) is a line-by-line
   Python copy of `Decompressor.bsv` and `Tb.bsv`. It runs without Bluespec, so
   the large sweeps are fast and run anywhere.
3. **Lock-step gate.** `make smoke BACKEND=both` runs Bluesim and the twin on the
   same vectors at all nine (W, L) points, each with six memory and consumer
   settings. It fails on any difference in output bits *or* in any counter. Every
   design variant (`DEQ`, `EXP`, `FE`) passes this gate. Deliberately breaking
   the hardware, for example with a wrong butterfly switch or an all-zero
   dequant table, makes it fail.

`make test` runs 75 unit tests: the format, the models, the twin, and an
exhaustive check of the butterfly network against the crossbar for W <= 16.

## Key results

Experiments E1-E6 are numbered as in the project plan. All area numbers are Yosys
0.68 LUTs; all Fmax numbers are a Lattice ECP5-85F with nextpnr-ecp5 0.11.1,
averaged over 5 place-and-route seeds unless noted otherwise.

| Experiment | Question | Result |
|---|---|---|
| E1: bubble model vs. RTL | Does the hardware stall only where the model says? | Yes. The measured cycles per tile match the exact bubble count to within 5e-5 cycles, plus about 5 fill cycles per run. |
| E2: real weights | Does the binomial bubble model hold on pruned OPT-125M? | No. Nonzeros cluster: the per-chunk variance is 1.3-5.7x the binomial value. The model is off by up to +16%. A beta-binomial model brings this to about 1% (worst 6.6%). |
| E3: Roof-Surface model | Does max(memory, decompression, matrix) predict throughput? | Within 0.9% when memory has no latency. With 20-cycle latency and 2-entry queues, the hardware is 5.5x slower than predicted (median). A Little's-law term brings the median error to +0.1%. |
| E4: area and Fmax | What does the design cost? | At W = 32, the crossbar is 55-63% of the LUTs and the critical path (66-73 ns). W16/L16 (509 Mw/s) beats W32/L32 (451 Mw/s) on wall-clock throughput. |
| E5: loadable dequant table | What does format flexibility cost? | About 85 LUTs per lane, against 6 for hard-wired INT4. That is 13.9% of the design at W32/L32; DECA estimates 22%. |
| E6: output buffering | Is double buffering needed? | When the consumer reads the tile in place, two buffers give up to 1.8x the throughput of one. A third buffer adds almost nothing and costs about 8k LUTs. |
| E6in: input buffering | How deep must the input queues be? | About M + 2 entries to hide M cycles of memory latency, as Little's law predicts. |
| WP2: butterfly expand | Can zero insertion be cheaper than W x W? | Expand block 3.5x smaller at W = 32; Fmax 14 -> 32-38 MHz. |
| Front-end precompute | Remove the next critical path | W = 32 Fmax 32-38 -> 44-49 MHz, with no LUT cost above noise. |

Throughput of the main design points on ECP5, in millions of output weights per
second (Mw/s). Throughput = 512 weights per tile x Fmax / cycles per tile. W32/L32
runs one chunk per cycle, so its throughput does not depend on density:

| Design | W / L | LUTs (decompressor) | Fmax (MHz) | Mw/s |
|---|---|---|---|---|
| Crossbar (DECA as described) | 16 / 16 | 6,580 | 31.8 | 509 |
| Crossbar (DECA as described) | 32 / 32 | 16,133 | 14.1 | 451 |
| Butterfly expand | 32 / 32 | 9,844 | 32.4 | 1,034 |
| Butterfly + front-end precompute | 32 / 32 | 9,326 | 43.7 | **1,397** |

<table>
  <tr>
    <td><img src="results/plot2_e2_real_vs_uniform.png" alt="E2: bubbles on real vs. uniform weights" width="420"></td>
    <td><img src="results/plot8_e3_model_accuracy.png" alt="E3: Roof-Surface model accuracy" width="420"></td>
  </tr>
  <tr>
    <td align="center"><sub>E2: on real pruned weights the binomial model is off by up to 16%; the beta-binomial model predicts the error</sub></td>
    <td align="center"><sub>E3: measured vs. Roof-Surface model, without and with the latency term</sub></td>
  </tr>
  <tr>
    <td><img src="results/plot3_e4_luts_by_block.png" alt="E4: LUTs by block" width="420"></td>
    <td><img src="results/plot10_fmax_throughput.png" alt="E4: Fmax and throughput" width="420"></td>
  </tr>
  <tr>
    <td align="center"><sub>E4: LUTs per block (crossbar design)</sub></td>
    <td align="center"><sub>E4: Fmax and delivered throughput (crossbar design)</sub></td>
  </tr>
</table>

Each experiment has its own write-up:

- Fmax: [`results/fmax/README.md`](results/fmax/README.md)
- E5: [`results/e5/README.md`](results/e5/README.md)
- WP2 and the front end: [`results/wp2/README.md`](results/wp2/README.md)

**Scope.** The FPGA numbers show relative cost and where the critical path is.
They do not predict ASIC behaviour at 2.5 GHz; an ASAP7 flow is planned
(see [Project status](#project-status)).

## Design options

Everything is configured at compile time through `make` variables:

| Knob | Values | Meaning |
|---|---|---|
| `W` | 8, 16, 32 | Elements per chunk (output width of one pipeline step) |
| `L` | 4 ... W | INT4 values dequantised per cycle. This is DECA's Lq; DECA's 4-bit baseline is W = 32, Lq = 32. |
| `DEPTH` | 2 (default) ... 64 | Input queue depth |
| `NOUT` | 1, 2 (default), 3 | Output tile buffers |
| `DEQ` | 0 (default), 1 | Hard-wired INT4 dequantiser, or a loadable 16-entry BF16 table as in DECA |
| `EXP` | 0 (default), 1 | W x W crossbar, or inverse butterfly expand network |
| `FE` | 0 (default), 1, 2 | Front end: popcount in `rl_front`; chunk popcounts precomputed at enqueue; per-chunk last/take plans precomputed |

The defaults reproduce the design as DECA describes it. The fastest
configuration found so far is `EXP=1 FE=2`.

Run-time settings are set per simulation in `cfg.hex`:

- B: memory bandwidth, in bits per cycle;
- M: memory latency per request, in cycles;
- T: consumer period, in cycles per tile;
- R: how long the consumer holds the output buffer, in cycles.

## Quick start

The Python side (golden model, twin, models) needs only Python 3 with numpy,
matplotlib and pytest, which the setup script installs in `.venv`:

```bash
./setup/setup_ubuntu.sh          # or ./setup/setup_fedora.sh; NO_TORCH=1 skips torch
source .venv/bin/activate
```

```bash
make test                        # 75 unit tests
```

```bash
make smoke                       # cycle twin, all nine (W, L) points
```

With Bluespec (`bsc`) installed, compare the RTL against the twin and generate
Verilog:

```bash
make sims && make smoke BACKEND=both
```

```bash
make verilog W=32 L=32 EXP=1 FE=2
```

See [Setup in detail](#setup-in-detail) for the exact tool versions used for
the published numbers.

## Repository layout

```
bsv/
  DecaTypes.bsv        parameters, types, dequantiser, crossbar and butterfly expand,
                       scaling, aligner shifters, front-end precompute
  Decompressor.bsv     the three-stage pipeline, stall and latency counters
  CFFifo.bsv           conflict-free FIFO with explicit status (rationale in the header)
  Tb.bsv               memory model (B bits/cycle, latency M), consumer model (T, R), CSV output
python/deca/
  fmt.py               THE SPEC: format, quantiser, compressor, golden decompressor
  model.py             binomial model, DECA Sec. 6.2 formula, Roof-Surface + latency term,
                       exact counter, dispersion, beta-binomial
  cyclesim.py          cycle twin of Decompressor.bsv + Tb.bsv
  bfly.py              butterfly expand network: derivation + reference model
  vectors.py           hex files in, Bluesim stdout out
  sweep.py             smoke / e1 / e2 / e3 / e6 / e6in sweeps
  real_weights.py      OPT-125M -> pruned, quantised tiles
  e5.py, wp2.py        E5 and WP2 area tables
  fmax_seeds.py        Fmax mean/std over place-and-route seeds
  plots.py             plots 1-10
tests/                 unit tests (pytest)
synth/                 Yosys script and per-block area parser
synth/fmax/            ECP5 Fmax flow: 3-pin register harness, synth_ecp5 + nextpnr, report parser
slurm/                 SLURM array jobs for cluster sweeps (see slurm/README.md)
setup/                 environment setup for Ubuntu, Fedora and clusters
results/               CSVs, plots, OPT-125M tile sets, per-experiment READMEs
```

---

## Project status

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

Planned next:

- W = 64: needs two bitmap words per chunk.
- Pipeline registers inside the butterfly, now the W = 32 critical path.
- An ASAP7 ASIC flow, to compare against DECA's 2.5 GHz / 7 nm claims.
- A real-weight study on 7-8B models.

## Setup in detail

    Ubuntu:  ./setup/setup_ubuntu.sh
    Fedora:  ./setup/setup_fedora.sh        # Ubuntu 24.04 distrobox (recommended)
             ./setup/setup_fedora.sh native # build bsc from source instead

On Fedora, use the distrobox so that everyone runs the same bsc and Yosys.
`NO_TORCH=1` skips torch and transformers, which only E2's weight extraction needs.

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

For the Ada / Turing clusters see `slurm/README.md` and `setup/setup_cluster.sh`.

## Reproduce everything

    make test                                # 75 passed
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

### Single commands

    make sim W=32 L=8                 # one Bluesim binary -> build/W32_L8_D2/simTb
    make smoke1 W=32 L=8 NOUT=1 BACKEND=both   # gate for one point / buffer count
    make verilog W=32 L=8             # Verilog for synthesis
    make synth W=32 L=8               # one synthesis point
    make fmax W=16 L=16               # one place-and-route point
    make sim W=32 L=8 DEQ=1           # loadable-table build -> build/W32_L8_D2_LUT/simTb
    make sim W=32 L=8 EXP=1           # butterfly expand build -> build/W32_L8_D2_BF/simTb
    make sim W=32 L=8 EXP=1 FE=2      # + precomputed chunk plans -> build/W32_L8_D2_BF_FE2/simTb

Every simulation target also works with `BACKEND=cyclesim` (the default), which
needs no Bluespec, and with `BACKEND=bluesim`.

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

## Reference

This project implements and evaluates the design in:

> G. Gerogiannis, S. Eyerman, E. Georganas, W. Heirman, J. Torrellas.
> *DECA: A Near-Core LLM Decompression Accelerator Grounded on a 3D Roofline
> Model.* arXiv:2505.19349, 2025. https://arxiv.org/abs/2505.19349

The butterfly expand network follows the PDEP construction in Y. Hilewitz and
R. B. Lee, *Fast Bit Compression and Expansion with Parallel Extract and Parallel
Deposit Instructions*, ASAP 2006.
