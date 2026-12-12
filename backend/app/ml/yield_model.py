"""Wheat yield estimation and forecasting (Module Five).

Models: Multiple Linear Regression, Random Forest, XGBoost, LightGBM, Support Vector
Regression, plus an ensemble of the three best models (by grouped CV RMSE).

Leakage control
  * Hold-out test set = whole farms (GroupShuffleSplit on farm code): no plot of a
    test farm, in any season, is seen during training.
  * Model selection uses GroupKFold(5) on farms inside the training set.
  * A temporal check trains on all seasons before the latest harvested season and
    tests on that season.
  * Preprocessing (scaling, one-hot encoding) is fitted inside sklearn Pipelines,
    so test folds never inform the transformers.

Uncertainty: prediction interval = ensemble mean +/- z * sqrt(RMSE_cv^2 + spread^2),
where spread is the standard deviation across member models.
"""
from __future__ import annotations

import json
import logging
import math
from datetime import datetime, timezone
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from lightgbm import LGBMRegressor
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import RandomForestRegressor
from sklearn.impute import SimpleImputer
from sklearn.inspection import permutation_importance
from sklearn.linear_model import LinearRegression
from sklearn.metrics import mean_absolute_error, mean_absolute_percentage_error, mean_squared_error, r2_score
from sklearn.model_selection import GroupKFold, GroupShuffleSplit
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler
from sklearn.svm import SVR
from sqlalchemy import text
from xgboost import XGBRegressor

from ..core.config import settings
from ..core.db import engine, rows

log = logging.getLogger(__name__)
SEED = 42
TARGET = "grain_yield_t_ha"

SPECTRAL = ["refl_green_mean", "refl_red_mean", "refl_red_edge_mean", "refl_nir_mean", "ndvi_mean", "ndre_mean",
            "gndvi_mean", "savi_mean", "osavi_mean", "cire_mean", "cig_mean", "mtci_mean", "mcari2_mean", "evi2_mean",
            "ndvi_std", "ndvi_cv_pct"]
SPATIAL = ["glcm_contrast", "glcm_dissimilarity", "glcm_homogeneity", "glcm_energy", "glcm_correlation", "glcm_asm",
           "glcm_entropy", "plot_area_ha", "crop_coverage"]
SOIL = ["soil_moisture_mean_vwc", "soil_water_rel_mean", "clay_pct", "sand_pct", "soil_ph", "soil_om_pct", "soil_awc_mm_m",
        "soil_total_n_pct", "soil_avail_p_ppm", "soil_ec_ds_m"]
ENV = ["tmean_c", "rh_mean_pct", "rain_mm", "rs_mean_mj_m2", "et0_sum_mm"]
AGRO = ["sowing_offset_days", "das_at_image", "zadoks_at_image", "n_fert_kg_ha", "p_fert_kg_ha", "irrigation_total_mm",
        "n_irrigations", "mean_ks_to_date", "disease_score", "elevation_m"]
NUMERIC = SPECTRAL + SPATIAL + SOIL + ENV + AGRO
CATEGORICAL = ["variety"]
FEATURE_GROUPS = {"spectral": SPECTRAL, "spatial": SPATIAL, "soil": SOIL, "environmental": ENV,
                  "agronomic": AGRO + CATEGORICAL}


def _pre(scale: bool) -> ColumnTransformer:
    # imputation lives inside the pipeline so medians are learned from training folds only
    steps = [("impute", SimpleImputer(strategy="median"))] + ([("scale", StandardScaler())] if scale else [])
    num = Pipeline(steps)
    return ColumnTransformer([("num", num, NUMERIC),
                              ("cat", OneHotEncoder(handle_unknown="ignore", sparse_output=False), CATEGORICAL)])


def model_zoo() -> dict[str, Pipeline]:
    return {
        "MLR": Pipeline([("pre", _pre(True)), ("m", LinearRegression())]),
        "RANDOM_FOREST": Pipeline([("pre", _pre(False)), ("m", RandomForestRegressor(
            n_estimators=400, min_samples_leaf=2, max_features=0.4, random_state=SEED, n_jobs=-1))]),
        "XGBOOST": Pipeline([("pre", _pre(False)), ("m", XGBRegressor(
            n_estimators=500, learning_rate=0.03, max_depth=4, subsample=0.8, colsample_bytree=0.6,
            reg_lambda=1.0, random_state=SEED, n_jobs=2, verbosity=0))]),
        "LIGHTGBM": Pipeline([("pre", _pre(False)), ("m", LGBMRegressor(
            n_estimators=500, learning_rate=0.03, num_leaves=15, min_child_samples=10, subsample=0.8,
            subsample_freq=1, colsample_bytree=0.6, random_state=SEED, verbose=-1, n_jobs=2))]),
        "SVR": Pipeline([("pre", _pre(True)), ("m", SVR(C=3.0, epsilon=0.1, gamma="scale"))]),
    }


