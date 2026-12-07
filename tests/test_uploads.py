import io
import re
import wave

import pytest
from PIL import Image

from app import security
from helpers import (
  HTML_BYTES, PE_BYTES, SVG_BYTES, jpeg_with_exif, png_bytes, png_with_text, webp_with_exif,
)


def magic_mime(data):
  import magic

  return magic.from_buffer(data, mime=True)


def uploads_of(settings, user="alice"):
  return sorted((settings.storage_root / user / "notes" / "uploads").iterdir())


def wav_bytes():
  out = io.BytesIO()
  with wave.open(out, "wb") as w:
    w.setnchannels(1)
    w.setsampwidth(2)
    w.setframerate(8000)
    w.writeframes(b"\x00\x01" * 400)
  return out.getvalue()


def attach(alice, name, content, mime="application/octet-stream", body="file"):
  return alice.post_note(alice.default_channel(), body, files=[(name, content, mime)])


def test_valid_png_is_accepted_and_stored_under_a_uuid(settings, alice):
  response = attach(alice, "holiday photo.png", png_bytes(), "image/png")
  assert response.status_code == 201
  att = response.json()["note"]["attachments"][0]
  assert att["category"] == "image" and att["mime"] == "image/png" and att["name"] == "holiday photo.png"
  stored = uploads_of(settings)
  assert [p.name for p in stored] == [att["id"]]
  assert security.is_file_id(stored[0].name) and "." not in stored[0].name


def test_html_disguised_as_png_is_rejected_and_leaves_nothing_behind(settings, alice):
  response = attach(alice, "cute.png", HTML_BYTES, "image/png")
  assert response.status_code == 415
  assert uploads_of(settings) == []
  assert alice.get(f"/api/channels/{alice.default_channel()}/notes").json()["notes"] == []


@pytest.mark.parametrize(
  "name,content",
  [("logo.svg", SVG_BYTES), ("setup.pdf", PE_BYTES), ("x.jpg", PE_BYTES), ("page.txt", HTML_BYTES)],
)
def test_active_content_and_executables_are_rejected_whatever_the_extension(settings, alice, name, content):
  assert attach(alice, name, content, "application/pdf").status_code == 415
  assert uploads_of(settings) == []


def test_extension_and_claimed_mime_are_ignored_in_favour_of_magic_bytes(alice):
  response = attach(alice, "totally-a-photo.png", b"just some plain text\n", "image/png")
  assert response.status_code == 201
  att = response.json()["note"]["attachments"][0]
  assert att["category"] == "file" and att["mime"].startswith("text/")
  served = alice.get(f"/api/files/{att['id']}")
  assert served.headers["content-type"] == "application/octet-stream"
  assert served.headers["content-disposition"].startswith("attachment")


def test_truncated_or_corrupt_images_are_rejected(settings, alice):
  valid = png_bytes((50, 50))
  assert magic_mime(valid[:45]) == "image/png", "libmagic is fooled by the header, Pillow is not"
  assert attach(alice, "cut.png", valid[:45], "image/png").status_code == 415
  corrupt = valid[:33] + b"\x00\x00\x00\x10IDAT" + b"garbage-garbage!" + b"\x00" * 4 + valid[-12:]
  assert attach(alice, "bad.png", corrupt, "image/png").status_code == 415
  assert uploads_of(settings) == []


def test_png_signature_followed_by_junk_is_just_an_inert_download(alice):
  fake = b"\x89PNG\r\n\x1a\n" + b"this is not really an image" * 20
  response = attach(alice, "fake.png", fake, "image/png")
  assert response.status_code == 201
  att = response.json()["note"]["attachments"][0]
  assert att["category"] == "file"
  served = alice.get(f"/api/files/{att['id']}")
  assert served.headers["content-type"] == "application/octet-stream"
  assert served.headers["content-disposition"].startswith("attachment")


def test_empty_and_oversized_uploads(settings, alice):
  assert attach(alice, "empty.txt", b"", "text/plain").status_code == 400
  too_big = b"a" * (5 * 1024 * 1024 + 1)
  assert attach(alice, "big.txt", too_big, "text/plain").status_code == 413
  assert uploads_of(settings) == []


def test_one_bad_file_rejects_the_whole_note_and_cleans_up(settings, alice):
  response = alice.post_note(
    alice.default_channel(), "mixed",
    files=[("ok.png", png_bytes(), "image/png"), ("evil.exe", PE_BYTES, "application/x-msdownload")],
  )
  assert response.status_code == 415
  assert uploads_of(settings) == []
  assert alice.get(f"/api/channels/{alice.default_channel()}/notes").json()["notes"] == []


def test_a_note_needs_text_or_a_file(alice):
  assert alice.post_note(alice.default_channel(), "   ").status_code == 400


def test_pdf_audio_categories_and_inline_rules(alice):
  pdf = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
  pdf_att = attach(alice, "doc.pdf", pdf, "application/pdf").json()["note"]["attachments"][0]
  assert pdf_att["category"] == "pdf"
  assert alice.get(f"/api/files/{pdf_att['id']}").headers["content-disposition"].startswith("attachment")
  wav_att = attach(alice, "clip.wav", wav_bytes(), "audio/wav").json()["note"]["attachments"][0]
  assert wav_att["category"] == "audio"
  served = alice.get(f"/api/files/{wav_att['id']}")
  assert served.headers["content-disposition"].startswith("inline")
  assert served.headers["content-type"].startswith("audio/")


