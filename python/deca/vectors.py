"""Run directories: the files Bluesim loads and the output it prints.

A run directory holds N tiles concatenated:
  bitmap.hex  16 lines/tile, 32-bit   | padded to 4096 lines
  nz.hex      32-bit words            | padded to 16384 lines
  scale.hex   16 lines/tile, 8-bit    | padded to 4096 lines
  cfg.hex     16 lines, 32-bit: [0]=nTiles [1]=B (bits/cycle) [2]=T
              [3]=latency [4]=nz words [5]=watchdog cycles
  expected.hex  512 lines/tile, BF16 (not padded; for the Python checker)
"""
import os
import numpy as np
from . import fmt

MAX_TILES = 256
BM_LINES, NZ_LINES, SC_LINES, CFG_LINES = 4096, 16384, 4096, 16


def build_stream(tiles):
    """tiles: iterable of (q, e). Returns dict with concatenated streams."""
    bm, nz, sc, exp, bits = [], [], [], [], []
    for q, e in tiles:
        b, w, s = fmt.compress(q, e)
        bm += b; nz += w; sc += s
        exp.append(fmt.decompress_golden(b, w, s))
        bits.append(fmt.tile_bits(b))
    return dict(bitmap=bm, nz=nz, scale=sc, expected=exp, bits=bits, n=len(exp))


def _dump(path, vals, width, pad_to=None):
    vals = list(vals)
    if pad_to is not None:
        assert len(vals) <= pad_to, f"{path}: {len(vals)} > {pad_to}"
        vals += [0] * (pad_to - len(vals))
    with open(path, "w") as f:
        f.write("\n".join(f"{int(v):0{width}x}" for v in vals) + "\n")


def write_run(d, stream, B_bits=512, T=16, latency=0, watchdog=None, R=0, M=0):
    os.makedirs(d, exist_ok=True)
    n = stream["n"]
    assert 1 <= n <= MAX_TILES
    _dump(f"{d}/bitmap.hex", stream["bitmap"], 8, BM_LINES)
    _dump(f"{d}/nz.hex", stream["nz"], 8, NZ_LINES)
    _dump(f"{d}/scale.hex", stream["scale"], 2, SC_LINES)
    cfg = [n, B_bits, T, latency, len(stream["nz"]), watchdog or 20000 + n * 100000, R, M]
    _dump(f"{d}/cfg.hex", cfg, 8, CFG_LINES)
    _dump(f"{d}/expected.hex", np.concatenate(stream["expected"]), 4)


def parse_sim_output(text):
    """Parse Tb stdout. 'ROW <tile> <row> <128 hex digits>' packs 32 BF16 with
    element 0 in the LEAST significant 16 bits (Bluespec pack(Vector) order)."""
    tiles, csv = {}, None
    for line in text.splitlines():
        p = line.split()
        if len(p) == 4 and p[0] == "ROW":
            t, r, v = int(p[1]), int(p[2]), int(p[3], 16)
            tiles.setdefault(t, {})[r] = [(v >> (16 * c)) & 0xFFFF for c in range(32)]
        elif line.startswith("CSV,"):
            csv = line.strip().split(",")[1:]
        elif line.startswith("TIMEOUT"):
            raise RuntimeError("Bluesim watchdog fired: " + line)
    out = [np.array([x for r in range(16) for x in tiles[t][r]], dtype=np.uint16)
           for t in sorted(tiles)]
    keys = ["W", "L", "B_bits", "T", "ntiles", "total", "busy", "bubble", "in_empty", "out_full",
            "lat_front_sum", "lat_front_max", "lat_in_sum", "lat_in_max", "lat_out_sum", "lat_first"]
    return out, (dict(zip(keys, map(int, csv))) if csv else None)


def compare(got, expected):
    """Returns list of human-readable mismatches (empty = bit-exact)."""
    errs = []
    if len(got) != len(expected):
        errs.append(f"tile count {len(got)} != {len(expected)}")
    for t, (g, x) in enumerate(zip(got, expected)):
        bad = np.nonzero(np.asarray(g) != np.asarray(x))[0]
        if len(bad):
            i = int(bad[0])
            errs.append(f"tile {t}: {len(bad)} mismatches, first at elem {i} "
                        f"(row {i // 32}, col {i % 32}): got {int(g[i]):04x} want {int(x[i]):04x}")
    return errs
