# Sample upload files (SYNTHETIC)

Small files for trying the **Data management → Upload** portal. All values are
synthetic and exist only to demonstrate validation and processing.

| File | Data type to choose | What happens |
|---|---|---|
| `soil_samples_AMB-F2.csv` | SOIL | Matched to plots by `plot_code`/coordinates, stored in `soil_properties`, IDW raster produced |
| `spectral_handheld_BSH-F1.csv` | SPECTRAL | Vegetation indices computed from Green/Red/RedEdge/NIR reflectance |
| `yield_ASL-F1_2025.csv` | YIELD | Stored as yield observations; can be authorised for model training |
| `weather_daily_AMB_Nov2026.csv` | WEATHER | Daily weather stored; FAO-56 ETo computed where missing |
| `sensor_readings_BSH-F1-P1.csv` | SENSOR | Readings go through the same validation as live MQTT telemetry |
| `plots_BSH-F2.geojson` | FIELD_SURVEY | Geometry checked (CRS, validity) and previewed |

GeoTIFF imagery samples are in `data/synthetic/imagery/` (choose IMAGERY_UAV or IMAGERY_SATELLITE).
Column names are matched case-insensitively with common aliases (e.g. `om`, `soil_ph`, `vwc`, `rh`).
