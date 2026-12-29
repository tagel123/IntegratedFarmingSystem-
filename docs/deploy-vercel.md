# Deploying on Vercel

The whole system (dashboard + API + simulator) runs on Vercel's **Container runtime** (beta,
available on all plans) from the same image used on Render. The database is an external
PostgreSQL with PostGIS: **Neon**, added from the Vercel Marketplace, is the simplest choice.

All data is SYNTHETIC; `HARDWARE_ACTUATION_ENABLED` stays `false` (irrigation is simulated).

## Why the container runtime, not Python functions

A Python serverless function is not suitable for this API:
- rasterio/GDAL, xgboost, lightgbm and scikit-learn exceed a normal function bundle;
- the API runs background tasks (sensor simulator, irrigation engine, 5-min research-schema sync)
  and trains models at start-up, which needs a long-lived process;
- first boot loads the schema and seed with `psql`, which is in the image.

`Dockerfile.vercel` (identical to `./Dockerfile`) makes Vercel pick the Container preset.

## Steps (one-time)

1. **Keep one project.** Two Vercel projects build this branch (`integrated-farming-system` and
   `integratedfarmingsystem`). Keep `integrated-farming-system` and delete the other
   (Settings → Advanced → Delete Project), so each push deploys once.
2. **Framework preset.** Project → Settings → Build and Deployment → Framework Preset =
   **Container** (Root Directory empty). Save.
3. **Database.** Project → Storage → Create/Connect Database → **Neon** (free tier is enough;
   pick region Frankfurt `eu-central-1` if offered). Connecting it adds `DATABASE_URL` and
   `DATABASE_URL_UNPOOLED`; the app uses the unpooled one automatically.
   Any other PostGIS-capable Postgres works too: set `DATABASE_URL` yourself.
4. **Environment variables** (Settings → Environment Variables, Production + Preview):

   | Name | Value |
   |---|---|
   | `JWT_SECRET` | a long random string |
   | `DEMO_ADMIN_PASSWORD` | your admin password |
   | `DEMO_PASSWORD` | password for the researcher/agronomist/manager/viewer demo users |
   | `SIMULATOR_MODE` | `inprocess` |
   | `MAX_UPLOAD_MB` | `4` |

5. **Redeploy** (Deployments → ⋯ → Redeploy). On the first start the container creates the
   schema (incl. PostGIS and the 14-table research schema), loads the SYNTHETIC data and trains the
   models; the site answers after about 1 minute. Check `https://<project>.vercel.app/api/health`.
   Sign in as `admin` with `DEMO_ADMIN_PASSWORD`.

## Differences from Render / Docker Compose

- **Live updates:** Vercel may not pass WebSockets to the container. The dashboard then falls back
  to auto-refresh every 20 s (shown in the sidebar) and polls analysis job progress.
- **Uploads:** request bodies are limited to 4.5 MB, so large GeoTIFF uploads must be done locally or
  on Render. Hence `MAX_UPLOAD_MB=4`.
- **Scale to zero:** after ~5 idle minutes the container stops. The next visit starts it again
  (about 30–60 s); the simulator resumes and models are retrained, because the container disk is
  not persistent. All data lives in the database, so nothing is lost.
- **Requests** are limited to 300 s; model training takes about 20 s.
- **No MQTT broker** on Vercel; sensors are simulated in-process.

Render (`render.yaml`, `deploy/render/`) keeps working unchanged; `render.yaml` sets `PORT=10000`.
