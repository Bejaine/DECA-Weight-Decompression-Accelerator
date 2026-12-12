#!/usr/bin/env python3
"""Yosys `stat -json` -> rows of results/synth.csv (one per block)."""
import csv, json, os, re, subprocess, sys

BLOCK = {"module_dequantLanes": "dequant", "module_dequantTable": "dequant", "module_sdFill": "sd_fill", "module_expandXbar": "crossbar",
         "module_expandBfly": "crossbar",       # "crossbar" = the expand block, whichever network (see `exp`)
         "module_chunkCounts": "bm_popcount",   # FE=1: chunk popcounts at putBitmap
         "module_chunkPlans": "bm_popcount",    # FE=2: chunk plans at putBitmap
         "module_scaleChunk": "scale", "module_alignConsume": "aligner",
         "module_alignAppend": "aligner", "mkDecompressor": "queues+buffers+control"}
FIELDS = ["W", "L", "block", "luts", "ffs", "carry4", "muxf", "logic_depth", "yosys", "nout", "deq", "exp", "fe"]


def count(m):
    c = dict(luts=0, ffs=0, carry4=0, muxf=0)
    for t, n in (m.get("num_cells_by_type") or m.get("cells_by_type") or {}).items():
        n = int(n)
        if re.fullmatch(r"LUT\d", t):          c["luts"] += n
        elif t.startswith("FD"):               c["ffs"] += n
        elif t.startswith("CARRY"):            c["carry4"] += n
        elif t.startswith("MUXF"):             c["muxf"] += n
    return c


def main(W, L, stat_path, ltp_path, out, flat_path=None, nout="2", deq="0", exp="0", fe="0"):
    j = json.load(open(stat_path))
    agg = {}
    for name, m in j["modules"].items():
        name = name.lstrip("\\")
        cells = m.get("num_cells_by_type") or m.get("cells_by_type") or {}
        b = agg.setdefault(BLOCK.get(name, name), dict(luts=0, ffs=0, carry4=0, muxf=0))
        for t, n in cells.items():
            n = int(n)
            if re.fullmatch(r"LUT\d", t):          b["luts"] += n
            elif t.startswith("FD"):               b["ffs"] += n
            elif t.startswith("CARRY"):            b["carry4"] += n
            elif t.startswith("MUXF"):             b["muxf"] += n
    depth = ""
    if os.path.exists(ltp_path):
        m = re.search(r"length=(\d+)", open(ltp_path).read())
        depth = m.group(1) if m else ""
    ver = subprocess.run(["yosys", "-V"], capture_output=True, text=True).stdout.split()[1]
    new = not os.path.exists(out)
    with open(out, "a", newline="") as f:
        w = csv.DictWriter(f, FIELDS)
        if new:
            w.writeheader()
        for blk, c in agg.items():
            w.writerow(dict(W=W, L=L, block=blk, logic_depth=depth, yosys=ver, nout=nout, deq=deq, exp=exp, fe=fe, **c))
    flat = None
    if flat_path and os.path.exists(flat_path):
        mods = json.load(open(flat_path))["modules"]
        flat = count(next(m for n, m in mods.items() if n.lstrip("\\") == "mkDecompressor"))
        with open(out, "a", newline="") as f:
            csv.DictWriter(f, FIELDS).writerow(dict(W=W, L=L, block="_flat_total", logic_depth=depth, yosys=ver, nout=nout, deq=deq, exp=exp, fe=fe, **flat))
    tot = sum(c["luts"] for c in agg.values()), sum(c["ffs"] for c in agg.values())
    print(f"W={W} L={L}: {tot[0]} LUTs, {tot[1]} FFs, logic depth {depth} | " +
          ", ".join(f"{k}={v['luts']}" for k, v in agg.items()) +
          (f" | flattened total {flat['luts']} LUTs" if flat else ""))


if __name__ == "__main__":
    main(*sys.argv[1:11])