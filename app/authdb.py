import sqlite3
from datetime import timedelta

from . import security
from .config import ADMIN_USERNAME, PLACEHOLDER_PASSWORDS, Settings
from .db import connect, tx
from .util import now_iso, to_iso, utcnow

SCHEMA = """
CREATE TABLE users (
  id INTEGER PRIMARY KEY,
  username TEXT NOT NULL UNIQUE,
  password_hash TEXT NOT NULL,
  role TEXT NOT NULL DEFAULT 'user' CHECK (role IN ('admin', 'user')),
  is_active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  last_login_at TEXT
);
CREATE UNIQUE INDEX one_admin ON users(role) WHERE role = 'admin';
CREATE TABLE sessions (
  id INTEGER PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  token_hash TEXT NOT NULL UNIQUE,
  csrf_token TEXT NOT NULL,
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  last_seen_at TEXT NOT NULL,
  ip TEXT NOT NULL DEFAULT '',
  user_agent TEXT NOT NULL DEFAULT ''
);
CREATE INDEX idx_sessions_user ON sessions(user_id);
CREATE INDEX idx_sessions_expires ON sessions(expires_at);
"""


def open_auth_db(settings: Settings) -> sqlite3.Connection:
  conn = connect(settings.auth_db_path)
  if conn.execute("PRAGMA user_version").fetchone()[0] == 0:
    with tx(conn):
      if conn.execute("PRAGMA user_version").fetchone()[0] == 0:
        for statement in SCHEMA.strip().split(";\n"):
          if statement.strip():
            conn.execute(statement)
        conn.execute("PRAGMA user_version = 1")
  return conn


def bootstrap_admin(settings: Settings) -> bool:
  """Create the `oui` admin if no admin exists. Returns True when created."""
  conn = open_auth_db(settings)
  try:
    if conn.execute("SELECT 1 FROM users WHERE role = 'admin'").fetchone():
      return False
    password = settings.admin_initial_password
    if password.strip().lower() in PLACEHOLDER_PASSWORDS:
      raise RuntimeError(
        "No admin account exists yet: set ADMIN_INITIAL_PASSWORD in .env to a real password"
      )
    try:
      security.validate_password(password, settings.min_password_length)
    except security.WeakPassword as exc:
      raise RuntimeError(f"ADMIN_INITIAL_PASSWORD is not acceptable: {exc}") from exc
    with tx(conn):
      conn.execute(
        "INSERT INTO users (username, password_hash, role, created_at) VALUES (?, ?, 'admin', ?)",
        (ADMIN_USERNAME, security.hash_password(password), now_iso()),
      )
    return True
  finally:
    conn.close()


def get_user_by_name(conn, username: str):
  return conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()


def get_user(conn, user_id: int):
  return conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()


def list_users(conn):
  return conn.execute("SELECT * FROM users ORDER BY username").fetchall()


def create_user(conn, username: str, password_hash: str) -> int:
  with tx(conn):
    cur = conn.execute(
      "INSERT INTO users (username, password_hash, role, created_at) VALUES (?, ?, 'user', ?)",
      (username, password_hash, now_iso()),
    )
  return cur.lastrowid


def set_password(conn, user_id: int, password_hash: str) -> None:
  with tx(conn):
    conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (password_hash, user_id))


def set_active(conn, user_id: int, active: bool) -> None:
  with tx(conn):
    conn.execute("UPDATE users SET is_active = ? WHERE id = ?", (1 if active else 0, user_id))
    if not active:
      conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))


def delete_user(conn, user_id: int) -> None:
  with tx(conn):
    conn.execute("DELETE FROM users WHERE id = ?", (user_id,))


def touch_login(conn, user_id: int) -> None:
  with tx(conn):
    conn.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (now_iso(), user_id))


def create_session(conn, settings: Settings, user_id: int, ip: str, user_agent: str):
  token = security.new_token()
  csrf = security.new_token()
  now = utcnow()
  with tx(conn):
    conn.execute("DELETE FROM sessions WHERE expires_at < ?", (to_iso(now),))
    conn.execute(
      "INSERT INTO sessions (user_id, token_hash, csrf_token, created_at, expires_at, "
      "last_seen_at, ip, user_agent) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
      (
        user_id,
        security.hash_token(token),
        csrf,
        to_iso(now),
        to_iso(now + timedelta(seconds=settings.session_ttl_seconds)),
        to_iso(now),
        ip[:64],
        user_agent[:300],
      ),
    )
  return token, csrf


def get_session(conn, token: str):
  """Return the joined session+user row for a live session, else None."""
  return conn.execute(
    "SELECT s.id AS session_id, s.csrf_token, s.expires_at, s.last_seen_at, "
    "u.id AS user_id, u.username, u.role, u.is_active "
    "FROM sessions s JOIN users u ON u.id = s.user_id "
    "WHERE s.token_hash = ? AND s.expires_at > ? AND u.is_active = 1",
    (security.hash_token(token), now_iso()),
  ).fetchone()


def touch_session(conn, session_id: int) -> None:
  with tx(conn):
    conn.execute("UPDATE sessions SET last_seen_at = ? WHERE id = ?", (now_iso(), session_id))


def list_sessions(conn, user_id: int):
  return conn.execute(
    "SELECT id, created_at, expires_at, last_seen_at, ip, user_agent FROM sessions "
    "WHERE user_id = ? AND expires_at > ? ORDER BY last_seen_at DESC",
    (user_id, now_iso()),
  ).fetchall()


def delete_session(conn, session_id: int, user_id: int) -> bool:
  with tx(conn):
    cur = conn.execute("DELETE FROM sessions WHERE id = ? AND user_id = ?", (session_id, user_id))
  return cur.rowcount > 0


def delete_user_sessions(conn, user_id: int, keep_session_id: int | None = None) -> None:
  with tx(conn):
    conn.execute(
      "DELETE FROM sessions WHERE user_id = ? AND id IS NOT ?", (user_id, keep_session_id)
    )
