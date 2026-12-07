import re

MAX_TAGS_PER_NOTE = 30
_FENCE_RE = re.compile(r"```.*?(?:```|\Z)", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"`[^`\n]*`")
_TAG_RE = re.compile(r"(?<![\w/&#])#(?!\d+\b)(\w[\w-]{0,49})")
_URL_RE = re.compile(r"https?://[^\s<>\"'`]+", re.IGNORECASE)
_TAG_VALUE_RE = re.compile(r"^[\w-]{1,50}$")


def strip_code(text: str) -> str:
  return _INLINE_CODE_RE.sub(" ", _FENCE_RE.sub(" ", text))


def normalize_tag(value: str) -> str | None:
  tag = value.strip().lstrip("#").rstrip("-_").lower()
  return tag if _TAG_VALUE_RE.fullmatch(tag) else None


def extract_tags(body: str) -> list[str]:
  found: list[str] = []
  for match in _TAG_RE.finditer(strip_code(body)):
    tag = normalize_tag(match.group(1))
    if tag and tag not in found:
      found.append(tag)
    if len(found) >= MAX_TAGS_PER_NOTE:
      break
  return found


def extract_urls(body: str, limit: int = 20) -> list[str]:
  urls: list[str] = []
  for match in _URL_RE.finditer(strip_code(body)):
    url = match.group(0).rstrip(".,;:!?)]}")
    if 8 < len(url) <= 2048 and url not in urls:
      urls.append(url)
    if len(urls) >= limit:
      break
  return urls
