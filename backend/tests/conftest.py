"""Shared fixtures.

Integration tests (marked ``db``) need a PostGIS database initialised with
database/init + database/seed. They WRITE to it, so point TEST_DATABASE_URL at
a throw-away database, e.g. the one started by ``scripts/test_db.sh``.
"""
import os
import tempfile
import time

import pytest

TEST_DB = os.getenv("TEST_DATABASE_URL", "postgresql+psycopg://agri:agri@localhost:5433/agri")
os.environ["DATABASE_URL"] = TEST_DB
os.environ.setdefault("RUNTIME_DIR", tempfile.mkdtemp(prefix="agri-test-runtime-"))
os.environ["SIMULATOR_MODE"] = "off"
os.environ["MQTT_HOST"] = ""
os.environ["RECOMPUTE_INTERVAL_S"] = "3600"


def _db_available() -> bool:
    try:
        import psycopg
        with psycopg.connect(TEST_DB.replace("postgresql+psycopg", "postgresql"), connect_timeout=3) as c:
            return c.execute("SELECT to_regclass('agricultural_plots') IS NOT NULL").fetchone()[0]
    except Exception:  # noqa: BLE001
        return False


DB_OK = _db_available()


def pytest_collection_modifyitems(config, items):
    if DB_OK:
        return
    skip = pytest.mark.skip(reason=f"PostGIS test database not reachable at {TEST_DB}")
    for item in items:
        if "db" in item.keywords:
            item.add_marker(skip)


@pytest.fixture(scope="session")
def client():
    from fastapi.testclient import TestClient

    from app.main import STATE, app
    with TestClient(app) as c:
        for _ in range(300):
            if STATE.get("bootstrap") not in (None, "pending", "running"):
                break
            time.sleep(1)
        assert STATE.get("bootstrap") == "done", STATE.get("bootstrap")
        yield c


def _login(client, username, password):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture(scope="session")
def auth(client):
    pw = os.getenv("DEMO_PASSWORD", "demo-pass-2026")
    return {
        "admin": _login(client, "admin", os.getenv("DEMO_ADMIN_PASSWORD", "admin-pass-2026")),
        "researcher": _login(client, "researcher", pw),
        "agronomist": _login(client, "agronomist", pw),
        "manager": _login(client, "manager", pw),
        "viewer": _login(client, "viewer", pw),
    }
