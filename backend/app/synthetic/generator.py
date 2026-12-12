"""Synthetic demonstration data generator (Module Nine).

Produces a coherent, reproducible (fixed seeds) dataset for Bishoftu, Ambo and
Asella Agricultural Research Center:

* farm / plot boundaries, sensor stations and irrigation networks (UTM 37N -> WGS 84)
* soil properties (texture-driven hydraulic properties via Saxton & Rawls 2006)
* daily + hourly weather with FAO-56 Penman-Monteith ETo
* an hourly FAO-56 root-zone water balance per plot, closed-loop with the
  irrigation decision engine (farms respond with different delays/deficits)
* hourly soil-node telemetry with realistic noise and injected sensor faults
* crop growth (LAI, canopy cover, disease) responding to N, pH, SOM and water stress
* 4-band multispectral reflectance (Green, Red, Red-Edge, NIR) responding to canopy
  and chlorophyll, rendered as Sentinel-2-like and UAV-like GeoTIFFs
* historical plot-season training samples (2019/20-2025/26) and harvested yields

EVERYTHING produced here is SYNTHETIC DEMONSTRATION DATA. Nothing represents real
measurements, real parcels or real sensors.
"""
from __future__ import annotations

import json
import math
import zlib
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
from pyproj import Transformer
from scipy.ndimage import gaussian_filter, zoom
from shapely import affinity
from shapely.geometry import LineString, Point, Polygon, box, mapping
from shapely.ops import transform as shp_transform

from ..engines.crop import WheatParameters
from ..engines.et0 import effective_rainfall_daily, extraterrestrial_radiation, penman_monteith_daily, saturation_vapour_pressure
from ..ingestion.validation import flag_value
from ..remote_sensing.features import extract_plot_features, flat_features
from . import config as C

TO_WGS = Transformer.from_crs(C.UTM_EPSG, C.STORAGE_EPSG, always_xy=True)
TO_UTM = Transformer.from_crs(C.STORAGE_EPSG, C.UTM_EPSG, always_xy=True)


def stable_rng(*keys: int) -> np.random.Generator:
    return np.random.default_rng([C.MASTER_SEED, *keys])


def to_wgs(geom):
    return shp_transform(lambda x, y, z=None: TO_WGS.transform(x, y), geom)


# ---------------------------------------------------------------------------
# Soil physics
# ---------------------------------------------------------------------------
def saxton_rawls(sand: float, clay: float, om_pct: float) -> tuple[float, float, float]:
    """Saxton & Rawls (2006) pedotransfer: returns (theta_WP, theta_FC, theta_SAT) m3/m3."""
    S, Cc, OM = sand, clay, om_pct
    t1500t = -0.024 * S + 0.487 * Cc + 0.006 * OM + 0.005 * S * OM - 0.013 * Cc * OM + 0.068 * S * Cc + 0.031
    t1500 = t1500t + (0.14 * t1500t - 0.02)
    t33t = -0.251 * S + 0.195 * Cc + 0.011 * OM + 0.006 * S * OM - 0.027 * Cc * OM + 0.452 * S * Cc + 0.299
    t33 = t33t + (1.283 * t33t ** 2 - 0.374 * t33t - 0.015)
    ts33t = 0.278 * S + 0.034 * Cc + 0.022 * OM - 0.018 * S * OM - 0.027 * Cc * OM - 0.584 * S * Cc + 0.078
    ts33 = ts33t + (0.636 * ts33t - 0.107)
    tsat = t33 + ts33 - 0.097 * S + 0.043
    return float(t1500), float(t33), float(tsat)


def texture_class(sand: float, clay: float) -> str:
    """USDA texture triangle (fractions)."""
    s, c = sand * 100, clay * 100
    si = 100 - s - c
    if c >= 40 and si < 40 and s <= 45:
        return "Clay"
    if c >= 40 and si >= 40:
        return "Silty clay"
    if c >= 35 and s > 45:
        return "Sandy clay"
    if 27 <= c < 40 and s <= 20:
        return "Silty clay loam"
    if 27 <= c < 40 and 20 < s <= 45:
        return "Clay loam"
    if 20 <= c < 35 and si < 28 and s > 45:
        return "Sandy clay loam"
    if 7 <= c < 27 and 28 <= si < 50 and s <= 52:
        return "Loam"
    if si >= 50 and c < 27:
        return "Silt loam"
    return "Sandy loam"


# ---------------------------------------------------------------------------
# Data containers
# ---------------------------------------------------------------------------
@dataclass
class PlotDef:
    code: str
    farm_code: str
    loc_code: str
    number: int
    poly_utm: Polygon
    soil: dict
    elevation_m: float
    slope_pct: float
    heterogeneity: float
    gap_fraction: float
    sensor_xy: tuple[float, float]
    et_factor: float


@dataclass
class FarmDef:
    code: str
    loc_code: str
    name: str
    number: int
    poly_utm: Polygon
    management_type: str
    irrigation_system: str
    delay_days: int
    deficit_fraction: float
    n_rate_base: float
    plots: list[PlotDef] = field(default_factory=list)
    infrastructure: list[dict] = field(default_factory=list)


@dataclass
class LocationDef:
    cfg: dict
    center_utm: tuple[float, float]
    farms: list[FarmDef] = field(default_factory=list)
    weather_station_xy: tuple[float, float] = (0.0, 0.0)

    @property
    def code(self):
        return self.cfg["code"]


