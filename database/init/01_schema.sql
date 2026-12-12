-- =============================================================================
-- Integrated Smart Precision Agriculture Information System
-- PostgreSQL 16 / PostGIS 3.4 schema
--
-- Spatial reference systems
--   * Storage CRS for all vector geometries: EPSG:4326 (WGS 84 geographic).
--   * Metric CRS for areas, lengths and raster processing: EPSG:32637
--     (WGS 84 / UTM zone 37N), which covers Bishoftu, Ambo and Asella.
--     Areas are computed with ST_Area(ST_Transform(geom, 32637)).
--   * Rasters are stored as external GeoTIFF files (file_path) with their
--     footprint stored as a PostGIS polygon; this keeps the database light and
--     lets GDAL/Rasterio read Cloud-Optimised GeoTIFFs directly.
--
-- Provenance: every observational table carries data_source (SYNTHETIC,
-- SIMULATED, IOT_LIVE, FIELD, LAB, SATELLITE, UAV, UPLOAD, MODEL) and
-- is_synthetic so that SYNTHETIC DEMONSTRATION DATA can never be confused with
-- real measurements.
-- =============================================================================

CREATE EXTENSION IF NOT EXISTS postgis;
CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- ---------------------------------------------------------------------------
-- Domains and helper functions
-- ---------------------------------------------------------------------------
DO $$ BEGIN
  CREATE DOMAIN data_source_t AS TEXT
    CHECK (VALUE IN ('SYNTHETIC','SIMULATED','IOT_LIVE','FIELD','LAB','SATELLITE','UAV','UPLOAD','MODEL','EXTERNAL'));
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

DO $$ BEGIN
  CREATE DOMAIN quality_flag_t AS TEXT
    CHECK (VALUE IN ('VALID','MISSING','OUT_OF_RANGE','STUCK','SPIKE','INTERPOLATED','SUSPECT'));
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

CREATE OR REPLACE FUNCTION area_ha(g geometry) RETURNS double precision
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS
$$ SELECT ST_Area(ST_Transform(g, 32637)) / 10000.0 $$;

CREATE OR REPLACE FUNCTION trg_set_area_centroid() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.boundary IS NOT NULL THEN
    NEW.area_ha := round(area_ha(NEW.boundary)::numeric, 4);
    NEW.centroid := ST_PointOnSurface(NEW.boundary);
  END IF;
  RETURN NEW;
END $$;

-- ---------------------------------------------------------------------------
-- 24. System users (created first: referenced by many tables)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS system_users (
  user_id        SERIAL PRIMARY KEY,
  username       TEXT NOT NULL UNIQUE CHECK (username ~ '^[A-Za-z0-9_.-]{3,64}$'),
  email          TEXT UNIQUE,
  full_name      TEXT,
  password_hash  TEXT NOT NULL,
  role           TEXT NOT NULL CHECK (role IN ('ADMINISTRATOR','RESEARCHER','AGRONOMIST','FARM_MANAGER','GENERAL_USER')),
  organization   TEXT,
  is_active      BOOLEAN NOT NULL DEFAULT TRUE,
  created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
  last_login     TIMESTAMPTZ
);

-- ---------------------------------------------------------------------------
-- 1. Locations
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS locations (
  location_id              SERIAL PRIMARY KEY,
  code                     TEXT NOT NULL UNIQUE,
  name                     TEXT NOT NULL,
  region                   TEXT,
  zone                     TEXT,
  description              TEXT,
  elevation_m              DOUBLE PRECISION CHECK (elevation_m BETWEEN -200 AND 5000),
  agro_ecological_zone     TEXT,
  mean_annual_rainfall_mm  DOUBLE PRECISION CHECK (mean_annual_rainfall_mm >= 0),
  dominant_soil            TEXT,
  utm_epsg                 INTEGER NOT NULL DEFAULT 32637,
  centroid                 geometry(Point, 4326) NOT NULL,
  boundary                 geometry(MultiPolygon, 4326),
  area_ha                  DOUBLE PRECISION,
  data_source              data_source_t NOT NULL DEFAULT 'SYNTHETIC',
  is_synthetic             BOOLEAN NOT NULL DEFAULT TRUE,
  metadata                 JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at               TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT locations_boundary_valid CHECK (boundary IS NULL OR ST_IsValid(boundary))
);
CREATE INDEX IF NOT EXISTS locations_centroid_gix ON locations USING GIST (centroid);
CREATE INDEX IF NOT EXISTS locations_boundary_gix ON locations USING GIST (boundary);

CREATE OR REPLACE FUNCTION trg_location_area() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.boundary IS NOT NULL THEN NEW.area_ha := round(area_ha(NEW.boundary)::numeric, 4); END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS locations_area ON locations;
CREATE TRIGGER locations_area BEFORE INSERT OR UPDATE OF boundary ON locations
  FOR EACH ROW EXECUTE FUNCTION trg_location_area();

-- ---------------------------------------------------------------------------
-- 2. Farms
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS farms (
  farm_id            SERIAL PRIMARY KEY,
  location_id        INTEGER NOT NULL REFERENCES locations(location_id) ON DELETE CASCADE,
  code               TEXT NOT NULL UNIQUE,
  name               TEXT NOT NULL,
  manager_name       TEXT,
  management_type    TEXT CHECK (management_type IN ('RESEARCH_STATION','COMMERCIAL','SMALLHOLDER','COOPERATIVE')),
  irrigation_system  TEXT CHECK (irrigation_system IN ('SPRINKLER','DRIP','FURROW','CENTER_PIVOT','RAINFED')),
  boundary           geometry(MultiPolygon, 4326) NOT NULL,
  centroid           geometry(Point, 4326),
  area_ha            DOUBLE PRECISION,
  data_source        data_source_t NOT NULL DEFAULT 'SYNTHETIC',
  is_synthetic       BOOLEAN NOT NULL DEFAULT TRUE,
  metadata           JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT farms_boundary_valid CHECK (ST_IsValid(boundary))
);
CREATE INDEX IF NOT EXISTS farms_location_idx ON farms(location_id);
CREATE INDEX IF NOT EXISTS farms_boundary_gix ON farms USING GIST (boundary);
DROP TRIGGER IF EXISTS farms_area ON farms;
CREATE TRIGGER farms_area BEFORE INSERT OR UPDATE OF boundary ON farms
  FOR EACH ROW EXECUTE FUNCTION trg_set_area_centroid();

