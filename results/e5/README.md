# E5: loadable dequantisation table vs. hard-wired INT4

DECA dequantises through loadable lookup tables, so one datapath can serve
any low-bit format (INT4, NF4, FP4, ...), and estimates them at 22% of its area
(§8, CACTI). Our default design decodes INT4 with fixed logic. E5 builds both:

| `DEQ` | Dequantiser | Block |
|---|---|---|
| 0 (default) | fixed 16-entry case per lane | `dequantLanes` |
| 1 | 16 × BF16 table in registers (256 FFs), written by `loadLut`; each of the L lanes is a 16:1 read | `dequantTable` |

The testbench loads the INT4 table in the same cycle as `start`, so timing is
unchanged and the cycle twin still applies. `make smoke DEQ=1 BACKEND=both`
is bit-exact. Loading an all-zero table makes it fail, which shows the table
path is exercised.

    make e5 JOBS=3     # both variants, nine points, same machine -> e5.csv

## Results (Yosys 0.68, xc7, per-block sums)

| W | L | dequant LUTs hw → table | per lane | design LUTs hw → table | extra FFs | dequant share of LUTs |
|---|---|---|---|---|---|---|
| 8 | 4 | 24 → 351 | 6 → 88 | 3,607 → 3,937 (+330) | +256 | 0.7% → 8.9% |
| 8 | 8 | 48 → 695 | 6 → 87 | 3,559 → 4,253 (+694) | +256 | 1.3% → 16.3% |
| 16 | 4 | 24 → 351 | 6 → 88 | 5,758 → 6,085 (+327) | +256 | 0.4% → 5.8% |
| 16 | 8 | 48 → 695 | 6 → 87 | 5,513 → 6,159 (+646) | +256 | 0.9% → 11.3% |
| 16 | 16 | 96 → 1,338 | 6 → 84 | 6,580 → 7,849 (+1,269) | +256 | 1.5% → 17.0% |
| 32 | 4 | 24 → 351 | 6 → 88 | 14,029 → 14,449 (+420) | +256 | 0.2% → 2.4% |
| 32 | 8 | 48 → 695 | 6 → 87 | 14,557 → 15,189 (+632) | +256 | 0.3% → 4.6% |
| 32 | 16 | 96 → 1,338 | 6 → 84 | 15,075 → 16,220 (+1,145) | +256 | 0.6% → 8.2% |
| 32 | 32 | 192 → 2,688 | 6 → 84 | 16,133 → 19,355 (+3,222) | +256 | 1.2% → 13.9% |

- **Flexibility costs ~14× per lane:** a 16:1 read of a 16-bit table is about 84–88
  LUT6, against 6 for fixed INT4 logic. The table storage itself is only 256 FFs.
- **At DECA's baseline (our W=32, L=32)** the loadable table is 13.9% of the logic,
  against DECA's 22% estimate. DECA's tables are 256 entries deep (8-bit formats)
  and include SRAM periphery, so a gap is expected. The trend holds: the cost
  grows linearly with L and becomes a significant share once L ≈ W.
- **Hard-wired INT4 is nearly free** (≤1.5%). For a fixed format, giving up
  flexibility saves 2.4–17% of the logic. An ASIC/SRAM version is in WP1.

## Reproducibility note: flattened totals

Per-block (hierarchical) counts are identical between our two machines, and
flip-flop counts always match. The **flattened** LUT totals differ by up to
~7% for the same Verilog and Yosys version: W32/L32 gives 14,046 here vs. 15,040
in `results/synth.csv`. On one machine they are deterministic (two runs, same
count), so the cause is the environment (likely input file order or locale).
That is why E5 compares per-block sums of builds from one machine
(`synth_deq0_local.csv` vs. `synth_deq1.csv`).

Files: `e5.csv` (table above), `synth_deq0_local.csv`, `synth_deq1.csv`.
