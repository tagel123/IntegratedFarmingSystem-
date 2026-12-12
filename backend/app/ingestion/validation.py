"""Sensor data validation, timestamp synchronisation and missing-value handling.

Used by the MQTT ingestion service, the HTTP ingestion endpoint, the upload
pipeline and the synthetic generator, so every path applies identical rules.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

import pandas as pd

# Physical plausibility limits
LIMITS = {
    "vwc_pct": (1.0, 65.0),
    "soil_temp_c": (-5.0, 55.0),
    "relative_humidity_pct": (0.0, 100.0),
    "air_temp_c": (-15.0, 50.0),
    "rainfall_mm": (0.0, 150.0),   # per reading interval
}
MAX_FUTURE_SKEW = timedelta(minutes=10)


@dataclass
class ValidatedReading:
    station_code: str
    observed_at: datetime
    values: dict
    flags: dict = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    data_source: str = "IOT_LIVE"

    @property
    def accepted(self) -> bool:
        return not self.errors


def _num(v):
    if v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(f) or math.isinf(f) else f


def synchronise_timestamp(ts, interval_minutes: int | None = None) -> datetime:
    """Parse to UTC and optionally snap to the nominal sampling grid."""
    if isinstance(ts, (int, float)):
        dt = datetime.fromtimestamp(float(ts), tz=timezone.utc)
    elif isinstance(ts, datetime):
        dt = ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
    else:
        dt = pd.Timestamp(ts).to_pydatetime()
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
    dt = dt.astimezone(timezone.utc)
    if interval_minutes:
        step = interval_minutes * 60
        epoch = dt.timestamp()
        dt = datetime.fromtimestamp(round(epoch / step) * step, tz=timezone.utc)
    return dt


def flag_value(name: str, value) -> tuple[float | None, str]:
    v = _num(value)
    if v is None:
        return None, "MISSING"
    lo, hi = LIMITS.get(name, (-math.inf, math.inf))
    if v < lo or v > hi:
        return v, "OUT_OF_RANGE"
    return v, "VALID"


def validate_payload(payload: dict, now: datetime | None = None, interval_minutes: int | None = None) -> ValidatedReading:
    """Validate a telemetry payload (MQTT JSON or HTTP body).

    Expected keys: station_code (or sensor_id), timestamp, soil_moisture (VWC %),
    soil_temp, relative_humidity, temperature, rainfall, status, data_source.
    """
    now = now or datetime.now(timezone.utc)
    errors: list[str] = []
    code = str(payload.get("station_code") or payload.get("sensor_id") or "").strip()
    if not code:
        errors.append("station_code/sensor_id missing")
    try:
        ts = synchronise_timestamp(payload.get("timestamp") or payload.get("observed_at"), interval_minutes)
    except Exception:  # noqa: BLE001
        ts = now
        errors.append("timestamp missing or unparseable")
    if ts - now > MAX_FUTURE_SKEW:
        errors.append(f"timestamp {ts.isoformat()} is in the future")
    mapping = {
        "vwc_pct": payload.get("soil_moisture", payload.get("vwc_pct")),
        "soil_temp_c": payload.get("soil_temp", payload.get("soil_temp_c")),
        "relative_humidity_pct": payload.get("relative_humidity", payload.get("relative_humidity_pct")),
        "air_temp_c": payload.get("temperature", payload.get("air_temp_c")),
        "rainfall_mm": payload.get("rainfall", payload.get("rainfall_mm")),
    }
    values, flags = {}, {}
    for k, raw in mapping.items():
        v, f = flag_value(k, raw)
        values[k] = v
        flags[k] = f
    if all(f == "MISSING" for f in flags.values()):
        errors.append("payload contains no measurements")
    status = str(payload.get("status") or payload.get("sensor_status") or "OK").upper()
    values["sensor_status"] = status
    if status not in ("OK", "ACTIVE") and flags["vwc_pct"] == "VALID":
        flags["vwc_pct"] = "SUSPECT"
    source = str(payload.get("data_source") or "IOT_LIVE").upper()
    if source not in ("IOT_LIVE", "SIMULATED", "SYNTHETIC", "FIELD", "UPLOAD"):
        source = "IOT_LIVE"
    return ValidatedReading(code, ts, values, flags, errors, source)


def detect_stuck(series: pd.Series, window: int = 12, tol: float = 0.02) -> pd.Series:
    roll = series.rolling(window, min_periods=window)
    return (roll.max() - roll.min()) <= tol


def detect_spikes(series: pd.Series, threshold: float = 8.0, window: int = 7) -> pd.Series:
    med = series.rolling(window, center=True, min_periods=3).median()
    return (series - med).abs() > threshold


def fill_short_gaps(df: pd.DataFrame, value_col: str = "vwc_pct", time_col: str = "observed_at",
                    freq: str = "1h", max_gap: int = 3) -> pd.DataFrame:
    """Resample to a regular grid and linearly interpolate gaps of <= max_gap steps.

    Interpolated values are flagged INTERPOLATED; longer gaps stay MISSING
    (never fabricated)."""
    if df.empty:
        return df
    d = df.copy()
    d[time_col] = pd.to_datetime(d[time_col], utc=True)
    d = d.set_index(time_col).sort_index()
    d = d[~d.index.duplicated(keep="last")]
    grid = d.resample(freq).asfreq()
    if "quality_flag" not in grid:
        grid["quality_flag"] = "VALID"
    bad = grid["quality_flag"].isin(["OUT_OF_RANGE", "STUCK", "SPIKE"])
    grid.loc[bad, value_col] = float("nan")
    missing = grid[value_col].isna()
    run_id = (missing != missing.shift()).cumsum()
    run_len = missing.groupby(run_id).transform("sum")
    short = missing & (run_len <= max_gap)
    interp = grid[value_col].interpolate(method="time", limit_area="inside")
    interp[missing & ~short] = float("nan")
    filled = missing & interp.notna()
    grid[value_col] = interp
    grid.loc[filled, "quality_flag"] = "INTERPOLATED"
    grid.loc[grid[value_col].isna() & ~bad, "quality_flag"] = "MISSING"
    return grid.reset_index()
