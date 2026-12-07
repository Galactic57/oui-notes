import json
import time

import pytest

from app import rules
from helpers import png_bytes


def rule(cond_type, value, channel=None, tags=(), rid=1):
  return {
    "id": rid, "cond_type": cond_type, "cond_value": value,
    "target_channel_id": channel, "add_tags": json.dumps(list(tags)),
  }


def run(rule_list, body="", categories=(), tags=()):
  return rules.evaluate(rule_list, body=body, tags=set(tags) | set(rules.extract_tags(body)), categories=set(categories))


def test_keyword_is_case_insensitive_and_accepts_alternatives():
  r = [rule("keyword", "Invoice, receipt", channel=7)]
  assert run(r, "Please file this INVOICE").channel_id == 7
  assert run(r, "my Receipt").channel_id == 7
  assert run(r, "nothing relevant").channel_id is None


def test_regex_case_insensitive_vs_sensitive():
  assert run([rule("regex", r"^todo\b", channel=1)], "TODO buy milk").channel_id == 1
  assert run([rule("regex_cs", r"^todo\b", channel=1)], "TODO buy milk").channel_id is None
  assert run([rule("regex_cs", r"^TODO\b", channel=1)], "TODO buy milk").channel_id == 1


def test_tag_condition_matches_hash_tags_but_not_code_or_urls():
  r = [rule("tag", "recipe", channel=3)]
  assert run(r, "pasta #recipe tonight").channel_id == 3
  assert run(r, "pasta #Recipe tonight").channel_id == 3
  assert run(r, "see `#recipe` in code").channel_id is None
  assert run(r, "```\n#recipe\n```").channel_id is None
  assert run(r, "https://example.com/page#recipe").channel_id is None
  assert run(r, "no tag here, just recipe").channel_id is None


def test_domain_condition_matches_host_and_subdomains_only():
  r = [rule("domain", "youtube.com, youtu.be", channel=5)]
  assert run(r, "watch https://www.youtube.com/watch?v=1").channel_id == 5
  assert run(r, "watch https://music.youtube.com/x").channel_id == 5
  assert run(r, "short https://youtu.be/abc").channel_id == 5
  assert run(r, "fake https://notyoutube.com/").channel_id is None
  assert run(r, "fake https://youtube.com.evil.example/").channel_id is None
  assert run(r, "mentions youtube.com without a scheme").channel_id is None


def test_mime_category_condition():
  r = [rule("mime", "image", channel=2), rule("mime", "pdf", channel=3, rid=2)]
  assert run(r, "x", categories=["image"]).channel_id == 2
  assert run(r, "x", categories=["pdf"]).channel_id == 3
  assert run(r, "x", categories=["audio"]).channel_id is None
  assert run(r, "x", categories=["pdf", "image"]).matched == [1, 2]


def test_first_matching_channel_wins_but_tags_accumulate_and_chain():
  r = [
    rule("keyword", "buy", channel=1, tags=["shopping"], rid=1),
    rule("keyword", "milk", channel=2, tags=["dairy"], rid=2),
    rule("tag", "shopping", tags=["errands"], rid=3),
  ]
  result = run(r, "buy milk")
  assert result.channel_id == 1
  assert result.tags == ["shopping", "dairy", "errands"], "later rules see tags added earlier"
  assert result.matched == [1, 2, 3]


def test_existing_tags_are_not_added_twice():
  result = run([rule("keyword", "x", tags=["a"])], "x #a")
  assert result.tags == []


def test_catastrophic_regex_cannot_hang_the_server():
  started = time.monotonic()
  result = run([rule("regex", r"(a+)+$", channel=1)], "a" * 40 + "!")
  assert time.monotonic() - started < 2
  assert result.channel_id is None


@pytest.mark.parametrize(
  "payload",
  [
    {"cond_type": "bogus", "cond_value": "x", "target_channel_id": 1},
    {"cond_type": "regex", "cond_value": "([", "target_channel_id": 1},
    {"cond_type": "keyword", "cond_value": "", "target_channel_id": 1},
    {"cond_type": "keyword", "cond_value": "x"},
    {"cond_type": "mime", "cond_value": "video", "target_channel_id": 1},
    {"cond_type": "domain", "cond_value": "not a domain", "target_channel_id": 1},
    {"cond_type": "tag", "cond_value": "###", "target_channel_id": 1},
    {"cond_type": "keyword", "cond_value": "x", "add_tags": ["bad tag!"]},
    {"cond_type": "keyword", "cond_value": "x" * 301, "target_channel_id": 1},
    {"cond_type": "keyword", "cond_value": "x", "target_channel_id": 999},
  ],
)
def test_invalid_rules_are_rejected(alice, payload):
  assert alice.post("/api/rules", json=payload).status_code == 400


