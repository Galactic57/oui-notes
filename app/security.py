import hashlib
import re
import secrets
from pathlib import Path

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

USERNAME_RE = re.compile(r"^[a-z0-9_]{2,32}$")
RESERVED_USERNAMES = frozenset({"_system"})
UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")
MAX_PASSWORD_LENGTH = 256


class InvalidUsername(ValueError):
  pass


class PathTraversal(ValueError):
  pass


class WeakPassword(ValueError):
  pass


def validate_username(value: object) -> str:
  if (
    not isinstance(value, str)
    or USERNAME_RE.fullmatch(value) is None
    or value in RESERVED_USERNAMES
  ):
    raise InvalidUsername("Usernames must match [a-z0-9_] and be 2-32 characters long")
  return value


def safe_join(base: Path, *parts: str) -> Path:
  """Join and resolve; refuse anything that lands outside `base` (symlinks included)."""
  base_resolved = base.resolve()
  target = base_resolved.joinpath(*parts).resolve()
  if target != base_resolved and not target.is_relative_to(base_resolved):
    raise PathTraversal("Path escapes its base directory")
  return target


def user_root(storage_root: Path, username: str) -> Path:
  validate_username(username)
  root = storage_root.resolve()
  target = (root / username).resolve()
  if target.parent != root:
    raise PathTraversal("User directory escapes the storage root")
  return target


def is_file_id(value: str) -> bool:
  return isinstance(value, str) and UUID_RE.fullmatch(value) is not None


_hasher = PasswordHasher()
_dummy_hash: str | None = None


def configure_hasher(**kwargs) -> None:
  """Override Argon2 cost parameters (used by the test suite for speed)."""
  global _hasher, _dummy_hash
  _hasher = PasswordHasher(**kwargs)
  _dummy_hash = None


def validate_password(password: str, minimum: int) -> None:
  if not isinstance(password, str) or len(password) < minimum:
    raise WeakPassword(f"Password must be at least {minimum} characters long")
  if len(password) > MAX_PASSWORD_LENGTH:
    raise WeakPassword(f"Password must be at most {MAX_PASSWORD_LENGTH} characters long")


def hash_password(password: str) -> str:
  return _hasher.hash(password)


def verify_password(stored_hash: str, password: str) -> bool:
  try:
    return _hasher.verify(stored_hash, password)
  except (VerifyMismatchError, VerificationError, InvalidHashError):
    return False


def needs_rehash(stored_hash: str) -> bool:
  try:
    return _hasher.check_needs_rehash(stored_hash)
  except InvalidHashError:
    return False


def burn_password_check(password: str) -> None:
  """Spend the same time as a real verification so unknown users are not detectable."""
  global _dummy_hash
  if _dummy_hash is None:
    _dummy_hash = _hasher.hash("oui-notes-timing-equaliser")
  verify_password(_dummy_hash, password)


def new_token() -> str:
  return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
  return hashlib.sha256(token.encode("utf-8")).hexdigest()
