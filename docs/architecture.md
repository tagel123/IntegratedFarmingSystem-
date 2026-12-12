# System architecture

## Deployment view

```mermaid
flowchart LR
  subgraph Field["Field layer (simulated in this deployment)"]
    N1[ESP32 soil node<br/>capacitive probe + DHT22]:::sim
    AWS[Weather station]:::sim
    SIM[Sensor simulator<br/>app.ingestion.simulator]:::sim
  end
  subgraph Docker["docker compose (localhost)"]
    MQ[(Mosquitto<br/>MQTT 1883)]
    BE[FastAPI backend<br/>uvicorn :8000]
    DB[(PostgreSQL 16<br/>+ PostGIS 3.4)]
    FE[nginx + React SPA<br/>:8080]
    RT[(runtime volume<br/>models, products, uploads)]
  end
  U[Browser users<br/>5 roles]
  N1 -- JSON telemetry --> MQ
  AWS -- JSON --> MQ
  SIM -- JSON --> MQ
  MQ -- subscribe agri/+/+/telemetry --> BE
  BE <--> DB
  BE <--> RT
  U -- HTTPS/HTTP --> FE
  FE -- /api REST --> BE
  FE -- /ws WebSocket --> BE
  classDef sim fill:#fff3cd,stroke:#b8860b
```

Only the dashed "field layer" is replaced when moving from demonstration to a real
deployment: the same MQTT topic and payload are used by real nodes (`iot/`).

## Backend modules

```mermaid
flowchart TB
  subgraph api["app/api (routers)"]
    R1[locations / farms / plots / soil / analytics]
    R2[sensors / weather]
    R3[irrigation + control]
    R4[imagery / spectral / vegetation-indices / texture]
    R5[yield]
    R6[uploads]
    R7[information-products]
    R8[auth / users]
    R9[ws]
  end
  subgraph core["app/core"]
    C1[config] --- C2[db] --- C3[security RBAC/JWT] --- C4[audit] --- C5[events hub] --- C6[jobs]
  end
  ING[ingestion<br/>validation · service · simulator]
  ENG[engines<br/>et0 · crop · irrigation]
  IRS[services/irrigation_service]
  CTL[control/controller<br/>SIMULATED driver]
  RS[remote_sensing<br/>preprocessing · indices · texture · features]
  IMS[services/imagery_service]
  ML[ml/yield_model]
  UP[uploads/service]
  PR[products<br/>generator · reports]
  R2 --> ING --> C5
  R3 --> IRS --> ENG
  R3 --> CTL --> IRS
  R4 --> IMS --> RS
  R5 --> ML --> IMS
  R6 --> UP --> IMS & ING
  R7 --> PR
  R9 --> C5
```

## Main data flows

1. **Telemetry → decision → dashboard**: MQTT/HTTP payload → `validate_payload`
   (range, missing, future timestamp, status) → hourly observation tables with
   `quality_flag` → WebSocket `sensors` event. Every `RECOMPUTE_INTERVAL_S` (300 s)
   the irrigation engine evaluates all plots (stuck/stale/spike checks on the
   last 24 h, FAO-56 water balance, rain forecast) and writes
   `irrigation_recommendations` and `alerts`.
2. **Automatic control (simulated)**: every 30 s the controller checks farms in
   AUTOMATIC mode; a plot with `IRRIGATION REQUIRED` and healthy infrastructure gets a
   SIMULATED `irrigation_events` row; completion is simulated (time factor 60×) and
   fed back into the simulator's water balance.
3. **Imagery → features → yield**: GeoTIFF → band identification → reprojection to
   UTM 37N → reflectance scaling → masks → indices + GLCM per plot →
   `spectral_reflectance`, `vegetation_indices`, `spatial_texture_features` → merged
   with soil, weather and management features → five models → ensemble prediction
   with interval → `yield_predictions`.
4. **Upload**: file saved with SHA-256 → inspection report and preview → user
   confirms metadata → background job routes to the right processor → provenance
   (`uploaded_dataset_id`) kept on every derived row.
5. **Products**: user selects layer/report/dataset → generator queries PostGIS →
   PNG/PDF/CSV/XLSX/GeoJSON/GeoTIFF with metadata block → registered in
   `agricultural_information_products` → download.

## Coordinate reference systems

- Storage: EPSG:4326 (WGS 84) for all geometries.
- Metric analysis: EPSG:32637 (UTM zone 37N) for areas, buffers, IDW and raster
  processing. Plot `area_ha` is computed by trigger with `ST_Transform(…, 32637)`.

## Security

- JWT bearer tokens (HS256, 12 h default), bcrypt password hashes.
- Role-based permission matrix enforced on every write endpoint (see `api.md`).
- Audit log of logins, uploads, control commands, configuration changes and user changes.
- Upload checks: extension allow-list per data type, magic-byte check, size limit,
  path-traversal safe storage names; downloads restricted to the runtime directory.
- Security headers (nosniff, DENY framing, no-referrer); CORS allow-list.
- Physical actuation requires four independent conditions (global env flag, farm
  flag, installed driver, administrator); none are met in this repository.
