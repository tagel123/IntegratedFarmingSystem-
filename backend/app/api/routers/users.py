"""/api/auth and /api/users"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import text

from ...core.audit import audit
from ...core.db import engine, get_conn, one, rows
from ...core.security import Role, create_token, current_user, hash_password, require, verify_password, PERMISSIONS

auth = APIRouter(prefix="/api/auth", tags=["auth"])
users = APIRouter(prefix="/api/users", tags=["users"])


class LoginBody(BaseModel):
    username: str = Field(..., max_length=64)
    password: str = Field(..., max_length=256)


@auth.post("/login")
def login(body: LoginBody, request: Request):
    with engine.begin() as conn:
        u = one(conn, "SELECT * FROM system_users WHERE username = :u", u=body.username)
        if not u or not u["is_active"] or not verify_password(body.password, u["password_hash"]):
            audit({"user_id": u["user_id"], "username": body.username} if u else None, "auth.login", body.username, "DENIED", None, request)
            raise HTTPException(401, "Invalid username or password")
        conn.execute(text("UPDATE system_users SET last_login = now() WHERE user_id = :i"), {"i": u["user_id"]})
    audit(u, "auth.login", body.username, "SUCCESS", None, request)
    token = create_token(u)
    return {"access_token": token, "token_type": "bearer",
            "user": {k: u[k] for k in ("user_id", "username", "full_name", "email", "role", "organization")},
            "permissions": sorted(p for p, roles in PERMISSIONS.items() if Role(u["role"]) in roles)}


@users.get("/me")
def me(user=Depends(current_user)):
    return {**user, "permissions": sorted(p for p, roles in PERMISSIONS.items() if Role(user["role"]) in roles)}


@users.get("/roles")
def roles():
    return {"roles": [r.value for r in Role], "permissions": {p: sorted(r.value for r in rs) for p, rs in PERMISSIONS.items()}}


@users.get("", dependencies=[Depends(require("manage_users"))])
def list_users(conn=Depends(get_conn)):
    return rows(conn, "SELECT user_id, username, email, full_name, role, organization, is_active, created_at, last_login FROM system_users ORDER BY user_id")


class UserBody(BaseModel):
    username: str = Field(..., pattern=r"^[A-Za-z0-9_.-]{3,64}$")
    password: str = Field(..., min_length=10, max_length=128)
    role: Role
    full_name: str | None = None
    email: str | None = None
    organization: str | None = None


@users.post("")
def create_user(body: UserBody, request: Request, admin=Depends(require("manage_users"))):
    with engine.begin() as conn:
        if one(conn, "SELECT 1 x FROM system_users WHERE username=:u", u=body.username):
            raise HTTPException(409, "username exists")
        uid = conn.execute(text("""INSERT INTO system_users (username, email, full_name, password_hash, role, organization)
                                   VALUES (:u, :e, :n, :h, :r, :o) RETURNING user_id"""),
                           {"u": body.username, "e": body.email, "n": body.full_name, "h": hash_password(body.password), "r": body.role.value,
                            "o": body.organization}).scalar()
    audit(admin, "users.create", body.username, "SUCCESS", {"role": body.role.value}, request)
    return {"user_id": uid, "username": body.username, "role": body.role.value}


class UserPatch(BaseModel):
    role: Role | None = None
    is_active: bool | None = None
    password: str | None = Field(None, min_length=10, max_length=128)


@users.patch("/{user_id}")
def update_user(user_id: int, body: UserPatch, request: Request, admin=Depends(require("manage_users"))):
    sets, p = [], {"i": user_id}
    if body.role:
        sets.append("role = :r")
        p["r"] = body.role.value
    if body.is_active is not None:
        sets.append("is_active = :a")
        p["a"] = body.is_active
    if body.password:
        sets.append("password_hash = :h")
        p["h"] = hash_password(body.password)
    if not sets:
        raise HTTPException(400, "nothing to update")
    with engine.begin() as conn:
        n = conn.execute(text(f"UPDATE system_users SET {', '.join(sets)} WHERE user_id = :i"), p).rowcount
    if not n:
        raise HTTPException(404, "user not found")
    audit(admin, "users.update", str(user_id), "SUCCESS", body.model_dump(exclude={"password"}, mode="json"), request)
    return {"user_id": user_id, "updated": [s.split(" ")[0] for s in sets]}


@users.get("/audit-log", dependencies=[Depends(require("manage_users"))])
def audit_log(limit: int = Query(200, le=2000), conn=Depends(get_conn)):
    return rows(conn, "SELECT * FROM audit_log ORDER BY created_at DESC LIMIT :n", n=limit)
