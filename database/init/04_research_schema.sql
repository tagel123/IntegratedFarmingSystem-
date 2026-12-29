-- =============================================================================
-- Research / data-exchange schema (14 tables in 5 PostgreSQL schemas)
--
--   ref   : rs_metrics
--   farm  : farms, fields, soil_samples
--   rs    : imagery_campaigns, field_metrics
--   agri  : crop_cycles, phenology_observations, management_events,
--           weather_stations, weather_daily, yield_observations
--   model : yield_models, yield_estimations
--
-- The application keeps working on its operational tables in `public`
-- (01_schema.sql). This layer is a normalised, analysis-friendly copy that is
-- kept in sync by public.sync_research_schema() (bottom of this file), which
-- the API calls on start-up and after imagery processing / model training.
-- Rows copied from the demonstration dataset carry is_synthetic = TRUE.
--
-- Idempotent: safe to run on every start (CREATE ... IF NOT EXISTS).
-- NOTE: always schema-qualify these tables (agri.yield_observations, ...). Clients of the
-- application tables must use search_path = public: with PostgreSQL's default
-- search_path ("$user", public) a login role named "agri" would resolve unqualified
-- names to the agri schema first. The API and the start script pin search_path.
-- Storage CRS EPSG:4326; areas computed on the spheroid (geography).
-- =============================================================================

CREATE EXTENSION IF NOT EXISTS postgis;

CREATE SCHEMA IF NOT EXISTS ref;
CREATE SCHEMA IF NOT EXISTS farm;
CREATE SCHEMA IF NOT EXISTS rs;
CREATE SCHEMA IF NOT EXISTS agri;
CREATE SCHEMA IF NOT EXISTS model;

-- ---------------------------------------------------------------------------
-- ref.rs_metrics : catalogue of remote-sensing / canopy metrics
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS ref.rs_metrics (
  metric_id     SMALLSERIAL PRIMARY KEY,
  metric_code   VARCHAR(20)  NOT NULL UNIQUE CHECK (metric_code = upper(metric_code)),
  metric_name   VARCHAR(120) NOT NULL,
  unit          VARCHAR(30),
  platform      VARCHAR(60),                 -- typical source: SENTINEL-2, LANDSAT, UAV, UAV-THERMAL, UAV-LIDAR ...
  formula       TEXT,
  value_min     NUMERIC,
  value_max     NUMERIC,
  description   TEXT,
  CHECK (value_min IS NULL OR value_max IS NULL OR value_min < value_max)
);

INSERT INTO ref.rs_metrics (metric_code, metric_name, unit, platform, formula, value_min, value_max, description) VALUES
  ('NDVI',     'Normalized Difference Vegetation Index', 'index', 'SENTINEL-2 / LANDSAT / UAV', '(NIR-Red)/(NIR+Red)', -1, 1, 'Green biomass / vigour (Rouse et al. 1974)'),
  ('NDRE',     'Normalized Difference Red-Edge Index',   'index', 'SENTINEL-2 / UAV', '(NIR-RedEdge)/(NIR+RedEdge)', -1, 1, 'Chlorophyll / N status, less saturation than NDVI'),
  ('EVI',      'Enhanced Vegetation Index',              'index', 'SENTINEL-2 / LANDSAT', '2.5(NIR-Red)/(NIR+6Red-7.5Blue+1)', -1, 1, 'Needs a blue band'),
  ('EVI2',     'Two-band Enhanced Vegetation Index',     'index', 'SENTINEL-2 / LANDSAT / UAV', '2.5(NIR-Red)/(NIR+2.4Red+1)', -1, 1, 'EVI without blue band (Jiang et al. 2008)'),
  ('GNDVI',    'Green NDVI',                             'index', 'SENTINEL-2 / UAV', '(NIR-Green)/(NIR+Green)', -1, 1, NULL),
  ('SAVI',     'Soil-Adjusted Vegetation Index',         'index', 'SENTINEL-2 / LANDSAT / UAV', '1.5(NIR-Red)/(NIR+Red+0.5)', -1.5, 1.5, NULL),
  ('OSAVI',    'Optimized SAVI',                         'index', 'SENTINEL-2 / UAV', '1.16(NIR-Red)/(NIR+Red+0.16)', -1.5, 1.5, NULL),
  ('CIRE',     'Chlorophyll Index red-edge',             'index', 'SENTINEL-2 / UAV', 'NIR/RedEdge-1', NULL, NULL, NULL),
  ('CIG',      'Chlorophyll Index green',                'index', 'SENTINEL-2 / UAV', 'NIR/Green-1', NULL, NULL, NULL),
  ('MTCI',     'MERIS Terrestrial Chlorophyll Index',    'index', 'SENTINEL-2 / UAV', '(NIR-RedEdge)/(RedEdge-Red)', NULL, NULL, '4-band approximation'),
  ('MCARI2',   'Modified Chlorophyll Absorption Ratio Index 2', 'index', 'SENTINEL-2 / UAV', NULL, NULL, NULL, NULL),
  ('RVI',      'Ratio Vegetation Index',                 'ratio', 'SENTINEL-2 / UAV', 'NIR/Red', 0, NULL, NULL),
  ('NDWI_G',   'Green NDWI (water)',                     'index', 'SENTINEL-2 / UAV', '(Green-NIR)/(Green+NIR)', -1, 1, NULL),
  ('LAI',      'Leaf Area Index',                        'm2/m2', 'SENTINEL-2 / UAV / FIELD', NULL, 0, 10, 'Modelled or measured'),
  ('C_HEIGHT', 'Canopy height',                          'cm',    'UAV (photogrammetry / LiDAR)', NULL, 0, 250, NULL),
  ('C_COVER',  'Canopy cover',                           '%',     'UAV / SENTINEL-2', NULL, 0, 100, 'Fraction of vegetated pixels'),
  ('C_TEMP',   'Canopy temperature',                     'degC',  'UAV-THERMAL / LANDSAT TIRS', NULL, -10, 60, NULL),
  ('CWSI',     'Crop Water Stress Index',                'index', 'UAV-THERMAL', '(Tc-Twet)/(Tdry-Twet)', 0, 1, 'Idso et al. 1981')
