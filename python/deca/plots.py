"""Plots 1-6 from results/results.csv and results/synth.csv.
    PYTHONPATH=python python -m deca.plots [--backend cyclesim|bluesim]
Colour = L (fixed order), marker/panel = W. One y-axis per panel."""
import argparse, csv, os
from collections import defaultdict
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from . import model

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
L_COLOR = {4: "#2a78d6", 8: "#eb6834", 16: "#1baf7a", 32: "#eda100"}   # validated order
BLOCK_COLOR = {"crossbar": "#2a78d6", "aligner": "#eb6834", "sd_fill": "#6250d6",
               "dequant": "#1baf7a", "scale": "#eda100", "queues+buffers+control": "#8a8a85"}
W_MARK = {8: "o", 16: "s", 32: "^"}
INK, MUTED, GRID = "#1a1a19", "#6b6a63", "#e6e5df"

plt.rcParams.update({"font.size": 10, "axes.edgecolor": GRID, "axes.labelcolor": INK,
                     "xtick.color": MUTED, "ytick.color": MUTED, "axes.grid": True,
                     "grid.color": GRID, "grid.linewidth": 0.8, "axes.spines.top": False,
                     "axes.spines.right": False, "legend.frameon": False,
                     "figure.facecolor": "#fcfcfb", "axes.facecolor": "#fcfcfb",
                     "axes.titlesize": 11, "axes.titleweight": "bold", "axes.titlelocation": "left"})


def load_synth(path):
    """E4 rows only: the default double-buffered design (NOUT = 2; files from
    before the nout column count as 2)."""
    rows = [r for r in load(path) if r.get("nout") in (None, "", "2")]
    return list({(r["W"], r["L"], r["block"]): r for r in rows}.values())


def load(path, key=None):
    """Read a CSV; if `key` is given, keep only the LAST row per key so
    re-running a sweep replaces old points instead of duplicating them."""
    rows = list(csv.DictReader(open(path))) if os.path.exists(path) else []
    if key:
        rows = list({tuple(r[k] for k in key): r for r in rows}.values())
    return rows


def num(r, *keys):
    return [float(r[k]) for k in keys]


def plot1(rows, out):
    r1 = [r for r in rows if r["exp"] == "E1"]
    if not r1:
        return
    Ws = sorted({int(r["W"]) for r in r1})
    fig, axs = plt.subplots(1, len(Ws), figsize=(4.2 * len(Ws), 3.8), sharey=True, squeeze=False)
    xs = [i / 100 for i in range(1, 101)]
    for ax, W in zip(axs[0], Ws):
        for L in sorted({int(r["L"]) for r in r1 if int(r["W"]) == W}):
            ax.plot(xs, [model.binomial_cycles_per_tile(W, L, d) for d in xs],
                    color=L_COLOR[L], lw=2, label=f"L = {L}  model")
            pts = [r for r in r1 if int(r["W"]) == W and int(r["L"]) == L]
            ax.plot([float(r["d_actual"]) for r in pts], [float(r["cyc_per_tile"]) for r in pts],
                    ls="", marker="o", ms=6, mfc="#fcfcfb", mec=L_COLOR[L], mew=1.8, label=f"L = {L}  measured")
        ax.set_title(f"W = {W}")
        ax.set_xlabel("density (fraction nonzero)")
    axs[0][0].set_ylabel("cycles per tile")
    axs[0][-1].legend(fontsize=8, loc="upper left")
    fig.suptitle("E1  Measured cycles per tile vs. the binomial bubble model (uniform sparsity)",
                 x=0.01, ha="left", fontsize=12, fontweight="bold")
    fig.tight_layout(); fig.savefig(out, dpi=160); plt.close(fig); print("wrote", out)


