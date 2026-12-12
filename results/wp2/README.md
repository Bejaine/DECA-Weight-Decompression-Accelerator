# WP2: inverse-butterfly expand network vs. the W x W crossbar (RQ2)

    make wp2-sims && make smoke EXP=1 BACKEND=both   # bit-exact gate, all nine points
    make wp2 JOBS=3                                  # area, both variants on this machine
    make wp2-fmax JOBS=4                             # ECP5 Fmax, seeds 1-5

`EXP=1` (`-D DECA_BFLY`) swaps `expandXbar` for `expandBfly` in
`bsv/DecaTypes.bsv`. Nothing else changes: same pipeline, same cycle
behaviour, same counters, so every E1-E6 result carries over unchanged.

## The network

Zero insertion is bit-deposit (x86 `PDEP`) on 16-bit lanes: output slot j gets
`sd[P(j)]` if `mask[j]`, where `P(j)` is the popcount of `mask[0:j]`. The
crossbar builds this from W muxes of W:1, driven by a W-long ripple prefix sum.

The butterfly does it in lg W stages of W/2 2x2 switches (distance W/2 first).
Invariant: before the stage that splits block `[s, s+n)`, the block holds its
own elements packed and rotated by `P(s) mod n`. A swap keeps offsets mod n/2,
so both halves inherit the invariant. The switch at offset o in a block with
midpoint m swaps iff `((o - P(m)) mod n) < n/2`, i.e. one bit of an
lg n-bit subtract. All controls come from the W-1 midpoint prefix counts,
which a popcount tree gives in 2 lg W adder levels.

The derivation is in `python/deca/bfly.py`. `tests/test_bfly.py` checks it against
the crossbar exhaustively for W <= 16 and on random masks at W = 32, 64.

## Verification

- `make smoke EXP=1 BACKEND=both`: Bluesim with the butterfly == twin, bit-exact
  outputs and identical counters, at all nine (W, L) points, 6 memory/consumer
  settings each.
- Negative check: one wrong switch control (one block, last stage, W=8) makes
  the smoke gate FAIL.

## Area (Yosys 0.68, synth_xilinx, per-block, same machine; `area.csv`)

| W | L | Expand LUTs, crossbar -> butterfly | Design LUTs (per-block sum) | Saved | Expand share |
|---|---|---|---|---|---|
| 8 | 4 | 370 -> 344 (1.1x) | 3,607 -> 3,581 | 0.7% | 10% -> 10% |
| 8 | 8 | 370 -> 344 (1.1x) | 3,559 -> 3,533 | 0.7% | 10% -> 10% |
| 16 | 4 | 1,850 -> 1,101 (1.7x) | 5,758 -> 5,010 | 13.0% | 32% -> 22% |
| 16 | 8 | 1,850 -> 1,101 (1.7x) | 5,513 -> 4,764 | 13.6% | 34% -> 23% |
| 16 | 16 | 1,850 -> 1,101 (1.7x) | 6,580 -> 5,831 | 11.4% | 28% -> 19% |
| 32 | 4 | 8,790 -> 2,501 (3.5x) | 14,029 -> 7,741 | 44.8% | 63% -> 32% |
| 32 | 8 | 8,790 -> 2,501 (3.5x) | 14,557 -> 8,266 | 43.2% | 60% -> 30% |
| 32 | 16 | 8,790 -> 2,501 (3.5x) | 15,075 -> 8,786 | 41.7% | 58% -> 29% |
| 32 | 32 | 8,790 -> 2,501 (3.5x) | 16,133 -> 9,844 | 39.0% | 55% -> 25% |

- The saving grows with W, as O(W^2) vs. O(W log W) predicts: 1.1x, 1.7x and 3.5x
  at W = 8, 16 and 32. Each doubling of W multiplies the crossbar by ~4.75 and the
  butterfly by ~2.3.
- At W=32 the whole decompressor is 39-45% smaller, and the expand block falls
  from the largest block to about a quarter of the design. W32/L32 drops from
  2.5x the LUTs of W16/L16 (crossbar, 16.1k vs. 6.6k) to 1.5x (9.8k); the rest of
  the gap is the aligner, scale and buffers, which grow with W anyway.
- FFs are unchanged (the network is combinational).
- `logic_depth` (whole flattened design, LUT levels) barely moves (16 -> 16/17
  at W=32). This is a whole-design proxy, so the ECP5 Fmax below is the real
  timing answer.

## Fmax (ECP5)