def metrics(y, p) -> dict:
    y, p = np.asarray(y), np.asarray(p)
    return {"r2": float(r2_score(y, p)), "rmse": float(math.sqrt(mean_squared_error(y, p))),
            "mae": float(mean_absolute_error(y, p)), "mape_pct": float(100 * mean_absolute_percentage_error(y, p)),
            "n": int(len(y))}


def load_dataset(conn) -> pd.DataFrame:
    data = rows(conn, """SELECT t.plot_id, p.code AS plot_code, f.code AS farm_code, l.code AS location_code, t.season_label,
                                t.features, t.grain_yield_t_ha, t.is_synthetic, p.area_ha
                         FROM yield_training_dataset t
                         JOIN agricultural_plots p ON p.plot_id = t.plot_id
                         JOIN farms f ON f.farm_id = p.farm_id JOIN locations l ON l.location_id = f.location_id""")
    recs = []
    for r in data:
        feats = r.pop("features") or {}
        recs.append({**{k: feats.get(k) for k in NUMERIC + CATEGORICAL}, **r})
    df = pd.DataFrame(recs)
    for c in NUMERIC:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df["variety"] = df["variety"].fillna("UNKNOWN").astype(str)
    return df


def train_all(progress=None) -> dict:
    progress = progress or (lambda pct, msg: None)
    with engine.connect() as conn:
        df = load_dataset(conn)
    train_df = df[df[TARGET].notna()].copy()
    if len(train_df) < 30:
        raise ValueError(f"Not enough labelled samples to train ({len(train_df)})")
    X, y, groups = train_df[NUMERIC + CATEGORICAL], train_df[TARGET].values, train_df["farm_code"].values
    gss = GroupShuffleSplit(n_splits=1, test_size=0.25, random_state=SEED)
    tr_idx, te_idx = next(gss.split(X, y, groups))
    X_tr, X_te, y_tr, y_te = X.iloc[tr_idx], X.iloc[te_idx], y[tr_idx], y[te_idx]
    test_farms = sorted(set(groups[te_idx]))
    assert not set(groups[tr_idx]) & set(test_farms), "farm leakage between train and test"
    n_splits = min(5, len(set(groups[tr_idx])))
    gkf = GroupKFold(n_splits=n_splits)
    seasons = sorted(train_df["season_label"].unique())
    last = seasons[-1]
    version = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    is_syn = bool(train_df["is_synthetic"].all())
    results: dict[str, dict] = {}
    fitted: dict[str, Pipeline] = {}
    zoo = model_zoo()
    for i, (name, pipe) in enumerate(zoo.items()):
        progress(5 + 75 * i / len(zoo), f"training {name}")
        cv_pred = np.zeros(len(tr_idx))
        for f_tr, f_va in gkf.split(X_tr, y_tr, groups[tr_idx]):
            m = model_zoo()[name]
            m.fit(X_tr.iloc[f_tr], y_tr[f_tr])
            cv_pred[f_va] = m.predict(X_tr.iloc[f_va])
        pipe.fit(X_tr, y_tr)
        test_pred = pipe.predict(X_te)
        tmask = train_df["season_label"].values != last
        tm = model_zoo()[name]
        tm.fit(X[tmask], y[tmask])
        temporal = metrics(y[~tmask], tm.predict(X[~tmask]))
        results[name] = {"cv": metrics(y_tr, cv_pred), "test": metrics(y_te, test_pred), "temporal": temporal,
                         "test_points": [{"observed": float(o), "predicted": float(p)} for o, p in zip(y_te, test_pred)]}
        fitted[name] = pipe
    ranking = sorted(results, key=lambda n: results[n]["cv"]["rmse"])
    members = ranking[:3]
    ens_test = np.mean([fitted[m].predict(X_te) for m in members], axis=0)
    ens_cv_rmse = float(np.mean([results[m]["cv"]["rmse"] for m in members]))
    results["ENSEMBLE"] = {"members": members, "test": metrics(y_te, ens_test), "cv": {"rmse": ens_cv_rmse},
                           "test_points": [{"observed": float(o), "predicted": float(p)} for o, p in zip(y_te, ens_test)]}
    progress(82, "explainability (permutation importance)")
    best = ranking[0]
    # explain with the best tree ensemble: permutation importance of a linear model with
    # strongly collinear spectral indices is unstable and hard to interpret
    explain = next(n for n in ranking if n in ("RANDOM_FOREST", "XGBOOST", "LIGHTGBM"))
    perm = permutation_importance(fitted[explain], X_te, y_te, n_repeats=10, random_state=SEED, scoring="neg_root_mean_squared_error")
    imp = sorted(({"feature": f, "importance": float(m), "std": float(s)}
                  for f, m, s in zip(NUMERIC + CATEGORICAL, perm.importances_mean, perm.importances_std)),
                 key=lambda d: -d["importance"])
    group_imp = {g: float(sum(d["importance"] for d in imp if d["feature"] in cols)) for g, cols in FEATURE_GROUPS.items()}
    native = {}
    for name in ("RANDOM_FOREST", "XGBOOST", "LIGHTGBM"):
        m = fitted[name].named_steps["m"]
        names = list(fitted[name].named_steps["pre"].get_feature_names_out())
        vals = np.asarray(m.feature_importances_, dtype=float)
        vals = vals / vals.sum() if vals.sum() else vals
        native[name] = sorted(({"feature": n.split("__", 1)[-1], "importance": float(v)} for n, v in zip(names, vals)),
                              key=lambda d: -d["importance"])[:25]
    # refit every model on all labelled data for forecasting
    progress(88, "refitting on all labelled data")
    final = {}
    for name in zoo:
        m = model_zoo()[name]
        m.fit(X, y)
        final[name] = m
    art_dir = settings.models_dir / version
    art_dir.mkdir(parents=True, exist_ok=True)
    joblib.dump({"models": final, "members": members, "cv_rmse": ens_cv_rmse, "numeric": NUMERIC,
                 "categorical": CATEGORICAL, "medians": train_df[NUMERIC].median().to_dict(), "version": version,
                 "trained_on_synthetic": is_syn}, art_dir / "yield_models.joblib")
    split = (f"GroupShuffleSplit by farm (test farms: {', '.join(test_farms)}); GroupKFold({n_splits}) CV on training "
             f"farms; temporal check: train < {last}, test = {last}")
    with engine.begin() as conn:
        conn.execute(text("UPDATE ml_models SET is_active = FALSE"))
        for name, r in results.items():
            conn.execute(text("""INSERT INTO ml_models (model_name, model_version, split_strategy, n_train, n_test, metrics, cv_metrics,
                                 feature_importance, features, artifact_path, is_active, trained_on_synthetic)
                                 VALUES (:n, :v, :s, :ntr, :nte, CAST(:m AS jsonb), CAST(:cv AS jsonb), CAST(:fi AS jsonb), :f, :a, TRUE, :syn)"""),
                         {"n": name, "v": version, "s": split, "ntr": int(len(tr_idx)), "nte": int(len(te_idx)),
                          "m": json.dumps({"test": r["test"], "temporal": r.get("temporal"), "test_points": r["test_points"],
                                           "members": r.get("members")}),
                          "cv": json.dumps(r["cv"]),
                          "fi": json.dumps({"permutation": imp if name == explain else None, "groups": group_imp if name == explain else None,
                                            "native": native.get(name)}),
                          "f": NUMERIC + CATEGORICAL, "a": str(art_dir / "yield_models.joblib"), "syn": is_syn})
    progress(95, "forecasting current season")
    forecast = predict_current(version)
    progress(100, "done")
    return {"version": version, "best_model": best, "explained_model": explain, "ensemble_members": members, "split_strategy": split,
            "results": {k: {kk: vv for kk, vv in v.items() if kk != "test_points"} for k, v in results.items()},
            "permutation_importance": imp[:20], "group_importance": group_imp, "forecast": forecast,
            "trained_on_synthetic": is_syn}


