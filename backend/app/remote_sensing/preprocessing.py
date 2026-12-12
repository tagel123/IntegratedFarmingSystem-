"""Raster preprocessing pipeline for Sentinel-2 / UAV multispectral GeoTIFFs.

Steps (each reported in the processing log):
 1. metadata inspection (driver, CRS, transform, resolution, dtype, nodata, band descriptions)
 2. CRS verification and reprojection to the metric working CRS (EPSG:32637) via WarpedVRT
 3. optional resampling to a target resolution (bilinear for reflectance)
 4. band identification (descriptions or user mapping; default order Green, Red, RedEdge, NIR)
 5. reflectance normalisation (DN -> 0-1 using scale factor; auto-detects 0-10000 scaling)
 6. NoData removal and outlier detection (outside 0-1 or robust z-score > 6)
 7. cloud and shadow masking (brightness heuristics; replace with SCL/Fmask when available)
 8. bare-soil masking (NDVI < threshold) for crop-only statistics
 9. plot-based zonal statistics (polygons rasterised in the raster grid)
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import rasterio
from rasterio.crs import CRS
from rasterio.enums import Resampling
from rasterio.features import geometry_mask
from rasterio.vrt import WarpedVRT
from rasterio.warp import transform_bounds, transform_geom

log = logging.getLogger(__name__)
WORK_CRS = CRS.from_epsg(32637)
BAND_ALIASES = {
    "green": ("green", "b3", "b03", "g", "band_3"),
    "red": ("red", "b4", "b04", "r", "band_4"),
    "red_edge": ("red_edge", "rededge", "re", "b5", "b05", "red edge", "band_5"),
    "nir": ("nir", "b8", "b08", "nir1", "near infrared", "band_8"),
}


@dataclass
class PreparedRaster:
    bands: dict[str, np.ndarray]
    transform: object
    crs: CRS
    width: int
    height: int
    masks: dict[str, np.ndarray]
    valid: np.ndarray
    log: list[str] = field(default_factory=list)
    metadata: dict = field(default_factory=dict)


def inspect_raster(path: str | Path) -> dict:
    with rasterio.open(path) as src:
        try:
            b4326 = transform_bounds(src.crs, "EPSG:4326", *src.bounds) if src.crs else None
        except Exception:  # noqa: BLE001
            b4326 = None
        stats = []
        sample = src.read(out_shape=(src.count, min(src.height, 256), min(src.width, 256)), masked=True)
        for i in range(src.count):
            band = sample[i]
            stats.append({"band": i + 1, "description": src.descriptions[i],
                          "min": float(band.min()) if band.count() else None,
                          "max": float(band.max()) if band.count() else None,
                          "mean": float(band.mean()) if band.count() else None})
        return {
            "driver": src.driver, "width": src.width, "height": src.height, "count": src.count,
            "dtype": src.dtypes[0], "crs": src.crs.to_string() if src.crs else None,
            "epsg": src.crs.to_epsg() if src.crs else None, "resolution": list(src.res),
            "transform": list(src.transform)[:6], "nodata": src.nodata, "bounds": list(src.bounds),
            "bounds_wgs84": list(b4326) if b4326 else None, "descriptions": list(src.descriptions),
            "tags": src.tags(), "band_stats": stats,
        }


def identify_bands(descriptions: list[str | None], count: int, mapping: dict[str, int] | None = None) -> dict[str, int]:
    if mapping:
        return {k: int(v) for k, v in mapping.items()}
    found: dict[str, int] = {}
    for idx, desc in enumerate(descriptions, start=1):
        if not desc:
            continue
        d = desc.strip().lower()
        for key, aliases in BAND_ALIASES.items():
            if d in aliases and key not in found:
                found[key] = idx
    if len(found) >= 2:
        return found
    default = ["green", "red", "red_edge", "nir"]
    if count >= 4:
        return {k: i + 1 for i, k in enumerate(default)}
    if count == 3:
        return {"green": 1, "red": 2, "nir": 3}
    raise ValueError(f"Cannot identify spectral bands in a {count}-band raster; provide a band mapping")


def prepare_raster(path: str | Path, band_map: dict[str, int] | None = None, target_res: float | None = None,
                   scale_factor: float | None = None, bare_soil_ndvi: float = 0.25,
                   cloud_mask: bool = True) -> PreparedRaster:
    steps: list[str] = []
    with rasterio.open(path) as src:
        meta = inspect_raster(path)
        steps.append(f"inspected: {src.width}x{src.height}, {src.count} bands, {src.dtypes[0]}, CRS {meta['crs']}")
        if src.crs is None:
            raise ValueError("Raster has no coordinate reference system; georeference it before upload")
        need_warp = src.crs != WORK_CRS or (target_res and abs(src.res[0] - target_res) > 1e-6)
        if need_warp:
            vrt_opts = {"crs": WORK_CRS, "resampling": Resampling.bilinear}
            if target_res:
                from rasterio.warp import calculate_default_transform
                tr, w, h = calculate_default_transform(src.crs, WORK_CRS, src.width, src.height, *src.bounds,
                                                       resolution=target_res)
                vrt_opts.update(transform=tr, width=w, height=h)
            ds = WarpedVRT(src, **vrt_opts)
            steps.append(f"reprojected {meta['crs']} -> EPSG:32637" + (f" at {target_res} m" if target_res else ""))
        else:
            ds = src
            steps.append("CRS verified: EPSG:32637 (no reprojection needed)")
        try:
            data = ds.read(masked=True).astype("float32")
            transform, width, height = ds.transform, ds.width, ds.height
        finally:
            if ds is not src:
                ds.close()
        bmap = identify_bands(list(src.descriptions), src.count, band_map)
        steps.append(f"bands identified: {bmap}")
        tag_scale = src.tags().get("SCALE_FACTOR")
    nodata = np.ma.getmaskarray(data).any(axis=0)
    arr = data.filled(np.nan)
    if scale_factor is None:
        mx = np.nanpercentile(arr[:, ~nodata], 99) if (~nodata).any() else 1.0
        scale_factor = float(tag_scale) if tag_scale else (0.0001 if mx > 2.0 else 1.0)
    arr = arr * scale_factor
    steps.append(f"reflectance normalised with scale factor {scale_factor}")
    bands = {k: arr[i - 1] for k, i in bmap.items()}
    stack = np.stack(list(bands.values()))
    out_of_range = np.any((stack < 0) | (stack > 1), axis=0) & ~nodata
    outlier = np.zeros_like(nodata)
    for k, b in bands.items():
        v = b[~nodata & ~out_of_range]
        if v.size > 50:
            med = np.median(v)
            mad = np.median(np.abs(v - med)) * 1.4826 + 1e-6
            outlier |= (np.abs(b - med) / mad > 6) & ~nodata
    cloud = np.zeros_like(nodata)
    shadow = np.zeros_like(nodata)
    if cloud_mask and all(k in bands for k in ("green", "red", "nir")):
        bright = (bands["green"] > 0.25) & (bands["red"] > 0.25)
        flat = np.abs(bands["nir"] - bands["red"]) / (bands["nir"] + bands["red"] + 1e-6) < 0.15
        cloud = bright & flat & ~nodata
        dark = (bands["nir"] < 0.10) & (bands["green"] < 0.045) & (bands["red"] < 0.05)
        shadow = dark & ~nodata
    # outliers that are explained by cloud are counted as cloud, not outliers
    outlier &= ~cloud
    valid = ~(nodata | out_of_range | cloud | shadow)
    with np.errstate(divide="ignore", invalid="ignore"):
        ndvi = (bands["nir"] - bands["red"]) / (bands["nir"] + bands["red"])
    bare = valid & (ndvi < bare_soil_ndvi)
    for name, m in (("nodata", nodata), ("out_of_range", out_of_range), ("outlier", outlier), ("cloud", cloud),
                    ("shadow", shadow), ("bare_soil", bare)):
        steps.append(f"{name} mask: {int(m.sum())} px ({100 * m.mean():.2f} %)")
    for k in bands:
        bands[k] = np.where(valid, bands[k], np.nan).astype("float32")
    valid &= ~outlier
    return PreparedRaster(bands=bands, transform=transform, crs=WORK_CRS, width=width, height=height,
                          masks={"nodata": nodata, "out_of_range": out_of_range, "outlier": outlier, "cloud": cloud,
                                 "shadow": shadow, "bare_soil": bare},
                          valid=valid, log=steps, metadata=meta)


def plot_window(pr: PreparedRaster, geom_wgs84: dict, buffer_px: int = 1):
    """Return (row_slice, col_slice, mask) of a WGS 84 polygon inside the prepared raster."""
    g = transform_geom("EPSG:4326", pr.crs, geom_wgs84)
    inside = ~geometry_mask([g], out_shape=(pr.height, pr.width), transform=pr.transform, all_touched=False, invert=False)
    if not inside.any():
        return None
    rr, cc = np.where(inside)
    r0, r1 = max(0, rr.min() - buffer_px), min(pr.height, rr.max() + buffer_px + 1)
    c0, c1 = max(0, cc.min() - buffer_px), min(pr.width, cc.max() + buffer_px + 1)
    return slice(r0, r1), slice(c0, c1), inside[r0:r1, c0:c1]