Same flow as `results/fmax/` (harness, synth_ecp5, nextpnr-ecp5 0.11.1, LFE5U-85F),
seeds 1-5 per point: `fmax_bfly.csv` (45 runs), `fmax_bfly_summary.csv`. The
crossbar numbers are `results/fmax/fmax_seeds_summary.csv`. Throughput = 512 x
mean Fmax / E1 cycles per tile; the cycle counts are unchanged by the network.

| W | L | Fmax crossbar (MHz) | Fmax butterfly (MHz) | Gain | Critical path (butterfly, of 5) | Mw/s at d = 0.1 / 0.5 / 1.0 (butterfly) |
|---|---|---|---|---|---|---|
| 8 | 4 | 39.6 ± 1.8 | 39.2 ± 2.1 | 0.99x | control 3, dequant 2 | 313 / 229 / 157 |
| 8 | 8 | 40.7 ± 1.4 | 42.6 ± 0.6 | 1.05x | dequant 3, control 2 | 341 / 341 / 341 |
| 16 | 4 | 32.6 ± 0.9 | 35.9 ± 3.4 | 1.10x | control 5 | 565 / 242 / 144 |
| 16 | 8 | 33.5 ± 1.7 | 40.1 ± 0.9 | 1.20x | control 4, dequant 1 | 642 / 457 / 321 |
| 16 | 16 | 31.8 ± 2.4 | 34.1 ± 3.5 | 1.07x | control 3, dequant 2 | 545 / 545 / 545 |
| 32 | 4 | 14.8 ± 0.4 | 34.2 ± 2.4 | 2.31x | control 5 | 902 / 250 / 137 |
| 32 | 8 | 14.6 ± 0.4 | 37.6 ± 1.5 | 2.58x | control 4, butterfly 1 | 1199 / 494 / 301 |
| 32 | 16 | 14.3 ± 0.3 | 34.0 ± 1.5 | 2.38x | dequant 5 | 1085 / 760 / 543 |
| 32 | 32 | 14.1 ± 0.4 | 32.4 ± 0.9 | 2.29x | dequant 4, control 1 | 1034 / 1034 / 1034 |

What it shows:

- **The butterfly removes the W=32 timing wall.** Fmax goes up 2.3-2.6x, and W=32
  now clocks about as fast as W=16 (32-38 MHz vs. 34-40). The one butterfly-critical
  run is 25.7 ns over 19 cells; the crossbar path was 66-73 ns over about 61 cells.
- **The FPGA ranking flips back.** With the crossbar, W16/L16 (509 Mw/s) beat
  W32/L32 (451). With the butterfly, W32/L32 delivers 1034 Mw/s at every density:
  2.0x the best crossbar design and 2.3x crossbar W32/L32, with 39% fewer LUTs than
  crossbar W32/L32. Per LUT, butterfly W32/L32 gives 0.105 Mw/s against 0.077 for
  crossbar W16/L16 (+36%).
- **At W <= 16 the gain is small (0-20%).** There the crossbar was never the
  main limit.
- **The new limit is the front end:** bitmap queue -> popcount / take ->
  dequant-lane enables (`control`, `dequantLanes`), 26-32 ns. Precomputing chunk
  popcounts at bitmap enqueue is done next: see "Front-end precompute"
  below.
- At W <= 16, seed noise is larger with the butterfly (std up to 3.5 MHz), so
  differences under ~10% there are not significant.

## Front-end precompute (`FE`)

With the butterfly in, the critical path was `rl_front`: bitmap queue -> shift
out the chunk mask -> popcount -> remaining/last/take -> dequant-lane enables
and queue writes. Both fixes do this work at `putBitmap` instead, so the cycle
behaviour does not change (the twin and every counter stay exact):

- `FE=1` (`-D DECA_FE_PRE`): `chunkCounts` stores each chunk's popcount next to
  the bitmap word in `bmQ`. `rl_front` picks the mask and count with a mux.
- `FE=2` (adds `-D DECA_FE_LAST`): `chunkPlans` stores, for each chunk,
  `lastDone = L * (ceil(k/L) - 1)` (0 for k = 0) and `lastTake = k - lastDone`.
  `rl_front` then needs only `last = (done == lastDone)` and
  `take = last ? lastTake : L`: no subtract or compare against L on the path.
  The arithmetic is checked in Python for every k in 0..32 at L = 4, 8, 16, 32.

