"""FastAPI application: Integrated Smart Precision Agriculture Information System."""
from __future__ import annotations

import asyncio
import logging
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .api.routers import irrigation, monitoring, products, remote_sensing, spatial, uploads, users, ws, yield_
from .core.config import settings
from .core.db import engine, scalar
from .core.events import hub

logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("app")
STATE = {"bootstrap": "pending", "stop": threading.Event()}


async def periodic(name: str, interval: float, fn) -> None:
    while not STATE["stop"].is_set():
        try:
            await asyncio.to_thread(fn)
        except Exception:  # noqa: BLE001
            log.exception("periodic task %s failed", name)
        await asyncio.sleep(interval)


@asynccontextmanager
async def lifespan(app: FastAPI):
    from .bootstrap import bootstrap_derived, ensure_demo_users, sync_research_schema
    from .control.controller import auto_controller_tick, complete_due_events
    from .ingestion.service import mqtt_ingestor
    from .services.irrigation_service import evaluate

    hub.loop = asyncio.get_running_loop()
    if settings.create_demo_users:
        await asyncio.to_thread(ensure_demo_users)
    tasks = []

    async def boot():
        STATE["bootstrap"] = "running"
        try:
            if settings.bootstrap_on_start:
                STATE["bootstrap_result"] = await asyncio.to_thread(bootstrap_derived)
            STATE["bootstrap"] = "done"
        except Exception as e:  # noqa: BLE001
            log.exception("bootstrap failed")
            STATE["bootstrap"] = f"failed: {e}"
        hub.publish("dashboard", "refresh", {"reason": "bootstrap"})
        tasks.append(asyncio.create_task(periodic("complete_events", 5, complete_due_events)))
        tasks.append(asyncio.create_task(periodic("auto_controller", 30, auto_controller_tick)))
        tasks.append(asyncio.create_task(periodic("irrigation_engine", settings.recompute_interval_s, lambda: evaluate())))
        tasks.append(asyncio.create_task(periodic("research_schema_sync", settings.recompute_interval_s, sync_research_schema)))

    tasks.append(asyncio.create_task(boot()))
    mqtt_ingestor.start()
    if settings.simulator_mode == "inprocess":
        from .ingestion.simulator import run_inprocess
        threading.Thread(target=run_inprocess, args=(STATE["stop"], settings.simulator_interval_s), daemon=True, name="simulator").start()
    yield
    STATE["stop"].set()
    mqtt_ingestor.stop()
    for t in tasks:
        t.cancel()


app = FastAPI(
    title="SSGI Integrated Smart Precision Agriculture Information System",
    version="1.0.0",
    description=("Spatial farm management, soil & environmental monitoring, demand-based irrigation, remote sensing and wheat yield "
                 "forecasting for Bishoftu, Ambo and Asella Agricultural Research Center. Demonstration data are SYNTHETIC; "
                 "irrigation commands are SIMULATED."),
    lifespan=lifespan,
)
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_credentials=True, allow_methods=["*"], allow_headers=["*"])


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    log.exception("unhandled error on %s", request.url.path)
    return JSONResponse(status_code=500, content={"detail": "Internal server error", "type": type(exc).__name__})


for r in (users.auth, users.users, spatial.locations, spatial.farms, spatial.plots, spatial.soil, spatial.analytics, monitoring.sensors,
          monitoring.weather, irrigation.router, remote_sensing.imagery, remote_sensing.spectral, remote_sensing.vi, remote_sensing.texture,
          yield_.router, uploads.router, products.router, ws.router):
    app.include_router(r)


def _mount_frontend() -> None:
    """Serve the built dashboard from the API when FRONTEND_DIST is set (SPA fallback to index.html)."""
    from pathlib import Path

    from fastapi.responses import FileResponse
    from fastapi.staticfiles import StaticFiles
    dist = Path(settings.frontend_dist) if settings.frontend_dist else None
    if not dist or not (dist / "index.html").is_file():
        return
    root = dist.resolve()
    if (dist / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa(full_path: str):
        if full_path.startswith(("api/", "ws/", "docs", "redoc", "openapi.json")):
            return JSONResponse(status_code=404, content={"detail": "Not Found"})
        candidate = (root / full_path).resolve()
        if full_path and candidate.is_file() and root in candidate.parents:
            return FileResponse(candidate)
        return FileResponse(root / "index.html")


@app.get("/api/health", tags=["system"])
def health():
    from .ingestion.service import mqtt_ingestor
    try:
        with engine.connect() as conn:
            pg = scalar(conn, "SELECT postgis_version()")
            latest = scalar(conn, "SELECT max(observed_at) FROM soil_moisture_observations")
        db = "ok"
    except Exception as e:  # noqa: BLE001
        pg, latest, db = None, None, f"error: {e}"
    return {"status": "ok" if db == "ok" else "degraded", "database": db, "postgis": pg, "bootstrap": STATE["bootstrap"],
            "latest_observation": latest, "mqtt": mqtt_ingestor.status(), "simulator_mode": settings.simulator_mode,
            "hardware_actuation_enabled": settings.hardware_actuation_enabled,
            "data_notice": "Demonstration data are SYNTHETIC; irrigation actuation is SIMULATED."}


_mount_frontend()  # must stay last: its catch-all route goes after every API route
