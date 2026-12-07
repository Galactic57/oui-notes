import json
import sqlite3

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .. import rules as engine
from ..db import tx
from ..deps import UserDB, user_db

router = APIRouter(prefix="/api/rules", tags=["rules"])


class RuleIn(BaseModel):
  name: str = Field(default="", max_length=200)
  cond_type: str = Field(max_length=20)
  cond_value: str = Field(max_length=1000)
  target_channel_id: int | None = None
  add_tags: list[str] = Field(default_factory=list, max_length=50)
  enabled: bool = True


class OrderIn(BaseModel):
  ids: list[int] = Field(max_length=engine.MAX_RULES)


def _row(r) -> dict:
  return {
    "id": r["id"],
    "name": r["name"],
    "position": r["position"],
    "enabled": bool(r["enabled"]),
    "cond_type": r["cond_type"],
    "cond_value": r["cond_value"],
    "target_channel_id": r["target_channel_id"],
    "add_tags": json.loads(r["add_tags"]),
  }


def _clean(conn: sqlite3.Connection, body: RuleIn) -> dict:
  try:
    rule = engine.validate_rule(body.model_dump())
  except ValueError as exc:
    raise HTTPException(400, str(exc)) from exc
  target = rule["target_channel_id"]
  if target is not None and not conn.execute("SELECT 1 FROM channels WHERE id = ?", (target,)).fetchone():
    raise HTTPException(400, "The target channel does not exist")
  return rule


@router.get("")
def list_rules(db: UserDB = Depends(user_db)):
  rows = db.conn.execute("SELECT * FROM rules ORDER BY position, id").fetchall()
  return [_row(r) for r in rows]


@router.post("", status_code=201)
def create_rule(body: RuleIn, db: UserDB = Depends(user_db)):
  rule = _clean(db.conn, body)
  with tx(db.conn):
    if db.conn.execute("SELECT COUNT(*) FROM rules").fetchone()[0] >= engine.MAX_RULES:
      raise HTTPException(400, "Rule limit reached")
    cur = db.conn.execute(
      "INSERT INTO rules (name, position, enabled, cond_type, cond_value, target_channel_id, add_tags) "
      "VALUES (?, (SELECT COALESCE(MAX(position), -1) + 1 FROM rules), ?, ?, ?, ?, ?)",
      (
        rule["name"], int(rule["enabled"]), rule["cond_type"], rule["cond_value"],
        rule["target_channel_id"], json.dumps(rule["add_tags"]),
      ),
    )
  return _row(db.conn.execute("SELECT * FROM rules WHERE id = ?", (cur.lastrowid,)).fetchone())


@router.put("/order")
def reorder_rules(body: OrderIn, db: UserDB = Depends(user_db)):
  existing = {r[0] for r in db.conn.execute("SELECT id FROM rules")}
  if set(body.ids) != existing or len(body.ids) != len(existing):
    raise HTTPException(400, "The order must list every rule exactly once")
  with tx(db.conn):
    for position, rule_id in enumerate(body.ids):
      db.conn.execute("UPDATE rules SET position = ? WHERE id = ?", (position, rule_id))
  return {"ok": True}


@router.put("/{rule_id}")
def update_rule(rule_id: int, body: RuleIn, db: UserDB = Depends(user_db)):
  rule = _clean(db.conn, body)
  with tx(db.conn):
    cur = db.conn.execute(
      "UPDATE rules SET name = ?, enabled = ?, cond_type = ?, cond_value = ?, "
      "target_channel_id = ?, add_tags = ? WHERE id = ?",
      (
        rule["name"], int(rule["enabled"]), rule["cond_type"], rule["cond_value"],
        rule["target_channel_id"], json.dumps(rule["add_tags"]), rule_id,
      ),
    )
  if cur.rowcount == 0:
    raise HTTPException(404, "Rule not found")
  return _row(db.conn.execute("SELECT * FROM rules WHERE id = ?", (rule_id,)).fetchone())


@router.delete("/{rule_id}")
def delete_rule(rule_id: int, db: UserDB = Depends(user_db)):
  with tx(db.conn):
    cur = db.conn.execute("DELETE FROM rules WHERE id = ?", (rule_id,))
  if cur.rowcount == 0:
    raise HTTPException(404, "Rule not found")
  return {"ok": True}
