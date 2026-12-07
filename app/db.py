import sqlite3
from contextlib import contextmanager
from pathlib import Path


def connect(path: Path) -> sqlite3.Connection:
  """Autocommit connection; use `tx()` for explicit write transactions."""
  conn = sqlite3.connect(str(path), timeout=15, isolation_level=None, check_same_thread=False)
  conn.row_factory = sqlite3.Row
  conn.execute("PRAGMA journal_mode=WAL")
  conn.execute("PRAGMA foreign_keys=ON")
  conn.execute("PRAGMA synchronous=NORMAL")
  conn.execute("PRAGMA busy_timeout=15000")
  return conn


@contextmanager
def tx(conn: sqlite3.Connection):
  conn.execute("BEGIN IMMEDIATE")
  try:
    yield conn
  except BaseException:
    conn.execute("ROLLBACK")
    raise
  else:
    conn.execute("COMMIT")


def require_fts5() -> None:
  conn = sqlite3.connect(":memory:")
  try:
    ok = conn.execute("SELECT sqlite_compileoption_used('ENABLE_FTS5')").fetchone()[0]
  finally:
    conn.close()
  if not ok:
    raise RuntimeError("This SQLite build lacks FTS5, which full-text search requires")
