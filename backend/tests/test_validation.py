from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd

from app.ingestion.validation import (detect_spikes, detect_stuck, fill_short_gaps,
                                      synchronise_timestamp, validate_payload)

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)


def test_valid_payload():
    v = validate_payload({"station_code": "BSH-F1-P1-SN", "timestamp": "2026-12-10T11:58:00Z",
                          "soil_moisture": 31.2, "temperature": 21.0, "relative_humidity": 50}, NOW, 15)
    assert v.accepted and v.flags["vwc_pct"] == "VALID"
    assert v.observed_at == datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)  # snapped to 15 min grid


def test_out_of_range_and_missing_flags():
    v = validate_payload({"station_code": "X", "timestamp": NOW.isoformat(), "soil_moisture": 140,
                          "temperature": None}, NOW)
    assert v.flags["vwc_pct"] == "OUT_OF_RANGE"
    assert v.flags["air_temp_c"] == "MISSING"


def test_rejects_future_and_empty():
    v = validate_payload({"station_code": "X", "timestamp": (NOW + timedelta(hours=2)).isoformat(),
                          "soil_moisture": 30}, NOW)
    assert not v.accepted
    v = validate_payload({"station_code": "X", "timestamp": NOW.isoformat()}, NOW)
    assert not v.accepted
    v = validate_payload({"timestamp": NOW.isoformat(), "soil_moisture": 30}, NOW)
    assert not v.accepted


def test_status_marks_suspect():
    v = validate_payload({"station_code": "X", "timestamp": NOW.isoformat(), "soil_moisture": 30,
                          "status": "LOW_BATTERY"}, NOW)
    assert v.flags["vwc_pct"] == "SUSPECT"


def test_epoch_timestamp():
    assert synchronise_timestamp(0) == datetime(1970, 1, 1, tzinfo=timezone.utc)


def test_stuck_and_spike_detection():
    s = pd.Series([30.0] * 20)
    assert detect_stuck(s).iloc[-1]
    s2 = pd.Series([30, 30.2, 29.9, 30.1, 30.0, 29.8, 30.1, 45, 30.0])
    assert detect_spikes(s2).iloc[7]


def test_fill_short_gaps_only():
    t = pd.date_range("2026-12-01", periods=12, freq="h", tz="UTC")
    v = np.array([30, 30.5, np.nan, 31.5, 32, np.nan, np.nan, np.nan, np.nan, np.nan, 33, 33.5])
    out = fill_short_gaps(pd.DataFrame({"observed_at": t, "vwc_pct": v}))
    filled = out.set_index("observed_at")["vwc_pct"]
    assert filled.iloc[2] == 31.0  # 1-h gap interpolated
    assert np.isnan(filled.iloc[6])  # 5-h gap left missing
