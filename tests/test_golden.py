"""Run with:  make test   (or: PYTHONPATH=python pytest -q tests)"""
import itertools
import numpy as np
import pytest
from deca import fmt, model, cyclesim, vectors

CONFIGS = [(W, L) for W in (8, 16, 32) for L in (4, 8, 16, 32) if L <= W]


def test_lut_matches_float32():
    for n in range(16):
        assert fmt.float_of_bf16(fmt.DEQ_LUT[n]) == float(fmt.int4_of_nibble(n))


def test_scale_matches_float_arithmetic():
    """Independent check of scale_bf16 against real float maths (no saturation)."""
    for n, e in itertools.product(range(1, 16), range(40, 215)):
        want = np.float32(fmt.int4_of_nibble(n)) * np.float32(2.0) ** (e - 127)
        assert fmt.scale_bf16(fmt.DEQ_LUT[n], e) == fmt.bf16_of_float(want)


def test_scale_saturation():
    assert fmt.scale_bf16(fmt.DEQ_LUT[7], 255) == 0x7F7F
    assert fmt.scale_bf16(fmt.DEQ_LUT[9], 255) == 0xFF7F
    assert fmt.scale_bf16(fmt.DEQ_LUT[1], 0) == 0x0000      # 1.0 * 2^-127 underflows
    assert fmt.scale_bf16(fmt.DEQ_LUT[15], 0) == 0x8000     # -1.0 -> -0.0
    assert fmt.scale_bf16(fmt.DEQ_LUT[7], 0) == 0x0160      # 7 * 2^-127 is still normal
    assert fmt.scale_bf16(0, 200) == 0


def test_roundtrip_quantised_values():
    rng = np.random.default_rng(1)
    for d in (0.0, 0.1, 0.5, 0.9, 1.0):
        q, e = fmt.random_tile(rng, d)
        out = fmt.decompress_golden(*fmt.compress(q, e))
        want = q.astype(np.float64) * 2.0 ** (e.astype(int)[:, None] - 127)
        got = np.array([fmt.float_of_bf16(x) for x in out]).reshape(16, 32)
        assert np.array_equal(got, want)


def test_quantiser_never_stores_zero_nibbles():
    rng = np.random.default_rng(2)
    w = rng.standard_normal((16, 32)) * rng.random((16, 1))
    q, e = fmt.quantize_tile(w)
    bm, nz, _ = fmt.compress(q, e)
    assert sum(bin(b).count("1") for b in bm) == int((q != 0).sum())
    assert np.abs(q.astype(float) * 2.0 ** (e.astype(int)[:, None] - 127) - w).max() \
        <= 0.5 * 2.0 ** (e.astype(int).max() - 127) + 1e-12


