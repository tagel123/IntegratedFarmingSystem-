# Testing report

Date: 2026-12-12 · Commit: branch `claude/project-thread-0wc85r` · Environment: Linux,
Python 3.13.18, Node 22, PostgreSQL 16 + PostGIS 3.4 (Docker image `postgis/postgis:16-3.4`).

## 1. Summary

| Suite | Tests | Result |
|---|---|---|
| Backend unit tests (ET0, irrigation engine, validation, indices, GLCM) | 33 | **33 passed** |
| Backend integration tests (API, RBAC, simulated control, uploads, models, products) against a freshly seeded PostGIS | 17 | **17 passed** |
| Frontend unit tests (vitest) | 3 | **3 passed** |
| Frontend production build (`vite build`) | – | **success** |
| Database initialisation through the compose mounts (fresh container) | – | **success**, 0 errors, seeded in ~6 s |
| Dashboard smoke test (Playwright, 8 pages as administrator) | – | **no page or console errors** (map tiles blocked by the test sandbox's network only) |

Full backend run from an empty database (includes bootstrap: imagery processing, model
training, engine run): **50 passed in 39.6 s**.

Docker images: the Render image (`deploy/render/Dockerfile`) was built in the sandbox
with every step except `apt-get` (Debian mirrors are blocked there); the two system
libraries it installs were supplied from the host, and the resulting image booted, trained
models, served the dashboard and generated PDF/PNG/GeoTIFF/XLSX products at ~305 MB RAM.
That check found that rasterio needs `libexpat1`, now added to both Dockerfiles. A full
`docker compose up --build` has not been run end to end in the sandbox; please run it
once on your machine.

## 2. Defects found by testing and fixed

| # | Defect | Fix |
|---|---|---|
| 1 | Gap filling partially interpolated long gaps (pandas `limit` fills the first N points of any gap) — contradicted the "never fabricate" rule | Only runs of ≤ 3 missing hours are interpolated; longer gaps stay MISSING |
| 2 | Median imputation was fitted on the whole dataset before the farm split (potential leakage) | Imputer moved inside each model pipeline; metrics unchanged because the training data have no gaps |
| 3 | Soil and spectral uploads failed: untyped NULL geometry parameter in SQL | `ST_GeomFromText(CAST(:g AS text), 4326)` |
| 4 | Weather uploads required a location even when the file names the station | Location inferred from `station_code` |
| 5 | Irrigation control panel did not show farm mode/pump/max duration | `farm_id` added to the recommendations API |
| 7 | Docker images lacked `libexpat1` (rasterio import failed) | Added to both Dockerfiles |
| 6 | Sensor chart time axis showed times without dates (21-hour steps looked reversed) | Date-aware tick format |

## 3. Unit tests

Key reference checks (FAO-56 worked examples):

| Check | Expected (FAO-56) | Result |
|---|---|---|
| Example 2: P at 1800 m, γ | 81.8 kPa, 0.054 kPa/°C | pass |
| Example 3: es (Tmax 24.5, Tmin 15) | 2.39 kPa | pass |
| Example 8: Ra at 20° S, 3 Sep | 32.2 MJ m⁻² d⁻¹ | pass |
| Example 14: u₂ from 3.2 m/s at 10 m | 2.4 m/s | pass |
| Example 18: Brussels ETo | 3.9 mm/day (Ra 41.09) | pass |

Irrigation engine: TAW/RAW/threshold formulas; NORMAL/MONITOR/IRRIGATION REQUIRED from
soil moisture; net → gross → volume → capped duration; RAINFALL DELAY; stuck sensor →
SENSOR WARNING with no depletion and no irrigation; **no soil moisture + very dry air →
SENSOR WARNING (humidity not substituted)**; stale and out-of-range detection; spike
tolerated after irrigation; SYSTEM ERROR priority for pump fault and communication loss;
monitoring interval bounds; invalid soil parameters rejected; Kc curve, root depth and
p adjustment.

Remote sensing: index formulas, NaN on zero denominator, all 12 indices finite on valid
input, GLCM ordering (noise has higher contrast/entropy, lower homogeneity than a flat
field), mask with too few pixels returns empty features.

## 4. Integration tests

Health and authentication; three locations present; 72 plots; recommendations use only
the six states, stuck (BSH-F3-P2) and offline (AMB-F1-P5) sensors give SENSOR WARNING
with zero irrigation; RBAC (viewer cannot command, upload, list users; manager cannot
train); simulated control end-to-end (validation limit, SIMULATED notice, already-running
refusal, stop, sensor-failure protection, override reason requirement, emergency stop
permission and lock, reset, audit entry); what-if calculator; all five models plus
ensemble registered with farm-grouped split; production labelled synthetic; HTTP
ingestion accepts valid and rejects invalid readings; uploads reject wrong type/forged
GeoTIFF; soil, spectral, yield, weather, sensor and GeoJSON sample uploads process to
PROCESSED; retraining job completes; CSV export downloadable and labelled synthetic.

## 5. Model evaluation (synthetic data, farm-grouped hold-out)

378 training / 126 test plot-seasons; test farms AMB-F1, BSH-F2, BSH-F3 (never seen in
training); GroupKFold(5) CV on training farms; temporal check trains on seasons before
2025/26 and tests on 2025/26.

| Model | Test R² | RMSE (t/ha) | MAE | MAPE % | Temporal R² |
|---|---|---|---|---|---|
| MLR | 0.470 | 0.292 | 0.228 | 5.4 | 0.702 |
| Random Forest | 0.049 | 0.392 | 0.314 | 7.4 | 0.714 |
| XGBoost | 0.139 | 0.373 | 0.294 | 7.0 | 0.690 |
| LightGBM | 0.113 | 0.378 | 0.297 | 7.0 | 0.679 |
| SVR | 0.243 | 0.349 | 0.273 | 6.5 | 0.640 |
| Ensemble (MLR + LightGBM + XGBoost) | 0.307 | 0.334 | 0.262 | 6.2 | – |

Interpretation: on unseen *farms* the tree models generalise worse than on unseen
*seasons* of known farms, which is exactly what the grouped split is designed to reveal.
With only 12 farms the test set has three farms, so these figures are noisy. They describe
the synthetic generator, not real-world skill.

## 6. Performance (local, warm cache)

| Endpoint | Median response |
|---|---|
| `/api/analytics/overview` | 46 ms |
| `/api/plots/geojson` | 19 ms |
| `/api/irrigation/recommendations` | 18 ms |
| `/api/sensors/timeseries` (7 days) | 14 ms |
| `/api/yield/predictions` | 8 ms |

Bootstrap on first start: imagery processing (15 rasters) + training (5 models with CV and
permutation importance) + engine run ≈ 30 s.

## 7. How to reproduce

```bash
cd backend && scripts/test_db.sh && python -m pytest -v
cd ../frontend && npx vitest run && npm run build
```

## Appendix: backend test list

| Test | Result |
|---|---|
| `test_api_integration.py::test_health_and_auth` | passed |
| `test_api_integration.py::test_locations_and_spatial` | passed |
| `test_api_integration.py::test_recommendations_cover_statuses_and_faults` | passed |
| `test_api_integration.py::test_rbac_viewer_cannot_command_or_upload` | passed |
| `test_api_integration.py::test_simulated_control_and_safety` | passed |
| `test_api_integration.py::test_what_if_calculator` | passed |
| `test_api_integration.py::test_yield_models_no_farm_leakage` | passed |
| `test_api_integration.py::test_ingest_validation` | passed |
| `test_api_integration.py::test_upload_rejects_bad_file` | passed |
| `test_api_integration.py::test_upload_soil_end_to_end` | passed |
| `test_api_integration.py::test_products` | passed |
| `test_api_integration.py::test_upload_samples[spectral_handheld_BSH-F1.csv-SPECTRAL]` | passed |
| `test_api_integration.py::test_upload_samples[yield_ASL-F1_2025.csv-YIELD]` | passed |
| `test_api_integration.py::test_upload_samples[weather_daily_AMB_Nov2026.csv-WEATHER]` | passed |
| `test_api_integration.py::test_upload_samples[sensor_readings_BSH-F1-P1.csv-SENSOR]` | passed |
| `test_api_integration.py::test_upload_samples[plots_BSH-F2.geojson-FIELD_SURVEY]` | passed |
| `test_api_integration.py::test_retrain_models` | passed |
| `test_et0.py::test_atmospheric_pressure_example2` | passed |
| `test_et0.py::test_saturation_vapour_pressure_example3` | passed |
| `test_et0.py::test_extraterrestrial_radiation_example8` | passed |
| `test_et0.py::test_penman_monteith_example18_brussels` | passed |
| `test_et0.py::test_wind_speed_adjustment` | passed |
| `test_et0.py::test_effective_rainfall_rule` | passed |
| `test_et0.py::test_tmax_below_tmin_rejected` | passed |
| `test_irrigation_engine.py::test_formulas_taw_raw_threshold` | passed |
| `test_irrigation_engine.py::test_status_from_soil_moisture[34.0-NORMAL]` | passed |
| `test_irrigation_engine.py::test_status_from_soil_moisture[27.0-MONITOR]` | passed |
| `test_irrigation_engine.py::test_status_from_soil_moisture[24.0-IRRIGATION` | passed |
| `test_irrigation_engine.py::test_irrigation_amounts` | passed |
| `test_irrigation_engine.py::test_rainfall_delay` | passed |
| `test_irrigation_engine.py::test_stuck_sensor_gives_warning_without_depletion` | passed |
| `test_irrigation_engine.py::test_humidity_is_not_used_as_soil_moisture` | passed |
| `test_irrigation_engine.py::test_stale_and_out_of_range` | passed |
| `test_irrigation_engine.py::test_spike_allowed_after_irrigation` | passed |
| `test_irrigation_engine.py::test_system_error_has_priority` | passed |
| `test_irrigation_engine.py::test_next_monitoring_bounds` | passed |
| `test_irrigation_engine.py::test_invalid_soil_parameters` | passed |
| `test_irrigation_engine.py::test_crop_curve` | passed |
| `test_remote_sensing.py::test_ndvi_and_friends` | passed |
| `test_remote_sensing.py::test_zero_denominator_is_nan_not_inf` | passed |
| `test_remote_sensing.py::test_compute_all_covers_definitions` | passed |
| `test_remote_sensing.py::test_glcm_uniform_vs_random` | passed |
| `test_remote_sensing.py::test_glcm_respects_mask` | passed |
| `test_validation.py::test_valid_payload` | passed |
| `test_validation.py::test_out_of_range_and_missing_flags` | passed |
| `test_validation.py::test_rejects_future_and_empty` | passed |
| `test_validation.py::test_status_marks_suspect` | passed |
| `test_validation.py::test_epoch_timestamp` | passed |
| `test_validation.py::test_stuck_and_spike_detection` | passed |
| `test_validation.py::test_fill_short_gaps_only` | passed |
