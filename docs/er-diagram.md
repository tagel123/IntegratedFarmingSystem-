# Entity–relationship diagram

Generated from `database/init/01_schema.sql` (30 tables, plus PostGIS
`spatial_ref_sys`). Geometry columns are stored in EPSG:4326; metric calculations
use EPSG:32637.

## Core spatial hierarchy

```mermaid
erDiagram
  locations ||--o{ farms : contains
  farms ||--o{ agricultural_plots : contains
  agricultural_plots ||--o{ soil_properties : sampled
  agricultural_plots ||--o{ iot_sensor_stations : monitored_by
  iot_sensor_stations ||--o{ soil_moisture_observations : records
  agricultural_plots ||--o{ crop_information : grows
  agricultural_plots ||--o{ irrigation_recommendations : receives
  irrigation_recommendations ||--o{ irrigation_events : triggers
  irrigation_infrastructure ||--o{ irrigation_events : valve
  satellite_imagery ||--o{ vegetation_indices : derived
  uav_imagery ||--o{ spatial_texture_features : derived
  agricultural_plots ||--o{ yield_observations : harvested
  agricultural_plots ||--o{ yield_predictions : forecast
  uploaded_datasets ||--o{ soil_properties : provenance
```

## Full schema

```mermaid
erDiagram
  locations ||--o{ farms : "location_id"
  farms ||--o{ agricultural_plots : "farm_id"
  system_users ||--o{ uploaded_datasets : "user_id"
  locations ||--o{ uploaded_datasets : "location_id"
  farms ||--o{ uploaded_datasets : "farm_id"
  agricultural_plots ||--o{ uploaded_datasets : "plot_id"
  agricultural_plots ||--o{ soil_properties : "plot_id"
  uploaded_datasets ||--o{ soil_properties : "uploaded_dataset_id"
  locations ||--o{ iot_sensor_stations : "location_id"
  farms ||--o{ iot_sensor_stations : "farm_id"
  agricultural_plots ||--o{ iot_sensor_stations : "plot_id"
  iot_sensor_stations ||--o{ soil_moisture_observations : "station_id"
  agricultural_plots ||--o{ soil_moisture_observations : "plot_id"
  iot_sensor_stations ||--o{ humidity_observations : "station_id"
  iot_sensor_stations ||--o{ temperature_observations : "station_id"
  iot_sensor_stations ||--o{ weather_observations : "station_id"
  locations ||--o{ weather_observations : "location_id"
  agricultural_plots ||--o{ crop_information : "plot_id"
  crop_information ||--o{ crop_growth_observations : "crop_id"
  agricultural_plots ||--o{ crop_growth_observations : "plot_id"
  uploaded_datasets ||--o{ crop_growth_observations : "uploaded_dataset_id"
  locations ||--o{ satellite_imagery : "location_id"
  uploaded_datasets ||--o{ satellite_imagery : "uploaded_dataset_id"
  locations ||--o{ uav_imagery : "location_id"
  farms ||--o{ uav_imagery : "farm_id"
  uploaded_datasets ||--o{ uav_imagery : "uploaded_dataset_id"
  agricultural_plots ||--o{ spectral_reflectance : "plot_id"
  uploaded_datasets ||--o{ spectral_reflectance : "uploaded_dataset_id"
  agricultural_plots ||--o{ vegetation_indices : "plot_id"
  agricultural_plots ||--o{ spatial_texture_features : "plot_id"
  locations ||--o{ irrigation_infrastructure : "location_id"
  farms ||--o{ irrigation_infrastructure : "farm_id"
  agricultural_plots ||--o{ irrigation_infrastructure : "plot_id"
  agricultural_plots ||--o{ irrigation_recommendations : "plot_id"
  agricultural_plots ||--o{ irrigation_events : "plot_id"
  irrigation_infrastructure ||--o{ irrigation_events : "valve_infra_id"
  irrigation_recommendations ||--o{ irrigation_events : "recommendation_id"
  system_users ||--o{ irrigation_events : "requested_by"
  farms ||--o{ irrigation_control_state : "farm_id"
  system_users ||--o{ irrigation_control_state : "updated_by"
  agricultural_plots ||--o{ yield_observations : "plot_id"
  uploaded_datasets ||--o{ yield_observations : "uploaded_dataset_id"
  agricultural_plots ||--o{ yield_predictions : "plot_id"
  agricultural_plots ||--o{ yield_training_dataset : "plot_id"
  uploaded_datasets ||--o{ yield_training_dataset : "uploaded_dataset_id"
  locations ||--o{ agricultural_information_products : "location_id"
  farms ||--o{ agricultural_information_products : "farm_id"
  agricultural_plots ||--o{ agricultural_information_products : "plot_id"
  system_users ||--o{ agricultural_information_products : "generated_by"
  locations ||--o{ alerts : "location_id"
  farms ||--o{ alerts : "farm_id"
  agricultural_plots ||--o{ alerts : "plot_id"
  iot_sensor_stations ||--o{ alerts : "station_id"
  system_users ||--o{ alerts : "acknowledged_by"
  system_users ||--o{ analysis_history : "user_id"
  system_users ||--o{ audit_log : "user_id"
  system_users {
    serial user_id PK
    text username
    text email
    text full_name
    text password_hash
    text role
    text organization
    boolean is_active
    timestamptz created_at
    timestamptz last_login
  }
  locations {
    serial location_id PK
    text code
    text name
    text region
    text zone
    text description
    double elevation_m
    text agro_ecological_zone
    double mean_annual_rainfall_mm
    text dominant_soil
    integer utm_epsg
    geometry_point centroid
    geometry_multipolygon boundary
    double area_ha
    data_source_t data_source
    boolean is_synthetic
    jsonb metadata
    timestamptz created_at
  }
  farms {
    serial farm_id PK
    integer location_id FK
    text code
    text name
    text manager_name
    text management_type
    text irrigation_system
    geometry_multipolygon boundary
    geometry_point centroid
    double area_ha
    data_source_t data_source
    boolean is_synthetic
    jsonb metadata
    timestamptz created_at
  }
  agricultural_plots {
    serial plot_id PK
    integer farm_id FK
    text code
    integer plot_number
    text land_use
    text current_crop
    geometry_multipolygon boundary
    geometry_point centroid
    double area_ha
    double elevation_m
    double slope_pct
    text status
    data_source_t data_source
    boolean is_synthetic
    jsonb metadata
    timestamptz created_at
  }
  uploaded_datasets {
    uuid dataset_id PK
    integer user_id FK
    text original_filename
    text stored_path
    bigint file_size_bytes
    text file_format
    text data_type
    text status
    text checksum_sha256
    text crs_detected
    jsonb metadata
    jsonb quality_report
    jsonb preview
    integer location_id FK
    integer farm_id FK
    integer plot_id FK
    date observation_date
    text analysis_type
    boolean authorize_training
    boolean is_synthetic
    jsonb provenance
    jsonb result_summary
    text error_message
    timestamptz uploaded_at
    timestamptz confirmed_at
    timestamptz processed_at
  }
  soil_properties {
    serial soil_id PK
    integer plot_id FK
    text sample_code
    geometry_point sampling_point
    date sample_date
    double depth_top_cm
    double depth_bottom_cm
    double ph
    double ec_ds_m
    double organic_matter_pct
    double total_n_pct
    double available_p_ppm
    double exchangeable_k_cmol_kg
    double cec_cmol_kg
    double sand_pct
    double silt_pct
    double clay_pct
    text texture_class
    double bulk_density_g_cm3
    double field_capacity_vwc
    double wilting_point_vwc
    double saturation_vwc
    double available_water_capacity_mm_m
    double soil_depth_cm
    text lab_method
    data_source_t data_source
    boolean is_synthetic
    uuid uploaded_dataset_id FK
    jsonb metadata
    timestamptz created_at
  }
  iot_sensor_stations {
    serial station_id PK
    text station_code
    integer location_id FK
    integer farm_id FK
    integer plot_id FK
    text station_type
    text device_model
    geometry_point geom
    double sensor_depth_cm
    date install_date
    text status
    timestamptz last_seen
    text mqtt_topic
    text firmware
    jsonb calibration
    data_source_t data_source
    boolean is_synthetic
    jsonb metadata
    timestamptz created_at
  }
  soil_moisture_observations {
    bigserial obs_id PK
    integer station_id FK
    integer plot_id FK
    timestamptz observed_at
    double depth_cm
    double vwc_pct
    double soil_temp_c
    text sensor_status
    quality_flag_t quality_flag
    data_source_t data_source
    boolean is_synthetic
    timestamptz ingested_at
  }
  humidity_observations {
    bigserial obs_id PK
    integer station_id FK
    timestamptz observed_at
    double relative_humidity_pct
    quality_flag_t quality_flag
    data_source_t data_source
    boolean is_synthetic
    timestamptz ingested_at
  }
  temperature_observations {
    bigserial obs_id PK
    integer station_id FK
    timestamptz observed_at
    double air_temp_c
    quality_flag_t quality_flag
    data_source_t data_source
    boolean is_synthetic
    timestamptz ingested_at
  }
  weather_observations {
    bigserial obs_id PK
    integer station_id FK
    integer location_id FK
    timestamptz observed_at
    text period
    double rainfall_mm
    double air_temp_c
    double tmin_c
    double tmax_c
    double relative_humidity_pct
    double rh_min_pct
    double rh_max_pct
    double wind_speed_2m_ms
    double solar_radiation_mj_m2
    double et0_mm
    text et0_method
    double rain_forecast_24h_mm
    quality_flag_t quality_flag
    data_source_t data_source
    boolean is_synthetic
    timestamptz ingested_at
  }
  crop_information {
    serial crop_id PK
    integer plot_id FK
    text season_label
    text crop_type
    text variety
    date sowing_date
    date expected_harvest_date
    double seed_rate_kg_ha
    double fertilizer_n_kg_ha
    double fertilizer_p_kg_ha
    text previous_crop
    text irrigation_method
    double kc_ini
    integer_ l_ini
    double zr_min_m
    double p_base
    data_source_t data_source
    boolean is_synthetic
    jsonb metadata
    timestamptz created_at
  }
  crop_growth_observations {
    bigserial obs_id PK
    integer crop_id FK
    integer plot_id FK
    date observed_on
    integer das
    text growth_stage
    integer zadoks_code
    double plant_height_cm
    double lai
    double canopy_cover_pct
    integer disease_score
    text disease_type
    double water_stress_index
    text notes
    data_source_t data_source
    boolean is_synthetic
    uuid uploaded_dataset_id FK
    timestamptz created_at
  }
  satellite_imagery {
    serial image_id PK
    integer location_id FK
    text platform
    text product_id
    timestamptz acquired_at
    double cloud_cover_pct
    text processing_level
    integer crs_epsg
    double resolution_m
    text__ band_names
    double scale_factor
    double nodata_value
    integer_ width_px
    text file_path
    geometry_polygon footprint
    text status
    data_source_t data_source
    boolean is_synthetic
    uuid uploaded_dataset_id FK
    jsonb metadata
    timestamptz created_at
  }
  uav_imagery {
    serial image_id PK
    integer location_id FK
    integer farm_id FK
    text sensor_model
    timestamptz acquired_at
    double flight_altitude_m
    double gsd_cm
    integer crs_epsg
    double resolution_m
    text__ band_names
    double scale_factor
    double nodata_value
    integer_ width_px
    text file_path
    geometry_polygon footprint
    text status
    data_source_t data_source
    boolean is_synthetic
    uuid uploaded_dataset_id FK
    jsonb metadata
    timestamptz created_at
  }
  spectral_reflectance {
    bigserial refl_id PK
    integer plot_id FK
    text source_type
    integer source_image_id
    date observed_on
    text measurement_level
    text statistic
    geometry_point sample_point
    double green
    double red
    double red_edge
    double nir
    integer n_pixels
    data_source_t data_source
    boolean is_synthetic
    uuid uploaded_dataset_id FK
    timestamptz created_at
  }
  vegetation_indices {
    bigserial vi_id PK
    integer plot_id FK
    text source_type
    integer source_image_id
    date observed_on
    text index_name
    double mean
    double median
    integer n_pixels
    data_source_t data_source
    boolean is_synthetic
    timestamptz created_at
  }
  spatial_texture_features {
    bigserial tex_id PK
    integer plot_id FK
    text source_type
    integer source_image_id
    date observed_on
    text input_layer
    integer gray_levels
    integer__ distances
    double angles_deg
    double contrast
    double dissimilarity
    double homogeneity
    double energy
    double correlation
    double asm
    double entropy
    double glcm_mean
    double glcm_variance
    double cv_pct
    integer n_pixels
    data_source_t data_source
    boolean is_synthetic
    timestamptz created_at
  }
  irrigation_infrastructure {
    serial infra_id PK
    text code
    integer location_id FK
    integer farm_id FK
    integer plot_id FK
    text infra_type
    geometry_geometry geom
    double capacity_m3_h
    double application_rate_mm_h
    double application_efficiency
    double length_m
    text operational_status
    text comm_status
    timestamptz last_heartbeat
    boolean hardware_integrated
    data_source_t data_source
    boolean is_synthetic
    jsonb metadata
    timestamptz created_at
  }
  irrigation_recommendations {
    bigserial rec_id PK
    integer plot_id FK
    timestamptz computed_at
    timestamptz as_of
    text status
    text_ growth_stage
    double soil_moisture_vwc_pct
    double threshold_vwc_pct
    double field_capacity_vwc_pct
    double wilting_point_vwc_pct
    double root_depth_m
    double taw_mm
    double raw_mm
    double depletion_mm
    double depletion_fraction_p
    double kc
    double rh_pct
    double effective_rain_expected_mm
    double net_irrigation_mm
    double gross_irrigation_mm
    double irrigation_volume_m3
    double duration_min
    timestamptz next_monitoring_at
    text rationale
    jsonb details
    text engine_version
    data_source_t data_source
    boolean is_synthetic
  }
  irrigation_events {
    bigserial event_id PK
    integer plot_id FK
    integer valve_infra_id FK
    bigint recommendation_id FK
    timestamptz started_at
    timestamptz ended_at
    double planned_duration_min
    double applied_depth_mm
    double volume_m3
    text trigger_type
    text operating_mode
    text actuation
    text status
    integer requested_by FK
    text notes
    data_source_t data_source
    boolean is_synthetic
    timestamptz created_at
  }
  irrigation_control_state {
    integer farm_id PK,FK
    text operating_mode
    boolean emergency_stop
    boolean physical_actuation_enabled
    double max_duration_min
    double monitor_fraction
    double threshold_override_p
    integer updated_by FK
    timestamptz updated_at
  }
  yield_observations {
    bigserial obs_id PK
    integer plot_id FK
    text season_label
    date harvest_date
    double grain_yield_t_ha
    double biomass_t_ha
    double grain_moisture_pct
    double harvested_area_ha
    double total_production_t
    text measurement_method
    boolean included_in_training
    data_source_t data_source
    boolean is_synthetic
    uuid uploaded_dataset_id FK
    timestamptz created_at
  }
  yield_predictions {
    bigserial pred_id PK
    integer plot_id FK
    text season_label
    timestamptz predicted_at
    text model_name
    text model_version
    double predicted_yield_t_ha
    double lower_t_ha
    double upper_t_ha
    double interval_level
    double predicted_production_t
    double model_spread_t_ha
    double observed_yield_t_ha
    text validation_status
    jsonb features
    data_source_t data_source
    boolean is_synthetic
  }
  yield_training_dataset {
    bigserial sample_id PK
    integer plot_id FK
    text season_label
    jsonb features
    double grain_yield_t_ha
    data_source_t data_source
    boolean is_synthetic
    uuid uploaded_dataset_id FK
    timestamptz created_at
  }
  ml_models {
    serial model_id PK
    text model_name
    text model_version
    timestamptz trained_at
    text target
    text split_strategy
    integer_ n_train
    jsonb metrics
    jsonb cv_metrics
    jsonb feature_importance
    text__ features
    text artifact_path
    boolean is_active
    boolean trained_on_synthetic
  }
  agricultural_information_products {
    uuid product_id PK
    text product_type
    text category
    text title
    text file_format
    text file_path
    bigint file_size_bytes
    integer location_id FK
    integer farm_id FK
    integer plot_id FK
    date_ period_start
    text data_sources
    text methodology
    text limitations
    boolean is_synthetic
    integer generated_by FK
    timestamptz generated_at
    jsonb metadata
  }
  alerts {
    bigserial alert_id PK
    text alert_type
    text severity
    integer location_id FK
    integer farm_id FK
    integer plot_id FK
    integer station_id FK
    text message
    jsonb details
    boolean is_synthetic
    timestamptz created_at
    timestamptz acknowledged_at
    integer acknowledged_by FK
  }
  analysis_history {
    uuid analysis_id PK
    integer user_id FK
    text analysis_type
    jsonb target
    jsonb parameters
    text status
    double progress_pct
    text message
    jsonb result_summary
    timestamptz started_at
    timestamptz finished_at
  }
  audit_log {
    bigserial audit_id PK
    integer user_id FK
    text username
    text action
    text resource
    text outcome
    text ip_address
    jsonb details
    timestamptz created_at
  }
```