def plot2(rows, out):
    """Parity plot. x: error predicted by the beta-binomial model (binomial +
    measured dispersion). y: measured error vs. DECA's binomial model.
    Points on the diagonal = the one-parameter correction explains real
    sparsity; distance from y=0 = how wrong the uniform assumption is."""
    r2 = [r for r in rows if r["exp"] == "E2" and r["source"] != "uniform_matched"
          and r.get("model_betabinom")]
    if not r2:
        return
    fig, ax = plt.subplots(figsize=(6.4, 5.0))
    xs, ys, seen = [], [], set()
    for r in r2:
        W, L = int(r["W"]), int(r["L"])
        n = float(r["ntiles"])
        meas = float(r["busy"]) / n
        bi, bb = float(r["model_binomial"]), float(r["model_betabinom"])
        x, y = 100 * (bb / bi - 1), 100 * (meas / bi - 1)
        xs.append(x); ys.append(y)
        lab = f"W={W}, L={L}"
        ax.plot(x, y, ls="", marker=W_MARK[W], ms=7, mfc=L_COLOR.get(L, MUTED), mec="#fcfcfb", mew=1.2,
                label=None if lab in seen else lab)
        seen.add(lab)
    lo, hi = min(xs + ys + [0]) - 1, max(xs + ys + [0]) + 1
    ax.plot([lo, hi], [lo, hi], color=MUTED, lw=1, ls="--")
    ax.axhline(0, color=GRID, lw=1.2)
    ax.text(hi, hi, " beta-binomial exact", ha="right", va="bottom", fontsize=8, color=MUTED, rotation=45,
            rotation_mode="anchor")
    ax.set_xlim(lo, hi); ax.set_ylim(lo, hi); ax.set_aspect("equal")
    ax.set_xlabel("predicted by beta-binomial (binomial + measured dispersion), % vs. binomial")
    ax.set_ylabel("measured RTL cycles/tile, % vs. binomial")
    ax.set_title("E2  Real pruned weights: binomial error and its correction")
    ax.legend(fontsize=8, ncol=2, loc="upper left")
    fig.tight_layout(); fig.savefig(out, dpi=160); plt.close(fig); print("wrote", out)


def plot3(syn, out):
    if not syn:
        return
    area = defaultdict(dict)
    for r in syn:
        if not r["block"].startswith("_"):
            area[(int(r["W"]), int(r["L"]))][r["block"]] = int(r["luts"])
    Ls = sorted({k[1] for k in area})
    fig, axs = plt.subplots(1, len(Ls), figsize=(3.4 * len(Ls) + 1.5, 3.9), sharey=True, squeeze=False)
    for ax, L in zip(axs[0], Ls):
        Ws = sorted(W for (W, l) in area if l == L)
        bottom = [0] * len(Ws)
        for blk, col in BLOCK_COLOR.items():
            v = [area[(W, L)].get(blk, 0) for W in Ws]
            ax.bar(range(len(Ws)), v, 0.55, bottom=bottom, color=col, edgecolor="#fcfcfb",
                   linewidth=2, label=blk)
            bottom = [b + x for b, x in zip(bottom, v)]
        for i, t in enumerate(bottom):
            ax.text(i, t, f"{t:,}", ha="center", va="bottom", fontsize=8, color=INK)
        ax.set_xticks(range(len(Ws))); ax.set_xticklabels([f"W={W}" for W in Ws])
        ax.set_xlim(-0.6, 2.6)                 # same bar width in every panel
        ax.set_title(f"L = {L}"); ax.grid(axis="x", visible=False)
    axs[0][0].set_ylabel("LUT6 (Yosys, xc7)")
    axs[0][-1].legend(fontsize=8, loc="upper left", bbox_to_anchor=(1.0, 1.0))
    fig.suptitle("E4  LUTs by block", x=0.01, ha="left", fontsize=12, fontweight="bold")
    fig.tight_layout(); fig.savefig(out, dpi=160, bbox_inches="tight"); plt.close(fig); print("wrote", out)


