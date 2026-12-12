"""User data upload and analysis portal (Module Six).

Flow: upload (size/format validation, checksum) -> automatic inspection (metadata,
CRS, attributes, missing values, duplicates, quality report, preview) -> user
confirmation with study location / farm / plot / data type / date / analysis type ->
routing to the matching processing pipeline -> provenance + analysis history.
Nothing is inserted into analytical tables before the user confirms.
"""
from __future__ import annotations

import hashlib
import json
import logging
import shutil
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
from fastapi import UploadFile
from sqlalchemy import text

from ..core.config import settings
from ..core.db import engine, one, rows
from ..core.events import hub

log = logging.getLogger(__name__)

EXTENSIONS = {".csv": "CSV", ".xlsx": "EXCEL", ".xls": "EXCEL", ".geojson": "GEOJSON", ".json": "GEOJSON",
              ".zip": "SHAPEFILE_ZIP", ".gpkg": "GEOPACKAGE", ".tif": "GEOTIFF", ".tiff": "GEOTIFF"}
ALLOWED = {
    "SOIL": {"CSV", "EXCEL", "GEOJSON", "SHAPEFILE_ZIP", "GEOPACKAGE"},
    "IMAGERY_SATELLITE": {"GEOTIFF"}, "IMAGERY_UAV": {"GEOTIFF"},
    "SPECTRAL": {"CSV", "EXCEL"},
    "YIELD": {"CSV", "EXCEL", "GEOJSON"}, "CROP_OBSERVATION": {"CSV", "EXCEL"}, "IRRIGATION": {"CSV", "EXCEL"},
    "WEATHER": {"CSV", "EXCEL"}, "SENSOR": {"CSV", "EXCEL"},
    "FIELD_SURVEY": {"CSV", "EXCEL", "GEOJSON", "SHAPEFILE_ZIP", "GEOPACKAGE"},
}
ALIASES = {
    "ph": ["ph", "soil_ph", "ph_h2o"], "organic_matter_pct": ["organic_matter_pct", "om", "om_pct", "som", "organic_matter"],
    "ec_ds_m": ["ec", "ec_ds_m", "electrical_conductivity"], "sand_pct": ["sand", "sand_pct"], "silt_pct": ["silt", "silt_pct"],
    "clay_pct": ["clay", "clay_pct"], "total_n_pct": ["total_n", "total_n_pct", "n_pct"], "available_p_ppm": ["available_p", "av_p", "p_ppm", "available_p_ppm"],
    "field_capacity_vwc": ["fc", "field_capacity", "field_capacity_vwc"], "wilting_point_vwc": ["wp", "pwp", "wilting_point", "wilting_point_vwc"],
    "bulk_density_g_cm3": ["bd", "bulk_density", "bulk_density_g_cm3"], "depth_top_cm": ["depth_top", "depth_top_cm", "top_cm"],
    "depth_bottom_cm": ["depth_bottom", "depth_bottom_cm", "bottom_cm"], "soil_depth_cm": ["soil_depth", "soil_depth_cm"],
    "plot_code": ["plot_code", "plot", "plot_id_code", "plotcode"], "plot_id": ["plot_id"],
    "lat": ["lat", "latitude", "y"], "lon": ["lon", "lng", "long", "longitude", "x"],
    "date": ["date", "sample_date", "observed_on", "observation_date", "harvest_date"],
    "timestamp": ["timestamp", "observed_at", "datetime", "time", "timestamp_utc"],
    "green": ["green", "b3", "g", "refl_green"], "red": ["red", "b4", "r", "refl_red"],
    "red_edge": ["red_edge", "rededge", "re", "b5", "refl_red_edge"], "nir": ["nir", "b8", "refl_nir"],
    "grain_yield_t_ha": ["grain_yield_t_ha", "yield_t_ha", "yield", "grain_yield"], "season_label": ["season", "season_label"],
    "biomass_t_ha": ["biomass", "biomass_t_ha"], "station_code": ["station_code", "sensor_id", "station"],
    "soil_moisture": ["soil_moisture", "vwc", "vwc_pct", "soil_moisture_vwc_pct"], "relative_humidity": ["rh", "relative_humidity", "relative_humidity_pct", "humidity"],
    "temperature": ["temperature", "air_temp", "air_temp_c", "temp"], "rainfall": ["rain", "rainfall", "rainfall_mm", "precipitation"],
    "tmin_c": ["tmin", "tmin_c"], "tmax_c": ["tmax", "tmax_c"], "wind_speed_2m_ms": ["wind", "wind_speed", "u2", "wind_speed_2m_ms"],
    "solar_radiation_mj_m2": ["rs", "solar_radiation", "solar_radiation_mj_m2"], "et0_mm": ["et0", "eto", "et0_mm"],
    "growth_stage": ["growth_stage", "stage"], "lai": ["lai"], "canopy_cover_pct": ["canopy_cover", "canopy_cover_pct"],
    "disease_score": ["disease_score", "disease"], "plant_height_cm": ["plant_height", "plant_height_cm", "height_cm"],
    "started_at": ["started_at", "start", "start_time"], "ended_at": ["ended_at", "end", "end_time"],
    "applied_depth_mm": ["applied_depth_mm", "depth_mm", "irrigation_mm", "applied_mm"],
}
REQUIRED = {
    "SOIL": [["ph", "organic_matter_pct", "clay_pct", "sand_pct", "ec_ds_m"]],  # at least one soil property
    "SPECTRAL": [["red"], ["nir"]],
    "YIELD": [["grain_yield_t_ha"]],
    "WEATHER": [["date", "timestamp"]],
    "SENSOR": [["station_code"], ["timestamp"], ["soil_moisture", "relative_humidity", "temperature", "rainfall"]],
    "CROP_OBSERVATION": [["date"], ["growth_stage", "lai", "disease_score", "canopy_cover_pct"]],
    "IRRIGATION": [["started_at"], ["applied_depth_mm"]],
}


