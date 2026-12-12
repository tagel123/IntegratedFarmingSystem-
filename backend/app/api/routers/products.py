"""/api/information-products (maps, reports, exports, alerts)"""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel

from ...core.audit import audit
from ...core.config import settings
from ...core.db import engine, get_conn, one, rows
from ...core.security import current_user, require
from ...products import generator as gen
from ...products.reports import REPORTS

router = APIRouter(prefix="/api/information-products", tags=["information-products"])
MEDIA = {"PDF": "application/pdf", "CSV": "text/csv", "XLSX": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
         "GEOJSON": "application/geo+json", "GEOTIFF": "image/tiff", "PNG": "image/png"}


@router.get("/catalog", dependencies=[Depends(current_user)])
def catalog():
    return {"maps": {k: v["title"] for k, v in gen.MAP_LAYERS.items()}, "reports": {k: v[0] for k, v in REPORTS.items()},
            "datasets": ["plots", "soil", "sensor_observations", "irrigation_recommendations", "yield_predictions", "vegetation_indices",
                         "yield_observations"],
            "dataset_formats": ["CSV", "XLSX", "GEOJSON"], "rasters": ["index_geotiff", "soil_moisture_idw"]}


@router.get("", dependencies=[Depends(current_user)])
def list_products(limit: int = Query(100, le=1000), conn=Depends(get_conn)):
    return rows(conn, """SELECT p.product_id, p.product_type, p.category, p.title, p.file_format, p.file_size_bytes, p.location_id, p.generated_at,
                         p.data_sources, p.methodology, p.limitations, p.is_synthetic, u.username AS generated_by
                         FROM agricultural_information_products p LEFT JOIN system_users u ON u.user_id = p.generated_by
                         ORDER BY p.generated_at DESC LIMIT :n""", n=limit)


@router.get("/map-preview.png", dependencies=[Depends(current_user)])
def map_preview(layer: str = "plot_map", location_id: int | None = None):
    if layer not in gen.MAP_LAYERS:
        raise HTTPException(400, f"unknown layer; choose from {sorted(gen.MAP_LAYERS)}")
    png, _ = gen.render_map_png(layer, location_id)
    return Response(png, media_type="image/png")


class MapBody(BaseModel):
    layer: str
    location_id: int | None = None


class ReportBody(BaseModel):
    report_type: str
    location_id: int | None = None


class ExportBody(BaseModel):
    dataset: str
    format: str = "CSV"
    location_id: int | None = None


class RasterBody(BaseModel):
    product: str  # index_geotiff | soil_moisture_idw
    kind: str | None = "UAV"
    image_id: int | None = None
    index: str = "NDVI"
    location_id: int | None = None


def _wrap(fn, *a, **k):
    try:
        return fn(*a, **k)
    except (KeyError, ValueError) as e:
        raise HTTPException(400, str(e)) from e


@router.post("/maps")
def make_map(body: MapBody, request: Request, user=Depends(require("generate_products"))):
    if body.layer not in gen.MAP_LAYERS:
        raise HTTPException(400, f"unknown layer; choose from {sorted(gen.MAP_LAYERS)}")
    res = _wrap(gen.generate_map, body.layer, body.location_id, user["user_id"])
    audit(user, "products.map", res["product_id"], "SUCCESS", body.model_dump(), request)
    return res


@router.post("/reports")
def make_report(body: ReportBody, request: Request, user=Depends(require("generate_products"))):
    res = _wrap(gen.generate_report, body.report_type, body.location_id, user["user_id"])
    audit(user, "products.report", res["product_id"], "SUCCESS", body.model_dump(), request)
    return res


@router.post("/exports")
def make_export(body: ExportBody, request: Request, user=Depends(require("generate_products"))):
    res = _wrap(gen.export_dataset, body.dataset, body.format, body.location_id, user["user_id"])
    audit(user, "products.export", res["product_id"], "SUCCESS", body.model_dump(), request)
    return res


@router.post("/rasters")
def make_raster(body: RasterBody, request: Request, user=Depends(require("generate_products"))):
    if body.product == "index_geotiff":
        if body.image_id is None:
            raise HTTPException(400, "image_id required")
        res = _wrap(gen.export_index_geotiff, body.kind or "UAV", body.image_id, body.index.upper(), user["user_id"])
    elif body.product == "soil_moisture_idw":
        if body.location_id is None:
            raise HTTPException(400, "location_id required")
        res = _wrap(gen.soil_moisture_idw_geotiff, body.location_id, user["user_id"])
    else:
        raise HTTPException(400, "product must be index_geotiff or soil_moisture_idw")
    audit(user, "products.raster", res["product_id"], "SUCCESS", body.model_dump(), request)
    return res


@router.get("/alerts/list", dependencies=[Depends(current_user)])
def alerts(open_only: bool = True, location_id: int | None = None, limit: int = Query(200, le=2000), conn=Depends(get_conn)):
    return rows(conn, """SELECT a.alert_id, a.alert_type, a.severity, a.location_id, a.farm_id, a.plot_id, p.code AS plot_code, a.message, a.details,
                         a.is_synthetic, a.created_at, a.acknowledged_at FROM alerts a LEFT JOIN agricultural_plots p USING (plot_id)
                         WHERE (NOT :o OR a.acknowledged_at IS NULL) AND (CAST(:l AS int) IS NULL OR a.location_id = :l)
                         ORDER BY CASE a.severity WHEN 'CRITICAL' THEN 0 WHEN 'WARNING' THEN 1 ELSE 2 END, a.created_at DESC LIMIT :n""",
                o=open_only, l=location_id, n=limit)


@router.post("/alerts/{alert_id}/acknowledge")
def acknowledge(alert_id: int, request: Request, user=Depends(current_user)):
    from sqlalchemy import text
    with engine.begin() as conn:
        n = conn.execute(text("UPDATE alerts SET acknowledged_at=now(), acknowledged_by=:u WHERE alert_id=:a AND acknowledged_at IS NULL"),
                         {"u": user["user_id"], "a": alert_id}).rowcount
    if not n:
        raise HTTPException(404, "alert not found or already acknowledged")
    audit(user, "alerts.acknowledge", str(alert_id), "SUCCESS", None, request)
    return {"alert_id": alert_id, "acknowledged": True}


@router.get("/{product_id}", dependencies=[Depends(current_user)])
def get_product(product_id: str, conn=Depends(get_conn)):
    p = one(conn, "SELECT * FROM agricultural_information_products WHERE product_id = CAST(:i AS uuid)", i=product_id)
    if not p:
        raise HTTPException(404, "product not found")
    p.pop("file_path", None)
    return p


@router.get("/{product_id}/download", dependencies=[Depends(current_user)])
def download(product_id: str, conn=Depends(get_conn)):
    p = one(conn, "SELECT file_path, file_format, title FROM agricultural_information_products WHERE product_id = CAST(:i AS uuid)", i=product_id)
    if not p:
        raise HTTPException(404, "product not found")
    path = Path(p["file_path"]).resolve()
    if not str(path).startswith(str(settings.runtime_dir.resolve())) or not path.exists():
        raise HTTPException(404, "file not available")
    return FileResponse(path, media_type=MEDIA[p["file_format"]], filename=path.name)
