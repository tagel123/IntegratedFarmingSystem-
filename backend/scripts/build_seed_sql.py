"""Build database/seed/03_seed_synthetic.sql from the CSV files in data/synthetic.

The generated script is plain psql: it creates TEMP staging tables whose columns
match the CSV headers, loads them with client-side \\copy (so it works both in the
PostGIS container's /docker-entrypoint-initdb.d and from a developer machine) and
inserts into the schema tables with geometry construction and type casts.

    psql -v datadir=/abs/path/to/data/synthetic -f database/seed/03_seed_synthetic.sql
"""
import csv
import gzip
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data" / "synthetic"
OUT = ROOT / "database" / "seed" / "03_seed_synthetic.sql"

FILES = {
    "stg_locations": "locations.csv",
    "stg_farms": "farms.csv",
    "stg_plots": "plots.csv",
    "stg_soil": "soil_properties.csv",
    "stg_stations": "sensor_stations.csv",
    "stg_infra": "irrigation_infrastructure.csv",
    "stg_crop": "crop_information.csv",
    "stg_growth": "crop_growth_observations.csv",
    "stg_events": "irrigation_events.csv",
    "stg_yield": "yield_observations.csv",
    "stg_train": "yield_training_dataset.csv",
    "stg_current": "current_season_features.csv",
    "stg_weather_daily": "weather_daily.csv",
    "stg_weather_hourly": "weather_hourly.csv.gz",
    "stg_sensors": "sensor_observations_hourly.csv.gz",
    "stg_imagery": "imagery_catalog.csv",
}