def normalise_columns(df: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    clean = {c: str(c).strip().lower().replace(" ", "_").replace("-", "_").replace("(", "").replace(")", "").replace("%", "pct")
             for c in df.columns}
    df = df.rename(columns=clean)
    mapping = {}
    for canon, alts in ALIASES.items():
        for a in alts:
            if a in df.columns and canon not in mapping.values():
                mapping[a] = canon
                break
    return df.rename(columns=mapping), mapping


def _progress(analysis_id: str, pct: float, msg: str, status: str = "RUNNING") -> None:
    with engine.begin() as conn:
        conn.execute(text("UPDATE analysis_history SET progress_pct=:p, message=:m, status=:s WHERE analysis_id=:a"),
                     {"p": pct, "m": msg, "s": status, "a": analysis_id})
    hub.publish("analysis", "progress", {"analysis_id": analysis_id, "progress_pct": round(pct, 1), "message": msg, "status": status})


async def save_upload(file: UploadFile, user: dict, data_type: str) -> dict:
    data_type = data_type.upper()
    if data_type not in ALLOWED:
        raise ValueError(f"data_type must be one of {sorted(ALLOWED)}")
    name = Path(file.filename or "upload").name
    ext = Path(name).suffix.lower()
    fmt = EXTENSIONS.get(ext)
    if fmt is None:
        raise ValueError(f"Unsupported file extension '{ext}'. Allowed: {sorted(EXTENSIONS)}")
    if fmt not in ALLOWED[data_type]:
        raise ValueError(f"{fmt} is not accepted for {data_type}; allowed: {sorted(ALLOWED[data_type])}")
    did = str(uuid.uuid4())
    dest_dir = settings.uploads_dir / did
    dest_dir.mkdir(parents=True)
    safe = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in name)[:120]
    dest = dest_dir / safe
    h = hashlib.sha256()
    size = 0
    limit = settings.max_upload_mb * 1024 * 1024
    with open(dest, "wb") as out:
        while chunk := await file.read(1024 * 1024):
            size += len(chunk)
            if size > limit:
                out.close()
                shutil.rmtree(dest_dir, ignore_errors=True)
                raise ValueError(f"File exceeds the {settings.max_upload_mb} MB limit")
            h.update(chunk)
            out.write(chunk)
    if size == 0:
        shutil.rmtree(dest_dir, ignore_errors=True)
        raise ValueError("Empty file")
    _check_magic(dest, fmt)
    with engine.begin() as conn:
        dup = one(conn, "SELECT dataset_id, original_filename FROM uploaded_datasets WHERE checksum_sha256=:h AND status <> 'REJECTED'", h=h.hexdigest())
        conn.execute(text("""INSERT INTO uploaded_datasets (dataset_id, user_id, original_filename, stored_path, file_size_bytes, file_format,
                             data_type, checksum_sha256, provenance) VALUES (:id, :u, :n, :p, :s, :f, :t, :h, CAST(:prov AS jsonb))"""),
                     {"id": did, "u": user["user_id"], "n": name, "p": str(dest), "s": size, "f": fmt, "t": data_type, "h": h.hexdigest(),
                      "prov": json.dumps({"uploaded_by": user["username"], "uploaded_at": datetime.now(timezone.utc).isoformat(),
                                          "original_filename": name, "sha256": h.hexdigest()})})
    report = inspect_dataset(did)
    if dup:
        report["quality_report"].setdefault("warnings", []).append(
            f"Identical file already uploaded as {dup['original_filename']} ({dup['dataset_id']})")
        with engine.begin() as conn:
            conn.execute(text("UPDATE uploaded_datasets SET quality_report=CAST(:q AS jsonb) WHERE dataset_id=:i"),
                         {"q": json.dumps(report["quality_report"], default=str), "i": did})
    return report