def plot4(syn, out, density=0.5, T=16):
    if not syn:
        return
    luts, flat = defaultdict(int), {}
    for r in syn:
        k = (int(r["W"]), int(r["L"]))
        if r["block"] == "_flat_total":
            flat[k] = int(r["luts"])
        elif not r["block"].startswith("_"):
            luts[k] += int(r["luts"])
    luts.update(flat)          # prefer the flattened total when it exists
    pts = [(W, L, a, 1000.0 / model.binomial_cycles_per_tile(W, L, density)) for (W, L), a in luts.items()]
    need = 1000.0 / T
    eff = max(pts, key=lambda p: p[3] / p[2])
    ok = [p for p in pts if p[3] >= need - 1e-6]
    fig, ax = plt.subplots(figsize=(7.2, 4.4))
    ax.axhline(need, color=MUTED, lw=1, ls="--")
    ax.text(min(p[2] for p in pts), need + 1, f"consumer rate: 1 tile / {T} cycles", va="bottom", ha="left",
            fontsize=8, color=MUTED)
    for W, L, a, t in pts:
        ax.plot(a, t, ls="", marker=W_MARK[W], ms=9, mfc=L_COLOR.get(L, MUTED), mec="#fcfcfb", mew=1.5)
        ax.annotate(f"W{W}/L{L}", (a, t), textcoords="offset points", xytext=(7, 4), fontsize=8, color=INK)
    ax.plot(eff[2], eff[3], ls="", marker="o", ms=20, mfc="none", mec=INK, mew=1.2)
    ax.annotate("most tiles per LUT", (eff[2], eff[3]), textcoords="offset points", xytext=(0, 18),
                ha="center", fontsize=8, color=MUTED)
    if ok:
        best = min(ok, key=lambda p: p[2])
        ax.plot(best[2], best[3], ls="", marker="s", ms=20, mfc="none", mec=INK, mew=1.2)
        ax.annotate("smallest design that keeps up", (best[2], best[3]), textcoords="offset points",
                    xytext=(-16, -4), ha="right", va="center", fontsize=8, color=MUTED)
    ax.set_xlabel("LUT6, whole decompressor" + (" (flattened synthesis)" if flat else "") +
                  "; FFs ~17-19k in every design, mostly the two tile buffers")
    ax.set_ylabel(f"tiles per 1000 cycles at density {density}")
    ax.set_ylim(top=need * 1.15)
    ax.set_title("E4  Throughput vs. area")
    fig.tight_layout(); fig.savefig(out, dpi=160); plt.close(fig); print("wrote", out)


# E6: colour = NOUT (categorical slots 1-3 in fixed order), panel = design
# point, row = consumer mode. Static PNGs like plots 1-4, so no hover layer.
NOUT_COLOR = {1: "#2a78d6", 2: "#eb6834", 3: "#1baf7a"}
E6_PANELS = ((32, 32, "0.3"), (32, 8, "0.3"), (32, 8, "0.7"), (16, 16, "0.3"))
E6_MODES = (("copy-out consumer (R = 0)", lambda T: 0),
            ("in-place consumer (R = T)", lambda T: T))


def _label_ends(ax, ends, gap=10):
    """Direct labels at line ends, nudged apart vertically (>= gap points)
    so coinciding lines don't print on top of each other."""
    fig = ax.figure
    fig.canvas.draw()
    to_pt = 72.0 / fig.dpi
    ys = [(ax.transData.transform(p)[1] * to_pt, n, p) for _, n, p in sorted(ends)]
    placed = []
    for y, n, p in ys:
        y2 = max(y, placed[-1] + gap) if placed else y
        placed.append(y2)
        ax.annotate(f"NOUT {n}", p, textcoords="offset points", xytext=(8, y2 - y),
                    va="center", fontsize=8, color=INK)


