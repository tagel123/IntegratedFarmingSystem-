"""Audit logging of security-relevant actions."""
from __future__ import annotations

import json
import logging

from fastapi import Request
from sqlalchemy import text

from .db import engine

log = logging.getLogger("audit")


def audit(user: dict | None, action: str, resource: str | None, outcome: str = "SUCCESS",
          details: dict | None = None, request: Request | None = None) -> None:
    ip = request.client.host if request is not None and request.client else None
    try:
        with engine.begin() as conn:
            conn.execute(text("""INSERT INTO audit_log (user_id, username, action, resource, outcome, ip_address, details)
                                 VALUES (:u, :n, :a, :r, :o, :ip, CAST(:d AS jsonb))"""),
                         {"u": user["user_id"] if user else None, "n": user["username"] if user else None,
                          "a": action, "r": resource, "o": outcome, "ip": ip, "d": json.dumps(details or {}, default=str)})
    except Exception:  # noqa: BLE001 - auditing must never break the request
        log.exception("audit write failed")
    log.info("audit %s %s %s %s", user["username"] if user else "-", action, resource, outcome)
