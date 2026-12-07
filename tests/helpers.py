import io

from fastapi.testclient import TestClient
from PIL import Image

ADMIN_PASSWORD = "admin-test-password-123"
USER_PASSWORD = "user-test-password-456"


class Api:
  """A cookie-holding HTTP client that attaches the CSRF token like the real frontend."""

  def __init__(self, app):
    self.http = TestClient(app, base_url="https://testserver")
    self.csrf = None

  def login(self, username, password):
    response = self.http.post("/api/auth/login", json={"username": username, "password": password})
    if response.status_code == 200:
      self.csrf = response.json()["csrf_token"]
    return response

  def request(self, method, url, **kwargs):
    headers = dict(kwargs.pop("headers", {}))
    if self.csrf and "X-CSRF-Token" not in headers:
      headers["X-CSRF-Token"] = self.csrf
    return self.http.request(method, url, headers=headers, **kwargs)

  def get(self, url, **kw):
    return self.request("GET", url, **kw)

  def post(self, url, **kw):
    return self.request("POST", url, **kw)

  def put(self, url, **kw):
    return self.request("PUT", url, **kw)

  def patch(self, url, **kw):
    return self.request("PATCH", url, **kw)

  def delete(self, url, **kw):
    return self.request("DELETE", url, **kw)

  def channels(self):
    return self.get("/api/channels").json()

  def default_channel(self):
    return self.channels()[0]["id"]

  def new_channel(self, name):
    response = self.post("/api/channels", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()["id"]

  def post_note(self, channel_id, body="", files=None, auto_sort=True):
    data = {"body": body, "auto_sort": "1" if auto_sort else "0"}
    multipart = [("files", f) for f in (files or [])]
    return self.post(f"/api/channels/{channel_id}/notes", data=data, files=multipart or None)


PE_BYTES = b"MZ" + b"\x90" * 58 + (64).to_bytes(4, "little") + b"PE\x00\x00" + b"\x00" * 200
HTML_BYTES = b"<!doctype html><html><body><script>alert(1)</script></body></html>"
SVG_BYTES = (
  b"<?xml version='1.0'?><svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>"
)


def png_bytes(size=(8, 8), color=(200, 30, 30)):
  out = io.BytesIO()
  Image.new("RGB", size, color).save(out, "PNG")
  return out.getvalue()


def jpeg_with_exif(size=(40, 20), orientation=1):
  exif = Image.Exif()
  exif[0x010E] = "secret-location-description"
  exif[0x010F] = "SpyCam"
  exif[0x0112] = orientation
  out = io.BytesIO()
  Image.new("RGB", size, (10, 120, 200)).save(out, "JPEG", exif=exif)
  return out.getvalue()


def webp_with_exif(size=(16, 16)):
  exif = Image.Exif()
  exif[0x010F] = "SpyCam"
  out = io.BytesIO()
  Image.new("RGB", size, (90, 90, 90)).save(out, "WEBP", exif=exif, lossless=True)
  return out.getvalue()


def png_with_text(size=(8, 8)):
  from PIL.PngImagePlugin import PngInfo

  info = PngInfo()
  info.add_text("Author", "secret-author")
  out = io.BytesIO()
  Image.new("RGB", size, (1, 2, 3)).save(out, "PNG", pnginfo=info)
  return out.getvalue()
