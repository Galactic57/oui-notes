import json
import re
import sqlite3
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import regex

from .textutil import extract_tags, extract_urls, normalize_tag

COND_TYPES = ("keyword", "regex", "regex_cs", "tag", "domain", "mime")
MIME_CATEGORIES = ("image", "pdf", "audio", "file")
MAX_VALUE_LENGTH = 300
MAX_RULE_TAGS = 10
MAX_RULES = 100
REGEX_TIMEOUT = 0.25
MAX_SCAN_CHARS = 20_000


@dataclass
class Routing:
  channel_id: int | None = None
  tags: list[str] = field(default_factory=list)
  matched: list[int] = field(default_factory=list)


def _split_values(value: str) -> list[str]:
  return [part.strip() for part in re.split(r"[,\n]", value) if part.strip()]


def _normalize_domain(value: str) -> str:
  value = value.strip().lower()
  if "//" in value:
    value = urlsplit(value).hostname or ""
  value = value.split("/")[0].lstrip("*.").removeprefix("www.")
  return value


def validate_rule(data: dict) -> dict:
  """Return a cleaned rule dict or raise ValueError with a user-facing message."""
  name = str(data.get("name", "")).strip()[:80]
  cond_type = data.get("cond_type")
  value = str(data.get("cond_value", "")).strip()
  if cond_type not in COND_TYPES:
    raise ValueError("Unknown condition type")
  if not value or len(value) > MAX_VALUE_LENGTH:
    raise ValueError(f"The condition value must be 1-{MAX_VALUE_LENGTH} characters")
  if cond_type in ("regex", "regex_cs"):
    try:
      regex.compile(value, regex.IGNORECASE if cond_type == "regex" else 0)
    except regex.error as exc:
      raise ValueError(f"Invalid regular expression: {exc}") from exc
  elif cond_type == "tag":
    tag = normalize_tag(value)
    if tag is None:
      raise ValueError("Invalid tag")
    value = tag
  elif cond_type == "domain":
    domains = [_normalize_domain(part) for part in _split_values(value)]
    if not domains or not all(re.fullmatch(r"[a-z0-9.-]+\.[a-z0-9-]+", d) for d in domains):
      raise ValueError("Enter one or more domains such as example.com")
    value = ", ".join(domains)
  elif cond_type == "mime" and value not in MIME_CATEGORIES:
    raise ValueError(f"Attachment category must be one of {', '.join(MIME_CATEGORIES)}")
  tags = []
  for raw in data.get("add_tags") or []:
    tag = normalize_tag(str(raw))
    if tag is None:
      raise ValueError(f"Invalid tag: {raw}")
    if tag not in tags:
      tags.append(tag)
  if len(tags) > MAX_RULE_TAGS:
    raise ValueError(f"At most {MAX_RULE_TAGS} tags per rule")
  target = data.get("target_channel_id")
  if target is None and not tags:
    raise ValueError("A rule needs a target channel, tags, or both")
  if not name:
    name = f"{cond_type}: {value}"[:80]
  return {
    "name": name,
    "cond_type": cond_type,
    "cond_value": value,
    "target_channel_id": target,
    "add_tags": tags,
    "enabled": bool(data.get("enabled", True)),
  }


def _matches(rule, body: str, tags: set[str], hosts: set[str], categories: set[str]) -> bool:
  kind, value = rule["cond_type"], rule["cond_value"]
  if kind == "keyword":
    haystack = body.casefold()
    return any(word.casefold() in haystack for word in _split_values(value))
  if kind in ("regex", "regex_cs"):
    flags = regex.IGNORECASE if kind == "regex" else 0
    try:
      return regex.search(value, body[:MAX_SCAN_CHARS], flags=flags, timeout=REGEX_TIMEOUT) is not None
    except (regex.error, TimeoutError):
      return False
  if kind == "tag":
    return value in tags
  if kind == "domain":
    wanted = _split_values(value)
    return any(host == d or host.endswith("." + d) for host in hosts for d in wanted)
  if kind == "mime":
    return value in categories
  return False


def evaluate(rules, *, body: str, tags: set[str], categories: set[str]) -> Routing:
  """First matching rule with a channel decides routing; tags accumulate and can chain."""
  known_tags = set(tags)
  hosts = set()
  for url in extract_urls(body):
    host = (urlsplit(url).hostname or "").lower().removeprefix("www.")
    if host:
      hosts.add(host)
  result = Routing()
  for rule in rules:
    if not _matches(rule, body, known_tags, hosts, categories):
      continue
    result.matched.append(rule["id"])
    if result.channel_id is None and rule["target_channel_id"] is not None:
      result.channel_id = rule["target_channel_id"]
    for tag in json.loads(rule["add_tags"]):
      if tag not in known_tags:
        known_tags.add(tag)
        result.tags.append(tag)
  return result


def apply_rules(conn: sqlite3.Connection, body: str, categories: set[str]) -> Routing:
  rules = conn.execute(
    "SELECT * FROM rules WHERE enabled = 1 ORDER BY position, id"
  ).fetchall()
  return evaluate(rules, body=body, tags=set(extract_tags(body)), categories=categories)