# ---------------------------------------------------------------------------
# Spatial layout
# ---------------------------------------------------------------------------
def build_layout() -> list[LocationDef]:
    locations = []
    systems = ["SPRINKLER", "SPRINKLER", "DRIP", "FURROW"]
    mgmt = ["RESEARCH_STATION", "COMMERCIAL", "COOPERATIVE", "SMALLHOLDER"]
    for li, cfg in enumerate(C.LOCATIONS):
        rng = stable_rng(1, li)
        cx, cy = TO_UTM.transform(cfg["lon"], cfg["lat"])
        loc = LocationDef(cfg=cfg, center_utm=(cx, cy))
        loc.weather_station_xy = (cx + rng.uniform(-50, 50), cy + rng.uniform(-50, 50))
        offsets = [(-420, 320), (380, 360), (-360, -380), (420, -340)]
        for fi in range(C.FARMS_PER_LOCATION):
            fr = stable_rng(2, li, fi)
            ox, oy = offsets[fi]
            ox += fr.uniform(-60, 60)
            oy += fr.uniform(-60, 60)
            rows, cols = C.PLOT_GRID
            pw, ph = C.PLOT_SIZE_M
            gap = C.PLOT_GAP_M
            width = cols * pw + (cols + 1) * gap
            height = rows * ph + (rows + 1) * gap
            x0, y0 = cx + ox - width / 2, cy + oy - height / 2
            angle = fr.uniform(-18, 18)
            origin = (cx + ox, cy + oy)
            farm_poly = affinity.rotate(box(x0, y0, x0 + width, y0 + height), angle, origin=origin)
            code = f"{cfg['code']}-F{fi + 1}"
            farm = FarmDef(
                code=code, loc_code=cfg["code"], number=fi + 1,
                name=f"{cfg['name'].split(' Agricultural')[0]} Demo Farm {fi + 1}",
                poly_utm=farm_poly, management_type=mgmt[fi], irrigation_system=systems[fi],
                delay_days=[0, 1, 0, 2][fi], deficit_fraction=[1.0, 0.85, 0.95, 0.7][fi],
                n_rate_base=[115, 92, 100, 64][fi] + fr.uniform(-8, 8),
            )
            farm_om_shift = fr.normal(0, 0.25)
            farm_clay_shift = fr.normal(0, 0.03)
            pn = 0
            for r in range(rows):
                for c in range(cols):
                    pn += 1
                    pr = stable_rng(3, li, fi, pn)
                    px0 = x0 + gap + c * (pw + gap)
                    py0 = y0 + gap + r * (ph + gap)
                    poly = affinity.rotate(box(px0, py0, px0 + pw, py0 + ph), angle, origin=origin)
                    sb = cfg["soil"]
                    clay = float(np.clip(sb["clay"] + farm_clay_shift + pr.normal(0, 0.025), 0.15, 0.75))
                    sand = float(np.clip(sb["sand"] - 0.5 * (clay - sb["clay"]) + pr.normal(0, 0.02), 0.05, 0.6))
                    om = float(np.clip(sb["om"] + farm_om_shift + pr.normal(0, 0.3), 0.8, 6.0))
                    wp, fc, sat = saxton_rawls(sand, clay, om)
                    ph_val = float(np.clip(sb["ph"] + pr.normal(0, 0.25), 4.3, 8.4))
                    soil = {
                        "sand": sand, "clay": clay, "silt": 1 - sand - clay, "om": om, "ph": ph_val,
                        "ec": float(max(0.03, sb["ec"] * pr.lognormal(0, 0.25))),
                        "total_n": float(0.05 * om * pr.uniform(0.9, 1.1)),
                        "avail_p": float(np.clip(pr.normal(14 if ph_val > 6 else 8, 3), 2, 40)),
                        "exch_k": float(np.clip(pr.normal(1.2, 0.3), 0.2, 3.0)),
                        "cec": float(np.clip(10 + 55 * clay + 2 * om + pr.normal(0, 3), 8, 70)),
                        "bulk_density": float(np.clip(1.45 - 0.35 * clay - 0.03 * om + pr.normal(0, 0.03), 0.9, 1.7)),
                        "fc": fc, "wp": wp, "sat": sat, "depth": float(sb["depth"] + pr.normal(0, 15)),
                        "texture_class": texture_class(sand, clay), "limed": cfg["code"] == "ASL" and fi == 0,
                    }
                    cpt = poly.centroid
                    sx = cpt.x + pr.uniform(-20, 20)
                    sy = cpt.y + pr.uniform(-20, 20)
                    plot = PlotDef(
                        code=f"{code}-P{pn}", farm_code=code, loc_code=cfg["code"], number=pn, poly_utm=poly,
                        soil=soil, elevation_m=cfg["elevation_m"] + pr.normal(0, 8) + oy * 0.01,
                        slope_pct=float(np.clip(pr.gamma(2.0, 1.0), 0.2, 12)),
                        heterogeneity=float(np.clip(pr.normal(0.11, 0.045) + (0.04 if fi == 3 else 0), 0.03, 0.26)),
                        gap_fraction=float(np.clip(pr.normal(0.025, 0.02) + (0.02 if fi == 3 else 0), 0.0, 0.1)),
                        sensor_xy=(sx, sy), et_factor=float(pr.normal(1.0, 0.03)),
                    )
                    farm.plots.append(plot)
            farm.infrastructure = build_infrastructure(farm, angle, origin, li, fi)
            loc.farms.append(farm)
        locations.append(loc)
    return locations


def build_infrastructure(farm: FarmDef, angle: float, origin, li: int, fi: int) -> list[dict]:
    rate, eff = C.IRRIGATION_SYSTEMS[farm.irrigation_system]
    minx, miny, maxx, maxy = affinity.rotate(farm.poly_utm, -angle, origin=origin).bounds
    rot = lambda g: affinity.rotate(g, angle, origin=origin)  # noqa: E731
    src = rot(Point(minx - 40, maxy + 25))
    pump = rot(Point(minx - 15, maxy + 10))
    main = rot(LineString([(minx - 15, maxy + 10), (minx - 3, maxy + 3), (maxx - 3, maxy + 3)]))
    items = [
        {"code": f"{farm.code}-WS", "infra_type": "WATER_SOURCE", "geom": src, "capacity_m3_h": 120.0},
        {"code": f"{farm.code}-PUMP", "infra_type": "PUMP", "geom": pump, "capacity_m3_h": 90.0},
        {"code": f"{farm.code}-FM", "infra_type": "FLOW_METER", "geom": rot(Point(minx - 10, maxy + 7))},
        {"code": f"{farm.code}-CTRL", "infra_type": "CONTROLLER", "geom": rot(Point(minx - 18, maxy + 14))},
        {"code": f"{farm.code}-MAIN", "infra_type": "MAIN_PIPE", "geom": main, "capacity_m3_h": 90.0},
    ]
    for p in farm.plots:
        unrot = affinity.rotate(p.poly_utm, -angle, origin=origin)
        pminx, pminy, pmaxx, pmaxy = unrot.bounds
        midx = (pminx + pmaxx) / 2
        lat_line = rot(LineString([(midx, maxy + 3), (midx, pminy + 5)]))
        valve = rot(Point(midx, min(maxy + 3, pmaxy + 2)))
        items.append({"code": f"{p.code}-LAT", "infra_type": "LATERAL", "geom": lat_line, "plot_code": p.code})
        items.append({"code": f"{p.code}-VALVE", "infra_type": "VALVE", "geom": valve, "plot_code": p.code,
                      "application_rate_mm_h": rate, "application_efficiency": eff})
    for it in items:
        it.setdefault("application_rate_mm_h", rate if it["infra_type"] in ("PUMP", "VALVE") else None)
        it.setdefault("application_efficiency", eff if it["infra_type"] in ("PUMP", "VALVE") else None)
        it["operational_status"] = "OPERATIONAL"
        it["comm_status"] = "ONLINE"
    return items


# ---------------------------------------------------------------------------
# Weather
# ---------------------------------------------------------------------------
def generate_daily_weather(loc_index: int, cfg: dict, year: int, end: date | None = None) -> pd.DataFrame:
    rng = stable_rng(10, loc_index, year)
    cl = cfg["climate"]
    start = C.season_start(year)
    stop = date(year + 1, 3, 15)
    days = pd.date_range(start, stop, freq="D")
    season_t = rng.normal(0, 0.7)
    season_wet = rng.lognormal(0, 0.35)
    an = 0.0
    wet_prev = False
    rows = []
    for d in days:
        an = 0.7 * an + rng.normal(0, 1.0)
        doy = d.dayofyear
        # warmer towards Feb-Mar, coolest nights Dec-Jan
        seas = math.sin(2 * math.pi * (doy - 15) / 365.0)
        tmax = cl["tmax"] + 1.2 * seas + season_t + 0.9 * an
        tmin = cl["tmin"] + 1.6 * seas + season_t * 0.8 + 0.7 * an - (1.2 if d.month in (12, 1) else 0)
        p_wet = cl["rain_prob"].get(d.month, 0.1) * (1.8 if wet_prev else 1.0) * season_wet
        wet = rng.random() < min(0.85, p_wet)
        rain = float(rng.gamma(0.8, cl["rain_mean"] / 0.8)) if wet else 0.0
        wet_prev = wet
        if wet:
            tmax -= rng.uniform(1.0, 3.0)
        rh = cl["rh"] + (16 if wet else 0) - 1.5 * an - (6 if d.month in (12, 1) else 0) + rng.normal(0, 4)
        rh = float(np.clip(rh, 25, 95))
        rh_max = float(min(99, rh + 22 + rng.normal(0, 3)))
        rh_min = float(max(8, rh - 24 + rng.normal(0, 3)))
        wind = float(np.clip(cl["wind"] * rng.lognormal(0, 0.25), 0.3, 8))
        sun = float(np.clip(cl["sun"] - (0.3 if wet else 0) + rng.normal(0, 0.07), 0.1, 0.95))
        ra = extraterrestrial_radiation(cfg["lat"], doy)
        rs = (0.25 + 0.5 * sun) * ra
        if tmin > tmax - 4:
            tmin = tmax - 4
        et = penman_monteith_daily(tmin_c=tmin, tmax_c=tmax, rs_mj_m2=rs, u2_ms=wind, latitude_deg=cfg["lat"],
                                   elevation_m=cfg["elevation_m"], day_of_year=doy, rh_min=rh_min, rh_max=rh_max)
        rows.append({"date": d.date(), "tmin_c": tmin, "tmax_c": tmax, "air_temp_c": (tmin + tmax) / 2,
                     "relative_humidity_pct": rh, "rh_min_pct": rh_min, "rh_max_pct": rh_max,
                     "wind_speed_2m_ms": wind, "solar_radiation_mj_m2": rs, "rainfall_mm": rain,
                     "et0_mm": et.et0_mm, "ea_kpa": et.ea})
    df = pd.DataFrame(rows)
    if year == C.CURRENT_SEASON and cfg["code"] == "AMB":
        # a forecast shower for the day after the data cut-off (drives a RAINFALL DELAY demo)
        cut = pd.Timestamp(C.DATA_END_LOCAL).date()
        df.loc[df["date"] == cut + timedelta(days=1), "rainfall_mm"] = 24.0
    df["rain_forecast_24h_mm"] = df["rainfall_mm"].shift(-1).fillna(0.0) * np.clip(
        rng.normal(1.0, 0.15, len(df)), 0.5, 1.5)
    if end is not None:
        df = df[df["date"] <= end]
    return df.reset_index(drop=True)


