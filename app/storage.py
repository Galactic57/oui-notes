import os
import shutil
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from . import security
from .config import Settings
from .db import connect
from .notesdb import open_notes_db
from .util import utcnow


@dataclass(frozen=True)
class UserPaths:
  root: Path
  notes_dir: Path
  db_path: Path
  uploads_dir: Path


def get_paths(settings: Settings, username: str) -> UserPaths:
  root = security.user_root(settings.storage_root, username)
  notes_dir = security.safe_join(root, "notes")
  return UserPaths(
    root=root,
    notes_dir=notes_dir,
    db_path=security.safe_join(notes_dir, "notes.db"),
    uploads_dir=security.safe_join(notes_dir, "uploads"),
  )


def init_system(settings: Settings) -> None:
  settings.system_dir.mkdir(parents=True, exist_ok=True)
  tmp = temp_dir(settings)
  shutil.rmtree(tmp, ignore_errors=True)
  tmp.mkdir(parents=True, exist_ok=True)
  (settings.system_dir / "archive").mkdir(exist_ok=True)


def temp_dir(settings: Settings) -> Path:
  return settings.system_dir / "tmp"


def provision_user(settings: Settings, username: str) -> UserPaths:
  paths = get_paths(settings, username)
  paths.uploads_dir.mkdir(parents=True, exist_ok=True)
  conn = open_notes_db(paths.db_path)
  conn.close()
  return paths


def open_user_db(settings: Settings, username: str) -> tuple[sqlite3.Connection, UserPaths]:
  """Open (and lazily provision) the logged-in user's own database."""
  paths = get_paths(settings, username)
  paths.uploads_dir.mkdir(parents=True, exist_ok=True)
  return open_notes_db(paths.db_path), paths


def open_existing_user_db(settings: Settings, username: str):
  """Background jobs must never resurrect a deleted user's folder."""
  paths = get_paths(settings, username)
  if not paths.db_path.is_file():
    return None, paths
  return connect(paths.db_path), paths


def disk_usage(path: Path) -> int:
  total = 0
  stack = [path]
  while stack:
    current = stack.pop()
    try:
      with os.scandir(current) as entries:
        for entry in entries:
          if entry.is_symlink():
            continue
          if entry.is_dir(follow_symlinks=False):
            stack.append(Path(entry.path))
          elif entry.is_file(follow_symlinks=False):
            total += entry.stat(follow_symlinks=False).st_size
    except OSError:
      continue
  return total


def user_stats(settings: Settings, username: str) -> dict:
  paths = get_paths(settings, username)
  notes = attachments = 0
  if paths.db_path.is_file():
    conn = connect(paths.db_path)
    try:
      notes = conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0]
      attachments = conn.execute(
        "SELECT COUNT(*) FROM attachments WHERE kind = 'file'"
      ).fetchone()[0]
    except sqlite3.DatabaseError:
      pass
    finally:
      conn.close()
  return {
    "note_count": notes,
    "attachment_count": attachments,
    "disk_bytes": disk_usage(paths.notes_dir) if paths.notes_dir.is_dir() else 0,
  }


def remove_user_data(settings: Settings, username: str, purge: bool) -> str | None:
  """Purge the folder, or move it to _system/archive so a re-created account starts clean."""
  paths = get_paths(settings, username)
  if not paths.root.exists():
    return None
  if purge:
    shutil.rmtree(paths.root)
    return None
  stamp = utcnow().strftime("%Y%m%dT%H%M%SZ")
  target = security.safe_join(settings.system_dir / "archive", f"{username}-{stamp}")
  shutil.move(str(paths.root), str(target))
  return target.name


def remove_files(uploads_dir: Path, file_ids) -> None:
  for file_id in file_ids:
    if not security.is_file_id(file_id):
      continue
    try:
      security.safe_join(uploads_dir, file_id).unlink(missing_ok=True)
    except (OSError, security.PathTraversal):
      continue
