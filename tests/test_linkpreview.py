import io
import socket
import sqlite3

import pytest

from app import linkpreview
from helpers import png_bytes


@pytest.mark.parametrize(
  "ip",
  [
    "127.0.0.1", "127.1.2.3", "10.0.0.5", "172.16.0.1", "192.168.1.1", "169.254.169.254",
    "100.64.0.1", "0.0.0.0", "224.0.0.1", "255.255.255.255", "::1", "fe80::1", "fc00::1",
    "::ffff:127.0.0.1", "::ffff:10.0.0.1", "64:ff9b::7f00:1", "2002:7f00:1::1", "not-an-ip", "",
  ],
)
def test_non_public_addresses_are_blocked(ip):
  assert linkpreview.is_public_ip(ip) is False


@pytest.mark.parametrize("ip", ["8.8.8.8", "1.1.1.1", "93.184.216.34", "2606:4700:4700::1111"])
def test_public_addresses_are_allowed(ip):
  assert linkpreview.is_public_ip(ip) is True


def fake_dns(monkeypatch, mapping):
  def fake(host, port, type=0, **kw):
    addresses = mapping.get(host, [host])
    return [(socket.AF_INET6 if ":" in a else socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, port)) for a in addresses]

  monkeypatch.setattr(socket, "getaddrinfo", fake)


def test_hostnames_resolving_to_private_space_are_refused(monkeypatch):
  fake_dns(monkeypatch, {"internal.example": ["10.1.2.3"], "mixed.example": ["8.8.8.8", "127.0.0.1"], "ok.example": ["8.8.8.8"]})
  with pytest.raises(linkpreview.BlockedAddress):
    linkpreview.resolve_public("internal.example", 443)
  with pytest.raises(linkpreview.BlockedAddress):
    linkpreview.resolve_public("mixed.example", 80)
  assert linkpreview.resolve_public("ok.example", 443) == ["8.8.8.8"]


@pytest.mark.parametrize("port", [22, 25, 3306, 6379, 8080, 8000])
def test_only_web_ports_are_allowed(monkeypatch, port):
  fake_dns(monkeypatch, {"ok.example": ["8.8.8.8"]})
  with pytest.raises(linkpreview.BlockedAddress):
    linkpreview.resolve_public("ok.example", port)


@pytest.mark.parametrize(
  "url",
  [
    "http://127.0.0.1/", "http://localhost/", "http://[::1]/", "http://169.254.169.254/latest/meta-data/",
    "http://2130706433/", "http://0x7f.1/", "http://0177.0.0.1/", "http://user:pw@example.com/",
    "ftp://example.com/", "file:///etc/passwd", "gopher://example.com/", "http:///nohost",
  ],
)
def test_fetch_refuses_internal_targets_without_connecting(monkeypatch, url):
  def forbidden(*a, **k):
    raise AssertionError("must not open a socket")

  monkeypatch.setattr(socket, "create_connection", forbidden)
  with pytest.raises((linkpreview.BlockedAddress, linkpreview.FetchError)):
    linkpreview.fetch(url, max_bytes=1000, accept="*/*")


def test_connection_goes_to_the_validated_ip_not_a_second_lookup(monkeypatch):
  calls = []
  fake_dns(monkeypatch, {"rebind.example": ["8.8.8.8"]})

  def record(address, timeout=None):
    calls.append(address)
    raise OSError("stop here")

  monkeypatch.setattr(socket, "create_connection", record)
  with pytest.raises(linkpreview.FetchError):
    linkpreview.fetch("http://rebind.example/", max_bytes=100, accept="*/*")
  assert calls == [("8.8.8.8", 80)], "connects to the resolved literal IP, so DNS cannot change mid-flight"


class FakeSocket:
  def __init__(self, payload: bytes):
    self.payload = payload

  def sendall(self, data):
    pass

  def makefile(self, mode="rb", bufsize=None):
    return io.BytesIO(self.payload)

  def settimeout(self, value):
    pass

  def close(self):
    pass


def test_redirects_are_revalidated_before_being_followed(monkeypatch):
  fake_dns(monkeypatch, {"public.example": ["8.8.8.8"]})
  connections = []

  def create(address, timeout=None):
    connections.append(address)
    return FakeSocket(
      b"HTTP/1.1 302 Found\r\nLocation: http://169.254.169.254/latest/meta-data/\r\nContent-Length: 0\r\n\r\n"
    )

  monkeypatch.setattr(socket, "create_connection", create)
  with pytest.raises(linkpreview.BlockedAddress):
    linkpreview.fetch("http://public.example/", max_bytes=100, accept="*/*")
  assert connections == [("8.8.8.8", 80)], "the metadata address was never connected to"


def test_redirect_loops_are_cut_off(monkeypatch):
  fake_dns(monkeypatch, {"loop.example": ["8.8.8.8"]})
  monkeypatch.setattr(
    socket, "create_connection",
    lambda address, timeout=None: FakeSocket(b"HTTP/1.1 301 Moved\r\nLocation: http://loop.example/\r\nContent-Length: 0\r\n\r\n"),
  )
  with pytest.raises(linkpreview.FetchError, match="Too many redirects"):
    linkpreview.fetch("http://loop.example/", max_bytes=100, accept="*/*")


