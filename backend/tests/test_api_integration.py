"""End-to-end API tests against a seeded PostGIS database (marker: db)."""
import io
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.db
SAMPLES = Path(__file__).resolve().parents[2] / "data" / "samples"
STATUSES = {"NORMAL", "MONITOR", "IRRIGATION REQUIRED", "RAINFALL DELAY", "SENSOR WARNING", "SYSTEM ERROR"}


def test_health_and_auth(client):
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/locations").status_code == 401
    assert client.post("/api/auth/login", json={"username": "admin", "password": "wrong"}).status_code == 401
    assert client.get("/api/locations", headers={"Authorization": "Bearer not-a-token"}).status_code == 401


def test_locations_and_spatial(client, auth):
    body = client.get("/api/locations", headers=auth["viewer"]).text
    for n in ("Bishoftu", "Ambo", "Asella"):
        assert n in body
    plots = client.get("/api/plots/geojson", headers=auth["viewer"])
    if plots.status_code == 200:
        assert len(plots.json()["features"]) == 72


def test_recommendations_cover_statuses_and_faults(client, auth):
    r = client.get("/api/irrigation/recommendations", headers=auth["agronomist"])
    assert r.status_code == 200
    recs = r.json()
    recs = recs.get("items", recs) if isinstance(recs, dict) else recs
    statuses = {x["status"] for x in recs}
    assert statuses <= STATUSES
    by_code = {x.get("plot_code"): x for x in recs}
    assert by_code["BSH-F3-P2"]["status"] == "SENSOR WARNING"   # stuck sensor
    assert by_code["AMB-F1-P5"]["status"] == "SENSOR WARNING"   # offline sensor
    assert by_code["BSH-F3-P2"]["gross_irrigation_mm"] in (0, 0.0, None)


def test_rbac_viewer_cannot_command_or_upload(client, auth):
    r = client.post("/api/irrigation/control/start", json={"plot_id": 1, "duration_min": 10}, headers=auth["viewer"])
    assert r.status_code == 403
    r = client.post("/api/uploads", files={"file": ("x.csv", b"a,b\n1,2\n", "text/csv")}, data={"data_type": "SOIL"},
                    headers=auth["viewer"])
    assert r.status_code == 403
    assert client.get("/api/users", headers=auth["viewer"]).status_code == 403
    assert client.get("/api/users", headers=auth["admin"]).status_code == 200
    assert client.post("/api/yield/train", headers=auth["manager"]).status_code == 403


def _plot_id(client, auth, code):
    recs = client.get("/api/irrigation/recommendations", headers=auth["admin"]).json()
    recs = recs.get("items", recs) if isinstance(recs, dict) else recs
    return next(x["plot_id"] for x in recs if x.get("plot_code") == code)


