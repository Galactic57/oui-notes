import logging
import sqlite3

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from .. import authdb, security, storage
from ..deps import admin_required, settings_of

log = logging.getLogger("notes.admin")
router = APIRouter(
  prefix="/api/admin", tags=["admin"], dependencies=[Depends(admin_required)]
)


class NewUserIn(BaseModel):
  username: str = Field(max_length=64)
  password: str = Field(max_length=1024)


class ResetPasswordIn(BaseModel):
  password: str = Field(max_length=1024)


class EnabledIn(BaseModel):
  enabled: bool


def _check_password(request: Request, password: str) -> str:
  try:
    security.validate_password(password, settings_of(request).min_password_length)
  except security.WeakPassword as exc:
    raise HTTPException(400, str(exc)) from exc
  return security.hash_password(password)


def _target(conn: sqlite3.Connection, username: str):
  try:
    security.validate_username(username)
  except security.InvalidUsername as exc:
    raise HTTPException(400, str(exc)) from exc
  user = authdb.get_user_by_name(conn, username)
  if user is None:
    raise HTTPException(404, "User not found")
  return user


def _refuse_admin(user) -> None:
  if user["role"] == "admin":
    raise HTTPException(400, "The administrator account cannot be disabled or deleted")


def _describe(settings, user) -> dict:
  return {
    "username": user["username"],
    "role": user["role"],
    "is_active": bool(user["is_active"]),
    "created_at": user["created_at"],
    "last_login_at": user["last_login_at"],
    **storage.user_stats(settings, user["username"]),
  }


@router.get("/users")
def list_users(request: Request):
  settings = settings_of(request)
  conn = authdb.open_auth_db(settings)
  try:
    users = [_describe(settings, u) for u in authdb.list_users(conn)]
  finally:
    conn.close()
  return {"users": users, "total_disk_bytes": sum(u["disk_bytes"] for u in users)}


@router.post("/users", status_code=201)
def create_user(body: NewUserIn, request: Request):
  settings = settings_of(request)
  username = body.username
  try:
    security.validate_username(username)
  except security.InvalidUsername as exc:
    raise HTTPException(400, str(exc)) from exc
  password_hash = _check_password(request, body.password)
  conn = authdb.open_auth_db(settings)
  try:
    if authdb.get_user_by_name(conn, username):
      raise HTTPException(409, "That username is already taken")
    storage.provision_user(settings, username)
    authdb.create_user(conn, username, password_hash)
    return _describe(settings, authdb.get_user_by_name(conn, username))
  finally:
    conn.close()


@router.post("/users/{username}/password")
def reset_password(username: str, body: ResetPasswordIn, request: Request):
  password_hash = _check_password(request, body.password)
  conn = authdb.open_auth_db(settings_of(request))
  try:
    user = _target(conn, username)
    authdb.set_password(conn, user["id"], password_hash)
    authdb.delete_user_sessions(conn, user["id"])
  finally:
    conn.close()
  return {"ok": True}


@router.post("/users/{username}/enabled")
def set_enabled(username: str, body: EnabledIn, request: Request):
  conn = authdb.open_auth_db(settings_of(request))
  try:
    user = _target(conn, username)
    _refuse_admin(user)
    authdb.set_active(conn, user["id"], body.enabled)
  finally:
    conn.close()
  return {"ok": True, "is_active": body.enabled}


@router.delete("/users/{username}")
def delete_user(
  username: str,
  request: Request,
  confirm: str = Query("", max_length=64),
  purge: bool = Query(False),
):
  settings = settings_of(request)
  conn = authdb.open_auth_db(settings)
  try:
    user = _target(conn, username)
    _refuse_admin(user)
    if confirm != username:
      raise HTTPException(400, "Type the username to confirm deletion")
    authdb.delete_user(conn, user["id"])
  finally:
    conn.close()
  archived_as = None
  try:
    archived_as = storage.remove_user_data(settings, username, purge)
  except OSError:
    log.exception("Could not remove data for deleted user %s", username)
    raise HTTPException(500, "Account deleted, but its folder could not be removed") from None
  return {"ok": True, "purged": purge, "archived_as": archived_as}
