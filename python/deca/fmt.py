"""Compressed tile format + bit-exact golden reference (the Day-1 spec, in code).

Tile     : 16 rows x 32 cols = 512 elements, row-major (i = row*32 + col)
Bitmap   : 16 x 32-bit words; bit j of word w <-> element 32*w + j (LSB first)
Nonzeros : INT4 two's complement, 8 per 32-bit word, nibble 0 = bits [3:0] =
           earliest value. Padded with zero nibbles to a 32-bit boundary at the
           END OF EACH TILE (so tiles are independent and concatenate word-wise).
Scales   : one byte per row; scale = 2^(e - 127)
Output   : 512 x BF16 (sign[15] exp[14:7] mant[6:0] = top half of an IEEE float32)

Scaling rule (must match Decompressor.bsv::scaleBF16 exactly):
    zero input              -> +0.0 (0x0000)
    exp + e - 127 <= 0      -> signed zero   (flush to zero, no subnormals)
    exp + e - 127 >= 255    -> signed max finite (exp=254, mant=0x7F)
A stored nibble of 0 is illegal: the compressor clears the bitmap bit instead.
"""
import struct
import numpy as np

ROWS, COLS, TILE = 16, 32, 512
NZ_WORDS_MAX = TILE // 8  # 64 words per tile at 100% density


def bf16_of_float(x: float) -> int:
    """Top 16 bits of the float32 encoding (exact for the values we use)."""
    return struct.unpack("<I", struct.pack("<f", float(x)))[0] >> 16


def float_of_bf16(b: int) -> float:
    return struct.unpack("<f", struct.pack("<I", (int(b) & 0xFFFF) << 16))[0]


def int4_of_nibble(n: int) -> int:
    return n - 16 if n >= 8 else n


# 16-entry dequantisation table: nibble -> BF16 of the signed integer value.
DEQ_LUT = [bf16_of_float(int4_of_nibble(n)) for n in range(16)]


def scale_bf16(x: int, e: int) -> int:
    """Multiply BF16 x by 2^(e-127) using exponent arithmetic only."""
    s, ex, m = (x >> 15) & 1, (x >> 7) & 0xFF, x & 0x7F
    if ex == 0:                      # only +0.0 reaches here in this design
        return 0
    tot = ex + e                     # 10-bit unsigned in the RTL
    if tot <= 127:
        return s << 15
    if tot >= 127 + 255:
        return (s << 15) | (0xFE << 7) | 0x7F
    return (s << 15) | ((tot - 127) << 7) | m


# --------------------------------------------------------------------------
# Quantiser / compressor
# --------------------------------------------------------------------------
def quantize_tile(w: np.ndarray):
    """float (16,32) -> (q int8 (16,32) in [-8,7], e uint8 (16,)).

    Per row of 32: power-of-two scale chosen so max|w| lands in [-7, 7].
    Weights that round to 0 simply become zeros (bitmap bit cleared later)."""
    w = np.asarray(w, dtype=np.float64).reshape(ROWS, COLS)
    q = np.zeros((ROWS, COLS), dtype=np.int8)
    e = np.full(ROWS, 127, dtype=np.uint8)
    for r in range(ROWS):
        m = np.abs(w[r]).max()
        if m == 0:
            continue
        k = int(np.ceil(np.log2(m / 7.0)))
        k = max(-126, min(127, k))
        e[r] = k + 127
        q[r] = np.clip(np.rint(w[r] / 2.0 ** k), -8, 7).astype(np.int8)
    return q, e


