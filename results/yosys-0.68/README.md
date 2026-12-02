# E4 synthesis sweep, Yosys 0.68 (YoWASP)

The nine-point (W, L) area sweep plus the NOUT = 1/2/3 buffer variants, on the
current RTL (including the latency counters), resynthesised on 2 Dec. Same
script (`synth/run_synth.sh`) and target (xc7, `synth_xilinx`) as before.

- Yosys 0.68 (git sha1 38e001a6f), the YoWASP WebAssembly build.
  The `~/tools/bin/yosys` shim runs `yowasp-yosys`.
- bsc 2026.01 (build 9bd39e6f).
- To reproduce (about 15 minutes with JOBS=4):

      rm -f build/*/synth/rows.csv
      make synth-all JOBS=4
      make synth-buf JOBS=4
      cp results/synth.csv results/yosys-0.68/synth.csv

  `synth-merge` gathers every `build/*/synth/rows.csv`, so delete old rows
  first or the CSV mixes RTL or Yosys versions.

## Files

| File | Contents |
|---|---|
| `synth.csv` | One row per block per design point, NOUT 1/2/3 (the `nout` column). Same as `results/synth.csv`. |
| `synth_buf.csv` | The rows for the three buffering points (W32/L32, W32/L8, W16/L16) at NOUT 1/2/3. |
| `plot3_e4_luts_by_block.png`, `plot4_e4_throughput_vs_area.png` | `PYTHONPATH=python python -m deca.plots --synth results/yosys-0.68/synth.csv` (NOUT = 2 only). |

## Area per design point (NOUT = 2, flattened totals)

| W | L | LUTs | FFs |
|---|---|---|---|
| 8 | 4 | 3,071 | 18,020 |
| 8 | 8 | 3,188 | 18,063 |
| 16 | 4 | 5,709 | 18,548 |
| 16 | 8 | 5,821 | 18,591 |
| 16 | 16 | 6,493 | 18,774 |
| 32 | 4 | 12,210 | 19,604 |
| 32 | 8 | 12,324 | 19,647 |
| 32 | 16 | 12,476 | 19,830 |
| 32 | 32 | 15,040 | 20,197 |

- **Crossbar:** 370 / 1,850 / 8,790 LUTs at W = 8 / 16 / 32, roughly W². At
  W32/L32 it is 58% of the flattened total.
- **Flip-flops** are dominated by the two 8,192-bit tile buffers (about 16.4k).
- **Logic depth** (LUT levels, longest reg-to-reg path) is 14-15 at W <= 16
  and 15-16 at W = 32.
- Earlier numbers (before 2 Dec) came from RTL without the latency counters
  and were 0.7k-1.1k LUTs and about 570 FFs lower. Don't mix them with these.

## Output buffering area (NOUT = 1 / 2 / 3, flattened LUTs)

| W | L | NOUT = 1 | NOUT = 2 | NOUT = 3 |
|---|---|---|---|---|
| 32 | 32 | 14,598 | 15,040 | 22,648 |
| 32 | 8 | 12,128 | 12,324 | 20,502 |
| 16 | 16 | 6,428 | 6,493 | 14,908 |

At W32/L32 the flip-flops are 12.5k / 20.2k / 28.4k.

- **Each tile buffer is about 7,700-8,200 FFs** (512 x 16 bits = 8,192).
- **Going from 1 to 2 buffers costs at most about 440 LUTs.**
- **Going from 2 to 3 costs about 7,600-8,400 LUTs.** The finished-tile queue
  becomes a 2-entry `CFFifo`, which shifts all 8,192 bits on every dequeue and
  needs a write-index mux. A circular buffer or block RAM would avoid that.
