"""Butterfly expansion network (deca.bfly) == the crossbar it replaces."""
import random
import pytest
from deca import bfly


def _sd(mask, W):
    k = bin(mask).count("1")
    return [100 + i for i in range(k)] + [-1 - i for i in range(W - k)]   # garbage tail must never leak


@pytest.mark.parametrize("W", [2, 4, 8, 16])
def test_bfly_exhaustive(W):
    for m in range(1 << W):
        assert bfly.expand_bfly(m, _sd(m, W), W) == bfly.expand_ref(m, _sd(m, W), W)


@pytest.mark.parametrize("W", [32, 64])
def test_bfly_random(W):
    rng = random.Random(W)
    for _ in range(20000):
        m = rng.getrandbits(W)
        assert bfly.expand_bfly(m, _sd(m, W), W) == bfly.expand_ref(m, _sd(m, W), W)
    for m in (0, (1 << W) - 1, 1, 1 << (W - 1), int("01" * (W // 2), 2)):
        assert bfly.expand_bfly(m, _sd(m, W), W) == bfly.expand_ref(m, _sd(m, W), W)
