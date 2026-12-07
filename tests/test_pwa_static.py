import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

STATIC = Path(__file__).resolve().parent.parent / "app" / "static"


@pytest.fixture
def anon(app):
  return TestClient(app, base_url="https://testserver", follow_redirects=False)


def test_index_is_public_and_carries_a_strict_csp(anon):
  response = anon.get("/")
  assert response.status_code == 200 and "text/html" in response.headers["content-type"]
  csp = response.headers["content-security-policy"]
  assert "script-src 'self'" in csp and "'unsafe-inline'" not in csp and "'unsafe-eval'" not in csp
  assert "frame-ancestors 'none'" in csp and "object-src 'none'" in csp
  assert "http" not in csp.replace("'self'", ""), "no external origins are allowed"
  assert response.headers["cache-control"] == "no-cache"


def test_index_html_has_no_inline_script_or_external_resources():
  html = (STATIC / "index.html").read_text(encoding="utf-8")
  import re

  assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html), "inline scripts would violate the CSP"
  assert not re.search(r"\son\w+\s*=", html), "inline event handlers would violate the CSP"
  assert not re.search(r"""(?:src|href)=["']https?://""", html), "no external CDNs"
  assert "manifest.json" in html and "purify.min.js" in html


def test_manifest_is_installable_and_declares_a_share_target(anon):
  response = anon.get("/manifest.json")
  assert response.status_code == 200 and "manifest+json" in response.headers["content-type"]
  manifest = response.json()
  assert manifest["display"] == "standalone" and manifest["start_url"] == "/"
  assert manifest["name"] and manifest["short_name"] and manifest["theme_color"]
  sizes = {icon["sizes"] for icon in manifest["icons"]}
  assert {"192x192", "512x512"} <= sizes
  for icon in manifest["icons"]:
    assert (STATIC / icon["src"].removeprefix("/static/")).is_file(), icon["src"]
  target = manifest["share_target"]
  assert target["action"] == "/share" and target["method"] == "POST"
  assert target["enctype"] == "multipart/form-data"
  assert {"title", "text", "url"} <= set(target["params"]) and target["params"]["files"][0]["name"] == "media"


def test_service_worker_is_served_from_root_scope_without_caching(anon):
  response = anon.get("/sw.js")
  assert response.status_code == 200 and "javascript" in response.headers["content-type"]
  assert response.headers["service-worker-allowed"] == "/"
  assert response.headers["cache-control"] == "no-cache"


def test_service_worker_never_caches_api_traffic():
  source = (STATIC / "sw.js").read_text(encoding="utf-8")
  assert "/api/" in source and "startsWith('/api/')" in source
  assert "'/share'" in source


def test_every_shell_asset_listed_by_the_service_worker_exists():
  import re

  source = (STATIC / "sw.js").read_text(encoding="utf-8")
  block = re.search(r"SHELL\s*=\s*\[(.*?)\]", source, re.S).group(1)
  assets = re.findall(r"'(/[^']*)'", block)
  assert len(assets) > 10
  for asset in assets:
    if asset in ("/", "/manifest.json"):
      continue
    assert (STATIC / asset.removeprefix("/static/")).is_file(), asset


def test_static_files_serve_with_correct_js_mime_and_block_traversal(anon):
  js = anon.get("/static/js/app.js")
  assert js.status_code == 200 and "javascript" in js.headers["content-type"]
  assert anon.get("/static/js/vendor/purify.min.js").status_code == 200
  for evil in ("/static/../../etc/passwd", "/static/..%2f..%2fpyproject.toml", "/static/%2e%2e/main.py", "/static/..\\..\\main.py"):
    assert anon.get(evil).status_code in (400, 404)
  assert anon.get("/static/").status_code == 404


def test_share_get_redirects_to_the_app_without_touching_data(anon, alice):
  response = anon.get("/share", params={"title": "T", "text": "hello", "url": "https://example.com"})
  assert response.status_code == 303
  location = response.headers["location"]
  assert location.startswith("/?share=query") and "url=https%3A%2F%2Fexample.com" in location
  assert anon.get("/share").headers["location"] == "/"
  assert alice.get(f"/api/channels/{alice.default_channel()}/notes").json()["notes"] == []


def test_share_post_fallback_is_stateless_and_text_only(anon, alice):
  response = anon.post("/share", data={"title": "Page", "text": "check this", "url": "https://example.com/x"})
  assert response.status_code == 303 and "share=query" in response.headers["location"]
  assert "example.com" in response.headers["location"].replace("%3A", ":").replace("%2F", "/")
  assert alice.get(f"/api/channels/{alice.default_channel()}/notes").json()["notes"] == []


def test_share_post_cannot_be_used_for_big_unauthenticated_uploads(anon):
  response = anon.post("/share", files={"media": ("x.bin", b"x" * (2 * 1024 * 1024), "application/octet-stream")})
  assert response.status_code == 413


def test_oversized_json_bodies_are_refused(admin):
  response = admin.post("/api/channels", content=b"x" * (2 * 1024 * 1024), headers={"Content-Type": "application/json"})
  assert response.status_code == 413
  assert response.headers["x-content-type-options"] == "nosniff"


def test_chunked_bodies_without_content_length_are_still_capped(admin, alice):
  def chunks():
    for _ in range(4):
      yield b"x" * (600 * 1024)

  response = admin.post("/api/channels", content=chunks(), headers={"Content-Type": "application/json"})
  assert response.status_code == 413
  assert "content-length" not in response.request.headers
  # An oversized chunked multipart upload to the notes endpoint is cut off as well (limit is 5 MB + 1 MB here).
  def big():
    yield b"--b\r\nContent-Disposition: form-data; name=\"body\"\r\n\r\nhi\r\n"
    for _ in range(8):
      yield b"x" * (1024 * 1024)

  upload = alice.post(
    f"/api/channels/{alice.default_channel()}/notes", content=big(),
    headers={"Content-Type": "multipart/form-data; boundary=b"},
  )
  assert upload.status_code == 413


def test_docs_and_openapi_are_disabled(anon):
  for path in ("/docs", "/redoc", "/openapi.json"):
    assert anon.get(path).status_code == 404


def test_healthcheck_leaks_nothing(anon):
  response = anon.get("/healthz")
  assert response.status_code == 200 and response.json() == {"status": "ok"}


def test_manifest_json_is_valid_json_on_disk():
  json.loads((STATIC / "manifest.json").read_text(encoding="utf-8"))
