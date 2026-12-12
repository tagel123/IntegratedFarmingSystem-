"""Plot-level spectral + spatial feature extraction shared by the image pipeline,
the synthetic data generator and the yield model (one code path for all)."""
from __future__ import annotations

import numpy as np

from .indices import compute_all, summarize
from .texture import glcm_features

BAND_KEYS = ("green", "red", "red_edge", "nir")
CORE_INDICES = ["NDVI", "NDRE", "GNDVI", "SAVI", "OSAVI", "CIRE", "CIG", "MTCI", "MCARI2", "EVI2"]


def masks_for(bands: dict[str, np.ndarray], valid: np.ndarray | None = None, bare_soil_ndvi: float = 0.25):
    """Return (valid_mask, crop_mask) where crop_mask excludes bare soil pixels."""
    stack = np.stack([bands[k] for k in BAND_KEYS if bands.get(k) is not None])
    finite = np.all(np.isfinite(stack), axis=0)
    if valid is not None:
        finite &= valid
    with np.errstate(divide="ignore", invalid="ignore"):
        ndvi = (bands["nir"] - bands["red"]) / (bands["nir"] + bands["red"])
    crop = finite & (ndvi >= bare_soil_ndvi)
    return finite, crop, ndvi


def extract_plot_features(bands: dict[str, np.ndarray], valid: np.ndarray | None = None,
                          glcm_levels: int = 32) -> dict:
    valid_mask, crop_mask, ndvi = masks_for(bands, valid)
    n_valid = int(valid_mask.sum())
    feats: dict = {"n_pixels": n_valid}
    if n_valid == 0:
        return feats
    feats["crop_coverage"] = float(crop_mask.sum() / n_valid)
    use = crop_mask if crop_mask.sum() >= 9 else valid_mask
    for k in BAND_KEYS:
        if bands.get(k) is not None:
            v = bands[k][use]
            feats[f"refl_{k}_mean"] = float(np.nanmean(v))
            feats[f"refl_{k}_std"] = float(np.nanstd(v))
    vis = compute_all({k: bands.get(k) for k in BAND_KEYS}, CORE_INDICES)
    feats["vi"] = {}
    for name, arr in vis.items():
        s = summarize(np.where(valid_mask, arr, np.nan))
        feats["vi"][name] = s
        feats[f"{name.lower()}_mean"] = s["mean"]
        feats[f"{name.lower()}_std"] = s["std"]
    nd = ndvi[valid_mask]
    feats["ndvi_cv_pct"] = float(100 * np.nanstd(nd) / max(abs(np.nanmean(nd)), 1e-6))
    feats["texture"] = {}
    for layer_name, layer in (("NIR", bands["nir"]), ("NDVI", ndvi)):
        g = glcm_features(layer, valid_mask, levels=glcm_levels)
        v = layer[valid_mask]
        g["cv_pct"] = float(100 * np.nanstd(v) / max(abs(np.nanmean(v)), 1e-6))
        feats["texture"][layer_name] = g
    for k in ("contrast", "dissimilarity", "homogeneity", "energy", "correlation", "asm", "entropy"):
        feats[f"glcm_{k}"] = feats["texture"]["NDVI"].get(k)
    return feats


def flat_features(feats: dict) -> dict:
    """Drop nested dicts so the result can be stored as a training-table row."""
    return {k: v for k, v in feats.items() if not isinstance(v, dict)}
