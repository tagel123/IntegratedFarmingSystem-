"""Demand-based irrigation decision engine (FAO-56 root-zone water balance).

Core equations (documented in docs/scientific-methods.md):

    TAW = 1000 * (theta_FC - theta_WP) * Zr                [mm]   (FAO-56 Eq. 82)
    RAW = p * TAW                                         [mm]   (FAO-56 Eq. 83)
    Dr  = 1000 * (theta_FC - theta_measured) * Zr         [mm]   root-zone depletion
    ETc = Kc * ETo                                        [mm/d] (FAO-56 Eq. 56)
    In  = max(0, Dr - Pe_expected)                        [mm]   net irrigation (refill to FC)
    Ig  = In / Ea                                         [mm]   gross irrigation
    t   = Ig / application_rate * 60                      [min]  duration

Decision states, evaluated in this order:

    SYSTEM ERROR        infrastructure fault or lost communication
    SENSOR WARNING      missing, stale, out-of-range, stuck or inconsistent soil moisture
    RAINFALL DELAY      Dr >= RAW but expected effective rain brings Dr back below RAW
    IRRIGATION REQUIRED Dr >= RAW (management allowable depletion reached)
    MONITOR             Dr >= monitor_fraction * RAW
    NORMAL              otherwise

Relative humidity only affects atmospheric demand (through ETo, the ETc-adjusted
depletion fraction p and the monitoring interval). It is never used in place of
measured root-zone soil moisture.
"""
from __future__ import annotations

import statistics
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from enum import Enum

from .crop import WheatParameters
from .et0 import effective_rainfall_daily, vapour_pressure_deficit

ENGINE_VERSION = "1.0.0"


class IrrigationStatus(str, Enum):
    NORMAL = "NORMAL"
    MONITOR = "MONITOR"
    IRRIGATION_REQUIRED = "IRRIGATION REQUIRED"
    RAINFALL_DELAY = "RAINFALL DELAY"
    SENSOR_WARNING = "SENSOR WARNING"
    SYSTEM_ERROR = "SYSTEM ERROR"


@dataclass
class EngineConfig:
    monitor_fraction: float = 0.75          # MONITOR when Dr >= 75 % of RAW
    max_sensor_age_hours: float = 3.0
    stuck_window: int = 12                  # readings
    stuck_tolerance_pct: float = 0.02       # VWC %-points
    spike_threshold_pct: float = 8.0        # VWC %-points jump without rain/irrigation
    max_missing_fraction_24h: float = 0.5
    min_rain_for_delay_mm: float = 5.0
    max_irrigation_duration_min: float = 240.0
    min_monitoring_interval_h: float = 1.0
    max_monitoring_interval_h: float = 24.0


@dataclass
class SensorReading:
    observed_at: datetime
    vwc_pct: float | None
    quality_flag: str = "VALID"


@dataclass
class SensorAssessment:
    valid: bool
    issues: list[str] = field(default_factory=list)
    latest_vwc_pct: float | None = None
    latest_observed_at: datetime | None = None
    age_hours: float | None = None


@dataclass
class PlotInputs:
    plot_id: int | None
    area_ha: float
    field_capacity: float          # m3/m3
    wilting_point: float           # m3/m3
    saturation: float              # m3/m3
    das: float                     # days after sowing
    readings: list[SensorReading]
    et0_mm_day: float
    rh_pct: float | None
    air_temp_c: float | None
    rain_last_6h_mm: float = 0.0
    rain_forecast_24h_mm: float = 0.0
    irrigation_last_6h_mm: float = 0.0
    application_rate_mm_h: float = 8.0
    application_efficiency: float = 0.75
    pump_status: str = "OPERATIONAL"
    comm_status: str = "ONLINE"
    crop: WheatParameters = field(default_factory=WheatParameters)
    last_irrigation_at: datetime | None = None
    last_irrigation_depth_mm: float | None = None


