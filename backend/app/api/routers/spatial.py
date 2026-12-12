"""/api/locations, /api/farms, /api/plots, /api/soil, /api/analytics"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query

from ...core.db import feature_collection, get_conn, one, rows
from ...core.security import current_user

locations = APIRouter(prefix="/api/locations", tags=["locations"], dependencies=[Depends(current_user)])
farms = APIRouter(prefix="/api/farms", tags=["farms"], dependencies=[Depends(current_user)])
plots = APIRouter(prefix="/api/plots", tags=["plots"], dependencies=[Depends(current_user)])
soil = APIRouter(prefix="/api/soil", tags=["soil"], dependencies=[Depends(current_user)])
analytics = APIRouter(prefix="/api/analytics", tags=["analytics"], dependencies=[Depends(current_user)])


@locations.get("")
def list_locations(conn=Depends(get_conn)):
    return rows(conn, """SELECT s.*, l.region, l.zone, l.description, l.agro_ecological_zone, l.dominant_soil, l.mean_annual_rainfall_mm,
                         l.area_ha AS boundary_area_ha FROM v_location_summary s JOIN locations l USING (location_id) ORDER BY location_id""")


@locations.get("/geojson")
def locations_geojson(conn=Depends(get_conn)):
    return feature_collection(conn, "SELECT location_id, code, name, elevation_m, is_synthetic, boundary AS geom FROM locations")


@locations.get("/{location_id}")
def get_location(location_id: int, conn=Depends(get_conn)):
    loc = one(conn, "SELECT * FROM v_location_summary WHERE location_id = :l", l=location_id)
    if not loc:
        raise HTTPException(404, "location not found")
    loc["farms"] = rows(conn, "SELECT farm_id, code, name, management_type, irrigation_system, area_ha FROM farms WHERE location_id=:l ORDER BY code", l=location_id)
    return loc


@farms.get("")
def list_farms(location_id: int | None = None, conn=Depends(get_conn)):
    return rows(conn, """SELECT f.farm_id, f.location_id, l.code AS location_code, f.code, f.name, f.management_type, f.irrigation_system,
                         f.area_ha, (SELECT count(*) FROM agricultural_plots p WHERE p.farm_id = f.farm_id) n_plots,
                         cs.operating_mode, cs.emergency_stop, f.is_synthetic
                         FROM farms f JOIN locations l USING (location_id) LEFT JOIN irrigation_control_state cs ON cs.farm_id = f.farm_id
                         WHERE (CAST(:l AS int) IS NULL OR f.location_id = :l) ORDER BY f.code""", l=location_id)


@farms.get("/geojson")
def farms_geojson(location_id: int | None = None, conn=Depends(get_conn)):
    return feature_collection(conn, """SELECT f.farm_id, f.code, f.name, f.location_id, f.irrigation_system, f.management_type, f.area_ha,
                                       f.is_synthetic, f.boundary AS geom FROM farms f WHERE (CAST(:l AS int) IS NULL OR f.location_id = :l)""",
                              l=location_id)


@farms.get("/{farm_id}")
def get_farm(farm_id: int, conn=Depends(get_conn)):
    f = one(conn, "SELECT f.*, ST_AsGeoJSON(boundary)::json AS boundary, ST_AsGeoJSON(centroid)::json AS centroid FROM farms f WHERE farm_id=:f", f=farm_id)
    if not f:
        raise HTTPException(404, "farm not found")
    f["plots"] = rows(conn, "SELECT plot_id, code, area_ha FROM agricultural_plots WHERE farm_id=:f ORDER BY plot_number", f=farm_id)
    f["control_state"] = one(conn, "SELECT * FROM irrigation_control_state WHERE farm_id=:f", f=farm_id)
    return f


PLOT_LAYER = """
SELECT p.plot_id, p.code, p.farm_id, f.code AS farm_code, f.location_id, l.code AS location_code, p.area_ha, p.elevation_m, p.slope_pct,
       c.variety, c.sowing_date, r.status AS irrigation_status, r.soil_moisture_vwc_pct, r.threshold_vwc_pct, r.gross_irrigation_mm,
       r.growth_stage, sm.vwc_pct AS latest_vwc_pct, sm.observed_at AS latest_vwc_at, sm.quality_flag AS latest_vwc_flag,
       nd.mean AS ndvi, ndre.mean AS ndre, y.predicted_yield_t_ha, y.lower_t_ha, y.upper_t_ha, y.predicted_production_t,
       soil.ph, soil.organic_matter_pct, soil.clay_pct, p.is_synthetic, p.boundary AS geom