def test_simulated_control_and_safety(client, auth):
    state = client.get("/api/irrigation/control/state", headers=auth["viewer"]).json()
    assert state["hardware_actuation_enabled"] is False and "SIMULATED" in state["notice"]

    pid = _plot_id(client, auth, "BSH-F1-P3")
    r = client.post("/api/irrigation/control/start", json={"plot_id": pid, "duration_min": 9999}, headers=auth["manager"])
    assert r.status_code == 422  # above validation limit
    r = client.post("/api/irrigation/control/start", json={"plot_id": pid, "duration_min": 30}, headers=auth["manager"])
    assert r.status_code == 200, r.text
    ev = r.json()
    assert ev["actuation"] == "SIMULATED" and "no physical pump" in ev["notice"].lower()
    r = client.post("/api/irrigation/control/start", json={"plot_id": pid, "duration_min": 30}, headers=auth["manager"])
    assert r.status_code == 409  # already running
    assert client.post(f"/api/irrigation/control/stop/{ev['event_id']}", headers=auth["manager"]).status_code == 200

    # sensor-failure protection
    bad = _plot_id(client, auth, "BSH-F3-P2")
    r = client.post("/api/irrigation/control/start", json={"plot_id": bad, "duration_min": 20}, headers=auth["manager"])
    assert r.status_code == 409 and r.json()["detail"]["code"] == "SENSOR_PROTECTION"
    r = client.post("/api/irrigation/control/start", json={"plot_id": bad, "duration_min": 20, "override_sensor_protection": True,
                                                           "reason": "short"}, headers=auth["manager"])
    assert r.json()["detail"]["code"] == "REASON_REQUIRED"

    # emergency stop locks the farm until reset
    farm = next(f for f in state["farms"] if f["code"] == "BSH-F1")
    assert client.post("/api/irrigation/control/emergency-stop", json={"farm_id": farm["farm_id"], "reason": "test"},
                       headers=auth["viewer"]).status_code == 403
    assert client.post("/api/irrigation/control/emergency-stop", json={"farm_id": farm["farm_id"], "reason": "test"},
                       headers=auth["manager"]).status_code == 200
    r = client.post("/api/irrigation/control/start", json={"plot_id": pid, "duration_min": 10}, headers=auth["manager"])
    assert r.status_code == 409 and r.json()["detail"]["code"] == "EMERGENCY_LOCK"
    assert client.post("/api/irrigation/control/emergency-reset", json={"farm_id": farm["farm_id"]},
                       headers=auth["manager"]).status_code == 200

    log = client.get("/api/users/audit-log", headers=auth["admin"]).text
    assert "irrigation.start" in log


def test_what_if_calculator(client, auth):
    r = client.post("/api/irrigation/calculate", headers=auth["viewer"], json={
        "field_capacity": 0.36, "wilting_point": 0.18, "saturation": 0.48, "das": 60, "soil_moisture_vwc_pct": 24,
        "et0_mm_day": 4.0, "rh_pct": 55, "air_temp_c": 22, "area_ha": 1})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "IRRIGATION REQUIRED"


def test_yield_models_no_farm_leakage(client, auth):
    models = client.get("/api/yield/models", headers=auth["researcher"]).json()
    assert models, "no trained models"
    names = {m["model_name"] for m in models}
    assert {"MLR", "RANDOM_FOREST", "XGBOOST", "LIGHTGBM", "SVR", "ENSEMBLE"} <= names
    for m in models:
        assert "GroupShuffleSplit by farm" in (m.get("split_strategy") or m.get("validation_method") or str(m))
    prod = client.get("/api/yield/production", headers=auth["viewer"]).json()
    assert "SYNTHETIC" in str(prod).upper()


def test_ingest_validation(client, auth):
    r = client.post("/api/sensors/ingest", headers=auth["admin"], json={
        "station_code": "BSH-F1-P1-SN", "timestamp": "2099-01-01T00:00:00Z", "soil_moisture": 30})
    assert r.status_code == 200 and r.json()["accepted"] == 0
    r = client.post("/api/sensors/ingest", headers=auth["admin"], json=[
        {"station_code": "BSH-F1-P1-SN", "timestamp": "2026-12-10T16:00:00Z", "soil_moisture": 33.1, "data_source": "SIMULATED"},
        {"station_code": "BSH-F1-P1-SN", "timestamp": "2026-12-10T17:00:00Z", "soil_moisture": 250}])
    body = r.json()
    assert body["received"] == 2 and body["accepted"] >= 1
    assert client.post("/api/sensors/ingest", headers=auth["viewer"], json={}).status_code == 403


def _upload(client, auth, path, dtype):
    with open(path, "rb") as fh:
        r = client.post("/api/uploads", files={"file": (path.name, fh, "application/octet-stream")},
                        data={"data_type": dtype}, headers=auth["researcher"])
    assert r.status_code == 200, r.text
    return r.json()


def test_upload_rejects_bad_file(client, auth):
    r = client.post("/api/uploads", files={"file": ("evil.exe", io.BytesIO(b"MZ\x90\x00"), "application/octet-stream")},
                    data={"data_type": "SOIL"}, headers=auth["researcher"])
    assert r.status_code == 422
    r = client.post("/api/uploads", files={"file": ("fake.tif", io.BytesIO(b"not a tiff"), "image/tiff")},
                    data={"data_type": "IMAGERY_UAV"}, headers=auth["researcher"])
    assert r.status_code == 422


