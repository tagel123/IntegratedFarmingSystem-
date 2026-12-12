"""Vegetation and crop-condition indices from Green, Red, Red-Edge and NIR bands.

Inputs are surface reflectance arrays scaled 0-1. Sentinel-2 band mapping:
Green = B3 (560 nm), Red = B4 (665 nm), Red Edge = B5 (705 nm), NIR = B8 (842 nm).
Typical UAV multispectral cameras (e.g. MicaSense, Parrot Sequoia) provide the same
four bands. Formulas and references are documented in docs/scientific-methods.md.
"""
from __future__ import annotations

import numpy as np

EPS = 1e-6

INDEX_DEFINITIONS: dict[str, dict] = {
    "NDVI": {"formula": "(NIR - Red) / (NIR + Red)", "bands": ["nir", "red"],
             "reference": "Rouse et al. (1974)", "range": [-1, 1]},
    "NDRE": {"formula": "(NIR - RedEdge) / (NIR + RedEdge)", "bands": ["nir", "red_edge"],
             "reference": "Gitelson & Merzlyak (1994)", "range": [-1, 1]},
    "GNDVI": {"formula": "(NIR - Green) / (NIR + Green)", "bands": ["nir", "green"],
              "reference": "Gitelson et al. (1996)", "range": [-1, 1]},
    "SAVI": {"formula": "1.5 * (NIR - Red) / (NIR + Red + 0.5)", "bands": ["nir", "red"],
             "reference": "Huete (1988), L = 0.5", "range": [-1.5, 1.5]},
    "OSAVI": {"formula": "1.16 * (NIR - Red) / (NIR + Red + 0.16)", "bands": ["nir", "red"],
              "reference": "Rondeaux et al. (1996)", "range": [-1.2, 1.2]},
    "CIRE": {"formula": "NIR / RedEdge - 1", "bands": ["nir", "red_edge"],
             "reference": "Gitelson et al. (2003), red-edge chlorophyll index", "range": [0, 15]},
    "CIG": {"formula": "NIR / Green - 1", "bands": ["nir", "green"],
            "reference": "Gitelson et al. (2003), green chlorophyll index", "range": [0, 20]},
    "MTCI": {"formula": "(NIR - RedEdge) / (RedEdge - Red)", "bands": ["nir", "red_edge", "red"],
             "reference": "Dash & Curran (2004); 4-band approximation using NIR (B8) instead of B6",
             "range": [-10, 15]},
    "MCARI2": {"formula": "1.5*(2.5*(NIR-Red) - 1.3*(NIR-Green)) / sqrt((2*NIR+1)^2 - (6*NIR - 5*sqrt(Red)) - 0.5)",
               "bands": ["nir", "red", "green"], "reference": "Haboudane et al. (2004)", "range": [-1, 1.5]},
    "RVI": {"formula": "NIR / Red", "bands": ["nir", "red"], "reference": "Jordan (1969)", "range": [0, 40]},
    "EVI2": {"formula": "2.5 * (NIR - Red) / (NIR + 2.4*Red + 1)", "bands": ["nir", "red"],
             "reference": "Jiang et al. (2008)", "range": [-1, 1]},
    "NDWI_G": {"formula": "(Green - NIR) / (Green + NIR)", "bands": ["green", "nir"],
               "reference": "McFeeters (1996)", "range": [-1, 1]},
}


def _nd(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    return (a - b) / np.where(np.abs(a + b) < EPS, np.nan, a + b)


def compute_index(name: str, green=None, red=None, red_edge=None, nir=None) -> np.ndarray:
    g, r, re, n = green, red, red_edge, nir
    with np.errstate(divide="ignore", invalid="ignore"):
        if name == "NDVI":
            out = _nd(n, r)
        elif name == "NDRE":
            out = _nd(n, re)
        elif name == "GNDVI":
            out = _nd(n, g)
        elif name == "SAVI":
            out = 1.5 * (n - r) / (n + r + 0.5)
        elif name == "OSAVI":
            out = 1.16 * (n - r) / (n + r + 0.16)
        elif name == "CIRE":
            out = n / np.where(re < EPS, np.nan, re) - 1.0
        elif name == "CIG":
            out = n / np.where(g < EPS, np.nan, g) - 1.0
        elif name == "MTCI":
            den = re - r
            out = (n - re) / np.where(np.abs(den) < EPS, np.nan, den)
        elif name == "MCARI2":
            rad = (2 * n + 1) ** 2 - (6 * n - 5 * np.sqrt(np.clip(r, 0, None))) - 0.5
            out = 1.5 * (2.5 * (n - r) - 1.3 * (n - g)) / np.sqrt(np.where(rad <= 0, np.nan, rad))
        elif name == "RVI":
            out = n / np.where(r < EPS, np.nan, r)
        elif name == "EVI2":
            out = 2.5 * (n - r) / (n + 2.4 * r + 1.0)
        elif name == "NDWI_G":
            out = _nd(g, n)
        else:
            raise KeyError(f"Unknown index {name}")
    lo, hi = INDEX_DEFINITIONS[name]["range"]
    out = np.asarray(out, dtype="float32")
    out[(out < lo) | (out > hi)] = np.nan
    return out


def compute_all(bands: dict[str, np.ndarray], names: list[str] | None = None) -> dict[str, np.ndarray]:
    names = names or list(INDEX_DEFINITIONS)
    available = {k for k, v in bands.items() if v is not None}
    out = {}
    for name in names:
        if set(INDEX_DEFINITIONS[name]["bands"]) <= available:
            out[name] = compute_index(name, bands.get("green"), bands.get("red"), bands.get("red_edge"), bands.get("nir"))
    return out


def summarize(values: np.ndarray) -> dict:
    v = values[np.isfinite(values)]
    if v.size == 0:
        return {"mean": None, "std": None, "min": None, "max": None, "median": None, "p10": None, "p90": None, "n_pixels": 0}
    return {
        "mean": float(v.mean()), "std": float(v.std()), "min": float(v.min()), "max": float(v.max()),
        "median": float(np.median(v)), "p10": float(np.percentile(v, 10)), "p90": float(np.percentile(v, 90)),
        "n_pixels": int(v.size),
    }
