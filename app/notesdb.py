import sqlite3
from pathlib import Path

from .db import connect, tx
from .util import now_iso

SCHEMA = """
CREATE TABLE channels (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL UNIQUE COLLATE NOCASE,
  position INTEGER NOT NULL DEFAULT 0,
  external_id TEXT UNIQUE,
  created_at TEXT NOT NULL
);
CREATE TABLE notes (
  id INTEGER PRIMARY KEY,
  channel_id INTEGER NOT NULL REFERENCES channels(id) ON DELETE CASCADE,
  body TEXT NOT NULL DEFAULT '',
  pinned INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT,
  external_id TEXT UNIQUE
);
CREATE INDEX idx_notes_channel_time ON notes(channel_id, created_at, id);
CREATE INDEX idx_notes_pinned ON notes(channel_id) WHERE pinned = 1;
CREATE TABLE note_tags (
  note_id INTEGER NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
  tag TEXT NOT NULL,
  source TEXT NOT NULL CHECK (source IN ('body', 'rule')),
  PRIMARY KEY (note_id, tag)
);
CREATE INDEX idx_note_tags_tag ON note_tags(tag);
CREATE TABLE attachments (
  id TEXT PRIMARY KEY,
  note_id INTEGER NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
  kind TEXT NOT NULL DEFAULT 'file' CHECK (kind IN ('file', 'preview')),
  original_name TEXT NOT NULL,
  mime TEXT NOT NULL,
  category TEXT NOT NULL CHECK (category IN ('image', 'pdf', 'audio', 'file')),
  size INTEGER NOT NULL,
  ocr_status TEXT NOT NULL DEFAULT 'none' CHECK (ocr_status IN ('none', 'pending', 'done', 'failed')),
  ocr_text TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL
);
CREATE INDEX idx_attachments_note ON attachments(note_id);
CREATE INDEX idx_attachments_ocr ON attachments(ocr_status) WHERE ocr_status = 'pending';
CREATE TABLE link_previews (
  id INTEGER PRIMARY KEY,
  note_id INTEGER NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
  url TEXT NOT NULL,
  title TEXT NOT NULL DEFAULT '',
  description TEXT NOT NULL DEFAULT '',
  site_name TEXT NOT NULL DEFAULT '',
  image_id TEXT,
  UNIQUE (note_id, url)
);
CREATE TABLE rules (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  position INTEGER NOT NULL DEFAULT 0,
  enabled INTEGER NOT NULL DEFAULT 1,
  cond_type TEXT NOT NULL CHECK (cond_type IN ('keyword', 'regex', 'regex_cs', 'tag', 'domain', 'mime')),
  cond_value TEXT NOT NULL,
  target_channel_id INTEGER REFERENCES channels(id) ON DELETE SET NULL,
  add_tags TEXT NOT NULL DEFAULT '[]'
);
CREATE VIRTUAL TABLE search_index USING fts5(
  body, tags, filenames, ocr,
  tokenize = "unicode61 remove_diacritics 2"
);
"""


def init_schema(conn: sqlite3.Connection) -> None:
  with tx(conn):
    if conn.execute("PRAGMA user_version").fetchone()[0] != 0:
      return
    # Virtual-table DDL contains no semicolons, so splitting on ";\n" is safe here.
    for statement in SCHEMA.strip().split(";\n"):
      if statement.strip():
        conn.execute(statement)
    conn.execute(
      "INSERT INTO channels (name, position, created_at) VALUES ('general', 0, ?)", (now_iso(),)
    )
    conn.execute("PRAGMA user_version = 1")


def open_notes_db(db_path: Path) -> sqlite3.Connection:
  conn = connect(db_path)
  if conn.execute("PRAGMA user_version").fetchone()[0] == 0:
    init_schema(conn)
  return conn