DIURNAL_T = np.array([max(0.0, math.sin(math.pi * (h - 6) / 16.0)) if 6 <= h <= 22 else 0.0 for h in range(24)])
ET_WEIGHTS = np.array([max(0.0, math.sin(math.pi * (h - 6) / 13.0)) if 6 <= h <= 19 else 0.0 for h in range(24)])
ET_WEIGHTS = ET_WEIGHTS / ET_WEIGHTS.sum()


def hourly_from_daily(daily: pd.DataFrame, rng: np.random.Generator) -> pd.DataFrame:
    rows = []
    for _, d in daily.iterrows():
        rain_hours = []
        if d.rainfall_mm > 0:
            n = int(rng.integers(1, 5))
            start = int(rng.integers(13, 18))
            rain_hours = list(range(start, min(24, start + n)))
        for h in range(24):
            # temperature: min near 06:00, max near 14:00
            frac = (math.sin(math.pi * (h - 8) / 12.0) + 1) / 2 if 2 <= h <= 20 else 0.05
            t = d.tmin_c + (d.tmax_c - d.tmin_c) * frac + rng.normal(0, 0.3)
            rh = float(np.clip(100 * d.ea_kpa / saturation_vapour_pressure(t) + rng.normal(0, 2), d.rh_min_pct - 3, 99))
            r = d.rainfall_mm / len(rain_hours) if h in rain_hours else 0.0
            rows.append({"ts": datetime.combine(d.date, datetime.min.time()) + timedelta(hours=h),
                         "air_temp_c": t, "relative_humidity_pct": max(5.0, rh), "rainfall_mm": r,
                         "et0_frac": ET_WEIGHTS[h], "date": d.date})
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# Crop / management
# ---------------------------------------------------------------------------
def plot_management(loc_index: int, farm: FarmDef, plot: PlotDef, year: int) -> dict:
    rng = stable_rng(20, loc_index, farm.number, plot.number, year)
    varieties = list(C.WHEAT_VARIETIES)
    sow = C.season_start(year) + timedelta(days=int(farm.number * 3 + rng.integers(0, 5) + (year % 3)))
    severity_base = {"BSH": 0.12, "AMB": 0.18, "ASL": 0.26}[plot.loc_code]
    return {
        "variety": varieties[int(rng.integers(0, len(varieties)))],
        "sowing_date": sow,
        "n_fert": float(np.clip(farm.n_rate_base + rng.normal(0, 10), 23, 180)),
        "p_fert": float(np.clip(rng.normal(40, 8), 10, 80)),
        "seed_rate": float(rng.choice([125, 135, 150])),
        "previous_crop": str(rng.choice(["Faba bean", "Field pea", "Teff", "Barley", "Wheat"])),
        "disease_severity": float(np.clip(rng.beta(2, 6) * severity_base / 0.25, 0, 0.9)),
    }


def nutrient_factors(plot: PlotDef, loc_cfg: dict, mgmt: dict) -> dict:
    soil = plot.soil
    n_soil = loc_cfg["n_soil_kg"] * soil["om"] / 2.5
    f_n = (1 - math.exp(-0.018 * (mgmt["n_fert"] + n_soil))) / (1 - math.exp(-0.018 * 180))
    f_n = min(1.02, f_n)
    ph = soil["ph"] + (0.6 if soil.get("limed") else 0)
    f_ph = 1.0 if ph >= 5.8 else max(0.6, 1 - 0.16 * (5.8 - ph))
    if ph > 8.0:
        f_ph *= 0.93
    f_om = 0.92 + 0.035 * min(soil["om"], 4.5)
    f_var = C.WHEAT_VARIETIES[mgmt["variety"]]
    return {"f_n": f_n, "f_ph": f_ph, "f_om": f_om, "f_var": f_var}


def lai_potential(das: float, lai_max: float) -> float:
    if das <= 85:
        return lai_max / (1 + math.exp(-0.12 * (das - 42)))
    return lai_max * max(0.25, 1 - 0.7 * (das - 85) / 45)


# ---------------------------------------------------------------------------
# Hourly water balance + irrigation (closed loop with the decision engine thresholds)
# ---------------------------------------------------------------------------
def simulate_plot_season(plot: PlotDef, farm: FarmDef, loc_cfg: dict, mgmt: dict, hourly: pd.DataFrame,
                         daily: pd.DataFrame, end_ts: datetime | None, rng: np.random.Generator) -> dict:
    crop = WheatParameters()
    soil = plot.soil
    fc, wp = soil["fc"], soil["wp"]
    rate, eff = C.IRRIGATION_SYSTEMS[farm.irrigation_system]
    sow_dt = datetime.combine(mgmt["sowing_date"], datetime.min.time())
    harvest_dt = sow_dt + timedelta(days=crop.season_length)
    stop = harvest_dt if end_ts is None else min(end_ts, harvest_dt)
    h = hourly[(hourly.ts >= sow_dt) & (hourly.ts <= stop)].reset_index(drop=True)
    dmap = daily.set_index("date")
    dr = 0.0
    pending_since: int | None = None
    irr_queue: list[tuple[datetime, float, float]] = []  # (start, gross_mm, net_mm)
    events = []
    theta_h = np.empty(len(h))
    ks_day: dict[date, list[float]] = {}
    w_ema = 1.0
    daily_state = []
    cur_day = None
    zr = taw = raw = p = kc = None
    for i, row in enumerate(h.itertuples(index=False)):
        das = (row.ts - sow_dt).total_seconds() / 86400.0
        day = row.date
        dinfo = dmap.loc[day]
        if day != cur_day:
            cur_day = day
            kc = crop.kc(das)
            etc_day = kc * dinfo.et0_mm * plot.et_factor
            p = crop.depletion_fraction(etc_day)
            new_zr = crop.root_depth(das)
            zr = new_zr
            taw = 1000 * (fc - wp) * zr
            raw = p * taw
        # irrigation decision once per day at 07:00 (engine rule: Dr >= RAW, no rain expected)
        if row.ts.hour == 7 and not irr_queue and das < crop.season_length - 15:
            rain_fc = effective_rainfall_daily(float(dinfo.rain_forecast_24h_mm))
            if dr >= raw and dr - rain_fc >= raw:
                if pending_since is None:
                    pending_since = int(das)
                if int(das) - pending_since >= farm.delay_days:
                    net = dr * farm.deficit_fraction
                    gross = net / eff
                    start = row.ts + timedelta(minutes=int(rng.integers(0, 50)))
                    irr_queue.append((start, gross, net))
                    pending_since = None
            else:
                pending_since = None
        irr_net_h = 0.0
        if irr_queue:
            start, gross, net = irr_queue[0]
            dur_h = gross / rate
            end = start + timedelta(hours=dur_h)
            hour_end = row.ts + timedelta(hours=1)
            overlap = max(0.0, (min(end, hour_end) - max(start, row.ts)).total_seconds() / 3600.0)
            irr_net_h = net * overlap / dur_h if dur_h > 0 else net
            if end <= hour_end:
                events.append({"started_at": start, "ended_at": end, "applied_depth_mm": gross, "net_mm": net,
                               "duration_min": dur_h * 60})
                irr_queue.pop(0)
        et0_h = dinfo.et0_mm * row.et0_frac * plot.et_factor
        etc_h = kc * et0_h
        ks = 1.0 if dr <= raw else max(0.0, (taw - dr) / ((1 - p) * taw))
        eta = ks * etc_h
        pe_frac = effective_rainfall_daily(float(dinfo.rainfall_mm)) / dinfo.rainfall_mm if dinfo.rainfall_mm > 0 else 0
        dr = dr - row.rainfall_mm * pe_frac - irr_net_h + eta
        dr = min(max(dr, 0.0), taw)
        theta_h[i] = fc - dr / (1000 * zr)
        ks_day.setdefault(day, []).append(ks)
        if row.ts.hour == 23:
            kmean = float(np.mean(ks_day[day]))
            w_ema = 0.85 * w_ema + 0.15 * kmean
            daily_state.append({"date": day, "das": int(das), "ks": kmean, "w_ema": w_ema, "theta": theta_h[i],
                                "dr": dr, "taw": taw, "raw": raw, "zr": zr, "kc": kc})
    h = h.assign(theta=theta_h)
    return {"hourly": h, "daily": pd.DataFrame(daily_state), "events": events, "sow_dt": sow_dt}


