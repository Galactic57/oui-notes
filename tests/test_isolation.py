import os

import pytest

from app import security, storage
from helpers import png_bytes


@pytest.mark.parametrize("name", ["ab", "a_b_9", "x" * 32, "user_01", "0day"])
def test_valid_usernames(name):
  assert security.validate_username(name) == name


@pytest.mark.parametrize(
  "name",
  [
    "", "a", "x" * 33, "Alice", "al ice", "../etc", "..", ".", "a/b", "a\\b", "alice\n",
    "ali.ce", "al-ice", "_system", "\u00e9\u00e9", "alice\x00", "oui ", "%2e%2e", None, 5,
  ],
)
def test_invalid_usernames_are_rejected(name):
  with pytest.raises(security.InvalidUsername):
    security.validate_username(name)


def test_user_root_stays_directly_under_storage_root(settings):
  settings.storage_root.mkdir(parents=True)
  root = security.user_root(settings.storage_root, "alice")
  assert root.parent == settings.storage_root.resolve()
  assert root.name == "alice"


@pytest.mark.parametrize("evil", ["../x", "a/../../x", "../../etc/passwd", "/etc/passwd", "sub/../../.."])
def test_safe_join_blocks_traversal(tmp_path, evil):
  with pytest.raises(security.PathTraversal):
    security.safe_join(tmp_path, evil)


def test_safe_join_allows_children(tmp_path):
  assert security.safe_join(tmp_path, "a", "b.txt") == tmp_path.resolve() / "a" / "b.txt"


def test_backslash_names_never_escape(tmp_path):
  try:
    result = security.safe_join(tmp_path, "..\\x")
  except security.PathTraversal:
    return
  assert result.is_relative_to(tmp_path.resolve())


def test_symlinked_user_directory_is_rejected(settings, tmp_path):
  outside = tmp_path / "outside"
  outside.mkdir()
  settings.storage_root.mkdir(parents=True, exist_ok=True)
  try:
    os.symlink(outside, settings.storage_root / "mallory", target_is_directory=True)
  except (OSError, NotImplementedError):
    pytest.skip("symlinks are not permitted on this system")
  with pytest.raises(security.PathTraversal):
    storage.get_paths(settings, "mallory")


def test_file_ids_must_be_uuid4():
  assert security.is_file_id("3f1c2d4e-5a6b-4c7d-8e9f-0a1b2c3d4e5f")
  for bad in ("../x", "..", "3f1c2d4e5a6b4c7d8e9f0a1b2c3d4e5f", "", "x" * 36, "3f1c2d4e-5a6b-1c7d-8e9f-0a1b2c3d4e5f"):
    assert not security.is_file_id(bad)


def test_each_user_gets_isolated_directories(settings, alice, bob):
  for name in ("alice", "bob"):
    notes_dir = settings.storage_root / name / "notes"
    assert (notes_dir / "notes.db").is_file()
    assert (notes_dir / "uploads").is_dir()
  assert (settings.storage_root / "_system" / "auth.db").is_file()
  assert not (settings.storage_root / "alice" / "notes" / "auth.db").exists()


def test_notes_and_search_are_invisible_to_other_users(alice, bob):
  alice.post_note(alice.default_channel(), "alice private plan #secret")
  assert bob.get(f"/api/channels/{bob.default_channel()}/notes").json()["notes"] == []
  assert bob.get("/api/search?q=private").json()["results"] == []
  assert bob.get("/api/search?q=secret").json()["results"] == []