def test_served_files_are_sandboxed(alice):
  att = attach(alice, "a.png", png_bytes(), "image/png").json()["note"]["attachments"][0]
  response = alice.get(f"/api/files/{att['id']}")
  assert response.status_code == 200
  assert response.headers["content-security-policy"] == "default-src 'none'; sandbox"
  assert response.headers["x-content-type-options"] == "nosniff"
  assert response.headers["content-type"] == "image/png"
  assert response.headers["content-disposition"].startswith("inline")
  forced = alice.get(f"/api/files/{att['id']}?download=1")
  assert forced.headers["content-disposition"].startswith("attachment")
  assert forced.headers["content-security-policy"] == "default-src 'none'; sandbox"


def test_file_endpoint_requires_a_session(app, alice):
  from fastapi.testclient import TestClient

  att = attach(alice, "a.png", png_bytes(), "image/png").json()["note"]["attachments"][0]
  anon = TestClient(app, base_url="https://testserver")
  assert anon.get(f"/api/files/{att['id']}").status_code == 401


def test_hostile_filenames_are_neutralised(settings, alice):
  nasty = "../../etc/passwd\r\nX-Injected: 1\u202egnp.exe"
  response = attach(alice, nasty, b"hello world\n", "text/plain")
  att = response.json()["note"]["attachments"][0]
  assert "/" not in att["name"] and "\\" not in att["name"]
  assert not re.search(r"[\x00-\x1f\u202e]", att["name"])
  header = alice.get(f"/api/files/{att['id']}").headers["content-disposition"]
  assert "\r" not in header and "\n" not in header
  assert re.fullmatch(r'attachment; filename="[A-Za-z0-9._-]+"; filename\*=UTF-8\'\'[A-Za-z0-9%._~-]+', header)
  assert all(p.parent == settings.storage_root.resolve() / "alice" / "notes" / "uploads" for p in uploads_of(settings))
  assert not (settings.storage_root / "etc").exists()


def test_jpeg_exif_is_stripped(settings, alice):
  source = jpeg_with_exif()
  assert Image.open(io.BytesIO(source)).getexif().get(0x010F) == "SpyCam"
  att = attach(alice, "photo.jpg", source, "image/jpeg").json()["note"]["attachments"][0]
  stored = settings.storage_root / "alice" / "notes" / "uploads" / att["id"]
  with Image.open(stored) as img:
    assert dict(img.getexif()) == {}
    assert img.format == "JPEG" and img.size == (40, 20)
  assert b"SpyCam" not in stored.read_bytes() and b"secret-location" not in stored.read_bytes()


def test_exif_orientation_is_baked_into_the_pixels(settings, alice):
  att = attach(alice, "rot.jpg", jpeg_with_exif(size=(40, 20), orientation=6), "image/jpeg").json()["note"]["attachments"][0]
  stored = settings.storage_root / "alice" / "notes" / "uploads" / att["id"]
  with Image.open(stored) as img:
    assert img.size == (20, 40), "rotated 90 degrees"
    assert dict(img.getexif()) == {}


def test_png_text_chunks_and_webp_exif_are_stripped(settings, alice):
  png = attach(alice, "a.png", png_with_text(), "image/png").json()["note"]["attachments"][0]
  webp = attach(alice, "a.webp", webp_with_exif(), "image/webp").json()["note"]["attachments"][0]
  base = settings.storage_root / "alice" / "notes" / "uploads"
  assert b"secret-author" not in (base / png["id"]).read_bytes()
  assert (base / png["id"]).read_bytes().startswith(b"\x89PNG")
  assert b"SpyCam" not in (base / webp["id"]).read_bytes()
  with Image.open(base / webp["id"]) as img:
    assert img.format == "WEBP" and dict(img.getexif()) == {}


def test_images_are_queued_for_ocr_and_other_files_are_not(app, alice):
  attach(alice, "a.png", png_bytes(), "image/png")
  attach(alice, "n.txt", b"plain text", "text/plain")
  assert [job[0] for job in app.state.jobs.pending] == ["ocr"]


def test_deleting_note_attachment_and_channel_removes_files_from_disk(settings, alice):
  channel = alice.new_channel("pics")
  note = alice.post_note(channel, "x", files=[("a.png", png_bytes(), "image/png"), ("b.png", png_bytes((9, 9)), "image/png")]).json()["note"]
  assert len(uploads_of(settings)) == 2
  first = note["attachments"][0]["id"]
  result = alice.delete(f"/api/attachments/{first}").json()
  assert result["note_deleted"] is False and len(uploads_of(settings)) == 1
  assert alice.delete(f"/api/notes/{note['id']}").status_code == 200
  assert uploads_of(settings) == []
  alice.post_note(channel, "again", files=[("c.png", png_bytes(), "image/png")])
  assert len(uploads_of(settings)) == 1
  assert alice.delete(f"/api/channels/{channel}").status_code == 200
  assert uploads_of(settings) == []


def test_deleting_the_last_attachment_of_an_empty_note_deletes_the_note(settings, alice):
  note = alice.post_note(alice.default_channel(), "", files=[("a.png", png_bytes(), "image/png")]).json()["note"]
  result = alice.delete(f"/api/attachments/{note['attachments'][0]['id']}").json()
  assert result["note_deleted"] is True
  assert alice.get(f"/api/notes/{note['id']}").status_code == 404
  assert uploads_of(settings) == []


def test_oversized_multipart_body_is_refused_before_processing(settings, alice):
  payload = b"x" * (7 * 1024 * 1024)
  response = alice.post_note(alice.default_channel(), "huge", files=[("a.txt", payload, "text/plain")])
  assert response.status_code == 413
  assert uploads_of(settings) == []
