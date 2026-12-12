"""/api/sensors, /api/weather"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Query, Request

from ...core.audit import audit
from ...core.db import feature_collection, get_conn, rows, scalar
from ...core.security import current_user, require
from ...ingestion.service import ingest_payload, mqtt_ingestor
from ...ingestion.validation import fill_short_gaps

sensors = APIRouter(prefix="/api/sensors", tags=["sensors"])
weather = APIRouter(prefix="/api/weather", tags=["weather"], dependencies=[Depends(current_user)])


@sensors.get("/stations", dependencies=[Depends(current_user)])
def stations(location_id: int | None = None, conn=Depends(get_conn)):
    return rows(conn, """SELECT s.station_id, s.station_code, s.station_type, s.status, s.location_id, s.farm_id, s.plot_id, s.device_model,
                         s.sensor_depth_cm, s.last_seen, s.mqtt_topic, s.data_source, s.is_synthetic, ST_Y(s.geom) lat, ST_X(s.geom) lon,
                         o.vwc_pct AS latest_vwc_pct, o.quality_flag AS latest_quality, o.data_source AS latest_source
                         FROM iot_sensor_stations s LEFT JOIN v_latest_soil_moisture o USING (station_id)
                         WHERE (CAST(:l AS int) IS NULL OR s.location_id = :l) ORDER BY s.station_code""", l=location_id)


@sensors.get("/stations/geojson", dependencies=[Depends(current_user)])
def stations_geojson(location_id: int | None = None, conn=Depends(get_conn)):
    return feature_collection(conn, """SELECT s.station_id, s.station_code, s.station_type, s.status, s.plot_id, s.last_seen, s.is_synthetic,
                                       o.vwc_pct, o.quality_flag, o.data_source, s.geom
                                       FROM iot_sensor_stations s LEFT JOIN v_latest_soil_moisture o USING (station_id)
                                       WHERE (CAST(:l AS int) IS NULL OR s.location_id = :l)""", l=location_id)


@sensors.get("/status", dependencies=[Depends(current_user)])
def sensor_status(conn=Depends(get_conn)):
    """Sensor-status monitoring: counts, stale nodes, recent quality flags, ingestion channel state."""
    latest = scalar(conn, "SELECT max(observed_at) FROM soil_moisture_observations")
    ref = latest or datetime.now(timezone.utc)
    stale = rows(conn, """SELECT station_code, status, last_seen FROM iot_sensor_stations
                          WHERE station_type = 'SOIL_NODE' AND (last_seen IS NULL OR last_seen < :t) ORDER BY station_code""",
                 t=ref - timedelta(hours=3))
    flags = rows(conn, """SELECT quality_flag, count(*) n FROM soil_moisture_observations WHERE observed_at > :t GROUP BY 1""",
                 t=ref - timedelta(hours=24))
    counts = rows(conn, "SELECT status, count(*) n FROM iot_sensor_stations GROUP BY status")
    return {"reference_time": ref, "stale_stations": stale, "quality_flags_24h": {r["quality_flag"]: r["n"] for r in flags},
            "status_counts": {r["status"]: r["n"] for r in counts}, "mqtt": mqtt_ingestor.status()}


@sensors.get("/timeseries", dependencies=[Depends(current_user)])
def timeseries(plot_id: int | None = None, station_code: str | None = None, hours: int = Query(168, ge=1, le=24 * 120),
               fill_gaps: bool = False, conn=Depends(get_conn)):
    """Soil moisture, humidity, temperature and rainfall series for one soil node."""
    st = rows(conn, """SELECT station_id, station_code, plot_id FROM iot_sensor_stations
                       WHERE (CAST(:p AS int) IS NOT NULL AND plot_id = :p AND station_type='SOIL_NODE') OR station_code = :c LIMIT 1""",
              p=plot_id, c=station_code)
    if not st:
        raise HTTPException(404, "station not found")
    sid = st[0]["station_id"]
    end = scalar(conn, "SELECT max(observed_at) FROM soil_moisture_observations WHERE station_id=:s", s=sid) or datetime.now(timezone.utc)
    start = end - timedelta(hours=hours)
    data = rows(conn, """SELECT o.observed_at, o.vwc_pct, o.soil_temp_c, o.quality_flag, o.data_source, h.relative_humidity_pct, t.air_temp_c,
                         w.rainfall_mm
                         FROM soil_moisture_observations o
                         LEFT JOIN humidity_observations h ON h.station_id = o.station_id AND h.observed_at = o.observed_at
                         LEFT JOIN temperature_observations t ON t.station_id = o.station_id AND t.observed_at = o.observed_at
                         LEFT JOIN weather_observations w ON w.station_id = o.station_id AND w.observed_at = o.observed_at AND w.period='HOURLY'
                         WHERE o.station_id = :s AND o.observed_at > :a ORDER BY o.observed_at""", s=sid, a=start)
    if fill_gaps and data:
        df = fill_short_gaps(pd.DataFrame(data))
        df["observed_at"] = df["observed_at"].astype(str)
        data = df.where(pd.notna(df), None).to_dict(orient="records")
    th = rows(conn, "SELECT threshold_vwc_pct, field_capacity_vwc_pct, wilting_point_vwc_pct, details->>'monitor_vwc_pct' monitor_vwc_pct "
                    "FROM v_latest_recommendation WHERE plot_id=:p", p=st[0]["plot_id"])
    return {"station": st[0], "thresholds": th[0] if th else None, "series": data,
            "sources": sorted({d["data_source"] for d in data if d.get("data_source")})}


@sensors.get("/latest", dependencies=[Depends(current_user)])
def latest(location_id: int | None = None, conn=Depends(get_conn)):
    return rows(conn, """SELECT o.*, s.location_id, p.code AS plot_code FROM v_latest_soil_moisture o
                         JOIN iot_sensor_stations s USING (station_id) LEFT JOIN agricultural_plots p ON p.plot_id = o.plot_id
                         WHERE (CAST(:l AS int) IS NULL OR s.location_id = :l) ORDER BY o.station_code""".replace("o.*", "o.station_id, o.station_code, o.plot_id, o.observed_at, o.vwc_pct, o.soil_temp_c, o.quality_flag, o.sensor_status, o.data_source"),
                l=location_id)


@sensors.post("/ingest")
def ingest(payload: dict | list[dict], request: Request, user=Depends(require("ingest_telemetry"))):
    """HTTP ingestion for gateways (same validation as MQTT). Accepts one payload or a list."""
    items = payload if isinstance(payload, list) else [payload]
    if len(items) > 5000:
        raise HTTPException(413, "max 5000 readings per request")
    res = [ingest_payload(p) for p in items]
    audit(user, "sensors.ingest", None, "SUCCESS", {"n": len(items), "accepted": sum(r["accepted"] for r in res)}, request)
    return {"received": len(items), "accepted": sum(r["accepted"] for r in res), "results": res[:100]}


@weather.get("/daily")
def daily(location_id: int, days: int = Query(30, ge=1, le=400), conn=Depends(get_conn)):
    return rows(conn, """SELECT observed_at, tmin_c, tmax_c, air_temp_c, relative_humidity_pct, rh_min_pct, rh_max_pct, wind_speed_2m_ms,
                         solar_radiation_mj_m2, rainfall_mm, et0_mm, et0_method, rain_forecast_24h_mm, data_source, is_synthetic
                         FROM weather_observations WHERE location_id=:l AND period='DAILY'
                         AND observed_at > (SELECT max(observed_at) FROM weather_observations WHERE location_id=:l AND period='DAILY') - make_interval(days => :d)
                         ORDER BY observed_at""", l=location_id, d=days)


@weather.get("/hourly")
def hourly(location_id: int, hours: int = Query(72, ge=1, le=24 * 60), conn=Depends(get_conn)):
    return rows(conn, """SELECT w.observed_at, w.air_temp_c, w.relative_humidity_pct, w.rainfall_mm, w.data_source FROM weather_observations w
                         JOIN iot_sensor_stations s USING (station_id)
                         WHERE w.location_id=:l AND w.period='HOURLY' AND s.station_type='WEATHER_STATION'
                         AND w.observed_at > (SELECT max(observed_at) FROM weather_observations WHERE location_id=:l AND period='HOURLY') - make_interval(hours => :h)
                         ORDER BY w.observed_at""", l=location_id, h=hours)


@weather.get("/summary")
def summary(conn=Depends(get_conn)):
    return rows(conn, """SELECT l.location_id, l.code, l.name, round(avg(w.tmax_c)::numeric,1) tmax, round(avg(w.tmin_c)::numeric,1) tmin,
                         round(avg(w.relative_humidity_pct)::numeric,1) rh, round(sum(w.rainfall_mm)::numeric,1) rain_mm,
                         round(sum(w.et0_mm)::numeric,1) et0_mm, round(avg(w.et0_mm)::numeric,2) et0_mean, round(avg(w.wind_speed_2m_ms)::numeric,2) wind,
                         round(avg(w.solar_radiation_mj_m2)::numeric,1) rs, count(*) n_days, min(w.observed_at) start, max(w.observed_at) "end"
                         FROM weather_observations w JOIN locations l USING (location_id) WHERE w.period='DAILY'
                         GROUP BY l.location_id, l.code, l.name ORDER BY l.location_id""")
