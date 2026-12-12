"""FAO-56 reference evapotranspiration checks against the worked examples in
Allen et al. (1998), Irrigation and Drainage Paper 56."""
import pytest

from app.engines import et0


def test_atmospheric_pressure_example2():
    # Example 2: z = 1800 m -> P = 81.8 kPa, gamma = 0.054 kPa/C
    p = et0.atmospheric_pressure(1800)
    assert p == pytest.approx(81.8, abs=0.1)
    assert et0.psychrometric_constant(p) == pytest.approx(0.054, abs=0.001)


def test_saturation_vapour_pressure_example3():
    # Example 3: Tmax 24.5, Tmin 15 -> es = 2.39 kPa
    assert et0.mean_saturation_vapour_pressure(15.0, 24.5) == pytest.approx(2.39, abs=0.01)


def test_extraterrestrial_radiation_example8():
    # Example 8: 20 S on 3 September (J = 246) -> Ra = 32.2 MJ m-2 d-1
    assert et0.extraterrestrial_radiation(-20.0, 246) == pytest.approx(32.2, abs=0.1)


def test_penman_monteith_example18_brussels():
    # Example 18: Brussels, 6 July, ETo = 3.9 mm/day
    r = et0.penman_monteith_daily(tmin_c=12.3, tmax_c=21.5, rs_mj_m2=22.07, u2_ms=2.078,
                                  latitude_deg=50.8, elevation_m=100, day_of_year=187,
                                  rh_min=63, rh_max=84)
    assert r.ra == pytest.approx(41.09, abs=0.1)
    assert r.et0_mm == pytest.approx(3.9, abs=0.1)


def test_wind_speed_adjustment():
    # Example 14: 3.2 m/s at 10 m -> 2.4 m/s at 2 m
    assert et0.wind_speed_2m(3.2, 10) == pytest.approx(2.4, abs=0.05)


def test_effective_rainfall_rule():
    assert et0.effective_rainfall_daily(4.0) == 0.0
    assert et0.effective_rainfall_daily(15.0) == pytest.approx(8.0)


def test_tmax_below_tmin_rejected():
    with pytest.raises(ValueError):
        et0.penman_monteith_daily(tmin_c=20, tmax_c=10, rs_mj_m2=20, u2_ms=2, latitude_deg=8,
                                  elevation_m=2000, day_of_year=300, rh_mean=50)