def latest_artifact() -> dict | None:
    with engine.connect() as conn:
        r = rows(conn, "SELECT artifact_path FROM ml_models WHERE is_active ORDER BY trained_at DESC LIMIT 1")
    if not r or not Path(r[0]["artifact_path"]).exists():
        return None
    return joblib.load(r[0]["artifact_path"])


def predict_frame(bundle: dict, df: pd.DataFrame, z: float = 1.645) -> pd.DataFrame:
    X = df[NUMERIC + CATEGORICAL].copy()
    preds = {n: m.predict(X) for n, m in bundle["models"].items()}
    member_preds = np.vstack([preds[m] for m in bundle["members"]])
    mean = member_preds.mean(axis=0)
    spread = member_preds.std(axis=0)
    half = z * np.sqrt(bundle["cv_rmse"] ** 2 + spread ** 2)
    out = df[["plot_id", "plot_code", "farm_code", "location_code", "season_label", "area_ha"]].copy()
    for n, p in preds.items():
        out[f"pred_{n}"] = np.clip(p, 0, None)
    out["pred_ENSEMBLE"] = np.clip(mean, 0, None)
    out["lower"] = np.clip(mean - half, 0, None)
    out["upper"] = mean + half
    out["spread"] = spread
    return out


def predict_current(version: str | None = None) -> dict:
    bundle = latest_artifact()
    if bundle is None:
        raise RuntimeError("No trained model available; train first")
    with engine.connect() as conn:
        df = load_dataset(conn)
        overlay_image_features(conn, df)
    cur = df[df[TARGET].isna()].copy()
    if cur.empty:
        return {"n": 0}
    pred = predict_frame(bundle, cur)
    status = "SYNTHETIC_DEMONSTRATION" if bundle["trained_on_synthetic"] or cur["is_synthetic"].any() else "UNVALIDATED"
    with engine.begin() as conn:
        for _, r in pred.iterrows():
            feats = cur[cur.plot_id == r.plot_id].iloc[0][NUMERIC + CATEGORICAL].to_dict()
            for name in list(bundle["models"]) + ["ENSEMBLE"]:
                val = float(r[f"pred_{name}"])
                conn.execute(text("""INSERT INTO yield_predictions (plot_id, season_label, model_name, model_version, predicted_yield_t_ha,
                                     lower_t_ha, upper_t_ha, interval_level, predicted_production_t, model_spread_t_ha,
                                     validation_status, features, is_synthetic)
                                     VALUES (:p, :s, :m, :v, :y, :lo, :hi, 0.9, :prod, :sp, :st, CAST(:f AS jsonb), :syn)"""),
                             {"p": int(r.plot_id), "s": r.season_label, "m": name, "v": bundle["version"], "y": val,
                              "lo": float(r.lower) if name == "ENSEMBLE" else None,
                              "hi": float(r.upper) if name == "ENSEMBLE" else None,
                              "prod": val * float(r.area_ha), "sp": float(r.spread) if name == "ENSEMBLE" else None,
                              "st": status, "f": json.dumps(feats if name == "ENSEMBLE" else {}, default=float),
                              "syn": status == "SYNTHETIC_DEMONSTRATION"})
    tot = float((pred.pred_ENSEMBLE * pred.area_ha).sum())
    return {"n": int(len(pred)), "season": str(cur.season_label.iloc[0]), "mean_yield_t_ha": float(pred.pred_ENSEMBLE.mean()),
            "total_production_t": tot, "validation_status": status}


