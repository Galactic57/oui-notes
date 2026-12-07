"""OpenGraph link previews fetched server-side with SSRF protection.

Every hop resolves the host itself, refuses non-public addresses, then connects to the
already-validated IP so DNS cannot change between the check and the connection.
"""
import http.client
import ipaddress
import logging
import socket
import ssl
import time
import uuid
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

from . import media, security, storage
from .config import Settings
from .db import tx
from .textutil import extract_urls
from .util import clean_text, now_iso

log = logging.getLogger("notes.preview")
ALLOWED_PORTS = {80, 443}
MAX_REDIRECTS = 3
MAX_PAGE_BYTES = 512 * 1024
MAX_IMAGE_BYTES = 2 * 1024 * 1024
TOTAL_TIMEOUT = 12.0
SOCKET_TIMEOUT = 5.0
MAX_PREVIEWS_PER_NOTE = 3
USER_AGENT = "Mozilla/5.0 (compatible; OuiNotesPreview/1.0)"
_EXTRA_BLOCKED = (ipaddress.ip_network("64:ff9b::/96"), ipaddress.ip_network("2002::/16"))


class BlockedAddress(Exception):
  pass


class FetchError(Exception):
  pass


def is_public_ip(value: str) -> bool:
  try:
    ip = ipaddress.ip_address(value)
  except ValueError:
    return False
  if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
    ip = ip.ipv4_mapped
  if any(ip in net for net in _EXTRA_BLOCKED if ip.version == net.version):
    return False
  return ip.is_global and not ip.is_multicast


def resolve_public(host: str, port: int) -> list[str]:
  if port not in ALLOWED_PORTS:
    raise BlockedAddress(f"Port {port} is not allowed")
  try:
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
  except socket.gaierror as exc:
    raise FetchError("DNS lookup failed") from exc
  addresses = sorted({info[4][0] for info in infos})
  if not addresses or not all(is_public_ip(a) for a in addresses):
    raise BlockedAddress("Host resolves to a non-public address")
  return addresses


def _connect_public(host: str, port: int, timeout: float) -> socket.socket:
  last_error: Exception | None = None
  for address in resolve_public(host, port):
    try:
      return socket.create_connection((address, port), timeout=timeout)
    except OSError as exc:
      last_error = exc
  raise FetchError(f"Connection failed: {last_error}")


class _HTTPConnection(http.client.HTTPConnection):
  def connect(self):
    self.sock = _connect_public(self.host, self.port, self.timeout)


class _HTTPSConnection(http.client.HTTPSConnection):
  def __init__(self, *args, **kwargs):
    self._tls = ssl.create_default_context()
    super().__init__(*args, context=self._tls, **kwargs)

  def connect(self):
    raw = _connect_public(self.host, self.port, self.timeout)
    self.sock = self._tls.wrap_socket(raw, server_hostname=self.host)


def fetch(url: str, *, max_bytes: int, accept: str) -> tuple[str, str, bytes]:
  """GET `url` following a few redirects. Returns (final_url, content_type, body)."""
  deadline = time.monotonic() + TOTAL_TIMEOUT
  current = url
  for _ in range(MAX_REDIRECTS + 1):
    parts = urlsplit(current)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username:
      raise FetchError("Unsupported URL")
    port = parts.port or (443 if parts.scheme == "https" else 80)
    conn_cls = _HTTPSConnection if parts.scheme == "https" else _HTTPConnection
    conn = conn_cls(parts.hostname, port, timeout=SOCKET_TIMEOUT)
    try:
      target = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
      conn.request("GET", target, headers={
        "User-Agent": USER_AGENT,
        "Accept": accept,
        "Accept-Encoding": "identity",
      })
      resp = conn.getresponse()
      if resp.status in (301, 302, 303, 307, 308):
        location = resp.getheader("Location")
        if not location:
          raise FetchError("Redirect without Location")
        current = urljoin(current, location)
        continue
      if resp.status != 200:
        raise FetchError(f"HTTP {resp.status}")
      chunks, total = [], 0
      while True:
        if time.monotonic() > deadline:
          raise FetchError("Timed out")
        chunk = resp.read(16384)
        if not chunk:
          break
        total += len(chunk)
        chunks.append(chunk)
        if total >= max_bytes:
          break
      return current, resp.getheader("Content-Type", ""), b"".join(chunks)[:max_bytes]
    finally:
      conn.close()
  raise FetchError("Too many redirects")


