"""/api/yield"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request

from ...core.audit import audit
from ...core.db import feature_collection, get_conn, rows
from ...core.jobs import start_job
from ...core.security import current_user, require
from ...ml import yield_model

router = APIRouter(prefix="/api/yield", tags=["yield"])


@router.get("/predictions", dependencies=[Depends(current_user)])
def predictions(location_id: int | None = None, model_name: str = "ENSEMBLE", conn=Depends(get_conn)):
    return rows(conn, """SELECT DISTINCT ON (y.plot_id) y.pred_id, y.plot_id, p.code AS plot_code, f.code AS farm_code, f.location_id, y.season_label,
                         y.model_name, y.model_version, y.predicted_yield_t_ha, y.lower_t_ha, y.upper_t_ha, y.interval_level, y.predicted_production_t,
                         y.model_spread_t_ha, y.observed_yield_t_ha, y.validation_status, y.predicted_at, p.area_ha, y.is_synthetic
                         FROM yield_predictions y JOIN agricultural_plots p USING (plot_id) JOIN farms f ON f.farm_id = p.farm_id
                         WHERE y.model_name = :m AND (CAST(:l AS int) IS NULL OR f.location_id = :l)
                         ORDER BY y.plot_id, y.predicted_at DESC""", m=model_name.upper(), l=location_id)


@router.get("/predictions/geojson", dependencies=[Depends(current_user)])
def predictions_geojson(location_id: int | None = None, conn=Depends(get_conn)):
    return feature_collection(conn, """SELECT y.plot_id, p.code, y.season_label, y.predicted_yield_t_ha, y.lower_t_ha, y.upper_t_ha,
                                       y.predicted_production_t, y.validation_status, p.boundary AS geom
                                       FROM v_latest_yield_prediction y JOIN agricultural_plots p USING (plot_id) JOIN farms f ON f.farm_id = p.farm_id
                                       WHERE (CAST(:l AS int) IS NULL OR f.location_id = :l)""", l=location_id)


@router.get("/production", dependencies=[Depends(current_user)])
def production(conn=Depends(get_conn)):
    """Plot -> farm -> location aggregation of forecast production, with variability and uncertainty."""
    farms = rows(conn, """SELECT f.farm_id, f.code AS farm_code, l.code AS location_code, y.season_label, count(*) n_plots,
                          round(sum(p.area_ha)::numeric, 2) area_ha, round(avg(y.predicted_yield_t_ha)::numeric, 3) mean_yield_t_ha,
                          round(stddev(y.predicted_yield_t_ha)::numeric, 3) sd_yield_t_ha,
                          round(sum(y.predicted_production_t)::numeric, 2) production_t,
                          round(sum(y.lower_t_ha * p.area_ha)::numeric, 2) production_lower_t, round(sum(y.upper_t_ha * p.area_ha)::numeric, 2) production_upper_t
                          FROM v_latest_yield_prediction y JOIN agricultural_plots p USING (plot_id) JOIN farms f ON f.farm_id = p.farm_id
                          JOIN locations l ON l.location_id = f.location_id GROUP BY f.farm_id, f.code, l.code, y.season_label ORDER BY f.code""")
    locs = rows(conn, """SELECT l.location_id, l.code AS location_code, l.name, y.season_label, count(*) n_plots, round(sum(p.area_ha)::numeric, 2) area_ha,
                         round(avg(y.predicted_yield_t_ha)::numeric, 3) mean_yield_t_ha, round(stddev(y.predicted_yield_t_ha)::numeric, 3) sd_yield_t_ha,
                         round((100 * stddev(y.predicted_yield_t_ha) / avg(y.predicted_yield_t_ha))::numeric, 1) cv_pct,
                         round(sum(y.predicted_production_t)::numeric, 2) production_t,
                         round(sum(y.lower_t_ha * p.area_ha)::numeric, 2) production_lower_t, round(sum(y.upper_t_ha * p.area_ha)::numeric, 2) production_upper_t,
                         max(y.validation_status) validation_status
                         FROM v_latest_yield_prediction y JOIN agricultural_plots p USING (plot_id) JOIN farms f ON f.farm_id = p.farm_id
                         JOIN locations l ON l.location_id = f.location_id GROUP BY l.location_id, l.code, l.name, y.season_label ORDER BY l.location_id""")
    hist = rows(conn, "SELECT * FROM v_wheat_production ORDER BY location_code, season_label")
    return {"farms": farms, "locations": locs, "historical": hist}


@router.get("/models", dependencies=[Depends(current_user)])
def models(conn=Depends(get_conn)):
    return rows(conn, """SELECT model_id, model_name, model_version, trained_at, split_strategy, n_train, n_test, metrics, cv_metrics,
                         feature_importance, trained_on_synthetic FROM ml_models WHERE is_active ORDER BY model_name""")


@router.get("/training-data", dependencies=[Depends(current_user)])
def training_data(conn=Depends(get_conn)):
    df = yield_model.load_dataset(conn)
    lab = df[df.grain_yield_t_ha.notna()]
    return {"n_labelled": int(len(lab)), "n_unlabelled": int(df.grain_yield_t_ha.isna().sum()),
            "seasons": sorted(lab.season_label.unique().tolist()), "feature_groups": yield_model.FEATURE_GROUPS,
            "is_synthetic": bool(lab.is_synthetic.all()) if len(lab) else None,
            "sample": lab.head(10).to_dict(orient="records")}


@router.post("/train")
def train(request: Request, user=Depends(require("train_models"))):
    aid = start_job("YIELD_MODEL_TRAINING", user, {}, lambda progress: yield_model.train_all(progress))
    audit(user, "yield.train", None, "SUCCESS", {"analysis_id": aid}, request)
    return {"analysis_id": aid, "status": "RUNNING"}


@router.post("/forecast")
def forecast(request: Request, user=Depends(require("process"))):
    try:
        res = yield_model.predict_current()
    except RuntimeError as e:
        raise HTTPException(409, str(e)) from e
    audit(user, "yield.forecast", None, "SUCCESS", res, request)
    return res


@router.get("/pixel-estimate/{kind}/{image_id}", dependencies=[Depends(current_user)])
def pixel_estimate(kind: str, image_id: int, plot_id: int, conn=Depends(get_conn)):
    """Pixel-level yield estimate: distributes the plot forecast over pixels in proportion to relative NDRE."""
    import numpy as np
    from ...remote_sensing.indices import compute_index
    from ...remote_sensing.preprocessing import plot_window, prepare_raster
    from ...services.imagery_service import image_record
    from ...core.config import settings
    rec = image_record(conn, kind.upper(), image_id)
    pred = rows(conn, "SELECT predicted_yield_t_ha FROM v_latest_yield_prediction WHERE plot_id=:p", p=plot_id)
    geom = rows(conn, "SELECT ST_AsGeoJSON(boundary)::json g FROM agricultural_plots WHERE plot_id=:p", p=plot_id)
    if not pred or not geom:
        raise HTTPException(404, "no forecast for plot")
    pr = prepare_raster(settings.resolve_data_path(rec["file_path"]))
    win = plot_window(pr, geom[0]["g"])
    if win is None:
        raise HTTPException(400, "plot not inside image")
    rs, cs, inside = win
    b = {k: v[rs, cs] for k, v in pr.bands.items()}
    ndre = compute_index("NDRE", red_edge=b["red_edge"], nir=b["nir"])
    ndre = np.where(inside, ndre, np.nan)
    rel = ndre / np.nanmean(ndre)
    yld = np.clip(pred[0]["predicted_yield_t_ha"] * rel, 0, None)
    v = yld[np.isfinite(yld)]
    hist, edges = np.histogram(v, bins=30)
    return {"plot_id": plot_id, "method": "plot forecast x (pixel NDRE / plot mean NDRE)", "n_pixels": int(v.size),
            "mean": float(v.mean()), "sd": float(v.std()), "p10": float(np.percentile(v, 10)), "p90": float(np.percentile(v, 90)),
            "histogram": {"counts": hist.tolist(), "edges": edges.round(3).tolist()}, "is_synthetic": rec["is_synthetic"]}
