"""Safe irrigation control architecture (Module Three F).

Initial demonstration: every command is SIMULATED. No pump or valve is physically
operated. Physical actuation requires ALL of:
  1. HARDWARE_ACTUATION_ENABLED=true in the server environment,
  2. irrigation_control_state.physical_actuation_enabled = true for the farm
     (set by an administrator after calibration and testing),
  3. irrigation_infrastructure.hardware_integrated = true for the valve and pump,
  4. a registered HardwareDriver implementation (none ships with this demo).

Safety features: manual/automatic modes, role-based authorisation, configurable
thresholds, maximum irrigation duration, pump/valve status checks, emergency
shutdown with lock-out, sensor-failure protection (automatic mode never irrigates
on SENSOR WARNING), manual override with mandatory reason, event logging and audit.
"""
from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta, timezone

from sqlalchemy import text

from ..core.audit import audit
from ..core.config import settings
from ..core.db import engine, one, rows
from ..core.events import hub

log = logging.getLogger(__name__)
SIM_TIME_FACTOR = float(os.getenv("SIM_TIME_FACTOR", "60"))  # 1 real second = 60 simulated seconds


class ControlError(Exception):
    def __init__(self, message: str, code: str = "REJECTED"):
        super().__init__(message)
        self.code = code


class HardwareDriver:
    """Interface for future pump/valve integration (e.g. Modbus, LoRaWAN, relay boards)."""

    def open_valve(self, valve_code: str, duration_min: float) -> None:  # pragma: no cover - interface
        raise NotImplementedError

    def close_valve(self, valve_code: str) -> None:  # pragma: no cover - interface
        raise NotImplementedError

    def emergency_stop(self, farm_code: str) -> None:  # pragma: no cover - interface
        raise NotImplementedError


DRIVER: HardwareDriver | None = None


def _context(conn, plot_id: int) -> dict:
    ctx = one(conn, """
        SELECT p.plot_id, p.code AS plot_code, p.area_ha, f.farm_id, f.code AS farm_code,
               cs.operating_mode, cs.emergency_stop, cs.physical_actuation_enabled, cs.max_duration_min,
               v.infra_id AS valve_id, v.code AS valve_code, v.operational_status AS valve_status, v.comm_status AS valve_comm,
               v.application_rate_mm_h, v.application_efficiency, v.hardware_integrated AS valve_hw,
               pump.operational_status AS pump_status, pump.comm_status AS pump_comm, pump.hardware_integrated AS pump_hw
        FROM agricultural_plots p JOIN farms f ON f.farm_id = p.farm_id
        LEFT JOIN irrigation_control_state cs ON cs.farm_id = f.farm_id
        LEFT JOIN irrigation_infrastructure v ON v.plot_id = p.plot_id AND v.infra_type = 'VALVE'
        LEFT JOIN irrigation_infrastructure pump ON pump.farm_id = f.farm_id AND pump.infra_type = 'PUMP'
        WHERE p.plot_id = :p""", p=plot_id)
    if not ctx:
        raise ControlError(f"plot {plot_id} not found", "NOT_FOUND")
    ctx["latest_rec"] = one(conn, "SELECT * FROM v_latest_recommendation WHERE plot_id = :p", p=plot_id)
    ctx["running"] = one(conn, "SELECT event_id FROM irrigation_events WHERE plot_id = :p AND status = 'RUNNING'", p=plot_id)
    return ctx


def physical_allowed(ctx: dict) -> bool:
    return bool(settings.hardware_actuation_enabled and ctx["physical_actuation_enabled"] and ctx["valve_hw"]
                and ctx["pump_hw"] and DRIVER is not None)