Commands (both with `EXP=1`):

    make wp2-sims FE=2 && make smoke EXP=1 FE=2 BACKEND=both
    make wp2-fe-synth FE=2 JOBS=3     # -> synth_exp1_fe2.csv
    make wp2-fmax FE=2 JOBS=4         # -> fmax_bfly_fe2.csv, fmax_bfly_fe2_summary.csv

**Verification:** `make smoke EXP=1 FE=1|2 BACKEND=both` passes at all nine points
(bit- and counter-exact). `FE=1` also passes with the crossbar (W8/L4).

**Area** (`synth_exp1.csv` / `_fe.csv` / `_fe2.csv`, same machine): design LUTs move
within ±7%, which is the Yosys noise floor (e.g. W32/L32 per-block sum 9,844 /
10,017 / 9,326). The precompute block (`bm_popcount`) is 24-57 LUTs for `FE=1`
and 40-67 for `FE=2`. FFs grow by 12-40 (`FE=1`) and 23-96 (`FE=2`) for the wider
`bmQ` entries.

**Fmax** (ECP5, seeds 1-5, mean ± std, MHz; Mw/s at d = 0.1 / 0.5 / 1.0 for `FE=2`):

| W | L | FE=0 | FE=1 | FE=2 | FE=2 vs. FE=0 | Mw/s (FE=2) |
|---|---|---|---|---|---|---|
| 8 | 4 | 39.2 ± 2.1 | 43.2 ± 0.6 | 46.6 ± 4.9 | 1.19x | 372 / 272 / 186 |
| 8 | 8 | 42.6 ± 0.6 | 42.0 ± 4.9 | 43.8 ± 4.7 | 1.03x | 350 / 350 / 350 |
| 16 | 4 | 35.9 ± 3.4 | 43.0 ± 3.0 | 45.6 ± 5.4 | 1.27x | 718 / 308 / 182 |
| 16 | 8 | 40.1 ± 0.9 | 45.1 ± 2.8 | 49.0 ± 1.1 | 1.22x | 783 / 557 / 392 |
| 16 | 16 | 34.1 ± 3.5 | 40.3 ± 2.4 | 41.8 ± 1.8 | 1.23x | 668 / 668 / 668 |
| 32 | 4 | 34.2 ± 2.4 | 46.5 ± 3.0 | 49.0 ± 1.5 | 1.43x | 1292 / 358 / 196 |
| 32 | 8 | 37.6 ± 1.5 | 47.4 ± 3.0 | 48.2 ± 1.0 | 1.28x | 1535 / 633 / 385 |
| 32 | 16 | 34.0 ± 1.5 | 44.9 ± 3.8 | 45.1 ± 3.6 | 1.33x | 1440 / 1009 / 721 |
| 32 | 32 | 32.4 ± 0.9 | 41.8 ± 2.4 | 43.7 ± 3.3 | 1.35x | 1397 / 1397 / 1397 |

What it shows:

- **Precomputing the popcount is most of the gain.** `FE=1` gives 1.2-1.4x at
  W=32; `FE=2` adds 0-4 MHz more, which is within one std at most points. W16/L8
  (45.1 ± 2.8 -> 49.0 ± 1.1) is the clearest extra gain.
- **Throughput:** W32/L32 now delivers 1397 Mw/s at every density: 1.35x the
  butterfly with the old front end (1034), 2.7x the best crossbar design (W16/L16,
  509) and 3.1x crossbar W32/L32 (451). Per LUT that is about 0.15 Mw/s, against
  0.077 for crossbar W16/L16 (about 1.9x).
- **The critical path is now split.** In the `FE=2` runs, 15 of 20 W=32 critical
  paths start at `expQ` and end at `sclQ`: the butterfly stage itself (`rl_expand`),
  20-24 ns over 15-19 cells, 70-80% routing. In the rest, and at W <= 16, the path
  runs from the `sub`/`done` registers to the queue writes and dequant enables (`control`). The
  front-end fix has done what it can; a pipeline register in the middle of the
  butterfly is the next lever at W=32.
- Cost: no LUT change above the noise and under 100 FFs. `FE=2` is the
  recommended setting with `EXP=1`. The default stays `FE=0` so that the
  E1-E6 baseline builds do not change.

## Not done yet

- W = 64: the RTL assumes at least one chunk per 32-bit bitmap word
  (`ChunksPerWord = 32 / W`); W=64 needs two words per chunk in rl_front and
  the twin.
- Pipeline registers between butterfly stages (latency vs. Fmax).
- ASAP7 area/timing (WP1).
