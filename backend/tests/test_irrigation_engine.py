"""Irrigation decision engine: formulas, the six statuses and safety rules."""
from datetime import datetime, timedelta, timezone

import pytest

from app.engines.crop import WheatParameters
from app.engines.irrigation import (EngineConfig, IrrigationStatus, PlotInputs, SensorReading,
                                    assess_sensor, evaluate_plot)

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)


def series(vwc: float, hours: int = 24, stuck: bool = False) -> list[SensorReading]:
    out = []
    for i in range(hours):
        jitter = 0.0 if stuck else ((i * 7) % 5 - 2) * 0.08
        out.append(SensorReading(NOW - timedelta(hours=hours - 1 - i), round(vwc + jitter, 3)))
    return out


def inputs(vwc=34.0, **kw) -> PlotInputs:
    base = dict(plot_id=1, area_ha=1.0, field_capacity=0.36, wilting_point=0.18, saturation=0.48,
                das=60, readings=series(vwc), et0_mm_day=4.0, rh_pct=55.0, air_temp_c=22.0)
    base.update(kw)
    return PlotInputs(**base)


def test_formulas_taw_raw_threshold():
    r = evaluate_plot(inputs(34.0), NOW)
    # Zr = 1.0 m at DAS 60, Kc = 1.15, ETc = 4.6, p = 0.55 + 0.04(5-4.6) = 0.566
    assert r.root_depth_m == pytest.approx(1.0)
    assert r.kc == pytest.approx(1.15)
    assert r.etc_mm_day == pytest.approx(4.6)
    assert r.depletion_fraction_p == pytest.approx(0.566, abs=1e-3)
    assert r.taw_mm == pytest.approx(180.0)
    assert r.raw_mm == pytest.approx(0.566 * 180, abs=0.1)
    assert r.threshold_vwc_pct == pytest.approx(36 - 0.566 * 18, abs=0.05)


@pytest.mark.parametrize("vwc,expected", [(34.0, "NORMAL"), (27.0, "MONITOR"), (24.0, "IRRIGATION REQUIRED")])
def test_status_from_soil_moisture(vwc, expected):
    assert evaluate_plot(inputs(vwc), NOW).status == expected


def test_irrigation_amounts():
    r = evaluate_plot(inputs(24.0, application_efficiency=0.75, application_rate_mm_h=8.0), NOW)
    assert r.depletion_mm == pytest.approx(120.0, abs=1.0)
    assert r.net_irrigation_mm == pytest.approx(r.depletion_mm, abs=0.1)
    assert r.gross_irrigation_mm == pytest.approx(r.net_irrigation_mm / 0.75, abs=0.1)
    assert r.irrigation_volume_m3 == pytest.approx(r.gross_irrigation_mm * 10, abs=1)
    assert r.duration_min == 240.0 and r.duration_capped  # 160 mm / 8 mm/h = 20 h -> capped


def test_rainfall_delay():
    r = evaluate_plot(inputs(24.0, rain_forecast_24h_mm=30.0), NOW)
    assert r.status == IrrigationStatus.RAINFALL_DELAY.value
    assert r.gross_irrigation_mm == 0


def test_stuck_sensor_gives_warning_without_depletion():
    r = evaluate_plot(inputs(24.0, readings=series(24.0, stuck=True)), NOW)
    assert r.status == "SENSOR WARNING"
    assert r.depletion_mm is None and r.gross_irrigation_mm == 0
    assert any(i.startswith("STUCK") for i in r.sensor_issues)


def test_humidity_is_not_used_as_soil_moisture():
    # very dry air but no soil-moisture data: the engine must not irrigate
    r = evaluate_plot(inputs(readings=[], rh_pct=15.0, air_temp_c=30.0), NOW)
    assert r.status == "SENSOR WARNING"
    assert r.soil_moisture_vwc_pct is None and r.gross_irrigation_mm == 0
    assert any("humidity is NOT used" in s for s in r.rationale)


def test_stale_and_out_of_range():
    stale = [SensorReading(NOW - timedelta(hours=10 + i), 30.0 + i * 0.1) for i in range(5)]
    a = assess_sensor(stale, NOW, 0.48, EngineConfig())
    assert not a.valid and any(i.startswith("STALE") for i in a.issues)
    bad = series(30.0)[:-1] + [SensorReading(NOW, 99.0)]
    a = assess_sensor(bad, NOW, 0.48, EngineConfig())
    assert any(i.startswith("OUT_OF_RANGE") for i in a.issues)


def test_spike_allowed_after_irrigation():
    rs = series(25.0)[:-1] + [SensorReading(NOW, 35.0)]
    assert any("INCONSISTENT" in i for i in assess_sensor(rs, NOW, 0.48, EngineConfig()).issues)
    assert assess_sensor(rs, NOW, 0.48, EngineConfig(), wetting_event=True).valid


def test_system_error_has_priority():
    r = evaluate_plot(inputs(24.0, pump_status="FAULT"), NOW)
    assert r.status == "SYSTEM ERROR" and r.gross_irrigation_mm == 0
    r = evaluate_plot(inputs(24.0, comm_status="OFFLINE"), NOW)
    assert r.status == "SYSTEM ERROR"


def test_next_monitoring_bounds():
    for v in (34.0, 27.0, 24.0):
        r = evaluate_plot(inputs(v), NOW)
        h = (r.next_monitoring_at - NOW).total_seconds() / 3600
        assert 1.0 <= h <= 24.0


def test_invalid_soil_parameters():
    with pytest.raises(ValueError):
        evaluate_plot(inputs(field_capacity=0.15, wilting_point=0.2), NOW)


def test_crop_curve():
    c = WheatParameters()
    assert c.kc(0) == pytest.approx(0.4)
    assert c.kc(35) == pytest.approx(0.4 + 15 / 30 * 0.75)
    assert c.kc(130) == pytest.approx(0.30)
    assert c.root_depth(0) == pytest.approx(0.3)
    assert c.depletion_fraction(10) == pytest.approx(0.35)
    assert 0.1 <= c.depletion_fraction(30) <= 0.8
