"""WP2 / RQ2: area of the butterfly expand network vs. the W x W crossbar.

    PYTHONPATH=python python -m deca.wp2 [crossbar.csv] [butterfly.csv]
    (defaults: results/wp2/synth_exp0_local.csv results/wp2/synth_exp1.csv; `make wp2`)

Both CSVs must come from the same machine and Verilog flow (flattened Yosys
totals move by up to ~7% between environments; per-block counts do not), so
the comparison uses the expand block itself and the per-block sum. The
`logic_depth` column is LUT levels on the longest reg-to-reg path of the
whole flattened design (a proxy; the real timing is the ECP5 Fmax flow).
Writes results/wp2/area.csv.
"""
import csv, os, sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
FIELDS = ["W", "L", "expand_luts_xbar", "expand_luts_bfly", "expand_ratio", "muxf_xbar", "muxf_bfly",
          "sum_luts_xbar", "sum_luts_bfly", "saved_luts", "saved_pct", "expand_share_xbar_pct",
          "expand_share_bfly_pct", "depth_xbar", "depth_bfly", "flat_luts_xbar", "flat_luts_bfly"]


def blocks(path, exp):
    d = {}
    for r in csv.DictReader(open(path)):
        if r.get("nout") not in (None, "", "2") or (r.get("deq") or "0") != "0" or (r.get("exp") or "0") != exp:
            continue
        d.setdefault((int(r["W"]), int(r["L"])), {})[r["block"]] = r
    return d


def main(xbar, bfly, dst=os.path.join(ROOT, "results", "wp2", "area.csv")):
    x, b = blocks(xbar, "0"), blocks(bfly, "1")
    s = lambda blk: sum(int(r["luts"]) for n, r in blk.items() if n != "_flat_total")
    out = []
    for W, L in sorted(set(x) & set(b)):
        bx, bb = x[(W, L)], b[(W, L)]
        ex, eb = int(bx["crossbar"]["luts"]), int(bb["crossbar"]["luts"])
        out.append(dict(W=W, L=L, expand_luts_xbar=ex, expand_luts_bfly=eb, expand_ratio=round(ex / eb, 2),
                        muxf_xbar=bx["crossbar"]["muxf"], muxf_bfly=bb["crossbar"]["muxf"],
                        sum_luts_xbar=s(bx), sum_luts_bfly=s(bb), saved_luts=s(bx) - s(bb),
                        saved_pct=round(100 * (s(bx) - s(bb)) / s(bx), 1),
                        expand_share_xbar_pct=round(100 * ex / s(bx), 1),
                        expand_share_bfly_pct=round(100 * eb / s(bb), 1),
                        depth_xbar=bx["crossbar"]["logic_depth"], depth_bfly=bb["crossbar"]["logic_depth"],
                        flat_luts_xbar=bx.get("_flat_total", {}).get("luts", ""),
                        flat_luts_bfly=bb.get("_flat_total", {}).get("luts", "")))
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    with open(dst, "w", newline="") as f:
        w = csv.DictWriter(f, FIELDS)
        w.writeheader()
        w.writerows(out)
    print(f"{'W':>3} {'L':>3} | expand LUTs xbar -> bfly (x) | design LUTs xbar -> bfly (saved) | expand share | depth")
    for r in out:
        print(f"{r['W']:>3} {r['L']:>3} | {r['expand_luts_xbar']:>6} -> {r['expand_luts_bfly']:>5} ({r['expand_ratio']:>4}x) | "
              f"{r['sum_luts_xbar']:>6} -> {r['sum_luts_bfly']:>6} ({r['saved_pct']:>4}%) | "
              f"{r['expand_share_xbar_pct']:>4}% -> {r['expand_share_bfly_pct']:>4}% | {r['depth_xbar']} -> {r['depth_bfly']}")
    print("wrote", dst)


if __name__ == "__main__":
    a = sys.argv[1:] or [os.path.join(ROOT, "results", "wp2", "synth_exp0_local.csv"),
                         os.path.join(ROOT, "results", "wp2", "synth_exp1.csv")]
    main(*a)