def growth_state_at(daily_state: pd.DataFrame, das: int, factors: dict, mgmt: dict) -> dict:
    lai_max = 5.6 * factors["f_n"] * factors["f_ph"] * factors["f_om"] * factors["f_var"]
    row = daily_state[daily_state.das <= das].iloc[-1] if (daily_state.das <= das).any() else daily_state.iloc[0]
    w = float(row.w_ema)
    sev = mgmt["disease_severity"]
    dis_now = sev * max(0.0, (das - 45) / 85.0)
    lai = lai_potential(das, lai_max) * (0.55 + 0.45 * w) * (1 - 0.6 * dis_now)
    chl = float(np.clip(factors["f_n"] * (1 - 0.5 * dis_now) * (0.85 + 0.15 * w), 0.2, 1.05))
    return {"lai": max(0.05, lai), "chl": chl, "w": w, "disease_now": dis_now,
            "disease_score": int(np.clip(round(9 * min(1.0, dis_now * 2.2)), 0, 9))}


def compute_yield(plot: PlotDef, loc_cfg: dict, mgmt: dict, factors: dict, daily_state: pd.DataFrame,
                  rng: np.random.Generator) -> dict:
    ds = daily_state
    weights = np.where((ds.das >= 70) & (ds.das <= 115), 2.5, 1.0)
    w_season = float(np.average(ds.ks, weights=weights)) if len(ds) else 1.0
    d_yield = 1 - 0.38 * mgmt["disease_severity"]
    late = (mgmt["sowing_date"] - C.season_start(mgmt["sowing_date"].year)).days
    f_sow = 1 - 0.005 * max(0, late - 8)
    het = 1 - 0.9 * plot.heterogeneity - 0.8 * plot.gap_fraction
    y = (loc_cfg["yield_potential"] * factors["f_n"] * factors["f_ph"] * factors["f_om"] * factors["f_var"]
         * (0.35 + 0.65 * w_season) * d_yield * f_sow * het * math.exp(rng.normal(0, 0.05)))
    y = float(np.clip(y, 0.6, 8.5))
    return {"grain_yield_t_ha": y, "biomass_t_ha": y / float(rng.uniform(0.38, 0.45)), "w_season": w_season}


# ---------------------------------------------------------------------------
# Spectral simulation
# ---------------------------------------------------------------------------
def random_field(shape, corr_px: float, rng: np.random.Generator) -> np.ndarray:
    z = gaussian_filter(rng.standard_normal(shape), corr_px, mode="wrap")
    return (z - z.mean()) / (z.std() + 1e-9)


def canopy_reflectance(lai: np.ndarray, chl: float | np.ndarray, soil_bg: tuple, soil_wet: float,
                       rng: np.random.Generator, noise: float = 0.004) -> dict[str, np.ndarray]:
    cc = 1 - np.exp(-0.55 * np.clip(lai, 0, None))
    dark = 1 - 0.25 * soil_wet
    veg = {
        "green": 0.11 - 0.04 * chl,
        "red": 0.06 - 0.035 * chl,
        "red_edge": 0.33 - 0.10 * chl,
        "nir": 0.38 + 0.025 * np.minimum(lai, 6),
    }
    out = {}
    for i, k in enumerate(("green", "red", "red_edge", "nir")):
        val = cc * veg[k] + (1 - cc) * soil_bg[i] * dark + rng.normal(0, noise, np.shape(lai))
        out[k] = np.clip(val, 0.001, 0.95).astype("float32")
    return out


def plot_patch(plot: PlotDef, growth: dict, soil_wet: float, loc_cfg: dict, rng: np.random.Generator,
               size: int = 100) -> dict[str, np.ndarray]:
    """1 m resolution UAV-like patch covering one ~1 ha plot."""
    z = random_field((size, size), corr_px=rng.uniform(4, 9), rng=rng)
    gaps = random_field((size, size), corr_px=2.0, rng=rng) > np.quantile(
        rng.standard_normal(10000), 1 - plot.gap_fraction) if plot.gap_fraction > 0 else np.zeros((size, size), bool)
    lai = growth["lai"] * np.clip(1 + plot.heterogeneity * 2.2 * z, 0.05, None)
    lai = np.where(gaps, 0.08, lai)
    return canopy_reflectance(lai, growth["chl"], loc_cfg["soil"]["bg"], soil_wet, rng)


# ---------------------------------------------------------------------------
# Season driver
# ---------------------------------------------------------------------------
def simulate_season(locations: list[LocationDef], year: int, current: bool) -> dict:
    end_ts = datetime.fromisoformat(C.DATA_END_LOCAL) if current else None
    img_date = C.image_date(year)
    out = {"plot_seasons": [], "weather_daily": {}, "weather_hourly": {}, "sims": {}}
    for li, loc in enumerate(locations):
        cfg = loc.cfg
        daily = generate_daily_weather(li, cfg, year)
        hourly = hourly_from_daily(daily, stable_rng(11, li, year))
        out["weather_daily"][loc.code] = daily
        out["weather_hourly"][loc.code] = hourly
        for farm in loc.farms:
            for plot in farm.plots:
                rng = stable_rng(30, li, farm.number, plot.number, year)
                mgmt = plot_management(li, farm, plot, year)
                factors = nutrient_factors(plot, cfg, mgmt)
                sim = simulate_plot_season(plot, farm, cfg, mgmt, hourly, daily, end_ts, rng)
                ds = sim["daily"]
                das_img = (img_date - mgmt["sowing_date"]).days
                growth = growth_state_at(ds, das_img, factors, mgmt)
                st = ds[ds.das <= das_img]
                theta_rel = float(((st.theta - plot.soil["wp"]) / (plot.soil["fc"] - plot.soil["wp"])).mean())
                soil_wet = float(np.clip(theta_rel, 0, 1))
                bands = plot_patch(plot, growth, soil_wet, cfg, rng)
                feats = extract_plot_features(bands)
                wd = daily[(daily.date >= mgmt["sowing_date"]) & (daily.date <= img_date)]
                ev_img = [e for e in sim["events"] if e["started_at"].date() <= img_date]
                crop = WheatParameters()
                stage, zadoks = crop.growth_stage(das_img)
                record = {
                    "loc_code": loc.code, "farm_code": farm.code, "plot_code": plot.code,
                    "season_label": C.season_label(year), "year": year, "mgmt": mgmt, "factors": factors,
                    "growth_at_image": growth, "image_date": img_date, "das_at_image": das_img,
                    "features": {
                        **{k: v for k, v in flat_features(feats).items() if k != "n_pixels"},
                        "plot_area_ha": plot.poly_utm.area / 10000.0,
                        "soil_moisture_mean_vwc": float(st.theta.mean() * 100),
                        "soil_water_rel_mean": theta_rel,
                        "clay_pct": plot.soil["clay"] * 100, "sand_pct": plot.soil["sand"] * 100,
                        "soil_ph": plot.soil["ph"], "soil_om_pct": plot.soil["om"],
                        "soil_awc_mm_m": 1000 * (plot.soil["fc"] - plot.soil["wp"]),
                        "soil_total_n_pct": plot.soil["total_n"], "soil_avail_p_ppm": plot.soil["avail_p"],
                        "soil_ec_ds_m": plot.soil["ec"],
                        "tmean_c": float(wd.air_temp_c.mean()), "rh_mean_pct": float(wd.relative_humidity_pct.mean()),
                        "rain_mm": float(wd.rainfall_mm.sum()), "rs_mean_mj_m2": float(wd.solar_radiation_mj_m2.mean()),
                        "et0_sum_mm": float(wd.et0_mm.sum()),
                        "variety": mgmt["variety"], "sowing_offset_days": (mgmt["sowing_date"] - C.season_start(year)).days,
                        "das_at_image": das_img, "zadoks_at_image": zadoks,
                        "n_fert_kg_ha": mgmt["n_fert"], "p_fert_kg_ha": mgmt["p_fert"],
                        "irrigation_total_mm": float(sum(e["applied_depth_mm"] for e in ev_img)),
                        "n_irrigations": len(ev_img), "mean_ks_to_date": float(st.ks.mean()),
                        "disease_score": growth["disease_score"], "elevation_m": plot.elevation_m,
                    },
                }
                if not current:
                    record["yield"] = compute_yield(plot, cfg, mgmt, factors, ds, rng)
                    record["harvest_date"] = mgmt["sowing_date"] + timedelta(days=crop.season_length + int(rng.integers(0, 6)))
                out["plot_seasons"].append(record)
                if current:
                    out["sims"][plot.code] = {"sim": sim, "mgmt": mgmt, "factors": factors, "growth": growth,
                                              "soil_wet": soil_wet}
    return out