def test_rule_crud_and_ordering(alice):
  c1, c2 = alice.new_channel("one"), alice.new_channel("two")
  a = alice.post("/api/rules", json={"name": "A", "cond_type": "keyword", "cond_value": "alpha", "target_channel_id": c1}).json()
  b = alice.post("/api/rules", json={"cond_type": "domain", "cond_value": "https://www.Example.com/path", "target_channel_id": c2}).json()
  assert b["cond_value"] == "example.com" and b["name"]
  assert [r["id"] for r in alice.get("/api/rules").json()] == [a["id"], b["id"]]
  assert alice.put("/api/rules/order", json={"ids": [b["id"], a["id"]]}).status_code == 200
  assert [r["id"] for r in alice.get("/api/rules").json()] == [b["id"], a["id"]]
  assert alice.put("/api/rules/order", json={"ids": [a["id"]]}).status_code == 400
  updated = alice.put(f"/api/rules/{a['id']}", json={"name": "A2", "cond_type": "keyword", "cond_value": "beta", "add_tags": ["#Tagged"], "enabled": False}).json()
  assert updated["add_tags"] == ["tagged"] and updated["enabled"] is False and updated["target_channel_id"] is None
  assert alice.delete(f"/api/rules/{b['id']}").status_code == 200
  assert alice.delete(f"/api/rules/{b['id']}").status_code == 404
  assert alice.put("/api/rules/9999", json={"cond_type": "keyword", "cond_value": "x", "add_tags": ["t"]}).status_code == 404


def test_new_notes_are_routed_and_tagged_end_to_end(alice):
  inbox = alice.default_channel()
  videos, docs = alice.new_channel("videos"), alice.new_channel("docs")
  alice.post("/api/rules", json={"cond_type": "domain", "cond_value": "youtube.com", "target_channel_id": videos, "add_tags": ["watch-later"]})
  alice.post("/api/rules", json={"cond_type": "mime", "cond_value": "image", "target_channel_id": docs, "add_tags": ["scan"]})
  result = alice.post_note(inbox, "great talk https://youtube.com/watch?v=1").json()
  assert result["routed"] is True and result["channel_id"] == videos
  assert [t["tag"] for t in result["note"]["tags"]] == ["watch-later"]
  assert result["note"]["tags"][0]["source"] == "rule"
  image = alice.post_note(inbox, "", files=[("s.png", png_bytes(), "image/png")]).json()
  assert image["channel_id"] == docs and image["note"]["tags"][0]["tag"] == "scan"
  plain = alice.post_note(inbox, "just a thought").json()
  assert plain["routed"] is False and plain["channel_id"] == inbox
  assert len(alice.get(f"/api/channels/{videos}/notes").json()["notes"]) == 1


def test_auto_sort_can_be_switched_off_per_note(alice):
  inbox, target = alice.default_channel(), alice.new_channel("target")
  alice.post("/api/rules", json={"cond_type": "keyword", "cond_value": "route me", "target_channel_id": target})
  stays = alice.post_note(inbox, "route me please", auto_sort=False).json()
  assert stays["channel_id"] == inbox and stays["note"]["tags"] == []
  moved = alice.post_note(inbox, "route me please").json()
  assert moved["channel_id"] == target


def test_disabled_rules_are_skipped_and_rule_order_matters(alice):
  inbox, one, two = alice.default_channel(), alice.new_channel("one"), alice.new_channel("two")
  first = alice.post("/api/rules", json={"cond_type": "keyword", "cond_value": "x", "target_channel_id": one}).json()
  second = alice.post("/api/rules", json={"cond_type": "keyword", "cond_value": "x", "target_channel_id": two}).json()
  assert alice.post_note(inbox, "x marks").json()["channel_id"] == one
  alice.put("/api/rules/order", json={"ids": [second["id"], first["id"]]})
  assert alice.post_note(inbox, "x marks").json()["channel_id"] == two
  alice.put(f"/api/rules/{second['id']}", json={"cond_type": "keyword", "cond_value": "x", "target_channel_id": two, "enabled": False})
  assert alice.post_note(inbox, "x marks").json()["channel_id"] == one


def test_deleting_a_target_channel_cleans_up_rules(alice):
  target = alice.new_channel("gone")
  alice.post("/api/rules", json={"cond_type": "keyword", "cond_value": "a", "target_channel_id": target})
  alice.post("/api/rules", json={"cond_type": "keyword", "cond_value": "b", "target_channel_id": target, "add_tags": ["keep"]})
  assert alice.delete(f"/api/channels/{target}").status_code == 200
  remaining = alice.get("/api/rules").json()
  assert len(remaining) == 1 and remaining[0]["target_channel_id"] is None and remaining[0]["add_tags"] == ["keep"]
