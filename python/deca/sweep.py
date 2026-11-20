"""Experiment driver.   PYTHONPATH=python python -m deca.sweep <cmd> [opts]

  smoke   bit-exact gate: edge tiles + random tiles, every (W, L)
  e1      measured vs. binomial model, uniform synthetic tiles
  e2      real (or clustered-proxy) sparsity vs. matched uniform tiles
  e6      output buffering: NOUT x consumer period T x hold time R x density
  e6in    input side: memory bandwidth x input FIFO depth (cyclesim sweeps depth)

--backend cyclesim  Python cycle twin (works today, no Bluespec needed)
--backend bluesim   the real RTL: needs `make sim W=.. L=.. [NOUT=..]` binaries
--backend both      runs both and fails loudly if any counter differs
"""
import argparse, csv, os, subprocess, sys
import numpy as np
from . import fmt, model, cyclesim, vectors

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
CONFIGS = [(W, L) for W in (8, 16, 32) for L in (4, 8, 16, 32) if L <= W]
CORE = [(W, L) for W in (8, 16, 32) for L in (4, 8) if L <= W]
FIELDS = ["exp", "backend", "W", "L", "B_bits", "T", "depth", "source", "d_nominal",
          "d_actual", "dispersion", "ntiles", "total", "busy", "bubble", "in_empty",
          "out_full", "cyc_per_tile", "model_binomial", "model_betabinom", "model_exact", "bit_exact",
          "lat_front_avg", "lat_front_max", "lat_in_avg", "lat_in_max", "lat_out_avg", "lat_first",
          "model_lat_front", "nout", "R"]
COUNTERS = ("total", "busy", "bubble", "in_empty", "out_full", "lat_front_sum", "lat_front_max", "lat_in_sum", "lat_in_max", "lat_out_sum", "lat_first")


def sim_binary(W, L, depth, nout=2):
    suffix = "" if nout == 2 else f"_O{nout}"      # matches the Makefile's build dir
    return os.path.join(ROOT, "build", f"W{W}_L{L}_D{depth}{suffix}", "simTb")


def run_backend(backend, W, L, s, B_bits, T, depth, latency=0, tag="run", nout=2, R=0):
    """Returns (bit_exact, counters dict)."""
    if backend == "both":
        ok1, c1 = run_backend("cyclesim", W, L, s, B_bits, T, depth, latency, tag, nout, R)
        ok2, c2 = run_backend("bluesim", W, L, s, B_bits, T, depth, latency, tag, nout, R)
        if c1 != c2:
            sys.exit(f"COUNTER MISMATCH W={W} L={L} NOUT={nout} R={R} {tag}\n  cyclesim {c1}\n  bluesim  {c2}")
        return ok1 and ok2, c2
    if backend == "cyclesim":
        tiles, c = cyclesim.run(W, L, s["bitmap"], s["nz"], s["scale"], s["n"],
                                B_bits=B_bits, T=T, latency=latency, in_depth=depth, nout=nout, R=R)
        cnt = {k: getattr(c, k) for k in COUNTERS}
    else:
        exe = sim_binary(W, L, depth, nout)
        if not os.path.exists(exe):
            sys.exit(f"missing {exe}\n  build it:  make sim W={W} L={L} DEPTH={depth} NOUT={nout}")
        d = os.path.join(ROOT, "vectors", f"{tag}_W{W}_L{L}_O{nout}")
        vectors.write_run(d, s, B_bits=B_bits, T=T, latency=latency, R=R)
        p = subprocess.run([exe], cwd=d, capture_output=True, text=True)
        open(os.path.join(d, "sim.log"), "w").write(p.stdout + p.stderr)
        tiles, row = vectors.parse_sim_output(p.stdout)
        if row is None:
            sys.exit(f"no CSV line from Bluesim, see {d}/sim.log")
        cnt = {k: row[k] for k in COUNTERS}
    errs = vectors.compare(tiles, s["expected"])
    for e in errs[:5]:
        print(f"    MISMATCH W={W} L={L} {tag}: {e}")
    return not errs, cnt


