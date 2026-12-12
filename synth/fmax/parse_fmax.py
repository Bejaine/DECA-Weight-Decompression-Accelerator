#!/usr/bin/env python3
"""nextpnr-ecp5 report.json -> build/<point>/fmax/rows.csv (one row).

    parse_fmax.py W L DEPTH NOUT SEED <fmax dir>

Columns: achieved Fmax of the clock, ECP5 utilisation (LUT4 = TRELLIS_COMB,
FFs), and the worst register-to-register path: total / logic / routing delay,
number of logic cells, start and end registers, and the decompressor blocks
it passes through (the (* noinline *) modules keep their instance names).
"""
import csv, json, os, re, subprocess, sys

FIELDS = ["W", "L", "depth", "nout", "seed", "exp", "fe", "fmax_mhz", "lut4", "ff", "crit_ns", "crit_logic_cells",
          "crit_logic_ns", "crit_routing_ns", "crit_start", "crit_end", "crit_blocks", "nextpnr", "yosys"]
BLOCKS = ("dequantLanes", "sdFill", "expandXbar", "expandBfly", "chunkCounts", "chunkPlans", "scaleChunk", "alignConsume", "alignAppend")


# Extract the register name from a cell name.
def reg_name(cell):
    """dut.bmQ_data_0_TRELLIS_FF_Q_29 -> bmQ_data_0"""
    c = cell.split(".", 1)[-1]
    return re.sub(r"_TRELLIS_FF.*$", "", c)


# Get the version of a command (nextpnr or yosys).
def version(cmd):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        out = p.stdout + p.stderr
        m = re.search(r"(nextpnr-\d[\w.]*|Yosys [\d.]+)", out)
        return m.group(1) if m else ""
    except Exception:
        return ""


# Parse the report.json and write a single row to rows.csv.
def main(W, L, depth, nout, seed, d, exp="0", fe="0"):
    r = json.load(open(os.path.join(d, "report.json")))
    clk = next(k for k in r["fmax"] if "clk" in k)
    fmax = r["fmax"][clk]["achieved"]
    u = r["utilization"]
    # worst clocked path (skip the async reset / output-pin paths)
    paths = [p for p in r["critical_paths"] if p["from"].startswith("posedge") and p["to"].startswith("posedge")]
    p = max(paths, key=lambda cp: sum(s["delay"] for s in cp["path"]))["path"]
    logic = [s for s in p if s["type"] == "logic"]
    rout = [s for s in p if s["type"] == "routing"]
    cells = " ".join(s["from"]["cell"] + " " + s["to"]["cell"] for s in p)
    blocks = [b for b in BLOCKS if b in cells]
    row = dict(W=W, L=L, depth=depth, nout=nout, seed=seed, exp=exp, fe=fe, fmax_mhz=round(fmax, 2),
               lut4=u["TRELLIS_COMB"]["used"], ff=u["TRELLIS_FF"]["used"],
               crit_ns=round(sum(s["delay"] for s in p), 3), crit_logic_cells=len(logic),
               crit_logic_ns=round(sum(s["delay"] for s in logic), 3),
               crit_routing_ns=round(sum(s["delay"] for s in rout), 3),
               crit_start=reg_name(p[0]["from"]["cell"]), crit_end=reg_name(p[-1]["to"]["cell"]),
               crit_blocks=";".join(blocks) or "control",
               nextpnr=version([os.environ.get("NEXTPNR", "yowasp-nextpnr-ecp5"), "--version"]),
               yosys=version([os.environ.get("YOSYS", "yosys"), "-V"]))
    out = os.path.join(d, "rows.csv")
    with open(out, "w", newline="") as f:
        w = csv.DictWriter(f, FIELDS)
        w.writeheader()
        w.writerow(row)
    print(f"W={W} L={L} D={depth} NOUT={nout}: Fmax {fmax:.1f} MHz | {row['lut4']} LUT4, {row['ff']} FF | "
          f"critical {row['crit_ns']} ns ({row['crit_logic_cells']} cells, {row['crit_routing_ns']} ns routing) "
          f"{row['crit_start']} -> {row['crit_end']} via {row['crit_blocks']}")


if __name__ == "__main__":
    main(*sys.argv[1:9])