# ---------------------------------------------------------------------------
# Sensor telemetry with injected faults (current season)
# ---------------------------------------------------------------------------
FAULTS = {
    "BSH-F3-P2": "STUCK",
    "AMB-F1-P5": "OFFLINE",
    "ASL-F4-P1": "OUT_OF_RANGE",
}
VALVE_FAULTS = {"ASL-F2-P4": ("FAULT", "ONLINE")}


def sensor_series(plot: PlotDef, farm: FarmDef, loc: LocationDef, sim: dict, rng: np.random.Generator) -> pd.DataFrame:
    h = sim["hourly"]
    n = len(h)
    bias = rng.normal(0, 0.5)
    vwc = h.theta.values * 100 + bias + rng.normal(0, 0.3, n)
    # soil temperature at 30 cm: damped, lagged air temperature
    soil_t = pd.Series(h.air_temp_c.values).rolling(6, min_periods=1).mean().values * 0.6 + 0.4 * h.air_temp_c.mean() + 1.5
    rh = h.relative_humidity_pct.values + rng.normal(0, 1.5, n)
    at = h.air_temp_c.values + rng.normal(0, 0.25, n)
    rain = h.rainfall_mm.values
    status = np.array(["OK"] * n, dtype=object)
    vwc = vwc.astype(float)
    miss = rng.random(n) < 0.003
    vwc[miss] = np.nan
    fault = FAULTS.get(plot.code)
    keep = np.ones(n, dtype=bool)
    if fault == "STUCK":
        vwc[-16:] = round(vwc[-17], 2)
    elif fault == "OFFLINE":
        keep[-9:] = False
    elif fault == "OUT_OF_RANGE":
        vwc[-3:] = [0.4, 0.3, 0.4]
        status[-3:] = "ERR_PROBE"
    flags = [flag_value("vwc_pct", v)[1] for v in vwc]
    if fault == "STUCK":
        for k in range(n - 16, n):
            flags[k] = "STUCK"
    ts_utc = [t - timedelta(hours=C.LOCAL_UTC_OFFSET_H) for t in h.ts]
    lon, lat = TO_WGS.transform(*plot.sensor_xy)
    df = pd.DataFrame({
        "sensor_id": f"{plot.code}-SN", "location_id": loc.code, "farm_id": farm.code, "plot_id": plot.code,
        "latitude": round(lat, 6), "longitude": round(lon, 6),
        "timestamp_utc": [t.strftime("%Y-%m-%dT%H:%M:%SZ") for t in ts_utc],
        "soil_moisture_vwc_pct": np.round(vwc, 2), "soil_temp_c": np.round(soil_t, 2),
        "relative_humidity_pct": np.round(np.clip(rh, 5, 100), 1), "air_temp_c": np.round(at, 2),
        "rainfall_mm": np.round(rain, 2), "sensor_status": status, "quality_flag": flags,
        "data_label": C.SYNTHETIC_LABEL,
    })
    return df[keep].reset_index(drop=True)


