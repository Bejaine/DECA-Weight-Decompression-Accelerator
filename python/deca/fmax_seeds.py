"""Fmax seed variance: summarise results/fmax/fmax_seeds.csv (nextpnr seeds 1-5
per design point, `make fmax-seeds`) into results/fmax/fmax_seeds_summary.csv.

    PYTHONPATH=python python -m deca.fmax_seeds [seeds.csv] [results.csv] [out.csv]

Per (W, L): mean / std / min / max Fmax, how often each decompressor block holds
the critical path, and delivered throughput (512 weights x mean Fmax / E1
cycles per tile, million weights/s) at densities 0.1 / 0.3 / 0.5 / 1.0.
"""
import collections, csv, os, statistics as st

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
DENS = (0.1, 0.3, 0.5, 1.0)


def main(seeds=os.path.join(ROOT, "results", "fmax", "fmax_seeds.csv"),
         rows=os.path.join(ROOT, "results", "results.csv"),
         out=os.path.join(ROOT, "results", "fmax", "fmax_seeds_summary.csv")):
    runs = collections.defaultdict(list)
    for r in csv.DictReader(open(seeds)):
        runs[(int(r["W"]), int(r["L"]))].append(r)
    cyc = {(int(r["W"]), int(r["L"]), float(r["d_nominal"])): float(r["cyc_per_tile"])
           for r in csv.DictReader(open(rows)) if r["exp"] == "E1"}
    res = []
    for (W, L), rs in sorted(runs.items()):
        f = [float(r["fmax_mhz"]) for r in rs]
        m = st.mean(f)
        o = {"W": W, "L": L, "seeds": len(f), "fmax_mean": round(m, 2),
             "fmax_std": round(st.stdev(f), 2) if len(f) > 1 else 0.0,
             "fmax_min": min(f), "fmax_max": max(f),
             "crit_blocks": ";".join(f"{b}:{n}" for b, n in
                                     collections.Counter(r["crit_blocks"] for r in rs).most_common())}
        for d in DENS:
            c = cyc.get((W, L, d))
            o[f"mws_d{d}"] = round(512 * m / c) if c else ""
        res.append(o)
    w = csv.DictWriter(open(out, "w", newline=""), list(res[0]))
    w.writeheader(); w.writerows(res)
    for o in res:
        print(f"W{o['W']:>2} L{o['L']:>2}: {o['fmax_mean']:5.1f} +- {o['fmax_std']:.2f} MHz "
              f"[{o['fmax_min']}, {o['fmax_max']}]  {o['crit_blocks']}  "
              + " ".join(str(o[f'mws_d{d}']) for d in DENS))
    print(out)


if __name__ == "__main__":
    import sys
    main(*sys.argv[1:])
