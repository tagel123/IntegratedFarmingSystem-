"""Grey-Level Co-occurrence Matrix (GLCM) texture features (Haralick et al., 1973).

The input layer (typically NIR reflectance or NDVI) is linearly quantised to
`levels` grey levels between its 2nd and 98th percentile inside the plot mask.
Masked pixels are assigned an extra level 0 that is removed from the
co-occurrence matrix, so plot boundaries and masked clouds/bare soil do not
contribute texture. Matrices for 0, 45, 90 and 135 degrees are averaged
(rotation invariance).
"""
from __future__ import annotations

import numpy as np
from skimage.feature import graycomatrix, graycoprops

DEFAULT_ANGLES = (0.0, np.pi / 4, np.pi / 2, 3 * np.pi / 4)
FEATURES = ("contrast", "dissimilarity", "homogeneity", "energy", "correlation", "asm", "entropy",
            "glcm_mean", "glcm_variance")


def quantize(layer: np.ndarray, mask: np.ndarray, levels: int) -> np.ndarray:
    """Return uint8 image where 0 = masked and 1..levels are grey levels."""
    valid = mask & np.isfinite(layer)
    q = np.zeros(layer.shape, dtype=np.uint8)
    if valid.sum() < 2:
        return q
    lo, hi = np.percentile(layer[valid], [2, 98])
    if hi - lo < 1e-9:
        q[valid] = 1
        return q
    scaled = (np.clip(layer, lo, hi) - lo) / (hi - lo)
    q[valid] = (np.floor(scaled[valid] * (levels - 1e-9)) + 1).astype(np.uint8)
    return q


def glcm_features(layer: np.ndarray, mask: np.ndarray | None = None, levels: int = 32,
                  distances: tuple[int, ...] = (1,), angles: tuple[float, ...] = DEFAULT_ANGLES) -> dict:
    if mask is None:
        mask = np.isfinite(layer)
    q = quantize(layer, mask, levels)
    n_valid = int((q > 0).sum())
    if n_valid < 9:
        return {k: None for k in FEATURES} | {"n_pixels": n_valid}
    glcm = graycomatrix(q, distances=list(distances), angles=list(angles), levels=levels + 1,
                        symmetric=True, normed=False).astype(np.float64)
    glcm = glcm[1:, 1:, :, :]  # drop masked level
    sums = glcm.sum(axis=(0, 1), keepdims=True)
    sums[sums == 0] = 1
    p = glcm / sums
    out = {}
    for prop in ("contrast", "dissimilarity", "homogeneity", "energy", "correlation", "ASM"):
        vals = graycoprops(p, prop)
        vals = vals[np.isfinite(vals)]
        out[prop.lower()] = float(vals.mean()) if vals.size else None
    with np.errstate(divide="ignore", invalid="ignore"):
        ent = -np.nansum(np.where(p > 0, p * np.log2(p), 0.0), axis=(0, 1))
    out["entropy"] = float(ent.mean())
    i = np.arange(1, levels + 1, dtype=np.float64)[:, None, None, None]
    mean = (p * i).sum(axis=(0, 1))
    var = (p * (i - mean) ** 2).sum(axis=(0, 1))
    out["glcm_mean"] = float(mean.mean())
    out["glcm_variance"] = float(var.mean())
    out["n_pixels"] = n_valid
    return out


def texture_map(layer: np.ndarray, mask: np.ndarray, feature: str = "contrast", window: int = 9,
                step: int = 3, levels: int = 16) -> np.ndarray:
    """Moving-window GLCM map (block-sampled every `step` pixels, then expanded)."""
    h, w = layer.shape
    out = np.full((h, w), np.nan, dtype="float32")
    half = window // 2
    for r in range(half, h - half, step):
        for c in range(half, w - half, step):
            win_mask = mask[r - half:r + half + 1, c - half:c + half + 1]
            if win_mask.mean() < 0.6:
                continue
            feats = glcm_features(layer[r - half:r + half + 1, c - half:c + half + 1], win_mask, levels=levels)
            val = feats.get(feature)
            if val is not None:
                out[max(0, r - step // 2):r + step - step // 2, max(0, c - step // 2):c + step - step // 2] = val
    out[~mask] = np.nan
    return out
