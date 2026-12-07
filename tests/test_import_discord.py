import io
import sqlite3
import zipfile

import pytest

from app import ocr
from helpers import HTML_BYTES, PE_BYTES, jpeg_with_exif, png_bytes

CHANNEL = {"id": "111", "type": "GuildTextChat", "category": "Text", "name": "ideas", "topic": None}


def message(mid, content="", ts="2023-05-04T12:34:56.789+00:00", pinned=False, attachments=(), **extra):
  return {
    "id": str(mid), "type": "Default", "timestamp": ts, "timestampEdited": None,
    "isPinned": pinned, "content": content, "author": {"id": "1", "name": "me"},
    "attachments": list(attachments), "embeds": [], "reactions": [], **extra,
  }


def export(channel=CHANNEL, messages=()):
  return {"guild": {"id": "9", "name": "My server"}, "channel": channel, "messages": list(messages), "messageCount": len(messages)}


def attachment(path, name=None):
  return {"id": "a1", "url": path, "fileName": name or path.rsplit("/", 1)[-1], "fileSizeBytes": 1}


def do_import(api, data, status=200):
  response = api.post("/api/import/discord", files={"file": ("export.zip", data, "application/zip")})
  assert response.status_code == status, response.text
  return response.json()


def notes_of(api, channel_name):
  channel = next(c for c in api.channels() if c["name"] == channel_name)
  return api.get(f"/api/channels/{channel['id']}/notes", params={"limit": 100}).json()["notes"]


def test_import_creates_channels_preserves_timestamps_pins_and_attachments(settings, alice, make_zip):
  data = make_zip({
    "ideas.json": export(messages=[
      message(1, "first idea #brainstorm", ts="2021-01-02T03:04:05.000+00:00"),
      message(2, "pinned wisdom", ts="2021-02-03T04:05:06.123+00:00", pinned=True),
      message(3, "look at this", ts="2022-03-04T05:06:07.000+00:00", attachments=[attachment("ideas_Files/photo-AB12.png")]),
    ]),
    "ideas_Files/photo-AB12.png": png_bytes(),
    "random.json": export(channel={**CHANNEL, "id": "222", "name": "random"}, messages=[message(10, "hello world")]),
  })
  report = do_import(alice, data)
  assert report["channels_created"] == 2 and report["messages_imported"] == 4 and report["attachments_imported"] == 1
  names = [c["name"] for c in alice.channels()]
  assert names == ["general", "ideas", "random"]
  ideas = notes_of(alice, "ideas")
  assert [n["body"] for n in ideas] == ["first idea #brainstorm", "pinned wisdom", "look at this"]
  assert ideas[0]["created_at"] == "2021-01-02T03:04:05.000000Z"
  assert ideas[1]["created_at"] == "2021-02-03T04:05:06.123000Z"
  assert [n["pinned"] for n in ideas] == [False, True, False]
  assert [t["tag"] for t in ideas[0]["tags"]] == ["brainstorm"]
  att = ideas[2]["attachments"][0]
  assert att["category"] == "image" and att["name"] == "photo-AB12.png"
  stored = settings.storage_root / "alice" / "notes" / "uploads" / att["id"]
  assert stored.is_file() and "." not in stored.name
  assert alice.get(f"/api/files/{att['id']}").status_code == 200
  pins = alice.get(f"/api/channels/{next(c['id'] for c in alice.channels() if c['name'] == 'ideas')}/pins").json()
  assert [p["body"] for p in pins] == ["pinned wisdom"]


def test_imported_images_are_queued_for_ocr_and_searchable(app, alice, make_zip, monkeypatch):
  monkeypatch.setattr(ocr, "run_tesseract", lambda path, langs: "whiteboard sketch 8675309")
  data = make_zip({
    "c.json": export(messages=[message(1, "", attachments=[attachment("c_Files/board.png")])]),
    "c_Files/board.png": png_bytes(),
  })
  do_import(alice, data)
  assert [j[0] for j in app.state.jobs.pending] == ["ocr"]
  app.state.jobs.drain()
  assert alice.get("/api/search", params={"q": "8675309"}).json()["results"][0]["matched"] == "ocr"


