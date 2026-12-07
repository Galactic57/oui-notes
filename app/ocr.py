import logging
import os
import shutil
import subprocess

from . import notes, security, storage
from .config import Settings
from .db import tx

log = logging.getLogger("notes.ocr")
MAX_OCR_CHARS = 100_000
OCR_TIMEOUT_SECONDS = 120


class OCRUnavailable(RuntimeError):
  pass


def run_tesseract(path, langs: str) -> str:
  binary = shutil.which("tesseract")
  if binary is None:
    raise OCRUnavailable("tesseract is not installed")
  proc = subprocess.run(
    [binary, str(path), "stdout", "-l", langs],
    capture_output=True,
    timeout=OCR_TIMEOUT_SECONDS,
    env={**os.environ, "OMP_THREAD_LIMIT": "1"},
    check=False,
  )
  if proc.returncode != 0:
    raise RuntimeError(proc.stderr.decode("utf-8", "replace")[:300])
  return proc.stdout.decode("utf-8", "replace")


def process(settings: Settings, username: str, attachment_id: str) -> None:
  conn, paths = storage.open_existing_user_db(settings, username)
  if conn is None:
    return
  try:
    row = conn.execute(
      "SELECT note_id, category, ocr_status FROM attachments WHERE id = ?", (attachment_id,)
    ).fetchone()
    if row is None or row["category"] != "image" or row["ocr_status"] != "pending":
      return
    try:
      text = run_tesseract(security.safe_join(paths.uploads_dir, attachment_id), settings.ocr_langs)
      status = "done"
    except Exception as exc:
      log.warning("OCR failed for %s/%s: %s", username, attachment_id, exc)
      text, status = "", "failed"
    text = " ".join(text.split())[:MAX_OCR_CHARS]
    with tx(conn):
      cur = conn.execute(
        "UPDATE attachments SET ocr_text = ?, ocr_status = ? WHERE id = ?",
        (text, status, attachment_id),
      )
      if cur.rowcount:
        notes.reindex_note(conn, row["note_id"])
  finally:
    conn.close()


def pending_attachment_ids(settings: Settings, username: str) -> list[str]:
  conn, _ = storage.open_existing_user_db(settings, username)
  if conn is None:
    return []
  try:
    return [
      r[0] for r in conn.execute("SELECT id FROM attachments WHERE ocr_status = 'pending'")
    ]
  finally:
    conn.close()
