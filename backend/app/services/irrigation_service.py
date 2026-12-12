"""Irrigation decision service: gathers plot inputs from PostGIS, runs the engine,
stores recommendations and raises alerts."""
from __future__ import annotations

import json
import logging
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import text

from ..core.db import engine, rows, scalar
from ..core.events import hub
from ..engines.crop import WheatParameters
from ..engines.irrigation import EngineConfig, PlotInputs, SensorReading, evaluate_plot

log = logging.getLogger(__name__)
STALE_DATA_HOURS = 6


def evaluation_time(conn) -> tuple[datetime, str]:
    """Use wall-clock time when data are current, otherwise the latest observation time.

    When the live/simulated stream is not running (e.g. the reproducible synthetic
    dataset ends on 2026-12-10), evaluating at 'now' would flag every sensor as
    stale; instead the engine evaluates at the time of the newest observation and
    says so in the response."""
    now = datetime.now(timezone.utc)
    latest = scalar(conn, "SELECT max(observed_at) FROM soil_moisture_observations")
    if latest is None:
        return now, "wall_clock"
    if now - latest > timedelta(hours=STALE_DATA_HOURS):
        return latest + timedelta(minutes=30), "latest_observation"
    return now, "wall_clock"


def _parse(ts) -> datetime:
    if isinstance(ts, datetime):
        return ts
    return datetime.fromisoformat(str(ts))


def gather_inputs(conn, as_of: datetime, plot_ids: list[int] | None = None) -> list[tuple[PlotInputs, EngineConfig, dict]]:
    flt = "" if not plot_ids else "AND p.plot_id = ANY(:ids)"
    base = rows(conn, f"""
        SELECT p.plot_id, p.code, p.area_ha, f.farm_id, f.code AS farm_code, f.location_id,
               soil.fc, soil.wp, soil.sat,
               c.sowing_date, c.kc_ini, c.kc_mid, c.kc_end, c.l_ini, c.l_dev, c.l_mid, c.l_late, c.zr_min_m, c.zr_max_m, c.p_base,
               st.station_id, aws.station_id AS aws_id,
               v.application_rate_mm_h, v.application_efficiency, v.operational_status AS valve_status, v.comm_status AS valve_comm,
               pump.operational_status AS pump_status, pump.comm_status AS pump_comm,
               cs.monitor_fraction, cs.max_duration_min, cs.threshold_override_p
        FROM agricultural_plots p
        JOIN farms f ON f.farm_id = p.farm_id
        LEFT JOIN LATERAL (SELECT avg(field_capacity_vwc) fc, avg(wilting_point_vwc) wp, avg(saturation_vwc) sat
                           FROM soil_properties s WHERE s.plot_id = p.plot_id AND s.depth_top_cm < 30) soil ON TRUE
        LEFT JOIN v_current_crop c ON c.plot_id = p.plot_id
        LEFT JOIN iot_sensor_stations st ON st.plot_id = p.plot_id AND st.station_type = 'SOIL_NODE'
        LEFT JOIN iot_sensor_stations aws ON aws.location_id = f.location_id AND aws.station_type = 'WEATHER_STATION'
        LEFT JOIN irrigation_infrastructure v ON v.plot_id = p.plot_id AND v.infra_type = 'VALVE'
        LEFT JOIN irrigation_infrastructure pump ON pump.farm_id = f.farm_id AND pump.infra_type = 'PUMP'
        LEFT JOIN irrigation_control_state cs ON cs.farm_id = f.farm_id
        WHERE p.status = 'ACTIVE' {flt}
        ORDER BY p.plot_id""", ids=plot_ids or [])
    if not base:
        return []
    ids = [b["plot_id"] for b in base]
    readings = rows(conn, """SELECT plot_id, observed_at, vwc_pct, quality_flag FROM soil_moisture_observations
                             WHERE plot_id = ANY(:ids) AND observed_at > :t0 AND observed_at <= :t1
                             ORDER BY plot_id, observed_at""", ids=ids, t0=as_of - timedelta(hours=36), t1=as_of)
    by_plot: dict[int, list[SensorReading]] = {}
    for r in readings:
        by_plot.setdefault(r["plot_id"], []).append(SensorReading(_parse(r["observed_at"]), r["vwc_pct"], r["quality_flag"]))
    weather = {r["location_id"]: r for r in rows(conn, """
        SELECT DISTINCT ON (location_id) location_id, et0_mm, rain_forecast_24h_mm, relative_humidity_pct, air_temp_c, observed_at
        FROM weather_observations WHERE period = 'DAILY' AND observed_at <= :t AND et0_mm IS NOT NULL
        ORDER BY location_id, observed_at DESC""", t=as_of + timedelta(hours=24))}
    atm = {r["station_id"]: r for r in rows(conn, """
        SELECT h.station_id, h.relative_humidity_pct, t.air_temp_c FROM
          (SELECT DISTINCT ON (station_id) station_id, relative_humidity_pct, observed_at FROM humidity_observations
           WHERE observed_at <= :t AND observed_at > :t0 AND relative_humidity_pct IS NOT NULL ORDER BY station_id, observed_at DESC) h
        LEFT JOIN (SELECT DISTINCT ON (station_id) station_id, air_temp_c FROM temperature_observations
           WHERE observed_at <= :t AND observed_at > :t0 AND air_temp_c IS NOT NULL ORDER BY station_id, observed_at DESC) t
        USING (station_id)""", t=as_of, t0=as_of - timedelta(hours=6))}
    rain6 = {r["station_id"]: r["rain"] for r in rows(conn, """
        SELECT station_id, sum(rainfall_mm) rain FROM weather_observations WHERE period='HOURLY'
        AND observed_at > :t0 AND observed_at <= :t GROUP BY station_id""", t0=as_of - timedelta(hours=6), t=as_of)}
    irr = {r["plot_id"]: r for r in rows(conn, """
        SELECT DISTINCT ON (plot_id) plot_id, started_at, ended_at, applied_depth_mm, status FROM irrigation_events
        WHERE plot_id = ANY(:ids) AND started_at <= :t AND status IN ('COMPLETED','RUNNING','ABORTED','EMERGENCY_STOP')
        ORDER BY plot_id, started_at DESC""", ids=ids, t=as_of)}
    out = []
    for b in base:
        if b["fc"] is None or b["sowing_date"] is None:
            continue
        w = weather.get(b["location_id"], {})
        a = atm.get(b["station_id"]) or atm.get(b["aws_id"]) or {}
        crop = WheatParameters.from_record(b)
        if b["threshold_override_p"]:
            crop.p_base = float(b["threshold_override_p"])
        sow = date.fromisoformat(str(b["sowing_date"]))
        das = (as_of - datetime.combine(sow, datetime.min.time(), tzinfo=timezone.utc)).total_seconds() / 86400
        last = irr.get(b["plot_id"])
        last_at = _parse(last["started_at"]) if last else None
        irr6 = float(last["applied_depth_mm"] or 0) if last and last_at and (as_of - last_at) < timedelta(hours=6) else 0.0
        pump_state, comm = "OPERATIONAL", "ONLINE"
        for status, c in ((b["valve_status"], b["valve_comm"]), (b["pump_status"], b["pump_comm"])):
            if status in ("FAULT", "OFFLINE", "MAINTENANCE"):
                pump_state = status
            if c == "LOST":
                comm = "LOST"
        inp = PlotInputs(
            plot_id=b["plot_id"], area_ha=float(b["area_ha"]), field_capacity=float(b["fc"]), wilting_point=float(b["wp"]),
            saturation=float(b["sat"] or b["fc"] + 0.1), das=max(0.0, das), readings=by_plot.get(b["plot_id"], []),
            et0_mm_day=float(w.get("et0_mm") or 4.0), rh_pct=a.get("relative_humidity_pct"), air_temp_c=a.get("air_temp_c"),
            rain_last_6h_mm=float(rain6.get(b["station_id"]) or rain6.get(b["aws_id"]) or 0.0),
            rain_forecast_24h_mm=float(w.get("rain_forecast_24h_mm") or 0.0), irrigation_last_6h_mm=irr6,
            application_rate_mm_h=float(b["application_rate_mm_h"] or 8.0),
            application_efficiency=float(b["application_efficiency"] or 0.75),
            pump_status=pump_state, comm_status=comm, crop=crop, last_irrigation_at=last_at,
            last_irrigation_depth_mm=float(last["applied_depth_mm"]) if last and last["applied_depth_mm"] else None,
        )
        cfg = EngineConfig(monitor_fraction=float(b["monitor_fraction"] or 0.75),
                           max_irrigation_duration_min=float(b["max_duration_min"] or 240))
        out.append((inp, cfg, b))
    return out


