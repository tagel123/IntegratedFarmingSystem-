"""Background analysis jobs with persisted progress (analysis_history) and WebSocket updates."""
from __future__ import annotations

import json
import logging
import threading
from typing import Callable

from sqlalchemy import text

from .db import engine
from .events import hub

log = logging.getLogger(__name__)


def start_job(analysis_type: str, user: dict | None, target: dict, fn: Callable, parameters: dict | None = None) -> str:
    with engine.begin() as conn:
        aid = str(conn.execute(text("""INSERT INTO analysis_history (user_id, analysis_type, target, parameters, status, message)
                                       VALUES (:u, :t, CAST(:tg AS jsonb), CAST(:p AS jsonb), 'RUNNING', 'started') RETURNING analysis_id"""),
                               {"u": user["user_id"] if user else None, "t": analysis_type, "tg": json.dumps(target),
                                "p": json.dumps(parameters or {})}).scalar())

    def progress(pct: float, msg: str) -> None:
        with engine.begin() as conn:
            conn.execute(text("UPDATE analysis_history SET progress_pct=:p, message=:m WHERE analysis_id=:a"),
                         {"p": min(100, max(0, pct)), "m": msg[:500], "a": aid})
        hub.publish("analysis", "progress", {"analysis_id": aid, "analysis_type": analysis_type, "progress_pct": round(pct, 1), "message": msg})

    def run() -> None:
        try:
            result = fn(progress)
            summary = json.loads(json.dumps(result, default=str)) if result is not None else {}
            if isinstance(summary, dict) and len(json.dumps(summary)) > 200_000:
                summary = {k: v for k, v in summary.items() if not isinstance(v, list)}
            with engine.begin() as conn:
                conn.execute(text("""UPDATE analysis_history SET status='COMPLETED', progress_pct=100, finished_at=now(), message='completed',
                                     result_summary=CAST(:r AS jsonb) WHERE analysis_id=:a"""), {"r": json.dumps(summary), "a": aid})
            hub.publish("analysis", "completed", {"analysis_id": aid, "analysis_type": analysis_type})
            hub.publish("dashboard", "refresh", {"reason": analysis_type})
        except Exception as e:  # noqa: BLE001
            log.exception("job %s failed", analysis_type)
            with engine.begin() as conn:
                conn.execute(text("UPDATE analysis_history SET status='FAILED', finished_at=now(), message=:m WHERE analysis_id=:a"),
                             {"m": str(e)[:500], "a": aid})
            hub.publish("analysis", "failed", {"analysis_id": aid, "analysis_type": analysis_type, "error": str(e)})

    threading.Thread(target=run, name=f"job-{analysis_type}", daemon=True).start()
    return aid
