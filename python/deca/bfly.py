"""Zero insertion (bit-deposit / PDEP over BF16 lanes) on an inverse butterfly
network: the O(W log W) replacement for the W x W expand crossbar (RQ2).

Problem. A chunk arrives as `sd`, its K nonzeros packed at the front, plus a
W-bit mask. Output slot j must get sd[P(j)] where P(j) = popcount(mask[0:j]),
if mask[j] = 1, and 0 otherwise. The crossbar does this with a W:1 mux per
slot, driven by a ripple prefix sum.

Network. lg W stages, distance W/2 first, down to distance 1. A stage of
distance h splits the vector into blocks of size n = 2h; in each block, the
switch at offset o (0 <= o < h) either passes slots (s+o, s+o+h) straight or
swaps them.

Invariant. Before the stage that splits block [s, s+n), that block holds the
elements it is responsible for (indices P(s) .. P(s+n)-1) packed and ROTATED:
element P(s)+i sits at offset (P(s)+i) mod n. True at the top (s=0, P(0)=0,
plain packing). The left half [s, s+h) must keep indices < P(m), m = s+h,
and the right half the rest; since offsets mod h are preserved by a swap,
both halves then satisfy the invariant for their own size h.

Switch control. The element at offset o of the left half has index
i = o - r (mod n) relative to the block, with the global index being
(P(s) + i). It belongs to the right half exactly when it is >= P(m), so

    swap(o) = ((o - P(m)) mod n) < h          (bit lg(h) of (o - P(m)) is 0)

One block midpoint per block, one lg(n)-bit subtract per switch: all
controls come from prefix popcounts at the W-1 block midpoints, which a
Brent-Kung style popcount tree gives in 2 lg W adder levels (bottom-up block
popcounts, then top-down P(mid) = P(start) + popcount(left half)).

Leaves (n = 1): slot j holds index P(j); keep it if mask[j] = 1, else 0.

Cost: W/2 x lg W 2x2 switches (W lg W 2:1 muxes per bit) vs. W x (W-1) for
the crossbar; at W = 32, 160 vs. 992 per bit of the 16-bit lanes.
"""


def expand_ref(mask, sd, W):
    dd, idx = [0] * W, 0
    for j in range(W):
        if (mask >> j) & 1:
            dd[j] = sd[idx]; idx += 1
    return dd


def prefix_at_mids(mask, W):
    """P(m) for every block midpoint, via the popcount tree, as the RTL does it."""
    lg = W.bit_length() - 1
    pc = [[(mask >> j) & 1 for j in range(W)]]                       # level k: blocks of 2^k
    for k in range(1, lg + 1):
        pc.append([pc[k - 1][2 * b] + pc[k - 1][2 * b + 1] for b in range(W >> k)])
    P = {0: 0}
    for k in range(lg, 0, -1):                                       # block size n = 2^k
        n = 1 << k
        for s in range(0, W, n):
            P[s + n // 2] = P[s] + pc[k - 1][2 * (s // n)]
    return P


def controls(mask, W):
    """swap[stage][switch] booleans, stage 0 = distance W/2."""
    P = prefix_at_mids(mask, W)
    out, n = [], W
    while n >= 2:
        h, st = n // 2, []
        for s in range(0, W, n):
            for o in range(h):
                st.append(((o - P[s + h]) % n) < h)
        out.append(st); n = h
    return out


def expand_bfly(mask, sd, W):
    d = list(sd) + [0] * (W - len(sd))
    for st, sw in zip(range(W.bit_length() - 1), controls(mask, W)):
        n = W >> st; h = n // 2; k = 0
        for s in range(0, W, n):
            for o in range(h):
                if sw[k]:
                    d[s + o], d[s + o + h] = d[s + o + h], d[s + o]
                k += 1
    return [d[j] if (mask >> j) & 1 else 0 for j in range(W)]
