# Installation guide

## Option A — Docker Compose (recommended)

Requirements: Docker Engine 24+ with the Compose v2 plugin (Docker Desktop on
Windows/macOS), 4 GB RAM, 3 GB disk, internet access for the first build.

```bash
git clone https://github.com/tagel123/IntegratedFarmingSystem-.git
cd IntegratedFarmingSystem-
cp .env.example .env        # edit passwords and JWT_SECRET
docker compose up --build -d
docker compose logs -f backend   # wait for "bootstrap" to finish
```

Services:

| Service | Purpose | Port (localhost only) |
|---|---|---|
| `db` | PostgreSQL 16 + PostGIS 3.4; on first start runs `database/init/*.sql` and loads the synthetic seed from `data/synthetic` | 5432 |
| `mosquitto` | MQTT broker | 1883 |
| `backend` | FastAPI (REST, WebSockets, MQTT subscriber, periodic engine/control tasks) | 8000 |
| `simulator` | Publishes SIMULATED sensor readings to MQTT every 60 s | – |
| `frontend` | nginx serving the React build, proxying `/api` and `/ws` | 8080 |

Useful commands:

```bash
docker compose ps                      # status / health
docker compose stop simulator          # pause the simulated sensor stream
docker compose down                    # stop (data kept in volumes)
docker compose down -v                 # stop and DELETE database + generated products
docker compose exec db psql -U agri    # SQL shell
```

The database is seeded only when its volume is empty. To reload the synthetic data,
run `docker compose down -v` and start again.

## Option B — Manual (development)

Requirements: Python 3.12+ (tested on 3.13), Node.js 20+ (tested on 22), PostgreSQL 16
with PostGIS 3.4 (or Docker for the database only), GDAL is bundled in the `rasterio`
wheel.

```bash
# 1. Database (Docker, initialised exactly like compose, on port 5433)
backend/scripts/test_db.sh
#    or a local PostGIS:  createdb agri && psql -d agri -f database/init/01_schema.sql \
#      -f database/init/02_views.sql && psql -d agri -v datadir=$PWD/data/synthetic \
#      -f database/seed/03_seed_synthetic.sql

# 2. Backend
cd backend
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
export DATABASE_URL=postgresql+psycopg://agri:agri@localhost:5433/agri
export SIMULATOR_MODE=inprocess        # simulator inside the API process (no MQTT needed)
uvicorn app.main:app --reload --port 8000

# 3. Frontend (new terminal)
cd frontend
npm install
npm run dev                            # http://localhost:5173, proxies /api and /ws to :8000
```

## Configuration (environment variables)

| Variable | Default | Meaning |
|---|---|---|
| `DATABASE_URL` | `postgresql+psycopg://agri:agri@localhost:5432/agri` | SQLAlchemy URL |
| `DATA_DIR` | `<repo>/data` | Location of `synthetic/` imagery referenced by the seed |
| `RUNTIME_DIR` | `backend/runtime` | Models, uploads, generated products, overlay cache |
| `JWT_SECRET` | development value | **Change in any shared deployment** (≥ 32 characters) |
| `JWT_EXPIRY_MINUTES` | 720 | Token lifetime |
| `CREATE_DEMO_USERS` | true | Create the five demo accounts on start |
| `DEMO_PASSWORD` / `DEMO_ADMIN_PASSWORD` | `demo-pass-2026` / `admin-pass-2026` | Demo account passwords |
| `BOOTSTRAP_ON_START` | true | Process imagery, train models and run the engine if not done yet |
| `MQTT_HOST`, `MQTT_PORT`, `MQTT_TOPIC` | empty, 1883, `agri/+/+/telemetry` | MQTT subscription (disabled when host empty) |
| `SIMULATOR_MODE` | off | `inprocess` runs the simulator inside the API |
| `SIMULATOR_INTERVAL_S` | 60 | Simulator period |
| `RECOMPUTE_INTERVAL_S` | 300 | Irrigation engine period |
| `MAX_UPLOAD_MB` | 200 | Upload size limit |
| `CORS_ORIGINS` | localhost dev origins | Comma-separated |
| `HARDWARE_ACTUATION_ENABLED` | false | Global switch; physical control also needs a driver, a farm flag and an administrator — no driver ships with this project |

## Running the tests

```bash
cd backend
scripts/test_db.sh                     # throw-away seeded PostGIS on :5433
python -m pytest                       # unit + integration (integration tests are skipped if no DB)
cd ../frontend && npx vitest run && npm run build
```

## Production notes (before going beyond a laptop)

- Put the stack behind a TLS reverse proxy; keep 5432/1883/8000 private.
- Enable Mosquitto authentication (`password_file`) and TLS; give each node its own credentials.
- Set strong `JWT_SECRET`, change or disable demo accounts.
- Schedule `pg_dump` backups of the `pgdata` volume and archive the `runtime` volume.
- Replace synthetic data: `docker compose down -v`, remove the seed mount from
  `docker-compose.yml`, then load real locations/farms/plots through the upload portal or SQL.
- Cloud hosting on Render: see [deploy-render.md](deploy-render.md).