def record(rows, exp, backend, W, L, B_bits, T, depth, source, d_nom, s, ok, cnt, nout=2, R=0):
    bits = np.concatenate(s["bits"])
    d_act = float(bits.mean())
    n = s["n"]
    rows.append(dict(
        exp=exp, backend=backend, W=W, L=L, B_bits=B_bits, T=T, depth=depth, source=source,
        d_nominal=d_nom, d_actual=round(d_act, 5),
        dispersion=round(model.dispersion_index(bits, W), 4), ntiles=n,
        **{k: cnt[k] for k in ("total", "busy", "bubble", "in_empty", "out_full")},
        lat_front_avg=round(cnt["lat_front_sum"] / n, 4), lat_front_max=cnt["lat_front_max"],
        lat_in_avg=round(cnt["lat_in_sum"] / n, 4), lat_in_max=cnt["lat_in_max"],
        lat_out_avg=round(cnt["lat_out_sum"] / n, 4), lat_first=cnt["lat_first"],
        model_lat_front=round(sum(model.tile_latency_front(b, W, L) for b in s["bits"]) / n, 4),
        nout=nout, R=R,
        cyc_per_tile=round(cnt["total"] / n, 4),
        model_binomial=round(model.binomial_cycles_per_tile(W, L, d_act), 4),
        model_betabinom=round(model.betabinom_cycles_per_tile(W, L, d_act, model.dispersion_index(bits, W)), 4),
        model_exact=round(sum(model.exact_cycles_per_tile(b, W, L)[0] for b in s["bits"]) / n, 4),
        bit_exact=int(ok)))


