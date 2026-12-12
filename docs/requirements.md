# Requirements specification

## 1. Scope

Integrated system for wheat-growing research areas at Bishoftu, Ambo and Asella
Agricultural Research Center that (a) monitors soil moisture and weather through IoT,
(b) recommends and safely controls irrigation, (c) analyses multispectral imagery,
(d) forecasts wheat yield, and (e) publishes agricultural information products.
This release runs on synthetic demonstration data with simulated actuation.

## 2. Stakeholders and roles

| Role | Goals |
|---|---|
| Administrator | Operate the system, manage users, oversee control safety |
| Researcher | Upload datasets, analyse imagery, train and evaluate yield models |
| Agronomist | Interpret soil/crop condition, tune irrigation thresholds, advise farms |
| Farm manager | Act on recommendations, run irrigation, receive alerts |
| General user | View maps, dashboards and published products |

## 3. Functional requirements

| ID | Requirement | Implementation |
|---|---|---|
| FR-01 | Store locations, farms, plots with geometry; compute areas in a metric CRS | `locations`, `farms`, `agricultural_plots`, area trigger (EPSG:32637) |
| FR-02 | Store soil properties per sample and depth | `soil_properties` |
| FR-03 | Ingest IoT telemetry via MQTT and HTTP | `ingestion/service.py`, `/api/sensors/ingest` |
| FR-04 | Validate telemetry (range, missing, stale, stuck, spike), sync timestamps, fill short gaps only | `ingestion/validation.py`, engine sensor checks |
| FR-05 | Compute ETo (FAO-56 PM), ETc, TAW, RAW, depletion, irrigation need, duration, next check | `engines/` |
| FR-06 | Classify plots into six irrigation states with rationale | `engines/irrigation.py` |
| FR-07 | Never use air humidity in place of soil moisture | SENSOR WARNING path, unit test |
| FR-08 | Manual and automatic irrigation control with authorisation, max duration, emergency stop, sensor-failure protection, logging, override | `control/controller.py`, audit log |
| FR-09 | Physical actuation disabled unless explicitly enabled and integrated | four-condition check, no driver shipped |
| FR-10 | Import multispectral imagery (G, R, RE, NIR), pre-process and mask | `remote_sensing/preprocessing.py` |
| FR-11 | Compute vegetation indices and GLCM texture per plot; overlays and GeoTIFF export | `indices.py`, `texture.py`, `imagery_service.py` |
| FR-12 | Train MLR, RF, XGBoost, LightGBM, SVR; report R², RMSE, MAE, MAPE; group split without leakage | `ml/yield_model.py` |
| FR-13 | Feature importance, uncertainty, plot/farm/location production | permutation importance, ensemble PI, `/api/yield/production` |
| FR-14 | Upload portal for CSV, Excel, GeoJSON, Shapefile, GeoPackage, GeoTIFF with validation, preview, confirmation and provenance | `uploads/` |
| FR-15 | Generate maps, reports, exports, rasters with metadata (location, date, source, methodology, limitations) | `products/` |
| FR-16 | Web dashboard with map, charts, live updates and location selector | `frontend/` |
| FR-17 | REST API grouped by domain with OpenAPI documentation | `/docs` |
| FR-18 | Role-based access control for five roles | `core/security.py` |
| FR-19 | Alerts for irrigation need, sensor faults and system errors | `alerts` table, overview page |
| FR-20 | Label all synthetic and simulated data clearly | `data_source`, `is_synthetic`, banners, product metadata |

## 4. Non-functional requirements

| ID | Category | Requirement | How addressed |
|---|---|---|---|
| NFR-01 | Reproducibility | Same synthetic data on every run | Fixed master seed, CRC32 per-entity seeds |
| NFR-02 | Performance | Overview and map pages load in < 2 s for 72 plots / 100 k readings | Indexed hourly tables, views; measured 5–50 ms per call for the main endpoints (local, warm) |
| NFR-03 | Timeliness | New readings visible within seconds; engine every 5 min | WebSocket push, periodic task |
| NFR-04 | Security | Authenticated API, hashed passwords, least privilege, audit | JWT, bcrypt, permission matrix, audit log |
| NFR-05 | Safety | Fail safe on bad data or faults | Decision order puts SYSTEM ERROR and SENSOR WARNING first; no irrigation without valid soil moisture |
| NFR-06 | Portability | One-command local deployment | Docker Compose |
| NFR-07 | Maintainability | Modular code, tests | Separate engines/services/routers; pytest + vitest |
| NFR-08 | Interoperability | Standard formats and CRS | GeoJSON, GeoTIFF, CSV/XLSX, EPSG codes, MQTT JSON |
| NFR-09 | Transparency | Explainable recommendations and models | Rationale text, stored calculation trail, feature importance, methodology in products |
| NFR-10 | Usability | Works on laptop screens; clear status colours | Tailwind responsive layout, consistent status palette |

## 5. Use cases

**UC-1 Monitor soil water.** Farm manager opens Irrigation, filters IRRIGATION REQUIRED,
reads the recommendation and next check time. *Alt:* sensor fault → SENSOR WARNING with
instructions.

**UC-2 Irrigate a plot (simulated).** Farm manager starts irrigation; system checks lock,
running events, infrastructure and sensor validity; creates a SIMULATED event; logs it;
completes it; the water balance reflects the applied depth. *Alt:* emergency lock →
refused; invalid sensor → refused unless override with reason.

**UC-3 Emergency stop.** Any operational role presses Emergency stop; running events are
aborted and the farm is locked until a manager/admin resets it.

**UC-4 Analyse imagery.** Researcher uploads a GeoTIFF, confirms platform and date; the
pipeline masks, computes indices and texture per plot; results appear on the map and in
Remote sensing.

**UC-5 Forecast yield.** Researcher retrains models; the system reports test metrics and
importance, produces plot forecasts with intervals and aggregates production.

**UC-6 Upload field data.** Agronomist uploads soil or yield data; quality report flags
issues; after confirmation the data are stored with provenance and can be authorised for
model training.

**UC-7 Publish a product.** Any producing role generates a PDF report or GeoJSON export
for a location; the file is registered and downloadable with metadata.

**UC-8 Administer users.** Administrator creates accounts, assigns roles, reviews the audit log.

```mermaid
flowchart LR
  FM([Farm manager]) --- UC1[Monitor soil water] & UC2[Irrigate plot - simulated] & UC3[Emergency stop]
  AG([Agronomist]) --- UC1 & UC3 & UC6[Upload field data] & UC7[Publish product]
  RS([Researcher]) --- UC4[Analyse imagery] & UC5[Forecast yield] & UC6 & UC7
  AD([Administrator]) --- UC8[Administer users] & UC2 & UC3
  GU([General user]) --- V[View dashboards and products]
```
