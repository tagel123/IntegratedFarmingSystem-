# API reference

Base URL: `http://localhost:8000` (or `/api` through the dashboard's nginx at
`http://localhost:8080`). Interactive documentation with request/response schemas:
**`/docs`** (Swagger UI) and **`/redoc`**; machine-readable schema at `/openapi.json`.

## Authentication

```bash
TOKEN=$(curl -s -X POST localhost:8000/api/auth/login -H 'Content-Type: application/json' \
  -d '{"username":"agronomist","password":"demo-pass-2026"}' | jq -r .access_token)
curl -s localhost:8000/api/irrigation/recommendations -H "Authorization: Bearer $TOKEN"
```

All endpoints except `/api/health` and `/api/auth/login` require a bearer token.
Errors use standard codes: `401` unauthenticated, `403` role not permitted, `404`
not found, `409` safety rule rejected the action (body `detail.code`, e.g.
`EMERGENCY_LOCK`, `SENSOR_PROTECTION`, `ALREADY_RUNNING`, `INFRASTRUCTURE_FAULT`),
`422` validation error.

## Roles and permissions

| Permission | Administrator | Researcher | Agronomist | Farm manager | General user |
|---|:-:|:-:|:-:|:-:|:-:|
| read (all GET endpoints) | ✓ | ✓ | ✓ | ✓ | ✓ |
| upload (upload, confirm, reject datasets) | ✓ | ✓ | ✓ | ✓ | |
| process (re-run engine, process imagery, forecast) | ✓ | ✓ | ✓ | | |
| train_models | ✓ | ✓ | | | |
| irrigation_command (start/stop, reset emergency lock) | ✓ | | | ✓ | |
| irrigation_configure (thresholds, max duration; mode: admin/manager only) | ✓ | | ✓ | ✓ | |
| emergency_stop | ✓ | ✓ | ✓ | ✓ | |
| generate_products (maps, reports, exports, rasters) | ✓ | ✓ | ✓ | ✓ | |
| manage_users | ✓ | | | | |
| ingest_telemetry (HTTP ingestion) | ✓ | | | | |

The matrix lives in `backend/app/core/security.py` (`PERMISSIONS`).

## WebSockets

`ws://localhost:8000/ws/{channel}?token=<JWT>` — channels and events:

| Channel | Events |
|---|---|
| `sensors` | `reading` (new validated observation) |
| `irrigation` | `recommendations_updated`, `event_started`, `event_stopped`, `event_completed`, `emergency_stop`, `emergency_reset`, `configuration_changed` |
| `analysis` | `progress`, `completed`, `failed` (background jobs: imagery, training, uploads) |
| `dashboard` | `refresh` |

Messages are JSON `{"channel","event","data"}`; send `ping` to receive `pong`.

## MQTT telemetry

Topic `agri/<LOCATION_CODE>/<STATION_CODE>/telemetry`, JSON payload:

```json
{"station_code":"BSH-F1-P1-SN","timestamp":"2026-12-10T08:00:00Z","soil_moisture":31.4,
 "soil_temp":17.2,"temperature":18.2,"relative_humidity":61,"rainfall":0,
 "status":"OK","data_source":"IOT_LIVE"}
```

`soil_moisture` is volumetric water content in %. The same payload (or a list of up
to 5000) can be POSTed to `/api/sensors/ingest`; the response reports `accepted`
and per-reading `errors`.

## Selected examples

```bash
# What-if irrigation calculation (nothing stored)
curl -s -X POST localhost:8000/api/irrigation/calculate -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"field_capacity":0.36,"wilting_point":0.18,"saturation":0.48,"soil_moisture_vwc_pct":24,"das":60,"et0_mm_day":4.0}'

# Start a SIMULATED irrigation (farm manager / admin)
curl -s -X POST localhost:8000/api/irrigation/control/start -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' -d '{"plot_id":3,"duration_min":30}'

# Export plot layer as GeoJSON
curl -s -X POST localhost:8000/api/information-products/exports -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' -d '{"dataset":"plots","format":"GEOJSON","location_id":1}'

# Upload a soil CSV, then confirm it
curl -s -X POST localhost:8000/api/uploads -H "Authorization: Bearer $TOKEN" \
  -F data_type=SOIL -F file=@data/samples/soil_samples_AMB-F2.csv
curl -s -X POST localhost:8000/api/uploads/<dataset_id>/confirm -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' -d '{"data_type":"SOIL"}'
```

## Endpoint index

Generated from the running application's OpenAPI schema (83 paths).

### auth

| Method | Path | Description |
|---|---|---|
| POST | `/api/auth/login` | Login |

### users

| Method | Path | Description |
|---|---|---|
| GET | `/api/users` | List Users |
| POST | `/api/users` | Create User |
| GET | `/api/users/audit-log` | Audit Log |
| GET | `/api/users/me` | Me |
| GET | `/api/users/roles` | Roles |
| PATCH | `/api/users/{user_id}` | Update User |

### locations

| Method | Path | Description |
|---|---|---|
| GET | `/api/locations` | List Locations |
| GET | `/api/locations/geojson` | Locations Geojson |
| GET | `/api/locations/{location_id}` | Get Location |

### farms

| Method | Path | Description |
|---|---|---|
| GET | `/api/farms` | List Farms |
| GET | `/api/farms/geojson` | Farms Geojson |
| GET | `/api/farms/{farm_id}` | Get Farm |

### plots

| Method | Path | Description |
|---|---|---|
| GET | `/api/plots` | List Plots |
| GET | `/api/plots/geojson` | Plots Geojson |
| GET | `/api/plots/{plot_id}` | Plot Detail |

### soil

