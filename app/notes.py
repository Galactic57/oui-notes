import re
import sqlite3

from .media import StoredFile
from .textutil import extract_tags, extract_urls
from .util import now_iso

MAX_BODY_CHARS = 50_000
MARK_START, MARK_END = "\x02", "\x03"
_WORD_RE = re.compile(r"\w+")


def _marks(count: int) -> str:
  return ",".join("?" * count)


def reindex_note(conn: sqlite3.Connection, note_id: int) -> None:
  row = conn.execute("SELECT body FROM notes WHERE id = ?", (note_id,)).fetchone()
  conn.execute("DELETE FROM search_index WHERE rowid = ?", (note_id,))
  if row is None:
    return
  tags = " ".join(
    r[0] for r in conn.execute("SELECT tag FROM note_tags WHERE note_id = ?", (note_id,))
  )
  files = conn.execute(
    "SELECT original_name, ocr_text FROM attachments WHERE note_id = ? AND kind = 'file'",
    (note_id,),
  ).fetchall()
  conn.execute(
    "INSERT INTO search_index (rowid, body, tags, filenames, ocr) VALUES (?, ?, ?, ?, ?)",
    (
      note_id,
      row["body"],
      tags,
      " ".join(f["original_name"] for f in files),
      "\n".join(f["ocr_text"] for f in files if f["ocr_text"]),
    ),
  )


def insert_note(
  conn: sqlite3.Connection,
  *,
  channel_id: int,
  body: str,
  files: list[StoredFile],
  rule_tags: list[str] = (),
  created_at: str | None = None,
  updated_at: str | None = None,
  pinned: bool = False,
  external_id: str | None = None,
) -> int:
  """Insert a note with tags, attachments and its search row. Caller owns the transaction."""
  now = now_iso()
  created = created_at or now
  cur = conn.execute(
    "INSERT INTO notes (channel_id, body, pinned, created_at, updated_at, external_id) "
    "VALUES (?, ?, ?, ?, ?, ?)",
    (channel_id, body, 1 if pinned else 0, created, updated_at, external_id),
  )
  note_id = cur.lastrowid
  for tag in extract_tags(body):
    conn.execute("INSERT OR IGNORE INTO note_tags VALUES (?, ?, 'body')", (note_id, tag))
  for tag in rule_tags:
    conn.execute("INSERT OR IGNORE INTO note_tags VALUES (?, ?, 'rule')", (note_id, tag))
  for f in files:
    conn.execute(
      "INSERT INTO attachments (id, note_id, original_name, mime, category, size, ocr_status, created_at) "
      "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
      (f.id, note_id, f.original_name, f.mime, f.category, f.size, f.ocr_status, now),
    )
  reindex_note(conn, note_id)
  return note_id


def update_body(conn: sqlite3.Connection, note_id: int, body: str) -> list[str]:
  """Replace the body and body-derived tags. Returns file ids of previews that no longer apply."""
  conn.execute(
    "UPDATE notes SET body = ?, updated_at = ? WHERE id = ?", (body, now_iso(), note_id)
  )
  conn.execute("DELETE FROM note_tags WHERE note_id = ? AND source = 'body'", (note_id,))
  for tag in extract_tags(body):
    conn.execute("INSERT OR IGNORE INTO note_tags VALUES (?, ?, 'body')", (note_id, tag))
  urls = set(extract_urls(body))
  stale_ids: list[str] = []
  for preview in conn.execute(
    "SELECT id, url, image_id FROM link_previews WHERE note_id = ?", (note_id,)
  ).fetchall():
    if preview["url"] not in urls:
      conn.execute("DELETE FROM link_previews WHERE id = ?", (preview["id"],))
      if preview["image_id"]:
        conn.execute("DELETE FROM attachments WHERE id = ?", (preview["image_id"],))
        stale_ids.append(preview["image_id"])
  reindex_note(conn, note_id)
  return stale_ids


def delete_notes(conn: sqlite3.Connection, note_ids: list[int]) -> list[str]:
  """Delete notes (rows, FTS entries). Returns attachment ids whose files must be unlinked."""
  if not note_ids:
    return []
  marks = _marks(len(note_ids))
  file_ids = [
    r[0]
    for r in conn.execute(f"SELECT id FROM attachments WHERE note_id IN ({marks})", note_ids)
  ]
  conn.execute(f"DELETE FROM search_index WHERE rowid IN ({marks})", note_ids)
  conn.execute(f"DELETE FROM notes WHERE id IN ({marks})", note_ids)
  return file_ids


