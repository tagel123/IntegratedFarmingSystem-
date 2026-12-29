# Integrated Smart Precision Agriculture, Irrigation Monitoring, Wheat Yield Forecasting and Agricultural Information System

A web-based, PostGIS-backed system for three Ethiopian wheat-growing study areas —
**Bishoftu**, **Ambo** and **Asella Agricultural Research Center** — that combines
IoT soil-moisture monitoring, an FAO-56 irrigation decision engine with safe
(simulated) control, multispectral remote sensing (Green, Red, Red-Edge, NIR),
GLCM texture analysis, machine-learning wheat yield forecasting, a data upload
portal and downloadable agricultural information products.

> **SYNTHETIC DEMONSTRATION DATA.** Every coordinate, plot, sensor reading,
> image, soil sample and yield in this repository was **generated** (fixed seeds,
> reproducible) to demonstrate the workflow. Nothing is a field measurement.
> Irrigation commands are **SIMULATED**: no pump or valve is operated, and
> physical actuation is disabled by default. Yield forecasts are labelled
> `SYNTHETIC_DEMONSTRATION` until compared with harvested yields.

![Executive overview](docs/img/overview.png)

## Quick start (Docker)

Requirements: Docker Engine 24+ with Compose v2, ~4 GB free RAM, ~3 GB disk.

```bash
git clone https://github.com/tagel123/IntegratedFarmingSystem-.git
cd IntegratedFarmingSystem-
cp .env.example .env          # optional: change passwords / JWT secret
docker compose up --build
```

First start takes a few minutes: images build, PostGIS loads the schema and the
synthetic dataset (~5 s), then the backend processes the imagery, trains the five
yield models and runs the irrigation engine (~30–60 s). Then open:

| What | URL |
|---|---|
| Dashboard | http://localhost:8080 |
| API docs (Swagger) | http://localhost:8000/docs |
| Health | http://localhost:8000/api/health |
| MQTT broker | localhost:1883 (topic `agri/<LOC>/<STATION>/telemetry`) |

### Demo accounts

| Username | Role | Password |
|---|---|---|
| `admin` | Administrator | `admin-pass-2026` |
| `researcher` | Researcher | `demo-pass-2026` |
| `agronomist` | Agronomist | `demo-pass-2026` |
| `manager` | Farm manager | `demo-pass-2026` |
| `viewer` | General user | `demo-pass-2026` |

Change these (`DEMO_ADMIN_PASSWORD`, `DEMO_PASSWORD`, `JWT_SECRET` in `.env`) or set
`CREATE_DEMO_USERS=false` before exposing the system to anyone else. Ports are bound
to `127.0.0.1` only.

## Deploy to Render

`render.yaml` deploys the dashboard, API and a PostGIS database to Render
(New → Blueprint). See [docs/deploy-render.md](docs/deploy-render.md) for steps, plans and cost.
For Vercel (Container runtime + Neon PostGIS) see [docs/deploy-vercel.md](docs/deploy-vercel.md).

## What is inside

| Area | Highlights |
|---|---|
| Database | PostgreSQL 16 + PostGIS 3.4, 25 required tables + users/uploads/models/alerts/audit, spatial indexes, area/centroid triggers, analysis views ([ER diagram](docs/er-diagram.md)) |
| IoT | MQTT ingestion (paho), HTTP ingestion, validation (range, stale, stuck, spike, missing), timestamp sync, ≤3 h gap interpolation, live WebSocket updates; simulator; ESP32 reference sketch in `iot/` |
| Irrigation | FAO-56 Penman-Monteith ETo, Kc curve, root depth, TAW/RAW, depletion, net/gross requirement, duration, next check; six states NORMAL · MONITOR · IRRIGATION REQUIRED · RAINFALL DELAY · SENSOR WARNING · SYSTEM ERROR. Humidity never substitutes for soil moisture |
| Control (simulated) | Manual/automatic modes, role authorisation, max duration, emergency stop & lock, sensor-failure protection with reasoned override, full audit log |
| Remote sensing | GeoTIFF inspection, band identification, reprojection, reflectance scaling, cloud/shadow/soil masks, 12 vegetation indices, GLCM texture, plot statistics, index overlays and GeoTIFF export |
| Yield | MLR, Random Forest, XGBoost, LightGBM, SVR; farm-grouped hold-out + GroupKFold CV + temporal check; R², RMSE, MAE, MAPE; permutation importance; ensemble with 90 % prediction intervals; plot/farm/location production |
| Uploads | CSV, Excel, GeoJSON, Shapefile (zip), GeoPackage, GeoTIFF; size/type/magic checks, quality report, preview, confirmation, background processing, provenance |
| Products | Maps (PNG), reports (PDF), data (CSV/Excel/GeoJSON), rasters (GeoTIFF) — each with location, date, data source, methodology and limitations |
| Dashboard | React + Leaflet + Plotly + Chart.js + Tailwind, location selector, live WebSockets, role-aware controls |

## Documentation

- [Requirements & use cases](docs/requirements.md)
- [Research schema (ref · farm · rs · agri · model)](docs/research-schema.md)
- [Architecture](docs/architecture.md) · [ER diagram](docs/er-diagram.md)
- [Scientific methods](docs/scientific-methods.md) (equations, indices, GLCM, ML)
- [API reference & permissions](docs/api.md)
- [Installation (Docker & manual)](docs/installation.md) · [Deploy to Render](docs/deploy-render.md) · [Deploy to Vercel](docs/deploy-vercel.md)
- [User manual](docs/user-manual.md) · [Demonstration guide](docs/demo-guide.md)
- [Testing report](docs/testing-report.md)

## Repository layout

```
backend/            FastAPI app (engines, ingestion, remote_sensing, ml, control, products, uploads, api)
  scripts/          synthetic data generator, seed SQL builder, test DB helper
  tests/            pytest suite (unit + integration)
frontend/           React dashboard (Vite), nginx config for Docker
database/init/      schema + views (run automatically by PostGIS container)
database/seed/      synthetic seed loader
data/synthetic/     generated demonstration dataset (CSV, GeoJSON, GeoTIFF)
data/samples/       small files for trying the upload portal
iot/                ESP32 reference sensor node
mosquitto/          broker config
docs/               documentation
```

## Regenerating the synthetic data

```bash
cd backend
python scripts/generate_synthetic_data.py   # ~75 s, deterministic (MASTER_SEED 20261212)
python scripts/build_seed_sql.py            # rewrites database/seed/03_seed_synthetic.sql
```

## Licence and data

Code: add a licence of your choice before publishing. Data: synthetic, free to reuse
for teaching and testing; must not be presented as observations.
