"""Analytical throughput models.

binomial_*  : DECA's uniform-sparsity assumption, K ~ Binomial(W, d) per chunk.
exact_*     : same cost function applied to the real bitmap (no assumption).

Note on L: this is the number of INT4 values dequantised per cycle. In DECA's
terms it is the dequantisation capacity Lq, not the number of big LUTs: DECA
splits each 256-entry LUT into four 64-entry sub-LUTs, so for <=6-bit formats
Lq = 4L, i.e. DECA's W=32/L=8 baseline has Lq = 32 and is bubble-free at 4 bits.
"""
from math import ceil, comb, lgamma, exp
import numpy as np

TILE = 512


def chunk_cycles(k: int, L: int) -> int:
    return max(1, ceil(k / L))


def binom_pmf(W, d):
    return [comb(W, k) * d ** k * (1 - d) ** (W - k) for k in range(W + 1)]


def binomial_cycles_per_tile(W: int, L: int, d: float) -> float:
    pmf = binom_pmf(W, d)
    return (TILE // W) * sum(p * chunk_cycles(k, L) for k, p in enumerate(pmf))


def deca_bpv(W: int, Lq: int, d: float) -> float:
    """Bubbles per vOp exactly as written in DECA Sec. 6.2 (binomial CDF form).
    Used only to cross-check binomial_cycles_per_tile."""
    pmf = binom_pmf(W, d)
    F = lambda x: sum(pmf[: min(x, W) + 1])
    return sum(k * (F((k + 1) * Lq) - F(k * Lq)) for k in range(0, ceil(W / Lq)))


def tile_bytes(d: float) -> float:
    """64 B bitmap + 16 B scales + 512*d nibbles (ignores per-tile padding)."""
    return 80 + 256 * d


def three_rate_cycles(W, L, d, B_bytes, T) -> dict:
    cd = binomial_cycles_per_tile(W, L, d)
    cm = tile_bytes(d) / B_bytes
    return dict(decomp=cd, mem=cm, matrix=T, tile=max(cd, cm, T))


def roof_cycles(W, L, d, B_bits, T, M=0, depth=2, nz_words=None, decomp=None) -> dict:
    """Roof-Surface (DECA Eq. 1) as cycles per tile, plus one term the paper
    does not plot: memory LATENCY with finite input queues.

      decomp  : binomial decompression cycles (the VEC term)
      mem_bw  : bytes per tile / bandwidth          (the MEM term)
      mem_lat : Little's law. A queue slot is held >= M + 2 cycles per item
                (issue -> arrival after M -> dequeue -> slot free), so a
                stream with n items per tile needs n (M + 2) / depth cycles.
                Streams: 16 bitmap words, 16 scale bytes, nz groups of
                max(1, L/8) words.
      matrix  : consumer period T                   (the MTX term)
    tile = the largest term; bound = which one it is. nz_words: measured
    32-bit nonzero words per tile (default: 512 d / 8). decomp: use this
    decompression time (e.g. the exact counter) instead of the binomial."""
    nzw = nz_words if nz_words is not None else 512 * d / 8
    groups = nzw / max(1, L // 8)
    decomp = binomial_cycles_per_tile(W, L, d) if decomp is None else decomp
    mem_bw = (64 + 16 + 4 * nzw) * 8 / B_bits
    mem_lat = max(16, groups) * (M + 2) / depth          # bitmap and scale: 16 each
    terms = dict(decomp=decomp, mem_bw=mem_bw, mem_lat=mem_lat, matrix=float(T))
    bound = max(terms, key=terms.get)
    return dict(terms, tile=terms[bound], bound=bound)


def exact_cycles_per_tile(bits: np.ndarray, W: int, L: int):
    """bits: 512-element 0/1 array. Returns (cycles, bubbles)."""
    ks = bits.reshape(TILE // W, W).sum(axis=1)
    cyc = sum(chunk_cycles(int(k), L) for k in ks)
    return cyc, cyc - TILE // W


# Pipeline depth after rl_front: a chunk finished in cycle c is in expQ at
# c+1 (rl_expand), in sclQ at c+2 (rl_scale), which writes the tile out.
BACKEND_STAGES = 2


def tile_latency_front(bits: np.ndarray, W: int, L: int) -> int:
    """Decompression latency of one tile (tDone - tStart) when nothing stalls:
    the tile's rl_front cycles, minus the start cycle itself, plus the two
    back-end stages. Stalls (memory, backpressure) only add to it."""
    return exact_cycles_per_tile(bits, W, L)[0] - 1 + BACKEND_STAGES


def dispersion_index(bits: np.ndarray, W: int) -> float:
    """Var(K)/Var_binomial(K) over the chunks of one or more tiles.
    1.0 = uniform; >1 = clustered (the thing RQ2 is really asking about)."""
    ks = bits.reshape(-1, W).sum(axis=1).astype(float)
    d = ks.mean() / W
    vb = W * d * (1 - d)
    return float(ks.var() / vb) if vb > 0 else 1.0


def betabinom_pmf(W, d, disp):
    """Beta-binomial with mean W*d and variance disp * W*d*(1-d).
    disp = 1 gives the binomial; disp > 1 = nonzeros clustered across chunks."""
    if disp <= 1.0 + 1e-9 or d <= 0 or d >= 1:
        return binom_pmf(W, d)
    rho = min((disp - 1) / (W - 1), 0.999)      # intra-chunk correlation
    a, b = d * (1 / rho - 1), (1 - d) * (1 / rho - 1)
    lb = lambda x, y: lgamma(x) + lgamma(y) - lgamma(x + y)
    return [comb(W, k) * exp(lb(k + a, W - k + b) - lb(a, b)) for k in range(W + 1)]


def betabinom_cycles_per_tile(W: int, L: int, d: float, disp: float) -> float:
    """DECA's model with one extra parameter: the measured dispersion index."""
    pmf = betabinom_pmf(W, d, disp)
    return (TILE // W) * sum(p * chunk_cycles(k, L) for k, p in enumerate(pmf))
