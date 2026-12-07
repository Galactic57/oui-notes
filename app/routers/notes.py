import sqlite3

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile

from .. import media, notes, rules, security, storage
from ..db import tx
from ..deps import UserDB, settings_of, user_db
from ..textutil import extract_urls
from ..util import clean_text
from .channels import channel_or_404

router = APIRouter(prefix="/api", tags=["notes"])
MAX_FILES_PER_NOTE = 20


class BodyIn(BaseModel):
  body: str = Field(max_length=notes.MAX_BODY_CHARS * 2)


class PinIn(BaseModel):
  pinned: bool


class MoveIn(BaseModel):
  channel_id: int


def clean_body(value: str) -> str:
  body = clean_text(value).replace("\r\n", "\n").strip()
  if len(body) > notes.MAX_BODY_CHARS:
    raise HTTPException(400, f"Notes are limited to {notes.MAX_BODY_CHARS} characters")
  return body


def _note_or_404(conn: sqlite3.Connection, note_id: int):
  row = conn.execute("SELECT * FROM notes WHERE id = ?", (note_id,)).fetchone()
  if row is None:
    raise HTTPException(404, "Note not found")
  return row


@router.get("/channels/{channel_id}/notes")
def list_channel_notes(
  channel_id: int,
  limit: int = Query(50, ge=1, le=100),
  before: int | None = None,
  after: int | None = None,
  around: int | None = None,
  db: UserDB = Depends(user_db),
):
  channel_or_404(db.conn, channel_id)
  try:
    return notes.list_notes(
      db.conn, channel_id, limit=limit, before=before, after=after, around=around
    )
  except LookupError:
    raise HTTPException(404, "Note not found in this channel") from None


@router.get("/channels/{channel_id}/pins")
def list_pins(channel_id: int, db: UserDB = Depends(user_db)):
  channel_or_404(db.conn, channel_id)
  rows = db.conn.execute(
    "SELECT * FROM notes WHERE channel_id = ? AND pinned = 1 ORDER BY created_at DESC, id DESC",
    (channel_id,),
  ).fetchall()
  return notes.serialize_notes(db.conn, rows)


@router.post("/channels/{channel_id}/notes", status_code=201)
async def create_note(
  channel_id: int, request: Request, db: UserDB = Depends(user_db)
):
  """Multipart form: `body`, optional `auto_sort` (0/1) and any number of `files`.

  The form is parsed only after authentication succeeded, so anonymous clients cannot
  make the server buffer uploads.
  """
  async with request.form(max_files=MAX_FILES_PER_NOTE, max_fields=10) as form:
    body = clean_body(str(form.get("body", "")))
    auto_sort = str(form.get("auto_sort", "1")).lower() not in ("0", "false", "no")
    uploads = [v for v in form.getlist("files") if isinstance(v, UploadFile)]
    return await run_in_threadpool(
      _create_note, request, db, channel_id, body, auto_sort, uploads
    )


def _create_note(request, db: UserDB, channel_id: int, body: str, auto_sort: bool, uploads):
  settings = settings_of(request)
  jobs = request.app.state.jobs
  conn = db.conn
  channel_or_404(conn, channel_id)
  stored: list[media.StoredFile] = []
  try:
    for upload in uploads:
      stored.append(
        media.ingest(upload.file, upload.filename, db.paths.uploads_dir, settings.max_upload_bytes)
      )
  except media.UploadRejected as exc:
    storage.remove_files(db.paths.uploads_dir, [f.id for f in stored])
    raise HTTPException(exc.status, str(exc)) from exc
  if not body and not stored:
    raise HTTPException(400, "A note needs some text or at least one file")
  try:
    with tx(conn):
      routing = rules.Routing()
      if auto_sort:
        routing = rules.apply_rules(conn, body, {f.category for f in stored})
      target = routing.channel_id or channel_id
      note_id = notes.insert_note(
        conn, channel_id=target, body=body, files=stored, rule_tags=routing.tags
      )
  except BaseException:
    storage.remove_files(db.paths.uploads_dir, [f.id for f in stored])
    raise
  for f in stored:
    if f.ocr_status == "pending":
      jobs.submit_ocr(db.username, f.id)
  if extract_urls(body):
    jobs.submit_preview(db.username, note_id)
  return {
    "note": notes.get_note(conn, note_id),
    "routed": target != channel_id,
    "channel_id": target,
  }


