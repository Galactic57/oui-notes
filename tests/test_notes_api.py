import pytest


def test_default_channel_exists_and_channel_crud(alice):
  assert [c["name"] for c in alice.channels()] == ["general"]
  created = alice.post("/api/channels", json={"name": "  Project   Ideas "}).json()
  assert created["name"] == "Project Ideas"
  assert alice.post("/api/channels", json={"name": "project ideas"}).status_code == 409, "names are unique, case-insensitively"
  assert alice.patch(f"/api/channels/{created['id']}", json={"name": "Ideas"}).json()["name"] == "Ideas"
  assert alice.patch(f"/api/channels/{created['id']}", json={"name": "general"}).status_code == 409
  assert alice.patch("/api/channels/999", json={"name": "x"}).status_code == 404
  for bad in ("", "   ", "x" * 101):
    assert alice.post("/api/channels", json={"name": bad}).status_code == 400


def test_channel_reorder(alice):
  a, b = alice.default_channel(), alice.new_channel("b")
  c = alice.new_channel("c")
  assert [x["id"] for x in alice.channels()] == [a, b, c]
  assert alice.put("/api/channels/order", json={"ids": [c, a, b]}).status_code == 200
  assert [x["id"] for x in alice.channels()] == [c, a, b]
  assert alice.put("/api/channels/order", json={"ids": [c, a]}).status_code == 400
  assert alice.put("/api/channels/order", json={"ids": [c, a, b, 99]}).status_code == 400
  assert alice.put("/api/channels/order", json={"ids": [c, c, a]}).status_code == 400


def test_delete_channel_removes_notes_and_keeps_the_last_one(alice):
  only = alice.default_channel()
  assert alice.delete(f"/api/channels/{only}").status_code == 400
  extra = alice.new_channel("extra")
  alice.post_note(extra, "doomed #tag")
  assert alice.delete(f"/api/channels/{extra}").status_code == 200
  assert alice.delete(f"/api/channels/{extra}").status_code == 404
  assert alice.get(f"/api/channels/{extra}/notes").status_code == 404
  assert alice.channels()[0]["note_count"] == 0


def test_create_edit_pin_move_delete(alice):
  one, two = alice.default_channel(), alice.new_channel("two")
  note = alice.post_note(one, "first draft with #alpha and #beta").json()["note"]
  assert [t["tag"] for t in note["tags"]] == ["alpha", "beta"]
  edited = alice.patch(f"/api/notes/{note['id']}", json={"body": "second draft #gamma"}).json()
  assert edited["body"] == "second draft #gamma" and edited["updated_at"]
  assert [t["tag"] for t in edited["tags"]] == ["gamma"]
  assert alice.post(f"/api/notes/{note['id']}/pin", json={"pinned": True}).json()["pinned"] is True
  pins = alice.get(f"/api/channels/{one}/pins").json()
  assert [p["id"] for p in pins] == [note["id"]] and alice.channels()[0]["pinned_count"] == 1
  assert alice.post(f"/api/notes/{note['id']}/pin", json={"pinned": False}).json()["pinned"] is False
  assert alice.get(f"/api/channels/{one}/pins").json() == []
  assert alice.post(f"/api/notes/{note['id']}/move", json={"channel_id": two}).json()["channel_id"] == two
  assert alice.post(f"/api/notes/{note['id']}/move", json={"channel_id": 999}).status_code == 404
  assert alice.delete(f"/api/notes/{note['id']}").status_code == 200
  assert alice.get(f"/api/notes/{note['id']}").status_code == 404


def test_edit_cannot_blank_a_note_without_attachments(alice):
  note = alice.post_note(alice.default_channel(), "text").json()["note"]
  assert alice.patch(f"/api/notes/{note['id']}", json={"body": "  "}).status_code == 400


def test_rule_tags_survive_edits_but_body_tags_follow_the_text(alice):
  alice.post("/api/rules", json={"cond_type": "keyword", "cond_value": "milk", "add_tags": ["groceries"]})
  note = alice.post_note(alice.default_channel(), "milk #fresh").json()["note"]
  edited = alice.patch(f"/api/notes/{note['id']}", json={"body": "milk #organic"}).json()
  assert {(t["tag"], t["source"]) for t in edited["tags"]} == {("groceries", "rule"), ("organic", "body")}


def test_tag_extraction_ignores_code_urls_and_numbers(alice):
  body = "real #Tag1 and `#inline` plus https://x.io/p#frag and issue #123\n```\n#fenced\n```"
  note = alice.post_note(alice.default_channel(), body).json()["note"]
  assert [t["tag"] for t in note["tags"]] == ["tag1"]


def test_body_limits_and_control_characters(alice):
  assert alice.post_note(alice.default_channel(), "x" * 50_001).status_code == 400
  note = alice.post_note(alice.default_channel(), "clean\x00me\x07 now\tok\n").json()["note"]
  assert note["body"] == "cleanme now\tok"


def test_pagination_orders_by_time_and_supports_cursors(alice):
  channel = alice.default_channel()
  ids = [alice.post_note(channel, f"note {i}").json()["note"]["id"] for i in range(12)]
  page = alice.get(f"/api/channels/{channel}/notes", params={"limit": 5}).json()
  assert [n["id"] for n in page["notes"]] == ids[7:] and page["has_older"] and not page["has_newer"]
  older = alice.get(f"/api/channels/{channel}/notes", params={"limit": 5, "before": ids[7]}).json()
  assert [n["id"] for n in older["notes"]] == ids[2:7] and older["has_older"] and older["has_newer"]
  oldest = alice.get(f"/api/channels/{channel}/notes", params={"limit": 5, "before": ids[2]}).json()
  assert [n["id"] for n in oldest["notes"]] == ids[:2] and not oldest["has_older"]
  newer = alice.get(f"/api/channels/{channel}/notes", params={"limit": 5, "after": ids[4]}).json()
  assert [n["id"] for n in newer["notes"]] == ids[5:10] and newer["has_newer"]
  around = alice.get(f"/api/channels/{channel}/notes", params={"limit": 6, "around": ids[6]}).json()
  assert [n["id"] for n in around["notes"]] == ids[4:10] and around["has_older"] and around["has_newer"]
  assert ids[6] in [n["id"] for n in around["notes"]]
  edge = alice.get(f"/api/channels/{channel}/notes", params={"limit": 6, "around": ids[0]}).json()
  assert [n["id"] for n in edge["notes"]][0] == ids[0] and not edge["has_older"]
  assert alice.get(f"/api/channels/{channel}/notes", params={"before": 9999}).status_code == 404
  assert alice.get(f"/api/channels/{channel}/notes", params={"limit": 0}).status_code == 422


def test_links_trigger_preview_jobs_only_when_enabled(app, alice):
  alice.post_note(alice.default_channel(), "see https://example.com/page")
  alice.post_note(alice.default_channel(), "no link")
  assert [j[0] for j in app.state.jobs.pending] == ["preview"]


def test_markdown_checklist_text_roundtrips_unchanged(alice):
  body = "- [ ] one\n- [x] two\n\n```py\nprint('hi')\n```"
  note = alice.post_note(alice.default_channel(), body).json()["note"]
  toggled = body.replace("- [ ] one", "- [x] one")
  assert alice.patch(f"/api/notes/{note['id']}", json={"body": toggled}).json()["body"] == toggled