def overlay_image_features(conn, df: pd.DataFrame) -> None:
    """Replace spectral/texture features of current-season rows with values extracted
    from the processed UAV imagery (image pipeline output), when available."""
    vi = rows(conn, """SELECT DISTINCT ON (plot_id, index_name) plot_id, index_name, mean, std
                       FROM vegetation_indices WHERE source_type = 'UAV' ORDER BY plot_id, index_name, observed_on DESC""")
    tex = rows(conn, """SELECT DISTINCT ON (plot_id) * FROM spatial_texture_features
                        WHERE source_type = 'UAV' AND input_layer = 'NDVI' ORDER BY plot_id, observed_on DESC""")
    refl = rows(conn, """SELECT DISTINCT ON (plot_id) plot_id, green, red, red_edge, nir FROM spectral_reflectance
                         WHERE source_type = 'UAV' AND measurement_level = 'PLOT' ORDER BY plot_id, observed_on DESC""")
    mask = df[TARGET].isna()
    idx = {pid: i for i, pid in zip(df.index[mask], df.loc[mask, "plot_id"])}
    for r in vi:
        i = idx.get(r["plot_id"])
        if i is not None:
            df.at[i, f"{r['index_name'].lower()}_mean"] = r["mean"]
            if r["index_name"] == "NDVI":
                df.at[i, "ndvi_std"] = r["std"]
                df.at[i, "ndvi_cv_pct"] = 100 * r["std"] / max(abs(r["mean"]), 1e-6)
    for r in tex:
        i = idx.get(r["plot_id"])
        if i is not None:
            for k in ("contrast", "dissimilarity", "homogeneity", "energy", "correlation", "asm", "entropy"):
                df.at[i, f"glcm_{k}"] = r[k]
    for r in refl:
        i = idx.get(r["plot_id"])
        if i is not None:
            for k in ("green", "red", "red_edge", "nir"):
                df.at[i, f"refl_{k}_mean"] = r[k]