@router.get("/notes/{note_id}")
def get_note(note_id: int, db: UserDB = Depends(user_db)):
  note = notes.get_note(db.conn, note_id)
  if note is None:
    raise HTTPException(404, "Note not found")
  return note


@router.patch("/notes/{note_id}")
def edit_note(note_id: int, payload: BodyIn, request: Request, db: UserDB = Depends(user_db)):
  body = clean_body(payload.body)
  conn = db.conn
  with tx(conn):
    _note_or_404(conn, note_id)
    has_files = conn.execute(
      "SELECT 1 FROM attachments WHERE note_id = ? AND kind = 'file'", (note_id,)
    ).fetchone()
    if not body and not has_files:
      raise HTTPException(400, "A note needs some text or at least one file")
    stale = notes.update_body(conn, note_id, body)
  storage.remove_files(db.paths.uploads_dir, stale)
  if extract_urls(body):
    request.app.state.jobs.submit_preview(db.username, note_id)
  return notes.get_note(conn, note_id)


@router.post("/notes/{note_id}/pin")
def pin_note(note_id: int, payload: PinIn, db: UserDB = Depends(user_db)):
  with tx(db.conn):
    _note_or_404(db.conn, note_id)
    db.conn.execute("UPDATE notes SET pinned = ? WHERE id = ?", (int(payload.pinned), note_id))
  return notes.get_note(db.conn, note_id)


@router.post("/notes/{note_id}/move")
def move_note(note_id: int, payload: MoveIn, db: UserDB = Depends(user_db)):
  with tx(db.conn):
    _note_or_404(db.conn, note_id)
    channel_or_404(db.conn, payload.channel_id)
    db.conn.execute(
      "UPDATE notes SET channel_id = ? WHERE id = ?", (payload.channel_id, note_id)
    )
  return notes.get_note(db.conn, note_id)


@router.delete("/notes/{note_id}")
def delete_note(note_id: int, db: UserDB = Depends(user_db)):
  with tx(db.conn):
    _note_or_404(db.conn, note_id)
    file_ids = notes.delete_notes(db.conn, [note_id])
  storage.remove_files(db.paths.uploads_dir, file_ids)
  return {"ok": True}


@router.delete("/attachments/{file_id}")
def delete_attachment(file_id: str, db: UserDB = Depends(user_db)):
  if not security.is_file_id(file_id):
    raise HTTPException(404, "Attachment not found")
  conn = db.conn
  note_deleted = False
  with tx(conn):
    row = conn.execute(
      "SELECT a.note_id, n.body FROM attachments a JOIN notes n ON n.id = a.note_id "
      "WHERE a.id = ? AND a.kind = 'file'",
      (file_id,),
    ).fetchone()
    if row is None:
      raise HTTPException(404, "Attachment not found")
    conn.execute("DELETE FROM attachments WHERE id = ?", (file_id,))
    remaining = conn.execute(
      "SELECT 1 FROM attachments WHERE note_id = ? AND kind = 'file'", (row["note_id"],)
    ).fetchone()
    file_ids = [file_id]
    if not row["body"].strip() and not remaining:
      file_ids += notes.delete_notes(conn, [row["note_id"]])
      note_deleted = True
    else:
      notes.reindex_note(conn, row["note_id"])
  storage.remove_files(db.paths.uploads_dir, file_ids)
  return {"ok": True, "note_deleted": note_deleted, "note_id": row["note_id"]}