def test_imported_search_works_on_imported_text(alice, make_zip):
  do_import(alice, make_zip({"c.json": export(messages=[message(1, "the quick brown fox")])}))
  assert len(alice.get("/api/search", params={"q": "quick fox"}).json()["results"]) == 1


def test_reimport_is_idempotent(alice, make_zip):
  data = make_zip({
    "ideas.json": export(messages=[message(1, "a"), message(2, "b", attachments=[attachment("f/p.png")])]),
    "f/p.png": png_bytes(),
  })
  first = do_import(alice, data)
  second = do_import(alice, data)
  assert first["messages_imported"] == 2
  assert second["messages_imported"] == 0 and second["messages_duplicate"] == 2
  assert second["channels_created"] == 0 and second["channels_reused"] == 1
  assert len(notes_of(alice, "ideas")) == 2
  assert len([c for c in alice.channels() if c["name"] == "ideas"]) == 1


def test_import_merges_into_an_existing_channel_with_the_same_name(alice, make_zip):
  existing = alice.new_channel("ideas")
  alice.post_note(existing, "mine already")
  do_import(alice, make_zip({"i.json": export(messages=[message(1, "from discord", ts="2020-01-01T00:00:00+00:00")])}))
  bodies = [n["body"] for n in notes_of(alice, "ideas")]
  assert bodies == ["from discord", "mine already"], "history sorts before the newer manual note"
  assert len(alice.channels()) == 2


def test_same_name_different_discord_channels_stay_separate(alice, make_zip):
  data = make_zip({
    "a.json": export(channel={**CHANNEL, "id": "1", "name": "general"}, messages=[message(1, "one")]),
    "b.json": export(channel={**CHANNEL, "id": "2", "name": "general"}, messages=[message(2, "two")]),
  })
  do_import(alice, data)
  assert [c["name"] for c in alice.channels()] == ["general", "general (2)"]
  assert [n["body"] for n in notes_of(alice, "general")] == ["one"]
  assert [n["body"] for n in notes_of(alice, "general (2)")] == ["two"]


def test_system_messages_and_empty_messages_are_skipped(alice, make_zip):
  msgs = [
    message(1, "real"),
    message(2, "joined", type="GuildMemberJoin"),
    message(3, "pinned a message", type="ChannelPinnedMessage"),
    message(4, ""),
    message(5, "", embeds=[{"url": "https://example.com/article", "title": "x"}]),
  ]
  report = do_import(alice, make_zip({"c.json": export(messages=msgs)}))
  assert report["messages_imported"] == 2 and report["messages_skipped"] == 3
  assert [n["body"] for n in notes_of(alice, "ideas")] == ["real", "https://example.com/article"]


def test_dangerous_attachments_are_skipped_not_stored(settings, alice, make_zip):
  msgs = [message(1, "see files", attachments=[
    attachment("f/evil.exe"), attachment("f/page.png"), attachment("f/ok.png"), attachment("f/missing.png"),
  ])]
  data = make_zip({
    "c.json": export(messages=msgs),
    "f/evil.exe": PE_BYTES,
    "f/page.png": HTML_BYTES,
    "f/ok.png": png_bytes(),
  })
  report = do_import(alice, data)
  assert report["attachments_imported"] == 1 and report["attachments_skipped"] == 3
  assert any("evil.exe" in w for w in report["warnings"])
  assert len(list((settings.storage_root / "alice" / "notes" / "uploads").iterdir())) == 1


def test_imported_exif_is_stripped_too(settings, alice, make_zip):
  data = make_zip({
    "c.json": export(messages=[message(1, "", attachments=[attachment("f/cam.jpg")])]),
    "f/cam.jpg": jpeg_with_exif(),
  })
  do_import(alice, data)
  stored = next((settings.storage_root / "alice" / "notes" / "uploads").iterdir())
  assert b"SpyCam" not in stored.read_bytes()


def test_url_encoded_and_remote_attachment_references(alice, make_zip):
  msgs = [
    message(1, "spaced", attachments=[attachment("c_Files/my%20photo.png", "my photo.png")]),
    message(2, "cdn", attachments=[attachment("https://cdn.discordapp.com/attachments/1/2/x.png", "x.png")]),
  ]
  data = make_zip({"c.json": export(messages=msgs), "c_Files/my photo.png": png_bytes()})
  report = do_import(alice, data)
  assert report["attachments_imported"] == 1
  notes = notes_of(alice, "ideas")
  assert notes[0]["attachments"][0]["name"] == "my photo.png"
  assert "[x.png](https://cdn.discordapp.com/attachments/1/2/x.png)" in notes[1]["body"]


