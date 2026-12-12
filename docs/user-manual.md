# User manual

Sign in at http://localhost:8080 with your account. The yellow banner at the top is a
permanent reminder that the demonstration data are synthetic and irrigation is simulated.
Use the **location selector** (top left) to switch between *All locations*, Bishoftu,
Ambo and Asella; every page follows it. The dot next to your name shows the live
connection (green = receiving updates).

## Pages

### Executive overview
Key figures for the selection: monitored area, plots, active sensors (with warnings and
offline count), average soil moisture (valid readings only), humidity and temperature,
plots needing irrigation, forecast yield and production with 90 % interval; irrigation
status donut, production by location, historical yield, open alerts and season weather.

### Geospatial dashboard
Interactive Leaflet map with OpenStreetMap and Esri World Imagery base layers and overlays for
location and farm boundaries, plots, soil samples, sensors, and irrigation infrastructure.
- *Plot symbology*: irrigation status, soil moisture, NDVI, NDRE, forecast yield, soil pH or OM.
- *Imagery overlay*: pick a UAV or satellite image, an index (NDVI, NDRE, GNDVI, SAVI, …)
  and optionally a GLCM texture map.
- Click a plot to open its panel: soil profile, latest sensor values, irrigation
  recommendation, crop stage, vegetation indices, texture and yield forecast.

### Irrigation monitoring
Status chips filter the plot list. Selecting a plot shows the current soil moisture, the
RAW threshold, humidity/temperature/VPD, growth stage, net and gross requirement,
recommended duration, last irrigation, next monitoring time and the engine's rationale.
Sensor trend charts show soil moisture against field capacity, monitor level, threshold
and wilting point; dashed line segments are SIMULATED readings.

**Irrigation control (SIMULATED)** — visible to all, usable by farm managers and
administrators:
- *Start simulated irrigation*: leave duration empty to use the recommendation. The
  system refuses if the farm is under emergency lock, the plot is already irrigating,
  infrastructure is faulty, or the sensor is invalid (sensor-failure protection).
  Override requires ticking the override box and a reason (≥ 10 characters).
- *Emergency stop (farm)*: stops all running events and locks the farm (also available
  to researchers and agronomists). *Reset lock* re-enables commands.
- *Switch to AUTOMATIC/MANUAL*: in AUTOMATIC mode the controller starts SIMULATED events
  for plots with IRRIGATION REQUIRED.
Every command is written to the audit log. No physical pump or valve is operated.

### Wheat yield
Location production cards, plot forecasts with prediction intervals, model comparison
table (R², RMSE, MAE, MAPE, CV RMSE, temporal R²), observed-vs-predicted plot for the test
farms, permutation feature importance (individual and by group), NDRE vs forecast yield,
and farm-level production. Researchers and administrators can **Retrain & forecast**.

### Remote sensing
Image catalogue with processing status, reflectance histograms, spectral signatures,
plot-level index statistics, GLCM texture features and a pixel-level yield estimate. *Process* re-runs the pipeline for
an image.

### Data management
Upload portal: choose the data type, drop a file (CSV, Excel, GeoJSON, zipped Shapefile,
GeoPackage, GeoTIFF; max 200 MB). The system checks type, size, columns, CRS, values and
shows a quality report and preview. Then confirm the location/farm/plot, observation
date, analysis type and whether the data may be used for model training. Progress is
shown live; results appear in the upload history. Sample files are in `data/samples/`.

### Information products
Generate and download:
- Maps (PNG): farm boundaries, plot map, soil moisture, soil property, soil pH, crop condition,
  vegetation index, irrigation requirement, yield distribution, production potential.
- Reports (PDF): soil monitoring, irrigation recommendation, wheat growth monitoring, yield
  forecasting, spectral analysis, agricultural productivity, farm performance summary.
- Data exports (CSV, Excel, GeoJSON): plots, soil, sensor observations, recommendations, predictions, indices, yields.
- Rasters (GeoTIFF): vegetation index rasters and interpolated soil-moisture surface.
Every product carries location, date, data source, methodology and limitations.

### Users & audit (administrators)
Create users, change roles, deactivate accounts, and browse the audit log (logins,
uploads, control commands, configuration changes).

## Roles at a glance

| Role | Can do |
|---|---|
| General user | View everything |
| Farm manager | + upload, products, start/stop simulated irrigation, change mode, emergency stop |
| Agronomist | + upload, processing, thresholds, emergency stop, products |
| Researcher | + upload, processing, model training, emergency stop, products |
| Administrator | everything, including users and HTTP telemetry ingestion |
