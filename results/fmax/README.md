# Fmax: ECP5 place and route (E4, timing)

`fmax.csv` holds one row per (W, L) design point (depth 2, NOUT 2, seed 1). Plot:
`results/plot10_fmax_throughput.png`.

    make fmax-all JOBS=4        # ~70 min wall clock with 4 jobs; W32/L32 alone is ~65 min of nextpnr

## Flow

| Step | Tool / setting |
|---|---|
| RTL | `make verilog` (bsc 2026.01), the same Verilog as the E4 area sweep |
| Harness | `synth/fmax/gen_harness.py`: all DUT inputs driven from a 1-pin shift register; all ~8.6k outputs registered, then XOR-reduced 4:1 per stage with a register after each stage, down to 1 pin. Every path is register-to-register, nothing can be optimised away, and the harness adds at most one LUT level to any path. |
| Synthesis | Yosys 0.68 (YoWASP) `synth_ecp5 -top fmax_top` |
| Place and route | nextpnr-ecp5 0.11.1 (YoWASP), LFE5U-85F, CABGA381, speed grade 6, `--freq 100 --timing-allow-fail --seed 1` |
| Parse | `synth/fmax/parse_fmax.py`: achieved Fmax, LUT4 / FF use, worst reg-to-reg path (logic vs. routing delay, start/end register, decompressor blocks it crosses) |

LUT4 and FF include the harness (about 8.6k + 2.9k FFs for the output and
reduction registers), so use `results/yosys-0.68/synth.csv` for the decompressor's own area.

## Results

| W | L | Fmax (MHz) | LUT4 | Critical path | Routing share | Through |
|---|---|---|---|---|---|---|
| 8 | 4 | 40.5 | 7,187 | 24.7 ns, 31 cells | 66% | control: `bmQ` → popcount / take / shift → `tStartQ` |
| 8 | 8 | 42.2 | 7,468 | 23.7 ns, 28 cells | 68% | control → dequant LUT enable |
| 16 | 4 | 32.9 | 9,922 | 30.4 ns, 40 cells | 68% | control: `bmQ` → `nzQ` dequeue |
| 16 | 8 | 35.7 | 10,072 | 28.0 ns, 32 cells | 72% | control → dequant LUT enable |
| 16 | 16 | 34.0 | 11,200 | 29.4 ns, 31 cells | 71% | control → dequant LUT enable |
| 32 | 4 | 15.2 | 17,505 | 66.0 ns, 60 cells | 76% | expand crossbar: `expQ` → `sclQ` |
| 32 | 8 | 14.9 | 17,759 | 67.2 ns, 61 cells | 76% | expand crossbar |
| 32 | 16 | 14.0 | 18,685 | 71.4 ns, 61 cells | 78% | expand crossbar |
| 32 | 32 | 14.1 | 20,789 | 70.9 ns, 61 cells | 78% | expand crossbar |

Delivered throughput = 512 weights/tile × Fmax / E1 cycles per tile (million weights/s):

| W, L | d = 0.1 | d = 0.3 | d = 0.5 | d = 1.0 |
|---|---|---|---|---|
| 8, 4 | 324 | 306 | 237 | 162 |
| 8, 8 | 337 | 337 | 337 | 337 |
| 16, 4 | 518 | 333 | 222 | 132 |
| 16, 8 | 572 | 558 | 407 | 286 |
| **16, 16** | **543** | **543** | **543** | **543** |
| 32, 4 | 400 | 176 | 111 | 61 |
| 32, 8 | 474 | 287 | 196 | 119 |
| 32, 16 | 447 | 445 | 314 | 224 |
| 32, 32 | 451 | 451 | 451 | 451 |

## What it shows

- **W sets the clock and L barely matters.** At a fixed W, Fmax varies by at most 10%
  across L. Going from W=16 to W=32 cuts it 2.3×: the critical path moves from the
  front-end control into the W=32 expand crossbar (a 32-way, 16-bit mux per lane
  driven by the prefix popcount). It doubles in depth (31 → 61 cells), and routing
  makes up 76–78% of the delay.
- **Wider is slower in wall-clock time on this FPGA.** W=32 halves the cycles per tile
  but loses more than that in clock rate, so W16/L16 (543 Mw/s at every density) beats
  W32/L32 (451 Mw/s) while using about half the LUTs. Per-cycle results (E1, E3) favour
  W=32, and timing reverses that.
- **At W ≤ 16 the limit is control, not datapath.** The path runs from the bitmap
  queue through mask shift → chunk popcount → rem/take/pad → shift amount → `nzCnt`
  compare → fire condition → FIFO enables. Precomputing chunk popcounts when the
  bitmap is enqueued, or registering the fire decision, should lift W8/W16. Pipelining
  the crossbar (one register between the prefix sum and the mux) is the fix for W=32.

## Seed variance (seeds 1–5)

    make fmax-seeds JOBS=4      # seeds 2-5, reuses the seed-1 netlist; ~3.5 h locally
                                # -> fmax_seeds.csv (45 runs), fmax_seeds_summary.csv

| W | L | Fmax mean ± std (MHz) | Range | Critical path (runs of 5) | Mw/s at d = 0.1 / 0.5 / 1.0 |
|---|---|---|---|---|---|
| 8 | 4 | 39.6 ± 1.8 | 36.7–41.0 | control 5 | 317 / 232 / 159 |
| 8 | 8 | 40.7 ± 1.4 | 38.6–42.2 | dequant 3, control 2 | 325 / 325 / 325 |
| 16 | 4 | 32.6 ± 0.9 | 31.8–34.0 | control 3, crossbar 1, dequant 1 | 513 / 220 / 130 |
| 16 | 8 | 33.5 ± 1.7 | 31.3–35.8 | crossbar 3, dequant 2 | 535 / 381 / 268 |
| 16 | 16 | 31.8 ± 2.4 | 29.0–34.5 | dequant 3, control 2 | 509 / 509 / 509 |
| 32 | 4 | 14.8 ± 0.4 | 14.3–15.2 | crossbar 5 | 390 / 108 / 59 |
| 32 | 8 | 14.6 ± 0.4 | 14.1–15.0 | crossbar 5 | 465 / 192 / 117 |
| 32 | 16 | 14.3 ± 0.3 | 14.0–14.8 | crossbar 5 | 457 / 320 / 229 |
| 32 | 32 | 14.1 ± 0.4 | 13.7–14.7 | crossbar 5 | 451 / 451 / 451 |

- W=32 is stable (std ~2.5%) and always limited by the expand crossbar.
- W≤16 varies more (3–7.5%), and the critical path moves between control, the
  dequant enable and the crossbar from seed to seed: these paths are close in length.
- The main results hold: W16 → W32 drops Fmax ~2.2×, and W16/L16 still beats
  W32/L32 in delivered throughput (509 vs. 451 Mw/s). Seed 1 was a lucky seed for
  W16/L16 (34.0 vs. a 31.8 mean), so the single-seed table overstates that margin
  (543 vs. 451).
- At W=16 the differences between L values are inside the seed noise; at W=32 the
  slight decline from L=4 to L=32 (14.8 → 14.1) is about two standard deviations.

## Caveats

- The tables above are seed 1. See "Seed variance" below for seeds 1–5.
- ECP5 is a 4-input-LUT FPGA with slow general routing. An ASIC (as in the paper)
  would penalise the wide crossbar less, so the absolute MHz and the W=32 crossover
  are specific to this FPGA.
- `--freq 100` only steers the placer; no point met it. The achieved Fmax is what
  is recorded.
