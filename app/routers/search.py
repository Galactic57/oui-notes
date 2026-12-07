from fastapi import APIRouter, Depends, Query

from .. import notes
from ..deps import UserDB, user_db

router = APIRouter(prefix="/api", tags=["search"])


@router.get("/search")
def search(
  q: str = Query("", max_length=200),
  channel_id: int | None = None,
  limit: int = Query(50, ge=1, le=100),
  db: UserDB = Depends(user_db),
):
  return {
    "marks": [notes.MARK_START, notes.MARK_END],
    "results": notes.search_notes(db.conn, q, channel_id, limit),
  }
