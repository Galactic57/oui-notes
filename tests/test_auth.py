import dataclasses
import sqlite3

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from helpers import ADMIN_PASSWORD, USER_PASSWORD, Api


def auth_db(settings):
  conn = sqlite3.connect(settings.auth_db_path)
  conn.row_factory = sqlite3.Row
  return conn


def test_bootstrap_creates_admin_oui(settings):
  create_app(settings)
  conn = auth_db(settings)
  row = conn.execute("SELECT username, role, password_hash FROM users").fetchone()
  assert (row["username"], row["role"]) == ("oui", "admin")
  assert row["password_hash"].startswith("$argon2id$")
  assert ADMIN_PASSWORD not in row["password_hash"]


def test_bootstrap_requires_a_real_password(settings):
  for bad in ("", "change-me", "short"):
    broken = dataclasses.replace(settings, admin_initial_password=bad)
    with pytest.raises(RuntimeError):
      create_app(broken)


def test_restart_does_not_reset_the_admin_password(settings):
  create_app(settings)
  create_app(dataclasses.replace(settings, admin_initial_password="a-completely-different-pw"))
  api = Api(create_app(settings))
  assert api.login("oui", ADMIN_PASSWORD).status_code == 200


def test_only_one_admin_can_exist(settings, admin):
  conn = auth_db(settings)
  with pytest.raises(sqlite3.IntegrityError):
    conn.execute(
      "INSERT INTO users (username, password_hash, role, created_at) VALUES ('evil', 'x', 'admin', 'now')"
    )


def test_login_sets_hardened_cookie(app):
  response = TestClient(app, base_url="https://testserver").post(
    "/api/auth/login", json={"username": "oui", "password": ADMIN_PASSWORD}
  )
  assert response.status_code == 200
  cookie = response.headers["set-cookie"].lower()
  assert cookie.startswith("__host-session=")
  for flag in ("httponly", "secure", "samesite=strict", "path=/", f"max-age={30 * 86400}"):
    assert flag in cookie
  assert "domain" not in cookie
  body = response.json()
  assert body["username"] == "oui" and body["is_admin"] is True and body["csrf_token"]


def test_session_ttl_is_configurable(settings):
  api = Api(create_app(dataclasses.replace(settings, session_ttl_days=7)))
  response = api.login("oui", ADMIN_PASSWORD)
  assert f"max-age={7 * 86400}" in response.headers["set-cookie"].lower()


def test_session_token_is_stored_hashed(settings, admin):
  token = admin.http.cookies.get("__Host-session")
  assert token
  dump = " ".join(str(tuple(r)) for r in auth_db(settings).execute("SELECT * FROM sessions"))
  assert token not in dump


def test_wrong_password_and_unknown_user_look_identical(app):
  api = Api(app)
  wrong = api.login("oui", "definitely-wrong-password")
  unknown = api.login("nobody_here", "definitely-wrong-password")
  assert wrong.status_code == unknown.status_code == 401
  assert wrong.json() == unknown.json()


def test_username_input_is_case_insensitive(alice, app):
  api = Api(app)
  assert api.login("  ALICE ", USER_PASSWORD).status_code == 200


def test_me_requires_a_session(app, admin):
  assert TestClient(app, base_url="https://testserver").get("/api/auth/me").status_code == 401
  assert admin.get("/api/auth/me").json()["username"] == "oui"


def test_logout_revokes_the_server_side_session(app, admin):
  stolen = admin.http.cookies.get("__Host-session")
  assert admin.post("/api/auth/logout").status_code == 200
  replay = TestClient(app, base_url="https://testserver", cookies={"__Host-session": stolen})
  assert replay.get("/api/auth/me").status_code == 401


def test_expired_sessions_are_rejected(settings, admin):
  conn = auth_db(settings)
  conn.execute("UPDATE sessions SET expires_at = '2000-01-01T00:00:00.000000Z'")
  conn.commit()
  assert admin.get("/api/auth/me").status_code == 401


def test_state_changing_requests_need_the_csrf_token(app, admin):
  assert admin.post("/api/channels", json={"name": "x"}, headers={"X-CSRF-Token": ""}).status_code == 403
  assert admin.post("/api/channels", json={"name": "x"}, headers={"X-CSRF-Token": "nope"}).status_code == 403
  assert admin.delete("/api/channels/1", headers={"X-CSRF-Token": "nope"}).status_code == 403
  assert admin.get("/api/channels").status_code == 200
  assert admin.post("/api/channels", json={"name": "x"}).status_code == 201


