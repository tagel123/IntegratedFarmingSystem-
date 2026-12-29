"""Runtime configuration from environment variables (12-factor)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _bool(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


ROOT = Path(__file__).resolve().parents[3]


def _database_url() -> str:
    """Accept plain postgres:// URLs (Render, Heroku-style) and use the psycopg 3 driver."""
    # Prefer a direct (non-pooled) URL when a provider offers both (Neon / Vercel Postgres integration):
    # the API keeps its own connection pool and uses prepared statements.
    url = (os.getenv("DATABASE_URL_UNPOOLED") or os.getenv("POSTGRES_URL_NON_POOLING") or os.getenv("DATABASE_URL")
           or os.getenv("POSTGRES_URL") or "postgresql+psycopg://agri:agri@localhost:5432/agri")
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


@dataclass(frozen=True)
class Settings:
    database_url: str = field(default_factory=_database_url)
    data_dir: Path = Path(os.getenv("DATA_DIR", str(ROOT / "data")))
    runtime_dir: Path = Path(os.getenv("RUNTIME_DIR", str(ROOT / "backend" / "runtime")))
    jwt_secret: str = os.getenv("JWT_SECRET", "change-me-in-production-please-32+chars")
    jwt_expiry_minutes: int = int(os.getenv("JWT_EXPIRY_MINUTES", "720"))
    cors_origins: list[str] = field(default_factory=lambda: os.getenv(
        "CORS_ORIGINS", "http://localhost:5173,http://localhost:8080,http://127.0.0.1:5173").split(","))
    mqtt_host: str = os.getenv("MQTT_HOST", "")
    mqtt_port: int = int(os.getenv("MQTT_PORT", "1883"))
    mqtt_topic: str = os.getenv("MQTT_TOPIC", "agri/+/+/telemetry")
    simulator_mode: str = os.getenv("SIMULATOR_MODE", "off")  # off | inprocess
    simulator_interval_s: float = float(os.getenv("SIMULATOR_INTERVAL_S", "60"))
    bootstrap_on_start: bool = _bool("BOOTSTRAP_ON_START", True)
    create_demo_users: bool = _bool("CREATE_DEMO_USERS", True)
    max_upload_mb: int = int(os.getenv("MAX_UPLOAD_MB", "200"))
    hardware_actuation_enabled: bool = _bool("HARDWARE_ACTUATION_ENABLED", False)
    recompute_interval_s: float = float(os.getenv("RECOMPUTE_INTERVAL_S", "300"))
    log_level: str = os.getenv("LOG_LEVEL", "INFO")
    # built React app to serve from the API (single-service deployments such as Render)
    frontend_dist: str = os.getenv("FRONTEND_DIST", "")

    @property
    def uploads_dir(self) -> Path:
        return self.runtime_dir / "uploads"

    @property
    def products_dir(self) -> Path:
        return self.runtime_dir / "products"

    @property
    def models_dir(self) -> Path:
        return self.runtime_dir / "models"

    def resolve_data_path(self, rel: str) -> Path:
        p = Path(rel)
        if p.is_absolute():
            return p
        for base in (self.data_dir, self.runtime_dir):
            cand = (base / p).resolve()
            if cand.exists():
                return cand
        return (self.data_dir / p).resolve()


settings = Settings()
for d in (settings.uploads_dir, settings.products_dir, settings.models_dir):
    d.mkdir(parents=True, exist_ok=True)