def _check_magic(path: Path, fmt: str) -> None:
    head = path.open("rb").read(8)
    ok = {
        "GEOTIFF": head[:4] in (b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+"),
        "SHAPEFILE_ZIP": head[:2] == b"PK", "EXCEL": head[:2] == b"PK" or head[:4] == b"\xd0\xcf\x11\xe0",
        "GEOPACKAGE": head[:6] == b"SQLite",
    }.get(fmt, True)
    if not ok:
        shutil.rmtree(path.parent, ignore_errors=True)
        raise ValueError(f"File content does not match the {fmt} format")


def _read_table(path: Path, fmt: str) -> pd.DataFrame:
    if fmt == "CSV":
        return pd.read_csv(path, comment="#")
    if fmt == "EXCEL":
        return pd.read_excel(path)
    raise ValueError(fmt)


def _read_vector(path: Path, fmt: str):
    import geopandas as gpd
    if fmt == "SHAPEFILE_ZIP":
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            if any(n.startswith("/") or ".." in n for n in names):
                raise ValueError("Unsafe paths inside ZIP archive")
            shp = [n for n in names if n.lower().endswith(".shp")]
            if not shp:
                raise ValueError("ZIP archive contains no .shp file")
            missing = [e for e in (".shx", ".dbf") if not any(n.lower() == shp[0].lower()[:-4] + e for n in names)]
            if missing:
                raise ValueError(f"Shapefile is missing components: {missing}")
        return gpd.read_file(f"zip://{path}!{shp[0]}")
    return gpd.read_file(path)


def _table_quality(df: pd.DataFrame, data_type: str) -> dict:
    df_n, mapping = normalise_columns(df)
    issues, warnings = [], []
    for group in REQUIRED.get(data_type, []):
        if not any(c in df_n.columns for c in group):
            issues.append(f"Missing required column (one of): {group}")
    missing = {c: int(v) for c, v in df_n.isna().sum().items() if v}
    dup_rows = int(df_n.duplicated().sum())
    key = [c for c in ("plot_code", "plot_id", "station_code", "sample_code", "date", "timestamp", "season_label") if c in df_n.columns]
    dup_keys = int(df_n.duplicated(subset=key).sum()) if key else None
    if dup_rows:
        warnings.append(f"{dup_rows} fully duplicated rows will be dropped")
    num = df_n.select_dtypes("number")
    ranges = {"ph": (3, 10.5), "organic_matter_pct": (0, 100), "clay_pct": (0, 100), "sand_pct": (0, 100), "red": (0, 1), "nir": (0, 1),
              "green": (0, 1), "red_edge": (0, 1), "grain_yield_t_ha": (0, 15), "soil_moisture": (0, 100), "relative_humidity": (0, 100)}
    out_of_range = {}
    for c, (lo, hi) in ranges.items():
        if c in num:
            bad = int(((num[c] < lo) | (num[c] > hi)).sum())
            if bad:
                out_of_range[c] = bad
    if out_of_range:
        warnings.append(f"Values outside plausible ranges: {out_of_range}")
    if data_type == "SPECTRAL" and "nir" in num and num["nir"].max() > 1.5:
        warnings.append("Reflectance appears scaled (max > 1.5); values will be divided by 10000")
    has_coords = "lat" in df_n.columns and "lon" in df_n.columns
    return {"n_rows": int(len(df_n)), "n_columns": int(df_n.shape[1]), "column_mapping": mapping,
            "columns": [{"name": c, "dtype": str(t), "missing": int(df_n[c].isna().sum()),
                         "unique": int(df_n[c].nunique())} for c, t in df_n.dtypes.items()],
            "missing_values": missing, "duplicate_rows": dup_rows, "duplicate_keys": dup_keys, "key_columns": key,
            "numeric_summary": json.loads(num.describe().round(4).to_json()) if not num.empty else {},
            "out_of_range": out_of_range, "has_coordinates": has_coords,
            "crs_assumed": "EPSG:4326 (lat/lon columns)" if has_coords else None,
            "issues": issues, "warnings": warnings}


def inspect_dataset(dataset_id: str) -> dict:
    with engine.connect() as conn:
        ds = one(conn, "SELECT * FROM uploaded_datasets WHERE dataset_id=:i", i=dataset_id)
    path, fmt, dtype = Path(ds["stored_path"]), ds["file_format"], ds["data_type"]
    meta, crs, preview = {}, None, {}
    try:
        if fmt in ("CSV", "EXCEL"):
            df = _read_table(path, fmt)
            q = _table_quality(df, dtype)
            preview = {"columns": [str(c) for c in df.columns], "rows": json.loads(df.head(20).to_json(orient="records", date_format="iso"))}
            crs = q["crs_assumed"]
        elif fmt in ("GEOJSON", "SHAPEFILE_ZIP", "GEOPACKAGE"):
            gdf = _read_vector(path, fmt)
            crs = gdf.crs.to_string() if gdf.crs else None
            q = _table_quality(pd.DataFrame(gdf.drop(columns="geometry")), dtype)
            if dtype == "SOIL" or dtype == "YIELD":
                q["issues"] = [i for i in q["issues"] if "plot" not in i]
            invalid = int((~gdf.geometry.is_valid).sum())
            q.update({"geometry_types": gdf.geom_type.value_counts().to_dict(), "invalid_geometries": invalid,
                      "empty_geometries": int(gdf.geometry.is_empty.sum()), "crs_detected": crs})
            if crs is None:
                q["warnings"].append("No CRS defined; EPSG:4326 will be assumed")
            if invalid:
                q["warnings"].append(f"{invalid} invalid geometries will be repaired with make_valid")
            g4326 = gdf.set_crs(4326) if gdf.crs is None else gdf.to_crs(4326)
            meta["bounds_wgs84"] = list(map(float, g4326.total_bounds))
            preview = {"columns": [str(c) for c in gdf.columns if c != "geometry"],
                       "rows": json.loads(pd.DataFrame(gdf.drop(columns="geometry")).head(20).to_json(orient="records", date_format="iso")),
                       "geojson": json.loads(g4326.head(200).to_json())}
        else:
            from ..remote_sensing.preprocessing import identify_bands, inspect_raster
            info = inspect_raster(path)
            crs = info["crs"]
            issues, warnings = [], []
            if not crs:
                issues.append("Raster has no CRS")
            if info["count"] < 3:
                issues.append(f"At least 3 bands (Green, Red, NIR) required; found {info['count']}")
            try:
                bands = identify_bands(info["descriptions"], info["count"])
            except ValueError as e:
                bands = None
                issues.append(str(e))
            if info["epsg"] and info["epsg"] != 32637:
                warnings.append(f"CRS {crs} will be reprojected to EPSG:32637 during preprocessing")
            q = {"raster": info, "band_mapping": bands, "issues": issues, "warnings": warnings,
                 "n_rows": info["height"], "n_columns": info["width"]}
            meta = {"bounds_wgs84": info["bounds_wgs84"], "resolution": info["resolution"], "bands": info["count"]}
            preview = {"band_stats": info["band_stats"], "bounds_wgs84": info["bounds_wgs84"]}
    except Exception as e:  # noqa: BLE001
        q = {"issues": [f"Could not read file: {e}"], "warnings": []}
    status = "INVALID" if q.get("issues") else "VALIDATED"
    with engine.begin() as conn:
        conn.execute(text("""UPDATE uploaded_datasets SET status=:s, crs_detected=:c, metadata=CAST(:m AS jsonb), quality_report=CAST(:q AS jsonb),
                             preview=CAST(:p AS jsonb) WHERE dataset_id=:i"""),
                     {"s": status, "c": crs, "m": json.dumps(meta, default=str), "q": json.dumps(q, default=str),
                      "p": json.dumps(preview, default=str), "i": dataset_id})
    return {"dataset_id": dataset_id, "status": status, "file_format": fmt, "data_type": dtype, "crs_detected": crs,
            "quality_report": q, "preview": preview, "metadata": meta}


def confirm_dataset(dataset_id: str, user: dict, *, location_id=None, farm_id=None, plot_id=None, data_type=None,
                    observation_date=None, analysis_type=None, authorize_training=False, is_synthetic=False) -> str:
    with engine.begin() as conn:
        ds = one(conn, "SELECT * FROM uploaded_datasets WHERE dataset_id=:i", i=dataset_id)
        if not ds:
            raise KeyError("dataset not found")
        if ds["status"] != "VALIDATED":
            raise ValueError(f"Dataset status is {ds['status']}; only VALIDATED datasets can be confirmed")
        if ds["user_id"] != user["user_id"] and user["role"] != "ADMINISTRATOR":
            raise PermissionError("Only the uploader or an administrator can confirm this dataset")
        if authorize_training and user["role"] not in ("ADMINISTRATOR", "RESEARCHER"):
            raise PermissionError("Only researchers or administrators can authorise model-training updates")
        conn.execute(text("""UPDATE uploaded_datasets SET status='CONFIRMED', location_id=:l, farm_id=:f, plot_id=:p,
                             data_type=coalesce(:t, data_type), observation_date=:d, analysis_type=:a, authorize_training=:tr,
                             is_synthetic=:syn, confirmed_at=now() WHERE dataset_id=:i"""),
                     {"l": location_id, "f": farm_id, "p": plot_id, "t": data_type, "d": observation_date, "a": analysis_type,
                      "tr": authorize_training, "syn": is_synthetic, "i": dataset_id})
        aid = conn.execute(text("""INSERT INTO analysis_history (user_id, analysis_type, target, parameters, status, message)
                                   VALUES (:u, :t, CAST(:tg AS jsonb), CAST(:pa AS jsonb), 'QUEUED', 'queued') RETURNING analysis_id"""),
                           {"u": user["user_id"], "t": f"UPLOAD_{(data_type or ds['data_type'])}",
                            "tg": json.dumps({"dataset_id": dataset_id, "location_id": location_id, "farm_id": farm_id, "plot_id": plot_id}),
                            "pa": json.dumps({"analysis_type": analysis_type, "authorize_training": authorize_training})}).scalar()
    return str(aid)


def process_dataset(dataset_id: str, analysis_id: str) -> dict:
    with engine.begin() as conn:
        ds = one(conn, "SELECT * FROM uploaded_datasets WHERE dataset_id=:i", i=dataset_id)
        conn.execute(text("UPDATE uploaded_datasets SET status='PROCESSING' WHERE dataset_id=:i"), {"i": dataset_id})
    _progress(analysis_id, 5, f"routing {ds['data_type']} dataset")
    try:
        handler = {
            "SOIL": _process_soil, "IMAGERY_SATELLITE": _process_imagery, "IMAGERY_UAV": _process_imagery,
            "SPECTRAL": _process_spectral, "YIELD": _process_yield, "WEATHER": _process_weather, "SENSOR": _process_sensor,
            "CROP_OBSERVATION": _process_crop_obs, "IRRIGATION": _process_irrigation, "FIELD_SURVEY": _process_survey,
        }[ds["data_type"]]
        summary = handler(ds, lambda p, m: _progress(analysis_id, p, m))
        with engine.begin() as conn:
            conn.execute(text("""UPDATE uploaded_datasets SET status='PROCESSED', processed_at=now(), result_summary=CAST(:r AS jsonb)
                                 WHERE dataset_id=:i"""), {"r": json.dumps(summary, default=str), "i": dataset_id})
            conn.execute(text("""UPDATE analysis_history SET status='COMPLETED', progress_pct=100, finished_at=now(), message='completed',
                                 result_summary=CAST(:r AS jsonb) WHERE analysis_id=:a"""), {"r": json.dumps(summary, default=str), "a": analysis_id})
        hub.publish("analysis", "completed", {"analysis_id": analysis_id, "dataset_id": dataset_id, "summary": summary})
        return summary
    except Exception as e:  # noqa: BLE001
        log.exception("processing failed for %s", dataset_id)
        with engine.begin() as conn:
            conn.execute(text("UPDATE uploaded_datasets SET status='FAILED', error_message=:e WHERE dataset_id=:i"), {"e": str(e), "i": dataset_id})
            conn.execute(text("UPDATE analysis_history SET status='FAILED', finished_at=now(), message=:e WHERE analysis_id=:a"),
                         {"e": str(e)[:500], "a": analysis_id})
        hub.publish("analysis", "failed", {"analysis_id": analysis_id, "dataset_id": dataset_id, "error": str(e)})
        return {"error": str(e)}


# ----------------------------------------------------------------------------- helpers
def _load_frame(ds: dict):
    path, fmt = Path(ds["stored_path"]), ds["file_format"]
    if fmt in ("CSV", "EXCEL"):
        df, _ = normalise_columns(_read_table(path, fmt))
        df = df.drop_duplicates()
        if "lat" in df.columns and "lon" in df.columns:
            import geopandas as gpd
            return gpd.GeoDataFrame(df, geometry=gpd.points_from_xy(df["lon"], df["lat"]), crs=4326)
        return df
    gdf = _read_vector(path, fmt)
    gdf = gdf.set_crs(4326) if gdf.crs is None else gdf.to_crs(4326)
    gdf["geometry"] = gdf.geometry.make_valid()
    attrs, _ = normalise_columns(pd.DataFrame(gdf.drop(columns="geometry")))
    attrs["geometry"] = gdf.geometry.values
    import geopandas as gpd
    return gpd.GeoDataFrame(attrs.drop_duplicates(subset=[c for c in attrs.columns if c != "geometry"]), geometry="geometry", crs=4326)


def _resolve_plots(conn, df, ds) -> list[int | None]:
    """plot_id from columns, spatial join with plot polygons, or the user-selected plot."""
    codes = {r["code"]: r["plot_id"] for r in rows(conn, "SELECT code, plot_id FROM agricultural_plots")}
    out = []
    for _, r in df.iterrows():
        pid = None
        if "plot_id" in df.columns and pd.notna(r.get("plot_id")):
            pid = int(r["plot_id"])
        elif "plot_code" in df.columns and r.get("plot_code") in codes:
            pid = codes[r["plot_code"]]
        elif "geometry" in df.columns and r.geometry is not None and not r.geometry.is_empty:
            hit = one(conn, "SELECT plot_id FROM agricultural_plots WHERE ST_Intersects(boundary, ST_PointOnSurface(ST_GeomFromText(:w, 4326))) LIMIT 1",
                      w=r.geometry.wkt)
            pid = hit["plot_id"] if hit else None
        out.append(pid or ds["plot_id"])
    return out


def _num(v):
    try:
        f = float(v)
        return None if np.isnan(f) else f
    except (TypeError, ValueError):
        return None


def _process_soil(ds, progress) -> dict:
    df = _load_frame(ds)
    src = "SYNTHETIC" if ds["is_synthetic"] else "LAB"
    cols = ["ph", "ec_ds_m", "organic_matter_pct", "total_n_pct", "available_p_ppm", "sand_pct", "silt_pct", "clay_pct",
            "bulk_density_g_cm3", "field_capacity_vwc", "wilting_point_vwc", "soil_depth_cm"]
    inserted, unmatched = 0, 0
    with engine.begin() as conn:
        pids = _resolve_plots(conn, df, ds)
        for (i, r), pid in zip(df.iterrows(), pids):
            if pid is None and "geometry" not in df.columns:
                unmatched += 1
                continue
            vals = {c: _num(r.get(c)) for c in cols}
            if vals["field_capacity_vwc"] and vals["field_capacity_vwc"] > 1:
                vals["field_capacity_vwc"] /= 100
            if vals["wilting_point_vwc"] and vals["wilting_point_vwc"] > 1:
                vals["wilting_point_vwc"] /= 100
            awc = 1000 * (vals["field_capacity_vwc"] - vals["wilting_point_vwc"]) if vals["field_capacity_vwc"] and vals["wilting_point_vwc"] else None
            geom = r.geometry.representative_point().wkt if "geometry" in df.columns and r.geometry is not None else None
            conn.execute(text(f"""INSERT INTO soil_properties (plot_id, sample_code, sampling_point, sample_date, depth_top_cm, depth_bottom_cm,
                                  {', '.join(cols)}, available_water_capacity_mm_m, lab_method, data_source, is_synthetic, uploaded_dataset_id)
                                  VALUES (:pid, :code, ST_GeomFromText(CAST(:g AS text), 4326), :d, :top, :bot,
                                  {', '.join(':' + c for c in cols)}, :awc, 'uploaded', :src, :syn, :ds)"""),
                         {"pid": pid, "code": f"UP-{str(ds['dataset_id'])[:8]}-{i}", "g": geom,
                          "d": r.get("date") if pd.notna(r.get("date", None)) else ds["observation_date"],
                          "top": _num(r.get("depth_top_cm")) or 0, "bot": _num(r.get("depth_bottom_cm")) or 30, **vals, "awc": awc,
                          "src": src, "syn": ds["is_synthetic"], "ds": ds["dataset_id"]})
            inserted += 1
    progress(70, f"{inserted} soil samples stored; running soil-property analysis")
    numeric = df[[c for c in cols if c in df.columns]].apply(pd.to_numeric, errors="coerce")
    summary = {"inserted": inserted, "unmatched": unmatched, "statistics": json.loads(numeric.describe().round(3).to_json())}
    if "geometry" in df.columns and len(df) >= 5 and "organic_matter_pct" in numeric:
        summary["interpolation"] = _idw_upload(df, numeric["organic_matter_pct"], ds)
    return summary


def _idw_upload(gdf, values, ds) -> dict:
    import rasterio
    from rasterio.transform import from_origin
    g = gdf.to_crs(32637)
    xy = np.array([[p.x, p.y] for p in g.geometry.representative_point()])
    v = values.values.astype(float)
    ok = np.isfinite(v)
    xy, v = xy[ok], v[ok]
    res = 10.0
    minx, miny = xy.min(0) - 50
    maxx, maxy = xy.max(0) + 50
    w, h = max(2, int((maxx - minx) / res)), max(2, int((maxy - miny) / res))
    gx, gy = np.meshgrid(minx + (np.arange(w) + 0.5) * res, maxy - (np.arange(h) + 0.5) * res)
    d = np.sqrt((gx[..., None] - xy[:, 0]) ** 2 + (gy[..., None] - xy[:, 1]) ** 2) + 1e-6
    grid = ((v / d ** 2).sum(-1) / (1 / d ** 2).sum(-1)).astype("float32")
    out = settings.products_dir / f"upload_{str(ds['dataset_id'])[:8]}_om_idw.tif"
    with rasterio.open(out, "w", driver="GTiff", height=h, width=w, count=1, dtype="float32", crs="EPSG:32637",
                       transform=from_origin(minx, maxy, res, res), compress="deflate") as dst:
        dst.write(grid, 1)
    return {"method": "IDW (power 2), 10 m, EPSG:32637", "variable": "organic_matter_pct", "file": str(out)}


def _process_imagery(ds, progress) -> dict:
    from ..remote_sensing.preprocessing import inspect_raster
    from ..services.imagery_service import process_image
    info = inspect_raster(ds["stored_path"])
    kind = "SATELLITE" if ds["data_type"] == "IMAGERY_SATELLITE" else "UAV"
    b = info["bounds_wgs84"]
    with engine.begin() as conn:
        loc = ds["location_id"] or (one(conn, """SELECT location_id FROM locations
                 ORDER BY ST_Distance(centroid, ST_MakeEnvelope(:a, :b, :c, :d, 4326)) LIMIT 1""", a=b[0], b=b[1], c=b[2], d=b[3]) or {}).get("location_id")
        common = {"l": loc, "t": str(ds["observation_date"] or datetime.now(timezone.utc).date()), "epsg": info["epsg"],
                  "res": float(info["resolution"][0]), "w": info["width"], "h": info["height"], "p": ds["stored_path"],
                  "a": b[0], "b": b[1], "c": b[2], "d": b[3], "ds": ds["dataset_id"], "syn": ds["is_synthetic"],
                  "src": "SYNTHETIC" if ds["is_synthetic"] else kind, "nd": info["nodata"]}
        if kind == "SATELLITE":
            iid = conn.execute(text("""INSERT INTO satellite_imagery (location_id, platform, acquired_at, crs_epsg, resolution_m, band_names,
                    scale_factor, nodata_value, width_px, height_px, file_path, footprint, uploaded_dataset_id, data_source, is_synthetic)
                    VALUES (:l, 'UPLOADED', :t, :epsg, :res, ARRAY['green','red','red_edge','nir'], 1, :nd, :w, :h, :p,
                    ST_MakeEnvelope(:a, :b, :c, :d, 4326), :ds, :src, :syn) RETURNING image_id"""), common).scalar()
        else:
            iid = conn.execute(text("""INSERT INTO uav_imagery (location_id, farm_id, acquired_at, crs_epsg, resolution_m, band_names,
                    scale_factor, nodata_value, width_px, height_px, file_path, footprint, uploaded_dataset_id, data_source, is_synthetic)
                    VALUES (:l, :f, :t, :epsg, :res, ARRAY['green','red','red_edge','nir'], 1, :nd, :w, :h, :p,
                    ST_MakeEnvelope(:a, :b, :c, :d, 4326), :ds, :src, :syn) RETURNING image_id"""), {**common, "f": ds["farm_id"]}).scalar()
    progress(15, f"registered {kind} image {iid}; preprocessing and feature extraction")
    res = process_image(kind, iid, progress=lambda p, m: progress(15 + 0.8 * p, m))
    return {"image_kind": kind, "image_id": iid, "plots_processed": res["plots"], "preprocessing_log": res["log"]}


def _process_spectral(ds, progress) -> dict:
    from ..remote_sensing.indices import compute_all, summarize
    df = _load_frame(ds)
    for c in ("green", "red", "red_edge", "nir"):
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce")
            if df[c].max() > 1.5:
                df[c] = df[c] / 10000.0
    obs = str(ds["observation_date"] or datetime.now(timezone.utc).date())
    src, syn = ("SYNTHETIC" if ds["is_synthetic"] else "UPLOAD"), ds["is_synthetic"]
    with engine.begin() as conn:
        pids = _resolve_plots(conn, df, ds)
        df["plot_id_resolved"] = pids
        level = "PIXEL" if len(df) > df["plot_id_resolved"].nunique() else "PLOT"
        for (_, r), pid in zip(df.iterrows(), pids):
            if pid is None:
                continue
            geom = r.geometry.wkt if "geometry" in df.columns else None
            conn.execute(text("""INSERT INTO spectral_reflectance (plot_id, source_type, observed_on, measurement_level, statistic, sample_point,
                                 green, red, red_edge, nir, n_pixels, data_source, is_synthetic, uploaded_dataset_id)
                                 VALUES (:p, 'UPLOAD', :d, :lvl, 'VALUE', ST_GeomFromText(CAST(:g AS text), 4326),
                                 :gr, :r, :re, :n, 1, :src, :syn, :ds)"""),
                         {"p": pid, "d": str(r.get("date") or obs)[:10], "lvl": level, "g": geom, "gr": _num(r.get("green")),
                          "r": _num(r.get("red")), "re": _num(r.get("red_edge")), "n": _num(r.get("nir")), "src": src, "syn": syn,
                          "ds": ds["dataset_id"]})
        progress(60, "computing vegetation indices per plot")
        n_vi = 0
        for pid, g in df[df.plot_id_resolved.notna()].groupby("plot_id_resolved"):
            bands = {k: g[k].values.astype("float32") if k in g else None for k in ("green", "red", "red_edge", "nir")}
            for name, arr in compute_all(bands).items():
                s = summarize(arr)
                conn.execute(text("""INSERT INTO vegetation_indices (plot_id, source_type, source_image_id, observed_on, index_name, mean, std,
                                     min, max, median, p10, p90, n_pixels, data_source, is_synthetic)
                                     VALUES (:p, 'UPLOAD', NULL, :d, :n, :mean, :std, :min, :max, :median, :p10, :p90, :n_pixels, :src, :syn)"""),
                             {"p": int(pid), "d": obs, "n": name, **s, "src": src, "syn": syn})
                n_vi += 1
    return {"rows": int(len(df)), "measurement_level": level, "plots": int(df.plot_id_resolved.nunique()), "indices_stored": n_vi}


def _process_yield(ds, progress) -> dict:
    df = _load_frame(ds)
    src, syn = ("SYNTHETIC" if ds["is_synthetic"] else "FIELD"), ds["is_synthetic"]
    inserted, training, validated = 0, 0, 0
    with engine.begin() as conn:
        pids = _resolve_plots(conn, df, ds)
        cur_season = (one(conn, "SELECT season_label FROM crop_information ORDER BY sowing_date DESC LIMIT 1") or {}).get("season_label")
        for (_, r), pid in zip(df.iterrows(), pids):
            y = _num(r.get("grain_yield_t_ha"))
            if pid is None or y is None:
                continue
            season = str(r.get("season_label") or cur_season)
            conn.execute(text("""INSERT INTO yield_observations (plot_id, season_label, harvest_date, grain_yield_t_ha, biomass_t_ha, harvested_area_ha,
                                 total_production_t, measurement_method, included_in_training, data_source, is_synthetic, uploaded_dataset_id)
                                 SELECT :p, :s, :d, :y, :b, area_ha, :y * area_ha, 'uploaded', :tr, :src, :syn, :ds FROM agricultural_plots WHERE plot_id=:p
                                 ON CONFLICT (plot_id, season_label) DO UPDATE SET grain_yield_t_ha = EXCLUDED.grain_yield_t_ha,
                                 total_production_t = EXCLUDED.total_production_t, data_source = EXCLUDED.data_source,
                                 is_synthetic = EXCLUDED.is_synthetic, uploaded_dataset_id = EXCLUDED.uploaded_dataset_id"""),
                         {"p": pid, "s": season, "d": str(r.get("date") or ds["observation_date"] or "")[:10] or None, "y": y,
                          "b": _num(r.get("biomass_t_ha")), "tr": bool(ds["authorize_training"]), "src": src, "syn": syn, "ds": ds["dataset_id"]})
            inserted += 1
            vs = "VALIDATED_AGAINST_HARVEST" if not syn else "SYNTHETIC_DEMONSTRATION"
            validated += conn.execute(text("""UPDATE yield_predictions SET observed_yield_t_ha=:y, validation_status=:vs
                                              WHERE plot_id=:p AND season_label=:s"""), {"y": y, "vs": vs, "p": pid, "s": season}).rowcount
            if ds["authorize_training"]:
                training += conn.execute(text("""UPDATE yield_training_dataset SET grain_yield_t_ha=:y, data_source=:src, is_synthetic=:syn,
                                                 uploaded_dataset_id=:ds WHERE plot_id=:p AND season_label=:s"""),
                                         {"y": y, "src": src, "syn": syn, "ds": ds["dataset_id"], "p": pid, "s": season}).rowcount
    note = ("Training dataset updated; retrain models via POST /api/yield/train." if ds["authorize_training"]
            else "Training dataset NOT updated (authorisation not given).")
    return {"inserted": inserted, "predictions_compared": validated, "training_rows_updated": training, "note": note}


def _process_weather(ds, progress) -> dict:
    from ..engines.et0 import penman_monteith_daily
    df = _load_frame(ds)
    with engine.begin() as conn:
        loc_id = ds["location_id"]
        if loc_id is None and "station_code" in df.columns and df["station_code"].notna().any():
            loc_id = conn.execute(text("SELECT location_id FROM iot_sensor_stations WHERE station_code = :c"),
                                  {"c": str(df["station_code"].dropna().iloc[0])}).scalar()
        loc = one(conn, "SELECT l.location_id, l.elevation_m, ST_Y(l.centroid) lat, s.station_id FROM locations l JOIN iot_sensor_stations s "
                        "ON s.location_id = l.location_id AND s.station_type='WEATHER_STATION' WHERE l.location_id = :l", l=loc_id)
        if not loc:
            raise ValueError("Select the study location for weather uploads (or include a known weather station_code column)")
        n = 0
        for _, r in df.iterrows():
            ts = pd.Timestamp(r.get("timestamp") if "timestamp" in df.columns and pd.notna(r.get("timestamp")) else r.get("date"))
            tmin, tmax = _num(r.get("tmin_c")), _num(r.get("tmax_c"))
            et0 = _num(r.get("et0_mm"))
            method = "provided"
            if et0 is None and None not in (tmin, tmax, _num(r.get("solar_radiation_mj_m2")), _num(r.get("wind_speed_2m_ms")),
                                            _num(r.get("relative_humidity"))):
                et0 = penman_monteith_daily(tmin_c=tmin, tmax_c=tmax, rs_mj_m2=_num(r["solar_radiation_mj_m2"]),
                                            u2_ms=_num(r["wind_speed_2m_ms"]), latitude_deg=loc["lat"], elevation_m=loc["elevation_m"],
                                            day_of_year=ts.dayofyear, rh_mean=_num(r["relative_humidity"])).et0_mm
                method = "FAO-56 Penman-Monteith (computed on upload)"
            conn.execute(text("""INSERT INTO weather_observations (station_id, location_id, observed_at, period, rainfall_mm, tmin_c, tmax_c,
                                 air_temp_c, relative_humidity_pct, wind_speed_2m_ms, solar_radiation_mj_m2, et0_mm, et0_method, data_source, is_synthetic)
                                 VALUES (:s, :l, :t, 'DAILY', :r, :tmin, :tmax, :ta, :rh, :u2, :rs, :et0, :m, :src, :syn)
                                 ON CONFLICT (station_id, observed_at, period) DO UPDATE SET rainfall_mm=EXCLUDED.rainfall_mm, et0_mm=EXCLUDED.et0_mm"""),
                         {"s": loc["station_id"], "l": loc["location_id"], "t": ts.tz_localize("UTC") if ts.tzinfo is None else ts,
                          "r": _num(r.get("rainfall")), "tmin": tmin, "tmax": tmax, "ta": _num(r.get("temperature")),
                          "rh": _num(r.get("relative_humidity")), "u2": _num(r.get("wind_speed_2m_ms")), "rs": _num(r.get("solar_radiation_mj_m2")),
                          "et0": et0, "m": method, "src": "SYNTHETIC" if ds["is_synthetic"] else "UPLOAD", "syn": ds["is_synthetic"]})
            n += 1
    return {"daily_records": n}


def _process_sensor(ds, progress) -> dict:
    from ..ingestion.service import ingest_payload
    df = _load_frame(ds)
    acc = rej = 0
    errors = []
    for _, r in df.iterrows():
        res = ingest_payload({"station_code": r.get("station_code"), "timestamp": r.get("timestamp"), "soil_moisture": r.get("soil_moisture"),
                              "relative_humidity": r.get("relative_humidity"), "temperature": r.get("temperature"),
                              "rainfall": r.get("rainfall"), "data_source": "SYNTHETIC" if ds["is_synthetic"] else "UPLOAD"})
        if res["accepted"]:
            acc += 1
        else:
            rej += 1
            if len(errors) < 10:
                errors.append(res["errors"])
    return {"accepted": acc, "rejected": rej, "sample_errors": errors}


def _process_crop_obs(ds, progress) -> dict:
    df = _load_frame(ds)
    n = 0
    with engine.begin() as conn:
        pids = _resolve_plots(conn, df, ds)
        for (_, r), pid in zip(df.iterrows(), pids):
            if pid is None:
                continue
            crop = one(conn, "SELECT crop_id, sowing_date FROM v_current_crop WHERE plot_id=:p", p=pid)
            if not crop:
                continue
            d = pd.Timestamp(r.get("date")).date()
            conn.execute(text("""INSERT INTO crop_growth_observations (crop_id, plot_id, observed_on, das, growth_stage, plant_height_cm, lai,
                                 canopy_cover_pct, disease_score, data_source, is_synthetic, uploaded_dataset_id)
                                 VALUES (:c, :p, :d, :das, :gs, :h, :lai, :cc, :ds_, :src, :syn, :ds)"""),
                         {"c": crop["crop_id"], "p": pid, "d": d, "das": (d - pd.Timestamp(crop["sowing_date"]).date()).days,
                          "gs": str(r.get("growth_stage") or "UNSPECIFIED"), "h": _num(r.get("plant_height_cm")), "lai": _num(r.get("lai")),
                          "cc": _num(r.get("canopy_cover_pct")), "ds_": int(_num(r.get("disease_score"))) if _num(r.get("disease_score")) is not None else None,
                          "src": "SYNTHETIC" if ds["is_synthetic"] else "FIELD", "syn": ds["is_synthetic"], "ds": ds["dataset_id"]})
            n += 1
    return {"inserted": n}


def _process_irrigation(ds, progress) -> dict:
    df = _load_frame(ds)
    n = 0
    with engine.begin() as conn:
        pids = _resolve_plots(conn, df, ds)
        for (_, r), pid in zip(df.iterrows(), pids):
            if pid is None:
                continue
            conn.execute(text("""INSERT INTO irrigation_events (plot_id, started_at, ended_at, applied_depth_mm, trigger_type, operating_mode,
                                 actuation, status, notes, data_source, is_synthetic)
                                 VALUES (:p, :s, :e, :d, 'MANUAL', 'MANUAL', 'PHYSICAL', 'COMPLETED', 'Externally recorded irrigation (uploaded record)',
                                 :src, :syn)"""),
                         {"p": pid, "s": pd.Timestamp(r["started_at"]).isoformat(),
                          "e": pd.Timestamp(r["ended_at"]).isoformat() if "ended_at" in df.columns and pd.notna(r.get("ended_at")) else None,
                          "d": _num(r.get("applied_depth_mm")), "src": "SYNTHETIC" if ds["is_synthetic"] else "FIELD", "syn": ds["is_synthetic"]})
            n += 1
    return {"inserted": n}


def _process_survey(ds, progress) -> dict:
    df = _load_frame(ds)
    return {"rows": int(len(df)), "note": "Field survey stored with quality report and provenance; no analytical table update."}