def test_csrf_token_is_per_session(app, alice, bob):
  assert alice.csrf != bob.csrf
  assert alice.post("/api/channels", json={"name": "x"}, headers={"X-CSRF-Token": bob.csrf}).status_code == 403


def test_cross_origin_requests_are_blocked(app, admin):
  evil = {"Origin": "https://evil.example"}
  assert admin.post("/api/channels", json={"name": "x"}, headers=evil).status_code == 403
  anon = TestClient(app, base_url="https://testserver")
  login = anon.post("/api/auth/login", json={"username": "oui", "password": ADMIN_PASSWORD}, headers=evil)
  assert login.status_code == 403
  same = {"Origin": "https://testserver"}
  assert admin.post("/api/channels", json={"name": "ok"}, headers=same).status_code == 201


def test_disabled_account_cannot_log_in_or_keep_sessions(admin, alice, app):
  assert admin.post("/api/admin/users/alice/enabled", json={"enabled": False}).status_code == 200
  assert alice.get("/api/auth/me").status_code == 401
  assert Api(app).login("alice", USER_PASSWORD).status_code == 403
  admin.post("/api/admin/users/alice/enabled", json={"enabled": True})
  assert Api(app).login("alice", USER_PASSWORD).status_code == 200


def test_login_is_rate_limited_after_repeated_failures(app, alice):
  api = Api(app)
  for _ in range(5):
    assert api.login("alice", "wrong-password-xyz").status_code == 401
  blocked = api.login("alice", USER_PASSWORD)
  assert blocked.status_code == 429
  assert int(blocked.headers["retry-after"]) > 0
  # Another account is unaffected by that lockout.
  assert api.login("oui", ADMIN_PASSWORD).status_code == 200


def test_change_password_flow(app, alice):
  second = Api(app)
  second.login("alice", USER_PASSWORD)
  assert alice.post("/api/auth/password", json={"current_password": "wrong", "new_password": "a-new-long-password"}).status_code == 403
  assert alice.post("/api/auth/password", json={"current_password": USER_PASSWORD, "new_password": "short"}).status_code == 400
  ok = alice.post("/api/auth/password", json={"current_password": USER_PASSWORD, "new_password": "a-new-long-password"})
  assert ok.status_code == 200
  assert alice.get("/api/auth/me").status_code == 200, "current session survives"
  assert second.get("/api/auth/me").status_code == 401, "other sessions are revoked"
  assert Api(app).login("alice", USER_PASSWORD).status_code == 401
  assert Api(app).login("alice", "a-new-long-password").status_code == 200


def test_sessions_can_be_listed_and_revoked(app, alice, bob):
  other = Api(app)
  other.login("alice", USER_PASSWORD)
  sessions = alice.get("/api/auth/sessions").json()
  assert len(sessions) == 2 and sum(s["current"] for s in sessions) == 1
  target = next(s for s in sessions if not s["current"])
  assert bob.delete(f"/api/auth/sessions/{target['id']}").status_code == 404, "no cross-user revoke"
  assert other.get("/api/auth/me").status_code == 200
  assert alice.delete(f"/api/auth/sessions/{target['id']}").status_code == 200
  assert other.get("/api/auth/me").status_code == 401


def test_revoke_others_keeps_only_the_current_session(app, alice):
  extras = [Api(app) for _ in range(2)]
  for api in extras:
    api.login("alice", USER_PASSWORD)
  assert alice.post("/api/auth/sessions/revoke-others").status_code == 200
  assert alice.get("/api/auth/me").status_code == 200
  assert all(api.get("/api/auth/me").status_code == 401 for api in extras)


def test_api_responses_are_not_cacheable_and_carry_security_headers(admin):
  response = admin.get("/api/channels")
  assert response.headers["cache-control"] == "no-store"
  assert response.headers["x-content-type-options"] == "nosniff"
  assert "default-src 'none'" in response.headers["content-security-policy"]
  assert response.headers["x-frame-options"] == "DENY"
  assert "strict-transport-security" in response.headers
