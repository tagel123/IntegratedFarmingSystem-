"""Start-up bootstrap: demo users and derived analytical layers (idempotent)."""
from __future__ import annotations

import logging
import os

from sqlalchemy import text

from .core.config import settings
from .core.db import engine, scalar
from .core.security import hash_password

log = logging.getLogger(__name__)

# Demo accounts for the local demonstration only (documented in README). Change or disable
# with CREATE_DEMO_USERS=false in any shared deployment.
DEMO_USERS = [
    ("admin", "ADMINISTRATOR", "System Administrator (demo)"),
    ("researcher", "RESEARCHER", "Remote sensing researcher (demo)"),
    ("agronomist", "AGRONOMIST", "Agronomist (demo)"),
    ("manager", "FARM_MANAGER", "Farm manager (demo)"),
    ("viewer", "GENERAL_USER", "General user (demo)"),
]


def demo_password(username: str) -> str:
    return os.getenv("DEMO_PASSWORD", "demo-pass-2026") if username != "admin" else os.getenv("DEMO_ADMIN_PASSWORD", "admin-pass-2026")


def ensure_demo_users() -> None:
    with engine.begin() as conn:
        for username, role, name in DEMO_USERS:
            exists = conn.execute(text("SELECT 1 FROM system_users WHERE username=:u"), {"u": username}).first()
            if not exists:
                conn.execute(text("""INSERT INTO system_users (username, full_name, password_hash, role, organization)
                                     VALUES (:u, :n, :h, :r, 'Demonstration')"""),
                             {"u": username, "n": name, "h": hash_password(demo_password(username)), "r": role})
                log.info("created demo user %s (%s)", username, role)


def bootstrap_derived() -> dict:
    """Run the analytical pipelines once on a freshly seeded database."""
    from .ml.yield_model import train_all
    from .services.imagery_service import process_image
    from .services.irrigation_service import evaluate
    done = {}
    with engine.connect() as conn:
        n_plots = scalar(conn, "SELECT count(*) FROM agricultural_plots")
        if not n_plots:
            log.warning("database has no plots - load database/seed/03_seed_synthetic.sql first")
            return {"skipped": "no data"}
        pending = [("UAV", r[0]) for r in conn.execute(text("SELECT image_id FROM uav_imagery WHERE status <> 'PROCESSED'"))]
        pending += [("SATELLITE", r[0]) for r in conn.execute(text("SELECT image_id FROM satellite_imagery WHERE status <> 'PROCESSED'"))]
        has_models = scalar(conn, "SELECT count(*) FROM ml_models WHERE is_active")
        has_recs = scalar(conn, "SELECT count(*) FROM irrigation_recommendations")
    for kind, iid in pending:
        try:
            process_image(kind, iid)
        except Exception:  # noqa: BLE001
            log.exception("bootstrap: processing %s %s failed", kind, iid)
    done["images_processed"] = len(pending)
    from .ml.yield_model import latest_artifact
    if not has_models or latest_artifact() is None:
        res = train_all()
        done["models_trained"] = res["version"]
    if not has_recs:
        done["irrigation"] = evaluate()["summary"]
    done["research_schema"] = sync_research_schema()
    log.info("bootstrap complete: %s", done)
    return done


def sync_research_schema() -> dict | None:
    """Refresh the ref/farm/rs/agri/model research tables (database/init/04_research_schema.sql)."""
    try:
        with engine.begin() as conn:
            if not scalar(conn, "SELECT to_regprocedure('public.sync_research_schema()') IS NOT NULL"):
                return None
            counts = {r[0]: r[1] for r in conn.execute(text("SELECT * FROM public.sync_research_schema()"))}
        return counts
    except Exception:  # noqa: BLE001 - never break the app because of the reporting layer
        log.exception("research schema sync failed")
        return None
