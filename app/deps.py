import hmac
import sqlite3
from dataclasses import dataclass
from datetime import timedelta
from typing import Iterator
from urllib.parse import urlsplit

from fastapi import Depends, HTTPException, Request

from . import authdb, storage
from .config import ADMIN_USERNAME, Settings
from .storage import UserPaths
from .util import parse_iso, utcnow

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
TOUCH_INTERVAL = timedelta(minutes=5)


@dataclass(frozen=True)
class Principal:
  user_id: int
  username: str
  role: str
  session_id: int
  csrf_token: str

  @property
  def is_admin(self) -> bool:
    return self.role == "admin" and self.username == ADMIN_USERNAME


@dataclass
class UserDB:
  conn: sqlite3.Connection
  paths: UserPaths
  username: str


def settings_of(request: Request) -> Settings:
  return request.app.state.settings


def check_origin(request: Request) -> None:
  """Reject browser requests whose Origin does not match the Host they were sent to."""
  origin = request.headers.get("origin")
  if origin is None:
    return
  host = request.headers.get("host", "").lower()
  if origin == "null" or urlsplit(origin).netloc.lower() != host:
    raise HTTPException(403, "Cross-origin request blocked")


def client_ip(request: Request) -> str:
  return request.client.host if request.client else "unknown"


def auth_required(request: Request) -> Principal:
  settings = settings_of(request)
  token = request.cookies.get(settings.cookie_name)
  if not token or len(token) > 200:
    raise HTTPException(401, "Not authenticated")
  conn = authdb.open_auth_db(settings)
  try:
    row = authdb.get_session(conn, token)
    if row is None:
      raise HTTPException(401, "Not authenticated")
    if request.method not in SAFE_METHODS:
      check_origin(request)
      supplied = request.headers.get("x-csrf-token", "")
      if not hmac.compare_digest(supplied.encode(), row["csrf_token"].encode()):
        raise HTTPException(403, "Missing or invalid CSRF token")
    if utcnow() - parse_iso(row["last_seen_at"]) > TOUCH_INTERVAL:
      authdb.touch_session(conn, row["session_id"])
    return Principal(
      user_id=row["user_id"],
      username=row["username"],
      role=row["role"],
      session_id=row["session_id"],
      csrf_token=row["csrf_token"],
    )
  finally:
    conn.close()


def admin_required(principal: Principal = Depends(auth_required)) -> Principal:
  if not principal.is_admin:
    raise HTTPException(403, "Administrator access required")
  return principal


def user_db(request: Request, principal: Principal = Depends(auth_required)) -> Iterator[UserDB]:
  """The caller's own notes database. The username comes from the session, never the client."""
  conn, paths = storage.open_user_db(settings_of(request), principal.username)
  try:
    yield UserDB(conn, paths, principal.username)
  finally:
    conn.close()
