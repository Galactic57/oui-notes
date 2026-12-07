"""Import a DiscordChatExporter ZIP (JSON format, `--media` downloaded).

Archive members are never written to disk under their archive names: JSON is parsed in
memory and attachments are streamed through `media.ingest`, which applies the same
magic-byte policy and EXIF stripping as a normal upload and stores them under UUIDs.
"""
import json
import logging
import posixpath
import re
import sqlite3
import zipfile
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote

from . import media, notes, storage
from .db import tx
from .util import clean_text, now_iso, to_iso

log = logging.getLogger("notes.import")
MAX_ENTRIES = 50_000
MAX_JSON_BYTES = 128 * 1024 * 1024
ZIP_EXPANSION_LIMIT = 4
MAX_WARNINGS = 25
IMPORTABLE_TYPES = {"Default", "Reply"}
_REMOTE_RE = re.compile(r"^[a-z][a-z0-9+.-]*://", re.IGNORECASE)
_DRIVE_RE = re.compile(r"^[A-Za-z]:")


class ImportFailure(Exception):
  def __init__(self, message: str, status: int = 400):
    super().__init__(message)
    self.status = status


class _Report:
  def __init__(self):
    self.counts = {
      "channels_created": 0,
      "channels_reused": 0,
      "messages_imported": 0,
      "messages_duplicate": 0,
      "messages_skipped": 0,
      "attachments_imported": 0,
      "attachments_skipped": 0,
    }
    self.warnings: list[str] = []
    self.dropped_warnings = 0

  def warn(self, message: str) -> None:
    if len(self.warnings) < MAX_WARNINGS:
      self.warnings.append(message)
    else:
      self.dropped_warnings += 1

  def as_dict(self) -> dict:
    return {**self.counts, "warnings": self.warnings, "more_warnings": self.dropped_warnings}


def _normalize(name: str) -> str | None:
  """Normalise an archive path; None when it is absolute, drive-qualified or climbs upward."""
  path = name.replace("\\", "/")
  if path.startswith("/") or _DRIVE_RE.match(path) or ".." in path.split("/"):
    return None
  return posixpath.normpath(path)


def _parse_ts(value) -> str | None:
  if not isinstance(value, str) or not value:
    return None
  try:
    return to_iso(datetime.fromisoformat(value.replace("Z", "+00:00")))
  except ValueError:
    return None


def _channel_name(raw) -> str:
  name = " ".join(clean_text(str(raw or "")).split())[:100]
  return name or "imported"


def _resolve_channel(conn: sqlite3.Connection, data: dict, report: _Report) -> int:
  info = data["channel"]
  external = f"discord:{info['id']}" if info.get("id") else None
  if external:
    row = conn.execute("SELECT id FROM channels WHERE external_id = ?", (external,)).fetchone()
    if row:
      report.counts["channels_reused"] += 1
      return row["id"]
  name = _channel_name(info.get("name"))
  row = conn.execute("SELECT id, external_id FROM channels WHERE name = ?", (name,)).fetchone()
  if row and row["external_id"] is None:
    conn.execute("UPDATE channels SET external_id = ? WHERE id = ?", (external, row["id"]))
    report.counts["channels_reused"] += 1
    return row["id"]
  candidate, n = name, 2
  while conn.execute("SELECT 1 FROM channels WHERE name = ?", (candidate,)).fetchone():
    candidate = f"{name[:90]} ({n})"
    n += 1
  cur = conn.execute(
    "INSERT INTO channels (name, position, external_id, created_at) "
    "VALUES (?, (SELECT COALESCE(MAX(position), -1) + 1 FROM channels), ?, ?)",
    (candidate, external, now_iso()),
  )
  report.counts["channels_created"] += 1
  return cur.lastrowid


def _find_member(entries: dict, by_basename: dict, json_dir: str, url: str) -> str | None:
  if not url or _REMOTE_RE.match(url):
    return None
  for variant in dict.fromkeys((url, unquote(url))):
    cleaned = _normalize(variant)
    if cleaned is None:
      continue
    for candidate in (posixpath.normpath(posixpath.join(json_dir, cleaned)), cleaned):
      if candidate in entries:
        return candidate
  matches = by_basename.get(posixpath.basename(unquote(url)), [])
  return matches[0] if len(matches) == 1 else None


