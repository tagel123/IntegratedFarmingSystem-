import numpy as np
import pytest

from app.remote_sensing.indices import INDEX_DEFINITIONS, compute_all, compute_index
from app.remote_sensing.texture import glcm_features


def test_ndvi_and_friends():
    nir, red, green, re = np.array([0.5]), np.array([0.1]), np.array([0.08]), np.array([0.25])
    assert compute_index("NDVI", red=red, nir=nir)[0] == pytest.approx(0.4 / 0.6)
    assert compute_index("NDRE", red_edge=re, nir=nir)[0] == pytest.approx(0.25 / 0.75)
    assert compute_index("GNDVI", green=green, nir=nir)[0] == pytest.approx(0.42 / 0.58)
    assert compute_index("SAVI", red=red, nir=nir)[0] == pytest.approx(1.5 * 0.4 / 1.1)
    assert compute_index("OSAVI", red=red, nir=nir)[0] == pytest.approx(1.16 * 0.4 / 0.76)
    assert compute_index("CIRE", red_edge=re, nir=nir)[0] == pytest.approx(1.0)
    assert compute_index("CIG", green=green, nir=nir)[0] == pytest.approx(0.5 / 0.08 - 1)


def test_zero_denominator_is_nan_not_inf():
    v = compute_index("NDVI", red=np.array([0.0]), nir=np.array([0.0]))
    assert np.isnan(v[0])


def test_compute_all_covers_definitions():
    b = {k: np.full((4, 4), v) for k, v in dict(green=0.07, red=0.04, red_edge=0.2, nir=0.45).items()}
    out = compute_all(b)
    assert set(INDEX_DEFINITIONS) <= set(out)
    assert all(np.isfinite(a).all() for a in out.values())


def test_glcm_uniform_vs_random():
    rng = np.random.default_rng(0)
    flat = np.full((40, 40), 0.5)
    noisy = rng.random((40, 40))
    f_flat = glcm_features(flat + rng.normal(0, 1e-6, flat.shape))
    f_noisy = glcm_features(noisy)
    assert f_noisy["contrast"] > f_flat["contrast"]
    assert f_noisy["entropy"] > f_flat["entropy"]
    assert f_flat["homogeneity"] > f_noisy["homogeneity"]


def test_glcm_respects_mask():
    rng = np.random.default_rng(1)
    layer = rng.random((30, 30))
    mask = np.zeros_like(layer, dtype=bool)
    mask[:2, :2] = True
    assert glcm_features(layer, mask)["contrast"] is None  # too few valid pixels
