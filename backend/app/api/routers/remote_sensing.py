"""/api/imagery, /api/spectral, /api/vegetation-indices, /api/texture"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response

from ...core.audit import audit
from ...core.db import feature_collection, get_conn, rows
from ...core.jobs import start_job
from ...core.security import current_user, require
from ...remote_sensing.indices import INDEX_DEFINITIONS
from ...services import imagery_service as svc

imagery = APIRouter(prefix="/api/imagery", tags=["imagery"])
spectral = APIRouter(prefix="/api/spectral", tags=["spectral"], dependencies=[Depends(current_user)])
vi = APIRouter(prefix="/api/vegetation-indices", tags=["vegetation-indices"], dependencies=[Depends(current_user)])
texture = APIRouter(prefix="/api/texture", tags=["texture"], dependencies=[Depends(current_user)])


def _kind(kind: str) -> str:
    k = kind.upper()
    if k not in ("SATELLITE", "UAV"):
        raise HTTPException(400, "kind must be satellite or uav")
    return k


@imagery.get("", dependencies=[Depends(current_user)])
def list_images(location_id: int | None = None, conn=Depends(get_conn)):
    q = """SELECT '{k}' AS kind, image_id, location_id, {farm} AS farm_id, {plat} AS platform, acquired_at, resolution_m, band_names,
           width_px, height_px, status, cloud_cover, file_path, is_synthetic, data_source, ST_AsGeoJSON(footprint)::json AS footprint,
           metadata->'preprocessing_log' AS preprocessing_log FROM {t} WHERE (CAST(:l AS int) IS NULL OR location_id = :l)"""
    a = rows(conn, q.format(k="SATELLITE", farm="NULL::int", plat="platform", t="satellite_imagery").replace("cloud_cover,", "cloud_cover_pct AS cloud_cover,"), l=location_id)
    b = rows(conn, q.format(k="UAV", farm="farm_id", plat="sensor_model", t="uav_imagery").replace("cloud_cover,", "0::float AS cloud_cover,"), l=location_id)
    return a + b


@imagery.get("/indices/definitions")
def definitions():
    return INDEX_DEFINITIONS


@imagery.post("/{kind}/{image_id}/process")
def process(kind: str, image_id: int, request: Request, user=Depends(require("process"))):
    k = _kind(kind)
    aid = start_job("IMAGE_PROCESSING", user, {"kind": k, "image_id": image_id}, lambda progress: svc.process_image(k, image_id, progress))
    audit(user, "imagery.process", f"{k}:{image_id}", "SUCCESS", {"analysis_id": aid}, request)
    return {"analysis_id": aid, "status": "RUNNING"}


@imagery.get("/{kind}/{image_id}/overlay.png", dependencies=[Depends(current_user)])
def overlay_png(kind: str, image_id: int, index: str = "NDVI", texture: str | None = None):
    if index not in INDEX_DEFINITIONS:
        raise HTTPException(400, f"unknown index {index}")
    png, _ = svc.index_overlay(_kind(kind), image_id, index, texture)
    return Response(png, media_type="image/png", headers={"Cache-Control": "max-age=600"})


@imagery.get("/{kind}/{image_id}/overlay", dependencies=[Depends(current_user)])
def overlay_meta(kind: str, image_id: int, index: str = "NDVI", texture: str | None = None):
    if index not in INDEX_DEFINITIONS:
        raise HTTPException(400, f"unknown index {index}")
    _, meta = svc.index_overlay(_kind(kind), image_id, index, texture)
    q = f"index={index}" + (f"&texture={texture}" if texture else "")
    return {**meta, "png_url": f"/api/imagery/{kind.lower()}/{image_id}/overlay.png?{q}", "index": index, "texture": texture}


@imagery.get("/{kind}/{image_id}/histograms", dependencies=[Depends(current_user)])
def histograms(kind: str, image_id: int, bins: int = Query(50, ge=5, le=200)):
    return svc.band_histograms(_kind(kind), image_id, bins)


@spectral.get("/plots")
def plot_spectra(location_id: int | None = None, source_type: str = "UAV", conn=Depends(get_conn)):
    return rows(conn, """SELECT DISTINCT ON (r.plot_id) r.plot_id, p.code AS plot_code, f.location_id, r.source_type, r.observed_on, r.green, r.red,
                         r.red_edge, r.nir, r.n_pixels, r.data_source, r.is_synthetic
                         FROM spectral_reflectance r JOIN agricultural_plots p USING (plot_id) JOIN farms f ON f.farm_id = p.farm_id
                         WHERE r.measurement_level='PLOT' AND r.source_type = :s AND (CAST(:l AS int) IS NULL OR f.location_id = :l)
                         ORDER BY r.plot_id, r.observed_on DESC""", s=source_type.upper(), l=location_id)


@spectral.get("/signatures")
def signatures(conn=Depends(get_conn)):
    """Mean spectral signature (Green 560, Red 665, RedEdge 705, NIR 842 nm) per location and source."""
    return rows(conn, """SELECT l.code AS location_code, r.source_type, count(*) n, avg(r.green) green, avg(r.red) red, avg(r.red_edge) red_edge,
                         avg(r.nir) nir, stddev(r.nir) nir_sd FROM spectral_reflectance r JOIN agricultural_plots p USING (plot_id)
                         JOIN farms f ON f.farm_id = p.farm_id JOIN locations l ON l.location_id = f.location_id
                         WHERE r.measurement_level='PLOT' GROUP BY l.code, r.source_type ORDER BY 1, 2""")


@vi.get("")
def list_vi(index_name: str = "NDVI", source_type: str | None = None, location_id: int | None = None, conn=Depends(get_conn)):
    return rows(conn, """SELECT DISTINCT ON (v.plot_id, v.source_type) v.plot_id, p.code AS plot_code, f.location_id, v.source_type, v.observed_on,
                         v.index_name, v.mean, v.std, v.min, v.max, v.median, v.p10, v.p90, v.n_pixels, v.is_synthetic
                         FROM vegetation_indices v JOIN agricultural_plots p USING (plot_id) JOIN farms f ON f.farm_id = p.farm_id
                         WHERE v.index_name = :i AND (CAST(:s AS text) IS NULL OR v.source_type = :s) AND (CAST(:l AS int) IS NULL OR f.location_id = :l)
                         ORDER BY v.plot_id, v.source_type, v.observed_on DESC""", i=index_name.upper(), s=source_type.upper() if source_type else None,
                l=location_id)


@vi.get("/geojson")
def vi_geojson(index_name: str = "NDVI", source_type: str = "SATELLITE", location_id: int | None = None, conn=Depends(get_conn)):
    return feature_collection(conn, """SELECT p.plot_id, p.code, v.index_name, v.mean, v.std, v.observed_on, p.boundary AS geom
                                       FROM agricultural_plots p JOIN farms f ON f.farm_id = p.farm_id
                                       JOIN LATERAL (SELECT * FROM vegetation_indices v WHERE v.plot_id = p.plot_id AND v.index_name = :i
                                                     AND v.source_type = :s ORDER BY observed_on DESC LIMIT 1) v ON TRUE
                                       WHERE (CAST(:l AS int) IS NULL OR f.location_id = :l)""",
                              i=index_name.upper(), s=source_type.upper(), l=location_id)


@vi.get("/summary")
def vi_summary(conn=Depends(get_conn)):
    return rows(conn, """SELECT l.code AS location_code, v.source_type, v.index_name, round(avg(v.mean)::numeric, 4) mean,
                         round(stddev(v.mean)::numeric, 4) sd_between_plots, count(*) n_plots
                         FROM vegetation_indices v JOIN agricultural_plots p USING (plot_id) JOIN farms f ON f.farm_id = p.farm_id
                         JOIN locations l ON l.location_id = f.location_id GROUP BY 1, 2, 3 ORDER BY 1, 2, 3""")


@texture.get("")
def list_texture(input_layer: str = "NDVI", source_type: str = "UAV", location_id: int | None = None, conn=Depends(get_conn)):
    return rows(conn, """SELECT t.plot_id, p.code AS plot_code, f.location_id, t.source_type, t.input_layer, t.gray_levels, t.contrast, t.dissimilarity,
                         t.homogeneity, t.energy, t.correlation, t.asm, t.entropy, t.glcm_mean, t.glcm_variance, t.cv_pct, t.n_pixels, t.is_synthetic
                         FROM spatial_texture_features t JOIN agricultural_plots p USING (plot_id) JOIN farms f ON f.farm_id = p.farm_id
                         WHERE t.input_layer = :i AND t.source_type = :s AND (CAST(:l AS int) IS NULL OR f.location_id = :l)
                         ORDER BY p.code""", i=input_layer.upper(), s=source_type.upper(), l=location_id)