def import_discord_zip(
  conn: sqlite3.Connection, uploads_dir: Path, fileobj, *, max_bytes: int, submit_ocr
) -> dict:
  try:
    zf = zipfile.ZipFile(fileobj)
  except zipfile.BadZipFile:
    raise ImportFailure("That file is not a valid ZIP archive") from None
  infos = zf.infolist()
  if len(infos) > MAX_ENTRIES:
    raise ImportFailure("The archive contains too many files", 413)
  if sum(i.file_size for i in infos) > max_bytes * ZIP_EXPANSION_LIMIT:
    raise ImportFailure("The archive expands to more data than is allowed", 413)

  report = _Report()
  entries: dict[str, zipfile.ZipInfo] = {}
  by_basename: dict[str, list[str]] = {}
  for info in infos:
    if info.is_dir():
      continue
    name = _normalize(info.filename)
    if name is None:
      report.warn(f"Skipped unsafe archive path: {clean_text(info.filename)[:80]}")
      continue
    if info.flag_bits & 0x1:
      report.warn(f"Skipped encrypted entry: {name[:80]}")
      continue
    entries[name] = info
    by_basename.setdefault(posixpath.basename(name), []).append(name)

  exports = sorted(
    n for n in entries if n.lower().endswith(".json") and not n.lower().startswith("__macosx/")
  )
  found = 0
  for name in exports:
    info = entries[name]
    if info.file_size > MAX_JSON_BYTES:
      report.warn(f"{name[:80]} is too large to import; export it in smaller date ranges")
      continue
    try:
      with zf.open(info) as handle:
        data = json.load(handle)
    except (ValueError, RuntimeError, zipfile.BadZipFile):
      report.warn(f"{name[:80]} is not valid JSON")
      continue
    if not (
      isinstance(data, dict)
      and isinstance(data.get("channel"), dict)
      and isinstance(data.get("messages"), list)
    ):
      continue
    found += 1
    _import_channel(conn, uploads_dir, zf, entries, by_basename, name, data, report, max_bytes, submit_ocr)
  if not found:
    raise ImportFailure("No DiscordChatExporter JSON files were found in the archive")
  return report.as_dict()


def _import_channel(
  conn, uploads_dir, zf, entries, by_basename, json_name, data, report, max_bytes, submit_ocr
) -> None:
  json_dir = posixpath.dirname(json_name)
  with tx(conn):
    channel_id = _resolve_channel(conn, data, report)
  existing = {
    r[0] for r in conn.execute("SELECT external_id FROM notes WHERE external_id LIKE 'discord:%'")
  }
  imported: list[media.StoredFile] = []
  for message in data["messages"]:
    if isinstance(message, dict):
      _import_message(
        conn, uploads_dir, zf, entries, by_basename, json_dir, channel_id,
        message, existing, imported, report, max_bytes,
      )
  for stored in imported:
    if stored.ocr_status == "pending":
      submit_ocr(stored.id)


def _import_message(
  conn, uploads_dir, zf, entries, by_basename, json_dir, channel_id,
  message, existing, imported, report, max_bytes,
) -> None:
  if message.get("type", "Default") not in IMPORTABLE_TYPES:
    report.counts["messages_skipped"] += 1
    return
  message_id = str(message.get("id") or "")
  external = f"discord:{message_id}" if message_id else None
  if external and external in existing:
    report.counts["messages_duplicate"] += 1
    return
  body = clean_text(str(message.get("content") or "")).replace("\r\n", "\n").strip()
  links: list[str] = []
  files: list[media.StoredFile] = []
  for attachment in message.get("attachments") or []:
    if not isinstance(attachment, dict):
      continue
    url = str(attachment.get("url") or "")
    name = str(attachment.get("fileName") or posixpath.basename(unquote(url)) or "file")
    member = _find_member(entries, by_basename, json_dir, url)
    if member is None:
      if _REMOTE_RE.match(url) and url.lower().startswith(("http://", "https://")):
        links.append(f"[{media.sanitize_filename(name)}]({url})")
      report.counts["attachments_skipped"] += 1
      report.warn(f"Attachment not found in archive: {media.sanitize_filename(name)}")
      continue
    try:
      with zf.open(entries[member]) as handle:
        stored = media.ingest(handle, name, uploads_dir, max_bytes)
    except media.UploadRejected as exc:
      report.counts["attachments_skipped"] += 1
      report.warn(f"Skipped {media.sanitize_filename(name)}: {exc}")
      continue
    except (zipfile.BadZipFile, RuntimeError, OSError):
      report.counts["attachments_skipped"] += 1
      report.warn(f"Could not read {media.sanitize_filename(name)} from the archive")
      continue
    files.append(stored)
  if links:
    body = "\n".join(filter(None, [body, *links]))
  if not body and not files:
    embed_urls = [
      str(e["url"]) for e in message.get("embeds") or []
      if isinstance(e, dict) and str(e.get("url") or "").lower().startswith(("http://", "https://"))
    ]
    body = "\n".join(embed_urls)
  if not body and not files:
    report.counts["messages_skipped"] += 1
    return
  try:
    with tx(conn):
      notes.insert_note(
        conn,
        channel_id=channel_id,
        body=body[: notes.MAX_BODY_CHARS],
        files=files,
        created_at=_parse_ts(message.get("timestamp")) or now_iso(),
        updated_at=_parse_ts(message.get("timestampEdited")),
        pinned=bool(message.get("isPinned")),
        external_id=external,
      )
  except sqlite3.Error:
    log.exception("Could not store imported message %s", message_id)
    storage.remove_files(uploads_dir, [f.id for f in files])
    report.counts["messages_skipped"] += 1
    report.warn(f"Message {message_id[:30]} could not be stored")
    return
  if external:
    existing.add(external)
  imported.extend(files)
  report.counts["messages_imported"] += 1
  report.counts["attachments_imported"] += len(files)
