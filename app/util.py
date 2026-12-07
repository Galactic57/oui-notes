import re
from datetime import datetime, timezone

TS_FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def utcnow() -> datetime:
  return datetime.now(timezone.utc)


def to_iso(moment: datetime) -> str:
  """Fixed-width UTC timestamp so string comparison equals chronological order."""
  if moment.tzinfo is None:
    moment = moment.replace(tzinfo=timezone.utc)
  return moment.astimezone(timezone.utc).strftime(TS_FORMAT)


def now_iso() -> str:
  return to_iso(utcnow())


def parse_iso(value: str) -> datetime:
  return datetime.strptime(value, TS_FORMAT).replace(tzinfo=timezone.utc)


def clean_text(value: str) -> str:
  """Drop control characters (keeps tab, newline, carriage return)."""
  return _CONTROL_RE.sub("", value)