def start_irrigation(plot_id: int, user: dict | None, *, duration_min: float | None = None, depth_mm: float | None = None,
                     mode: str = "MANUAL", override_sensor_protection: bool = False, reason: str | None = None,
                     request=None) -> dict:
    with engine.begin() as conn:
        ctx = _context(conn, plot_id)
        rec = ctx["latest_rec"]
        checks = []

        def reject(msg: str, code: str = "REJECTED"):
            audit(user, "irrigation.start", ctx["plot_code"], "DENIED", {"reason": msg, "mode": mode}, request)
            raise ControlError(msg, code)

        if ctx["emergency_stop"]:
            reject("Emergency stop is active for this farm; reset it before irrigating", "EMERGENCY_LOCK")
        if ctx["running"]:
            reject("An irrigation event is already running on this plot", "ALREADY_RUNNING")
        if ctx["valve_status"] in ("FAULT", "OFFLINE", "MAINTENANCE") or ctx["valve_comm"] == "LOST":
            reject(f"Valve {ctx['valve_code']} not available ({ctx['valve_status']}/{ctx['valve_comm']})", "INFRASTRUCTURE_FAULT")
        if ctx["pump_status"] in ("FAULT", "OFFLINE", "MAINTENANCE") or ctx["pump_comm"] == "LOST":
            reject(f"Pump not available ({ctx['pump_status']}/{ctx['pump_comm']})", "INFRASTRUCTURE_FAULT")
        checks.append("infrastructure available")
        if mode == "AUTOMATIC":
            if ctx["operating_mode"] != "AUTOMATIC":
                reject("Farm is in MANUAL mode; automatic commands are disabled", "MODE")
            if not rec or rec["status"] != "IRRIGATION REQUIRED":
                reject("Automatic irrigation only runs on an IRRIGATION REQUIRED recommendation", "NOT_REQUIRED")
            duration_min = rec["duration_min"]
            depth_mm = rec["gross_irrigation_mm"]
        else:
            if rec and rec["status"] == "SENSOR WARNING" and not override_sensor_protection:
                reject("Sensor-failure protection: soil moisture data are invalid. Use manual override with a reason "
                       "after verifying field conditions", "SENSOR_PROTECTION")
            if override_sensor_protection and not (reason and len(reason.strip()) >= 10):
                reject("Manual override requires a reason of at least 10 characters", "REASON_REQUIRED")
        checks.append("sensor protection satisfied" if not override_sensor_protection else "sensor protection OVERRIDDEN by user")
        rate = float(ctx["application_rate_mm_h"] or 8.0)
        if duration_min is None and depth_mm is None:
            if rec and rec["gross_irrigation_mm"]:
                depth_mm = float(rec["gross_irrigation_mm"])
            else:
                reject("Specify duration_min or depth_mm", "BAD_REQUEST")
        if duration_min is None:
            duration_min = float(depth_mm) / rate * 60
        max_d = float(ctx["max_duration_min"] or 240)
        capped = duration_min > max_d
        duration_min = min(float(duration_min), max_d)
        if duration_min <= 0:
            reject("Duration must be positive", "BAD_REQUEST")
        depth = duration_min / 60 * rate
        actuation = "PHYSICAL" if physical_allowed(ctx) else "SIMULATED"
        if actuation == "PHYSICAL":  # pragma: no cover - no driver ships with the demo
            DRIVER.open_valve(ctx["valve_code"], duration_min)
        now = datetime.now(timezone.utc)
        note = (f"{actuation} irrigation. " + ("No physical pump or valve was operated. " if actuation == "SIMULATED" else "")
                + (f"Duration capped at {max_d:.0f} min. " if capped else "") + (f"Reason: {reason}" if reason else ""))
        ev = conn.execute(text("""INSERT INTO irrigation_events (plot_id, valve_infra_id, recommendation_id, started_at, planned_duration_min,
                                  applied_depth_mm, volume_m3, trigger_type, operating_mode, actuation, status, requested_by, notes,
                                  data_source, is_synthetic)
                                  VALUES (:p, :v, :r, :t, :d, NULL, NULL, :tr, :m, :a, 'RUNNING', :u, :n, 'SIMULATED', TRUE)
                                  RETURNING event_id"""),
                          {"p": plot_id, "v": ctx["valve_id"], "r": rec["rec_id"] if rec else None, "t": now, "d": duration_min,
                           "tr": "AUTOMATIC" if mode == "AUTOMATIC" else ("MANUAL" if not rec or rec["status"] != "IRRIGATION REQUIRED" else "RECOMMENDATION"),
                           "m": mode, "a": actuation, "u": user["user_id"] if user else None, "n": note.strip()}).scalar()
        conn.execute(text("UPDATE irrigation_infrastructure SET operational_status='RUNNING' WHERE infra_id=:v"), {"v": ctx["valve_id"]})
    audit(user, "irrigation.start", ctx["plot_code"], "SUCCESS",
          {"event_id": ev, "duration_min": duration_min, "mode": mode, "actuation": actuation, "override": override_sensor_protection}, request)
    out = {"event_id": ev, "plot_id": plot_id, "plot_code": ctx["plot_code"], "status": "RUNNING", "actuation": actuation,
           "planned_duration_min": round(duration_min, 1), "planned_depth_mm": round(depth, 1), "duration_capped": capped,
           "simulated_completion_in_s": round(duration_min * 60 / SIM_TIME_FACTOR, 1), "checks": checks,
           "notice": "SIMULATED command: no physical pump or valve was operated." if actuation == "SIMULATED" else "PHYSICAL actuation"}
    hub.publish("irrigation", "event_started", out)
    return out


