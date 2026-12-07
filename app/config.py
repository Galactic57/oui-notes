import os
import re
from dataclasses import dataclass
from pathlib import Path

ADMIN_USERNAME = "oui"
PLACEHOLDER_PASSWORDS = {"", "change-me", "changeme", "change-me-to-a-long-random-password"}

_LANGS_RE = re.compile(r"[A-Za-z_]+(\+[A-Za-z_]+)*")


def _env_bool(name: str, default: bool) -> bool:
  raw = os.environ.get(name)
  if raw is None or raw.strip() == "":
    return default
  return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int, low: int, high: int) -> int:
  raw = os.environ.get(name)
  if raw is None or raw.strip() == "":
    return default
  try:
    value = int(raw)
  except ValueError as exc:
    raise RuntimeError(f"{name} must be an integer, got {raw!r}") from exc
  if not low <= value <= high:
    raise RuntimeError(f"{name} must be between {low} and {high}, got {value}")
  return value


@dataclass(frozen=True)
class Settings:
  storage_root: Path
  admin_initial_password: str = ""
  session_ttl_days: int = 30
  max_upload_mb: int = 250
  cookie_secure: bool = True
  link_previews: bool = True
  ocr_langs: str = "eng+fra"
  background_jobs: bool = True
  min_password_length: int = 10

  def __post_init__(self):
    if not _LANGS_RE.fullmatch(self.ocr_langs):
      raise RuntimeError("OCR_LANGS must look like 'eng' or 'eng+fra'")

  @property
  def max_upload_bytes(self) -> int:
    return self.max_upload_mb * 1024 * 1024

  @property
  def system_dir(self) -> Path:
    return self.storage_root / "_system"

  @property
  def auth_db_path(self) -> Path:
    return self.system_dir / "auth.db"

  @property
  def session_ttl_seconds(self) -> int:
    return self.session_ttl_days * 86400

  @property
  def cookie_name(self) -> str:
    # The __Host- prefix pins the cookie to this exact origin; it requires Secure.
    return "__Host-session" if self.cookie_secure else "session"

  @classmethod
  def from_env(cls) -> "Settings":
    return cls(
      storage_root=Path(os.environ.get("STORAGE_ROOT", "/data/storage")),
      admin_initial_password=os.environ.get("ADMIN_INITIAL_PASSWORD", ""),
      session_ttl_days=_env_int("SESSION_TTL_DAYS", 30, 1, 3650),
      max_upload_mb=_env_int("MAX_UPLOAD_MB", 250, 1, 4096),
      cookie_secure=_env_bool("COOKIE_SECURE", True),
      link_previews=_env_bool("LINK_PREVIEWS", True),
      ocr_langs=os.environ.get("OCR_LANGS", "eng+fra").strip() or "eng+fra",
    )
