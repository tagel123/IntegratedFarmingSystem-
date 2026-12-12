"""Authentication (JWT bearer) and role-based authorisation."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from enum import Enum

import bcrypt
import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .config import settings
from .db import engine, one

log = logging.getLogger(__name__)
bearer = HTTPBearer(auto_error=False)


class Role(str, Enum):
    ADMINISTRATOR = "ADMINISTRATOR"
    RESEARCHER = "RESEARCHER"
    AGRONOMIST = "AGRONOMIST"
    FARM_MANAGER = "FARM_MANAGER"
    GENERAL_USER = "GENERAL_USER"


# Permission matrix (documented in docs/api.md)
PERMISSIONS: dict[str, set[Role]] = {
    "read": set(Role),
    "upload": {Role.ADMINISTRATOR, Role.RESEARCHER, Role.AGRONOMIST, Role.FARM_MANAGER},
    "process": {Role.ADMINISTRATOR, Role.RESEARCHER, Role.AGRONOMIST},
    "train_models": {Role.ADMINISTRATOR, Role.RESEARCHER},
    "irrigation_command": {Role.ADMINISTRATOR, Role.FARM_MANAGER},
    "irrigation_configure": {Role.ADMINISTRATOR, Role.FARM_MANAGER, Role.AGRONOMIST},
    "emergency_stop": {Role.ADMINISTRATOR, Role.FARM_MANAGER, Role.AGRONOMIST, Role.RESEARCHER},
    "generate_products": {Role.ADMINISTRATOR, Role.RESEARCHER, Role.AGRONOMIST, Role.FARM_MANAGER},
    "manage_users": {Role.ADMINISTRATOR},
    "ingest_telemetry": {Role.ADMINISTRATOR},
}


def hash_password(pw: str) -> str:
    return bcrypt.hashpw(pw.encode("utf-8"), bcrypt.gensalt(rounds=12)).decode()


def verify_password(pw: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(pw.encode("utf-8"), hashed.encode())
    except ValueError:
        return False


def create_token(user: dict) -> str:
    now = datetime.now(timezone.utc)
    payload = {"sub": str(user["user_id"]), "username": user["username"], "role": user["role"],
               "iat": now, "exp": now + timedelta(minutes=settings.jwt_expiry_minutes)}
    return jwt.encode(payload, settings.jwt_secret, algorithm="HS256")


def decode_token(token: str) -> dict:
    return jwt.decode(token, settings.jwt_secret, algorithms=["HS256"])


def user_from_token(token: str) -> dict | None:
    try:
        payload = decode_token(token)
    except jwt.PyJWTError:
        return None
    with engine.connect() as conn:
        u = one(conn, "SELECT user_id, username, full_name, email, role, organization, is_active FROM system_users WHERE user_id = :i",
                i=int(payload["sub"]))
    if not u or not u["is_active"]:
        return None
    return u


def current_user(request: Request, cred: HTTPAuthorizationCredentials | None = Depends(bearer)) -> dict:
    if cred is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Authentication required", headers={"WWW-Authenticate": "Bearer"})
    user = user_from_token(cred.credentials)
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired token", headers={"WWW-Authenticate": "Bearer"})
    request.state.user = user
    return user


def require(permission: str):
    allowed = PERMISSIONS[permission]

    def dep(request: Request, user: dict = Depends(current_user)) -> dict:
        if Role(user["role"]) not in allowed:
            from .audit import audit
            audit(user, f"permission:{permission}", request.url.path, "DENIED", request=request)
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"Role {user['role']} is not allowed to {permission.replace('_', ' ')}")
        return user

    return dep
