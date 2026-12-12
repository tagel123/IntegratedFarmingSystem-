"""Configuration of the three demonstration locations.

ALL COORDINATES, FARMS, PLOTS AND VALUES DERIVED FROM THIS FILE ARE
SYNTHETIC DEMONSTRATION DATA. Location centres are approximate positions of the
named towns/research areas, used only to place a plausible synthetic layout;
farm and plot boundaries do not represent real land parcels.
"""
from __future__ import annotations

from datetime import date

SYNTHETIC_LABEL = "SYNTHETIC DEMONSTRATION DATA"
MASTER_SEED = 20261212
UTM_EPSG = 32637          # WGS 84 / UTM zone 37N
STORAGE_EPSG = 4326       # WGS 84 geographic
LOCAL_UTC_OFFSET_H = 3    # East Africa Time

# Current (in-progress) demonstration season and the reproducible data cut-off.
CURRENT_SEASON = 2026
DATA_END_LOCAL = "2026-12-10T18:00:00"  # last synthetic observation (local time)
IMAGE_MONTH_DAY = (12, 5)               # acquisition date of the mid-season image (every season)
HISTORICAL_SEASONS = list(range(2019, 2026))  # 2019/20 ... 2025/26 (harvested, used for model training)
SEASON_START = (10, 1)                  # earliest sowing date (month, day)
FARMS_PER_LOCATION = 4
PLOT_GRID = (2, 3)                      # rows x cols per farm
PLOT_SIZE_M = (100.0, 100.0)            # ~1 ha plots
PLOT_GAP_M = 6.0                        # farm roads between plots

WHEAT_VARIETIES = {
    # name: relative yield potential factor (synthetic)
    "Kakaba": 1.00, "Danda'a": 1.02, "Ogolcho": 0.97, "Kingbird": 1.04, "Hidase": 1.01, "Wane": 1.03,
}

IRRIGATION_SYSTEMS = {
    # application rate (mm/h), application efficiency (Ea)
    "SPRINKLER": (8.0, 0.75),
    "DRIP": (4.0, 0.90),
    "FURROW": (25.0, 0.60),
}

LOCATIONS = [
    {
        "code": "BSH", "name": "Bishoftu", "region": "Oromia", "zone": "East Shewa",
        "lat": 8.752, "lon": 38.978, "elevation_m": 1900.0,
        "aez": "Tepid moist mid-highlands", "annual_rain_mm": 850.0, "dominant_soil": "Vertisol",
        "description": "Bishoftu (Debre Zeit) area, central Rift margin; heavy clay Vertisols.",
        # soil baseline: sand, clay fraction, OM %, pH, EC, depth cm
        "soil": {"sand": 0.16, "clay": 0.58, "om": 2.4, "ph": 7.1, "ec": 0.25, "depth": 150.0,
                 "bg": (0.075, 0.095, 0.125, 0.150)},
        # dry-season climate (Oct-Feb): tmax, tmin (degC), RH %, wind m/s, sunshine fraction
        "climate": {"tmax": 26.5, "tmin": 9.5, "rh": 52.0, "wind": 2.3, "sun": 0.72,
                    "rain_prob": {10: 0.18, 11: 0.06, 12: 0.04, 1: 0.05, 2: 0.10, 3: 0.18},
                    "rain_mean": 7.0},
        "yield_potential": 5.6, "n_soil_kg": 30.0,
    },
    {
        "code": "AMB", "name": "Ambo", "region": "Oromia", "zone": "West Shewa",
        "lat": 8.981, "lon": 37.856, "elevation_m": 2120.0,
        "aez": "Tepid moist mid-highlands", "annual_rain_mm": 1050.0, "dominant_soil": "Nitisol / Vertisol",
        "description": "Ambo area, western highlands; clay-loam Nitisols with Vertic inclusions.",
        "soil": {"sand": 0.24, "clay": 0.46, "om": 3.0, "ph": 6.2, "ec": 0.18, "depth": 130.0,
                 "bg": (0.085, 0.120, 0.150, 0.180)},
        "climate": {"tmax": 25.0, "tmin": 8.5, "rh": 58.0, "wind": 1.9, "sun": 0.66,
                    "rain_prob": {10: 0.25, 11: 0.10, 12: 0.07, 1: 0.07, 2: 0.14, 3: 0.22},
                    "rain_mean": 8.0},
        "yield_potential": 5.2, "n_soil_kg": 35.0,
    },
    {
        "code": "ASL", "name": "Asella Agricultural Research Center", "region": "Oromia", "zone": "Arsi",
        "lat": 7.958, "lon": 39.128, "elevation_m": 2420.0,
        "aez": "Cool moist highlands", "annual_rain_mm": 1150.0, "dominant_soil": "Nitisol (acidic)",
        "description": "Asella research area, Arsi highlands; acidic Nitisols, high wheat potential.",
        "soil": {"sand": 0.26, "clay": 0.44, "om": 3.6, "ph": 5.4, "ec": 0.12, "depth": 160.0,
                 "bg": (0.090, 0.135, 0.165, 0.195)},
        "climate": {"tmax": 22.0, "tmin": 6.5, "rh": 62.0, "wind": 2.6, "sun": 0.64,
                    "rain_prob": {10: 0.22, 11: 0.09, 12: 0.06, 1: 0.07, 2: 0.15, 3: 0.24},
                    "rain_mean": 7.5},
        "yield_potential": 6.1, "n_soil_kg": 40.0,
    },
]


def season_label(year: int) -> str:
    return f"{year}/{str(year + 1)[-2:]}"


def season_start(year: int) -> date:
    return date(year, *SEASON_START)


def image_date(year: int) -> date:
    return date(year, *IMAGE_MONTH_DAY)
