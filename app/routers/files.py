from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse

from .. import media, security
from ..deps import UserDB, user_db

router = APIRouter(prefix="/api", tags=["files"])


@router.get("/files/{file_id}")
def get_file(file_id: str, download: bool = Query(False), db: UserDB = Depends(user_db)):
  """Serve an attachment from the caller's own uploads folder only.

  The lookup runs against the caller's database, so another user's file id is simply
  unknown here. Files are sandboxed by CSP and only known-safe types render inline.
  """
  if not security.is_file_id(file_id):
    raise HTTPException(404, "File not found")
  row = db.conn.execute(
    "SELECT original_name, mime FROM attachments WHERE id = ?", (file_id,)
  ).fetchone()
  if row is None:
    raise HTTPException(404, "File not found")
  try:
    path = security.safe_join(db.paths.uploads_dir, file_id)
  except security.PathTraversal:
    raise HTTPException(404, "File not found") from None
  if not path.is_file():
    raise HTTPException(404, "File not found")
  safe = media.is_inline_safe(row["mime"])
  return FileResponse(
    path,
    media_type=row["mime"] if safe else "application/octet-stream",
    headers={
      "Content-Disposition": media.content_disposition(row["original_name"], safe and not download),
      "Content-Security-Policy": "default-src 'none'; sandbox",
      "X-Content-Type-Options": "nosniff",
      "Cross-Origin-Resource-Policy": "same-origin",
      "Cache-Control": "private, max-age=3600",
    },
  )