| Method | Path | Description |
|---|---|---|
| GET | `/api/soil/samples` | Soil Samples |
| GET | `/api/soil/samples/geojson` | Soil Geojson |
| GET | `/api/soil/variability` | Soil Variability |

### analytics

| Method | Path | Description |
|---|---|---|
| GET | `/api/analytics/history` | Analysis History |
| GET | `/api/analytics/history/{analysis_id}` | Analysis Detail |
| GET | `/api/analytics/location-stats` | Location Stats |
| GET | `/api/analytics/overview` | Overview |
| GET | `/api/analytics/spatial-query` | Plots, stations and infrastructure within radius_m of a point (PostGIS ST_DWithin on geography). |

### sensors

| Method | Path | Description |
|---|---|---|
| POST | `/api/sensors/ingest` | HTTP ingestion for gateways (same validation as MQTT). Accepts one payload or a list. |
| GET | `/api/sensors/latest` | Latest |
| GET | `/api/sensors/stations` | Stations |
| GET | `/api/sensors/stations/geojson` | Stations Geojson |
| GET | `/api/sensors/status` | Sensor-status monitoring: counts, stale nodes, recent quality flags, ingestion channel state. |
| GET | `/api/sensors/timeseries` | Soil moisture, humidity, temperature and rainfall series for one soil node. |

### weather

| Method | Path | Description |
|---|---|---|
| GET | `/api/weather/daily` | Daily |
| GET | `/api/weather/hourly` | Hourly |
| GET | `/api/weather/summary` | Summary |

### irrigation

| Method | Path | Description |
|---|---|---|
| POST | `/api/irrigation/calculate` | Stateless calculator (what-if) for the decision engine; nothing is stored. |
| POST | `/api/irrigation/control/emergency-reset` | Emergency Reset |
| POST | `/api/irrigation/control/emergency-stop` | Emergency |
| PUT | `/api/irrigation/control/farms/{farm_id}` | Configure |
| POST | `/api/irrigation/control/start` | Start |
| GET | `/api/irrigation/control/state` | Control State |
| POST | `/api/irrigation/control/stop/{event_id}` | Stop |
| POST | `/api/irrigation/evaluate` | Run Engine |
| GET | `/api/irrigation/events` | Events |
| GET | `/api/irrigation/infrastructure/geojson` | Infrastructure |
| GET | `/api/irrigation/recommendations` | Recommendations |
| GET | `/api/irrigation/recommendations/geojson` | Recommendations Geojson |
| GET | `/api/irrigation/recommendations/{plot_id}/history` | Rec History |
| GET | `/api/irrigation/water-use` | Water Use |

### imagery

| Method | Path | Description |
|---|---|---|
| GET | `/api/imagery` | List Images |
| GET | `/api/imagery/indices/definitions` | Definitions |
| GET | `/api/imagery/{kind}/{image_id}/histograms` | Histograms |
| GET | `/api/imagery/{kind}/{image_id}/overlay` | Overlay Meta |
| GET | `/api/imagery/{kind}/{image_id}/overlay.png` | Overlay Png |
| POST | `/api/imagery/{kind}/{image_id}/process` | Process |

### spectral

| Method | Path | Description |
|---|---|---|
| GET | `/api/spectral/plots` | Plot Spectra |
| GET | `/api/spectral/signatures` | Mean spectral signature (Green 560, Red 665, RedEdge 705, NIR 842 nm) per location and source. |

### vegetation-indices

| Method | Path | Description |
|---|---|---|
| GET | `/api/vegetation-indices` | List Vi |
| GET | `/api/vegetation-indices/geojson` | Vi Geojson |
| GET | `/api/vegetation-indices/summary` | Vi Summary |

### texture

| Method | Path | Description |
|---|---|---|
| GET | `/api/texture` | List Texture |

### yield

| Method | Path | Description |
|---|---|---|
| POST | `/api/yield/forecast` | Forecast |
| GET | `/api/yield/models` | Models |
| GET | `/api/yield/pixel-estimate/{kind}/{image_id}` | Pixel-level yield estimate: distributes the plot forecast over pixels in proportion to relative NDRE. |
| GET | `/api/yield/predictions` | Predictions |
| GET | `/api/yield/predictions/geojson` | Predictions Geojson |
| GET | `/api/yield/production` | Plot -> farm -> location aggregation of forecast production, with variability and uncertainty. |
| POST | `/api/yield/train` | Train |
| GET | `/api/yield/training-data` | Training Data |

### uploads

| Method | Path | Description |
|---|---|---|
| GET | `/api/uploads` | List Uploads |
| POST | `/api/uploads` | Upload |
| GET | `/api/uploads/formats` | Formats |
| GET | `/api/uploads/{dataset_id}` | Get Upload |
| POST | `/api/uploads/{dataset_id}/confirm` | Confirm |
| POST | `/api/uploads/{dataset_id}/reject` | Reject |

### information-products

| Method | Path | Description |
|---|---|---|
| GET | `/api/information-products` | List Products |
| GET | `/api/information-products/alerts/list` | Alerts |
| POST | `/api/information-products/alerts/{alert_id}/acknowledge` | Acknowledge |
| GET | `/api/information-products/catalog` | Catalog |
| POST | `/api/information-products/exports` | Make Export |
| GET | `/api/information-products/map-preview.png` | Map Preview |
| POST | `/api/information-products/maps` | Make Map |
| POST | `/api/information-products/rasters` | Make Raster |
| POST | `/api/information-products/reports` | Make Report |
| GET | `/api/information-products/{product_id}` | Get Product |
| GET | `/api/information-products/{product_id}/download` | Download |

### system

| Method | Path | Description |
|---|---|---|
| GET | `/api/health` | Health |