BODY = r"""
-- ---------------------------------------------------------------- core spatial
INSERT INTO locations (code, name, region, zone, description, elevation_m, agro_ecological_zone,
                       mean_annual_rainfall_mm, dominant_soil, centroid, boundary, data_source, is_synthetic, metadata)
SELECT code, name, region, zone, description, elevation_m::float, agro_ecological_zone, mean_annual_rainfall_mm::float,
       dominant_soil, ST_SetSRID(ST_MakePoint(lon::float, lat::float), 4326),
       ST_Multi(ST_GeomFromText(boundary_wkt, 4326)), 'SYNTHETIC', TRUE,
       jsonb_build_object('label', 'SYNTHETIC DEMONSTRATION DATA', 'note', 'Centre approximates the named area; layout is synthetic')
FROM stg_locations;

INSERT INTO farms (location_id, code, name, manager_name, management_type, irrigation_system, boundary, metadata)
SELECT l.location_id, f.code, f.name, f.manager_name, f.management_type, f.irrigation_system,
       ST_Multi(ST_GeomFromText(f.boundary_wkt, 4326)),
       jsonb_build_object('label', 'SYNTHETIC DEMONSTRATION DATA', 'sim_response_delay_days', f.delay_days::int,
                          'sim_deficit_fraction', f.deficit_fraction::float)
FROM stg_farms f JOIN locations l ON l.code = f.location_code;

INSERT INTO agricultural_plots (farm_id, code, plot_number, current_crop, boundary, elevation_m, slope_pct, metadata)
SELECT f.farm_id, p.code, p.plot_number::int, 'WHEAT', ST_Multi(ST_GeomFromText(p.boundary_wkt, 4326)),
       p.elevation_m::float, p.slope_pct::float,
       jsonb_build_object('label', 'SYNTHETIC DEMONSTRATION DATA', 'sim_heterogeneity', p.heterogeneity::float)
FROM stg_plots p JOIN farms f ON f.code = p.farm_code;

INSERT INTO soil_properties (plot_id, sample_code, sampling_point, sample_date, depth_top_cm, depth_bottom_cm, ph, ec_ds_m,
       organic_matter_pct, total_n_pct, available_p_ppm, exchangeable_k_cmol_kg, cec_cmol_kg, sand_pct, silt_pct, clay_pct,
       texture_class, bulk_density_g_cm3, field_capacity_vwc, wilting_point_vwc, saturation_vwc,
       available_water_capacity_mm_m, soil_depth_cm, lab_method)
SELECT p.plot_id, s.sample_code, ST_SetSRID(ST_MakePoint(s.lon::float, s.lat::float), 4326), s.sample_date::date,
       s.depth_top_cm::float, s.depth_bottom_cm::float, s.ph::float, s.ec_ds_m::float, s.organic_matter_pct::float,
       s.total_n_pct::float, s.available_p_ppm::float, s.exchangeable_k_cmol_kg::float, s.cec_cmol_kg::float,
       s.sand_pct::float, s.silt_pct::float, s.clay_pct::float, s.texture_class, s.bulk_density_g_cm3::float,
       s.field_capacity_vwc::float, s.wilting_point_vwc::float, s.saturation_vwc::float,
       s.available_water_capacity_mm_m::float, s.soil_depth_cm::float, s.lab_method
FROM stg_soil s JOIN agricultural_plots p ON p.code = s.plot_code;

INSERT INTO iot_sensor_stations (station_code, location_id, farm_id, plot_id, station_type, device_model, geom,
       sensor_depth_cm, install_date, status, mqtt_topic, firmware)
SELECT s.station_code, l.location_id, f.farm_id, p.plot_id, s.station_type, s.device_model,
       ST_SetSRID(ST_MakePoint(s.lon::float, s.lat::float), 4326), nullif(s.sensor_depth_cm, '')::float,
       DATE '2026-09-25', s.status, 'agri/' || l.code || '/' || s.station_code || '/telemetry', 'synthetic-1.0'
FROM stg_stations s
JOIN locations l ON l.code = s.location_code
LEFT JOIN farms f ON f.code = nullif(s.farm_code, '')
LEFT JOIN agricultural_plots p ON p.code = nullif(s.plot_code, '');

INSERT INTO irrigation_infrastructure (code, location_id, farm_id, plot_id, infra_type, geom, capacity_m3_h,
       application_rate_mm_h, application_efficiency, length_m, operational_status, comm_status, last_heartbeat)
SELECT i.code, l.location_id, f.farm_id, p.plot_id, i.infra_type, ST_GeomFromText(i.geom_wkt, 4326),
       nullif(i.capacity_m3_h, '')::float, nullif(i.application_rate_mm_h, '')::float,
       nullif(i.application_efficiency, '')::float, nullif(i.length_m, '')::float, i.operational_status, i.comm_status,
       TIMESTAMPTZ '2026-12-10 15:00:00+00'
FROM stg_infra i
JOIN locations l ON l.code = i.location_code
LEFT JOIN farms f ON f.code = i.farm_code
LEFT JOIN agricultural_plots p ON p.code = nullif(i.plot_code, '');

INSERT INTO irrigation_control_state (farm_id, operating_mode)
SELECT farm_id, CASE WHEN management_type = 'RESEARCH_STATION' THEN 'AUTOMATIC' ELSE 'MANUAL' END FROM farms;

-- ---------------------------------------------------------------- crop and yield
INSERT INTO crop_information (plot_id, season_label, crop_type, variety, sowing_date, expected_harvest_date, seed_rate_kg_ha,
       fertilizer_n_kg_ha, fertilizer_p_kg_ha, previous_crop, irrigation_method, kc_ini, kc_mid, kc_end, l_ini, l_dev, l_mid,
       l_late, zr_min_m, zr_max_m, p_base)
SELECT p.plot_id, c.season_label, c.crop_type, c.variety, c.sowing_date::date, c.expected_harvest_date::date,
       c.seed_rate_kg_ha::float, c.fertilizer_n_kg_ha::float, c.fertilizer_p_kg_ha::float, c.previous_crop, c.irrigation_method,
       c.kc_ini::float, c.kc_mid::float, c.kc_end::float, c.l_ini::int, c.l_dev::int, c.l_mid::int, c.l_late::int,
       c.zr_min_m::float, c.zr_max_m::float, c.p_base::float
FROM stg_crop c JOIN agricultural_plots p ON p.code = c.plot_code;

INSERT INTO crop_growth_observations (crop_id, plot_id, observed_on, das, growth_stage, zadoks_code, plant_height_cm, lai,
       canopy_cover_pct, disease_score, disease_type, water_stress_index)
SELECT ci.crop_id, p.plot_id, g.observed_on::date, g.das::int, g.growth_stage, g.zadoks_code::int, g.plant_height_cm::float,
       g.lai::float, g.canopy_cover_pct::float, g.disease_score::int, nullif(g.disease_type, ''), g.water_stress_index::float
FROM stg_growth g
JOIN agricultural_plots p ON p.code = g.plot_code
JOIN crop_information ci ON ci.plot_id = p.plot_id AND ci.season_label = g.season_label;

INSERT INTO yield_observations (plot_id, season_label, harvest_date, grain_yield_t_ha, biomass_t_ha, grain_moisture_pct,
       harvested_area_ha, total_production_t, measurement_method)
SELECT p.plot_id, y.season_label, y.harvest_date::date, y.grain_yield_t_ha::float, y.biomass_t_ha::float,
       y.grain_moisture_pct::float, p.area_ha, round((y.grain_yield_t_ha::float * p.area_ha)::numeric, 3), y.measurement_method
FROM stg_yield y JOIN agricultural_plots p ON p.code = y.plot_code;

CREATE OR REPLACE FUNCTION pg_temp.numeric_jsonb(j jsonb) RETURNS jsonb LANGUAGE sql AS $$
  SELECT coalesce(jsonb_object_agg(key, CASE
           WHEN value ~ '^-?[0-9]+(\.[0-9]+)?([eE][-+]?[0-9]+)?$' THEN to_jsonb(value::double precision)
           WHEN value = '' THEN 'null'::jsonb ELSE to_jsonb(value) END), '{}'::jsonb)
  FROM jsonb_each_text(j)
$$;

INSERT INTO yield_training_dataset (plot_id, season_label, features, grain_yield_t_ha)
SELECT p.plot_id, t.season_label,
       pg_temp.numeric_jsonb(to_jsonb(t) - 'plot_code' - 'season_label' - 'grain_yield_t_ha'), t.grain_yield_t_ha::float
FROM stg_train t JOIN agricultural_plots p ON p.code = t.plot_code;

INSERT INTO yield_training_dataset (plot_id, season_label, features, grain_yield_t_ha)
SELECT p.plot_id, t.season_label, pg_temp.numeric_jsonb(to_jsonb(t) - 'plot_code' - 'season_label'), NULL
FROM stg_current t JOIN agricultural_plots p ON p.code = t.plot_code;

-- ---------------------------------------------------------------- irrigation events
INSERT INTO irrigation_events (plot_id, valve_infra_id, started_at, ended_at, planned_duration_min, applied_depth_mm, volume_m3,
       trigger_type, operating_mode, actuation, status, notes)
SELECT p.plot_id, v.infra_id, e.started_at::timestamptz, e.ended_at::timestamptz, e.planned_duration_min::float,
       e.applied_depth_mm::float, e.volume_m3::float, e.trigger_type, e.operating_mode, e.actuation, e.status, e.notes
FROM stg_events e
JOIN agricultural_plots p ON p.code = e.plot_code
LEFT JOIN irrigation_infrastructure v ON v.code = e.plot_code || '-VALVE';

-- ---------------------------------------------------------------- weather
INSERT INTO weather_observations (station_id, location_id, observed_at, period, rainfall_mm, air_temp_c, tmin_c, tmax_c,
       relative_humidity_pct, rh_min_pct, rh_max_pct, wind_speed_2m_ms, solar_radiation_mj_m2, et0_mm, et0_method,
       rain_forecast_24h_mm)
SELECT s.station_id, s.location_id, w.observed_at::timestamptz, 'DAILY', w.rainfall_mm::float, w.air_temp_c::float,
       w.tmin_c::float, w.tmax_c::float, w.relative_humidity_pct::float, w.rh_min_pct::float, w.rh_max_pct::float,
       w.wind_speed_2m_ms::float, w.solar_radiation_mj_m2::float, w.et0_mm::float, w.et0_method, w.rain_forecast_24h_mm::float
FROM stg_weather_daily w JOIN iot_sensor_stations s ON s.station_code = w.station_code;

INSERT INTO weather_observations (station_id, location_id, observed_at, period, rainfall_mm, air_temp_c, relative_humidity_pct)
SELECT s.station_id, s.location_id, w.observed_at::timestamptz, 'HOURLY', w.rainfall_mm::float, w.air_temp_c::float,
       w.relative_humidity_pct::float
FROM stg_weather_hourly w JOIN iot_sensor_stations s ON s.station_code = w.station_code;

-- ---------------------------------------------------------------- soil-node telemetry
CREATE TEMP TABLE stg_sensor_ids AS
SELECT s.*, st.station_id, st.plot_id AS pid, st.location_id AS lid, s.timestamp_utc::timestamptz AS ts
FROM stg_sensors s JOIN iot_sensor_stations st ON st.station_code = s.sensor_id;

INSERT INTO soil_moisture_observations (station_id, plot_id, observed_at, depth_cm, vwc_pct, soil_temp_c, sensor_status, quality_flag)
SELECT station_id, pid, ts, 30, nullif(soil_moisture_vwc_pct, '')::float, nullif(soil_temp_c, '')::float, sensor_status, quality_flag
FROM stg_sensor_ids;

INSERT INTO humidity_observations (station_id, observed_at, relative_humidity_pct)
SELECT station_id, ts, nullif(relative_humidity_pct, '')::float FROM stg_sensor_ids;

INSERT INTO temperature_observations (station_id, observed_at, air_temp_c)
SELECT station_id, ts, nullif(air_temp_c, '')::float FROM stg_sensor_ids;

INSERT INTO weather_observations (station_id, location_id, observed_at, period, rainfall_mm, air_temp_c, relative_humidity_pct)
SELECT station_id, lid, ts, 'HOURLY', nullif(rainfall_mm, '')::float, nullif(air_temp_c, '')::float,
       nullif(relative_humidity_pct, '')::float
FROM stg_sensor_ids;

UPDATE iot_sensor_stations st SET last_seen = x.last_ts
FROM (SELECT station_id, max(observed_at) AS last_ts FROM weather_observations GROUP BY station_id) x
WHERE x.station_id = st.station_id;

-- ---------------------------------------------------------------- imagery catalogue (external GeoTIFF references)
INSERT INTO satellite_imagery (location_id, platform, product_id, acquired_at, cloud_cover_pct, processing_level, crs_epsg,
       resolution_m, band_names, scale_factor, nodata_value, width_px, height_px, file_path, footprint, metadata)
SELECT l.location_id, i.platform, replace(i.file, '.tif', ''), i.acquired_at::timestamptz, i.cloud_cover_pct::float,
       'L2A-like surface reflectance (synthetic)', 32637, i.resolution_m::float, ARRAY['green','red','red_edge','nir'],
       0.0001, 0, i.width::int, i.height::int, 'synthetic/imagery/' || i.file, ST_GeomFromText(i.footprint_wkt, 4326),
       jsonb_build_object('label', 'SYNTHETIC DEMONSTRATION DATA', 'band_wavelengths_nm', jsonb_build_object(
         'green', 560, 'red', 665, 'red_edge', 705, 'nir', 842))
FROM stg_imagery i JOIN locations l ON l.code = i.location_code WHERE i.kind = 'SATELLITE';

INSERT INTO uav_imagery (location_id, farm_id, sensor_model, acquired_at, flight_altitude_m, gsd_cm, crs_epsg, resolution_m,
       band_names, scale_factor, nodata_value, width_px, height_px, file_path, footprint, metadata)
SELECT l.location_id, f.farm_id, 'Synthetic 4-band multispectral camera', i.acquired_at::timestamptz,
       nullif(i.flight_altitude_m, '')::float, nullif(i.gsd_cm, '')::float, 32637, i.resolution_m::float,
       ARRAY['green','red','red_edge','nir'], 0.0001, 0, i.width::int, i.height::int, 'synthetic/imagery/' || i.file,
       ST_GeomFromText(i.footprint_wkt, 4326), jsonb_build_object('label', 'SYNTHETIC DEMONSTRATION DATA')
FROM stg_imagery i JOIN locations l ON l.code = i.location_code JOIN farms f ON f.code = i.farm_code WHERE i.kind = 'UAV';

ANALYZE;
"""


