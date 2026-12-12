# Scientific methods

All equation numbers refer to Allen, R.G., Pereira, L.S., Raes, D., Smith, M. (1998)
*Crop evapotranspiration — Guidelines for computing crop water requirements*, FAO
Irrigation and Drainage Paper 56 (FAO-56), unless stated otherwise. Implementation:
`backend/app/engines/`.

## 1. Reference evapotranspiration (ETo)

Daily FAO-56 Penman-Monteith (Eq. 6):

ETo = [0.408 Δ (Rn − G) + γ (900 / (T + 273)) u₂ (es − ea)] / [Δ + γ (1 + 0.34 u₂)]

| Term | Computation |
|---|---|
| P, γ | P = 101.3 ((293 − 0.0065 z)/293)^5.26 (Eq. 7); γ = 0.665×10⁻³ P (Eq. 8) |
| es | mean of e°(Tmax) and e°(Tmin), e°(T) = 0.6108 exp(17.27 T/(T + 237.3)) (Eq. 11–12) |
| ea | from RHmax/RHmin (Eq. 17) or RHmean (Eq. 19) |
| Δ | slope of the vapour-pressure curve at Tmean (Eq. 13) |
| Ra | extraterrestrial radiation from latitude and day of year (Eq. 21) |
| Rso | (0.75 + 2×10⁻⁵ z) Ra (Eq. 37) |
| Rn | Rns − Rnl, Rns = (1 − 0.23) Rs (Eq. 38–40) |
| u₂ | wind adjusted to 2 m: u₂ = uz 4.87 / ln(67.8 z − 5.42) (Eq. 47) |
| G | 0 for daily steps |

Fallback when radiation/humidity/wind are missing: Hargreaves (Eq. 52). The test suite
reproduces FAO-56 Examples 2, 3, 8, 14 and 18 (Brussels, ETo = 3.9 mm/day).

**VPD** = e°(T) − e°(T)·RH/100 is used to classify atmospheric demand (LOW < 0.6 kPa,
MODERATE < 1.5, HIGH < 2.5, VERY HIGH ≥ 2.5) and shortens the monitoring interval. It
**never replaces soil moisture**: without a valid root-zone reading the engine returns
SENSOR WARNING and recommends no irrigation.

## 2. Crop water requirement (wheat)

- Kc curve (FAO-56 Fig. 25, Table 12): Kc_ini 0.40, Kc_mid 1.15, Kc_end 0.30; stage
  lengths 20/30/50/30 days (130-day season). Linear interpolation between stages.
- ETc = Kc × ETo (Eq. 56).
- Root depth Zr grows linearly from 0.30 m at sowing to 1.0 m at the start of mid-season.
- Depletion fraction p = 0.55 + 0.04 (5 − ETc), bounded 0.1–0.8 (Table 22 footnote).
- Growth stages with Zadoks codes: sowing/emergence (Z00–10), tillering (Z21), stem
  elongation (Z31), booting (Z41), heading/flowering (Z55–65), grain fill (Z71–85),
  maturity (Z92). All parameters can be overridden per plot-season in `crop_information`.

## 3. Root-zone water balance and decision

| Quantity | Equation |
|---|---|
| Total available water | TAW = 1000 (θFC − θWP) Zr (Eq. 82) |
| Readily available water | RAW = p · TAW (Eq. 83) |
| Root-zone depletion from sensor | Dr = 1000 (θFC − θ) Zr, θ = VWC/100 |
| Water stress coefficient | Ks = 1 if Dr ≤ RAW, else (TAW − Dr)/((1 − p) TAW) (Eq. 84) |
| Irrigation threshold (VWC) | θt = θFC − RAW/(1000 Zr) |
| Monitor level (VWC) | θm = θFC − 0.75 RAW/(1000 Zr) |
| Effective rain expected | Pe = 0.8 (P₂₄ − 5) if P₂₄ > 5 mm else 0, plus 0.8 × rain of last 6 h |
| Net irrigation | In = max(0, Dr − Pe) (refill to field capacity) |
| Gross irrigation | Ig = In / Ea (application efficiency, default 0.75) |
| Volume | V (m³) = Ig (mm) × area (ha) × 10 |
| Duration | t = Ig / application rate (mm/h), capped at the farm maximum (default 240 min) |

**Decision order (first match wins):**