FROM agricultural_plots p JOIN farms f ON f.farm_id = p.farm_id JOIN locations l ON l.location_id = f.location_id
LEFT JOIN v_current_crop c ON c.plot_id = p.plot_id
LEFT JOIN v_latest_recommendation r ON r.plot_id = p.plot_id
LEFT JOIN LATERAL (SELECT vwc_pct, observed_at, quality_flag FROM soil_moisture_observations o WHERE o.plot_id = p.plot_id
                   ORDER BY observed_at DESC LIMIT 1) sm ON TRUE
LEFT JOIN LATERAL (SELECT mean FROM vegetation_indices v WHERE v.plot_id = p.plot_id AND v.index_name='NDVI' AND v.source_type='SATELLITE'
                   ORDER BY observed_on DESC LIMIT 1) nd ON TRUE
LEFT JOIN LATERAL (SELECT mean FROM vegetation_indices v WHERE v.plot_id = p.plot_id AND v.index_name='NDRE' AND v.source_type='UAV'
                   ORDER BY observed_on DESC LIMIT 1) ndre ON TRUE
LEFT JOIN v_latest_yield_prediction y ON y.plot_id = p.plot_id
LEFT JOIN LATERAL (SELECT avg(ph) ph, avg(organic_matter_pct) organic_matter_pct, avg(clay_pct) clay_pct FROM soil_properties s
                   WHERE s.plot_id = p.plot_id AND s.depth_top_cm < 30) soil ON TRUE