class _MetaParser(HTMLParser):
  def __init__(self):
    super().__init__(convert_charrefs=True)
    self.meta: dict[str, str] = {}
    self.title = ""
    self._in_title = False
    self.done = False

  def handle_starttag(self, tag, attrs):
    if tag == "title":
      self._in_title = True
    elif tag == "meta":
      data = {k.lower(): (v or "") for k, v in attrs}
      key = (data.get("property") or data.get("name") or "").lower()
      if key and "content" in data:
        self.meta.setdefault(key, data["content"])
    elif tag == "body":
      self.done = True

  def handle_endtag(self, tag):
    if tag == "title":
      self._in_title = False
    elif tag == "head":
      self.done = True

  def handle_data(self, data):
    if self._in_title and len(self.title) < 500:
      self.title += data


def _text(value: str, limit: int) -> str:
  return " ".join(clean_text(value).split())[:limit]


def parse_preview(page_url: str, html: bytes, content_type: str) -> dict | None:
  charset = "utf-8"
  if "charset=" in content_type.lower():
    charset = content_type.lower().split("charset=")[-1].split(";")[0].strip(" \"'") or "utf-8"
  try:
    text = html.decode(charset, "replace")
  except LookupError:
    text = html.decode("utf-8", "replace")
  parser = _MetaParser()
  try:
    for start in range(0, len(text), 8192):
      parser.feed(text[start:start + 8192])
      if parser.done:
        break
  except Exception:
    pass
  m = parser.meta
  title = _text(m.get("og:title") or m.get("twitter:title") or parser.title, 200)
  if not title:
    return None
  image = (m.get("og:image") or m.get("twitter:image") or "").strip()
  image_url = urljoin(page_url, image) if image else ""
  if not image_url.lower().startswith(("http://", "https://")):
    image_url = ""
  return {
    "title": title,
    "description": _text(m.get("og:description") or m.get("description") or "", 400),
    "site_name": _text(m.get("og:site_name") or urlsplit(page_url).hostname or "", 100),
    "image_url": image_url,
  }


def build_preview(url: str) -> dict | None:
  final_url, content_type, body = fetch(
    url, max_bytes=MAX_PAGE_BYTES, accept="text/html,application/xhtml+xml;q=0.9"
  )
  if "html" not in content_type.lower():
    return None
  preview = parse_preview(final_url, body, content_type)
  if preview and preview["image_url"]:
    try:
      _, ctype, data = fetch(preview["image_url"], max_bytes=MAX_IMAGE_BYTES, accept="image/*")
      preview["image_bytes"] = media.make_thumbnail(data) if ctype.lower().startswith("image/") else None
    except Exception as exc:
      log.debug("Preview image skipped: %s", exc)
      preview["image_bytes"] = None
  return preview


def process(settings: Settings, username: str, note_id: int) -> None:
  conn, paths = storage.open_existing_user_db(settings, username)
  if conn is None:
    return
  try:
    row = conn.execute("SELECT body FROM notes WHERE id = ?", (note_id,)).fetchone()
    if row is None:
      return
    known = {r[0] for r in conn.execute("SELECT url FROM link_previews WHERE note_id = ?", (note_id,))}
    todo = [u for u in extract_urls(row["body"]) if u not in known][:MAX_PREVIEWS_PER_NOTE]
    for url in todo:
      try:
        preview = build_preview(url)
      except Exception as exc:
        log.debug("Preview failed for %s: %s", url, exc)
        continue
      if preview:
        _store(conn, paths, note_id, url, preview)
  finally:
    conn.close()


def _store(conn, paths, note_id: int, url: str, preview: dict) -> None:
  image_id = None
  data = preview.get("image_bytes")
  if data:
    image_id = str(uuid.uuid4())
    security.safe_join(paths.uploads_dir, image_id).write_bytes(data)
  stored = False
  try:
    with tx(conn):
      cur = conn.execute(
        "INSERT OR IGNORE INTO link_previews (note_id, url, title, description, site_name, image_id) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (note_id, url, preview["title"], preview["description"], preview["site_name"], image_id),
      )
      if cur.rowcount and image_id:
        conn.execute(
          "INSERT INTO attachments (id, note_id, kind, original_name, mime, category, size, created_at) "
          "VALUES (?, ?, 'preview', 'preview.jpg', 'image/jpeg', 'image', ?, ?)",
          (image_id, note_id, len(data), now_iso()),
        )
      stored = bool(cur.rowcount)
  finally:
    # Note deleted mid-fetch, or duplicate URL: do not leave an orphaned thumbnail behind.
    if image_id and not stored:
      storage.remove_files(paths.uploads_dir, [image_id])
