# Deploying to Render

The repository contains a Render **Blueprint** (`render.yaml`) that creates:

| Resource | What it runs | Plan in the Blueprint | Price (Render list price, Dec 2026) |
|---|---|---|---|
| Web service `agri-system` (Docker, `deploy/render/Dockerfile`) | React dashboard + FastAPI API + WebSockets + in-process sensor simulator, on one URL | `0.5c-512mb` (0.5 CPU, 512 MB) | $7 / month |
| PostgreSQL `agri-db` (v16, PostGIS enabled automatically) | Database | `0.1c-256mb` | $6 / month (+ $0.30/GB storage) |

Measured memory: ~350 MB peak during the first-boot model training, ~300 MB steady,
so the 512 MB plan is enough. Both resources are in the **Frankfurt** region (closest
Render region to Ethiopia).

**Free alternative:** change both `plan:` values to `free` (or pick Free in the Render
form). Free web services sleep after 15 minutes without traffic and take about a minute
to wake; free databases are **deleted 30 days after creation** (plus a 14-day grace
period) unless upgraded. Fine for a short demo, not for anything you want to keep.

## Steps

1. Sign in at https://dashboard.render.com and connect your GitHub account if asked
   (grant access to `tagel123/IntegratedFarmingSystem-`).
2. Click **New → Blueprint**, choose the repository. Render reads `render.yaml`
   (branch `claude/project-thread-0wc85r`).
3. Render asks for the values marked `sync: false`:
   - `DEMO_ADMIN_PASSWORD` — password for the `admin` account
   - `DEMO_PASSWORD` — password for `researcher`, `agronomist`, `manager`, `viewer`

   Use strong passwords (at least 10 characters): the site is public on the internet.
   `JWT_SECRET` is generated automatically.
4. Review the plans and monthly cost Render shows, then click **Apply**.
5. The first build takes ~5–10 minutes. On first start the container creates the schema,
   loads the synthetic dataset, processes the imagery and trains the models (~1–3 minutes
   on 0.5 CPU). Watch the service **Logs** for `bootstrap complete`.
6. Open the service URL (`https://agri-system-xxxx.onrender.com`). API documentation is at
   `/docs`; health at `/api/health`.

Every push to the branch redeploys automatically (`autoDeployTrigger: commit`).

## What differs from the Docker Compose setup

- **No MQTT broker.** Render web services only accept HTTP(S), so the sensor simulator
  runs inside the API process (`SIMULATOR_MODE=inprocess`). Real gateways can still post
  readings to `POST /api/sensors/ingest` (administrator token). For real MQTT nodes, use a
  hosted broker and set `MQTT_HOST`/`MQTT_PORT`.
- **Ephemeral files.** Generated products, uploaded files and trained model files live on
  the container's disk and are lost on each redeploy or restart. The models retrain
  automatically on start; download products right after generating them. For permanent
  files, add a Render persistent disk (paid) mounted at `/app/runtime`.
- **Upload limit** is 50 MB (`MAX_UPLOAD_MB`).

## Resetting the demo data

In the Render dashboard open the database → **Info → PSQL command**, then:

```sql
DROP SCHEMA public CASCADE; CREATE SCHEMA public;
```

and restart the web service; it re-creates the schema and reloads the synthetic data.
Set `LOAD_SYNTHETIC_DATA=false` on the web service before that restart to start with an
empty database for real data.

## Troubleshooting

| Symptom | Fix |
|---|---|
| Deploy fails on health check | Check logs; the database must be in the same region as the service |
| `extension "postgis" is not available` | Ensure `postgresMajorVersion` is 13 or later (the Blueprint uses 16) |
| Out-of-memory restarts | Move the web service to `1c-2g` ($25/month) |
| Login fails | The passwords are applied only when the accounts are first created. To change one later, sign in as admin, open `/docs`, authorise, and call `PATCH /api/users/{id}` with `{"password": "..."}` (min. 10 characters) |