def test_upload_soil_end_to_end(client, auth):
    res = _upload(client, auth, SAMPLES / "soil_samples_AMB-F2.csv", "SOIL")
    ds = res["dataset_id"]
    info = client.get(f"/api/uploads/{ds}", headers=auth["researcher"]).json()
    assert info["status"] in ("VALIDATED", "UPLOADED")
    r = client.post(f"/api/uploads/{ds}/confirm", json={"data_type": "SOIL"}, headers=auth["researcher"])
    assert r.status_code == 200, r.text
    for _ in range(60):
        st = client.get(f"/api/uploads/{ds}", headers=auth["researcher"]).json()["status"]
        if st in ("PROCESSED", "FAILED"):
            break
        time.sleep(1)
    assert st == "PROCESSED"


def test_products(client, auth):
    r = client.post("/api/information-products/exports", headers=auth["researcher"],
                    json={"dataset": "irrigation_recommendations", "format": "CSV"})
    assert r.status_code == 200, r.text
    body = r.json()
    pid = body.get("product_id") or body.get("id")
    d = client.get(f"/api/information-products/{pid}/download", headers=auth["researcher"])
    assert d.status_code == 200 and b"SYNTHETIC" in d.content.upper()
    assert client.post("/api/information-products/exports", headers=auth["viewer"],
                       json={"dataset": "irrigation_recommendations", "format": "CSV"}).status_code in (200, 403)


@pytest.mark.parametrize("fname,dtype", [
    ("spectral_handheld_BSH-F1.csv", "SPECTRAL"), ("yield_ASL-F1_2025.csv", "YIELD"),
    ("weather_daily_AMB_Nov2026.csv", "WEATHER"), ("sensor_readings_BSH-F1-P1.csv", "SENSOR"),
    ("plots_BSH-F2.geojson", "FIELD_SURVEY")])
def test_upload_samples(client, auth, fname, dtype):
    ds = _upload(client, auth, SAMPLES / fname, dtype)["dataset_id"]
    r = client.post(f"/api/uploads/{ds}/confirm", json={"data_type": dtype}, headers=auth["researcher"])
    assert r.status_code == 200, r.text
    for _ in range(60):
        d = client.get(f"/api/uploads/{ds}", headers=auth["researcher"]).json()
        if d["status"] in ("PROCESSED", "FAILED"):
            break
        time.sleep(1)
    assert d["status"] == "PROCESSED", d.get("error_message")


def test_retrain_models(client, auth):
    r = client.post("/api/yield/train", headers=auth["researcher"])
    assert r.status_code == 200, r.text
    aid = r.json().get("analysis_id")
    for _ in range(180):
        job = client.get(f"/api/analytics/history/{aid}", headers=auth["researcher"]).json()
        if job and job["status"] in ("COMPLETED", "FAILED"):
            break
        time.sleep(1)
    assert job and job["status"] == "COMPLETED", job


def test_research_schema_synced(client):
    """All 14 research tables exist, are populated after bootstrap, and the sync is idempotent."""
    from app.bootstrap import sync_research_schema
    first = sync_research_schema()
    assert first is not None and len(first) == 14
    assert all(n > 0 for n in first.values()), first
    assert sync_research_schema() == first  # re-running adds nothing
    from sqlalchemy import text

    from app.core.db import engine
    with engine.connect() as c:
        bad = c.execute(text("SELECT count(*) FROM farm.fields WHERE NOT ST_IsValid(geom) OR area_ha <= 0")).scalar()
        assert bad == 0
        with pytest.raises(Exception):
            with c.begin_nested():
                c.execute(text("INSERT INTO agri.yield_observations (cycle_id, obs_date, method, yield_t_ha) "
                               "SELECT min(cycle_id), current_date, 'GUESS', 4 FROM agri.crop_cycles"))