def _finish(conn, ev: dict, status: str, fraction: float, note: str | None = None) -> dict:
    rate = float(ev["application_rate_mm_h"] or 8.0)
    depth = float(ev["planned_duration_min"]) / 60 * rate * fraction
    conn.execute(text("""UPDATE irrigation_events SET status=:s, ended_at=:t, applied_depth_mm=:d, volume_m3=:vol,
                         notes = coalesce(notes,'') || :n WHERE event_id=:e"""),
                 {"s": status, "t": datetime.now(timezone.utc), "d": round(depth, 2), "vol": round(depth * float(ev["area_ha"]) * 10, 1),
                  "n": f" {note}" if note else "", "e": ev["event_id"]})
    conn.execute(text("""UPDATE irrigation_infrastructure SET operational_status='OPERATIONAL'
                         WHERE infra_id=:v AND operational_status='RUNNING'"""), {"v": ev["valve_infra_id"]})
    return {"event_id": ev["event_id"], "plot_id": ev["plot_id"], "status": status, "applied_depth_mm": round(depth, 2)}


RUNNING_SQL = """SELECT e.*, p.area_ha, v.application_rate_mm_h FROM irrigation_events e
                 JOIN agricultural_plots p ON p.plot_id = e.plot_id
                 LEFT JOIN irrigation_infrastructure v ON v.infra_id = e.valve_infra_id
                 WHERE e.status = 'RUNNING'"""


def complete_due_events() -> list[dict]:
    """Complete simulated events whose (accelerated) duration has elapsed."""
    done = []
    now = datetime.now(timezone.utc)
    with engine.begin() as conn:
        for ev in rows(conn, RUNNING_SQL):
            started = datetime.fromisoformat(ev["started_at"])
            if ev["actuation"] == "SIMULATED" and now >= started + timedelta(seconds=float(ev["planned_duration_min"]) * 60 / SIM_TIME_FACTOR):
                done.append(_finish(conn, ev, "COMPLETED", 1.0, f"(accelerated simulation x{SIM_TIME_FACTOR:g})"))
    for d in done:
        hub.publish("irrigation", "event_completed", d)
    return done


def stop_irrigation(event_id: int, user: dict, request=None) -> dict:
    with engine.begin() as conn:
        ev = one(conn, RUNNING_SQL + " AND e.event_id = :e", e=event_id)
        if not ev:
            raise ControlError("No running event with that id", "NOT_FOUND")
        started = datetime.fromisoformat(ev["started_at"])
        elapsed = (datetime.now(timezone.utc) - started).total_seconds() * SIM_TIME_FACTOR / 60
        frac = max(0.0, min(1.0, elapsed / float(ev["planned_duration_min"])))
        res = _finish(conn, ev, "ABORTED", frac, f"Stopped by {user['username']}.")
    audit(user, "irrigation.stop", str(event_id), "SUCCESS", res, request)
    hub.publish("irrigation", "event_stopped", res)
    return res


def emergency_stop(user: dict, farm_id: int | None = None, reason: str = "", request=None) -> dict:
    with engine.begin() as conn:
        flt = "" if farm_id is None else " AND p.farm_id = :f"
        evs = rows(conn, RUNNING_SQL + flt, f=farm_id)
        stopped = []
        for ev in evs:
            started = datetime.fromisoformat(ev["started_at"])
            elapsed = (datetime.now(timezone.utc) - started).total_seconds() * SIM_TIME_FACTOR / 60
            stopped.append(_finish(conn, ev, "EMERGENCY_STOP", max(0.0, min(1.0, elapsed / float(ev["planned_duration_min"]))),
                                   f"EMERGENCY STOP by {user['username']}: {reason}"))
        conn.execute(text("UPDATE irrigation_control_state SET emergency_stop = TRUE, operating_mode = 'MANUAL', updated_by=:u, updated_at=now()"
                          + ("" if farm_id is None else " WHERE farm_id = :f")), {"u": user["user_id"], "f": farm_id})
        farms = rows(conn, "SELECT code FROM farms" + ("" if farm_id is None else " WHERE farm_id = :f"), f=farm_id)
    if DRIVER is not None and settings.hardware_actuation_enabled:  # pragma: no cover
        for f in farms:
            DRIVER.emergency_stop(f["code"])
    audit(user, "irrigation.emergency_stop", f"farm:{farm_id or 'ALL'}", "SUCCESS", {"stopped": len(stopped), "reason": reason}, request)
    out = {"emergency_stop": True, "farms": [f["code"] for f in farms], "events_stopped": stopped,
           "note": "All farms switched to MANUAL and locked until reset by an authorised user."}
    hub.publish("irrigation", "emergency_stop", out)
    return out