1. **SYSTEM ERROR** — pump/valve fault or communication loss.
2. **SENSOR WARNING** — soil-moisture series failed validation: no data, stale (> 3 h),
   > 50 % missing in 24 h, latest value missing/out of physical range/flagged, stuck
   (12 readings within 0.02 %-points), or a jump > 8 %-points from the 6-reading median
   without rain or irrigation.
3. **RAINFALL DELAY** — Dr ≥ RAW but expected effective rain ≥ 5 mm brings Dr back below RAW.
4. **IRRIGATION REQUIRED** — Dr ≥ RAW.
5. **MONITOR** — 0.75 RAW ≤ Dr < RAW.
6. **NORMAL** — Dr < 0.75 RAW.

Next monitoring time: NORMAL → time for ETc to reach 0.75 RAW; MONITOR → ≤ 6 h (≤ 3 h at
high VPD); IRRIGATION REQUIRED → after the irrigation + 2 h; RAINFALL DELAY → 12 h;
warnings/errors → 1 h. Bounded 1–24 h. Each recommendation stores the full calculation
trail and a plain-language rationale.

## 4. Sensor data quality

`backend/app/ingestion/validation.py`: physical limits (VWC 1–65 %, soil temp −5–55 °C,
RH 0–100 %, air temp −15–50 °C, rain 0–150 mm), missing values, future timestamps
(> 10 min skew rejected), station status → SUSPECT, timestamps synchronised to UTC and
snapped to the sampling grid. Stuck and spike detection on rolling windows. Gaps of
≤ 3 h are linearly interpolated and flagged INTERPOLATED; longer gaps stay MISSING
(never fabricated).

## 5. Remote sensing

### Pre-processing (`remote_sensing/preprocessing.py`)
1. Inspect: CRS, resolution, bands, nodata, dtype, bounds.
2. Band identification from band descriptions/tags (Green, Red, RedEdge, NIR; Sentinel-2
   B3/B4/B5/B8 aliases) with a 4-band order fallback.
3. Reprojection to EPSG:32637 (WarpedVRT, bilinear) when needed.
4. Reflectance scaling: `SCALE_FACTOR` tag, otherwise 0.0001 when the 99th percentile > 2.
5. Masks: nodata; out-of-range reflectance (< 0 or > 1); robust outliers (|x − median|/MAD
   > 6); cloud (Green and Red > 0.25 with spectrally flat NIR/Red); shadow (NIR < 0.10,
   Green < 0.045, Red < 0.05); bare soil (NDVI < 0.25) excluded from crop statistics.
6. Plot extraction by rasterising each plot polygon in the image CRS.

### Vegetation indices (`remote_sensing/indices.py`)

| Index | Formula | Reference |
|---|---|---|
| NDVI | (NIR − Red)/(NIR + Red) | Rouse et al. 1974 |
| NDRE | (NIR − RedEdge)/(NIR + RedEdge) | Gitelson & Merzlyak 1994 |
| GNDVI | (NIR − Green)/(NIR + Green) | Gitelson et al. 1996 |
| SAVI | 1.5 (NIR − Red)/(NIR + Red + 0.5) | Huete 1988 |
| OSAVI | 1.16 (NIR − Red)/(NIR + Red + 0.16) | Rondeaux et al. 1996 |
| CIre | NIR/RedEdge − 1 | Gitelson et al. 2003 |
| CIg | NIR/Green − 1 | Gitelson et al. 2003 |
| MTCI | (NIR − RedEdge)/(RedEdge − Red) (4-band approximation) | Dash & Curran 2004 |
| MCARI2 | 1.5[2.5(NIR − Red) − 1.3(NIR − Green)] / √((2NIR + 1)² − (6NIR − 5√Red) − 0.5) | Haboudane et al. 2004 |
| EVI2 | 2.5 (NIR − Red)/(NIR + 2.4 Red + 1) | Jiang et al. 2008 |
| RVI | NIR/Red | Jordan 1969 |
| NDWI (green) | (Green − NIR)/(Green + NIR) | McFeeters 1996 |

Zero denominators yield NaN (never ±∞). Plot statistics: mean, std, min, max, median,
P10, P90, CV %, valid-pixel count and crop coverage.

### Texture (`remote_sensing/texture.py`)
Grey-level co-occurrence matrix (Haralick et al. 1973), computed on both the NIR and NDVI layers:
32 grey levels after percentile (2–98 %) quantisation of valid pixels only (masked
pixels use a reserved level that is removed from the matrix), distance 1, four angles
(0°, 45°, 90°, 135°), symmetric. Features: contrast, dissimilarity, homogeneity, energy,
ASM, correlation, entropy, GLCM mean and variance (angle-averaged). Moving-window texture
maps (9×9 window, 16 levels, sampled every 3 pixels) are available as overlays.

