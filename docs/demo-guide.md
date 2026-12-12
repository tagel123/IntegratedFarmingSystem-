# Demonstration guide (about 20 minutes)

Start the stack (`docker compose up --build`), wait until `/api/health` reports
`"bootstrap": "done"`, then open http://localhost:8080. Say early and often: **all data
are synthetic and every irrigation command is simulated.**

| # | Step | What to show | Talking point |
|---|---|---|---|
| 1 | Sign in as `viewer` | Overview KPIs, banner | 72 ha, 72 plots, 75 stations across three locations; read-only role |
| 2 | Switch location to **Asella** | KPIs and charts update | All pages share the location context |
| 3 | Sign out, sign in as `agronomist` → **Irrigation** | Status chips | Six states; counts come from the FAO-56 engine run every 5 min |
| 4 | Click an **IRRIGATION REQUIRED** plot | Cards + rationale | Dr ≥ RAW → net/gross mm, volume, duration capped at 240 min, next check |
| 5 | Click **BSH-F3-P2** | SENSOR WARNING, flat trend line | Stuck sensor detected; engine withholds a decision, humidity not used as a substitute |
| 6 | Click **AMB-F1-P5** | SENSOR WARNING (stale) | Offline node; alert raised |
| 7 | Click an Ambo **RAINFALL DELAY** plot | Rationale | 24 mm forecast for Dec 11 postpones irrigation |
| 8 | Click an **ASL-F2** plot | SYSTEM ERROR | Valve fault blocks irrigation |
| 9 | Sign in as `manager`, select an IRRIGATION REQUIRED plot, **Start simulated irrigation** | Event appears as RUNNING (SIMULATED), finishes after ~4 min (60× time factor) | Every command checked and audited |
| 10 | Try starting irrigation on BSH-F3-P2 | Refused: sensor-failure protection | Override needs a written reason |
| 11 | **Emergency stop (farm)**, then try to start | Refused: emergency lock | **Reset lock** re-enables |
| 12 | **Geospatial dashboard**, choose Bishoftu | Plots coloured by status; infrastructure lines | PostGIS geometries, EPSG:4326 storage, UTM 37N areas |
| 13 | Imagery overlay → UAV image, NDVI, then NDRE, then texture *contrast* | Overlays on the farm | Masks for cloud/shadow/soil; GLCM texture |
| 14 | Click a plot | Plot panel | Soil, sensor, recommendation, indices, forecast in one place |
| 15 | **Remote sensing** | Histograms, spectral signatures, Asella cloud mask | One Asella plot excluded by cloud mask |
| 16 | **Wheat yield** | Forecast bars with intervals, model table | Farm-grouped test set (no leakage); MLR best here; ensemble of top 3; labelled SYNTHETIC_DEMONSTRATION |
| 17 | Sign in as `researcher` → **Data management** | Upload `data/samples/yield_ASL-F1_2025.csv` | Quality report, preview, confirmation, provenance; authorise for training |
| 18 | **Retrain & forecast** | Job progress via WebSocket | Models retrained on the enlarged dataset |
| 19 | **Information products** | Generate irrigation map (PNG), yield report (PDF), plots GeoJSON, NDVI GeoTIFF | Each product carries metadata and limitations |
| 20 | Sign in as `admin` → **Users & audit** | Audit log | Logins, commands and uploads are traceable |

Optional: publish a reading from a terminal and watch the dashboard update live

```bash
docker compose exec mosquitto mosquitto_pub -t agri/BSH/BSH-F1-P1-SN/telemetry -m \
 "{\"station_code\":\"BSH-F1-P1-SN\",\"timestamp\":\"$(date -u +%Y-%m-%dT%H:%M:%SZ)\",\"soil_moisture\":29.5,\"data_source\":\"SIMULATED\"}"
```

## Expected values (fresh database)

Exact counts drift as the simulator adds readings, but a fresh start shows roughly:
NORMAL ≈ 34, MONITOR ≈ 13, IRRIGATION REQUIRED ≈ 9, RAINFALL DELAY ≈ 12,
SENSOR WARNING 3, SYSTEM ERROR 1 (evaluated at the last synthetic observation,
2026-12-10 18:30 local). Forecast 2026/27 mean ≈ 4.2 t/ha, total ≈ 300 t.
When the simulator runs, it continues the series up to the current time, so states change.
