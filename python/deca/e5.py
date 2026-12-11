"""E5: cost of a loadable dequantisation table (DECA's LUT array) vs. our
hard-wired INT4 -> BF16 decoder.

    PYTHONPATH=python python -m deca.e5 [baseline.csv] [deq1.csv]
    (defaults: results/e5/synth_deq0_local.csv results/e5/synth_deq1.csv)

Writes results/e5/e5.csv. deq=0 is the hard-wired build, deq=1 the loadable
one (`make e5`). Both must come from the SAME machine and Verilog: the
hierarchical per-block counts are reproducible across machines, but the
flattened totals move by up to ~7% with the environment (W32/L32: 14,046 here
vs. 15,040 in results/synth.csv, with identical per-block numbers). So the
comparison uses per-block sums; flat totals are listed for reference only.

The table's 16 x 16 = 256 flip-flops live in mkDecompressor, i.e. in the
queues+buffers+control block.
"""
import csv, os, sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
FIELDS = ["W", "L", "deq_luts_hw", "deq_luts_table", "luts_per_lane_hw", "luts_per_lane_table",
          "sum_luts_hw", "sum_luts_table", "extra_luts", "extra_ffs", "deq_share_hw_pct",
          "deq_share_table_pct", "flat_luts_hw", "flat_luts_table"]


def blocks(path, deq):
    d = {}
    for r in csv.DictReader(open(path)):
        if r.get("nout") not in (None, "", "2") or (r.get("deq") or "0") != deq:
            continue
        d.setdefault((int(r["W"]), int(r["L"])), {})[r["block"]] = r
    return d


def main(base, table):
    h, t = blocks(base, "0"), blocks(table, "1")
    out = []
    for W, L in sorted(set(h) & set(t)):
        bh, bt = h[(W, L)], t[(W, L)]
        s = lambda b, k: sum(int(r[k]) for n, r in b.items() if n != "_flat_total")
        dh, dt = int(bh["dequant"]["luts"]), int(bt["dequant"]["luts"])
        out.append(dict(W=W, L=L, deq_luts_hw=dh, deq_luts_table=dt,
                        luts_per_lane_hw=round(dh / L, 1), luts_per_lane_table=round(dt / L, 1),
                        sum_luts_hw=s(bh, "luts"), sum_luts_table=s(bt, "luts"),
                        extra_luts=s(bt, "luts") - s(bh, "luts"), extra_ffs=s(bt, "ffs") - s(bh, "ffs"),
                        deq_share_hw_pct=round(100 * dh / s(bh, "luts"), 1),
                        deq_share_table_pct=round(100 * dt / s(bt, "luts"), 1),
                        flat_luts_hw=bh.get("_flat_total", {}).get("luts", ""),
                        flat_luts_table=bt.get("_flat_total", {}).get("luts", "")))
    os.makedirs(os.path.join(ROOT, "results", "e5"), exist_ok=True)
    dst = os.path.join(ROOT, "results", "e5", "e5.csv")
    with open(dst, "w", newline="") as f:
        w = csv.DictWriter(f, FIELDS)
        w.writeheader()
        w.writerows(out)
    print(f"{'W':>3} {'L':>3} | dequant LUTs hw -> table (per lane) | design LUTs hw -> table  extra | FFs | dequant share")
    for r in out:
        print(f"{r['W']:>3} {r['L']:>3} | {r['deq_luts_hw']:>5} -> {r['deq_luts_table']:>5} "
              f"({r['luts_per_lane_hw']:>4} -> {r['luts_per_lane_table']:>5}) | "
              f"{r['sum_luts_hw']:>6} -> {r['sum_luts_table']:>6} {r['extra_luts']:+6d} | {r['extra_ffs']:+4d} | "
              f"{r['deq_share_hw_pct']:>4}% -> {r['deq_share_table_pct']:>4}%")
    print("wrote", dst)


if __name__ == "__main__":
    a = sys.argv[1:] or [os.path.join(ROOT, "results", "e5", "synth_deq0_local.csv"),
                         os.path.join(ROOT, "results", "e5", "synth_deq1.csv")]
    main(*a)
