-- =============================================================================
-- Analytical views and spatial queries (Module One statistics)
-- =============================================================================

-- Total agricultural area, farms and plots per location
CREATE OR REPLACE VIEW v_location_summary AS
SELECT l.location_id, l.code, l.name,
       count(DISTINCT f.farm_id)                              AS n_farms,
       count(DISTINCT p.plot_id)                              AS n_plots,
       round(coalesce((SELECT sum(f2.area_ha) FROM farms f2 WHERE f2.location_id = l.location_id), 0)::numeric, 2) AS farm_area_ha,
       round(coalesce((SELECT sum(p2.area_ha) FROM agricultural_plots p2 JOIN farms f2 USING (farm_id)
                        WHERE f2.location_id = l.location_id), 0)::numeric, 2) AS plot_area_ha,
       ST_Y(l.centroid) AS lat, ST_X(l.centroid) AS lon, l.elevation_m, l.is_synthetic
FROM locations l
LEFT JOIN farms f ON f.location_id = l.location_id
LEFT JOIN agricultural_plots p ON p.farm_id = f.farm_id
GROUP BY l.location_id;

-- Latest crop per plot (current season = most recent sowing date)
CREATE OR REPLACE VIEW v_current_crop AS
SELECT DISTINCT ON (c.plot_id) c.*
FROM crop_information c
ORDER BY c.plot_id, c.sowing_date DESC;

-- Crop distribution by location
CREATE OR REPLACE VIEW v_crop_distribution AS
SELECT l.code AS location_code, l.name AS location_name, c.crop_type, c.variety,
       count(*) AS n_plots, round(sum(p.area_ha)::numeric, 2) AS area_ha
FROM v_current_crop c
JOIN agricultural_plots p ON p.plot_id = c.plot_id
JOIN farms f ON f.farm_id = p.farm_id
JOIN locations l ON l.location_id = f.location_id
GROUP BY l.code, l.name, c.crop_type, c.variety;

-- Representative (topsoil) soil properties per plot
CREATE OR REPLACE VIEW v_plot_soil AS
SELECT DISTINCT ON (s.plot_id) s.*
FROM soil_properties s
WHERE s.plot_id IS NOT NULL
ORDER BY s.plot_id, s.depth_top_cm, s.sample_date DESC NULLS LAST;

-- Soil spatial variability per location (mean, sd, coefficient of variation)
CREATE OR REPLACE VIEW v_soil_variability AS
SELECT l.code AS location_code, l.name AS location_name, count(*) AS n_samples,
       round(avg(s.ph)::numeric, 2) AS ph_mean, round(stddev(s.ph)::numeric, 2) AS ph_sd,
       round(avg(s.organic_matter_pct)::numeric, 2) AS om_mean, round(stddev(s.organic_matter_pct)::numeric, 2) AS om_sd,
       round(avg(s.clay_pct)::numeric, 1) AS clay_mean, round(stddev(s.clay_pct)::numeric, 1) AS clay_sd,
       round(avg(s.field_capacity_vwc)::numeric, 3) AS fc_mean, round(avg(s.wilting_point_vwc)::numeric, 3) AS wp_mean,
       round((100 * stddev(s.organic_matter_pct) / nullif(avg(s.organic_matter_pct), 0))::numeric, 1) AS om_cv_pct,
       round(avg(s.ec_ds_m)::numeric, 3) AS ec_mean
FROM soil_properties s
JOIN agricultural_plots p ON p.plot_id = s.plot_id
JOIN farms f ON f.farm_id = p.farm_id
JOIN locations l ON l.location_id = f.location_id
GROUP BY l.code, l.name;

-- Irrigation infrastructure distribution
CREATE OR REPLACE VIEW v_infrastructure_distribution AS
SELECT l.code AS location_code, i.infra_type, count(*) AS n_items,
       round(coalesce(sum(ST_Length(ST_Transform(i.geom, 32637))) FILTER (WHERE GeometryType(i.geom) LIKE '%LINESTRING'), 0)::numeric, 1) AS total_length_m,
       count(*) FILTER (WHERE i.operational_status IN ('FAULT','OFFLINE') OR i.comm_status = 'LOST') AS n_faulty
FROM irrigation_infrastructure i
JOIN locations l ON l.location_id = i.location_id
GROUP BY l.code, i.infra_type;

-- Latest soil-moisture observation per soil node
CREATE OR REPLACE VIEW v_latest_soil_moisture AS
SELECT DISTINCT ON (o.station_id) o.station_id, s.station_code, o.plot_id, o.observed_at, o.vwc_pct,
       o.soil_temp_c, o.quality_flag, o.sensor_status, o.data_source, s.geom
FROM soil_moisture_observations o
JOIN iot_sensor_stations s ON s.station_id = o.station_id
ORDER BY o.station_id, o.observed_at DESC;

-- Latest irrigation recommendation per plot
CREATE OR REPLACE VIEW v_latest_recommendation AS
SELECT DISTINCT ON (r.plot_id) r.*
FROM irrigation_recommendations r
ORDER BY r.plot_id, r.as_of DESC, r.rec_id DESC;

-- Latest yield prediction per plot and season (active ensemble)
CREATE OR REPLACE VIEW v_latest_yield_prediction AS
SELECT DISTINCT ON (y.plot_id, y.season_label) y.*
FROM yield_predictions y
WHERE y.model_name = 'ENSEMBLE'
ORDER BY y.plot_id, y.season_label, y.predicted_at DESC;

-- Wheat production statistics by location and season (observed harvests)
CREATE OR REPLACE VIEW v_wheat_production AS
SELECT l.code AS location_code, l.name AS location_name, y.season_label,
       count(*) AS n_plots,
       round(avg(y.grain_yield_t_ha)::numeric, 2) AS mean_yield_t_ha,
       round(stddev(y.grain_yield_t_ha)::numeric, 2) AS sd_yield_t_ha,
       round(min(y.grain_yield_t_ha)::numeric, 2) AS min_yield_t_ha,
       round(max(y.grain_yield_t_ha)::numeric, 2) AS max_yield_t_ha,
       round(sum(y.grain_yield_t_ha * p.area_ha)::numeric, 1) AS total_production_t,
       bool_or(y.is_synthetic) AS is_synthetic
FROM yield_observations y
JOIN agricultural_plots p ON p.plot_id = y.plot_id
JOIN farms f ON f.farm_id = p.farm_id
JOIN locations l ON l.location_id = f.location_id
GROUP BY l.code, l.name, y.season_label;