@dataclass
class Recommendation:
    plot_id: int | None
    status: str
    as_of: datetime
    growth_stage: str
    zadoks: int
    das: float
    soil_moisture_vwc_pct: float | None
    threshold_vwc_pct: float
    monitor_vwc_pct: float
    field_capacity_vwc_pct: float
    wilting_point_vwc_pct: float
    root_depth_m: float
    taw_mm: float
    raw_mm: float
    depletion_mm: float | None
    depletion_fraction_p: float
    kc: float
    et0_mm_day: float
    etc_mm_day: float
    ks: float | None
    rh_pct: float | None
    air_temp_c: float | None
    vpd_kpa: float | None
    atmospheric_demand: str
    effective_rain_expected_mm: float
    net_irrigation_mm: float
    gross_irrigation_mm: float
    irrigation_volume_m3: float
    duration_min: float
    duration_capped: bool
    next_monitoring_at: datetime
    last_irrigation_at: datetime | None
    last_irrigation_depth_mm: float | None
    sensor_issues: list[str]
    rationale: list[str]
    latest_reading_vwc_pct: float | None = None
    engine_version: str = ENGINE_VERSION

    def to_dict(self) -> dict:
        d = asdict(self)
        for k in ("as_of", "next_monitoring_at", "last_irrigation_at"):
            if d[k] is not None:
                d[k] = d[k].isoformat()
        return d


def assess_sensor(readings: list[SensorReading], now: datetime, saturation: float,
                  cfg: EngineConfig, wetting_event: bool = False) -> SensorAssessment:
    """Validate a soil-moisture series (most recent last)."""
    if not readings:
        return SensorAssessment(False, ["NO_DATA: no soil moisture observations"])
    readings = sorted(readings, key=lambda r: r.observed_at)
    issues: list[str] = []
    valid_vals = [r for r in readings if r.vwc_pct is not None and r.quality_flag in ("VALID", "INTERPOLATED")]
    latest = readings[-1]
    age_h = (now - latest.observed_at).total_seconds() / 3600.0
    if age_h > cfg.max_sensor_age_hours:
        issues.append(f"STALE: last observation {age_h:.1f} h old (limit {cfg.max_sensor_age_hours} h)")
    window_24h = [r for r in readings if (now - r.observed_at) <= timedelta(hours=24)]
    if window_24h:
        missing = sum(1 for r in window_24h if r.vwc_pct is None or r.quality_flag == "MISSING")
        if missing / len(window_24h) > cfg.max_missing_fraction_24h:
            issues.append(f"MISSING: {missing}/{len(window_24h)} readings missing in last 24 h")
    if latest.vwc_pct is None:
        issues.append("MISSING: latest reading has no soil moisture value")
    else:
        if latest.vwc_pct < 1.0 or latest.vwc_pct > min(100.0, saturation * 100 + 5):
            issues.append(f"OUT_OF_RANGE: {latest.vwc_pct:.1f} % outside physical limits")
        if latest.quality_flag not in ("VALID", "INTERPOLATED"):
            issues.append(f"FLAGGED: latest reading flagged {latest.quality_flag}")
    recent = [r.vwc_pct for r in valid_vals[-cfg.stuck_window:]]
    if len(recent) >= cfg.stuck_window and (max(recent) - min(recent)) <= cfg.stuck_tolerance_pct:
        issues.append(f"STUCK: last {cfg.stuck_window} readings constant at {recent[-1]:.2f} %")
    if len(valid_vals) >= 7 and latest.vwc_pct is not None and not wetting_event:
        prev = [r.vwc_pct for r in valid_vals[-7:-1]]
        med = statistics.median(prev)
        if abs(latest.vwc_pct - med) > cfg.spike_threshold_pct:
            issues.append(f"INCONSISTENT: jump of {latest.vwc_pct - med:+.1f} %-points without rain or irrigation")
    vwc = latest.vwc_pct if latest.vwc_pct is not None else None
    return SensorAssessment(valid=not issues, issues=issues, latest_vwc_pct=vwc,
                            latest_observed_at=latest.observed_at, age_hours=age_h)


def atmospheric_demand_class(vpd_kpa: float | None) -> str:
    if vpd_kpa is None:
        return "UNKNOWN"
    if vpd_kpa < 0.6:
        return "LOW"
    if vpd_kpa < 1.5:
        return "MODERATE"
    if vpd_kpa < 2.5:
        return "HIGH"
    return "VERY HIGH"


