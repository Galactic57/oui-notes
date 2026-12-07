import os
import sqlite3

import pytest
from fastapi.testclient import TestClient

from helpers import USER_PASSWORD, Api, png_bytes

ADMIN_ENDPOINTS = [
  ("GET", "/api/admin/users", None),
  ("POST", "/api/admin/users", {"username": "carol", "password": "carol-password-123"}),
  ("POST", "/api/admin/users/alice/password", {"password": "another-long-password"}),
  ("POST", "/api/admin/users/alice/enabled", {"enabled": False}),
  ("DELETE", "/api/admin/users/alice?confirm=alice", None),
]


@pytest.mark.parametrize("method,url,body", ADMIN_ENDPOINTS)
def test_regular_users_get_403_on_every_admin_endpoint(alice, method, url, body):
  response = alice.request(method, url, json=body)
  assert response.status_code == 403


@pytest.mark.parametrize("method,url,body", ADMIN_ENDPOINTS)
def test_anonymous_gets_401_on_every_admin_endpoint(app, method, url, body):
  anon = TestClient(app, base_url="https://testserver")
  assert anon.request(method, url, json=body).status_code == 401


def test_regular_user_failed_attempts_changed_nothing(admin, alice):
  alice.post("/api/admin/users", json={"username": "carol", "password": "carol-password-123"})
  alice.delete("/api/admin/users/bob?confirm=bob")
  names = [u["username"] for u in admin.get("/api/admin/users").json()["users"]]
  assert names == ["alice", "oui"]


def test_only_oui_reports_is_admin(admin, alice):
  assert admin.get("/api/auth/me").json()["is_admin"] is True
  assert alice.get("/api/auth/me").json()["is_admin"] is False


def test_user_listing_has_exact_stats(settings, admin, alice, make_user):
  make_user("bob")
  channel = alice.default_channel()
  alice.post_note(channel, "one")
  alice.post_note(channel, "two", files=[("a.png", png_bytes(), "image/png")])
  alice.post_note(channel, "three", files=[("b.png", png_bytes((20, 20)), "image/png")])
  listing = admin.get("/api/admin/users").json()
  by_name = {u["username"]: u for u in listing["users"]}
  assert by_name["alice"]["note_count"] == 3
  assert by_name["alice"]["attachment_count"] == 2
  assert by_name["bob"]["note_count"] == 0 and by_name["bob"]["attachment_count"] == 0
  expected = 0
  for folder, _, names in os.walk(settings.storage_root / "alice" / "notes"):
    expected += sum(os.path.getsize(os.path.join(folder, n)) for n in names)
  assert by_name["alice"]["disk_bytes"] == expected > 0
  assert listing["total_disk_bytes"] == sum(u["disk_bytes"] for u in listing["users"])


def test_last_login_is_tracked(admin, app, make_user):
  make_user("bob")
  users = {u["username"]: u for u in admin.get("/api/admin/users").json()["users"]}
  assert users["bob"]["last_login_at"] is not None
  admin.post("/api/admin/users", json={"username": "never", "password": "never-logged-in-1"})
  users = {u["username"]: u for u in admin.get("/api/admin/users").json()["users"]}
  assert users["never"]["last_login_at"] is None


def test_created_user_is_provisioned(settings, admin):
  response = admin.post("/api/admin/users", json={"username": "carol", "password": "carol-password-123"})
  assert response.status_code == 201
  notes_dir = settings.storage_root / "carol" / "notes"
  assert (notes_dir / "notes.db").is_file() and (notes_dir / "uploads").is_dir()
  conn = sqlite3.connect(notes_dir / "notes.db")
  assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
  assert conn.execute("SELECT name FROM channels").fetchall() == [("general",)]
  assert conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'search_index'").fetchone()


@pytest.mark.parametrize(
  "username",
  ["../evil", "..", "a/b", "Bob", "x", "_system", "with space", "a" * 33, "bad\n", "%2e%2e", ""],
)
def test_creating_users_with_bad_names_fails_and_makes_no_directories(settings, admin, username):
  before = sorted(p.name for p in settings.storage_root.iterdir())
  response = admin.post("/api/admin/users", json={"username": username, "password": "long-enough-password"})
  assert response.status_code in (400, 422)
  assert sorted(p.name for p in settings.storage_root.iterdir()) == before
  assert not (settings.storage_root.parent / "evil").exists()