ALERT_MAP = {
    "IRRIGATION REQUIRED": ("IRRIGATION_REQUIRED", "WARNING"),
    "SENSOR WARNING": ("SENSOR_MALFUNCTION", "WARNING"),
    "SYSTEM ERROR": ("SYSTEM_ERROR", "CRITICAL"),
    "RAINFALL DELAY": ("RAINFALL_DELAY", "INFO"),
}


def evaluate(plot_ids: list[int] | None = None, as_of: datetime | None = None, persist: bool = True) -> dict:
    with engine.connect() as conn:
        mode = "explicit"
        if as_of is None:
            as_of, mode = evaluation_time(conn)
        inputs = gather_inputs(conn, as_of, plot_ids)
        syn = {r["plot_id"]: r["is_synthetic"] for r in rows(conn, "SELECT plot_id, is_synthetic FROM agricultural_plots")}
    recs = []
    for inp, cfg, b in inputs:
        rec = evaluate_plot(inp, now=as_of, cfg=cfg)
        d = rec.to_dict()
        d.update({"plot_code": b["code"], "farm_id": b["farm_id"], "farm_code": b["farm_code"], "location_id": b["location_id"]})
        recs.append(d)
    if persist and recs:
        with engine.begin() as conn:
            for d in recs:
                rid = conn.execute(text("""
                    INSERT INTO irrigation_recommendations (plot_id, as_of, status, growth_stage, das, soil_moisture_vwc_pct,
                      threshold_vwc_pct, field_capacity_vwc_pct, wilting_point_vwc_pct, root_depth_m, taw_mm, raw_mm, depletion_mm,
                      depletion_fraction_p, kc, et0_mm_day, etc_mm_day, ks, rh_pct, air_temp_c, vpd_kpa, effective_rain_expected_mm,
                      net_irrigation_mm, gross_irrigation_mm, irrigation_volume_m3, duration_min, next_monitoring_at, rationale,
                      details, engine_version, is_synthetic)
                    VALUES (:plot_id, :as_of, :status, :growth_stage, :das, :soil_moisture_vwc_pct, :threshold_vwc_pct,
                      :field_capacity_vwc_pct, :wilting_point_vwc_pct, :root_depth_m, :taw_mm, :raw_mm, :depletion_mm,
                      :depletion_fraction_p, :kc, :et0_mm_day, :etc_mm_day, :ks, :rh_pct, :air_temp_c, :vpd_kpa,
                      :effective_rain_expected_mm, :net_irrigation_mm, :gross_irrigation_mm, :irrigation_volume_m3, :duration_min,
                      :next_monitoring_at, :rationale, CAST(:details AS jsonb), :engine_version, :syn) RETURNING rec_id"""),
                    {**d, "rationale": " ".join(d["rationale"]),
                     "details": json.dumps({"sensor_issues": d["sensor_issues"], "atmospheric_demand": d["atmospheric_demand"],
                                            "monitor_vwc_pct": d["monitor_vwc_pct"], "duration_capped": d["duration_capped"],
                                            "zadoks": d["zadoks"], "evaluation_mode": mode,
                                            "latest_reading_vwc_pct": d["latest_reading_vwc_pct"]}),
                     "syn": syn.get(d["plot_id"], True)}).scalar()
                d["rec_id"] = rid
                if d["status"] in ALERT_MAP:
                    atype, sev = ALERT_MAP[d["status"]]
                    exists = conn.execute(text("""SELECT 1 FROM alerts WHERE plot_id=:p AND alert_type=:t AND acknowledged_at IS NULL
                                                  AND created_at > now() - interval '12 hours'"""), {"p": d["plot_id"], "t": atype}).first()
                    if not exists:
                        msg = {
                            "IRRIGATION_REQUIRED": f"{d['plot_code']}: irrigation required, {d['gross_irrigation_mm']:.0f} mm gross "
                                                   f"(~{d['duration_min']:.0f} min). Soil moisture {d['soil_moisture_vwc_pct']}% "
                                                   f"below threshold {d['threshold_vwc_pct']}%.",
                            "SENSOR_MALFUNCTION": f"{d['plot_code']}: soil moisture sensor issue - {'; '.join(d['sensor_issues'])}",
                            "SYSTEM_ERROR": f"{d['plot_code']}: irrigation infrastructure fault/communication loss; automatic irrigation blocked.",
                            "RAINFALL_DELAY": f"{d['plot_code']}: irrigation postponed, {d['effective_rain_expected_mm']:.0f} mm effective rain expected.",
                        }[atype]
                        conn.execute(text("""INSERT INTO alerts (alert_type, severity, location_id, farm_id, plot_id, message, details, is_synthetic)
                                             VALUES (:t, :s, :l, :f, :p, :m, CAST(:d AS jsonb), :syn)"""),
                                     {"t": atype, "s": sev, "l": d["location_id"], "f": d["farm_id"], "p": d["plot_id"], "m": msg,
                                      "d": json.dumps({"rec_id": rid}), "syn": syn.get(d["plot_id"], True)})
                if d["status"] == "IRRIGATION REQUIRED" and d["soil_moisture_vwc_pct"] is not None and \
                        d["soil_moisture_vwc_pct"] < d["wilting_point_vwc_pct"] + 0.25 * (d["field_capacity_vwc_pct"] - d["wilting_point_vwc_pct"]):
                    conn.execute(text("""INSERT INTO alerts (alert_type, severity, location_id, farm_id, plot_id, message, is_synthetic)
                                         SELECT 'LOW_SOIL_MOISTURE', 'CRITICAL', :l, :f, :p, :m, :syn
                                         WHERE NOT EXISTS (SELECT 1 FROM alerts WHERE plot_id=:p AND alert_type='LOW_SOIL_MOISTURE'
                                                           AND acknowledged_at IS NULL AND created_at > now() - interval '12 hours')"""),
                                 {"l": d["location_id"], "f": d["farm_id"], "p": d["plot_id"], "syn": syn.get(d["plot_id"], True),
                                  "m": f"{d['plot_code']}: soil moisture {d['soil_moisture_vwc_pct']}% is close to wilting point."})
    summary: dict[str, int] = {}
    for d in recs:
        summary[d["status"]] = summary.get(d["status"], 0) + 1
    result = {"as_of": as_of.isoformat(), "evaluation_mode": mode, "summary": summary, "recommendations": recs}
    hub.publish("irrigation", "recommendations_updated", {"as_of": as_of.isoformat(), "summary": summary})
    return result
