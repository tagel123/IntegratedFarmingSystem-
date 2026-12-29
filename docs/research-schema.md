# Research schema (ref · farm · rs · agri · model)

File: `database/init/04_research_schema.sql` — 14 PostgreSQL/PostGIS tables in five schemas,
created idempotently on every start (Docker Compose initdb, Render start script).

The application keeps using its operational tables in `public`. The research schema is a
normalised, analysis-friendly layer filled from them by `public.sync_research_schema()`, which the
API runs at start-up and every `RECOMPUTE_INTERVAL_S` (5 min). The sync upserts by natural keys
(`farm_code`, `field_code`, `sample_code`, `source_ref`, …), so it is safe to repeat and never deletes
rows you add yourself. Rows copied from the demonstration dataset have `is_synthetic = TRUE`.

```sql
SELECT * FROM public.sync_research_schema();   -- run manually; returns row counts per table
```

```mermaid
erDiagram
  farm_farms ||--o{ farm_fields : has
  farm_fields ||--o{ farm_soil_samples : sampled
  farm_fields ||--o{ rs_field_metrics : measured
  rs_imagery_campaigns ||--o{ rs_field_metrics : from
  ref_rs_metrics ||--o{ rs_field_metrics : of
  farm_fields ||--o{ agri_crop_cycles : grows
  agri_crop_cycles ||--o{ agri_phenology_observations : stages
  agri_crop_cycles ||--o{ agri_management_events : managed
  agri_crop_cycles ||--o{ agri_yield_observations : harvested
  agri_weather_stations ||--o{ agri_weather_daily : records
  model_yield_models ||--o{ model_yield_estimations : produces
  agri_crop_cycles ||--o{ model_yield_estimations : for
```

| Table | Key columns | Notes |
|---|---|---|
| `ref.rs_metrics` | `metric_id SMALLSERIAL`, `metric_code` UNIQUE | Seeded with NDVI, NDRE, EVI, LAI, C_HEIGHT, C_COVER, C_TEMP, CWSI plus the 10 other indices the pipeline computes (EVI2, GNDVI, SAVI, OSAVI, CIRE, CIG, MTCI, MCARI2, RVI, NDWI_G) |
| `farm.farms` | `farm_id`, `farm_code` UNIQUE | Owner, contact phone/email, region/zone/woreda/kebele, optional MULTIPOLYGON boundary |
| `farm.fields` | `field_id`, `farm_id` FK, `field_code` UNIQUE | `geom MULTIPOLYGON 4326`, `area_ha` and `centroid` GENERATED (geodesic area), `CHECK (ST_IsValid(geom))` |
| `farm.soil_samples` | `sample_id`, `field_id` FK, `sample_code` UNIQUE | pH, OM, N, P, K, EC, texture (sum ≈ 100 check), POINT geometry |
| `rs.imagery_campaigns` | `campaign_id`, `source_ref` UNIQUE | Platform restricted to SENTINEL-2A/2B/2C, LANDSAT-8/9, UAV, OTHER; footprint POLYGON |
| `rs.field_metrics` | `metric_row_id BIGSERIAL` | FKs to field/campaign/metric; `UNIQUE (field_id, campaign_id, metric_id)` |
| `agri.crop_cycles` | `cycle_id`, `UNIQUE (field_id, season_label)` | Cultivar, sowing/harvest (harvest > sowing), irrigation type |
| `agri.phenology_observations` | `observation_id`, `UNIQUE (cycle_id, obs_date)` | `zadoks_stage NUMERIC(4,1)` 0–99 |
| `agri.management_events` | `event_id`, `source_ref` UNIQUE | SOWING / IRRIGATION / FERTILIZATION / SPRAYING / WEEDING / HARVEST / OTHER; irrigation needs `irrigation_mm` |
| `agri.weather_stations` | `station_id`, `station_code` UNIQUE | POINT, elevation, source |
| `agri.weather_daily` | PK `(station_id, obs_date)` | Tmin ≤ Tmax, rain, ET0, RH, wind, radiation |
| `agri.yield_observations` | `yield_obs_id`, `source_ref` UNIQUE | Method COMBINE_MONITOR / CROP_CUT / FARMER_REPORT; 0–20 t/ha |
| `model.yield_models` | `model_id`, `UNIQUE (model_name, model_version)` | Algorithm MLR / RF / XGBOOST / LIGHTGBM / SVR / ENSEMBLE / OTHER; r2, rmse, mae |
| `model.yield_estimations` | `estimation_id BIGSERIAL`, `source_ref` UNIQUE | Estimate with CI bounds (lower ≤ estimate ≤ upper), feature snapshot JSONB |

## Choices made where the specification was uncertain

- Soil depth stored as `depth_top_cm` + `depth_bottom_cm` (a single `depth_cm` cannot describe a layer).
- Added `farm_code`/`field_code`/`station_code` natural keys and `source_ref` link columns so the sync is idempotent.
- Added `model_version`, `mae`, `ci_level` and `is_synthetic` flags; `yield_observations.geom` is optional.
- `tmean_c` is a stored column (not generated) because stations may report a true daily mean.
- Phosphorus applied as elemental P in the app is converted to P2O5 (× 2.2914) in `management_events`.

## Querying

Always schema-qualify (`agri.yield_observations`). The application pins `search_path = public`
because the default `"$user", public` would make a login role named `agri` resolve unqualified names
to the `agri` schema.
