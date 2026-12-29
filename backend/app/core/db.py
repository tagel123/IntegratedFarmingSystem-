"""Database engine and small query helpers (SQLAlchemy 2 Core on PostGIS)."""
from __future__ import annotations

import json
import logging
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Iterator

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection

from .config import settings

log = logging.getLogger(__name__)
# search_path is pinned to `public`: the research schemas (ref, farm, rs, agri, model) are always
# schema-qualified, and a database user named like one of them ("agri") would otherwise shadow
# the application's tables through PostgreSQL's default "$user", public search path.
engine = create_engine(settings.database_url, pool_pre_ping=True, pool_size=10, max_overflow=20, future=True,
                       connect_args={"options": "-c search_path=public"})


def get_conn() -> Iterator[Connection]:
    with engine.connect() as conn:
        yield conn


@contextmanager
def tx() -> Iterator[Connection]:
    with engine.begin() as conn:
        yield conn


def _clean(v: Any) -> Any:
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    return v


def rows(conn: Connection, sql: str, **params) -> list[dict]:
    res = conn.execute(text(sql), params)
    return [{k: _clean(v) for k, v in r._mapping.items()} for r in res]


def one(conn: Connection, sql: str, **params) -> dict | None:
    r = rows(conn, sql, **params)
    return r[0] if r else None


def scalar(conn: Connection, sql: str, **params):
    return conn.execute(text(sql), params).scalar()


def feature_collection(conn: Connection, sql: str, geom_col: str = "geom", **params) -> dict:
    """Run a query that returns a geometry column and build GeoJSON (WGS 84)."""
    wrapped = f"""SELECT ST_AsGeoJSON(q.{geom_col}, 7)::json AS __geom, to_jsonb(q) - '{geom_col}' AS __props
                  FROM ({sql}) q"""
    feats = []
    for r in conn.execute(text(wrapped), params):
        props = r.__props or {}
        feats.append({"type": "Feature", "geometry": r.__geom, "properties": props})
    return {"type": "FeatureCollection", "features": feats}


def dumps(o: Any) -> str:
    return json.dumps(o, default=_clean)