ON CONFLICT (metric_code) DO NOTHING;

-- ---------------------------------------------------------------------------
-- farm.farms
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS farm.farms (
  farm_id        SERIAL PRIMARY KEY,
  farm_code      VARCHAR(30)  NOT NULL UNIQUE,
  farm_name      VARCHAR(150) NOT NULL,
  owner_name     VARCHAR(150),
  contact_phone  VARCHAR(30),
  contact_email  VARCHAR(150),
  location_name  VARCHAR(150),               -- study area, e.g. Bishoftu
  region         VARCHAR(80),
  zone           VARCHAR(80),
  woreda         VARCHAR(80),
  kebele         VARCHAR(80),
  geom           geometry(MULTIPOLYGON, 4326),  -- farm boundary (optional)
  is_synthetic   BOOLEAN NOT NULL DEFAULT FALSE,
  created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT farms_geom_valid CHECK (geom IS NULL OR ST_IsValid(geom))
);
CREATE INDEX IF NOT EXISTS farms_geom_gix ON farm.farms USING GIST (geom);

-- ---------------------------------------------------------------------------
-- farm.fields : management units with generated area and centroid
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS farm.fields (
  field_id     SERIAL PRIMARY KEY,
  farm_id      INTEGER NOT NULL REFERENCES farm.farms(farm_id) ON DELETE CASCADE,
  field_code   VARCHAR(30) NOT NULL UNIQUE,
  field_name   VARCHAR(150),
  crop_type    VARCHAR(40) NOT NULL DEFAULT 'WHEAT',
  geom         geometry(MULTIPOLYGON, 4326) NOT NULL,
  area_ha      NUMERIC(12,4) GENERATED ALWAYS AS (round((ST_Area(geom::geography) / 10000.0)::numeric, 4)) STORED,
  centroid     geometry(POINT, 4326) GENERATED ALWAYS AS (ST_Centroid(geom)) STORED,
  created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT fields_geom_valid CHECK (ST_IsValid(geom))
);
CREATE INDEX IF NOT EXISTS fields_farm_idx ON farm.fields (farm_id);
CREATE INDEX IF NOT EXISTS fields_geom_gix ON farm.fields USING GIST (geom);
CREATE INDEX IF NOT EXISTS fields_centroid_gix ON farm.fields USING GIST (centroid);

-- ---------------------------------------------------------------------------
-- farm.soil_samples
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS farm.soil_samples (
  sample_id               SERIAL PRIMARY KEY,
  field_id                INTEGER NOT NULL REFERENCES farm.fields(field_id) ON DELETE CASCADE,
  sample_code             VARCHAR(50) NOT NULL UNIQUE,
  sample_date             DATE NOT NULL,
  depth_top_cm            NUMERIC(5,1) NOT NULL DEFAULT 0 CHECK (depth_top_cm >= 0),
  depth_bottom_cm         NUMERIC(5,1) NOT NULL CHECK (depth_bottom_cm > 0),
  ph                      NUMERIC(4,2) CHECK (ph BETWEEN 0 AND 14),
  organic_matter_pct      NUMERIC(5,2) CHECK (organic_matter_pct BETWEEN 0 AND 100),
  total_n_pct             NUMERIC(6,3) CHECK (total_n_pct BETWEEN 0 AND 100),
  available_p_ppm         NUMERIC(8,2) CHECK (available_p_ppm >= 0),
  exchangeable_k_cmol_kg  NUMERIC(8,3) CHECK (exchangeable_k_cmol_kg >= 0),
  ec_ds_m                 NUMERIC(8,3) CHECK (ec_ds_m >= 0),
  sand_pct                NUMERIC(5,2) CHECK (sand_pct BETWEEN 0 AND 100),
  silt_pct                NUMERIC(5,2) CHECK (silt_pct BETWEEN 0 AND 100),
  clay_pct                NUMERIC(5,2) CHECK (clay_pct BETWEEN 0 AND 100),
  texture_class           VARCHAR(40),
  geom                    geometry(POINT, 4326),
  is_synthetic            BOOLEAN NOT NULL DEFAULT FALSE,
  CONSTRAINT soil_depth_order CHECK (depth_bottom_cm > depth_top_cm),
  CONSTRAINT soil_texture_sum CHECK (sand_pct IS NULL OR silt_pct IS NULL OR clay_pct IS NULL
                                     OR abs(sand_pct + silt_pct + clay_pct - 100) <= 2)
);
CREATE INDEX IF NOT EXISTS soil_samples_field_idx ON farm.soil_samples (field_id, sample_date);
CREATE INDEX IF NOT EXISTS soil_samples_geom_gix ON farm.soil_samples USING GIST (geom);