# ---------------------------------------------------------------------------
# Rasters (current season)
# ---------------------------------------------------------------------------
def render_rasters(locations: list[LocationDef], current: dict, out_dir: Path) -> list[dict]:
    import rasterio
    from rasterio.features import rasterize
    from rasterio.transform import from_origin

    out_dir.mkdir(parents=True, exist_ok=True)
    meta = []
    img_date = C.image_date(C.CURRENT_SEASON)
    for li, loc in enumerate(locations):
        cfg = loc.cfg
        rng = stable_rng(40, li)
        plots = [p for f in loc.farms for p in f.plots]
        plot_growth = {p.code: current["sims"][p.code] for p in plots}
        # ---- Sentinel-2-like 10 m scene covering the location -------------
        allb = [f.poly_utm.bounds for f in loc.farms]
        minx = min(b[0] for b in allb) - 300
        miny = min(b[1] for b in allb) - 300
        maxx = max(b[2] for b in allb) + 300
        maxy = max(b[3] for b in allb) + 300
        res = 10.0
        minx, maxy = math.floor(minx / res) * res, math.ceil(maxy / res) * res
        w, hgt = int(math.ceil((maxx - minx) / res)), int(math.ceil((maxy - miny) / res))
        tr = from_origin(minx, maxy, res, res)
        ids = rasterize([(p.poly_utm, i + 1) for i, p in enumerate(plots)], out_shape=(hgt, w), transform=tr,
                        fill=0, dtype="int32", all_touched=False)
        bg_lai = np.clip(1.0 + 0.9 * random_field((hgt, w), 6, rng), 0.05, 3.5)
        bg = canopy_reflectance(bg_lai, 0.75, cfg["soil"]["bg"], 0.2, rng, noise=0.006)
        bands = {k: v.copy() for k, v in bg.items()}
        for i, p in enumerate(plots):
            sel = ids == i + 1
            if not sel.any():
                continue
            g = plot_growth[p.code]["growth"]
            z = random_field((hgt, w), 1.2, rng)[sel]
            lai = g["lai"] * np.clip(1 + p.heterogeneity * 1.2 * z, 0.05, None)
            refl = canopy_reflectance(lai, g["chl"], cfg["soil"]["bg"], plot_growth[p.code]["soil_wet"], rng)
            for k in bands:
                bands[k][sel] = refl[k]
        # roads between plots inside farms -> bare soil
        farms_mask = rasterize([(f.poly_utm, 1) for f in loc.farms], out_shape=(hgt, w), transform=tr, fill=0, dtype="uint8")
        road = (farms_mask == 1) & (ids == 0)
        for i, k in enumerate(bands):
            bands[k][road] = cfg["soil"]["bg"][i] + rng.normal(0, 0.004, road.sum())
        cloud_px = 0
        if cfg["code"] == "ASL":  # a small cumulus cloud and its shadow to exercise cloud masking
            yy, xx = np.mgrid[0:hgt, 0:w]
            cy, cx = int(hgt * 0.22), int(w * 0.30)
            cloud = ((yy - cy) ** 2 + (xx - cx) ** 2) < (min(w, hgt) * 0.07) ** 2
            shadow = ((yy - cy - 9) ** 2 + (xx - cx - 6) ** 2) < (min(w, hgt) * 0.07) ** 2
            shadow &= ~cloud
            for k, cv in zip(bands, (0.36, 0.38, 0.40, 0.44)):
                bands[k][shadow] *= 0.35
                bands[k][cloud] = cv + rng.normal(0, 0.01, cloud.sum())
            cloud_px = int(cloud.sum())
        path = out_dir / f"S2_SYNTH_{cfg['code']}_{img_date:%Y%m%d}_10m.tif"
        _write_tif(path, bands, tr, f"EPSG:{C.UTM_EPSG}", {"PLATFORM": "Sentinel-2 (synthetic emulation)",
                                                         "LABEL": C.SYNTHETIC_LABEL})
        foot = to_wgs(box(minx, maxy - hgt * res, minx + w * res, maxy))
        meta.append({"kind": "SATELLITE", "location_code": cfg["code"], "farm_code": None, "file": path.name,
                     "platform": "SENTINEL-2 (SYNTHETIC)", "acquired_at": f"{img_date}T08:05:00Z",
                     "resolution_m": res, "width": w, "height": hgt, "footprint_wkt": foot.wkt,
                     "cloud_cover_pct": round(100 * cloud_px / (w * hgt), 2), "band_names": ["green", "red", "red_edge", "nir"]})
        # ---- UAV-like 1 m mosaics per farm --------------------------------
        for farm in loc.farms:
            fr = stable_rng(41, li, farm.number)
            fminx, fminy, fmaxx, fmaxy = farm.poly_utm.buffer(15).bounds
            ures = 1.0
            fminx, fmaxy = math.floor(fminx), math.ceil(fmaxy)
            uw, uh = int(math.ceil(fmaxx - fminx)), int(math.ceil(fmaxy - fminy))
            utr = from_origin(fminx, fmaxy, ures, ures)
            uids = rasterize([(p.poly_utm, i + 1) for i, p in enumerate(farm.plots)], out_shape=(uh, uw),
                             transform=utr, fill=0, dtype="int32")
            grass = np.clip(0.9 + 0.5 * random_field((uh, uw), 5, fr), 0.05, 2.5)
            ub = canopy_reflectance(grass, 0.7, cfg["soil"]["bg"], 0.2, fr)
            inside = rasterize([(farm.poly_utm, 1)], out_shape=(uh, uw), transform=utr, fill=0, dtype="uint8") == 1
            for i, k in enumerate(ub):
                ub[k][inside & (uids == 0)] = cfg["soil"]["bg"][i] + fr.normal(0, 0.004, (inside & (uids == 0)).sum())
            for i, p in enumerate(farm.plots):
                sel = uids == i + 1
                g = plot_growth[p.code]["growth"]
                z = random_field((uh, uw), fr.uniform(4, 9), fr)
                gapf = random_field((uh, uw), 2.0, fr) > np.quantile(fr.standard_normal(10000), 1 - max(p.gap_fraction, 1e-4))
                lai = g["lai"] * np.clip(1 + p.heterogeneity * 2.2 * z, 0.05, None)
                lai = np.where(gapf, 0.08, lai)
                refl = canopy_reflectance(lai[sel], g["chl"], cfg["soil"]["bg"], plot_growth[p.code]["soil_wet"], fr)
                for k in ub:
                    ub[k][sel] = refl[k]
            upath = out_dir / f"UAV_SYNTH_{farm.code}_{img_date:%Y%m%d}_1m.tif"
            _write_tif(upath, ub, utr, f"EPSG:{C.UTM_EPSG}", {"PLATFORM": "UAV multispectral (synthetic emulation)",
                                                            "LABEL": C.SYNTHETIC_LABEL})
            foot = to_wgs(box(fminx, fmaxy - uh, fminx + uw, fmaxy))
            meta.append({"kind": "UAV", "location_code": cfg["code"], "farm_code": farm.code, "file": upath.name,
                         "platform": "UAV MULTISPECTRAL (SYNTHETIC)", "acquired_at": f"{img_date}T07:30:00Z",
                         "resolution_m": ures, "width": uw, "height": uh, "footprint_wkt": foot.wkt,
                         "cloud_cover_pct": 0.0, "band_names": ["green", "red", "red_edge", "nir"],
                         "flight_altitude_m": 120.0, "gsd_cm": 100.0})
    return meta