## 6. Yield modelling (`ml/yield_model.py`)

**Features (50 numeric + variety):** spectral (band means, 10 index means, NDVI std/CV),
spatial (7 GLCM features, plot area, crop coverage), soil (moisture, relative water,
texture, pH, OM, AWC, N, P, EC), environmental (Tmean, RH, rain, Rs, ETo sum) and agronomic
(sowing offset, DAS and Zadoks at image date, N and P fertiliser, irrigation total and
count, mean Ks to date, disease score, elevation).

**Models:** multiple linear regression (standardised), Random Forest (400 trees),
XGBoost (500 rounds, depth 4), LightGBM (500 rounds, 15 leaves), SVR (RBF). Each is a
scikit-learn pipeline: median imputation (and scaling where relevant) is fitted inside
each training fold, so no statistics leak from validation or test data.

**Validation without leakage:**
- Hold-out test set = 25 % of **farms** (GroupShuffleSplit on farm code): no plot of a
  test farm, in any season, is seen during training. An assertion enforces this.
- Model selection by GroupKFold (5) on farms inside the training set (CV RMSE).
- Temporal check: train on seasons before 2025/26, test on 2025/26.
- Metrics: R², RMSE, MAE, MAPE.

**Explanation:** permutation importance (on the test farms) for the best tree model, also
aggregated by feature group.

**Ensemble and uncertainty:** mean of the three models with lowest CV RMSE; 90 %
prediction interval = ensemble ± 1.645 √(RMSE_CV² + σ²_members).

**Production:** plot production = yield × area; aggregated to farm and location with
interval bounds.

**Status:** predictions trained on synthetic data are stored with
`validation_status = SYNTHETIC_DEMONSTRATION`. They should be presented as
"validated" only after comparison with harvested yields uploaded through the portal.

## 7. Synthetic data generation (`synthetic/`)

Reproducible (master seed 20261212; per-entity seeds from CRC32 of the entity code):

- **Layout:** 4 farms × 6 plots (100 × 100 m) per location, rotated grids near the real
  town coordinates; infrastructure (source, pump, mains, laterals, valves); sensor
  stations per plot and one weather station per location.
- **Soils:** texture and chemistry drawn around the dominant soil of each site (Vertisol
  at Bishoftu, Nitisol at Ambo and Asella); hydraulic properties from Saxton & Rawls
  (2006) pedotransfer functions.
- **Weather:** daily series with seasonal radiation, temperature lapse with elevation,
  Markov rainfall, FAO-56 ETo; hourly disaggregation (diurnal temperature/RH).
- **Soil moisture:** hourly root-zone water balance driven by ETc, rain and simulated
  irrigation decisions with farm-specific management (delay, deficit). Sensor noise and
  deliberate faults (stuck, offline, out-of-range, valve fault) exercise the warnings.
- **Crop and yield:** LAI and chlorophyll from growth stage, water stress (EMA of Ks),
  N, pH, OM, variety and disease; yield = location potential × factors ×
  (0.35 + 0.65 W_season) × disease × sowing-date × heterogeneity × log-normal noise.
- **Imagery:** canopy reflectance by mixing soil background with canopy spectra as a
  function of LAI and chlorophyll, plus within-plot patchiness (texture), sensor noise,
  and a cloud with shadow at Asella; Sentinel-2-like 10 m per location and UAV 1 m per
  farm, 4 bands, UTM 37N GeoTIFFs.

These choices make relationships plausible, not calibrated. Model skill on this data says
nothing about skill on real fields.

## 8. Limitations

- Synthetic data only; no calibration against Ethiopian field trials.
- Single-layer root-zone bucket; no deep percolation dynamics, capillary rise or
  salinity effects.
- Effective rainfall uses a simple threshold rule; USDA-SCS or field-specific
  coefficients may suit better.
- Sensor-to-plot representativeness assumes one probe per plot.
- MTCI uses NIR in place of a second red-edge band (4-band sensors).
- Cloud/shadow masks are threshold rules; operational Sentinel-2 processing should use
  the SCL layer or s2cloudless.
- Yield models need several seasons of real, harvested plot yields before use.