def test_duplicate_and_weak_passwords_are_refused(admin, alice):
  assert admin.post("/api/admin/users", json={"username": "alice", "password": "long-enough-password"}).status_code == 409
  assert admin.post("/api/admin/users", json={"username": "dave", "password": "short"}).status_code == 400


def test_reset_password_revokes_sessions_and_swaps_credentials(admin, alice, app):
  assert admin.post("/api/admin/users/alice/password", json={"password": "brand-new-password-1"}).status_code == 200
  assert alice.get("/api/auth/me").status_code == 401
  assert Api(app).login("alice", USER_PASSWORD).status_code == 401
  assert Api(app).login("alice", "brand-new-password-1").status_code == 200
  assert admin.post("/api/admin/users/ghost/password", json={"password": "brand-new-password-1"}).status_code == 404


def test_enable_disable_roundtrip(admin, alice):
  assert admin.post("/api/admin/users/alice/enabled", json={"enabled": False}).status_code == 200
  users = {u["username"]: u for u in admin.get("/api/admin/users").json()["users"]}
  assert users["alice"]["is_active"] is False
  assert admin.post("/api/admin/users/ghost/enabled", json={"enabled": False}).status_code == 404


def test_the_admin_cannot_be_disabled_or_deleted(admin):
  assert admin.post("/api/admin/users/oui/enabled", json={"enabled": False}).status_code == 400
  assert admin.delete("/api/admin/users/oui?confirm=oui&purge=true").status_code == 400
  assert admin.get("/api/auth/me").status_code == 200


def test_delete_requires_matching_confirmation(admin, alice):
  assert admin.delete("/api/admin/users/alice").status_code == 400
  assert admin.delete("/api/admin/users/alice?confirm=bob").status_code == 400
  assert alice.get("/api/auth/me").status_code == 200


def test_delete_with_purge_removes_everything(settings, admin, alice, app):
  alice.post_note(alice.default_channel(), "bye", files=[("a.png", png_bytes(), "image/png")])
  response = admin.delete("/api/admin/users/alice?confirm=alice&purge=true")
  assert response.status_code == 200 and response.json()["purged"] is True
  assert not (settings.storage_root / "alice").exists()
  assert list((settings.system_dir / "archive").iterdir()) == []
  assert alice.get("/api/auth/me").status_code == 401
  assert Api(app).login("alice", USER_PASSWORD).status_code == 401


def test_delete_without_purge_archives_and_recreation_starts_clean(settings, admin, alice, app):
  alice.post_note(alice.default_channel(), "keep me")
  response = admin.delete("/api/admin/users/alice?confirm=alice")
  assert response.status_code == 200 and response.json()["archived_as"].startswith("alice-")
  assert not (settings.storage_root / "alice").exists()
  archived = list((settings.system_dir / "archive").iterdir())
  assert len(archived) == 1 and (archived[0] / "notes" / "notes.db").is_file()
  admin.post("/api/admin/users", json={"username": "alice", "password": "fresh-start-password"})
  fresh = Api(app)
  fresh.login("alice", "fresh-start-password")
  assert fresh.get(f"/api/channels/{fresh.default_channel()}/notes").json()["notes"] == []


@pytest.mark.parametrize("target", ["..", "%2e%2e", "..%2f..%2f", "a%2fb", "_system", "ALICE"])
def test_admin_path_params_are_validated(settings, admin, alice, target):
  for method, suffix in [("DELETE", "?confirm=x&purge=true"), ("POST", "/password"), ("POST", "/enabled")]:
    response = admin.request(method, f"/api/admin/users/{target}{suffix}", json={"password": "long-enough-password", "enabled": False})
    assert response.status_code in (400, 404, 405, 422), (method, target, response.status_code)
  assert (settings.storage_root / "alice" / "notes" / "notes.db").is_file()
  assert (settings.system_dir / "auth.db").is_file()