def test_note_ids_cannot_be_used_across_users(alice, bob):
  note = alice.post_note(alice.default_channel(), "hello from alice").json()["note"]
  other = bob.post_note(bob.default_channel(), "bob has note id 1 too").json()["note"]
  assert other["id"] == note["id"], "ids overlap across users, which is exactly the IDOR risk"
  # Bob addresses id 1 and only ever touches his own row.
  assert bob.get(f"/api/notes/{note['id']}").json()["body"] == "bob has note id 1 too"
  bob.patch(f"/api/notes/{note['id']}", json={"body": "bob edit"})
  bob.delete(f"/api/notes/{note['id']}")
  assert alice.get(f"/api/notes/{note['id']}").json()["body"] == "hello from alice"
  # A note id that exists only for Alice is a plain 404 for Bob.
  extra = alice.post_note(alice.default_channel(), "second").json()["note"]
  assert bob.get(f"/api/notes/{extra['id']}").status_code == 404
  assert bob.patch(f"/api/notes/{extra['id']}", json={"body": "x"}).status_code == 404
  assert bob.delete(f"/api/notes/{extra['id']}").status_code == 404
  assert bob.post(f"/api/notes/{extra['id']}/pin", json={"pinned": True}).status_code == 404
  assert alice.get(f"/api/notes/{extra['id']}").json()["body"] == "second"


def test_channels_rules_and_files_are_per_user(alice, bob):
  channel = alice.new_channel("alice-only")
  alice.post("/api/rules", json={"cond_type": "keyword", "cond_value": "x", "target_channel_id": channel})
  upload = ("a.png", png_bytes(), "image/png")
  file_id = alice.post_note(channel, "pic", files=[upload]).json()["note"]["attachments"][0]["id"]
  assert [c["name"] for c in bob.channels()] == ["general"]
  assert bob.get("/api/rules").json() == []
  assert bob.get(f"/api/files/{file_id}").status_code == 404
  assert bob.delete(f"/api/attachments/{file_id}").status_code == 404
  assert alice.get(f"/api/files/{file_id}").status_code == 200
  assert bob.post_note(channel + 100, "nope").status_code == 404


def test_rule_cannot_target_another_users_channel_id(alice, bob):
  alice.new_channel("a2")
  response = bob.post(
    "/api/rules", json={"cond_type": "keyword", "cond_value": "x", "target_channel_id": 2}
  )
  assert response.status_code == 400


@pytest.mark.parametrize(
  "file_id",
  ["..", "..%2f..%2f_system%2fauth.db", "%2e%2e%2f%2e%2e%2fauth.db", "not-a-uuid", "....//....//etc/passwd"],
)
def test_files_endpoint_rejects_traversal_ids(alice, file_id):
  assert alice.get(f"/api/files/{file_id}").status_code in (404, 400)
  assert alice.delete(f"/api/attachments/{file_id}").status_code in (404, 400)


def test_stored_uploads_live_only_in_the_owners_uploads_dir(settings, alice, bob):
  upload = ("a.png", png_bytes(), "image/png")
  alice.post_note(alice.default_channel(), "pic", files=[upload])
  alice_files = list((settings.storage_root / "alice" / "notes" / "uploads").iterdir())
  bob_files = list((settings.storage_root / "bob" / "notes" / "uploads").iterdir())
  assert len(alice_files) == 1 and bob_files == []
  assert security.is_file_id(alice_files[0].name)


def test_unauthenticated_requests_are_rejected_everywhere(app):
  from fastapi.testclient import TestClient

  anon = TestClient(app, base_url="https://testserver")
  for method, url in [
    ("GET", "/api/channels"), ("GET", "/api/channels/1/notes"), ("GET", "/api/search?q=a"),
    ("GET", "/api/files/3f1c2d4e-5a6b-4c7d-8e9f-0a1b2c3d4e5f"), ("GET", "/api/rules"),
    ("GET", "/api/auth/me"), ("GET", "/api/auth/sessions"), ("GET", "/api/admin/users"),
    ("POST", "/api/channels"), ("POST", "/api/channels/1/notes"), ("POST", "/api/import/discord"),
    ("DELETE", "/api/notes/1"), ("PATCH", "/api/notes/1"), ("POST", "/api/auth/logout"),
  ]:
    assert anon.request(method, url).status_code == 401, (method, url)