WHERE (CAST(:l AS int) IS NULL OR f.location_id = :l) AND (CAST(:f AS int) IS NULL OR p.farm_id = :f)
"""


@plots.get("")
def list_plots(location_id: int | None = None, farm_id: int | None = None, conn=Depends(get_conn)):
    return rows(conn, f"SELECT q.* FROM ({PLOT_LAYER}) q ORDER BY code".replace("p.boundary AS geom", "NULL AS geom"), l=location_id, f=farm_id)


@plots.get("/geojson")
def plots_geojson(location_id: int | None = None, farm_id: int | None = None, conn=Depends(get_conn)):
    return feature_collection(conn, PLOT_LAYER, l=location_id, f=farm_id)


@plots.get("/{plot_id}")
def plot_detail(plot_id: int, conn=Depends(get_conn)):
    p = one(conn, f"SELECT q.*, ST_AsGeoJSON(q.geom)::json AS geometry FROM ({PLOT_LAYER}) q WHERE plot_id = :p", p=plot_id, l=None, f=None)
    if not p:
        raise HTTPException(404, "plot not found")
    p.pop("geom", None)
    p["crop"] = one(conn, "SELECT * FROM v_current_crop WHERE plot_id=:p", p=plot_id)
    p["soil_samples"] = rows(conn, "SELECT soil_id, sample_code, depth_top_cm, depth_bottom_cm, ph, ec_ds_m, organic_matter_pct, total_n_pct, "
                                   "available_p_ppm, sand_pct, silt_pct, clay_pct, texture_class, field_capacity_vwc, wilting_point_vwc, "
                                   "available_water_capacity_mm_m, data_source, is_synthetic FROM soil_properties WHERE plot_id=:p ORDER BY depth_top_cm", p=plot_id)
    p["recommendation"] = one(conn, "SELECT * FROM v_latest_recommendation WHERE plot_id=:p", p=plot_id)
    p["growth"] = rows(conn, "SELECT observed_on, das, growth_stage, zadoks_code, plant_height_cm, lai, canopy_cover_pct, disease_score, "
                             "water_stress_index FROM crop_growth_observations WHERE plot_id=:p ORDER BY observed_on", p=plot_id)
    p["yield_history"] = rows(conn, "SELECT season_label, grain_yield_t_ha, total_production_t, data_source FROM yield_observations "
                                    "WHERE plot_id=:p ORDER BY season_label", p=plot_id)
    p["irrigation_events"] = rows(conn, "SELECT event_id, started_at, ended_at, applied_depth_mm, trigger_type, operating_mode, actuation, status "
                                        "FROM irrigation_events WHERE plot_id=:p ORDER BY started_at DESC LIMIT 20", p=plot_id)
    p["vegetation_indices"] = rows(conn, "SELECT source_type, observed_on, index_name, mean, std FROM vegetation_indices WHERE plot_id=:p "
                                         "ORDER BY source_type, index_name", p=plot_id)
    p["texture"] = rows(conn, "SELECT source_type, input_layer, contrast, dissimilarity, homogeneity, energy, correlation, asm, entropy "
                              "FROM spatial_texture_features WHERE plot_id=:p", p=plot_id)
    return p


@soil.get("/samples")
def soil_samples(location_id: int | None = None, plot_id: int | None = None, conn=Depends(get_conn)):
    return rows(conn, """SELECT s.soil_id, s.sample_code, s.plot_id, p.code AS plot_code, s.depth_top_cm, s.depth_bottom_cm, s.ph, s.ec_ds_m,
                         s.organic_matter_pct, s.total_n_pct, s.available_p_ppm, s.exchangeable_k_cmol_kg, s.cec_cmol_kg, s.sand_pct, s.silt_pct,
                         s.clay_pct, s.texture_class, s.bulk_density_g_cm3, s.field_capacity_vwc, s.wilting_point_vwc, s.saturation_vwc,
                         s.available_water_capacity_mm_m, s.soil_depth_cm, s.data_source, s.is_synthetic,
                         ST_Y(s.sampling_point) lat, ST_X(s.sampling_point) lon
                         FROM soil_properties s LEFT JOIN agricultural_plots p USING (plot_id) LEFT JOIN farms f ON f.farm_id = p.farm_id
                         WHERE (CAST(:l AS int) IS NULL OR f.location_id = :l) AND (CAST(:p AS int) IS NULL OR s.plot_id = :p)
                         ORDER BY s.sample_code""", l=location_id, p=plot_id)


@soil.get("/samples/geojson")
def soil_geojson(location_id: int | None = None, conn=Depends(get_conn)):
    return feature_collection(conn, """SELECT s.soil_id, s.sample_code, s.depth_top_cm, s.depth_bottom_cm, s.ph, s.organic_matter_pct, s.clay_pct,
                                       s.texture_class, s.field_capacity_vwc, s.wilting_point_vwc, s.is_synthetic, s.sampling_point AS geom
                                       FROM soil_properties s JOIN agricultural_plots p USING (plot_id) JOIN farms f ON f.farm_id = p.farm_id
                                       WHERE s.sampling_point IS NOT NULL AND (CAST(:l AS int) IS NULL OR f.location_id = :l)""", l=location_id)


@soil.get("/variability")
def soil_variability(conn=Depends(get_conn)):
    return rows(conn, "SELECT * FROM v_soil_variability ORDER BY location_code")


@analytics.get("/overview")
def overview(location_id: int | None = None, conn=Depends(get_conn)):
    flt = "WHERE (CAST(:l AS int) IS NULL OR f.location_id = :l)"
    base = one(conn, f"""SELECT count(DISTINCT p.plot_id) n_plots, count(DISTINCT f.farm_id) n_farms, round(sum(p.area_ha)::numeric, 2) plot_area_ha,
                         bool_or(p.is_synthetic) is_synthetic FROM agricultural_plots p JOIN farms f USING (farm_id) {flt}""", l=location_id)
    sensors = one(conn, f"""SELECT count(*) FILTER (WHERE s.status = 'ACTIVE') active, count(*) FILTER (WHERE s.status = 'WARNING') warning,
                            count(*) FILTER (WHERE s.status = 'OFFLINE') offline, count(*) total, max(s.last_seen) last_seen
                            FROM iot_sensor_stations s LEFT JOIN farms f ON f.farm_id = s.farm_id
                            WHERE (CAST(:l AS int) IS NULL OR s.location_id = :l)""", l=location_id)
    sm = one(conn, f"""SELECT round(avg(o.vwc_pct)::numeric, 2) avg_vwc, round(avg(h.relative_humidity_pct)::numeric, 1) avg_rh,
                       round(avg(t.air_temp_c)::numeric, 1) avg_temp, max(o.observed_at) as_of,
                       bool_or(o.data_source = 'SIMULATED') any_simulated, bool_or(o.data_source = 'IOT_LIVE') any_live
                       FROM v_latest_soil_moisture o JOIN iot_sensor_stations s USING (station_id) JOIN farms f ON f.farm_id = s.farm_id
                       LEFT JOIN LATERAL (SELECT relative_humidity_pct FROM humidity_observations h WHERE h.station_id = o.station_id
                                          ORDER BY observed_at DESC LIMIT 1) h ON TRUE
                       LEFT JOIN LATERAL (SELECT air_temp_c FROM temperature_observations t WHERE t.station_id = o.station_id
                                          ORDER BY observed_at DESC LIMIT 1) t ON TRUE
                       {flt} AND o.quality_flag IN ('VALID','INTERPOLATED')""", l=location_id)
    irr = rows(conn, f"""SELECT r.status, count(*) n FROM v_latest_recommendation r JOIN agricultural_plots p USING (plot_id)
                         JOIN farms f ON f.farm_id = p.farm_id {flt} GROUP BY r.status""", l=location_id)
    yld = one(conn, f"""SELECT y.season_label, round(avg(y.predicted_yield_t_ha)::numeric, 2) mean_yield_t_ha,
                        round(sum(y.predicted_production_t)::numeric, 1) total_production_t,
                        round(sum(y.lower_t_ha * p.area_ha)::numeric, 1) production_lower_t, round(sum(y.upper_t_ha * p.area_ha)::numeric, 1) production_upper_t,
                        max(y.validation_status) validation_status
                        FROM v_latest_yield_prediction y JOIN agricultural_plots p USING (plot_id) JOIN farms f ON f.farm_id = p.farm_id {flt}
                        GROUP BY y.season_label ORDER BY y.season_label DESC LIMIT 1""", l=location_id)
    alerts = rows(conn, f"""SELECT a.alert_type, a.severity, count(*) n FROM alerts a LEFT JOIN farms f ON f.farm_id = a.farm_id {flt}
                            AND a.acknowledged_at IS NULL GROUP BY 1, 2""", l=location_id)
    return {"plots": base, "sensors": sensors, "environment": sm, "irrigation_status": {r["status"]: r["n"] for r in irr},
            "yield_forecast": yld, "open_alerts": alerts}


@analytics.get("/location-stats")
def location_stats(conn=Depends(get_conn)):
    return {"locations": rows(conn, "SELECT * FROM v_location_summary ORDER BY location_id"),
            "crop_distribution": rows(conn, "SELECT * FROM v_crop_distribution ORDER BY location_code, variety"),
            "soil_variability": rows(conn, "SELECT * FROM v_soil_variability"),
            "infrastructure": rows(conn, "SELECT * FROM v_infrastructure_distribution ORDER BY location_code, infra_type"),
            "wheat_production": rows(conn, "SELECT * FROM v_wheat_production ORDER BY location_code, season_label")}


@analytics.get("/spatial-query")
def spatial_query(lat: float = Query(..., ge=-90, le=90), lon: float = Query(..., ge=-180, le=180), radius_m: float = Query(500, gt=0, le=20000),
                  conn=Depends(get_conn)):
    """Plots, stations and infrastructure within radius_m of a point (PostGIS ST_DWithin on geography)."""
    pt = "ST_SetSRID(ST_MakePoint(:lon, :lat), 4326)::geography"
    return {
        "plots": rows(conn, f"""SELECT plot_id, code, area_ha, round(ST_Distance(centroid::geography, {pt})::numeric, 1) distance_m
                               FROM agricultural_plots WHERE ST_DWithin(boundary::geography, {pt}, :r) ORDER BY distance_m""", lat=lat, lon=lon, r=radius_m),
        "stations": rows(conn, f"""SELECT station_code, station_type, status, round(ST_Distance(geom::geography, {pt})::numeric, 1) distance_m
                                  FROM iot_sensor_stations WHERE ST_DWithin(geom::geography, {pt}, :r) ORDER BY distance_m""", lat=lat, lon=lon, r=radius_m),
        "infrastructure": rows(conn, f"""SELECT code, infra_type, operational_status FROM irrigation_infrastructure
                                        WHERE ST_DWithin(geom::geography, {pt}, :r)""", lat=lat, lon=lon, r=radius_m),
    }


@analytics.get("/history")
def analysis_history(limit: int = Query(50, le=500), conn=Depends(get_conn)):
    return rows(conn, """SELECT a.analysis_id, a.analysis_type, a.status, a.progress_pct, a.message, a.started_at, a.finished_at, a.target,
                         u.username FROM analysis_history a LEFT JOIN system_users u USING (user_id) ORDER BY a.started_at DESC LIMIT :n""", n=limit)


@analytics.get("/history/{analysis_id}")
def analysis_detail(analysis_id: str, conn=Depends(get_conn)):
    a = one(conn, "SELECT * FROM analysis_history WHERE analysis_id = CAST(:a AS uuid)", a=analysis_id)
    if not a:
        raise HTTPException(404, "analysis not found")
    return a
