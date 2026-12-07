import threading

from fastapi import APIRouter, Depends, HTTPException, Request
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile

from .. import importer
from ..deps import UserDB, settings_of, user_db

router = APIRouter(prefix="/api/import", tags=["import"])
_active: set[str] = set()
_active_lock = threading.Lock()


@router.post("/discord")
async def import_discord(request: Request, db: UserDB = Depends(user_db)):
  """Multipart form with one `file` field: a DiscordChatExporter ZIP (JSON + media)."""
  settings = settings_of(request)
  with _active_lock:
    if db.username in _active:
      raise HTTPException(409, "An import is already running for this account")
    _active.add(db.username)
  try:
    async with request.form(max_files=1, max_fields=4) as form:
      upload = form.get("file")
      if not isinstance(upload, UploadFile):
        raise HTTPException(400, "Attach the exported ZIP as the 'file' field")
      jobs = request.app.state.jobs
      try:
        return await run_in_threadpool(
          importer.import_discord_zip,
          db.conn,
          db.paths.uploads_dir,
          upload.file,
          max_bytes=settings.max_upload_bytes,
          submit_ocr=lambda file_id: jobs.submit_ocr(db.username, file_id),
        )
      except importer.ImportFailure as exc:
        raise HTTPException(exc.status, str(exc)) from exc
  finally:
    with _active_lock:
      _active.discard(db.username)