def test_binomial_model_equals_deca_formula():
    for (W, L), d in itertools.product(CONFIGS, (0.05, 0.3, 0.5, 0.7, 1.0)):
        ours = model.binomial_cycles_per_tile(W, L, d)
        deca = (512 // W) * (1 + model.deca_bpv(W, L, d))
        assert abs(ours - deca) < 1e-9


@pytest.mark.parametrize("W,L", CONFIGS)
def test_cycle_model_bit_exact_on_edge_tiles(W, L):
    tiles = [(q, e) for _, q, e in fmt.edge_tiles()]
    s = vectors.build_stream(tiles)
    got, _ = cyclesim.run(W, L, s["bitmap"], s["nz"], s["scale"], s["n"])
    assert vectors.compare(got, s["expected"]) == []


@pytest.mark.parametrize("W,L", CONFIGS)
def test_cycle_model_bit_exact_and_cycles_match_exact_counter(W, L):
    rng = np.random.default_rng(W * 100 + L)
    tiles = [fmt.random_tile(rng, d) for d in (0.0, 0.1, 0.3, 0.5, 0.7, 0.9, 1.0) for _ in range(3)]
    s = vectors.build_stream(tiles)
    # T=0 and unlimited memory: the decompressor is the only bottleneck
    got, c = cyclesim.run(W, L, s["bitmap"], s["nz"], s["scale"], s["n"], B_bits=4096, T=0)
    assert vectors.compare(got, s["expected"]) == []
    cyc = sum(model.exact_cycles_per_tile(b, W, L)[0] for b in s["bits"])
    bub = sum(model.exact_cycles_per_tile(b, W, L)[1] for b in s["bits"])
    assert c.bubble == bub
    assert c.busy == cyc
    assert c.out_full == 0
    assert c.total - c.busy <= 8, "only start-up/drain latency may separate total from busy"


@pytest.mark.parametrize("B_bits,T", [(8, 16), (24, 16), (64, 0), (512, 40), (4, 3)])
def test_cycle_model_correct_under_starvation_and_backpressure(B_bits, T):
    rng = np.random.default_rng(B_bits + T)
    s = vectors.build_stream([fmt.random_tile(rng, d) for d in (0.2, 0.6, 1.0, 0.0, 0.5)])
    for W, L in ((32, 8), (16, 4), (8, 8), (32, 32)):
        got, c = cyclesim.run(W, L, s["bitmap"], s["nz"], s["scale"], s["n"],
                              B_bits=B_bits, T=T, latency=5)
        assert vectors.compare(got, s["expected"]) == []


def test_run_dir_roundtrip(tmp_path):
    rng = np.random.default_rng(3)
    s = vectors.build_stream([fmt.random_tile(rng, 0.5) for _ in range(2)])
    vectors.write_run(tmp_path, s)
    assert len(open(tmp_path / "bitmap.hex").read().split()) == vectors.BM_LINES
    # emulate the Tb's ROW lines
    txt = ""
    for t, tile in enumerate(s["expected"]):
        for r in range(16):
            v = sum(int(tile[r * 32 + c]) << (16 * c) for c in range(32))
            txt += f"ROW {t} {r} {v:0128x}\n"
    txt += "CSV,32,8,512,16,2,100,90,10,0,0,40,21,50,26,2,24\n"
    got, csv = vectors.parse_sim_output(txt)
    assert vectors.compare(got, s["expected"]) == [] and csv["bubble"] == 10


def test_betabinomial_reduces_to_binomial_and_matches_monte_carlo():
    for (W, L), d in itertools.product(CONFIGS, (0.1, 0.3, 0.5, 0.8)):
        a = model.betabinom_cycles_per_tile(W, L, d, 1.0)
        assert abs(a - model.binomial_cycles_per_tile(W, L, d)) < 1e-9
    rng = np.random.default_rng(0)
    for W, L, d, D in ((16, 8, 0.3, 1.6), (32, 8, 0.3, 2.24), (8, 4, 0.5, 1.23)):
        assert abs(sum(model.betabinom_pmf(W, d, D)) - 1) < 1e-9
        rho = (D - 1) / (W - 1)
        p = rng.beta(d * (1 / rho - 1), (1 - d) * (1 / rho - 1), 400000)
        K = rng.binomial(W, p)
        mc = (512 // W) * np.maximum(1, np.ceil(K / L)).mean()
        assert abs(mc / model.betabinom_cycles_per_tile(W, L, d, D) - 1) < 0.003
        ks = np.arange(W + 1); pm = np.array(model.betabinom_pmf(W, d, D))
        var = (pm * ks ** 2).sum() - ((pm * ks).sum()) ** 2
        assert abs(var / (W * d * (1 - d)) - D) < 1e-6


@pytest.mark.parametrize("W,L", CONFIGS)
def test_latency_counters_match_model_when_unstalled(W, L):
    """B huge, T=0: tDone - tStart is the tile's rl_front cycles + 1 (model),
    and every finished tile is taken the cycle after it is written."""
    rng = np.random.default_rng(W * 7 + L)
    tiles = [fmt.random_tile(rng, d) for d in (0.0, 0.2, 0.5, 0.8, 1.0) for _ in range(2)]
    tiles += [(q, e) for _, q, e in fmt.edge_tiles()]
    s = vectors.build_stream(tiles)
    _, c = cyclesim.run(W, L, s["bitmap"], s["nz"], s["scale"], s["n"], B_bits=4096, T=0)
    want = [model.tile_latency_front(b, W, L) for b in s["bits"]]
    assert c.lat_front_sum == sum(want)
    assert c.lat_front_max == max(want)
    assert c.lat_out_sum == s["n"]
    assert c.lat_in_sum >= c.lat_front_sum and c.lat_in_max >= c.lat_front_max


@pytest.mark.parametrize("B_bits,T", [(8, 16), (64, 0), (512, 40), (4096, 64)])
def test_latency_counters_under_stalls(B_bits, T):
    """Stalls can only add latency; a slow consumer shows up as output wait."""
    rng = np.random.default_rng(B_bits * 3 + T)
    s = vectors.build_stream([fmt.random_tile(rng, d) for d in (0.3, 0.9, 0.1, 1.0, 0.5, 0.0)])
    for W, L in ((32, 8), (16, 16), (32, 32), (8, 4)):
        _, c = cyclesim.run(W, L, s["bitmap"], s["nz"], s["scale"], s["n"],
                            B_bits=B_bits, T=T, latency=5)
        assert c.lat_front_sum >= sum(model.tile_latency_front(b, W, L) for b in s["bits"])
        assert c.lat_in_sum >= c.lat_front_sum
        assert c.lat_first > 0 and c.lat_in_max >= c.lat_first
        assert c.lat_out_sum >= s["n"]
        slowest = max(model.exact_cycles_per_tile(b, W, L)[0] for b in s["bits"])
        if B_bits >= 4096 and T >= 2 * slowest:
            # consumer-bound (memory is not): finished tiles wait for it
            assert c.lat_out_sum > 2 * s["n"]


@pytest.mark.parametrize("nout", [1, 2, 3])
@pytest.mark.parametrize("B_bits,T,R", [(4096, 0, 0), (4096, 16, 16), (4096, 40, 10), (24, 16, 16), (64, 8, 30)])
def test_output_buffering_bit_exact(nout, B_bits, T, R):
    rng = np.random.default_rng(nout * 1000 + B_bits + T + R)
    tiles = [fmt.random_tile(rng, d) for d in (0.2, 1.0, 0.0, 0.6, 0.9)]
    tiles += [(q, e) for _, q, e in fmt.edge_tiles()[:4]]
    s = vectors.build_stream(tiles)
    for W, L in ((32, 32), (32, 8), (8, 4)):
        got, c = cyclesim.run(W, L, s["bitmap"], s["nz"], s["scale"], s["n"],
                              B_bits=B_bits, T=T, latency=3, nout=nout, R=R)
        assert vectors.compare(got, s["expected"]) == []
        assert c.lat_out_sum >= s["n"] * max(1, R)       # each tile is held >= R cycles


def test_single_buffer_serialises_with_in_place_consumer():
    """R = T: one buffer -> period ~ T + decompression; two buffers overlap
    them -> period ~ max(T, decompression). More buffers never slow it down."""
    rng = np.random.default_rng(11)
    s = vectors.build_stream([fmt.random_tile(rng, 0.5) for _ in range(24)])
    W, L, T = 32, 32, 16
    D = np.mean([model.exact_cycles_per_tile(b, W, L)[0] for b in s["bits"]])   # 16 here
    per = {}
    for nout in (1, 2, 3):
        _, c = cyclesim.run(W, L, s["bitmap"], s["nz"], s["scale"], s["n"],
                            B_bits=4096, T=T, nout=nout, R=T)
        per[nout] = c.total / s["n"]
    assert per[1] >= T + D - 6          # a few chunks pre-fill expQ/sclQ while blocked
    assert per[2] <= max(T, D) + 3
    assert per[1] >= per[2] >= per[3]


def test_extra_buffers_add_latency_when_consumer_bound():
    """Copy-out consumer slower than the decompressor: throughput is set by T
    whatever NOUT is, but deeper buffering queues finished tiles longer."""
    rng = np.random.default_rng(12)
    s = vectors.build_stream([fmt.random_tile(rng, 0.5) for _ in range(24)])
    res = {}
    for nout in (1, 2, 3):
        _, c = cyclesim.run(32, 32, s["bitmap"], s["nz"], s["scale"], s["n"],
                            B_bits=4096, T=32, nout=nout, R=0)
        res[nout] = (c.total, c.lat_in_sum)
    assert abs(res[1][0] - res[3][0]) <= 32
    assert res[1][1] < res[2][1]


@pytest.mark.parametrize("M,depth", [(1, 2), (7, 2), (7, 8), (40, 4), (40, 48)])
def test_memory_latency_bit_exact(M, depth):
    rng = np.random.default_rng(M * 100 + depth)
    tiles = [fmt.random_tile(rng, d) for d in (0.3, 1.0, 0.0, 0.7)]
    tiles += [(q, e) for _, q, e in fmt.edge_tiles()[:5]]
    s = vectors.build_stream(tiles)
    for W, L in ((32, 32), (32, 8), (8, 4)):
        for B, T in ((4096, 0), (48, 16)):
            got, c = cyclesim.run(W, L, s["bitmap"], s["nz"], s["scale"], s["n"],
                                  B_bits=B, T=T, in_depth=depth, M=M)
            assert vectors.compare(got, s["expected"]) == []


def test_memory_latency_follows_littles_law():
    """Shallow queue + long latency: the period sits on n (M+2) / depth. A
    queue deep enough for bandwidth x latency hides the latency again."""
    rng = np.random.default_rng(21)
    s = vectors.build_stream([fmt.random_tile(rng, 0.5) for _ in range(24)])
    W, L, M = 32, 32, 30
    nzw = len(s["nz"]) / s["n"]
    d = float(np.concatenate(s["bits"]).mean())
    for depth in (2, 4, 8):
        _, c = cyclesim.run(W, L, s["bitmap"], s["nz"], s["scale"], s["n"],
                            B_bits=4096, T=0, in_depth=depth, M=M)
        m = model.roof_cycles(W, L, d, 4096, 0, M, depth, nzw)
        assert m["bound"] == "mem_lat"
        assert abs(c.total / s["n"] / m["tile"] - 1) < 0.05
    _, c = cyclesim.run(W, L, s["bitmap"], s["nz"], s["scale"], s["n"],
                        B_bits=4096, T=0, in_depth=48, M=M)
    m = model.roof_cycles(W, L, d, 4096, 0, M, 48, nzw)
    assert m["bound"] == "decomp"
    assert c.total / s["n"] < 1.1 * m["tile"] + 60 / s["n"]     # + one memory round trip of fill


@pytest.mark.parametrize("depth", [32, 64])
def test_deep_input_queue_keeps_latency_counters_consistent(depth):
    """Regression: with a deep bmQ several tiles' first bitmap words wait in
    the queue; the tIn timestamp FIFO must be sized for them (it overflowed
    at depth 64 when it had a fixed 4 entries)."""
    rng = np.random.default_rng(depth)
    s = vectors.build_stream([fmt.random_tile(rng, d) for d in (0.5, 0.1, 1.0, 0.7) * 3])
    for W, L in ((32, 8), (8, 4)):
        got, c = cyclesim.run(W, L, s["bitmap"], s["nz"], s["scale"], s["n"],
                              B_bits=4096, T=40, in_depth=depth)
        assert vectors.compare(got, s["expected"]) == []
        assert c.lat_in_sum >= c.lat_front_sum
