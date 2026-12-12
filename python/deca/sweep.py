"""Experiment driver.   PYTHONPATH=python python -m deca.sweep <cmd> [opts]

  smoke   bit-exact gate: edge tiles + random tiles, every (W, L)
  e1      measured vs. binomial model, uniform synthetic tiles
  e2      real (or clustered-proxy) sparsity vs. matched uniform tiles
  e3      Roof-Surface regions: bandwidth x density x T x memory latency M,
          measured bound (stall counters) vs. the max-of-rates model
  e6      output buffering: NOUT x consumer period T x hold time R x density
  e6in    input buffering: memory latency M x input queue depth (Little's law)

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
          "model_lat_front", "nout", "R", "M",
          "model_decomp", "model_mem_bw", "model_mem_lat", "model_roof", "model_bound", "measured_bound"]
COUNTERS = ("total", "busy", "bubble", "in_empty", "out_full", "lat_front_sum", "lat_front_max", "lat_in_sum", "lat_in_max", "lat_out_sum", "lat_first")


DEQ = int(os.environ.get("DECA_DEQ", "0"))      # E5: 1 = loadable-LUT Bluesim build (make DEQ=1)
EXP = int(os.environ.get("DECA_EXP", "0"))      # WP2: 1 = butterfly expand build (make EXP=1)
FE = int(os.environ.get("DECA_FE", "0"))        # 1|2 = front-end precompute (make FE=1|2)


def sim_binary(W, L, depth, nout=2):
    suffix = ("" if nout == 2 else f"_O{nout}") + ("_LUT" if DEQ == 1 else "") + ("_BF" if EXP == 1 else "") + {0: "", 1: "_FE", 2: "_FE2"}[FE]   # matches the Makefile's build dir
    return os.path.join(ROOT, "build", f"W{W}_L{L}_D{depth}{suffix}", "simTb")


def run_backend(backend, W, L, s, B_bits, T, depth, latency=0, tag="run", nout=2, R=0, M=0):
    """Returns (bit_exact, counters dict)."""
    if backend == "both":
        ok1, c1 = run_backend("cyclesim", W, L, s, B_bits, T, depth, latency, tag, nout, R, M)
        ok2, c2 = run_backend("bluesim", W, L, s, B_bits, T, depth, latency, tag, nout, R, M)
        if c1 != c2:
            sys.exit(f"COUNTER MISMATCH W={W} L={L} D={depth} NOUT={nout} R={R} M={M} B={B_bits} T={T} {tag}\n  cyclesim {c1}\n  bluesim  {c2}")
        return ok1 and ok2, c2
    if backend == "cyclesim":
        tiles, c = cyclesim.run(W, L, s["bitmap"], s["nz"], s["scale"], s["n"],
                                B_bits=B_bits, T=T, latency=latency, in_depth=depth, nout=nout, R=R, M=M)
        cnt = {k: getattr(c, k) for k in COUNTERS}
    else:
        exe = sim_binary(W, L, depth, nout)
        if not os.path.exists(exe):
            sys.exit(f"missing {exe}\n  build it:  make sim W={W} L={L} DEPTH={depth} NOUT={nout}")
        d = os.path.join(ROOT, "vectors", f"{tag}_W{W}_L{L}_D{depth}_O{nout}")
        vectors.write_run(d, s, B_bits=B_bits, T=T, latency=latency, R=R, M=M)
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


def classify(cnt):
    """Measured bound from the stall counters of rl_front: memory if it waited
    for input more than for the output side, matrix if blocked by a full
    output side, else decompression (busy, incl. bubbles)."""
    tot = cnt["busy"] + cnt["in_empty"] + cnt["out_full"]
    share = dict(mem=cnt["in_empty"] / tot, matrix=cnt["out_full"] / tot)
    k = max(share, key=share.get)
    return k if share[k] > 0.10 else "decomp"


def record(rows, exp, backend, W, L, B_bits, T, depth, source, d_nom, s, ok, cnt, nout=2, R=0, M=0):
    bits = np.concatenate(s["bits"])
    d_act = float(bits.mean())
    n = s["n"]
    exact = sum(model.exact_cycles_per_tile(b, W, L)[0] for b in s["bits"]) / n
    # Roof-Surface with the exact decompression time, so E3 isolates the
    # memory / decompression / matrix interaction from the binomial question
    roof = model.roof_cycles(W, L, d_act, B_bits, T, M, depth, len(s["nz"]) / n, decomp=exact)
    rows.append(dict(
        exp=exp, backend=backend, W=W, L=L, B_bits=B_bits, T=T, depth=depth, source=source,
        d_nominal=d_nom, d_actual=round(d_act, 5),
        dispersion=round(model.dispersion_index(bits, W), 4), ntiles=n,
        **{k: cnt[k] for k in ("total", "busy", "bubble", "in_empty", "out_full")},
        lat_front_avg=round(cnt["lat_front_sum"] / n, 4), lat_front_max=cnt["lat_front_max"],
        lat_in_avg=round(cnt["lat_in_sum"] / n, 4), lat_in_max=cnt["lat_in_max"],
        lat_out_avg=round(cnt["lat_out_sum"] / n, 4), lat_first=cnt["lat_first"],
        model_lat_front=round(sum(model.tile_latency_front(b, W, L) for b in s["bits"]) / n, 4),
        nout=nout, R=R, M=M,
        cyc_per_tile=round(cnt["total"] / n, 4),
        model_binomial=round(model.binomial_cycles_per_tile(W, L, d_act), 4),
        model_betabinom=round(model.betabinom_cycles_per_tile(W, L, d_act, model.dispersion_index(bits, W)), 4),
        model_exact=round(exact, 4),
        model_decomp=round(roof["decomp"], 4), model_mem_bw=round(roof["mem_bw"], 4),
        model_mem_lat=round(roof["mem_lat"], 4), model_roof=round(roof["tile"], 4),
        model_bound=roof["bound"], measured_bound=classify(cnt),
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
    a.settings = ((4096, 0, 0, 0, 0), (512, 16, 0, 0, 0), (12, 16, 7, 0, 0), (64, 40, 0, 0, 0),
                  (4096, 24, 0, 24, 0), (96, 16, 3, 0, 9))
    edge = [(q, e) for _, q, e in fmt.edge_tiles()]
    rnd = [fmt.random_tile(rng, d) for d in (0.0, 0.5, 0.9, 1.0) for _ in range(2)]
    s = vectors.build_stream(edge + rnd)
    for W, L in pick_configs(a):
        res = []
        for B, T, lat, R, M in a.settings:
            ok, cnt = run_backend(a.backend, W, L, s, B, T, a.depth, lat, tag="smoke", nout=a.nout,
                                  R=R, M=M)
            res.append(ok)
        bad += not all(res)
        print(f"W={W:2d} L={L:2d} NOUT={a.nout}  {'PASS' if all(res) else 'FAIL'}  ({s['n']} tiles x {len(a.settings)} memory/consumer settings)")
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


E3_POINTS = ((32, 8), (32, 32))


def cmd_e3(a):
    """Roof-Surface regions (DECA Sec. 4) on the RTL. Default design (input
    depth 2, NOUT 2, copy-out consumer). Each point is labelled from its stall
    counters and compared with max(decomp, mem_bw, mem_lat, T)."""
    rows = []
    for W, L in E3_POINTS:
        for d in (0.1, 0.3, 0.5, 0.7, 1.0):
            rng = np.random.default_rng(int(d * 10) + 7 * W + L)
            s = vectors.build_stream([fmt.random_tile(rng, d) for _ in range(a.tiles)])
            for M in (0, 20):
                for T in (16, 32):
                    for B in (16, 32, 64, 128):
                        ok, cnt = run_backend(a.backend, W, L, s, B, T, a.depth, tag="e3", M=M)
                        record(rows, "E3", a.backend, W, L, B, T, a.depth, "uniform", d, s, ok, cnt, M=M)
    agree = sum(r["measured_bound"] == r["model_bound"].replace("mem_bw", "mem").replace("mem_lat", "mem")
                for r in rows)
    err = [r["cyc_per_tile"] / r["model_roof"] - 1 for r in rows]
    print(f"E3: {len(rows)} points | bound agrees with the model at {agree} | "
          f"measured vs max-of-rates: mean {100 * np.mean(err):+.1f}%, max {100 * max(err):+.1f}% | "
          f"bit-exact={all(r['bit_exact'] for r in rows)}")
    for r in sorted(rows, key=lambda r: -r["cyc_per_tile"] / r["model_roof"])[:8]:
        print(f"   worst: W={r['W']} L={r['L']} d={r['d_nominal']} M={r['M']} T={r['T']} B={r['B_bits']} | "
              f"measured {r['cyc_per_tile']:.1f} vs model {r['model_roof']:.1f} ({r['model_bound']}; "
              f"decomp {r['model_decomp']:.1f} mem_bw {r['model_mem_bw']:.1f} mem_lat {r['model_mem_lat']:.1f})")
    save(rows, a.out)


E6IN_POINTS = ((32, 32), (32, 8))
E6IN_DEPTHS = (2, 4, 8, 16, 32, 64)
E6IN_LAT = (0, 4, 8, 16, 32, 64)


def cmd_e6in(a):
    """Input buffering: memory latency M x input queue depth, everything else
    unconstrained (B = 4096 bits/cycle, T = 0). Little's law says a queue
    must hold ~ rate x (M + 2) entries to hide the latency."""
    rows = []
    for W, L in E6IN_POINTS:
        rng = np.random.default_rng(W + L)
        s = vectors.build_stream([fmt.random_tile(rng, 0.5) for _ in range(a.tiles)])
        for depth in E6IN_DEPTHS:
            for M in E6IN_LAT:
                ok, cnt = run_backend(a.backend, W, L, s, 4096, 0, depth, tag="e6in", M=M)
                record(rows, "E6in", a.backend, W, L, 4096, 0, depth, "uniform", 0.5, s, ok, cnt, M=M)
            r = rows[-len(E6IN_LAT):]
            print(f"W={W} L={L} depth={depth:2d} | cyc/tile " +
                  "  ".join(f"M{x['M']}={x['cyc_per_tile']:6.1f}" for x in r) +
                  " | model " + "  ".join(f"{x['model_roof']:6.1f}" for x in r) +
                  f" | bit-exact={all(x['bit_exact'] for x in r)}")
    save(rows, a.out)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("cmd", choices=["smoke", "e1", "e2", "e3", "e6", "e6in"])
    p.add_argument("--backend", default="cyclesim", choices=["cyclesim", "bluesim", "both"])
    p.add_argument("--tiles", type=int, default=32, help="tiles per run (max 256)")
    p.add_argument("--depth", type=int, default=2, help="input FIFO depth")
    p.add_argument("--nout", type=int, default=2, help="output tile buffers of the Bluesim binary (smoke)")
    p.add_argument("--all", action="store_true", help="include the L=16/32 points")
    p.add_argument("--only", metavar="W:L", help="run a single design point, e.g. 8:8")
    p.add_argument("--weights", nargs="*", help="npz files from real_weights.py (e2)")
    p.add_argument("--out", default=os.path.join(ROOT, "results", "results.csv"))
    a = p.parse_args()
    {"smoke": cmd_smoke, "e1": cmd_e1, "e2": cmd_e2, "e3": cmd_e3, "e6": cmd_e6, "e6in": cmd_e6in}[a.cmd](a)


if __name__ == "__main__":
    main()