def test_response_bodies_are_capped(monkeypatch):
  fake_dns(monkeypatch, {"big.example": ["8.8.8.8"]})
  body = b"x" * 100_000
  payload = b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nContent-Length: %d\r\n\r\n" % len(body) + body
  monkeypatch.setattr(socket, "create_connection", lambda address, timeout=None: FakeSocket(payload))
  _, _, data = linkpreview.fetch("http://big.example/", max_bytes=5_000, accept="*/*")
  assert len(data) == 5_000


HTML = b"""<html><head>
<meta charset="utf-8">
<title>Fallback title</title>
<meta property="og:title" content="  The &amp; Title\x00  ">
<meta property="og:description" content="A long\n description">
<meta property="og:site_name" content="Example Site">
<meta property="og:image" content="/img/cover.png">
</head><body><meta property="og:title" content="IGNORED"><script>alert(1)</script></body></html>"""


def test_open_graph_parsing_and_sanitising():
  preview = linkpreview.parse_preview("https://example.com/post/1", HTML, "text/html; charset=utf-8")
  assert preview["title"] == "The & Title"
  assert preview["description"] == "A long description"
  assert preview["site_name"] == "Example Site"
  assert preview["image_url"] == "https://example.com/img/cover.png"


def test_preview_falls_back_to_title_tag_and_rejects_non_http_images():
  html = b"<html><head><title>Plain</title><meta property='og:image' content='javascript:alert(1)'></head></html>"
  preview = linkpreview.parse_preview("https://example.com/", html, "text/html")
  assert preview["title"] == "Plain" and preview["image_url"] == ""
  assert linkpreview.parse_preview("https://example.com/", b"<html><head></head></html>", "text/html") is None


def test_huge_text_fields_are_truncated():
  html = ("<html><head><meta property='og:title' content='%s'><meta property='og:description' content='%s'></head>" % ("t" * 5000, "d" * 5000)).encode()
  preview = linkpreview.parse_preview("https://example.com/", html, "text/html")
  assert len(preview["title"]) == 200 and len(preview["description"]) == 400


def test_preview_job_stores_text_and_a_reencoded_thumbnail(settings, app, alice, monkeypatch):
  def fake_fetch(url, *, max_bytes, accept):
    if accept.startswith("text/html"):
      return url, "text/html", HTML
    return url, "image/png", png_bytes((900, 300))

  monkeypatch.setattr(linkpreview, "fetch", fake_fetch)
  note = alice.post_note(alice.default_channel(), "read https://example.com/post/1 now").json()["note"]
  app.state.jobs.drain()
  fetched = alice.get(f"/api/notes/{note['id']}").json()
  preview = fetched["previews"][0]
  assert preview["title"] == "The & Title" and preview["url"] == "https://example.com/post/1"
  image = alice.get(f"/api/files/{preview['image_id']}")
  assert image.status_code == 200 and image.headers["content-type"] == "image/jpeg"
  assert image.content[:2] == b"\xff\xd8"
  assert fetched["attachments"] == [], "preview thumbnails are not user attachments"
  conn = sqlite3.connect(settings.storage_root / "alice" / "notes" / "notes.db")
  assert conn.execute("SELECT kind FROM attachments").fetchall() == [("preview",)]


def test_editing_away_a_link_drops_its_preview_and_thumbnail(settings, app, alice, monkeypatch):
  monkeypatch.setattr(
    linkpreview, "fetch",
    lambda url, *, max_bytes, accept: (url, "text/html", HTML) if accept.startswith("text/html") else (url, "image/png", png_bytes()),
  )
  note = alice.post_note(alice.default_channel(), "https://example.com/post/1").json()["note"]
  app.state.jobs.drain()
  uploads = settings.storage_root / "alice" / "notes" / "uploads"
  assert len(list(uploads.iterdir())) == 1
  edited = alice.patch(f"/api/notes/{note['id']}", json={"body": "link removed"}).json()
  assert edited["previews"] == [] and list(uploads.iterdir()) == []


def test_failed_fetches_are_ignored(app, alice, monkeypatch):
  def broken(url, *, max_bytes, accept):
    raise linkpreview.FetchError("down")

  monkeypatch.setattr(linkpreview, "fetch", broken)
  note = alice.post_note(alice.default_channel(), "https://down.example/").json()["note"]
  app.state.jobs.drain()
  assert alice.get(f"/api/notes/{note['id']}").json()["previews"] == []


def test_previews_can_be_disabled(settings, alice):
  import dataclasses

  from app.main import create_app
  from helpers import ADMIN_PASSWORD, Api

  quiet = create_app(dataclasses.replace(settings, link_previews=False))
  api = Api(quiet)
  api.login("oui", ADMIN_PASSWORD)
  api.post_note(api.default_channel(), "https://example.com/")
  assert quiet.state.jobs.pending == []