def test_attachments_resolve_relative_to_nested_export_folders(alice, make_zip):
  data = make_zip({
    "export/ideas.json": export(messages=[message(1, "", attachments=[attachment("ideas_Files/p.png")])]),
    "export/ideas_Files/p.png": png_bytes(),
  })
  assert do_import(alice, data)["attachments_imported"] == 1


def test_zip_with_traversal_paths_never_writes_outside_uploads(settings, alice, make_zip, tmp_path):
  data = make_zip({
    "c.json": export(messages=[message(1, "", attachments=[attachment("../../evil.png"), attachment("f/ok.png")])]),
    "../../evil.png": png_bytes(),
    "/abs/evil2.png": png_bytes(),
    "C:/evil3.png": png_bytes(),
    "f/ok.png": png_bytes(),
  })
  report = do_import(alice, data)
  assert report["attachments_imported"] == 1
  assert sum("unsafe archive path" in w for w in report["warnings"]) == 3
  for stray in (tmp_path / "evil.png", tmp_path.parent / "evil.png", settings.storage_root / "evil.png"):
    assert not stray.exists()
  uploads = settings.storage_root / "alice" / "notes" / "uploads"
  assert all(p.parent == uploads for p in uploads.iterdir())


def test_zip_bomb_declared_size_is_refused(alice, make_zip):
  big = b"\x00" * (21 * 1024 * 1024)
  data = make_zip({"c.json": export(messages=[message(1, "x")]), "filler.bin": big})
  assert len(data) < 1024 * 1024, "compresses to almost nothing, like a real bomb"
  response = alice.post("/api/import/discord", files={"file": ("bomb.zip", data, "application/zip")})
  assert response.status_code == 413
  assert alice.channels()[0]["note_count"] == 0 and len(alice.channels()) == 1


def test_too_many_entries_is_refused(alice, monkeypatch):
  from app import importer

  monkeypatch.setattr(importer, "MAX_ENTRIES", 3)
  buffer = io.BytesIO()
  with zipfile.ZipFile(buffer, "w") as zf:
    for i in range(5):
      zf.writestr(f"f{i}.txt", "x")
  do_import(alice, buffer.getvalue(), status=413)


@pytest.mark.parametrize("payload", [b"not a zip at all", b"", b"PK\x03\x04garbage"])
def test_non_zip_uploads_are_refused(alice, payload):
  assert alice.post("/api/import/discord", files={"file": ("x.zip", payload or b"x", "application/zip")}).status_code == 400


def test_zip_without_discord_exports_is_refused(alice, make_zip):
  do_import(alice, make_zip({"readme.txt": "hi", "other.json": {"hello": "world"}}), status=400)
  do_import(alice, make_zip({"broken.json": "{not json"}), status=400)


def test_import_requires_the_file_field_and_a_session(app, alice):
  from fastapi.testclient import TestClient

  assert alice.post("/api/import/discord", data={"x": "y"}).status_code == 400
  assert TestClient(app, base_url="https://testserver").post("/api/import/discord").status_code == 401


def test_import_only_touches_the_callers_account(settings, alice, bob, make_zip):
  do_import(alice, make_zip({"c.json": export(messages=[message(1, "alice only")])}))
  assert [c["name"] for c in bob.channels()] == ["general"]
  assert not any((settings.storage_root / "bob" / "notes" / "uploads").iterdir())
  assert bob.get("/api/search", params={"q": "alice"}).json()["results"] == []
  conn = sqlite3.connect(settings.storage_root / "bob" / "notes" / "notes.db")
  assert conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0] == 0


def test_a_corrupt_member_does_not_abort_the_rest(alice, make_zip):
  data = make_zip({
    "bad.json": "{truncated",
    "good.json": export(messages=[message(1, "survivor")]),
  })
  report = do_import(alice, data)
  assert report["messages_imported"] == 1 and any("bad.json" in w for w in report["warnings"])
