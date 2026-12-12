"""FAO-56 Penman-Monteith reference evapotranspiration (ETo).

All equations follow Allen, R.G., Pereira, L.S., Raes, D., Smith, M. (1998).
"Crop evapotranspiration - Guidelines for computing crop water requirements",
FAO Irrigation and Drainage Paper 56 (referred to as FAO-56). Equation numbers
in comments refer to that document.

Relative humidity enters ETo through the actual vapour pressure (ea) and thus the
vapour pressure deficit (es - ea): it modulates *atmospheric demand* only. It is
never used as a proxy for root-zone soil moisture.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

SOLAR_CONSTANT = 0.0820  # MJ m-2 min-1
STEFAN_BOLTZMANN = 4.903e-9  # MJ K-4 m-2 day-1


def atmospheric_pressure(elevation_m: float) -> float:
    """Eq. 7: atmospheric pressure (kPa) from elevation (m)."""
    return 101.3 * ((293.0 - 0.0065 * elevation_m) / 293.0) ** 5.26


def psychrometric_constant(pressure_kpa: float) -> float:
    """Eq. 8: psychrometric constant gamma (kPa / degC)."""
    return 0.665e-3 * pressure_kpa


def saturation_vapour_pressure(t_c: float) -> float:
    """Eq. 11: saturation vapour pressure e°(T) (kPa)."""
    return 0.6108 * math.exp(17.27 * t_c / (t_c + 237.3))


def slope_vapour_pressure_curve(t_c: float) -> float:
    """Eq. 13: slope of saturation vapour pressure curve Delta (kPa / degC)."""
    return 4098.0 * saturation_vapour_pressure(t_c) / (t_c + 237.3) ** 2


def mean_saturation_vapour_pressure(tmin_c: float, tmax_c: float) -> float:
    """Eq. 12."""
    return (saturation_vapour_pressure(tmax_c) + saturation_vapour_pressure(tmin_c)) / 2.0


def actual_vapour_pressure(tmin_c: float, tmax_c: float, rh_min: float | None = None,
                           rh_max: float | None = None, rh_mean: float | None = None) -> float:
    """Eq. 17 (RHmax and RHmin) or Eq. 19 (RHmean) for actual vapour pressure ea (kPa)."""
    if rh_min is not None and rh_max is not None:
        return (saturation_vapour_pressure(tmin_c) * rh_max / 100.0
                + saturation_vapour_pressure(tmax_c) * rh_min / 100.0) / 2.0
    if rh_mean is None:
        raise ValueError("Relative humidity is required")
    return rh_mean / 100.0 * mean_saturation_vapour_pressure(tmin_c, tmax_c)


def vapour_pressure_deficit(t_c: float, rh_pct: float) -> float:
    """Instantaneous VPD (kPa) from air temperature and relative humidity."""
    es = saturation_vapour_pressure(t_c)
    return max(0.0, es * (1.0 - rh_pct / 100.0))


def extraterrestrial_radiation(latitude_deg: float, day_of_year: int) -> float:
    """Eq. 21: daily extraterrestrial radiation Ra (MJ m-2 day-1)."""
    phi = math.radians(latitude_deg)
    dr = 1 + 0.033 * math.cos(2 * math.pi / 365 * day_of_year)  # Eq. 23
    delta = 0.409 * math.sin(2 * math.pi / 365 * day_of_year - 1.39)  # Eq. 24
    ws = math.acos(max(-1.0, min(1.0, -math.tan(phi) * math.tan(delta))))  # Eq. 25
    return (24 * 60 / math.pi) * SOLAR_CONSTANT * dr * (
        ws * math.sin(phi) * math.sin(delta) + math.cos(phi) * math.cos(delta) * math.sin(ws)
    )


def clear_sky_radiation(ra: float, elevation_m: float) -> float:
    """Eq. 37: clear-sky solar radiation Rso."""
    return (0.75 + 2e-5 * elevation_m) * ra


def net_longwave_radiation(tmin_c: float, tmax_c: float, ea: float, rs: float, rso: float) -> float:
    """Eq. 39: net outgoing longwave radiation Rnl (MJ m-2 day-1)."""
    tmax_k4 = (tmax_c + 273.16) ** 4
    tmin_k4 = (tmin_c + 273.16) ** 4
    ratio = min(1.0, rs / rso) if rso > 0 else 0.5
    return STEFAN_BOLTZMANN * (tmax_k4 + tmin_k4) / 2 * (0.34 - 0.14 * math.sqrt(max(ea, 0.0))) * (1.35 * ratio - 0.35)


def wind_speed_2m(uz: float, z_m: float) -> float:
    """Eq. 47: convert wind speed measured at height z to 2 m."""
    return uz * 4.87 / math.log(67.8 * z_m - 5.42)


@dataclass
class ET0Result:
    et0_mm: float
    rn: float
    ra: float
    rso: float
    es: float
    ea: float
    vpd_kpa: float
    delta: float
    gamma: float


def penman_monteith_daily(*, tmin_c: float, tmax_c: float, rs_mj_m2: float, u2_ms: float,
                          latitude_deg: float, elevation_m: float, day_of_year: int,
                          rh_min: float | None = None, rh_max: float | None = None,
                          rh_mean: float | None = None, albedo: float = 0.23,
                          soil_heat_flux: float = 0.0) -> ET0Result:
    """Eq. 6: FAO-56 Penman-Monteith daily reference ET (mm/day)."""
    if tmax_c < tmin_c:
        raise ValueError("tmax must be >= tmin")
    tmean = (tmax_c + tmin_c) / 2.0
    p = atmospheric_pressure(elevation_m)
    gamma = psychrometric_constant(p)
    delta = slope_vapour_pressure_curve(tmean)
    es = mean_saturation_vapour_pressure(tmin_c, tmax_c)
    ea = actual_vapour_pressure(tmin_c, tmax_c, rh_min, rh_max, rh_mean)
    ra = extraterrestrial_radiation(latitude_deg, day_of_year)
    rso = clear_sky_radiation(ra, elevation_m)
    rns = (1 - albedo) * rs_mj_m2  # Eq. 38
    rnl = net_longwave_radiation(tmin_c, tmax_c, ea, rs_mj_m2, rso)
    rn = rns - rnl  # Eq. 40
    num = 0.408 * delta * (rn - soil_heat_flux) + gamma * (900.0 / (tmean + 273.0)) * u2_ms * (es - ea)
    den = delta + gamma * (1 + 0.34 * u2_ms)
    et0 = max(0.0, num / den)
    return ET0Result(et0_mm=et0, rn=rn, ra=ra, rso=rso, es=es, ea=ea, vpd_kpa=max(0.0, es - ea),
                     delta=delta, gamma=gamma)


def hargreaves(tmin_c: float, tmax_c: float, ra: float) -> float:
    """Eq. 52: Hargreaves ETo fallback when radiation/humidity/wind are missing."""
    tmean = (tmax_c + tmin_c) / 2
    return max(0.0, 0.0023 * (tmean + 17.8) * math.sqrt(max(tmax_c - tmin_c, 0.0)) * ra * 0.408)


def effective_rainfall_daily(rain_mm: float) -> float:
    """Simple daily effective rainfall used for irrigation planning.

    Rain below 5 mm is assumed lost to interception/evaporation; 80 % of the
    remainder is counted as effective (a USDA-SCS-like simplification documented
    in docs/scientific-methods.md). Replace with a site-calibrated method when
    field data become available.
    """
    if rain_mm <= 5.0:
        return 0.0
    return 0.8 * (rain_mm - 5.0)