def reset_emergency(user: dict, farm_id: int | None, request=None) -> dict:
    with engine.begin() as conn:
        conn.execute(text("UPDATE irrigation_control_state SET emergency_stop = FALSE, updated_by=:u, updated_at=now()"
                          + ("" if farm_id is None else " WHERE farm_id = :f")), {"u": user["user_id"], "f": farm_id})
    audit(user, "irrigation.emergency_reset", f"farm:{farm_id or 'ALL'}", "SUCCESS", {}, request)
    hub.publish("irrigation", "emergency_reset", {"farm_id": farm_id})
    return {"emergency_stop": False, "farm_id": farm_id}


def configure_farm(user: dict, farm_id: int, *, operating_mode: str | None = None, max_duration_min: float | None = None,
                   monitor_fraction: float | None = None, threshold_override_p: float | None = None,
                   physical_actuation_enabled: bool | None = None, request=None) -> dict:
    if physical_actuation_enabled and user["role"] != "ADMINISTRATOR":
        audit(user, "irrigation.configure", f"farm:{farm_id}", "DENIED", {"physical": True}, request)
        raise ControlError("Only an administrator can enable physical actuation", "FORBIDDEN")
    if physical_actuation_enabled and not settings.hardware_actuation_enabled:
        raise ControlError("Physical actuation is disabled on this server (HARDWARE_ACTUATION_ENABLED=false). "
                           "Enable it only after hardware integration, calibration and testing.", "HARDWARE_DISABLED")
    sets, params = [], {"f": farm_id, "u": user["user_id"]}
    for col, val in (("operating_mode", operating_mode), ("max_duration_min", max_duration_min),
                     ("monitor_fraction", monitor_fraction), ("threshold_override_p", threshold_override_p),
                     ("physical_actuation_enabled", physical_actuation_enabled)):
        if val is not None:
            sets.append(f"{col} = :{col}")
            params[col] = val
    if not sets:
        raise ControlError("Nothing to update", "BAD_REQUEST")
    with engine.begin() as conn:
        conn.execute(text(f"UPDATE irrigation_control_state SET {', '.join(sets)}, updated_by=:u, updated_at=now() WHERE farm_id=:f"), params)
        state = one(conn, "SELECT * FROM irrigation_control_state WHERE farm_id=:f", f=farm_id)
    audit(user, "irrigation.configure", f"farm:{farm_id}", "SUCCESS", {k: v for k, v in params.items() if k not in ("f", "u")}, request)
    hub.publish("irrigation", "configuration_changed", state)
    return state


def auto_controller_tick() -> list[dict]:
    """Start simulated irrigation for AUTOMATIC farms whose plots need water."""
    started = []
    with engine.connect() as conn:
        cands = rows(conn, """SELECT r.plot_id FROM v_latest_recommendation r
                              JOIN agricultural_plots p ON p.plot_id = r.plot_id
                              JOIN irrigation_control_state cs ON cs.farm_id = p.farm_id
                              WHERE r.status = 'IRRIGATION REQUIRED' AND cs.operating_mode = 'AUTOMATIC' AND NOT cs.emergency_stop
                              AND NOT EXISTS (SELECT 1 FROM irrigation_events e WHERE e.plot_id = r.plot_id AND
                                              (e.status = 'RUNNING' OR e.started_at > r.as_of))""")
    for c in cands:
        try:
            started.append(start_irrigation(c["plot_id"], None, mode="AUTOMATIC"))
        except ControlError as e:
            log.info("auto controller skipped plot %s: %s", c["plot_id"], e)
    return started