-- ---------------------------------------------------------------------------
-- 3. Agricultural plots
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS agricultural_plots (
  plot_id        SERIAL PRIMARY KEY,
  farm_id        INTEGER NOT NULL REFERENCES farms(farm_id) ON DELETE CASCADE,
  code           TEXT NOT NULL UNIQUE,
  plot_number    INTEGER,
  land_use       TEXT NOT NULL DEFAULT 'CROPLAND',
  current_crop   TEXT,
  boundary       geometry(MultiPolygon, 4326) NOT NULL,
  centroid       geometry(Point, 4326),
  area_ha        DOUBLE PRECISION,
  elevation_m    DOUBLE PRECISION,
  slope_pct      DOUBLE PRECISION CHECK (slope_pct IS NULL OR slope_pct BETWEEN 0 AND 100),
  status         TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE','FALLOW','INACTIVE')),
  data_source    data_source_t NOT NULL DEFAULT 'SYNTHETIC',
  is_synthetic   BOOLEAN NOT NULL DEFAULT TRUE,
  metadata       JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT plots_boundary_valid CHECK (ST_IsValid(boundary))
);
CREATE INDEX IF NOT EXISTS plots_farm_idx ON agricultural_plots(farm_id);
CREATE INDEX IF NOT EXISTS plots_boundary_gix ON agricultural_plots USING GIST (boundary);
CREATE INDEX IF NOT EXISTS plots_centroid_gix ON agricultural_plots USING GIST (centroid);
DROP TRIGGER IF EXISTS plots_area ON agricultural_plots;
CREATE TRIGGER plots_area BEFORE INSERT OR UPDATE OF boundary ON agricultural_plots
  FOR EACH ROW EXECUTE FUNCTION trg_set_area_centroid();

