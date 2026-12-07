"""Walks the real route table so a new endpoint cannot ship without authentication."""
import re

import pytest
from fastapi.testclient import TestClient

PUBLIC_API = {("POST", "/api/auth/login")}
SAMPLE_UUID = "3f1c2d4e-5a6b-4c7d-8e9f-0a1b2c3d4e5f"


def concrete(path):
  def fill(match):
    name = match.group(1)
    if name == "username":
      return "alice"
    if name == "file_id":
      return SAMPLE_UUID
    return "1"

  return re.sub(r"\{(\w+)\}", fill, path)


def api_routes(app):
  """Every /api operation, read from the public OpenAPI model so included routers are covered."""
  for path, operations in app.openapi()["paths"].items():
    if path.startswith("/api/"):
      for method in operations:
        yield method.upper(), path


def test_route_table_is_not_empty(app):
  # Guards against the audits below passing vacuously if route discovery ever breaks.
  assert len(list(api_routes(app))) >= 34


def test_every_api_route_rejects_anonymous_requests(app):
  anon = TestClient(app, base_url="https://testserver")
  for method, path in api_routes(app):
    if (method, path) in PUBLIC_API:
      continue
    response = anon.request(method, concrete(path))
    assert response.status_code == 401, f"{method} {path} answered {response.status_code} to an anonymous caller"


def test_every_state_changing_route_enforces_csrf(app, alice):
  for method, path in api_routes(app):
    if method in ("GET",) or (method, path) in PUBLIC_API:
      continue
    response = alice.request(method, concrete(path), headers={"X-CSRF-Token": "forged"})
    assert response.status_code == 403, f"{method} {path} accepted a forged CSRF token ({response.status_code})"


def test_every_admin_route_refuses_regular_users(app, alice):
  checked = 0
  for method, path in api_routes(app):
    if path.startswith("/api/admin/"):
      response = alice.request(method, concrete(path), json={"username": "x", "password": "y" * 12, "enabled": False})
      assert response.status_code == 403, f"{method} {path} let a regular user in ({response.status_code})"
      checked += 1
  assert checked >= 5


def test_nothing_outside_api_mutates_state(app):
  """Non-API routes are static or redirect-only; the only non-GET is the stateless /share fallback."""
  seen = 0
  for route in app.routes:
    path = getattr(route, "path", "")
    methods = getattr(route, "methods", None) or set()
    if path.startswith("/api/") or not methods:
      continue
    seen += 1
    assert (methods - {"GET", "HEAD", "OPTIONS"}) <= ({"POST"} if path == "/share" else set()), path
  assert seen >= 6


@pytest.mark.parametrize("path", ["/api/channels", "/api/search?q=a", "/api/auth/me"])
def test_session_cookie_is_required_not_just_any_cookie(app, path):
  client = TestClient(app, base_url="https://testserver", cookies={"__Host-session": "x" * 43})
  assert client.get(path).status_code == 401
  oversized = TestClient(app, base_url="https://testserver", cookies={"__Host-session": "x" * 5000})
  assert oversized.get(path).status_code == 401