def _e6_grid(rows, out, metric, ylabel, title, ideal=None):
    r6 = [r for r in rows if r["exp"] == "E6"]
    if not r6:
        return
    idx = {(int(r["W"]), int(r["L"]), r["d_nominal"], int(r["T"]), int(r["R"]), int(r["nout"])): r
           for r in r6}
    Ts = sorted({int(r["T"]) for r in r6})
    fig, axs = plt.subplots(2, len(E6_PANELS), figsize=(3.3 * len(E6_PANELS) + 0.6, 6.6),
                            sharex=True, squeeze=False)
    for row, (mode, Rof) in enumerate(E6_MODES):
        for col, (W, L, d) in enumerate(E6_PANELS):
            ax = axs[row][col]
            if ideal:
                ys = [ideal(idx[(W, L, d, T, Rof(T), 2)], T) for T in Ts]
                ax.plot(Ts, ys, color=MUTED, lw=1, ls="--", zorder=1,
                        label="ideal: max(T, decompression)")
            ends = []
            # draw 3, 2, 1 so NOUT = 1 (the one that differs) is on top where lines coincide
            for n in sorted(NOUT_COLOR, reverse=True):
                pts = [(T, metric(idx[(W, L, d, T, Rof(T), n)])) for T in Ts
                       if (W, L, d, T, Rof(T), n) in idx]
                if not pts:
                    continue
                ax.plot([p[0] for p in pts], [p[1] for p in pts], color=NOUT_COLOR[n], lw=2,
                        marker="o", ms=8, mec="#fcfcfb", mew=2, zorder=3 + (3 - n),
                        label=f"NOUT = {n}")
                ends.append((pts[-1][1], n, pts[-1]))
            if col == len(E6_PANELS) - 1:              # direct labels in the last panel only
                _label_ends(ax, ends)
            ax.set_xscale("log", base=2)
            ax.set_xticks(Ts); ax.set_xticklabels([str(T) for T in Ts]); ax.minorticks_off()
            ax.set_ylim(bottom=0)
            if row == 0:
                ax.set_title(f"W={W}, L={L}, d={d}")
            if row == 1:
                ax.set_xlabel("consumer period T (cycles)")
            if col == 0:
                ax.set_ylabel(f"{mode}\n{ylabel}")
    h, l = axs[0][-1].get_legend_handles_labels()
    order = sorted(range(len(l)), key=lambda i: (not l[i].startswith("ideal"), l[i]))
    axs[0][-1].legend([h[i] for i in order], [l[i] for i in order], fontsize=8,
                      loc="upper left", bbox_to_anchor=(1.25, 1.0))
    fig.suptitle(title, x=0.01, ha="left", fontsize=12, fontweight="bold")
    fig.tight_layout()
    fig.text(0.01, -0.01, "Memory is not a limit (B = 4096 bits/cycle), 64 tiles per point. "
             "Where lines coincide, NOUT 1 is drawn on top of 2, and 2 on top of 3.",
             ha="left", va="top", fontsize=8, color=MUTED)
    fig.savefig(out, dpi=160, bbox_inches="tight"); plt.close(fig); print("wrote", out)


def plot5(rows, out):
    """Throughput: cycles per tile. One buffer serialises decompression and an
    in-place consumer (~T + D); two overlap them (~max(T, D))."""
    _e6_grid(rows, out, lambda r: float(r["cyc_per_tile"]), "cycles per tile (lower is better)",
             "E6  Output buffering: throughput",
             ideal=lambda r, T: max(T, float(r["model_exact"])))


def plot6(rows, out):
    """Latency: first bitmap word in -> tile written to an output buffer."""
    _e6_grid(rows, out, lambda r: float(r["lat_in_avg"]), "input-to-output latency (cycles)",
             "E6  Output buffering: tile latency")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--backend", default=None, help="only plot rows from this backend")
    p.add_argument("--synth", default=None,
                   help="synth CSV for plots 3-4 only (e.g. results/yosys-0.68/synth.csv); "
                        "the plots go next to it and plots 1-2 are skipped")
    a = p.parse_args()
    if a.synth:
        syn = load_synth(a.synth)
        o = lambda n: os.path.join(os.path.dirname(os.path.abspath(a.synth)), n)
        plot3(syn, o("plot3_e4_luts_by_block.png"))
        plot4(syn, o("plot4_e4_throughput_vs_area.png"))
        return
    rows = load(os.path.join(ROOT, "results", "results.csv"),
                key=("exp", "backend", "W", "L", "B_bits", "T", "depth", "source", "d_nominal",
                     "nout", "R"))
    if a.backend:
        rows = [r for r in rows if r["backend"] == a.backend]
    syn = load_synth(os.path.join(ROOT, "results", "synth.csv"))
    o = lambda n: os.path.join(ROOT, "results", n)
    plot1(rows, o("plot1_e1_model_vs_measured.png"))
    plot2(rows, o("plot2_e2_real_vs_uniform.png"))
    plot3(syn, o("plot3_e4_luts_by_block.png"))
    plot4(syn, o("plot4_e4_throughput_vs_area.png"))
    plot5(rows, o("plot5_e6_buffering_throughput.png"))
    plot6(rows, o("plot6_e6_buffering_latency.png"))


if __name__ == "__main__":
    main()