-- ---------------------------------------------------------------------------
-- 22. Uploaded datasets (referenced by observation tables for provenance)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS uploaded_datasets (
  dataset_id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id             INTEGER REFERENCES system_users(user_id) ON DELETE SET NULL,
  original_filename   TEXT NOT NULL,
  stored_path         TEXT NOT NULL,
  file_size_bytes     BIGINT NOT NULL CHECK (file_size_bytes >= 0),
  file_format         TEXT NOT NULL CHECK (file_format IN ('CSV','EXCEL','GEOJSON','SHAPEFILE_ZIP','GEOPACKAGE','GEOTIFF')),
  data_type           TEXT NOT NULL CHECK (data_type IN ('SOIL','IMAGERY_SATELLITE','IMAGERY_UAV','SPECTRAL','YIELD',
                                                         'CROP_OBSERVATION','IRRIGATION','WEATHER','SENSOR','FIELD_SURVEY')),
  status              TEXT NOT NULL DEFAULT 'UPLOADED' CHECK (status IN ('UPLOADED','VALIDATED','INVALID','CONFIRMED',
                                                         'PROCESSING','PROCESSED','FAILED','REJECTED')),
  checksum_sha256     TEXT,
  crs_detected        TEXT,
  metadata            JSONB NOT NULL DEFAULT '{}'::jsonb,
  quality_report      JSONB NOT NULL DEFAULT '{}'::jsonb,
  preview             JSONB NOT NULL DEFAULT '{}'::jsonb,
  location_id         INTEGER REFERENCES locations(location_id) ON DELETE SET NULL,
  farm_id             INTEGER REFERENCES farms(farm_id) ON DELETE SET NULL,
  plot_id             INTEGER REFERENCES agricultural_plots(plot_id) ON DELETE SET NULL,
  observation_date    DATE,
  analysis_type       TEXT,
  authorize_training  BOOLEAN NOT NULL DEFAULT FALSE,
  is_synthetic        BOOLEAN NOT NULL DEFAULT FALSE,
  provenance          JSONB NOT NULL DEFAULT '{}'::jsonb,
  result_summary      JSONB NOT NULL DEFAULT '{}'::jsonb,
  error_message       TEXT,
  uploaded_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
  confirmed_at        TIMESTAMPTZ,
  processed_at        TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS uploads_user_idx ON uploaded_datasets(user_id);
CREATE INDEX IF NOT EXISTS uploads_status_idx ON uploaded_datasets(status);

-- ---------------------------------------------------------------------------
-- 4. Soil properties (laboratory / field samples)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS soil_properties (
  soil_id                  SERIAL PRIMARY KEY,
  plot_id                  INTEGER REFERENCES agricultural_plots(plot_id) ON DELETE CASCADE,
  sample_code              TEXT UNIQUE,
  sampling_point           geometry(Point, 4326),
  sample_date              DATE,
  depth_top_cm             DOUBLE PRECISION NOT NULL DEFAULT 0 CHECK (depth_top_cm >= 0),
  depth_bottom_cm          DOUBLE PRECISION NOT NULL DEFAULT 30,
  ph                       DOUBLE PRECISION CHECK (ph BETWEEN 3 AND 10.5),
  ec_ds_m                  DOUBLE PRECISION CHECK (ec_ds_m >= 0 AND ec_ds_m < 50),
  organic_matter_pct       DOUBLE PRECISION CHECK (organic_matter_pct BETWEEN 0 AND 100),
  total_n_pct              DOUBLE PRECISION CHECK (total_n_pct BETWEEN 0 AND 5),
  available_p_ppm          DOUBLE PRECISION CHECK (available_p_ppm >= 0),
  exchangeable_k_cmol_kg   DOUBLE PRECISION CHECK (exchangeable_k_cmol_kg >= 0),
  cec_cmol_kg              DOUBLE PRECISION CHECK (cec_cmol_kg >= 0),
  sand_pct                 DOUBLE PRECISION CHECK (sand_pct BETWEEN 0 AND 100),
  silt_pct                 DOUBLE PRECISION CHECK (silt_pct BETWEEN 0 AND 100),
  clay_pct                 DOUBLE PRECISION CHECK (clay_pct BETWEEN 0 AND 100),
  texture_class            TEXT,
  bulk_density_g_cm3       DOUBLE PRECISION CHECK (bulk_density_g_cm3 BETWEEN 0.5 AND 2.2),
  field_capacity_vwc       DOUBLE PRECISION CHECK (field_capacity_vwc BETWEEN 0.05 AND 0.7),
  wilting_point_vwc        DOUBLE PRECISION CHECK (wilting_point_vwc BETWEEN 0.01 AND 0.5),
  saturation_vwc           DOUBLE PRECISION CHECK (saturation_vwc BETWEEN 0.2 AND 0.8),
  available_water_capacity_mm_m DOUBLE PRECISION CHECK (available_water_capacity_mm_m >= 0),
  soil_depth_cm            DOUBLE PRECISION CHECK (soil_depth_cm > 0),
  lab_method               TEXT,
  data_source              data_source_t NOT NULL DEFAULT 'SYNTHETIC',
  is_synthetic             BOOLEAN NOT NULL DEFAULT TRUE,
  uploaded_dataset_id      UUID REFERENCES uploaded_datasets(dataset_id) ON DELETE SET NULL,
  metadata                 JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at               TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT soil_depth_order CHECK (depth_bottom_cm > depth_top_cm),
  CONSTRAINT soil_wp_lt_fc CHECK (wilting_point_vwc IS NULL OR field_capacity_vwc IS NULL OR wilting_point_vwc < field_capacity_vwc),
  CONSTRAINT soil_texture_sum CHECK (sand_pct IS NULL OR silt_pct IS NULL OR clay_pct IS NULL
                                     OR abs(sand_pct + silt_pct + clay_pct - 100) <= 2)
);
CREATE INDEX IF NOT EXISTS soil_plot_idx ON soil_properties(plot_id);
CREATE INDEX IF NOT EXISTS soil_point_gix ON soil_properties USING GIST (sampling_point);

-- ---------------------------------------------------------------------------
-- 21. IoT sensor stations
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS iot_sensor_stations (
  station_id      SERIAL PRIMARY KEY,
  station_code    TEXT NOT NULL UNIQUE,
  location_id     INTEGER NOT NULL REFERENCES locations(location_id) ON DELETE CASCADE,
  farm_id         INTEGER REFERENCES farms(farm_id) ON DELETE SET NULL,
  plot_id         INTEGER REFERENCES agricultural_plots(plot_id) ON DELETE SET NULL,
  station_type    TEXT NOT NULL CHECK (station_type IN ('SOIL_NODE','WEATHER_STATION','FLOW_METER')),
  device_model    TEXT,
  geom            geometry(Point, 4326) NOT NULL,
  sensor_depth_cm DOUBLE PRECISION,
  install_date    DATE,
  status          TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE','WARNING','OFFLINE','MAINTENANCE','DECOMMISSIONED')),
  last_seen       TIMESTAMPTZ,
  mqtt_topic      TEXT,
  firmware        TEXT,
  calibration     JSONB NOT NULL DEFAULT '{}'::jsonb,
  data_source     data_source_t NOT NULL DEFAULT 'SYNTHETIC',
  is_synthetic    BOOLEAN NOT NULL DEFAULT TRUE,
  metadata        JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS stations_geom_gix ON iot_sensor_stations USING GIST (geom);
CREATE INDEX IF NOT EXISTS stations_plot_idx ON iot_sensor_stations(plot_id);

-- ---------------------------------------------------------------------------
-- 5. Soil moisture observations (time series)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS soil_moisture_observations (
  obs_id         BIGSERIAL PRIMARY KEY,
  station_id     INTEGER NOT NULL REFERENCES iot_sensor_stations(station_id) ON DELETE CASCADE,
  plot_id        INTEGER REFERENCES agricultural_plots(plot_id) ON DELETE SET NULL,
  observed_at    TIMESTAMPTZ NOT NULL,
  depth_cm       DOUBLE PRECISION NOT NULL DEFAULT 30,
  vwc_pct        DOUBLE PRECISION CHECK (vwc_pct IS NULL OR vwc_pct BETWEEN 0 AND 100),
  soil_temp_c    DOUBLE PRECISION CHECK (soil_temp_c IS NULL OR soil_temp_c BETWEEN -20 AND 70),
  sensor_status  TEXT NOT NULL DEFAULT 'OK',
  quality_flag   quality_flag_t NOT NULL DEFAULT 'VALID',
  data_source    data_source_t NOT NULL DEFAULT 'SYNTHETIC',
  is_synthetic   BOOLEAN NOT NULL DEFAULT TRUE,
  ingested_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (station_id, observed_at, depth_cm)
);
CREATE INDEX IF NOT EXISTS smo_plot_time_idx ON soil_moisture_observations(plot_id, observed_at DESC);
CREATE INDEX IF NOT EXISTS smo_time_idx ON soil_moisture_observations(observed_at DESC);

-- 7. Humidity observations
CREATE TABLE IF NOT EXISTS humidity_observations (
  obs_id                 BIGSERIAL PRIMARY KEY,
  station_id             INTEGER NOT NULL REFERENCES iot_sensor_stations(station_id) ON DELETE CASCADE,
  observed_at            TIMESTAMPTZ NOT NULL,
  relative_humidity_pct  DOUBLE PRECISION CHECK (relative_humidity_pct IS NULL OR relative_humidity_pct BETWEEN 0 AND 100),
  quality_flag           quality_flag_t NOT NULL DEFAULT 'VALID',
  data_source            data_source_t NOT NULL DEFAULT 'SYNTHETIC',
  is_synthetic           BOOLEAN NOT NULL DEFAULT TRUE,
  ingested_at            TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (station_id, observed_at)
);
CREATE INDEX IF NOT EXISTS hum_time_idx ON humidity_observations(station_id, observed_at DESC);

-- 8. Temperature observations
CREATE TABLE IF NOT EXISTS temperature_observations (
  obs_id         BIGSERIAL PRIMARY KEY,
  station_id     INTEGER NOT NULL REFERENCES iot_sensor_stations(station_id) ON DELETE CASCADE,
  observed_at    TIMESTAMPTZ NOT NULL,
  air_temp_c     DOUBLE PRECISION CHECK (air_temp_c IS NULL OR air_temp_c BETWEEN -30 AND 60),
  quality_flag   quality_flag_t NOT NULL DEFAULT 'VALID',
  data_source    data_source_t NOT NULL DEFAULT 'SYNTHETIC',
  is_synthetic   BOOLEAN NOT NULL DEFAULT TRUE,
  ingested_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (station_id, observed_at)
);
CREATE INDEX IF NOT EXISTS temp_time_idx ON temperature_observations(station_id, observed_at DESC);

-- 6. Weather observations (station hourly and daily summaries incl. ETo)
CREATE TABLE IF NOT EXISTS weather_observations (
  obs_id                 BIGSERIAL PRIMARY KEY,
  station_id             INTEGER NOT NULL REFERENCES iot_sensor_stations(station_id) ON DELETE CASCADE,
  location_id            INTEGER NOT NULL REFERENCES locations(location_id) ON DELETE CASCADE,
  observed_at            TIMESTAMPTZ NOT NULL,
  period                 TEXT NOT NULL CHECK (period IN ('HOURLY','DAILY')),
  rainfall_mm            DOUBLE PRECISION CHECK (rainfall_mm IS NULL OR rainfall_mm BETWEEN 0 AND 500),
  air_temp_c             DOUBLE PRECISION,
  tmin_c                 DOUBLE PRECISION,
  tmax_c                 DOUBLE PRECISION,
  relative_humidity_pct  DOUBLE PRECISION CHECK (relative_humidity_pct IS NULL OR relative_humidity_pct BETWEEN 0 AND 100),
  rh_min_pct             DOUBLE PRECISION,
  rh_max_pct             DOUBLE PRECISION,
  wind_speed_2m_ms       DOUBLE PRECISION CHECK (wind_speed_2m_ms IS NULL OR wind_speed_2m_ms BETWEEN 0 AND 60),
  solar_radiation_mj_m2  DOUBLE PRECISION CHECK (solar_radiation_mj_m2 IS NULL OR solar_radiation_mj_m2 BETWEEN 0 AND 45),
  et0_mm                 DOUBLE PRECISION CHECK (et0_mm IS NULL OR et0_mm BETWEEN 0 AND 20),
  et0_method             TEXT,
  rain_forecast_24h_mm   DOUBLE PRECISION,
  quality_flag           quality_flag_t NOT NULL DEFAULT 'VALID',
  data_source            data_source_t NOT NULL DEFAULT 'SYNTHETIC',
  is_synthetic           BOOLEAN NOT NULL DEFAULT TRUE,
  ingested_at            TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT weather_t_order CHECK (tmin_c IS NULL OR tmax_c IS NULL OR tmin_c <= tmax_c),
  UNIQUE (station_id, observed_at, period)
);
CREATE INDEX IF NOT EXISTS weather_loc_time_idx ON weather_observations(location_id, period, observed_at DESC);

-- ---------------------------------------------------------------------------
-- 9. Crop information (one record per plot and season)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS crop_information (
  crop_id                SERIAL PRIMARY KEY,
  plot_id                INTEGER NOT NULL REFERENCES agricultural_plots(plot_id) ON DELETE CASCADE,
  season_label           TEXT NOT NULL,
  crop_type              TEXT NOT NULL DEFAULT 'WHEAT',
  variety                TEXT,
  sowing_date            DATE NOT NULL,
  expected_harvest_date  DATE,
  seed_rate_kg_ha        DOUBLE PRECISION CHECK (seed_rate_kg_ha IS NULL OR seed_rate_kg_ha BETWEEN 0 AND 400),
  fertilizer_n_kg_ha     DOUBLE PRECISION CHECK (fertilizer_n_kg_ha IS NULL OR fertilizer_n_kg_ha BETWEEN 0 AND 400),
  fertilizer_p_kg_ha     DOUBLE PRECISION CHECK (fertilizer_p_kg_ha IS NULL OR fertilizer_p_kg_ha BETWEEN 0 AND 300),
  previous_crop          TEXT,
  irrigation_method      TEXT,
  kc_ini                 DOUBLE PRECISION, kc_mid DOUBLE PRECISION, kc_end DOUBLE PRECISION,
  l_ini                  INTEGER, l_dev INTEGER, l_mid INTEGER, l_late INTEGER,
  zr_min_m               DOUBLE PRECISION, zr_max_m DOUBLE PRECISION,
  p_base                 DOUBLE PRECISION CHECK (p_base IS NULL OR p_base BETWEEN 0.1 AND 0.8),
  data_source            data_source_t NOT NULL DEFAULT 'SYNTHETIC',
  is_synthetic           BOOLEAN NOT NULL DEFAULT TRUE,
  metadata               JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at             TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (plot_id, season_label),
  CONSTRAINT crop_dates CHECK (expected_harvest_date IS NULL OR expected_harvest_date > sowing_date)
);

-- 10. Crop growth observations
CREATE TABLE IF NOT EXISTS crop_growth_observations (
  obs_id            BIGSERIAL PRIMARY KEY,
  crop_id           INTEGER NOT NULL REFERENCES crop_information(crop_id) ON DELETE CASCADE,
  plot_id           INTEGER NOT NULL REFERENCES agricultural_plots(plot_id) ON DELETE CASCADE,
  observed_on       DATE NOT NULL,
  das               INTEGER CHECK (das >= 0),
  growth_stage      TEXT NOT NULL,
  zadoks_code       INTEGER CHECK (zadoks_code BETWEEN 0 AND 99),
  plant_height_cm   DOUBLE PRECISION CHECK (plant_height_cm IS NULL OR plant_height_cm BETWEEN 0 AND 250),
  lai               DOUBLE PRECISION CHECK (lai IS NULL OR lai BETWEEN 0 AND 12),
  canopy_cover_pct  DOUBLE PRECISION CHECK (canopy_cover_pct IS NULL OR canopy_cover_pct BETWEEN 0 AND 100),
  disease_score     INTEGER CHECK (disease_score IS NULL OR disease_score BETWEEN 0 AND 9),
  disease_type      TEXT,
  water_stress_index DOUBLE PRECISION CHECK (water_stress_index IS NULL OR water_stress_index BETWEEN 0 AND 1),
  notes             TEXT,
  data_source       data_source_t NOT NULL DEFAULT 'SYNTHETIC',
  is_synthetic      BOOLEAN NOT NULL DEFAULT TRUE,
  uploaded_dataset_id UUID REFERENCES uploaded_datasets(dataset_id) ON DELETE SET NULL,
  created_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS growth_plot_time_idx ON crop_growth_observations(plot_id, observed_on DESC);

-- ---------------------------------------------------------------------------
-- 11. Satellite imagery and 12. UAV imagery (external raster references)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS satellite_imagery (
  image_id            SERIAL PRIMARY KEY,
  location_id         INTEGER REFERENCES locations(location_id) ON DELETE SET NULL,
  platform            TEXT NOT NULL,
  product_id          TEXT,
  acquired_at         TIMESTAMPTZ NOT NULL,
  cloud_cover_pct     DOUBLE PRECISION CHECK (cloud_cover_pct IS NULL OR cloud_cover_pct BETWEEN 0 AND 100),
  processing_level    TEXT,
  crs_epsg            INTEGER,
  resolution_m        DOUBLE PRECISION CHECK (resolution_m > 0),
  band_names          TEXT[] NOT NULL,
  scale_factor        DOUBLE PRECISION NOT NULL DEFAULT 1.0,
  nodata_value        DOUBLE PRECISION,
  width_px            INTEGER, height_px INTEGER,
  file_path           TEXT NOT NULL,
  footprint           geometry(Polygon, 4326),
  status              TEXT NOT NULL DEFAULT 'REGISTERED' CHECK (status IN ('REGISTERED','PROCESSING','PROCESSED','FAILED')),
  data_source         data_source_t NOT NULL DEFAULT 'SYNTHETIC',
  is_synthetic        BOOLEAN NOT NULL DEFAULT TRUE,
  uploaded_dataset_id UUID REFERENCES uploaded_datasets(dataset_id) ON DELETE SET NULL,
  metadata            JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS sat_footprint_gix ON satellite_imagery USING GIST (footprint);

CREATE TABLE IF NOT EXISTS uav_imagery (
  image_id            SERIAL PRIMARY KEY,
  location_id         INTEGER REFERENCES locations(location_id) ON DELETE SET NULL,
  farm_id             INTEGER REFERENCES farms(farm_id) ON DELETE SET NULL,
  sensor_model        TEXT,
  acquired_at         TIMESTAMPTZ NOT NULL,
  flight_altitude_m   DOUBLE PRECISION CHECK (flight_altitude_m IS NULL OR flight_altitude_m BETWEEN 1 AND 1000),
  gsd_cm              DOUBLE PRECISION CHECK (gsd_cm IS NULL OR gsd_cm > 0),
  crs_epsg            INTEGER,
  resolution_m        DOUBLE PRECISION,
  band_names          TEXT[] NOT NULL,
  scale_factor        DOUBLE PRECISION NOT NULL DEFAULT 1.0,
  nodata_value        DOUBLE PRECISION,
  width_px            INTEGER, height_px INTEGER,
  file_path           TEXT NOT NULL,
  footprint           geometry(Polygon, 4326),
  status              TEXT NOT NULL DEFAULT 'REGISTERED' CHECK (status IN ('REGISTERED','PROCESSING','PROCESSED','FAILED')),
  data_source         data_source_t NOT NULL DEFAULT 'SYNTHETIC',
  is_synthetic        BOOLEAN NOT NULL DEFAULT TRUE,
  uploaded_dataset_id UUID REFERENCES uploaded_datasets(dataset_id) ON DELETE SET NULL,
  metadata            JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS uav_footprint_gix ON uav_imagery USING GIST (footprint);

-- 13. Spectral reflectance (pixel, plot or field spectroradiometer level)
CREATE TABLE IF NOT EXISTS spectral_reflectance (
  refl_id             BIGSERIAL PRIMARY KEY,
  plot_id             INTEGER REFERENCES agricultural_plots(plot_id) ON DELETE CASCADE,
  source_type         TEXT NOT NULL CHECK (source_type IN ('SATELLITE','UAV','FIELD_SPECTRORADIOMETER','UPLOAD')),
  source_image_id     INTEGER,
  observed_on         DATE NOT NULL,
  measurement_level   TEXT NOT NULL CHECK (measurement_level IN ('PIXEL','PLOT')),
  statistic           TEXT NOT NULL DEFAULT 'MEAN',
  sample_point        geometry(Point, 4326),
  green               DOUBLE PRECISION CHECK (green IS NULL OR green BETWEEN 0 AND 1),
  red                 DOUBLE PRECISION CHECK (red IS NULL OR red BETWEEN 0 AND 1),
  red_edge            DOUBLE PRECISION CHECK (red_edge IS NULL OR red_edge BETWEEN 0 AND 1),
  nir                 DOUBLE PRECISION CHECK (nir IS NULL OR nir BETWEEN 0 AND 1),
  n_pixels            INTEGER,
  data_source         data_source_t NOT NULL DEFAULT 'SYNTHETIC',
  is_synthetic        BOOLEAN NOT NULL DEFAULT TRUE,
  uploaded_dataset_id UUID REFERENCES uploaded_datasets(dataset_id) ON DELETE SET NULL,
  created_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS refl_plot_idx ON spectral_reflectance(plot_id, observed_on);

-- 14. Vegetation indices (long format: one row per plot, image and index)
CREATE TABLE IF NOT EXISTS vegetation_indices (
  vi_id            BIGSERIAL PRIMARY KEY,
  plot_id          INTEGER NOT NULL REFERENCES agricultural_plots(plot_id) ON DELETE CASCADE,
  source_type      TEXT NOT NULL CHECK (source_type IN ('SATELLITE','UAV','FIELD_SPECTRORADIOMETER','UPLOAD')),
  source_image_id  INTEGER,
  observed_on      DATE NOT NULL,
  index_name       TEXT NOT NULL CHECK (index_name IN ('NDVI','NDRE','GNDVI','SAVI','OSAVI','CIRE','CIG','MCARI2','MTCI','RVI','EVI2','NDWI_G')),
  mean             DOUBLE PRECISION, std DOUBLE PRECISION, min DOUBLE PRECISION, max DOUBLE PRECISION,
  median           DOUBLE PRECISION, p10 DOUBLE PRECISION, p90 DOUBLE PRECISION,
  n_pixels         INTEGER,
  data_source      data_source_t NOT NULL DEFAULT 'SYNTHETIC',
  is_synthetic     BOOLEAN NOT NULL DEFAULT TRUE,
  created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (plot_id, source_type, source_image_id, observed_on, index_name)
);
CREATE INDEX IF NOT EXISTS vi_plot_idx ON vegetation_indices(plot_id, index_name, observed_on DESC);

-- 15. Spatial texture features (GLCM)
CREATE TABLE IF NOT EXISTS spatial_texture_features (
  tex_id           BIGSERIAL PRIMARY KEY,
  plot_id          INTEGER NOT NULL REFERENCES agricultural_plots(plot_id) ON DELETE CASCADE,
  source_type      TEXT NOT NULL,
  source_image_id  INTEGER,
  observed_on      DATE NOT NULL,
  input_layer      TEXT NOT NULL,          -- e.g. NIR or NDVI
  gray_levels      INTEGER NOT NULL,
  distances        INTEGER[] NOT NULL,
  angles_deg       DOUBLE PRECISION[] NOT NULL,
  contrast         DOUBLE PRECISION,
  dissimilarity    DOUBLE PRECISION,
  homogeneity      DOUBLE PRECISION,
  energy           DOUBLE PRECISION,
  correlation      DOUBLE PRECISION,
  asm              DOUBLE PRECISION,
  entropy          DOUBLE PRECISION,
  glcm_mean        DOUBLE PRECISION,
  glcm_variance    DOUBLE PRECISION,
  cv_pct           DOUBLE PRECISION,       -- coefficient of variation of the input layer
  n_pixels         INTEGER,
  data_source      data_source_t NOT NULL DEFAULT 'SYNTHETIC',
  is_synthetic     BOOLEAN NOT NULL DEFAULT TRUE,
  created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (plot_id, source_type, source_image_id, observed_on, input_layer)
);

-- ---------------------------------------------------------------------------
-- 16. Irrigation infrastructure (POINT for pumps/valves, LINESTRING for pipes)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS irrigation_infrastructure (
  infra_id               SERIAL PRIMARY KEY,
  code                   TEXT NOT NULL UNIQUE,
  location_id            INTEGER NOT NULL REFERENCES locations(location_id) ON DELETE CASCADE,
  farm_id                INTEGER REFERENCES farms(farm_id) ON DELETE CASCADE,
  plot_id                INTEGER REFERENCES agricultural_plots(plot_id) ON DELETE SET NULL,
  infra_type             TEXT NOT NULL CHECK (infra_type IN ('PUMP','VALVE','MAIN_PIPE','LATERAL','CANAL','WATER_SOURCE','FLOW_METER','CONTROLLER')),
  geom                   geometry(Geometry, 4326) NOT NULL,
  capacity_m3_h          DOUBLE PRECISION CHECK (capacity_m3_h IS NULL OR capacity_m3_h >= 0),
  application_rate_mm_h  DOUBLE PRECISION CHECK (application_rate_mm_h IS NULL OR application_rate_mm_h > 0),
  application_efficiency DOUBLE PRECISION CHECK (application_efficiency IS NULL OR application_efficiency BETWEEN 0.1 AND 1),
  length_m               DOUBLE PRECISION,
  operational_status     TEXT NOT NULL DEFAULT 'OPERATIONAL' CHECK (operational_status IN ('OPERATIONAL','IDLE','RUNNING','FAULT','OFFLINE','MAINTENANCE')),
  comm_status            TEXT NOT NULL DEFAULT 'ONLINE' CHECK (comm_status IN ('ONLINE','LOST','NOT_CONNECTED')),
  last_heartbeat         TIMESTAMPTZ,
  hardware_integrated    BOOLEAN NOT NULL DEFAULT FALSE,
  data_source            data_source_t NOT NULL DEFAULT 'SYNTHETIC',
  is_synthetic           BOOLEAN NOT NULL DEFAULT TRUE,
  metadata               JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at             TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT infra_geom_type CHECK (
    (infra_type IN ('PUMP','VALVE','WATER_SOURCE','FLOW_METER','CONTROLLER') AND GeometryType(geom) = 'POINT') OR
    (infra_type IN ('MAIN_PIPE','LATERAL','CANAL') AND GeometryType(geom) IN ('LINESTRING','MULTILINESTRING')))
);
CREATE INDEX IF NOT EXISTS infra_geom_gix ON irrigation_infrastructure USING GIST (geom);
CREATE INDEX IF NOT EXISTS infra_farm_idx ON irrigation_infrastructure(farm_id);

-- 18. Irrigation recommendations (decision engine output)
CREATE TABLE IF NOT EXISTS irrigation_recommendations (
  rec_id                   BIGSERIAL PRIMARY KEY,
  plot_id                  INTEGER NOT NULL REFERENCES agricultural_plots(plot_id) ON DELETE CASCADE,
  computed_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
  as_of                    TIMESTAMPTZ NOT NULL,
  status                   TEXT NOT NULL CHECK (status IN ('NORMAL','MONITOR','IRRIGATION REQUIRED','RAINFALL DELAY','SENSOR WARNING','SYSTEM ERROR')),
  growth_stage             TEXT, das DOUBLE PRECISION,
  soil_moisture_vwc_pct    DOUBLE PRECISION,
  threshold_vwc_pct        DOUBLE PRECISION,
  field_capacity_vwc_pct   DOUBLE PRECISION,
  wilting_point_vwc_pct    DOUBLE PRECISION,
  root_depth_m             DOUBLE PRECISION,
  taw_mm                   DOUBLE PRECISION,
  raw_mm                   DOUBLE PRECISION,
  depletion_mm             DOUBLE PRECISION,
  depletion_fraction_p     DOUBLE PRECISION,
  kc DOUBLE PRECISION, et0_mm_day DOUBLE PRECISION, etc_mm_day DOUBLE PRECISION, ks DOUBLE PRECISION,
  rh_pct DOUBLE PRECISION, air_temp_c DOUBLE PRECISION, vpd_kpa DOUBLE PRECISION,
  effective_rain_expected_mm DOUBLE PRECISION,
  net_irrigation_mm        DOUBLE PRECISION CHECK (net_irrigation_mm IS NULL OR net_irrigation_mm >= 0),
  gross_irrigation_mm      DOUBLE PRECISION CHECK (gross_irrigation_mm IS NULL OR gross_irrigation_mm >= 0),
  irrigation_volume_m3     DOUBLE PRECISION,
  duration_min             DOUBLE PRECISION,
  next_monitoring_at       TIMESTAMPTZ,
  rationale                TEXT,
  details                  JSONB NOT NULL DEFAULT '{}'::jsonb,
  engine_version           TEXT,
  data_source              data_source_t NOT NULL DEFAULT 'MODEL',
  is_synthetic             BOOLEAN NOT NULL DEFAULT TRUE
);
CREATE INDEX IF NOT EXISTS rec_plot_time_idx ON irrigation_recommendations(plot_id, as_of DESC);

-- 17. Irrigation events (simulated or, after hardware integration, physical)
CREATE TABLE IF NOT EXISTS irrigation_events (
  event_id            BIGSERIAL PRIMARY KEY,
  plot_id             INTEGER NOT NULL REFERENCES agricultural_plots(plot_id) ON DELETE CASCADE,
  valve_infra_id      INTEGER REFERENCES irrigation_infrastructure(infra_id) ON DELETE SET NULL,
  recommendation_id   BIGINT REFERENCES irrigation_recommendations(rec_id) ON DELETE SET NULL,
  started_at          TIMESTAMPTZ NOT NULL,
  ended_at            TIMESTAMPTZ,
  planned_duration_min DOUBLE PRECISION,
  applied_depth_mm    DOUBLE PRECISION CHECK (applied_depth_mm IS NULL OR applied_depth_mm BETWEEN 0 AND 300),
  volume_m3           DOUBLE PRECISION CHECK (volume_m3 IS NULL OR volume_m3 >= 0),
  trigger_type        TEXT NOT NULL CHECK (trigger_type IN ('RECOMMENDATION','MANUAL','SCHEDULE','AUTOMATIC')),
  operating_mode      TEXT NOT NULL CHECK (operating_mode IN ('MANUAL','AUTOMATIC')),
  actuation           TEXT NOT NULL DEFAULT 'SIMULATED' CHECK (actuation IN ('SIMULATED','PHYSICAL')),
  status              TEXT NOT NULL CHECK (status IN ('RUNNING','COMPLETED','ABORTED','EMERGENCY_STOP','REJECTED')),
  requested_by        INTEGER REFERENCES system_users(user_id) ON DELETE SET NULL,
  notes               TEXT,
  data_source         data_source_t NOT NULL DEFAULT 'SYNTHETIC',
  is_synthetic        BOOLEAN NOT NULL DEFAULT TRUE,
  created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT irr_event_time CHECK (ended_at IS NULL OR ended_at >= started_at)
);
CREATE INDEX IF NOT EXISTS irr_events_plot_idx ON irrigation_events(plot_id, started_at DESC);

-- Controller state (one row per farm): operating mode, emergency lock
CREATE TABLE IF NOT EXISTS irrigation_control_state (
  farm_id               INTEGER PRIMARY KEY REFERENCES farms(farm_id) ON DELETE CASCADE,
  operating_mode        TEXT NOT NULL DEFAULT 'MANUAL' CHECK (operating_mode IN ('MANUAL','AUTOMATIC')),
  emergency_stop        BOOLEAN NOT NULL DEFAULT FALSE,
  physical_actuation_enabled BOOLEAN NOT NULL DEFAULT FALSE,
  max_duration_min      DOUBLE PRECISION NOT NULL DEFAULT 240 CHECK (max_duration_min BETWEEN 1 AND 1440),
  monitor_fraction      DOUBLE PRECISION NOT NULL DEFAULT 0.75 CHECK (monitor_fraction BETWEEN 0.3 AND 0.99),
  threshold_override_p  DOUBLE PRECISION CHECK (threshold_override_p IS NULL OR threshold_override_p BETWEEN 0.1 AND 0.8),
  updated_by            INTEGER REFERENCES system_users(user_id) ON DELETE SET NULL,
  updated_at            TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------------------
-- 19. Yield observations and 20. Yield predictions
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS yield_observations (
  obs_id               BIGSERIAL PRIMARY KEY,
  plot_id              INTEGER NOT NULL REFERENCES agricultural_plots(plot_id) ON DELETE CASCADE,
  season_label         TEXT NOT NULL,
  harvest_date         DATE,
  grain_yield_t_ha     DOUBLE PRECISION NOT NULL CHECK (grain_yield_t_ha BETWEEN 0 AND 15),
  biomass_t_ha         DOUBLE PRECISION CHECK (biomass_t_ha IS NULL OR biomass_t_ha BETWEEN 0 AND 40),
  grain_moisture_pct   DOUBLE PRECISION CHECK (grain_moisture_pct IS NULL OR grain_moisture_pct BETWEEN 0 AND 40),
  harvested_area_ha    DOUBLE PRECISION CHECK (harvested_area_ha IS NULL OR harvested_area_ha > 0),
  total_production_t   DOUBLE PRECISION,
  measurement_method   TEXT,
  included_in_training BOOLEAN NOT NULL DEFAULT TRUE,
  data_source          data_source_t NOT NULL DEFAULT 'SYNTHETIC',
  is_synthetic         BOOLEAN NOT NULL DEFAULT TRUE,
  uploaded_dataset_id  UUID REFERENCES uploaded_datasets(dataset_id) ON DELETE SET NULL,
  created_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (plot_id, season_label)
);

CREATE TABLE IF NOT EXISTS yield_predictions (
  pred_id                BIGSERIAL PRIMARY KEY,
  plot_id                INTEGER NOT NULL REFERENCES agricultural_plots(plot_id) ON DELETE CASCADE,
  season_label           TEXT NOT NULL,
  predicted_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
  model_name             TEXT NOT NULL,
  model_version          TEXT NOT NULL,
  predicted_yield_t_ha   DOUBLE PRECISION NOT NULL CHECK (predicted_yield_t_ha >= 0),
  lower_t_ha             DOUBLE PRECISION,
  upper_t_ha             DOUBLE PRECISION,
  interval_level         DOUBLE PRECISION DEFAULT 0.9,
  predicted_production_t DOUBLE PRECISION,
  model_spread_t_ha      DOUBLE PRECISION,
  observed_yield_t_ha    DOUBLE PRECISION,
  validation_status      TEXT NOT NULL DEFAULT 'SYNTHETIC_DEMONSTRATION'
                         CHECK (validation_status IN ('SYNTHETIC_DEMONSTRATION','UNVALIDATED','VALIDATED_AGAINST_HARVEST')),
  features               JSONB NOT NULL DEFAULT '{}'::jsonb,
  data_source            data_source_t NOT NULL DEFAULT 'MODEL',
  is_synthetic           BOOLEAN NOT NULL DEFAULT TRUE
);
CREATE INDEX IF NOT EXISTS ypred_plot_idx ON yield_predictions(plot_id, season_label, predicted_at DESC);

-- Plot-season feature table used to train the yield models
CREATE TABLE IF NOT EXISTS yield_training_dataset (
  sample_id        BIGSERIAL PRIMARY KEY,
  plot_id          INTEGER NOT NULL REFERENCES agricultural_plots(plot_id) ON DELETE CASCADE,
  season_label     TEXT NOT NULL,
  features         JSONB NOT NULL,
  grain_yield_t_ha DOUBLE PRECISION CHECK (grain_yield_t_ha IS NULL OR grain_yield_t_ha BETWEEN 0 AND 15),
  data_source      data_source_t NOT NULL DEFAULT 'SYNTHETIC',
  is_synthetic     BOOLEAN NOT NULL DEFAULT TRUE,
  uploaded_dataset_id UUID REFERENCES uploaded_datasets(dataset_id) ON DELETE SET NULL,
  created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (plot_id, season_label)
);

-- Model registry (metrics and artefacts of each trained model)
CREATE TABLE IF NOT EXISTS ml_models (
  model_id        SERIAL PRIMARY KEY,
  model_name      TEXT NOT NULL,
  model_version   TEXT NOT NULL,
  trained_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
  target          TEXT NOT NULL DEFAULT 'grain_yield_t_ha',
  split_strategy  TEXT,
  n_train INTEGER, n_test INTEGER,
  metrics         JSONB NOT NULL,
  cv_metrics      JSONB,
  feature_importance JSONB,
  features        TEXT[],
  artifact_path   TEXT,
  is_active       BOOLEAN NOT NULL DEFAULT FALSE,
  trained_on_synthetic BOOLEAN NOT NULL DEFAULT TRUE,
  UNIQUE (model_name, model_version)
);

-- ---------------------------------------------------------------------------
-- 23. Agricultural information products, alerts
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS agricultural_information_products (
  product_id      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  product_type    TEXT NOT NULL,
  category        TEXT NOT NULL CHECK (category IN ('SPATIAL','ANALYTICAL','OPERATIONAL')),
  title           TEXT NOT NULL,
  file_format     TEXT NOT NULL CHECK (file_format IN ('PDF','CSV','XLSX','GEOJSON','GEOTIFF','PNG')),
  file_path       TEXT NOT NULL,
  file_size_bytes BIGINT,
  location_id     INTEGER REFERENCES locations(location_id) ON DELETE SET NULL,
  farm_id         INTEGER REFERENCES farms(farm_id) ON DELETE SET NULL,
  plot_id         INTEGER REFERENCES agricultural_plots(plot_id) ON DELETE SET NULL,
  period_start    DATE, period_end DATE,
  data_sources    TEXT NOT NULL,
  methodology     TEXT NOT NULL,
  limitations     TEXT NOT NULL,
  is_synthetic    BOOLEAN NOT NULL DEFAULT TRUE,
  generated_by    INTEGER REFERENCES system_users(user_id) ON DELETE SET NULL,
  generated_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
  metadata        JSONB NOT NULL DEFAULT '{}'::jsonb
);

CREATE TABLE IF NOT EXISTS alerts (
  alert_id      BIGSERIAL PRIMARY KEY,
  alert_type    TEXT NOT NULL CHECK (alert_type IN ('IRRIGATION_REQUIRED','LOW_SOIL_MOISTURE','SENSOR_MALFUNCTION',
                                                    'CROP_STRESS','YIELD_FORECAST','SYSTEM_ERROR','RAINFALL_DELAY')),
  severity      TEXT NOT NULL CHECK (severity IN ('INFO','WARNING','CRITICAL')),
  location_id   INTEGER REFERENCES locations(location_id) ON DELETE CASCADE,
  farm_id       INTEGER REFERENCES farms(farm_id) ON DELETE CASCADE,
  plot_id       INTEGER REFERENCES agricultural_plots(plot_id) ON DELETE CASCADE,
  station_id    INTEGER REFERENCES iot_sensor_stations(station_id) ON DELETE CASCADE,
  message       TEXT NOT NULL,
  details       JSONB NOT NULL DEFAULT '{}'::jsonb,
  is_synthetic  BOOLEAN NOT NULL DEFAULT TRUE,
  created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
  acknowledged_at TIMESTAMPTZ,
  acknowledged_by INTEGER REFERENCES system_users(user_id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS alerts_time_idx ON alerts(created_at DESC);

-- ---------------------------------------------------------------------------
-- 25. Analysis history and audit log
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS analysis_history (
  analysis_id     UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id         INTEGER REFERENCES system_users(user_id) ON DELETE SET NULL,
  analysis_type   TEXT NOT NULL,
  target          JSONB NOT NULL DEFAULT '{}'::jsonb,
  parameters      JSONB NOT NULL DEFAULT '{}'::jsonb,
  status          TEXT NOT NULL DEFAULT 'QUEUED' CHECK (status IN ('QUEUED','RUNNING','COMPLETED','FAILED')),
  progress_pct    DOUBLE PRECISION NOT NULL DEFAULT 0 CHECK (progress_pct BETWEEN 0 AND 100),
  message         TEXT,
  result_summary  JSONB NOT NULL DEFAULT '{}'::jsonb,
  started_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
  finished_at     TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS analysis_time_idx ON analysis_history(started_at DESC);

CREATE TABLE IF NOT EXISTS audit_log (
  audit_id     BIGSERIAL PRIMARY KEY,
  user_id      INTEGER REFERENCES system_users(user_id) ON DELETE SET NULL,
  username     TEXT,
  action       TEXT NOT NULL,
  resource     TEXT,
  outcome      TEXT NOT NULL CHECK (outcome IN ('SUCCESS','DENIED','FAILED')),
  ip_address   TEXT,
  details      JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS audit_time_idx ON audit_log(created_at DESC);
