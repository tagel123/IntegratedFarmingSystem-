"""/api/irrigation - decision engine, recommendations, events and the safe (simulated) controller."""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from ...control import controller as ctl
from ...core.audit import audit
from ...core.db import feature_collection, get_conn, rows
from ...core.security import current_user, require
from ...engines.crop import WheatParameters
from ...engines.irrigation import EngineConfig, PlotInputs, SensorReading, evaluate_plot
from ...services.irrigation_service import evaluate

router = APIRouter(prefix="/api/irrigation", tags=["irrigation"])


@router.get("/recommendations", dependencies=[Depends(current_user)])
def recommendations(location_id: int | None = None, status: str | None = None, conn=Depends(get_conn)):
    return rows(conn, """SELECT r.*, p.code AS plot_code, f.farm_id, f.code AS farm_code, f.location_id, p.area_ha
                         FROM v_latest_recommendation r JOIN agricultural_plots p USING (plot_id) JOIN farms f ON f.farm_id = p.farm_id
                         WHERE (CAST(:l AS int) IS NULL OR f.location_id = :l) AND (CAST(:s AS text) IS NULL OR r.status = :s)
                         ORDER BY p.code""", l=location_id, s=status)


@router.get("/recommendations/geojson", dependencies=[Depends(current_user)])
def recommendations_geojson(location_id: int | None = None, conn=Depends(get_conn)):
    return feature_collection(conn, """SELECT r.plot_id, p.code, r.status, r.soil_moisture_vwc_pct, r.threshold_vwc_pct, r.depletion_mm, r.raw_mm,
                                       r.gross_irrigation_mm, r.duration_min, r.growth_stage, r.as_of, p.boundary AS geom
                                       FROM v_latest_recommendation r JOIN agricultural_plots p USING (plot_id) JOIN farms f ON f.farm_id = p.farm_id
                                       WHERE (CAST(:l AS int) IS NULL OR f.location_id = :l)""", l=location_id)


@router.get("/recommendations/{plot_id}/history", dependencies=[Depends(current_user)])
def rec_history(plot_id: int, limit: int = Query(50, le=500), conn=Depends(get_conn)):
    return rows(conn, "SELECT * FROM irrigation_recommendations WHERE plot_id=:p ORDER BY as_of DESC, rec_id DESC LIMIT :n", p=plot_id, n=limit)


class EvaluateBody(BaseModel):
    plot_ids: list[int] | None = None
    as_of: datetime | None = None


@router.post("/evaluate")
def run_engine(body: EvaluateBody, request: Request, user=Depends(require("process"))):
    res = evaluate(body.plot_ids, body.as_of, persist=True)
    audit(user, "irrigation.evaluate", None, "SUCCESS", {"summary": res["summary"]}, request)
    return res


class WhatIf(BaseModel):
    field_capacity: float = Field(0.40, gt=0, lt=1)
    wilting_point: float = Field(0.25, gt=0, lt=1)
    saturation: float = Field(0.50, gt=0, lt=1)
    soil_moisture_vwc_pct: float = Field(..., ge=0, le=100)
    das: float = Field(60, ge=0, le=200)
    et0_mm_day: float = Field(4.5, ge=0, le=15)
    rh_pct: float | None = Field(50, ge=0, le=100)
    air_temp_c: float | None = 22
    rain_forecast_24h_mm: float = 0
    application_rate_mm_h: float = 8
    application_efficiency: float = 0.75
    area_ha: float = 1.0


@router.post("/calculate", dependencies=[Depends(current_user)])
def calculate(body: WhatIf):
    """Stateless calculator (what-if) for the decision engine; nothing is stored."""
    from datetime import timedelta, timezone
    now = datetime.now(timezone.utc)
    readings = [SensorReading(now - timedelta(hours=i), body.soil_moisture_vwc_pct + 0.05 * i) for i in range(12, -1, -1)]
    inp = PlotInputs(plot_id=None, area_ha=body.area_ha, field_capacity=body.field_capacity, wilting_point=body.wilting_point,
                     saturation=body.saturation, das=body.das, readings=readings, et0_mm_day=body.et0_mm_day, rh_pct=body.rh_pct,
                     air_temp_c=body.air_temp_c, rain_forecast_24h_mm=body.rain_forecast_24h_mm,
                     application_rate_mm_h=body.application_rate_mm_h, application_efficiency=body.application_efficiency,
                     crop=WheatParameters())
    try:
        return evaluate_plot(inp, now=now, cfg=EngineConfig()).to_dict()
    except ValueError as e:
        raise HTTPException(422, str(e)) from e


@router.get("/events", dependencies=[Depends(current_user)])
def events(plot_id: int | None = None, location_id: int | None = None, limit: int = Query(100, le=1000), conn=Depends(get_conn)):
    return rows(conn, """SELECT e.event_id, e.plot_id, p.code AS plot_code, f.code AS farm_code, e.started_at, e.ended_at, e.planned_duration_min,
                         e.applied_depth_mm, e.volume_m3, e.trigger_type, e.operating_mode, e.actuation, e.status, e.notes, u.username AS requested_by,
                         e.is_synthetic
                         FROM irrigation_events e JOIN agricultural_plots p USING (plot_id) JOIN farms f ON f.farm_id = p.farm_id
                         LEFT JOIN system_users u ON u.user_id = e.requested_by
                         WHERE (CAST(:p AS int) IS NULL OR e.plot_id = :p) AND (CAST(:l AS int) IS NULL OR f.location_id = :l)
                         ORDER BY e.started_at DESC LIMIT :n""", p=plot_id, l=location_id, n=limit)


