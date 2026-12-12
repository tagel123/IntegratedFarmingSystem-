"""Remote sensing processing service: raster -> plot spectra, indices, GLCM texture."""
from __future__ import annotations

import io
import json
import logging
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from sqlalchemy import text

from ..core.config import settings
from ..core.db import engine, one, rows
from ..remote_sensing.features import extract_plot_features
from ..remote_sensing.indices import compute_index
from ..remote_sensing.preprocessing import prepare_raster, plot_window
from ..remote_sensing.texture import texture_map

log = logging.getLogger(__name__)
TABLE = {"SATELLITE": "satellite_imagery", "UAV": "uav_imagery"}


def image_record(conn, kind: str, image_id: int) -> dict:
    rec = one(conn, f"SELECT *, ST_AsGeoJSON(footprint)::json AS footprint_geojson FROM {TABLE[kind]} WHERE image_id = :i", i=image_id)
    if not rec:
        raise KeyError(f"{kind} image {image_id} not found")
    return rec


def process_image(kind: str, image_id: int, progress=None) -> dict:
    """Run the full pipeline for one registered image and store plot-level results."""
    kind = kind.upper()
    progress = progress or (lambda pct, msg: None)
    with engine.begin() as conn:
        rec = image_record(conn, kind, image_id)
        conn.execute(text(f"UPDATE {TABLE[kind]} SET status = 'PROCESSING' WHERE image_id = :i"), {"i": image_id})
    path = settings.resolve_data_path(rec["file_path"])
    progress(5, f"opening {path.name}")
    pr = prepare_raster(path)
    progress(30, "preprocessing complete")
    source = "SATELLITE" if kind == "SATELLITE" else "UAV"
    observed_on = str(rec["acquired_at"])[:10]
    is_syn = bool(rec["is_synthetic"])
    ds = "SYNTHETIC" if is_syn else ("SATELLITE" if kind == "SATELLITE" else "UAV")
    with engine.connect() as conn:
        plots = rows(conn, """SELECT p.plot_id, p.code, ST_AsGeoJSON(p.boundary)::json AS g
                              FROM agricultural_plots p
                              WHERE ST_Intersects(p.boundary, (SELECT footprint FROM """ + TABLE[kind] + """ WHERE image_id = :i))""",
                     i=image_id)
    results = []
    levels = 32 if rec["resolution_m"] and rec["resolution_m"] <= 3 else 8
    for n, p in enumerate(plots):
        win = plot_window(pr, p["g"])
        if win is None:
            continue
        rs, cs, inside = win
        sub = {k: v[rs, cs] for k, v in pr.bands.items()}
        valid = inside & pr.valid[rs, cs]
        if valid.sum() < 4:
            results.append({"plot_id": p["plot_id"], "code": p["code"], "skipped": "insufficient clear pixels"})
            continue
        feats = extract_plot_features(sub, valid, glcm_levels=levels)
        feats["plot_id"] = p["plot_id"]
        feats["code"] = p["code"]
        feats["cloud_fraction"] = float((pr.masks["cloud"][rs, cs] & inside).sum() / max(inside.sum(), 1))
        results.append(feats)
        if n % 6 == 0:
            progress(30 + 60 * (n + 1) / max(len(plots), 1), f"zonal statistics {n + 1}/{len(plots)}")
    with engine.begin() as conn:
        for f in results:
            if "skipped" in f:
                continue
            pid = f["plot_id"]
            conn.execute(text("""DELETE FROM spectral_reflectance WHERE plot_id=:p AND source_type=:s AND source_image_id=:i
                                 AND measurement_level='PLOT'"""), {"p": pid, "s": source, "i": image_id})
            conn.execute(text("""INSERT INTO spectral_reflectance (plot_id, source_type, source_image_id, observed_on, measurement_level,
                                 statistic, green, red, red_edge, nir, n_pixels, data_source, is_synthetic)
                                 VALUES (:p, :s, :i, :d, 'PLOT', 'MEAN', :g, :r, :re, :n, :np, :ds, :syn)"""),
                         {"p": pid, "s": source, "i": image_id, "d": observed_on, "g": f.get("refl_green_mean"),
                          "r": f.get("refl_red_mean"), "re": f.get("refl_red_edge_mean"), "n": f.get("refl_nir_mean"),
                          "np": f["n_pixels"], "ds": ds, "syn": is_syn})
            for name, s in f["vi"].items():
                conn.execute(text("""INSERT INTO vegetation_indices (plot_id, source_type, source_image_id, observed_on, index_name,
                                     mean, std, min, max, median, p10, p90, n_pixels, data_source, is_synthetic)
                                     VALUES (:p, :s, :i, :d, :n, :mean, :std, :min, :max, :median, :p10, :p90, :np, :ds, :syn)
                                     ON CONFLICT (plot_id, source_type, source_image_id, observed_on, index_name) DO UPDATE SET
                                     mean=EXCLUDED.mean, std=EXCLUDED.std, min=EXCLUDED.min, max=EXCLUDED.max,
                                     median=EXCLUDED.median, p10=EXCLUDED.p10, p90=EXCLUDED.p90, n_pixels=EXCLUDED.n_pixels"""),
                             {"p": pid, "s": source, "i": image_id, "d": observed_on, "n": name, **s, "np": s["n_pixels"],
                              "ds": ds, "syn": is_syn})
            for layer, t in f["texture"].items():
                conn.execute(text("""INSERT INTO spatial_texture_features (plot_id, source_type, source_image_id, observed_on, input_layer,
                                     gray_levels, distances, angles_deg, contrast, dissimilarity, homogeneity, energy, correlation,
                                     asm, entropy, glcm_mean, glcm_variance, cv_pct, n_pixels, data_source, is_synthetic)
                                     VALUES (:p, :s, :i, :d, :l, :lev, ARRAY[1], ARRAY[0,45,90,135]::float8[], :contrast,
                                     :dissimilarity, :homogeneity, :energy, :correlation, :asm, :entropy, :glcm_mean,
                                     :glcm_variance, :cv_pct, :n_pixels, :ds, :syn)
                                     ON CONFLICT (plot_id, source_type, source_image_id, observed_on, input_layer) DO UPDATE SET
                                     contrast=EXCLUDED.contrast, dissimilarity=EXCLUDED.dissimilarity, homogeneity=EXCLUDED.homogeneity,
                                     energy=EXCLUDED.energy, correlation=EXCLUDED.correlation, asm=EXCLUDED.asm,
                                     entropy=EXCLUDED.entropy, glcm_mean=EXCLUDED.glcm_mean, glcm_variance=EXCLUDED.glcm_variance,
                                     cv_pct=EXCLUDED.cv_pct, n_pixels=EXCLUDED.n_pixels"""),
                             {"p": pid, "s": source, "i": image_id, "d": observed_on, "l": layer, "lev": levels, **t,
                              "ds": ds, "syn": is_syn})
        meta = {"preprocessing_log": pr.log, "processed_at": datetime.now(timezone.utc).isoformat(),
                "plots_processed": sum(1 for f in results if "skipped" not in f)}
        conn.execute(text(f"""UPDATE {TABLE[kind]} SET status='PROCESSED', metadata = metadata || CAST(:m AS jsonb)
                              WHERE image_id=:i"""), {"m": json.dumps(meta), "i": image_id})
    progress(100, "done")
    return {"image_id": image_id, "kind": kind, "plots": len(results), "log": pr.log,
            "summary": [{k: v for k, v in f.items() if k not in ("vi", "texture")} for f in results]}