def evaluate_plot(inp: PlotInputs, now: datetime | None = None,
                  cfg: EngineConfig | None = None) -> Recommendation:
    cfg = cfg or EngineConfig()
    now = now or datetime.now(timezone.utc)
    crop = inp.crop
    fc, wp = inp.field_capacity, inp.wilting_point
    if not (0 < wp < fc < 1):
        raise ValueError("Require 0 < wilting point < field capacity < 1 (m3/m3)")

    zr = crop.root_depth(inp.das)
    kc = crop.kc(inp.das)
    etc = kc * inp.et0_mm_day
    p = crop.depletion_fraction(etc)
    taw = 1000.0 * (fc - wp) * zr
    raw = p * taw
    theta_threshold = fc - raw / (1000.0 * zr)
    theta_monitor = fc - cfg.monitor_fraction * raw / (1000.0 * zr)
    stage, zadoks = crop.growth_stage(inp.das)

    vpd = vapour_pressure_deficit(inp.air_temp_c, inp.rh_pct) if (
        inp.air_temp_c is not None and inp.rh_pct is not None) else None
    demand = atmospheric_demand_class(vpd)
    pe_expected = effective_rainfall_daily(inp.rain_forecast_24h_mm) + inp.rain_last_6h_mm * 0.8
    wetting = inp.rain_last_6h_mm >= 2.0 or inp.irrigation_last_6h_mm > 0
    sensor = assess_sensor(inp.readings, now, inp.saturation, cfg, wetting_event=wetting)
    rationale: list[str] = []

    depletion = None
    ks = None
    theta = None
    if sensor.valid and sensor.latest_vwc_pct is not None:
        theta = sensor.latest_vwc_pct / 100.0
        depletion = max(0.0, 1000.0 * (fc - theta) * zr)
        ks = 1.0 if depletion <= raw else max(0.0, (taw - depletion) / ((1 - p) * taw))

    net = gross = 0.0
    status: IrrigationStatus
    infra_fault = inp.pump_status not in ("OPERATIONAL", "IDLE", "RUNNING") or inp.comm_status != "ONLINE"
    if infra_fault:
        status = IrrigationStatus.SYSTEM_ERROR
        rationale.append(f"Irrigation infrastructure not available (pump={inp.pump_status}, communication={inp.comm_status}); "
                         "automatic irrigation blocked until the fault is cleared.")
        if not sensor.valid:
            rationale.append("Soil moisture sensor also reports issues: " + "; ".join(sensor.issues))
    elif not sensor.valid:
        status = IrrigationStatus.SENSOR_WARNING
        rationale.append("Soil moisture observations failed validation: " + "; ".join(sensor.issues) +
                         ". Decision withheld; humidity is NOT used as a substitute for root-zone soil moisture. "
                         "Inspect the sensor or take a manual reading.")
    else:
        assert depletion is not None
        rationale.append(f"Root-zone depletion Dr = 1000 x ({fc:.3f} - {theta:.3f}) x {zr:.2f} m = {depletion:.1f} mm; "
                         f"TAW = {taw:.1f} mm, RAW = p x TAW = {p:.2f} x {taw:.1f} = {raw:.1f} mm.")
        if depletion >= raw:
            if pe_expected >= cfg.min_rain_for_delay_mm and depletion - pe_expected < raw:
                status = IrrigationStatus.RAINFALL_DELAY
                rationale.append(f"Management threshold reached but expected effective rainfall {pe_expected:.1f} mm "
                                 f"brings depletion back below RAW; irrigation postponed and re-checked.")
            else:
                status = IrrigationStatus.IRRIGATION_REQUIRED
                net = max(0.0, depletion - pe_expected)
                gross = net / max(inp.application_efficiency, 0.05)
                rationale.append(f"Dr >= RAW: refill to field capacity. Net requirement {net:.1f} mm "
                                 f"(after {pe_expected:.1f} mm expected effective rain); gross = net / Ea "
                                 f"({inp.application_efficiency:.2f}) = {gross:.1f} mm.")
        elif depletion >= cfg.monitor_fraction * raw:
            status = IrrigationStatus.MONITOR
            rationale.append(f"Depletion is {depletion / raw * 100:.0f} % of RAW: approaching the irrigation threshold.")
        else:
            status = IrrigationStatus.NORMAL
            rationale.append(f"Soil water adequate: depletion is {depletion / raw * 100:.0f} % of RAW.")
    if vpd is not None:
        rationale.append(f"Atmospheric demand {demand} (VPD {vpd:.2f} kPa, RH {inp.rh_pct:.0f} %); "
                         f"ETc = Kc x ETo = {kc:.2f} x {inp.et0_mm_day:.2f} = {etc:.2f} mm/day.")

    duration = gross / max(inp.application_rate_mm_h, 0.1) * 60.0
    capped = duration > cfg.max_irrigation_duration_min
    if capped:
        rationale.append(f"Duration {duration:.0f} min exceeds the {cfg.max_irrigation_duration_min:.0f} min safety "
                         "limit; split into multiple irrigation sets.")
        duration = cfg.max_irrigation_duration_min
    volume = gross * inp.area_ha * 10.0  # 1 mm over 1 ha = 10 m3

    # next monitoring time
    etc_h = max(etc / 24.0, 0.01)
    if status == IrrigationStatus.NORMAL:
        hours = (cfg.monitor_fraction * raw - depletion) / etc_h
    elif status == IrrigationStatus.MONITOR:
        hours = min(6.0, (raw - depletion) / etc_h)
        if demand in ("HIGH", "VERY HIGH"):
            hours = min(hours, 3.0)
    elif status == IrrigationStatus.IRRIGATION_REQUIRED:
        hours = duration / 60.0 + 2.0
    elif status == IrrigationStatus.RAINFALL_DELAY:
        hours = 12.0
    else:
        hours = cfg.min_monitoring_interval_h
    hours = max(cfg.min_monitoring_interval_h, min(cfg.max_monitoring_interval_h, hours))

    return Recommendation(
        plot_id=inp.plot_id, status=status.value, as_of=now, growth_stage=stage, zadoks=zadoks,
        das=round(inp.das, 1), soil_moisture_vwc_pct=None if theta is None else round(theta * 100, 2),
        threshold_vwc_pct=round(theta_threshold * 100, 2), monitor_vwc_pct=round(theta_monitor * 100, 2),
        field_capacity_vwc_pct=round(fc * 100, 2), wilting_point_vwc_pct=round(wp * 100, 2),
        root_depth_m=round(zr, 3), taw_mm=round(taw, 2), raw_mm=round(raw, 2),
        depletion_mm=None if depletion is None else round(depletion, 2), depletion_fraction_p=round(p, 3),
        kc=round(kc, 3), et0_mm_day=round(inp.et0_mm_day, 2), etc_mm_day=round(etc, 2),
        ks=None if ks is None else round(ks, 3), rh_pct=inp.rh_pct, air_temp_c=inp.air_temp_c,
        vpd_kpa=None if vpd is None else round(vpd, 3), atmospheric_demand=demand,
        effective_rain_expected_mm=round(pe_expected, 2), net_irrigation_mm=round(net, 2),
        gross_irrigation_mm=round(gross, 2), irrigation_volume_m3=round(volume, 1),
        duration_min=round(duration, 1), duration_capped=capped,
        next_monitoring_at=now + timedelta(hours=hours), last_irrigation_at=inp.last_irrigation_at,
        last_irrigation_depth_mm=inp.last_irrigation_depth_mm, sensor_issues=sensor.issues, rationale=rationale,
        latest_reading_vwc_pct=sensor.latest_vwc_pct,
    )


@dataclass
class WaterBalanceState:
    """Daily FAO-56 root-zone water balance (Eq. 85) used by the simulator."""
    depletion_mm: float

    def step(self, *, rain_mm: float, irrigation_mm: float, etc_mm: float, taw: float, raw: float,
             p: float) -> tuple[float, float, float]:
        """Advance one day. Returns (ks, actual ET, deep percolation)."""
        ks = 1.0 if self.depletion_mm <= raw else max(0.0, (taw - self.depletion_mm) / ((1 - p) * taw))
        eta = ks * etc_mm
        pe = effective_rainfall_daily(rain_mm)
        d = self.depletion_mm - pe - irrigation_mm + eta
        dp = 0.0
        if d < 0:
            dp = -d
            d = 0.0
        self.depletion_mm = min(d, taw)
        return ks, eta, dp
