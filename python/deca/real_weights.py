"""Real pruned LLM weights -> tiles for E2.

  PYTHONPATH=python python -m deca.real_weights --layer 5 --proj fc1 --density 0.5 0.3

Needs torch + transformers (installed by the setup script; ~250 MB model
download on first run). Everything after loading is plain numpy, so
`prune_and_tile` can also be fed any 2-D array (a .npy you already have).

Output: results/tiles_<label>.npz with q (N,16,32) int8, e (N,16) uint8.
"""
import argparse, os
import numpy as np
from . import fmt, model

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))


def magnitude_prune(w: np.ndarray, density: float) -> np.ndarray:
    """Global (per-layer) magnitude pruning: keep the largest `density` fraction."""
    if density >= 1.0:
        return w.copy()
    thr = np.quantile(np.abs(w), 1.0 - density)
    return np.where(np.abs(w) >= thr, w, 0.0)


def wanda_prune(w: np.ndarray, act_norm: np.ndarray, density: float) -> np.ndarray:
    """Wanda: score = |w| * ||x_j||, pruned per output row. act_norm has one
    entry per input feature (column). Stretch goal: collect act_norm with a
    forward hook over a few calibration sentences."""
    score = np.abs(w) * act_norm[None, :]
    k = int(round(w.shape[1] * (1 - density)))
    out = w.copy()
    if k > 0:
        idx = np.argpartition(score, k - 1, axis=1)[:, :k]
        np.put_along_axis(out, idx, 0.0, axis=1)
    return out


def to_tiles(w: np.ndarray):
    """Cut a 2-D weight matrix into 16x32 tiles (AMX layout: 16 rows of 32
    consecutive weights). Ragged edges are dropped."""
    r, c = (w.shape[0] // 16) * 16, (w.shape[1] // 32) * 32
    w = w[:r, :c]
    return w.reshape(r // 16, 16, c // 32, 32).transpose(0, 2, 1, 3).reshape(-1, 16, 32)


def prune_and_tile(w: np.ndarray, density: float, label: str, method="magnitude", act_norm=None):
    wp = magnitude_prune(w, density) if method == "magnitude" else wanda_prune(w, act_norm, density)
    tiles = to_tiles(wp)
    q = np.zeros(tiles.shape, dtype=np.int8)
    e = np.zeros((len(tiles), 16), dtype=np.uint8)
    for i, t in enumerate(tiles):
        q[i], e[i] = fmt.quantize_tile(t)
    bits = (q != 0).astype(np.uint8).reshape(len(q), -1)
    print(f"{label}: {len(q)} tiles | density after pruning {np.mean(wp != 0):.3f} "
          f"-> after INT4 quantisation {bits.mean():.3f}")
    d_act = float(bits.mean())
    for W in (8, 16, 32):
        disp = model.dispersion_index(bits.reshape(-1), W)
        print(f"   W={W:2d}: dispersion index {disp:.3f} (1.0 = binomial)")
        for L in (4, 8, 16, 32):
            if L > W:
                continue
            ex = np.mean([model.exact_cycles_per_tile(b, W, L)[0] for b in bits])
            bi = model.binomial_cycles_per_tile(W, L, d_act)
            bb = model.betabinom_cycles_per_tile(W, L, d_act, disp)
            print(f"         L={L:2d}: exact {ex:7.2f} | binomial {bi:7.2f} ({100 * (ex / bi - 1):+5.2f}%) "
                  f"| beta-binomial {bb:7.2f} ({100 * (ex / bb - 1):+5.2f}%)")
    out = os.path.join(ROOT, "results", f"tiles_{label}.npz")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    np.savez_compressed(out, q=q, e=e, label=label, d_nominal=density)
    print("   wrote", out)
    return out


_MODEL = {}


def load_opt_layer(layer: int, proj: str, model_name="facebook/opt-125m") -> np.ndarray:
    import torch
    from transformers import AutoModelForCausalLM
    if model_name not in _MODEL:                       # load once, reuse for every layer
        _MODEL[model_name] = AutoModelForCausalLM.from_pretrained(model_name, dtype=torch.float32)
    blk = _MODEL[model_name].model.decoder.layers[layer]
    mod = getattr(blk, proj) if hasattr(blk, proj) else getattr(blk.self_attn, proj)
    return mod.weight.detach().cpu().numpy().astype(np.float64)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--layer", type=int, nargs="+", default=[5], help="decoder layer(s), 0-11 for OPT-125M")
    p.add_argument("--proj", nargs="+", default=["fc1"], help="fc1 fc2 q_proj k_proj v_proj out_proj")
    p.add_argument("--density", type=float, nargs="+", default=[0.5, 0.3])
    p.add_argument("--npy", help="use this 2-D .npy instead of downloading OPT-125M")
    p.add_argument("--model", default="facebook/opt-125m")
    a = p.parse_args()
    jobs = [(None, None)] if a.npy else [(l, pr) for l in a.layer for pr in a.proj]
    for layer, proj in jobs:
        w = np.load(a.npy) if a.npy else load_opt_layer(layer, proj, a.model)
        name = os.path.splitext(os.path.basename(a.npy))[0] if a.npy else f"opt125m_l{layer}_{proj}"
        print(f"\n== {name}: weight matrix {w.shape}")
        for d in a.density:
            prune_and_tile(w, d, f"{name}_d{int(round(d * 100))}")


if __name__ == "__main__":
    main()
