# E4 synthesis sweep, Yosys 0.68 (YoWASP)

This is the same nine-point (W, L) sweep as `results/synth.csv`, which was made
with Yosys 0.33. It uses the same RTL, the same script (`synth/run_synth.sh`)
and the same target (xc7, `synth_xilinx`).

- Yosys 0.68 (git sha1 38e001a6f), the YoWASP WebAssembly build installed with pipx.
  The `~/tools/bin/yosys` shim runs `yowasp-yosys`.
- bsc 2026.01 (build 9bd39e6f).
- To reproduce:
  `PATH=~/tools/bin:$PATH make synth-all JOBS=4 SYNTH_CSV=results/yosys-0.68/synth.csv`
  (about 5 minutes on 12 cores).
- `make synth-all` only reads `build/*/synth/rows.csv`. Delete those files first
  so the CSV doesn't mix rows from different Yosys versions.

## Files

| File | Contents |
|---|---|
| `synth.csv` | One row per block per design point. Same columns as `results/synth.csv`. |
| `compare_vs_0.33.csv` | LUTs, FFs and logic depth for both Yosys versions, side by side. |
| `plot3_e4_luts_by_block.png`, `plot4_e4_throughput_vs_area.png` | Made with `python -m deca.plots --synth results/yosys-0.68/synth.csv`. |

## Compared with Yosys 0.33

| Metric | Yosys 0.33 | Yosys 0.68 |
| :--- | :--- | :--- |
| Flip-flops | 17.4k–19.6k | identical |
| Total LUTs | 2,222 – 12,612 | 2,332 – 13,910 (0 to +14%) |
| Crossbar at W=8 / 16 / 32 | 582 / 2,234 / 7,419 | 370 / 1,850 / 8,790 |
| Logic depth at W=32 | 18–20 | 16 |

- **Flip-flop counts are identical** at every point. Registers come straight from the RTL.
- **Flattened LUT totals are 0 to 14% higher** in 0.68. At W=32 every point is
  10 to 14% higher.
- **The crossbar moves in different directions.** It is 36% smaller at W=8, 17%
  smaller at W=16 and 18.5% larger at W=32. The W² growth is steeper in 0.68:
  W=8 to W=32 goes from 370 to 8,790 LUTs (24x), against 582 to 7,419 (13x) in 0.33.
- **Logic depth** (LUT levels on the longest path) is 16 at every W=32 point in
  0.68, against 18 to 20 in 0.33. At W=8 and W=16 it is within one level.
- **The conclusions don't change.** The crossbar dominates LUTs at W=32. The two
  tile buffers dominate flip-flops. Only W=32/L=32 keeps up with T=16 at d=0.5.

Per-block LUT counts shift by up to about 35% between Yosys versions. Never mix
versions within one plot, and give the Yosys version in the report.

## Output buffering area (`synth_buf.csv`)

NOUT = 1, 2, 3 output tile buffers at the three E6 points, synthesised on
20 Nov with the same Yosys 0.68 flow. The RTL already has the latency
counters, so the NOUT = 2 rows sit about 500 FFs above `synth.csv`.
Command: `make synth-buf SYNTH_CSV=build/synth_buf_all.csv`. Keep only the
rows that have a `nout` value, because synth-merge also picks up older builds.

| W | L | NOUT | LUTs (flat) | FFs |
|---|---|---|---|---|
| 32 | 32 | 1 / 2 / 3 | 14,649 / 14,431 / 22,832 | 12,485 / 20,165 / 28,389 |
| 32 | 8 | 1 / 2 / 3 | 12,135 / 12,109 / 20,459 | 11,935 / 19,615 / 27,839 |
| 16 | 16 | 1 / 2 / 3 | 6,591 / 6,583 / 14,609 | 10,806 / 18,742 / 26,966 |

- **Each tile buffer is about 7,700–8,200 FFs** (512 × 16 bits = 8,192).
- **Going from 1 to 2 buffers costs no LUTs.**
- **Going from 2 to 3 costs about 8,000 LUTs.** The finished-tile queue becomes
  a 2-entry `CFFifo`, which shifts all 8,192 bits on every dequeue and needs a
  write-index mux. A circular buffer or block RAM would avoid that.
