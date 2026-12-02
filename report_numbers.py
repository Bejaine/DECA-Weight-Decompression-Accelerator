"""Print the report's table rows and derived numbers from results/*.csv."""
import csv, sys
R = sys.argv[1] if len(sys.argv) > 1 else "results/"
rd = lambda p: list(csv.DictReader(open(R + p)))
e = {}
for r in rd("results.csv"):
    if r["exp"] == "E1":
        e[(r["W"], r["L"], float(r["d_nominal"]))] = r
syn = {}
for r in rd("synth.csv"):
    syn[(r["W"], r["L"], r.get("nout") or "2", r["block"])] = r
fm = {(r["W"], r["L"]): float(r["fmax_mhz"]) for r in rd("fmax/fmax.csv")}
k = lambda x: f"{int(x) / 1000:.1f}k"
P = [("8", "4"), ("8", "8"), ("16", "4"), ("16", "8"), ("16", "16"),
     ("32", "4"), ("32", "8"), ("32", "16"), ("32", "32")]
print("% Table 1 rows")
for W, L in P:
    a, b, c = e[(W, L, 0.3)], e[(W, L, 1.0)], e[(W, L, 0.5)]
    t = syn[(W, L, "2", "_flat_total")]
    mw = 512 * fm[(W, L)] / float(c["cyc_per_tile"])
    print(f"{W} & {L} & {float(a['cyc_per_tile']):.1f} & {float(b['cyc_per_tile']):.0f} & "
          f"{float(a['lat_front_avg']):.1f} & {k(t['luts'])} & {k(t['ffs'])} & {fm[(W, L)]:.1f} & {mw:.0f}\\\\")
lut = lambda W, L, b="_flat_total", n="2": int(syn[(W, L, n, b)]["luts"])
ff = lambda W, L, n="2": int(syn[(W, L, n, "_flat_total")]["ffs"])
blocks = [b for (W, L, n, b) in syn if (W, L, n) == ("32", "32", "2") and b != "_flat_total"]
bsum = sum(lut("32", "32", b) for b in blocks)
print("\n% Sec 4.2 / 4.3 / 5 numbers")
print("crossbar LUTs W=8/16/32:", lut("8", "4", "crossbar"), lut("16", "4", "crossbar"), lut("32", "4", "crossbar"))
print(f"crossbar share of W32L32: {100 * lut('32', '32', 'crossbar') / lut('32', '32'):.0f}% of flat total, "
      f"{100 * lut('32', '32', 'crossbar') / bsum:.0f}% of per-block sum")
print("L=4 -> L=32 at W=32, extra LUTs:", lut("32", "32") - lut("32", "4"),
      "| aligner", lut("32", "4", "aligner"), "->", lut("32", "32", "aligner"))
print("FF range:", k(min(ff(W, L) for W, L in P)), "-", k(max(ff(W, L) for W, L in P)))
print(f"W16L16 LUTs as % of W32L32: {100 * lut('16', '16') / lut('32', '32'):.0f}%")
print("max datapath (non-queue) LUTs:", max(sum(lut(W, L, b) for b in blocks if b != "queues+buffers+control") for W, L in P))
if ("32", "32", "1", "_flat_total") in syn:
    print("\n% Table 2 area row (W32L32, NOUT 1/2/3)")
    print(" & ".join(f"{k(lut('32', '32', n=n))}/{k(ff('32', '32', n=n))}" for n in "123"))