@router.get("/water-use", dependencies=[Depends(current_user)])
def water_use(location_id: int | None = None, conn=Depends(get_conn)):
    return rows(conn, """SELECT f.code AS farm_code, f.irrigation_system, count(e.*) n_events, round(sum(e.applied_depth_mm)::numeric, 1) total_depth_mm,
                         round(sum(e.volume_m3)::numeric, 0) total_volume_m3, round(avg(e.applied_depth_mm)::numeric, 1) mean_depth_mm
                         FROM farms f LEFT JOIN agricultural_plots p ON p.farm_id = f.farm_id
                         LEFT JOIN irrigation_events e ON e.plot_id = p.plot_id AND e.status IN ('COMPLETED','ABORTED','EMERGENCY_STOP')
                         WHERE (CAST(:l AS int) IS NULL OR f.location_id = :l) GROUP BY f.code, f.irrigation_system ORDER BY f.code""", l=location_id)


@router.get("/infrastructure/geojson", dependencies=[Depends(current_user)])
def infrastructure(location_id: int | None = None, conn=Depends(get_conn)):
    return feature_collection(conn, """SELECT infra_id, code, infra_type, operational_status, comm_status, capacity_m3_h, application_rate_mm_h,
                                       hardware_integrated, is_synthetic, geom FROM irrigation_infrastructure
                                       WHERE (CAST(:l AS int) IS NULL OR location_id = :l)""", l=location_id)


@router.get("/control/state", dependencies=[Depends(current_user)])
def control_state(conn=Depends(get_conn)):
    from ...core.config import settings
    return {"hardware_actuation_enabled": settings.hardware_actuation_enabled, "sim_time_factor": ctl.SIM_TIME_FACTOR,
            "notice": "All irrigation commands in this deployment are SIMULATED. No physical pump or valve is operated.",
            "farms": rows(conn, """SELECT cs.*, f.code, f.name, (SELECT count(*) FROM irrigation_events e JOIN agricultural_plots p USING (plot_id)
                                   WHERE p.farm_id = f.farm_id AND e.status='RUNNING') running_events,
                                   pump.operational_status pump_status, pump.comm_status pump_comm
                                   FROM irrigation_control_state cs JOIN farms f USING (farm_id)
                                   LEFT JOIN irrigation_infrastructure pump ON pump.farm_id = f.farm_id AND pump.infra_type='PUMP' ORDER BY f.code"""),
            "running": rows(conn, """SELECT e.event_id, p.code plot_code, e.started_at, e.planned_duration_min, e.operating_mode, e.actuation
                                     FROM irrigation_events e JOIN agricultural_plots p USING (plot_id) WHERE e.status='RUNNING'""")}


class StartBody(BaseModel):
    plot_id: int
    duration_min: float | None = Field(None, gt=0, le=1440)
    depth_mm: float | None = Field(None, gt=0, le=300)
    override_sensor_protection: bool = False
    reason: str | None = Field(None, max_length=500)


def _ctl(fn, *a, **k):
    try:
        return fn(*a, **k)
    except ctl.ControlError as e:
        code = 404 if e.code == "NOT_FOUND" else (403 if e.code == "FORBIDDEN" else 409)
        raise HTTPException(code, {"code": e.code, "message": str(e)}) from e


@router.post("/control/start")
def start(body: StartBody, request: Request, user=Depends(require("irrigation_command"))):
    return _ctl(ctl.start_irrigation, body.plot_id, user, duration_min=body.duration_min, depth_mm=body.depth_mm, mode="MANUAL",
                override_sensor_protection=body.override_sensor_protection, reason=body.reason, request=request)


@router.post("/control/stop/{event_id}")
def stop(event_id: int, request: Request, user=Depends(require("irrigation_command"))):
    return _ctl(ctl.stop_irrigation, event_id, user, request=request)


class EmergencyBody(BaseModel):
    farm_id: int | None = None
    reason: str = Field("", max_length=500)


@router.post("/control/emergency-stop")
def emergency(body: EmergencyBody, request: Request, user=Depends(require("emergency_stop"))):
    return _ctl(ctl.emergency_stop, user, body.farm_id, body.reason, request=request)


@router.post("/control/emergency-reset")
def emergency_reset(body: EmergencyBody, request: Request, user=Depends(require("irrigation_command"))):
    return _ctl(ctl.reset_emergency, user, body.farm_id, request=request)


class ConfigBody(BaseModel):
    operating_mode: str | None = Field(None, pattern="^(MANUAL|AUTOMATIC)$")
    max_duration_min: float | None = Field(None, ge=1, le=1440)
    monitor_fraction: float | None = Field(None, ge=0.3, le=0.99)
    threshold_override_p: float | None = Field(None, ge=0.1, le=0.8)
    physical_actuation_enabled: bool | None = None


@router.put("/control/farms/{farm_id}")
def configure(farm_id: int, body: ConfigBody, request: Request, user=Depends(require("irrigation_configure"))):
    if body.operating_mode and user["role"] not in ("ADMINISTRATOR", "FARM_MANAGER"):
        raise HTTPException(403, "Only administrators and farm managers can change the operating mode")
    return _ctl(ctl.configure_farm, user, farm_id, request=request, **body.model_dump(exclude_none=True))