def headers(path: Path) -> list[str]:
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", newline="") as fh:
        return next(csv.reader(fh))


def main():
    parts = [
        "-- =============================================================================",
        "-- SYNTHETIC DEMONSTRATION DATA loader (generated by backend/scripts/build_seed_sql.py)",
        "-- Usage: psql -v datadir=/abs/path/data/synthetic -f database/seed/03_seed_synthetic.sql",
        "-- In Docker the data directory is mounted at /seed-data (the default).",
        "-- =============================================================================",
        "\\set ON_ERROR_STOP on",
        "\\if :{?datadir}",
        "\\else",
        "  \\set datadir /seed-data",
        "\\endif",
        "\\cd :datadir",
        "BEGIN;",
    ]
    for table, fname in FILES.items():
        cols = headers(DATA / fname)
        parts.append(f"CREATE TEMP TABLE {table} ({', '.join(f'{c} TEXT' for c in cols)}) ON COMMIT DROP;")
        if fname.endswith(".gz"):
            parts.append(f"\\copy {table} FROM PROGRAM 'gzip -dc {fname}' WITH (FORMAT csv, HEADER true)")
        else:
            parts.append(f"\\copy {table} FROM '{fname}' WITH (FORMAT csv, HEADER true)")
    parts.append(BODY)
    parts.append("COMMIT;")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("\n".join(parts) + "\n")
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
