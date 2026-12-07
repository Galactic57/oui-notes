from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from .. import authdb, security
from ..config import ADMIN_USERNAME
from ..deps import Principal, auth_required, check_origin, client_ip, settings_of

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginIn(BaseModel):
  username: str = Field(max_length=64)
  password: str = Field(max_length=1024)


class PasswordIn(BaseModel):
  current_password: str = Field(max_length=1024)
  new_password: str = Field(max_length=1024)


def me_payload(principal: Principal) -> dict:
  return {
    "username": principal.username,
    "role": principal.role,
    "is_admin": principal.is_admin,
    "csrf_token": principal.csrf_token,
  }


def _set_cookie(response: Response, request: Request, token: str) -> None:
  settings = settings_of(request)
  response.set_cookie(
    settings.cookie_name,
    token,
    max_age=settings.session_ttl_seconds,
    path="/",
    httponly=True,
    secure=settings.cookie_secure,
    samesite="strict",
  )


def _clear_cookie(response: Response, request: Request) -> None:
  settings = settings_of(request)
  response.delete_cookie(
    settings.cookie_name, path="/", httponly=True, secure=settings.cookie_secure, samesite="strict"
  )


@router.post("/login")
def login(body: LoginIn, request: Request, response: Response):
  check_origin(request)
  settings = settings_of(request)
  ip = client_ip(request)
  username = body.username.strip().lower()
  user_key, ip_key = f"u:{ip}:{username}", f"ip:{ip}"
  state = request.app.state
  wait = max(state.login_user_limiter.retry_after(user_key), state.login_ip_limiter.retry_after(ip_key))
  if wait:
    raise HTTPException(429, "Too many failed attempts. Try again later.", headers={"Retry-After": str(wait)})

  conn = authdb.open_auth_db(settings)
  try:
    user = authdb.get_user_by_name(conn, username) if security.USERNAME_RE.fullmatch(username) else None
    if user is None:
      security.burn_password_check(body.password)
      valid = False
    else:
      valid = security.verify_password(user["password_hash"], body.password)
    if not valid:
      state.login_user_limiter.record(user_key)
      state.login_ip_limiter.record(ip_key)
      raise HTTPException(401, "Invalid username or password")
    if not user["is_active"]:
      raise HTTPException(403, "This account is disabled")
    state.login_user_limiter.reset(user_key)
    if security.needs_rehash(user["password_hash"]):
      authdb.set_password(conn, user["id"], security.hash_password(body.password))
    token, csrf = authdb.create_session(
      conn, settings, user["id"], ip, request.headers.get("user-agent", "")
    )
    authdb.touch_login(conn, user["id"])
  finally:
    conn.close()
  _set_cookie(response, request, token)
  return {
    "username": user["username"],
    "role": user["role"],
    "is_admin": user["role"] == "admin" and user["username"] == ADMIN_USERNAME,
    "csrf_token": csrf,
  }


@router.get("/me")
def me(principal: Principal = Depends(auth_required)):
  return me_payload(principal)


@router.post("/logout")
def logout(request: Request, response: Response, principal: Principal = Depends(auth_required)):
  conn = authdb.open_auth_db(settings_of(request))
  try:
    authdb.delete_session(conn, principal.session_id, principal.user_id)
  finally:
    conn.close()
  _clear_cookie(response, request)
  return {"ok": True}


@router.post("/password")
def change_password(body: PasswordIn, request: Request, principal: Principal = Depends(auth_required)):
  settings = settings_of(request)
  limiter = request.app.state.login_user_limiter
  key = f"pw:{principal.user_id}"
  wait = limiter.retry_after(key)
  if wait:
    raise HTTPException(429, "Too many failed attempts. Try again later.", headers={"Retry-After": str(wait)})
  conn = authdb.open_auth_db(settings)
  try:
    user = authdb.get_user(conn, principal.user_id)
    if not security.verify_password(user["password_hash"], body.current_password):
      limiter.record(key)
      raise HTTPException(403, "Current password is incorrect")
    try:
      security.validate_password(body.new_password, settings.min_password_length)
    except security.WeakPassword as exc:
      raise HTTPException(400, str(exc)) from exc
    authdb.set_password(conn, user["id"], security.hash_password(body.new_password))
    authdb.delete_user_sessions(conn, user["id"], keep_session_id=principal.session_id)
  finally:
    conn.close()
  limiter.reset(key)
  return {"ok": True}


@router.get("/sessions")
def sessions(request: Request, principal: Principal = Depends(auth_required)):
  conn = authdb.open_auth_db(settings_of(request))
  try:
    rows = authdb.list_sessions(conn, principal.user_id)
  finally:
    conn.close()
  return [{**dict(r), "current": r["id"] == principal.session_id} for r in rows]


@router.post("/sessions/revoke-others")
def revoke_others(request: Request, principal: Principal = Depends(auth_required)):
  conn = authdb.open_auth_db(settings_of(request))
  try:
    authdb.delete_user_sessions(conn, principal.user_id, keep_session_id=principal.session_id)
  finally:
    conn.close()
  return {"ok": True}


@router.delete("/sessions/{session_id}")
def revoke_session(
  session_id: int, request: Request, response: Response, principal: Principal = Depends(auth_required)
):
  conn = authdb.open_auth_db(settings_of(request))
  try:
    if not authdb.delete_session(conn, session_id, principal.user_id):
      raise HTTPException(404, "Session not found")
  finally:
    conn.close()
  if session_id == principal.session_id:
    _clear_cookie(response, request)
  return {"ok": True}