def _write_tif(path: Path, bands: dict, transform, crs: str, tags: dict):
    import rasterio
    order = ["green", "red", "red_edge", "nir"]
    arr = np.stack([np.clip(np.round(bands[k] * 10000), 1, 10000).astype("uint16") for k in order])
    h, w = arr.shape[1:]
    with rasterio.open(path, "w", driver="GTiff", height=h, width=w, count=4, dtype="uint16", crs=crs,
                       transform=transform, nodata=0, compress="deflate", predictor=2, tiled=True,
                       blockxsize=256 if w >= 256 else 16 * max(1, w // 16), blockysize=256 if h >= 256 else 16 * max(1, h // 16)) as dst:
        dst.write(arr)
        for i, k in enumerate(order, start=1):
            dst.set_band_description(i, k)
        dst.update_tags(SCALE_FACTOR="0.0001", **tags)


# ---------------------------------------------------------------------------
# Export
# ---------------------------------------------------------------------------
def generate_all(out_dir: Path, verbose: bool = True) -> dict:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    log = print if verbose else (lambda *a, **k: None)
    locations = build_layout()
    log(f"layout: {len(locations)} locations, {sum(len(l.farms) for l in locations)} farms, "
        f"{sum(len(f.plots) for l in locations for f in l.farms)} plots")

    # ---- spatial layers ----------------------------------------------------
    loc_rows, farm_rows, plot_rows, soil_rows, station_rows, infra_rows = [], [], [], [], [], []
    feats_geo = {"locations": [], "farms": [], "plots": [], "stations": [], "infrastructure": [], "soil_samples": []}
    for li, loc in enumerate(locations):
        cfg = loc.cfg
        hull = to_wgs(Polygon(np.vstack([np.array(f.poly_utm.exterior.coords) for f in loc.farms])).convex_hull.buffer(150))
        loc_rows.append({"code": cfg["code"], "name": cfg["name"], "region": cfg["region"], "zone": cfg["zone"],
                         "description": cfg["description"], "elevation_m": cfg["elevation_m"],
                         "agro_ecological_zone": cfg["aez"], "mean_annual_rainfall_mm": cfg["annual_rain_mm"],
                         "dominant_soil": cfg["dominant_soil"], "lon": cfg["lon"], "lat": cfg["lat"],
                         "boundary_wkt": hull.wkt})
        feats_geo["locations"].append({"type": "Feature", "geometry": mapping(hull),
                                       "properties": {"code": cfg["code"], "name": cfg["name"], "label": C.SYNTHETIC_LABEL}})
        wlon, wlat = TO_WGS.transform(*loc.weather_station_xy)
        station_rows.append({"station_code": f"{cfg['code']}-AWS", "location_code": cfg["code"], "farm_code": None,
                             "plot_code": None, "station_type": "WEATHER_STATION", "device_model": "Synthetic AWS-2000",
                             "lon": wlon, "lat": wlat, "sensor_depth_cm": None, "status": "ACTIVE"})
        for farm in loc.farms:
            fw = to_wgs(farm.poly_utm)
            farm_rows.append({"code": farm.code, "location_code": cfg["code"], "name": farm.name,
                              "manager_name": f"Synthetic manager {farm.code}", "management_type": farm.management_type,
                              "irrigation_system": farm.irrigation_system, "boundary_wkt": fw.wkt,
                              "delay_days": farm.delay_days, "deficit_fraction": farm.deficit_fraction})
            feats_geo["farms"].append({"type": "Feature", "geometry": mapping(fw),
                                       "properties": {"code": farm.code, "name": farm.name, "location": cfg["code"],
                                                      "irrigation_system": farm.irrigation_system, "label": C.SYNTHETIC_LABEL}})
            for plot in farm.plots:
                pw = to_wgs(plot.poly_utm)
                s = plot.soil
                plot_rows.append({"code": plot.code, "farm_code": farm.code, "plot_number": plot.number,
                                  "boundary_wkt": pw.wkt, "elevation_m": round(plot.elevation_m, 1),
                                  "slope_pct": round(plot.slope_pct, 2), "heterogeneity": plot.heterogeneity,
                                  "area_ha_utm": round(plot.poly_utm.area / 1e4, 4)})
                feats_geo["plots"].append({"type": "Feature", "geometry": mapping(pw),
                                           "properties": {"code": plot.code, "farm": farm.code, "location": cfg["code"],
                                                          "area_ha": round(plot.poly_utm.area / 1e4, 4), "label": C.SYNTHETIC_LABEL}})
                sr = stable_rng(50, li, farm.number, plot.number)
                for k, (top, bot) in enumerate([(0, 30), (30, 60)]):
                    pt_utm = Point(plot.poly_utm.centroid.x + sr.uniform(-30, 30), plot.poly_utm.centroid.y + sr.uniform(-30, 30))
                    lon, lat = TO_WGS.transform(pt_utm.x, pt_utm.y)
                    deeper = k == 1
                    clay = np.clip(s["clay"] + (0.04 if deeper else 0) + sr.normal(0, 0.01), 0.1, 0.8)
                    sand = np.clip(s["sand"] - (0.02 if deeper else 0) + sr.normal(0, 0.01), 0.03, 0.7)
                    silt = 1 - clay - sand
                    om = max(0.3, s["om"] * (0.6 if deeper else 1.0) + sr.normal(0, 0.1))
                    wp, fc, sat = saxton_rawls(sand, clay, om)
                    soil_rows.append({
                        "plot_code": plot.code, "sample_code": f"{plot.code}-S{k + 1}", "lon": lon, "lat": lat,
                        "sample_date": "2026-09-20", "depth_top_cm": top, "depth_bottom_cm": bot,
                        "ph": round(s["ph"] + (0.15 if deeper else 0) + sr.normal(0, 0.05), 2),
                        "ec_ds_m": round(s["ec"] * sr.uniform(0.9, 1.1), 3),
                        "organic_matter_pct": round(om, 2), "total_n_pct": round(s["total_n"] * (0.6 if deeper else 1), 3),
                        "available_p_ppm": round(s["avail_p"] * (0.5 if deeper else 1), 1),
                        "exchangeable_k_cmol_kg": round(s["exch_k"], 2), "cec_cmol_kg": round(s["cec"], 1),
                        "sand_pct": round(sand * 100, 1), "silt_pct": round(silt * 100, 1), "clay_pct": round(clay * 100, 1),
                        "texture_class": texture_class(sand, clay), "bulk_density_g_cm3": round(s["bulk_density"] + (0.08 if deeper else 0), 2),
                        "field_capacity_vwc": round(fc, 4), "wilting_point_vwc": round(wp, 4), "saturation_vwc": round(sat, 4),
                        "available_water_capacity_mm_m": round(1000 * (fc - wp), 1), "soil_depth_cm": round(s["depth"], 0),
                        "lab_method": "Synthetic (Saxton & Rawls 2006 pedotransfer)", "data_label": C.SYNTHETIC_LABEL,
                    })
                    feats_geo["soil_samples"].append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [lon, lat]},
                                                      "properties": {"sample_code": f"{plot.code}-S{k + 1}", "depth": f"{top}-{bot} cm",
                                                                     "label": C.SYNTHETIC_LABEL}})
                slon, slat = TO_WGS.transform(*plot.sensor_xy)
                fault = FAULTS.get(plot.code)
                station_rows.append({"station_code": f"{plot.code}-SN", "location_code": cfg["code"], "farm_code": farm.code,
                                     "plot_code": plot.code, "station_type": "SOIL_NODE",
                                     "device_model": "Synthetic ESP32 + capacitive VWC probe",
                                     "lon": slon, "lat": slat, "sensor_depth_cm": 30.0,
                                     "status": {"STUCK": "WARNING", "OFFLINE": "OFFLINE", "OUT_OF_RANGE": "WARNING"}.get(fault, "ACTIVE")})
            for it in farm.infrastructure:
                g = to_wgs(it["geom"])
                status, comm = VALVE_FAULTS.get(it.get("plot_code", ""), ("OPERATIONAL", "ONLINE")) if it["infra_type"] == "VALVE" else ("OPERATIONAL", "ONLINE")
                infra_rows.append({"code": it["code"], "location_code": cfg["code"], "farm_code": farm.code,
                                   "plot_code": it.get("plot_code"), "infra_type": it["infra_type"], "geom_wkt": g.wkt,
                                   "capacity_m3_h": it.get("capacity_m3_h"), "application_rate_mm_h": it.get("application_rate_mm_h"),
                                   "application_efficiency": it.get("application_efficiency"),
                                   "length_m": round(it["geom"].length, 1) if it["geom"].geom_type == "LineString" else None,
                                   "operational_status": status, "comm_status": comm})
                feats_geo["infrastructure"].append({"type": "Feature", "geometry": mapping(g),
                                                    "properties": {"code": it["code"], "type": it["infra_type"], "label": C.SYNTHETIC_LABEL}})
    for s in station_rows:
        feats_geo["stations"].append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [s["lon"], s["lat"]]},
                                      "properties": {"code": s["station_code"], "type": s["station_type"], "label": C.SYNTHETIC_LABEL}})

    pd.DataFrame(loc_rows).to_csv(out_dir / "locations.csv", index=False)
    pd.DataFrame(farm_rows).to_csv(out_dir / "farms.csv", index=False)
    pd.DataFrame(plot_rows).to_csv(out_dir / "plots.csv", index=False)
    pd.DataFrame(soil_rows).to_csv(out_dir / "soil_properties.csv", index=False)
    pd.DataFrame(station_rows).to_csv(out_dir / "sensor_stations.csv", index=False)
    pd.DataFrame(infra_rows).to_csv(out_dir / "irrigation_infrastructure.csv", index=False)
    geo_dir = out_dir / "geojson"
    geo_dir.mkdir(exist_ok=True)
    for name, feats in feats_geo.items():
        (geo_dir / f"{name}.geojson").write_text(json.dumps(
            {"type": "FeatureCollection", "name": name, "label": C.SYNTHETIC_LABEL, "crs_note": "EPSG:4326",
             "features": feats}, separators=(",", ":")))
    log("spatial layers written")

    # ---- historical seasons --------------------------------------------------
    crop_rows, yield_rows, train_rows = [], [], []
    for year in C.HISTORICAL_SEASONS:
        res = simulate_season(locations, year, current=False)
        for r in res["plot_seasons"]:
            m = r["mgmt"]
            crop_rows.append(_crop_row(r))
            yield_rows.append({"plot_code": r["plot_code"], "season_label": r["season_label"],
                               "harvest_date": r["harvest_date"].isoformat(),
                               "grain_yield_t_ha": round(r["yield"]["grain_yield_t_ha"], 3),
                               "biomass_t_ha": round(r["yield"]["biomass_t_ha"], 2),
                               "grain_moisture_pct": 12.5, "measurement_method": "Synthetic crop-cut (simulated)",
                               "data_label": C.SYNTHETIC_LABEL})
            train_rows.append({"plot_code": r["plot_code"], "season_label": r["season_label"],
                               "location_code": r["loc_code"], "farm_code": r["farm_code"],
                               **_round_feats(r["features"]), "grain_yield_t_ha": round(r["yield"]["grain_yield_t_ha"], 3)})
        log(f"season {C.season_label(year)} simulated")

    # ---- current season ----------------------------------------------------
    cur = simulate_season(locations, C.CURRENT_SEASON, current=True)
    cur_feature_rows = []
    growth_rows, event_rows = [], []
    sensor_frames = []
    plot_lookup = {p.code: (loc, f, p) for loc in locations for f in loc.farms for p in f.plots}
    for r in cur["plot_seasons"]:
        crop_rows.append(_crop_row(r))
        cur_feature_rows.append({"plot_code": r["plot_code"], "season_label": r["season_label"],
                                 "location_code": r["loc_code"], "farm_code": r["farm_code"], **_round_feats(r["features"])})
        loc, farm, plot = plot_lookup[r["plot_code"]]
        info = cur["sims"][plot.code]
        sim = info["sim"]
        crop = WheatParameters()
        ds = sim["daily"]
        sow = info["mgmt"]["sowing_date"]
        for _, row in ds.iterrows():
            if row.das % 7 != 3:
                continue
            g = growth_state_at(ds, int(row.das), info["factors"], info["mgmt"])
            stage, zadoks = crop.growth_stage(row.das)
            cc = 100 * (1 - math.exp(-0.55 * g["lai"]))
            growth_rows.append({"plot_code": plot.code, "season_label": r["season_label"], "observed_on": row.date.isoformat(),
                                "das": int(row.das), "growth_stage": stage, "zadoks_code": zadoks,
                                "plant_height_cm": round(95 / (1 + math.exp(-0.09 * (row.das - 55))) * (0.8 + 0.2 * g["w"]), 1),
                                "lai": round(g["lai"], 2), "canopy_cover_pct": round(cc, 1),
                                "disease_score": g["disease_score"], "disease_type": "Yellow rust" if g["disease_score"] > 0 else None,
                                "water_stress_index": round(1 - float(ds[(ds.das <= row.das) & (ds.das > row.das - 7)].ks.mean()), 3),
                                "data_label": C.SYNTHETIC_LABEL})
        for e in sim["events"]:
            event_rows.append({"plot_code": plot.code,
                               "started_at": (e["started_at"] - timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                               "ended_at": (e["ended_at"] - timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                               "planned_duration_min": round(e["duration_min"], 1),
                               "applied_depth_mm": round(e["applied_depth_mm"], 2),
                               "volume_m3": round(e["applied_depth_mm"] * plot.poly_utm.area / 1e4 * 10, 1),
                               "trigger_type": "RECOMMENDATION", "operating_mode": "AUTOMATIC",
                               "actuation": "SIMULATED", "status": "COMPLETED",
                               "notes": "Simulated irrigation (synthetic water balance). No physical pump or valve was operated."})
        sensor_frames.append(sensor_series(plot, farm, loc, sim, stable_rng(60, zlib.crc32(plot.code.encode()))))
    log("current season simulated")

    sensors = pd.concat(sensor_frames, ignore_index=True)
    sensors.to_csv(out_dir / "sensor_observations_hourly.csv.gz", index=False, compression="gzip")
    weather_rows, weather_hourly_rows = [], []
    end_local = datetime.fromisoformat(C.DATA_END_LOCAL)
    for loc in locations:
        d = cur["weather_daily"][loc.code]
        d = d[d.date <= end_local.date()]
        for _, w in d.iterrows():
            weather_rows.append({"station_code": f"{loc.code}-AWS", "location_code": loc.code,
                                 "date": w.date.isoformat(), "observed_at": f"{w.date.isoformat()}T21:00:00Z",
                                 "tmin_c": round(w.tmin_c, 2), "tmax_c": round(w.tmax_c, 2), "air_temp_c": round(w.air_temp_c, 2),
                                 "relative_humidity_pct": round(w.relative_humidity_pct, 1), "rh_min_pct": round(w.rh_min_pct, 1),
                                 "rh_max_pct": round(w.rh_max_pct, 1), "wind_speed_2m_ms": round(w.wind_speed_2m_ms, 2),
                                 "solar_radiation_mj_m2": round(w.solar_radiation_mj_m2, 2), "rainfall_mm": round(w.rainfall_mm, 2),
                                 "et0_mm": round(w.et0_mm, 3), "et0_method": "FAO-56 Penman-Monteith",
                                 "rain_forecast_24h_mm": round(w.rain_forecast_24h_mm, 2), "data_label": C.SYNTHETIC_LABEL})
        hh = cur["weather_hourly"][loc.code]
        hh = hh[(hh.ts >= datetime.combine(C.season_start(C.CURRENT_SEASON), datetime.min.time())) & (hh.ts <= end_local)]
        for _, w in hh.iterrows():
            weather_hourly_rows.append({"station_code": f"{loc.code}-AWS", "location_code": loc.code,
                                        "observed_at": (w.ts - timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                                        "air_temp_c": round(w.air_temp_c, 2), "relative_humidity_pct": round(w.relative_humidity_pct, 1),
                                        "rainfall_mm": round(w.rainfall_mm, 2), "data_label": C.SYNTHETIC_LABEL})
    pd.DataFrame(weather_rows).to_csv(out_dir / "weather_daily.csv", index=False)
    pd.DataFrame(weather_hourly_rows).to_csv(out_dir / "weather_hourly.csv.gz", index=False, compression="gzip")
    pd.DataFrame(crop_rows).to_csv(out_dir / "crop_information.csv", index=False)
    pd.DataFrame(growth_rows).to_csv(out_dir / "crop_growth_observations.csv", index=False)
    pd.DataFrame(event_rows).to_csv(out_dir / "irrigation_events.csv", index=False)
    pd.DataFrame(yield_rows).to_csv(out_dir / "yield_observations.csv", index=False)
    pd.DataFrame(train_rows).to_csv(out_dir / "yield_training_dataset.csv", index=False)
    pd.DataFrame(cur_feature_rows).to_csv(out_dir / "current_season_features.csv", index=False)
    log("tables written; rendering rasters")
    raster_meta = render_rasters(locations, cur, out_dir / "imagery")
    pd.DataFrame(raster_meta).to_csv(out_dir / "imagery_catalog.csv", index=False)
    manifest = {
        "label": C.SYNTHETIC_LABEL, "master_seed": C.MASTER_SEED, "storage_crs": f"EPSG:{C.STORAGE_EPSG}",
        "metric_crs": f"EPSG:{C.UTM_EPSG}", "current_season": C.season_label(C.CURRENT_SEASON),
        "data_end_local": C.DATA_END_LOCAL, "historical_seasons": [C.season_label(y) for y in C.HISTORICAL_SEASONS],
        "counts": {"locations": len(loc_rows), "farms": len(farm_rows), "plots": len(plot_rows),
                   "soil_samples": len(soil_rows), "stations": len(station_rows), "infrastructure": len(infra_rows),
                   "sensor_rows": len(sensors), "weather_daily": len(weather_rows), "irrigation_events": len(event_rows),
                   "yield_observations": len(yield_rows), "training_samples": len(train_rows), "rasters": len(raster_meta)},
        "injected_faults": {"sensors": FAULTS, "valves": {k: v[0] for k, v in VALVE_FAULTS.items()}},
        "disclaimer": "All values are generated by app/synthetic/generator.py. They are not measurements and must not be "
                      "used for agronomic decisions on real fields.",
    }
    (out_dir / "MANIFEST.json").write_text(json.dumps(manifest, indent=2))
    log(json.dumps(manifest["counts"]))
    return manifest


def _crop_row(r: dict) -> dict:
    m = r["mgmt"]
    crop = WheatParameters()
    loc_code = r["loc_code"]
    farm_sys = {"F1": "SPRINKLER", "F2": "SPRINKLER", "F3": "DRIP", "F4": "FURROW"}[r["farm_code"].split("-")[1]]
    return {"plot_code": r["plot_code"], "season_label": r["season_label"], "crop_type": "WHEAT",
            "variety": m["variety"], "sowing_date": m["sowing_date"].isoformat(),
            "expected_harvest_date": (m["sowing_date"] + timedelta(days=crop.season_length)).isoformat(),
            "seed_rate_kg_ha": m["seed_rate"], "fertilizer_n_kg_ha": round(m["n_fert"], 1),
            "fertilizer_p_kg_ha": round(m["p_fert"], 1), "previous_crop": m["previous_crop"],
            "irrigation_method": farm_sys, "kc_ini": crop.kc_ini, "kc_mid": crop.kc_mid, "kc_end": crop.kc_end,
            "l_ini": crop.l_ini, "l_dev": crop.l_dev, "l_mid": crop.l_mid, "l_late": crop.l_late,
            "zr_min_m": crop.zr_min_m, "zr_max_m": crop.zr_max_m, "p_base": crop.p_base,
            "location_code": loc_code, "data_label": C.SYNTHETIC_LABEL}


def _round_feats(f: dict) -> dict:
    return {k: (round(v, 5) if isinstance(v, float) else v) for k, v in f.items()}
