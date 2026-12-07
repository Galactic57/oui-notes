import pytest

from app import notes, ocr
from helpers import png_bytes


def search(api, q, **params):
  response = api.get("/api/search", params={"q": q, **params})
  assert response.status_code == 200, response.text
  return response.json()["results"]


def test_search_spans_channels_and_ranks_by_relevance(alice):
  general, ideas = alice.default_channel(), alice.new_channel("ideas")
  alice.post_note(general, "remember to buy bananas")
  alice.post_note(ideas, "banana bread recipe")
  alice.post_note(ideas, "unrelated note")
  results = search(alice, "banana")
  assert {r["channel_name"] for r in results} == {"general", "ideas"}
  assert len(results) == 2
  assert search(alice, "banana", channel_id=ideas)[0]["channel_name"] == "ideas"
  assert len(search(alice, "banana", channel_id=ideas)) == 1


def test_prefix_and_multi_term_and_diacritics(alice):
  channel = alice.default_channel()
  alice.post_note(channel, "Réunion équipe mardi matin")
  alice.post_note(channel, "réunion cancelled")
  assert len(search(alice, "reun")) == 2
  assert len(search(alice, "reunion equipe")) == 1
  assert len(search(alice, "RÉUNION")) == 2


def test_snippets_use_safe_markers_not_html(alice):
  alice.post_note(alice.default_channel(), "<script>alert(1)</script> findme here")
  result = search(alice, "findme")[0]
  assert notes.MARK_START in result["snippet"] and notes.MARK_END in result["snippet"]
  assert "<mark>" not in result["snippet"]
  assert result["matched"] == "body"


def test_tags_and_filenames_are_searchable(alice):
  channel = alice.default_channel()
  alice.post_note(channel, "weekend plans #hiking")
  alice.post_note(channel, "see attachment", files=[("quarterly_report_2024.pdf", b"%PDF-1.4\n%%EOF\n", "application/pdf")])
  by_tag = search(alice, "hiking")
  assert len(by_tag) == 1
  by_file = search(alice, "quarterly")
  assert len(by_file) == 1 and by_file[0]["matched"] == "file"
  assert len(search(alice, "2024")) == 1


def test_rule_added_tags_are_searchable(alice):
  channel = alice.default_channel()
  alice.post("/api/rules", json={"cond_type": "keyword", "cond_value": "milk", "add_tags": ["groceries"]})
  alice.post_note(channel, "milk and eggs")
  hits = search(alice, "groceries")
  assert len(hits) == 1 and hits[0]["matched"] == "tag"


def test_ocr_text_from_images_is_indexed(app, alice, monkeypatch):
  monkeypatch.setattr(ocr, "run_tesseract", lambda path, langs: "Invoice number 4711 total due")
  note = alice.post_note(alice.default_channel(), "", files=[("scan.png", png_bytes(), "image/png")]).json()["note"]
  assert search(alice, "4711") == [], "not searchable until the background OCR finished"
  app.state.jobs.drain()
  hits = search(alice, "4711")
  assert len(hits) == 1 and hits[0]["note_id"] == note["id"] and hits[0]["matched"] == "ocr"
  assert len(search(alice, "invoice")) == 1


def test_ocr_failure_is_recorded_and_does_not_break_search(app, alice, monkeypatch):
  def boom(path, langs):
    raise ocr.OCRUnavailable("no tesseract")

  monkeypatch.setattr(ocr, "run_tesseract", boom)
  alice.post_note(alice.default_channel(), "keep searching", files=[("scan.png", png_bytes(), "image/png")])
  app.state.jobs.drain()
  assert len(search(alice, "searching")) == 1


def test_index_follows_edits_deletes_and_moves(alice):
  one, two = alice.default_channel(), alice.new_channel("two")
  note = alice.post_note(one, "alpha content #first").json()["note"]
  assert len(search(alice, "alpha")) == 1
  alice.patch(f"/api/notes/{note['id']}", json={"body": "omega content #second"})
  assert search(alice, "alpha") == [] and search(alice, "first") == []
  assert len(search(alice, "omega")) == 1 and len(search(alice, "second")) == 1
  alice.post(f"/api/notes/{note['id']}/move", json={"channel_id": two})
  assert search(alice, "omega")[0]["channel_name"] == "two"
  alice.delete(f"/api/notes/{note['id']}")
  assert search(alice, "omega") == []


def test_deleting_a_channel_clears_its_search_rows(alice):
  doomed = alice.new_channel("doomed")
  alice.post_note(doomed, "ephemeral words")
  alice.delete(f"/api/channels/{doomed}")
  assert search(alice, "ephemeral") == []


def test_deleting_an_attachment_removes_its_filename_and_ocr_from_the_index(app, alice, monkeypatch):
  monkeypatch.setattr(ocr, "run_tesseract", lambda path, langs: "hidden words")
  note = alice.post_note(alice.default_channel(), "caption", files=[("secret_name.png", png_bytes(), "image/png")]).json()["note"]
  app.state.jobs.drain()
  assert search(alice, "secret_name") and search(alice, "hidden")
  alice.delete(f"/api/attachments/{note['attachments'][0]['id']}")
  assert search(alice, "secret_name") == [] and search(alice, "hidden") == []
  assert len(search(alice, "caption")) == 1


@pytest.mark.parametrize(
  "query",
  ['"', "'", "*", "AND", "OR NOT", "a AND", "(", ")", "body:foo", "foo*bar", "\"unterminated", "NEAR(a b)", "-", "^x", "x" * 500, "%", "\\", "\x00"],
)
def test_hostile_queries_never_cause_errors(alice, query):
  alice.post_note(alice.default_channel(), "ordinary content here")
  response = alice.get("/api/search", params={"q": query[:200]})
  assert response.status_code == 200


def test_empty_query_returns_nothing(alice):
  alice.post_note(alice.default_channel(), "content")
  assert search(alice, "") == [] and search(alice, "   ") == [] and search(alice, "!!!") == []


def test_column_filter_syntax_is_not_exposed(alice):
  alice.post_note(alice.default_channel(), "visible body text")
  assert len(search(alice, "visible")) == 1
  assert search(alice, "tags:visible") == [], "'tags:' is treated as plain words, not a column filter"
