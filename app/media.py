import io
import os
import re
import uuid
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

import magic
from PIL import Image, ImageOps

from . import security

CHUNK = 1024 * 1024
MAX_IMAGE_PIXELS = 80_000_000
RASTER_IMAGES = frozenset({"image/png", "image/jpeg", "image/gif", "image/webp"})
INLINE_SAFE = RASTER_IMAGES | {"video/mp4", "video/webm"}

BLOCKED_MIMES = frozenset({
  "text/html", "application/xhtml+xml", "image/svg+xml",
  "application/javascript", "text/javascript", "application/x-javascript",
  "text/x-php", "application/x-httpd-php",
  "text/x-shellscript", "application/x-shellscript", "text/x-msdos-batch",
  "application/x-dosexec", "application/vnd.microsoft.portable-executable",
  "application/x-msdownload", "application/x-msi",
  "application/x-executable", "application/x-sharedlib", "application/x-pie-executable",
  "application/x-mach-binary", "application/java-archive", "application/x-java-applet",
})
XML_LIKE = frozenset({"text/xml", "application/xml", "image/svg+xml", "application/xhtml+xml"})
ACTIVE_CONTENT_RE = re.compile(rb"<\s*(svg|html|script|iframe)\b", re.IGNORECASE)
_NAME_UNSAFE_RE = re.compile(r"[\x00-\x1f\x7f<>:\"|?*\u200e\u200f\u202a-\u202e\u2066-\u2069]")


class UploadRejected(Exception):
  def __init__(self, message: str, status: int = 415):
    super().__init__(message)
    self.status = status


@dataclass(frozen=True)
class StoredFile:
  id: str
  original_name: str
  mime: str
  category: str
  size: int

  @property
  def ocr_status(self) -> str:
    return "pending" if self.category == "image" else "none"


def sanitize_filename(name: str | None) -> str:
  name = (name or "").replace("\\", "/").rsplit("/", 1)[-1]
  name = _NAME_UNSAFE_RE.sub("_", name).strip(" .")
  if not name:
    return "file"
  if len(name) > 150:
    stem, dot, ext = name.rpartition(".")
    name = (stem[:140] + dot + ext[:9]) if dot else name[:150]
  return name


def content_disposition(name: str, inline: bool) -> str:
  fallback = re.sub(r"[^A-Za-z0-9._-]", "_", name)[:100] or "file"
  kind = "inline" if inline else "attachment"
  return f"{kind}; filename=\"{fallback}\"; filename*=UTF-8''{quote(name, safe='')}"


def classify(mime: str, head: bytes) -> str:
  if mime in BLOCKED_MIMES or (mime in XML_LIKE and ACTIVE_CONTENT_RE.search(head)):
    raise UploadRejected(f"Files of type {mime} are not accepted")
  if mime in RASTER_IMAGES:
    return "image"
  if mime == "application/pdf":
    return "pdf"
  if mime.startswith("audio/"):
    return "audio"
  return "file"


def is_inline_safe(mime: str) -> bool:
  return mime in INLINE_SAFE or mime.startswith("audio/")


def sanitize_image(path: Path, mime: str) -> None:
  """Validate the raster image and rewrite it without EXIF/XMP/text metadata."""
  out = path.with_name(path.name + ".clean")
  try:
    with Image.open(path) as probe:
      if probe.width * probe.height > MAX_IMAGE_PIXELS:
        raise UploadRejected("Image dimensions are too large", 413)
      probe.verify()
    with Image.open(path) as im:
      im.load()
      # GIF has no EXIF block; animated PNG/WebP would lose frames if re-encoded.
      if mime == "image/gif" or getattr(im, "n_frames", 1) > 1:
        return
      icc = im.info.get("icc_profile")
      if mime == "image/jpeg":
        _save_jpeg(im, out, icc)
      elif mime == "image/png":
        im.save(out, "PNG", icc_profile=icc, optimize=True)
      else:
        lossless = _webp_is_lossless(path)
        im.save(out, "WEBP", lossless=lossless, quality=95, icc_profile=icc, exif=b"", xmp=b"")
    os.replace(out, path)
  except UploadRejected:
    out.unlink(missing_ok=True)
    raise
  except Exception as exc:  # corrupt or hostile image data
    out.unlink(missing_ok=True)
    raise UploadRejected("The file is not a valid image") from exc


def _save_jpeg(im: Image.Image, out: Path, icc: bytes | None) -> None:
  if im.getexif().get(0x0112, 1) in (2, 3, 4, 5, 6, 7, 8):
    # Orientation lives in EXIF; bake it into the pixels before the tag is dropped.
    ImageOps.exif_transpose(im).save(out, "JPEG", quality=95, optimize=True, icc_profile=icc)
  else:
    im.save(out, "JPEG", quality="keep", subsampling="keep", optimize=True, icc_profile=icc)


def _webp_is_lossless(path: Path) -> bool:
  with open(path, "rb") as handle:
    head = handle.read(32)
  return head[12:16] == b"VP8L" or (head[12:16] == b"VP8X" and b"VP8L" in head[16:32])


def ingest(stream, filename: str | None, uploads_dir: Path, max_bytes: int) -> StoredFile:
  """Copy an upload into the user's uploads dir under a random UUID after verifying it."""
  name = sanitize_filename(filename)
  file_id = str(uuid.uuid4())
  final = security.safe_join(uploads_dir, file_id)
  tmp = security.safe_join(uploads_dir, f".tmp-{file_id}")
  size = 0
  try:
    with open(tmp, "wb") as out:
      while chunk := stream.read(CHUNK):
        size += len(chunk)
        if size > max_bytes:
          raise UploadRejected(f"{name} exceeds the upload size limit", 413)
        out.write(chunk)
    if size == 0:
      raise UploadRejected(f"{name} is empty", 400)
    mime = magic.from_file(str(tmp), mime=True)
    with open(tmp, "rb") as handle:
      category = classify(mime, handle.read(4096))
    if mime in RASTER_IMAGES:
      sanitize_image(tmp, mime)
      size = tmp.stat().st_size
    os.replace(tmp, final)
  except BaseException:
    tmp.unlink(missing_ok=True)
    raise
  return StoredFile(file_id, name, mime, category, size)


def make_thumbnail(data: bytes, max_side: int = 640) -> bytes:
  """Re-encode a remote preview image as a small JPEG (drops metadata and odd formats)."""
  with Image.open(io.BytesIO(data)) as im:
    if im.format not in {"PNG", "JPEG", "GIF", "WEBP"} or im.width * im.height > MAX_IMAGE_PIXELS:
      raise UploadRejected("Unsupported preview image")
    im.load()
    base = im.convert("RGBA")
  base.thumbnail((max_side, max_side))
  flat = Image.alpha_composite(Image.new("RGBA", base.size, (255, 255, 255, 255)), base)
  out = io.BytesIO()
  flat.convert("RGB").save(out, "JPEG", quality=85, optimize=True)
  return out.getvalue()
