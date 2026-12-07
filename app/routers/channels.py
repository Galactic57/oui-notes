import sqlite3

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .. import storage
from ..db import tx
from ..deps import UserDB, user_db
from ..util import clean_text, now_iso

router = APIRouter(prefix="/api/channels", tags=["channels"])
MAX_CHANNELS = 500


class ChannelIn(BaseModel):
  name: str = Field(max_length=200)


class OrderIn(BaseModel):
  ids: list[int] = Field(max_length=MAX_CHANNELS)


def clean_name(value: str) -> str:
  name = " ".join(clean_text(value).split())
  if not 1 <= len(name) <= 100:
    raise HTTPException(400, "Channel names must be 1-100 characters long")
  return name


def _describe(conn: sqlite3.Connection):
  return conn.execute(
    "SELECT c.id, c.name, c.position, "
    "(SELECT COUNT(*) FROM notes n WHERE n.channel_id = c.id) AS note_count, "
    "(SELECT COUNT(*) FROM notes n WHERE n.channel_id = c.id AND n.pinned = 1) AS pinned_count "
    "FROM channels c ORDER BY c.position, c.id"
  ).fetchall()


def channel_or_404(conn: sqlite3.Connection, channel_id: int):
  row = conn.execute("SELECT id, name FROM channels WHERE id = ?", (channel_id,)).fetchone()
  if row is None:
    raise HTTPException(404, "Channel not found")
  return row


@router.get("")
def list_channels(db: UserDB = Depends(user_db)):
  return [dict(r) for r in _describe(db.conn)]


@router.post("", status_code=201)
def create_channel(body: ChannelIn, db: UserDB = Depends(user_db)):
  name = clean_name(body.name)
  try:
    with tx(db.conn):
      if db.conn.execute("SELECT COUNT(*) FROM channels").fetchone()[0] >= MAX_CHANNELS:
        raise HTTPException(400, "Channel limit reached")
      cur = db.conn.execute(
        "INSERT INTO channels (name, position, created_at) "
        "VALUES (?, (SELECT COALESCE(MAX(position), -1) + 1 FROM channels), ?)",
        (name, now_iso()),
      )
  except sqlite3.IntegrityError:
    raise HTTPException(409, "A channel with that name already exists") from None
  return next(dict(r) for r in _describe(db.conn) if r["id"] == cur.lastrowid)


@router.put("/order")
def reorder_channels(body: OrderIn, db: UserDB = Depends(user_db)):
  existing = {r[0] for r in db.conn.execute("SELECT id FROM channels")}
  if set(body.ids) != existing or len(body.ids) != len(existing):
    raise HTTPException(400, "The order must list every channel exactly once")
  with tx(db.conn):
    for position, channel_id in enumerate(body.ids):
      db.conn.execute("UPDATE channels SET position = ? WHERE id = ?", (position, channel_id))
  return {"ok": True}


@router.patch("/{channel_id}")
def rename_channel(channel_id: int, body: ChannelIn, db: UserDB = Depends(user_db)):
  name = clean_name(body.name)
  try:
    with tx(db.conn):
      cur = db.conn.execute("UPDATE channels SET name = ? WHERE id = ?", (name, channel_id))
  except sqlite3.IntegrityError:
    raise HTTPException(409, "A channel with that name already exists") from None
  if cur.rowcount == 0:
    raise HTTPException(404, "Channel not found")
  return {"id": channel_id, "name": name}


@router.delete("/{channel_id}")
def delete_channel(channel_id: int, db: UserDB = Depends(user_db)):
  conn = db.conn
  with tx(conn):
    channel_or_404(conn, channel_id)
    if conn.execute("SELECT COUNT(*) FROM channels").fetchone()[0] <= 1:
      raise HTTPException(400, "You cannot delete your last channel")
    file_ids = [
      r[0]
      for r in conn.execute(
        "SELECT a.id FROM attachments a JOIN notes n ON n.id = a.note_id WHERE n.channel_id = ?",
        (channel_id,),
      )
    ]
    conn.execute(
      "DELETE FROM search_index WHERE rowid IN (SELECT id FROM notes WHERE channel_id = ?)",
      (channel_id,),
    )
    conn.execute(
      "DELETE FROM rules WHERE target_channel_id = ? AND add_tags = '[]'", (channel_id,)
    )
    conn.execute("DELETE FROM channels WHERE id = ?", (channel_id,))
  storage.remove_files(db.paths.uploads_dir, file_ids)
  return {"ok": True}