def index_overlay(kind: str, image_id: int, index: str = "NDVI", texture: str | None = None) -> tuple[bytes, list]:
    """Render an index (or GLCM texture) map as PNG reprojected to WGS 84 for Leaflet overlays."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from rasterio.warp import Resampling, calculate_default_transform, reproject

    cache = settings.products_dir / "overlays"
    cache.mkdir(parents=True, exist_ok=True)
    key = f"{kind}_{image_id}_{index}_{texture or 'none'}"
    png_path, bounds_path = cache / f"{key}.png", cache / f"{key}.json"
    if png_path.exists() and bounds_path.exists():
        return png_path.read_bytes(), json.loads(bounds_path.read_text())
    with engine.connect() as conn:
        rec = image_record(conn, kind.upper(), image_id)
    pr = prepare_raster(settings.resolve_data_path(rec["file_path"]))
    b = pr.bands
    arr = compute_index(index, b.get("green"), b.get("red"), b.get("red_edge"), b.get("nir"))
    cmap, vmin, vmax = "RdYlGn", None, None
    if texture:
        arr = texture_map(arr, np.isfinite(arr), feature=texture, window=7, step=3, levels=16)
        cmap = "magma"
    finite = arr[np.isfinite(arr)]
    if finite.size:
        vmin, vmax = np.percentile(finite, [2, 98])
    dst_tr, w, h = calculate_default_transform(pr.crs, "EPSG:4326", pr.width, pr.height,
                                               *rasterio_bounds(pr))
    dst = np.full((h, w), np.nan, dtype="float32")
    reproject(arr, dst, src_transform=pr.transform, src_crs=pr.crs, dst_transform=dst_tr, dst_crs="EPSG:4326",
              resampling=Resampling.nearest, src_nodata=np.nan, dst_nodata=np.nan)
    norm = plt.Normalize(vmin=vmin, vmax=vmax)
    rgba = plt.get_cmap(cmap)(norm(dst))
    rgba[..., 3] = np.where(np.isfinite(dst), 0.85, 0.0)
    buf = io.BytesIO()
    plt.imsave(buf, rgba, format="png")
    west, north = dst_tr.c, dst_tr.f
    east, south = west + dst_tr.a * w, north + dst_tr.e * h
    bounds = [[south, west], [north, east]]
    png_path.write_bytes(buf.getvalue())
    bounds_path.write_text(json.dumps({"bounds": bounds, "vmin": float(vmin) if vmin is not None else None,
                                       "vmax": float(vmax) if vmax is not None else None, "cmap": cmap}))
    return buf.getvalue(), json.loads(bounds_path.read_text())


def rasterio_bounds(pr) -> tuple:
    t = pr.transform
    return (t.c, t.f + t.e * pr.height, t.c + t.a * pr.width, t.f)


def band_histograms(kind: str, image_id: int, bins: int = 50) -> dict:
    with engine.connect() as conn:
        rec = image_record(conn, kind.upper(), image_id)
    pr = prepare_raster(settings.resolve_data_path(rec["file_path"]))
    out = {"bands": {}, "preprocessing_log": pr.log}
    for k, v in pr.bands.items():
        vals = v[np.isfinite(v)]
        hist, edges = np.histogram(vals, bins=bins, range=(0, 0.6))
        out["bands"][k] = {"counts": hist.tolist(), "edges": edges.round(4).tolist(),
                           "mean": float(vals.mean()) if vals.size else None, "std": float(vals.std()) if vals.size else None}
    return out


def write_index_geotiff(kind: str, image_id: int, index: str, out_path: Path) -> Path:
    import rasterio
    with engine.connect() as conn:
        rec = image_record(conn, kind.upper(), image_id)
    pr = prepare_raster(settings.resolve_data_path(rec["file_path"]))
    b = pr.bands
    arr = compute_index(index, b.get("green"), b.get("red"), b.get("red_edge"), b.get("nir"))
    with rasterio.open(out_path, "w", driver="GTiff", height=pr.height, width=pr.width, count=1, dtype="float32",
                       crs=pr.crs, transform=pr.transform, nodata=np.nan, compress="deflate") as dst:
        dst.write(arr, 1)
        dst.set_band_description(1, index)
        dst.update_tags(INDEX=index, SOURCE=rec["file_path"],
                        LABEL="SYNTHETIC DEMONSTRATION DATA" if rec["is_synthetic"] else "DERIVED PRODUCT")
    return out_path
