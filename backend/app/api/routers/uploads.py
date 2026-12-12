"""/api/uploads"""
from __future__ import annotations

import threading
from datetime import date

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel

from ...core.audit import audit
from ...core.db import get_conn, one, rows
from ...core.security import current_user, require
from ...uploads import service as svc

router = APIRouter(prefix="/api/uploads", tags=["uploads"])


@router.get("/formats", dependencies=[Depends(current_user)])
def formats():
    from ...core.config import settings
    return {"allowed": {k: sorted(v) for k, v in svc.ALLOWED.items()}, "extensions": svc.EXTENSIONS,
            "max_upload_mb": settings.max_upload_mb, "required_columns": svc.REQUIRED,
            "column_aliases": svc.ALIASES}


@router.post("")
async def upload(request: Request, file: UploadFile = File(...), data_type: str = Form(...), user=Depends(require("upload"))):
    try:
        res = await svc.save_upload(file, user, data_type)
    except ValueError as e:
        audit(user, "uploads.create", file.filename, "FAILED", {"error": str(e)}, request)
        raise HTTPException(422, str(e)) from e
    audit(user, "uploads.create", res["dataset_id"], "SUCCESS", {"filename": file.filename, "status": res["status"]}, request)
    return res


@router.get("", dependencies=[Depends(current_user)])
def list_uploads(conn=Depends(get_conn)):
    return rows(conn, """SELECT d.dataset_id, d.original_filename, d.file_format, d.data_type, d.status, d.file_size_bytes, d.crs_detected,
                         d.location_id, d.farm_id, d.plot_id, d.observation_date, d.analysis_type, d.authorize_training, d.uploaded_at,
                         d.processed_at, d.error_message, u.username, d.quality_report->'issues' AS issues, d.quality_report->'warnings' AS warnings,
                         d.is_synthetic
                         FROM uploaded_datasets d LEFT JOIN system_users u USING (user_id) ORDER BY d.uploaded_at DESC""")


@router.get("/{dataset_id}", dependencies=[Depends(current_user)])
def get_upload(dataset_id: str, conn=Depends(get_conn)):
    d = one(conn, "SELECT * FROM uploaded_datasets WHERE dataset_id = CAST(:i AS uuid)", i=dataset_id)
    if not d:
        raise HTTPException(404, "dataset not found")
    d.pop("stored_path", None)
    return d


class ConfirmBody(BaseModel):
    location_id: int | None = None
    farm_id: int | None = None
    plot_id: int | None = None
    data_type: str | None = None
    observation_date: date | None = None
    analysis_type: str | None = None
    authorize_training: bool = False
    is_synthetic: bool = False


@router.post("/{dataset_id}/confirm")
def confirm(dataset_id: str, body: ConfirmBody, request: Request, user=Depends(require("upload"))):
    try:
        aid = svc.confirm_dataset(dataset_id, user, **body.model_dump())
    except KeyError as e:
        raise HTTPException(404, str(e)) from e
    except PermissionError as e:
        audit(user, "uploads.confirm", dataset_id, "DENIED", {"error": str(e)}, request)
        raise HTTPException(403, str(e)) from e
    except ValueError as e:
        raise HTTPException(409, str(e)) from e
    threading.Thread(target=svc.process_dataset, args=(dataset_id, aid), daemon=True).start()
    audit(user, "uploads.confirm", dataset_id, "SUCCESS", {"analysis_id": aid, **body.model_dump(mode="json")}, request)
    return {"dataset_id": dataset_id, "analysis_id": aid, "status": "PROCESSING"}


@router.post("/{dataset_id}/reject")
def reject(dataset_id: str, request: Request, user=Depends(require("upload")), conn=Depends(get_conn)):
    from sqlalchemy import text
    from ...core.db import engine
    with engine.begin() as c:
        n = c.execute(text("""UPDATE uploaded_datasets SET status='REJECTED' WHERE dataset_id = CAST(:i AS uuid)
                              AND status IN ('UPLOADED','VALIDATED','INVALID') AND (user_id = :u OR :admin)"""),
                      {"i": dataset_id, "u": user["user_id"], "admin": user["role"] == "ADMINISTRATOR"}).rowcount
    if not n:
        raise HTTPException(409, "dataset cannot be rejected (not found, not yours, or already processed)")
    audit(user, "uploads.reject", dataset_id, "SUCCESS", None, request)
    return {"dataset_id": dataset_id, "status": "REJECTED"}