def compress(q: np.ndarray, e: np.ndarray):
    """(q, e) -> (bitmap[16] uint32, nz_words list[int], scales[16] uint8)."""
    q = np.asarray(q).reshape(TILE)
    bitmap, nibs = [0] * ROWS, []
    for i in range(TILE):
        if q[i] != 0:
            bitmap[i // 32] |= 1 << (i % 32)
            nibs.append(int(q[i]) & 0xF)
    while len(nibs) % 8:
        nibs.append(0)
    words = [sum(nibs[j + n] << (4 * n) for n in range(8)) for j in range(0, len(nibs), 8)]
    return bitmap, words, [int(x) for x in np.asarray(e).reshape(ROWS)]


def decompress_golden(bitmap, nz_words, scales) -> np.ndarray:
    """Reference decompressor. Deliberately element-at-a-time and obvious."""
    out = np.zeros(TILE, dtype=np.uint16)
    k = 0
    for i in range(TILE):
        if (bitmap[i // 32] >> (i % 32)) & 1:
            nib = (nz_words[k // 8] >> (4 * (k % 8))) & 0xF
            k += 1
            out[i] = scale_bf16(DEQ_LUT[nib], scales[i // 32])
    assert (k + 7) // 8 == len(nz_words), "nz word count does not match bitmap"
    return out


def tile_bits(bitmap) -> np.ndarray:
    """bitmap words -> 512-element 0/1 array."""
    return np.array([(bitmap[i // 32] >> (i % 32)) & 1 for i in range(TILE)], dtype=np.uint8)


# --------------------------------------------------------------------------
# Synthetic tiles
# --------------------------------------------------------------------------
def random_tile(rng, density: float, e_lo=120, e_hi=134):
    """Uniform (i.i.d. Bernoulli) sparsity, random nonzero INT4 values."""
    mask = rng.random((ROWS, COLS)) < density
    vals = rng.integers(1, 16, size=(ROWS, COLS))          # nibble 1..15
    q = np.where(mask, np.where(vals >= 8, vals - 16, vals), 0).astype(np.int8)
    e = rng.integers(e_lo, e_hi + 1, size=ROWS).astype(np.uint8)
    return q, e


def clustered_tile(rng, density: float, conc: float = 2.0):
    """Clustered sparsity proxy: each row AND each column draws its own keep
    propensity from a Beta, so some rows/columns are dense and others empty.
    Smaller `conc` = more clustering. Mean density is ~`density`."""
    d = min(max(density, 1e-6), 1 - 1e-6)
    pr = rng.beta(conc * d, conc * (1 - d), size=(ROWS, 1))
    pc = rng.beta(conc * 4 * d, conc * 4 * (1 - d), size=(1, COLS))
    p = np.clip(pr * pc / d, 0, 1)
    mask = rng.random((ROWS, COLS)) < p
    vals = rng.integers(1, 16, size=(ROWS, COLS))
    q = np.where(mask, np.where(vals >= 8, vals - 16, vals), 0).astype(np.int8)
    return q, rng.integers(120, 135, size=ROWS).astype(np.uint8)


def edge_tiles():
    """Hand-picked tiles that break aligners. Returns list of (name, q, e)."""
    z = lambda: np.zeros((ROWS, COLS), dtype=np.int8)
    e127 = np.full(ROWS, 127, dtype=np.uint8)
    out = [("all_zero", z(), e127)]
    q = z(); q[:] = -8
    out.append(("all_dense_neg8", q, e127))
    q = z(); q.flat[:] = [(i % 15) + 1 if (i % 15) + 1 < 8 else (i % 15) + 1 - 16 for i in range(TILE)]
    out.append(("all_dense_ramp", q, np.arange(120, 136, dtype=np.uint8)))
    q = z(); q.flat[0] = 1
    out.append(("single_first", q, e127))
    q = z(); q.flat[511] = -1
    out.append(("single_last", q, e127))
    q = z(); q.flat[:9] = 3                      # 9 nonzeros: straddles a 32-bit word
    out.append(("straddle_9", q, e127))
    q = z(); q.flat[::2] = 5                     # checkerboard, exactly 50%
    out.append(("alternate", q, e127))
    q = z(); q[::2, :] = 7                       # dense rows / empty rows
    out.append(("dense_rows", q, e127))
    q = z(); q[:, 28:] = -3                      # nonzeros hug every chunk boundary
    out.append(("col_tail", q, e127))
    q = z(); q.flat[:] = 7
    out.append(("saturate_hi", q, np.full(ROWS, 255, dtype=np.uint8)))
    out.append(("underflow_lo", q.copy(), np.zeros(ROWS, dtype=np.uint8)))
    q = z(); q.flat[:505] = 2                    # 505 % 8 == 1 -> 7 pad nibbles
    out.append(("pad7", q, e127))
    return out