-- ---------------------------------------------------------------------------
-- rs.imagery_campaigns
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS rs.imagery_campaigns (
  campaign_id      SERIAL PRIMARY KEY,
  source_ref       VARCHAR(60) UNIQUE,         -- link to the operational image record (e.g. SAT:3, UAV:7)
  platform         VARCHAR(20) NOT NULL CHECK (platform IN
                     ('SENTINEL-2A','SENTINEL-2B','SENTINEL-2C','LANDSAT-8','LANDSAT-9','UAV','OTHER')),
  sensor           VARCHAR(80),
  acquired_at      TIMESTAMPTZ NOT NULL,
  resolution_m     NUMERIC(7,3) CHECK (resolution_m > 0),
  cloud_cover_pct  NUMERIC(5,2) CHECK (cloud_cover_pct BETWEEN 0 AND 100),
  raster_path      TEXT,                        -- orthophoto / multiband GeoTIFF
  footprint        geometry(POLYGON, 4326),
  is_synthetic     BOOLEAN NOT NULL DEFAULT FALSE,
  created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS campaigns_time_idx ON rs.imagery_campaigns (acquired_at);
CREATE INDEX IF NOT EXISTS campaigns_footprint_gix ON rs.imagery_campaigns USING GIST (footprint);

-- ---------------------------------------------------------------------------
-- rs.field_metrics : zonal statistics per field x campaign x metric
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS rs.field_metrics (
  metric_row_id    BIGSERIAL PRIMARY KEY,
  field_id         INTEGER  NOT NULL REFERENCES farm.fields(field_id) ON DELETE CASCADE,
  campaign_id      INTEGER  NOT NULL REFERENCES rs.imagery_campaigns(campaign_id) ON DELETE CASCADE,
  metric_id        SMALLINT NOT NULL REFERENCES ref.rs_metrics(metric_id),
  mean_value       DOUBLE PRECISION,
  min_value        DOUBLE PRECISION,
  max_value        DOUBLE PRECISION,
  std_dev          DOUBLE PRECISION CHECK (std_dev IS NULL OR std_dev >= 0),
  pixel_count      INTEGER CHECK (pixel_count IS NULL OR pixel_count >= 0),
  valid_pixel_pct  NUMERIC(5,2) CHECK (valid_pixel_pct IS NULL OR valid_pixel_pct BETWEEN 0 AND 100),
  CONSTRAINT field_metrics_unique UNIQUE (field_id, campaign_id, metric_id),
  CONSTRAINT field_metrics_order CHECK (min_value IS NULL OR max_value IS NULL OR min_value <= max_value)
);
CREATE INDEX IF NOT EXISTS field_metrics_campaign_idx ON rs.field_metrics (campaign_id, metric_id);

-- ---------------------------------------------------------------------------
-- agri.crop_cycles
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS agri.crop_cycles (
  cycle_id         SERIAL PRIMARY KEY,
  field_id         INTEGER NOT NULL REFERENCES farm.fields(field_id) ON DELETE CASCADE,
  season_label     VARCHAR(30) NOT NULL,        -- e.g. '2026/27 MEHER' or '2026/27'
  crop             VARCHAR(40) NOT NULL DEFAULT 'WHEAT',
  cultivar         VARCHAR(80),
  sowing_date      DATE,
  harvest_date     DATE,
  irrigation_type  VARCHAR(20) CHECK (irrigation_type IN
                     ('RAINFED','SPRINKLER','DRIP','FURROW','FLOOD','CENTER_PIVOT','OTHER')),
  CONSTRAINT crop_cycles_unique UNIQUE (field_id, season_label),
  CONSTRAINT crop_cycles_dates CHECK (harvest_date IS NULL OR sowing_date IS NULL OR harvest_date > sowing_date)
);

-- ---------------------------------------------------------------------------
-- agri.phenology_observations (Zadoks decimal scale)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS agri.phenology_observations (
  observation_id  SERIAL PRIMARY KEY,
  cycle_id        INTEGER NOT NULL REFERENCES agri.crop_cycles(cycle_id) ON DELETE CASCADE,
  obs_date        DATE NOT NULL,
  zadoks_stage    NUMERIC(4,1) NOT NULL CHECK (zadoks_stage BETWEEN 0 AND 99),
  stage_name      VARCHAR(60),
  notes           TEXT,
  CONSTRAINT phenology_unique UNIQUE (cycle_id, obs_date)
);

-- ---------------------------------------------------------------------------
-- agri.management_events
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS agri.management_events (
  event_id            SERIAL PRIMARY KEY,
  source_ref          VARCHAR(60) UNIQUE,      -- link to the operational record (e.g. IRR:12)
  cycle_id            INTEGER NOT NULL REFERENCES agri.crop_cycles(cycle_id) ON DELETE CASCADE,
  event_date          DATE NOT NULL,
  event_type          VARCHAR(20) NOT NULL CHECK (event_type IN
                        ('SOWING','IRRIGATION','FERTILIZATION','SPRAYING','WEEDING','HARVEST','OTHER')),
  irrigation_mm       NUMERIC(7,2) CHECK (irrigation_mm IS NULL OR irrigation_mm >= 0),
  fertilizer_product  VARCHAR(80),
  n_applied_kg_ha     NUMERIC(7,2) CHECK (n_applied_kg_ha IS NULL OR n_applied_kg_ha >= 0),
  p2o5_kg_ha          NUMERIC(7,2) CHECK (p2o5_kg_ha IS NULL OR p2o5_kg_ha >= 0),
  k2o_kg_ha           NUMERIC(7,2) CHECK (k2o_kg_ha IS NULL OR k2o_kg_ha >= 0),
  notes               TEXT,
  CONSTRAINT irrigation_has_depth CHECK (event_type <> 'IRRIGATION' OR irrigation_mm IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS management_cycle_idx ON agri.management_events (cycle_id, event_date);

-- ---------------------------------------------------------------------------
-- agri.weather_stations / agri.weather_daily
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS agri.weather_stations (
  station_id    SERIAL PRIMARY KEY,
  station_code  VARCHAR(30) NOT NULL UNIQUE,
  station_name  VARCHAR(150) NOT NULL,
  geom          geometry(POINT, 4326) NOT NULL,
  elevation_m   NUMERIC(7,1),
  source        VARCHAR(80)                    -- e.g. EMI, own AWS, SYNTHETIC
);
CREATE INDEX IF NOT EXISTS weather_stations_gix ON agri.weather_stations USING GIST (geom);

CREATE TABLE IF NOT EXISTS agri.weather_daily (
  station_id             INTEGER NOT NULL REFERENCES agri.weather_stations(station_id) ON DELETE CASCADE,
  obs_date               DATE NOT NULL,
  tmin_c                 NUMERIC(5,2),
  tmax_c                 NUMERIC(5,2),
  tmean_c                NUMERIC(5,2),
  rainfall_mm            NUMERIC(7,2) CHECK (rainfall_mm IS NULL OR rainfall_mm >= 0),
  et0_mm                 NUMERIC(6,2) CHECK (et0_mm IS NULL OR et0_mm >= 0),
  rh_mean_pct            NUMERIC(5,2) CHECK (rh_mean_pct IS NULL OR rh_mean_pct BETWEEN 0 AND 100),
  wind_speed_2m_ms       NUMERIC(5,2) CHECK (wind_speed_2m_ms IS NULL OR wind_speed_2m_ms >= 0),
  solar_radiation_mj_m2  NUMERIC(6,2) CHECK (solar_radiation_mj_m2 IS NULL OR solar_radiation_mj_m2 >= 0),
  is_synthetic           BOOLEAN NOT NULL DEFAULT FALSE,
  PRIMARY KEY (station_id, obs_date),
  CONSTRAINT weather_temp_order CHECK (tmin_c IS NULL OR tmax_c IS NULL OR tmin_c <= tmax_c)
);

-- ---------------------------------------------------------------------------
-- agri.yield_observations
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS agri.yield_observations (
  yield_obs_id        SERIAL PRIMARY KEY,
  source_ref          VARCHAR(60) UNIQUE,
  cycle_id            INTEGER NOT NULL REFERENCES agri.crop_cycles(cycle_id) ON DELETE CASCADE,
  obs_date            DATE NOT NULL,
  method              VARCHAR(20) NOT NULL CHECK (method IN ('COMBINE_MONITOR','CROP_CUT','FARMER_REPORT')),
  yield_t_ha          NUMERIC(6,3) NOT NULL CHECK (yield_t_ha BETWEEN 0 AND 20),
  grain_moisture_pct  NUMERIC(5,2) CHECK (grain_moisture_pct IS NULL OR grain_moisture_pct BETWEEN 0 AND 60),
  harvested_area_ha   NUMERIC(10,4) CHECK (harvested_area_ha IS NULL OR harvested_area_ha > 0),
  geom                geometry(GEOMETRY, 4326),   -- optional: crop-cut point or harvested polygon
  is_synthetic        BOOLEAN NOT NULL DEFAULT FALSE
);
CREATE INDEX IF NOT EXISTS yield_obs_cycle_idx ON agri.yield_observations (cycle_id);

-- ---------------------------------------------------------------------------
-- model.yield_models / model.yield_estimations
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS model.yield_models (
  model_id       SERIAL PRIMARY KEY,
  model_name     VARCHAR(80) NOT NULL,
  model_version  VARCHAR(40) NOT NULL DEFAULT '1',
  algorithm      VARCHAR(20) NOT NULL CHECK (algorithm IN ('MLR','RF','XGBOOST','LIGHTGBM','SVR','ENSEMBLE','OTHER')),
  metric_set     TEXT[],                         -- predictor names (metric codes / features)
  coefficients   JSONB,                          -- MLR coefficients, or hyper-parameters for other algorithms
  intercept      DOUBLE PRECISION,
  r2             DOUBLE PRECISION,
  rmse           DOUBLE PRECISION CHECK (rmse IS NULL OR rmse >= 0),
  mae            DOUBLE PRECISION CHECK (mae IS NULL OR mae >= 0),
  trained_on     TEXT,                           -- training data description / split
  created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
  is_active      BOOLEAN NOT NULL DEFAULT FALSE,
  CONSTRAINT yield_models_unique UNIQUE (model_name, model_version)
);

CREATE TABLE IF NOT EXISTS model.yield_estimations (
  estimation_id         BIGSERIAL PRIMARY KEY,
  source_ref            VARCHAR(60) UNIQUE,
  model_id              INTEGER NOT NULL REFERENCES model.yield_models(model_id) ON DELETE CASCADE,
  cycle_id              INTEGER NOT NULL REFERENCES agri.crop_cycles(cycle_id) ON DELETE CASCADE,
  estimated_yield_t_ha  NUMERIC(6,3) NOT NULL CHECK (estimated_yield_t_ha >= 0),
  ci_lower_t_ha         NUMERIC(6,3),
  ci_upper_t_ha         NUMERIC(6,3),
  ci_level              NUMERIC(4,3) DEFAULT 0.90 CHECK (ci_level > 0 AND ci_level < 1),
  feature_snapshot      JSONB,
  estimated_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
  is_valid              BOOLEAN NOT NULL DEFAULT TRUE,
  is_synthetic          BOOLEAN NOT NULL DEFAULT FALSE,
  CONSTRAINT estimation_interval CHECK (ci_lower_t_ha IS NULL OR ci_upper_t_ha IS NULL
                                        OR (ci_lower_t_ha <= estimated_yield_t_ha AND estimated_yield_t_ha <= ci_upper_t_ha))
);
CREATE INDEX IF NOT EXISTS estimations_cycle_idx ON model.yield_estimations (cycle_id, estimated_at DESC);

-- =============================================================================
-- Sync from the operational tables in `public` (idempotent upserts).
-- Returns the row count of each research table after syncing.
-- =============================================================================
CREATE OR REPLACE FUNCTION public.sync_research_schema()
RETURNS TABLE (table_name TEXT, row_count BIGINT)
LANGUAGE plpgsql
SET search_path = public, pg_temp
AS $$
BEGIN
  -- farms
  INSERT INTO farm.farms (farm_code, farm_name, owner_name, location_name, region, zone, geom, is_synthetic)
  SELECT f.code, f.name, f.manager_name, l.name, l.region, l.zone,
         CASE WHEN f.boundary IS NULL THEN NULL ELSE ST_Multi(f.boundary) END, f.is_synthetic
  FROM public.farms f JOIN public.locations l USING (location_id)
  ON CONFLICT (farm_code) DO UPDATE SET farm_name = EXCLUDED.farm_name, owner_name = EXCLUDED.owner_name,
    location_name = EXCLUDED.location_name, region = EXCLUDED.region, zone = EXCLUDED.zone, geom = EXCLUDED.geom;

  -- fields
  INSERT INTO farm.fields (farm_id, field_code, field_name, crop_type, geom)
  SELECT ff.farm_id, p.code, 'Plot ' || p.code, coalesce(upper(p.current_crop), 'WHEAT'), ST_Multi(p.boundary)
  FROM public.agricultural_plots p
  JOIN public.farms f ON f.farm_id = p.farm_id
  JOIN farm.farms ff ON ff.farm_code = f.code
  WHERE p.boundary IS NOT NULL AND ST_IsValid(p.boundary)
  ON CONFLICT (field_code) DO UPDATE SET farm_id = EXCLUDED.farm_id, geom = EXCLUDED.geom;

  -- soil samples
  INSERT INTO farm.soil_samples (field_id, sample_code, sample_date, depth_top_cm, depth_bottom_cm, ph,
         organic_matter_pct, total_n_pct, available_p_ppm, exchangeable_k_cmol_kg, ec_ds_m,
         sand_pct, silt_pct, clay_pct, texture_class, geom, is_synthetic)
  SELECT fl.field_id, s.sample_code, s.sample_date, coalesce(s.depth_top_cm, 0), s.depth_bottom_cm, s.ph,
         s.organic_matter_pct, s.total_n_pct, s.available_p_ppm, s.exchangeable_k_cmol_kg, s.ec_ds_m,
         s.sand_pct, s.silt_pct, s.clay_pct, s.texture_class, s.sampling_point, s.is_synthetic
  FROM public.soil_properties s
  JOIN public.agricultural_plots p ON p.plot_id = s.plot_id
  JOIN farm.fields fl ON fl.field_code = p.code
  WHERE s.sample_code IS NOT NULL AND s.sample_date IS NOT NULL AND s.depth_bottom_cm IS NOT NULL
  ON CONFLICT (sample_code) DO NOTHING;

  -- imagery campaigns
  INSERT INTO rs.imagery_campaigns (source_ref, platform, sensor, acquired_at, resolution_m, cloud_cover_pct,
         raster_path, footprint, is_synthetic)
  SELECT 'SAT:' || i.image_id,
         CASE WHEN i.platform ILIKE '%LANDSAT%9%' THEN 'LANDSAT-9'
              WHEN i.platform ILIKE '%LANDSAT%' THEN 'LANDSAT-8'
              WHEN i.platform ILIKE '%2B%' THEN 'SENTINEL-2B'
              WHEN i.platform ILIKE '%2C%' THEN 'SENTINEL-2C'
              WHEN i.platform ILIKE '%SENTINEL%' THEN 'SENTINEL-2A'
              ELSE 'OTHER' END,
         i.platform, i.acquired_at, i.resolution_m, i.cloud_cover_pct, i.file_path,
         CASE WHEN GeometryType(i.footprint) = 'POLYGON' THEN i.footprint END, i.is_synthetic
  FROM public.satellite_imagery i
  UNION ALL
  SELECT 'UAV:' || u.image_id, 'UAV', u.sensor_model, u.acquired_at, u.resolution_m, NULL, u.file_path,
         CASE WHEN GeometryType(u.footprint) = 'POLYGON' THEN u.footprint END, u.is_synthetic
  FROM public.uav_imagery u
  ON CONFLICT (source_ref) DO UPDATE SET acquired_at = EXCLUDED.acquired_at, cloud_cover_pct = EXCLUDED.cloud_cover_pct,
    raster_path = EXCLUDED.raster_path, footprint = EXCLUDED.footprint;

  -- field metrics (vegetation indices computed by the imagery pipeline)
  INSERT INTO rs.field_metrics (field_id, campaign_id, metric_id, mean_value, min_value, max_value, std_dev, pixel_count)
  SELECT fl.field_id, c.campaign_id, m.metric_id, v.mean, v.min, v.max, v.std, v.n_pixels
  FROM public.vegetation_indices v
  JOIN public.agricultural_plots p ON p.plot_id = v.plot_id
  JOIN farm.fields fl ON fl.field_code = p.code
  JOIN rs.imagery_campaigns c ON c.source_ref = (CASE v.source_type WHEN 'SATELLITE' THEN 'SAT:' ELSE 'UAV:' END) || v.source_image_id
  JOIN ref.rs_metrics m ON m.metric_code = v.index_name
  WHERE v.source_type IN ('SATELLITE','UAV') AND v.source_image_id IS NOT NULL
  ON CONFLICT (field_id, campaign_id, metric_id) DO UPDATE SET mean_value = EXCLUDED.mean_value,
    min_value = EXCLUDED.min_value, max_value = EXCLUDED.max_value, std_dev = EXCLUDED.std_dev,
    pixel_count = EXCLUDED.pixel_count;

  -- crop cycles
  INSERT INTO agri.crop_cycles (field_id, season_label, crop, cultivar, sowing_date, harvest_date, irrigation_type)
  SELECT fl.field_id, ci.season_label, coalesce(upper(ci.crop_type), 'WHEAT'), ci.variety, ci.sowing_date,
         coalesce(yo.harvest_date, ci.expected_harvest_date),
         CASE upper(coalesce(ci.irrigation_method, ''))
              WHEN 'SPRINKLER' THEN 'SPRINKLER' WHEN 'DRIP' THEN 'DRIP' WHEN 'FURROW' THEN 'FURROW'
              WHEN 'FLOOD' THEN 'FLOOD' WHEN 'CENTER_PIVOT' THEN 'CENTER_PIVOT'
              WHEN 'RAINFED' THEN 'RAINFED' WHEN '' THEN 'RAINFED' ELSE 'OTHER' END
  FROM public.crop_information ci
  JOIN public.agricultural_plots p ON p.plot_id = ci.plot_id
  JOIN farm.fields fl ON fl.field_code = p.code
  LEFT JOIN public.yield_observations yo ON yo.plot_id = ci.plot_id AND yo.season_label = ci.season_label
  ON CONFLICT (field_id, season_label) DO UPDATE SET cultivar = EXCLUDED.cultivar, sowing_date = EXCLUDED.sowing_date,
    harvest_date = EXCLUDED.harvest_date, irrigation_type = EXCLUDED.irrigation_type;

  -- phenology
  INSERT INTO agri.phenology_observations (cycle_id, obs_date, zadoks_stage, stage_name)
  SELECT DISTINCT ON (cc.cycle_id, g.observed_on) cc.cycle_id, g.observed_on, g.zadoks_code, g.growth_stage
  FROM public.crop_growth_observations g
  JOIN public.crop_information ci ON ci.crop_id = g.crop_id
  JOIN public.agricultural_plots p ON p.plot_id = ci.plot_id
  JOIN farm.fields fl ON fl.field_code = p.code
  JOIN agri.crop_cycles cc ON cc.field_id = fl.field_id AND cc.season_label = ci.season_label
  WHERE g.zadoks_code IS NOT NULL
  ORDER BY cc.cycle_id, g.observed_on, g.obs_id DESC
  ON CONFLICT (cycle_id, obs_date) DO UPDATE SET zadoks_stage = EXCLUDED.zadoks_stage, stage_name = EXCLUDED.stage_name;

  -- management: sowing + basal fertiliser (P converted to P2O5 x 2.2914) + completed irrigations
  INSERT INTO agri.management_events (source_ref, cycle_id, event_date, event_type, notes)
  SELECT 'SOW:' || ci.crop_id, cc.cycle_id, ci.sowing_date, 'SOWING', 'Cultivar ' || coalesce(ci.variety, 'unknown')
  FROM public.crop_information ci
  JOIN public.agricultural_plots p ON p.plot_id = ci.plot_id
  JOIN farm.fields fl ON fl.field_code = p.code
  JOIN agri.crop_cycles cc ON cc.field_id = fl.field_id AND cc.season_label = ci.season_label
  WHERE ci.sowing_date IS NOT NULL
  ON CONFLICT (source_ref) DO NOTHING;

  INSERT INTO agri.management_events (source_ref, cycle_id, event_date, event_type, fertilizer_product,
         n_applied_kg_ha, p2o5_kg_ha, notes)
  SELECT 'FERT:' || ci.crop_id, cc.cycle_id, ci.sowing_date, 'FERTILIZATION', 'Basal N + P',
         ci.fertilizer_n_kg_ha, round((ci.fertilizer_p_kg_ha * 2.2914)::numeric, 2), 'P2O5 converted from elemental P'
  FROM public.crop_information ci
  JOIN public.agricultural_plots p ON p.plot_id = ci.plot_id
  JOIN farm.fields fl ON fl.field_code = p.code
  JOIN agri.crop_cycles cc ON cc.field_id = fl.field_id AND cc.season_label = ci.season_label
  WHERE ci.sowing_date IS NOT NULL AND (ci.fertilizer_n_kg_ha IS NOT NULL OR ci.fertilizer_p_kg_ha IS NOT NULL)
  ON CONFLICT (source_ref) DO NOTHING;

  INSERT INTO agri.management_events (source_ref, cycle_id, event_date, event_type, irrigation_mm, notes)
  SELECT DISTINCT ON (e.event_id) 'IRR:' || e.event_id, cc.cycle_id, (e.started_at AT TIME ZONE 'Africa/Addis_Ababa')::date,
         'IRRIGATION', e.applied_depth_mm, e.actuation || ' irrigation (' || e.trigger_type || ')'
  FROM public.irrigation_events e
  JOIN public.agricultural_plots p ON p.plot_id = e.plot_id
  JOIN farm.fields fl ON fl.field_code = p.code
  JOIN public.crop_information ci ON ci.plot_id = e.plot_id AND ci.sowing_date <= (e.started_at AT TIME ZONE 'Africa/Addis_Ababa')::date
  JOIN agri.crop_cycles cc ON cc.field_id = fl.field_id AND cc.season_label = ci.season_label
  WHERE e.status = 'COMPLETED' AND e.applied_depth_mm IS NOT NULL
  ORDER BY e.event_id, ci.sowing_date DESC
  ON CONFLICT (source_ref) DO NOTHING;

  -- weather
  INSERT INTO agri.weather_stations (station_code, station_name, geom, elevation_m, source)
  SELECT s.station_code, l.name || ' weather station', s.geom, l.elevation_m,
         CASE WHEN s.is_synthetic THEN 'SYNTHETIC' ELSE coalesce(s.device_model, 'AWS') END
  FROM public.iot_sensor_stations s JOIN public.locations l USING (location_id)
  WHERE s.station_type = 'WEATHER_STATION' AND s.geom IS NOT NULL
  ON CONFLICT (station_code) DO UPDATE SET geom = EXCLUDED.geom;

  INSERT INTO agri.weather_daily (station_id, obs_date, tmin_c, tmax_c, tmean_c, rainfall_mm, et0_mm, rh_mean_pct,
         wind_speed_2m_ms, solar_radiation_mj_m2, is_synthetic)
  SELECT DISTINCT ON (ws.station_id, (w.observed_at AT TIME ZONE 'Africa/Addis_Ababa')::date)
         ws.station_id, (w.observed_at AT TIME ZONE 'Africa/Addis_Ababa')::date, w.tmin_c, w.tmax_c,
         coalesce(w.air_temp_c, (w.tmin_c + w.tmax_c) / 2), w.rainfall_mm, w.et0_mm, w.relative_humidity_pct,
         w.wind_speed_2m_ms, w.solar_radiation_mj_m2, w.is_synthetic
  FROM public.weather_observations w
  JOIN public.iot_sensor_stations s ON s.station_id = w.station_id
  JOIN agri.weather_stations ws ON ws.station_code = s.station_code
  WHERE w.period = 'DAILY'
  ORDER BY ws.station_id, (w.observed_at AT TIME ZONE 'Africa/Addis_Ababa')::date, w.observed_at DESC
  ON CONFLICT (station_id, obs_date) DO UPDATE SET tmin_c = EXCLUDED.tmin_c, tmax_c = EXCLUDED.tmax_c,
    tmean_c = EXCLUDED.tmean_c, rainfall_mm = EXCLUDED.rainfall_mm, et0_mm = EXCLUDED.et0_mm,
    rh_mean_pct = EXCLUDED.rh_mean_pct, wind_speed_2m_ms = EXCLUDED.wind_speed_2m_ms,
    solar_radiation_mj_m2 = EXCLUDED.solar_radiation_mj_m2;

  -- yield observations
  INSERT INTO agri.yield_observations (source_ref, cycle_id, obs_date, method, yield_t_ha, grain_moisture_pct,
         harvested_area_ha, geom, is_synthetic)
  SELECT 'YOBS:' || y.obs_id, cc.cycle_id, y.harvest_date,
         CASE WHEN y.measurement_method ILIKE '%combine%' OR y.measurement_method ILIKE '%monitor%' THEN 'COMBINE_MONITOR'
              WHEN y.measurement_method ILIKE '%farmer%' OR y.measurement_method ILIKE '%report%' THEN 'FARMER_REPORT'
              ELSE 'CROP_CUT' END,
         y.grain_yield_t_ha, y.grain_moisture_pct, coalesce(y.harvested_area_ha, p.area_ha), p.centroid, y.is_synthetic
  FROM public.yield_observations y
  JOIN public.agricultural_plots p ON p.plot_id = y.plot_id
  JOIN farm.fields fl ON fl.field_code = p.code
  JOIN agri.crop_cycles cc ON cc.field_id = fl.field_id AND cc.season_label = y.season_label
  WHERE y.harvest_date IS NOT NULL AND y.grain_yield_t_ha IS NOT NULL
  ON CONFLICT (source_ref) DO UPDATE SET yield_t_ha = EXCLUDED.yield_t_ha, obs_date = EXCLUDED.obs_date;

  -- models
  INSERT INTO model.yield_models (model_name, model_version, algorithm, metric_set, coefficients, r2, rmse, mae,
         trained_on, created_at, is_active)
  SELECT m.model_name, m.model_version,
         CASE m.model_name WHEN 'RANDOM_FOREST' THEN 'RF' WHEN 'MLR' THEN 'MLR' WHEN 'XGBOOST' THEN 'XGBOOST'
              WHEN 'LIGHTGBM' THEN 'LIGHTGBM' WHEN 'SVR' THEN 'SVR' WHEN 'ENSEMBLE' THEN 'ENSEMBLE' ELSE 'OTHER' END,
         m.features, NULL,
         (m.metrics->'test'->>'r2')::double precision, (m.metrics->'test'->>'rmse')::double precision,
         (m.metrics->'test'->>'mae')::double precision,
         concat_ws('; ', m.split_strategy, 'n_train=' || m.n_train, 'n_test=' || m.n_test,
                   CASE WHEN m.trained_on_synthetic THEN 'SYNTHETIC DEMONSTRATION DATA' END),
         m.trained_at, m.is_active
  FROM public.ml_models m
  ON CONFLICT (model_name, model_version) DO UPDATE SET is_active = EXCLUDED.is_active, r2 = EXCLUDED.r2,
    rmse = EXCLUDED.rmse, mae = EXCLUDED.mae;

  -- estimations (ensemble forecasts)
  INSERT INTO model.yield_estimations (source_ref, model_id, cycle_id, estimated_yield_t_ha, ci_lower_t_ha, ci_upper_t_ha,
         ci_level, feature_snapshot, estimated_at, is_valid, is_synthetic)
  SELECT 'PRED:' || yp.pred_id, ym.model_id, cc.cycle_id, yp.predicted_yield_t_ha,
         least(yp.lower_t_ha, yp.predicted_yield_t_ha), greatest(yp.upper_t_ha, yp.predicted_yield_t_ha),
         coalesce(yp.interval_level, 0.90), yp.features, yp.predicted_at, TRUE, yp.is_synthetic
  FROM public.yield_predictions yp
  JOIN public.agricultural_plots p ON p.plot_id = yp.plot_id
  JOIN farm.fields fl ON fl.field_code = p.code
  JOIN agri.crop_cycles cc ON cc.field_id = fl.field_id AND cc.season_label = yp.season_label
  JOIN model.yield_models ym ON ym.model_name = yp.model_name AND ym.model_version = yp.model_version
  ON CONFLICT (source_ref) DO NOTHING;

  RETURN QUERY
  SELECT 'ref.rs_metrics', count(*) FROM ref.rs_metrics UNION ALL
  SELECT 'farm.farms', count(*) FROM farm.farms UNION ALL
  SELECT 'farm.fields', count(*) FROM farm.fields UNION ALL
  SELECT 'farm.soil_samples', count(*) FROM farm.soil_samples UNION ALL
  SELECT 'rs.imagery_campaigns', count(*) FROM rs.imagery_campaigns UNION ALL
  SELECT 'rs.field_metrics', count(*) FROM rs.field_metrics UNION ALL
  SELECT 'agri.crop_cycles', count(*) FROM agri.crop_cycles UNION ALL
  SELECT 'agri.phenology_observations', count(*) FROM agri.phenology_observations UNION ALL
  SELECT 'agri.management_events', count(*) FROM agri.management_events UNION ALL
  SELECT 'agri.weather_stations', count(*) FROM agri.weather_stations UNION ALL
  SELECT 'agri.weather_daily', count(*) FROM agri.weather_daily UNION ALL
  SELECT 'agri.yield_observations', count(*) FROM agri.yield_observations UNION ALL
  SELECT 'model.yield_models', count(*) FROM model.yield_models UNION ALL
  SELECT 'model.yield_estimations', count(*) FROM model.yield_estimations;
END;
$$;

COMMENT ON FUNCTION public.sync_research_schema() IS
  'Upserts the ref/farm/rs/agri/model research schema from the operational public tables; safe to run repeatedly.';