def save(rows, path):
    """Append rows; if the file was written by an older version with fewer
    columns, rewrite it with the new header (old rows get blanks)."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    old = list(csv.DictReader(open(path))) if os.path.exists(path) else []
    if old and list(old[0].keys()) != FIELDS:
        with open(path, "w", newline="") as f:
            w = csv.DictWriter(f, FIELDS, restval="")
            w.writeheader()
            w.writerows({k: r.get(k, "") for k in FIELDS} for r in old)
    new = not os.path.exists(path)
    with open(path, "a", newline="") as f:
        w = csv.DictWriter(f, FIELDS)
        if new:
            w.writeheader()
        w.writerows(rows)
    print(f"appended {len(rows)} rows to {path}")


# ---------------------------------------------------------------------------
def pick_configs(a):
    if a.only:
        return [tuple(int(x) for x in a.only.split(":"))]
    return CONFIGS if a.all else CORE


def cmd_smoke(a):
    rng, bad = np.random.default_rng(0), 0
    edge = [(q, e) for _, q, e in fmt.edge_tiles()]
    rnd = [fmt.random_tile(rng, d) for d in (0.0, 0.5, 0.9, 1.0) for _ in range(2)]
    s = vectors.build_stream(edge + rnd)
    for W, L in pick_configs(a):
        res = []
        for B, T, lat, R in ((4096, 0, 0, 0), (512, 16, 0, 0), (12, 16, 7, 0), (64, 40, 0, 0),
                             (4096, 24, 0, 24)):
            ok, cnt = run_backend(a.backend, W, L, s, B, T, a.depth, lat, tag="smoke", nout=a.nout, R=R)
            res.append(ok)
        bad += not all(res)
        print(f"W={W:2d} L={L:2d} NOUT={a.nout}  {'PASS' if all(res) else 'FAIL'}  ({s['n']} tiles x 5 memory/consumer settings)")
    print("SMOKE", "FAILED" if bad else "PASSED: bit-exact on every configuration")
    sys.exit(1 if bad else 0)


def cmd_e1(a):
    rows = []
    for W, L in pick_configs(a):
        for d10 in range(1, 11):
            d = d10 / 10
            rng = np.random.default_rng(1000 * W + 10 * L + d10)
            s = vectors.build_stream([fmt.random_tile(rng, d) for _ in range(a.tiles)])
            # T=0, B huge: isolates the decompression rate (the model's C_decomp)
            ok, cnt = run_backend(a.backend, W, L, s, 4096, 0, a.depth, tag=f"e1_d{d10}")
            record(rows, "E1", a.backend, W, L, 4096, 0, a.depth, "uniform", d, s, ok, cnt)
        r = rows[-10:]
        rtl = max(abs(x["busy"] / x["ntiles"] - x["model_exact"]) for x in r)
        smp = max(abs(x["model_exact"] / x["model_binomial"] - 1) for x in r)
        fill = sorted({x["total"] - x["busy"] for x in r})
        print(f"W={W:2d} L={L:2d}  RTL busy vs exact counter: max {rtl:.4f} cyc/tile | "
              f"exact vs binomial (sampling): max {100 * smp:.2f}% | fill cycles/run {fill} | "
              f"bit-exact={all(x['bit_exact'] for x in r)}")
    save(rows, a.out)


def cmd_e2(a):
    """Real tiles (npz from real_weights.py) vs uniform tiles at the SAME
    post-quantisation density. Without --weights uses the clustered proxy."""
    rows, rng = [], np.random.default_rng(7)
    sets = []
    if a.weights:
        for path in a.weights:
            z = np.load(path)
            idx = rng.permutation(len(z["q"]))[: a.tiles]
            sets.append((str(z["label"]), float(z["d_nominal"]), [(z["q"][i], z["e"][i]) for i in idx]))
    else:
        for d in (0.3, 0.5, 0.7):
            for conc in (8.0, 2.0, 0.5):
                sets.append((f"clustered_c{conc:g}", d,
                             [fmt.clustered_tile(rng, d, conc) for _ in range(a.tiles)]))
    for label, d_nom, tiles in sets:
        s = vectors.build_stream(tiles)
        d_act = float(np.concatenate(s["bits"]).mean())
        su = vectors.build_stream([fmt.random_tile(rng, d_act) for _ in range(len(tiles))])
        for W, L in pick_configs(a):
            for src, st in ((label, s), ("uniform_matched", su)):
                ok, cnt = run_backend(a.backend, W, L, st, 4096, 0, a.depth, tag="e2")
                record(rows, "E2", a.backend, W, L, 4096, 0, a.depth, src, d_nom, st, ok, cnt)
            real, uni = rows[-2], rows[-1]
            bt = real["busy"] / real["ntiles"]
            print(f"{label:>26s} d={d_act:.3f} W={W:2d} L={L:2d} disp={real['dispersion']:5.2f} | "
                  f"RTL busy/tile {bt:6.2f} (exact {real['model_exact']:6.2f}) | "
                  f"vs binomial {100 * (bt / real['model_binomial'] - 1):+5.2f}% | "
                  f"vs beta-binomial {100 * (bt / real['model_betabinom'] - 1):+5.2f}% | "
                  f"matched-uniform {100 * (uni['busy'] / uni['ntiles'] / uni['model_binomial'] - 1):+5.2f}%")
    save(rows, a.out)


E6_POINTS = ((32, 32), (32, 8), (16, 16))
E6_NOUT = (1, 2, 3)


def cmd_e6(a):
    """Output buffering. Memory is not a limit (B = 4096 bits/cycle), so the
    tile period is set by decompression vs. the consumer. For each consumer
    period T, R = 0 (copies the tile out at once) and R = T (reads it in
    place, holding the buffer for its whole operation)."""
    rows = []
    for W, L in E6_POINTS:
        for d in (0.3, 0.7):
            rng = np.random.default_rng(int(d * 10) + W + 100 * L)
            s = vectors.build_stream([fmt.random_tile(rng, d) for _ in range(a.tiles)])
            for T in (16, 32, 64):
                for R in (0, T):
                    for nout in E6_NOUT:
                        ok, cnt = run_backend(a.backend, W, L, s, 4096, T, a.depth, tag="e6",
                                              nout=nout, R=R)
                        record(rows, "E6", a.backend, W, L, 4096, T, a.depth, "uniform", d, s, ok, cnt,
                               nout=nout, R=R)
                    r = rows[-3:]
                    print(f"W={W:2d} L={L:2d} d={d} T={T:2d} R={R:2d} | cyc/tile "
                          + "  ".join(f"N{x['nout']}={x['cyc_per_tile']:6.2f}" for x in r)
                          + " | lat_in avg " + "  ".join(f"N{x['nout']}={x['lat_in_avg']:6.1f}" for x in r)
                          + f" | bit-exact={all(x['bit_exact'] for x in r)}")
    save(rows, a.out)


def cmd_e6in(a):
    rows = []
    for W, L in ((32, 8), (32, 32), (16, 8)):
        for d in (0.3, 0.7, 1.0):
            rng = np.random.default_rng(int(d * 10) + W)
            s = vectors.build_stream([fmt.random_tile(rng, d) for _ in range(a.tiles)])
            for B_bytes in (1, 2, 4, 8, 16):
                for depth in ((2, 4, 8) if a.backend == "cyclesim" else (a.depth,)):
                    ok, cnt = run_backend(a.backend, W, L, s, 8 * B_bytes, 16, depth, tag="e6")
                    record(rows, "E6in", a.backend, W, L, 8 * B_bytes, 16, depth, "uniform", d, s, ok, cnt)
    save(rows, a.out)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("cmd", choices=["smoke", "e1", "e2", "e6", "e6in"])
    p.add_argument("--backend", default="cyclesim", choices=["cyclesim", "bluesim", "both"])
    p.add_argument("--tiles", type=int, default=32, help="tiles per run (max 256)")
    p.add_argument("--depth", type=int, default=2, help="input FIFO depth")
    p.add_argument("--nout", type=int, default=2, help="output tile buffers of the Bluesim binary (smoke)")
    p.add_argument("--all", action="store_true", help="include the L=16/32 points")
    p.add_argument("--only", metavar="W:L", help="run a single design point, e.g. 8:8")
    p.add_argument("--weights", nargs="*", help="npz files from real_weights.py (e2)")
    p.add_argument("--out", default=os.path.join(ROOT, "results", "results.csv"))
    a = p.parse_args()
    {"smoke": cmd_smoke, "e1": cmd_e1, "e2": cmd_e2, "e6": cmd_e6, "e6in": cmd_e6in}[a.cmd](a)


if __name__ == "__main__":
    main()