def serialize_notes(conn: sqlite3.Connection, rows) -> list[dict]:
  ids = [r["id"] for r in rows]
  if not ids:
    return []
  marks = _marks(len(ids))
  tags: dict[int, list[dict]] = {}
  for r in conn.execute(
    f"SELECT note_id, tag, source FROM note_tags WHERE note_id IN ({marks}) ORDER BY tag", ids
  ):
    tags.setdefault(r["note_id"], []).append({"tag": r["tag"], "source": r["source"]})
  files: dict[int, list[dict]] = {}
  for r in conn.execute(
    f"SELECT id, note_id, original_name, mime, category, size FROM attachments "
    f"WHERE note_id IN ({marks}) AND kind = 'file' ORDER BY rowid",
    ids,
  ):
    files.setdefault(r["note_id"], []).append({
      "id": r["id"], "name": r["original_name"], "mime": r["mime"],
      "category": r["category"], "size": r["size"],
    })
  previews: dict[int, list[dict]] = {}
  for r in conn.execute(
    f"SELECT note_id, url, title, description, site_name, image_id FROM link_previews "
    f"WHERE note_id IN ({marks}) ORDER BY id",
    ids,
  ):
    previews.setdefault(r["note_id"], []).append({
      "url": r["url"], "title": r["title"], "description": r["description"],
      "site_name": r["site_name"], "image_id": r["image_id"],
    })
  return [
    {
      "id": r["id"],
      "channel_id": r["channel_id"],
      "body": r["body"],
      "pinned": bool(r["pinned"]),
      "created_at": r["created_at"],
      "updated_at": r["updated_at"],
      "tags": tags.get(r["id"], []),
      "attachments": files.get(r["id"], []),
      "previews": previews.get(r["id"], []),
    }
    for r in rows
  ]


def get_note(conn: sqlite3.Connection, note_id: int) -> dict | None:
  row = conn.execute("SELECT * FROM notes WHERE id = ?", (note_id,)).fetchone()
  return serialize_notes(conn, [row])[0] if row else None


def list_notes(
  conn: sqlite3.Connection,
  channel_id: int,
  *,
  limit: int,
  before: int | None = None,
  after: int | None = None,
  around: int | None = None,
) -> dict:
  def anchor(note_id: int):
    row = conn.execute(
      "SELECT created_at, id FROM notes WHERE id = ? AND channel_id = ?", (note_id, channel_id)
    ).fetchone()
    if row is None:
      raise LookupError("Note not found in this channel")
    return row["created_at"], row["id"]

  base = "SELECT * FROM notes WHERE channel_id = ?"
  if around is not None:
    stamp, nid = anchor(around)
    half = max(limit // 2, 1)
    older = conn.execute(
      base + " AND (created_at, id) <= (?, ?) ORDER BY created_at DESC, id DESC LIMIT ?",
      (channel_id, stamp, nid, half + 1),
    ).fetchall()
    newer = conn.execute(
      base + " AND (created_at, id) > (?, ?) ORDER BY created_at, id LIMIT ?",
      (channel_id, stamp, nid, half + 1),
    ).fetchall()
    has_older, has_newer = len(older) > half, len(newer) > half
    rows = list(reversed(older[:half])) + newer[:half]
  elif after is not None:
    stamp, nid = anchor(after)
    fetched = conn.execute(
      base + " AND (created_at, id) > (?, ?) ORDER BY created_at, id LIMIT ?",
      (channel_id, stamp, nid, limit + 1),
    ).fetchall()
    has_older, has_newer = True, len(fetched) > limit
    rows = fetched[:limit]
  else:
    if before is not None:
      stamp, nid = anchor(before)
      fetched = conn.execute(
        base + " AND (created_at, id) < (?, ?) ORDER BY created_at DESC, id DESC LIMIT ?",
        (channel_id, stamp, nid, limit + 1),
      ).fetchall()
      has_newer = True
    else:
      fetched = conn.execute(
        base + " ORDER BY created_at DESC, id DESC LIMIT ?", (channel_id, limit + 1)
      ).fetchall()
      has_newer = False
    has_older = len(fetched) > limit
    rows = list(reversed(fetched[:limit]))
  return {
    "notes": serialize_notes(conn, rows),
    "has_older": has_older,
    "has_newer": has_newer,
  }


def build_fts_query(text: str) -> str | None:
  """Turn free text into a safe prefix query; user input never reaches FTS5 syntax."""
  terms = [t[:64] for t in _WORD_RE.findall(text.lower())][:12]
  if not terms:
    return None
  return " ".join('"' + t.replace('"', '""') + '"*' for t in terms)


_MATCH_LABELS = (("body", 0), ("tag", 1), ("file", 2), ("ocr", 3))


def search_notes(
  conn: sqlite3.Connection, text: str, channel_id: int | None = None, limit: int = 50
) -> list[dict]:
  query = build_fts_query(text)
  if query is None:
    return []
  snippets = ", ".join(
    f"snippet(search_index, {col}, '{MARK_START}', '{MARK_END}', '…', 16) AS s{col}"
    for _, col in _MATCH_LABELS
  )
  sql = (
    f"SELECT n.id, n.channel_id, c.name AS channel_name, n.created_at, {snippets} "
    "FROM search_index JOIN notes n ON n.id = search_index.rowid "
    "JOIN channels c ON c.id = n.channel_id WHERE search_index MATCH ?"
  )
  params: list = [query]
  if channel_id is not None:
    sql += " AND n.channel_id = ?"
    params.append(channel_id)
  sql += " ORDER BY bm25(search_index, 10.0, 8.0, 5.0, 2.0) LIMIT ?"
  params.append(limit)
  results = []
  for row in conn.execute(sql, params):
    label, snippet = "body", row["s0"]
    for name, col in _MATCH_LABELS:
      if MARK_START in row[f"s{col}"]:
        label, snippet = name, row[f"s{col}"]
        break
    results.append({
      "note_id": row["id"],
      "channel_id": row["channel_id"],
      "channel_name": row["channel_name"],
      "created_at": row["created_at"],
      "matched": label,
      "snippet": snippet,
    })
  return results