## Table purposes

| Table | Purpose |
|---|---|
| locations | The three study areas (boundary polygon, centroid, elevation, agro-ecology) |
| farms | Farms within a location (boundary, management type, irrigation system) |
| agricultural_plots | Management units; `area_ha` and centroid computed by trigger in UTM 37N |
| soil_properties | Laboratory/field soil samples per depth (texture, pH, OM, N, P, EC, FC, WP, BD, AWC) |
| iot_sensor_stations | Soil nodes and weather stations with status and last-seen time |
| soil_moisture_observations / humidity_observations / temperature_observations | Hourly telemetry with `quality_flag` and `data_source` |
| weather_observations | Hourly and daily weather, ETo and 24 h rain forecast |
| crop_information | Season, variety, sowing date, fertiliser, FAO-56 crop parameters |
| crop_growth_observations | Growth stage, Zadoks, LAI, canopy cover, disease |
| satellite_imagery / uav_imagery | Image catalogue (footprint, bands, resolution, cloud, processing status) |
| spectral_reflectance / vegetation_indices / spatial_texture_features | Plot-level statistics derived from imagery |
| irrigation_infrastructure | Water sources, pumps, mains, laterals, valves (POINT/LINESTRING) |
| irrigation_recommendations | Decision engine output with full calculation trail |
| irrigation_events | Simulated (or future physical) irrigation applications |
| irrigation_control_state | Per-farm mode, emergency lock, max duration, actuation flag |
| yield_observations / yield_training_dataset / yield_predictions / ml_models | Yield data, model features, forecasts and model registry |
| uploaded_datasets | Upload portal records with checksum, quality report and status |
| agricultural_information_products | Generated maps, reports, exports with metadata |
| alerts / analysis_history / audit_log / system_users | Operations, jobs, accountability, accounts |
