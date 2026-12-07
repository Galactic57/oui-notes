import logging
import mimetypes
import os
import sqlite3
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlencode

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import Headers, MutableHeaders

from . import authdb, db, storage
from .config import Settings
from .jobs import Jobs
from .ratelimit import FailureLimiter
from .routers import admin, auth, channels, files, imports, notes, rules, search

STATIC_DIR = Path(__file__).parent / "static"
DEFAULT_BODY_LIMIT = 1024 * 1024

for _ext, _type in ((".js", "text/javascript"), (".mjs", "text/javascript"), (".css", "text/css"),
                    (".svg", "image/svg+xml"), (".json", "application/json")):
  mimetypes.add_type(_type, _ext)

APP_CSP = (
  "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; "
  "media-src 'self' blob:; connect-src 'self'; font-src 'self'; manifest-src 'self'; "
  "worker-src 'self'; form-action 'self'; base-uri 'none'; object-src 'none'; frame-ancestors 'none'"
)
SECURITY_HEADERS = {
  "Content-Security-Policy": APP_CSP,
  "X-Content-Type-Options": "nosniff",
  "X-Frame-Options": "DENY",
  "Referrer-Policy": "no-referrer",
  "Cross-Origin-Opener-Policy": "same-origin",
  "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=(), interest-cohort=()",
}
SHELL_PATHS = {"/", "/sw.js", "/manifest.json", "/share"}


class SecurityHeadersMiddleware:
  def __init__(self, app, hsts: bool):
    self.app = app
    self.hsts = hsts

  async def __call__(self, scope, receive, send):
    if scope["type"] != "http":
      return await self.app(scope, receive, send)
    path = scope["path"]

    async def send_with_headers(message):
      if message["type"] == "http.response.start":
        headers = MutableHeaders(scope=message)
        for name, value in SECURITY_HEADERS.items():
          if name not in headers:
            headers[name] = value
        if self.hsts and "strict-transport-security" not in headers:
          headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        if "cache-control" not in headers:
          if path.startswith("/api/"):
            headers["Cache-Control"] = "no-store"
          elif path in SHELL_PATHS or path.startswith("/static/"):
            headers["Cache-Control"] = "no-cache"
      await send(message)

    await self.app(scope, receive, send_with_headers)


class BodyLimitMiddleware:
  """Cap request bodies: large only for authenticated multipart API routes, tiny elsewhere."""

  def __init__(self, app, upload_limit: int):
    self.app = app
    self.upload_limit = upload_limit + DEFAULT_BODY_LIMIT

  async def __call__(self, scope, receive, send):
    if scope["type"] != "http" or scope["method"] in ("GET", "HEAD", "OPTIONS"):
      return await self.app(scope, receive, send)
    headers = Headers(scope=scope)
    is_upload = (
      headers.get("content-type", "").lower().startswith("multipart/form-data")
      and scope["path"].startswith("/api/")
    )
    limit = self.upload_limit if is_upload else DEFAULT_BODY_LIMIT
    declared = headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limit:
      response = JSONResponse({"detail": "Request body too large"}, status_code=413)
      return await response(scope, receive, send)

    received = 0

    async def limited_receive():
      nonlocal received
      message = await receive()
      if message["type"] == "http.request":
        received += len(message.get("body", b""))
        if received > limit:
          # A real HTTPException passes through FastAPI's body parsing, which would turn any
          # other exception into a generic 400.
          raise HTTPException(413, "Request body too large")
      return message

    await self.app(scope, limited_receive, send)


def _share_redirect(title: str, text: str, url: str) -> RedirectResponse:
  params = {k: v[:2000] for k, v in (("title", title), ("text", text), ("url", url)) if v}
  if not params:
    return RedirectResponse("/", status_code=303)
  return RedirectResponse("/?" + urlencode({"share": "query", **params}), status_code=303)


def create_app(settings: Settings | None = None) -> FastAPI:
  settings = settings or Settings.from_env()
  if not logging.getLogger().handlers:
    logging.basicConfig(
      level=os.environ.get("LOG_LEVEL", "INFO").upper(),
      format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
  db.require_fts5()
  storage.init_system(settings)
  tempfile.tempdir = str(storage.temp_dir(settings))
  authdb.open_auth_db(settings).close()
  if authdb.bootstrap_admin(settings):
    logging.getLogger("notes").info("Created the initial admin account 'oui'")

  jobs = Jobs(settings)

  @asynccontextmanager
  async def lifespan(_app: FastAPI):
    conn = authdb.open_auth_db(settings)
    try:
      usernames = [u["username"] for u in authdb.list_users(conn)]
    finally:
      conn.close()
    jobs.start(usernames)
    yield
    jobs.stop()

  app = FastAPI(
    title="Oui Notes", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan
  )
  app.state.settings = settings
  app.state.jobs = jobs
  app.state.login_user_limiter = FailureLimiter(max_failures=5, window_seconds=15 * 60)
  app.state.login_ip_limiter = FailureLimiter(max_failures=30, window_seconds=15 * 60)

  # Last added = outermost, so even 413 responses from the body limiter get security headers.
  app.add_middleware(BodyLimitMiddleware, upload_limit=settings.max_upload_bytes)
  app.add_middleware(SecurityHeadersMiddleware, hsts=settings.cookie_secure)

  @app.exception_handler(sqlite3.OperationalError)
  async def database_busy(_request: Request, exc: sqlite3.OperationalError):
    logging.getLogger("notes").warning("Database error: %s", exc)
    return JSONResponse({"detail": "The database is busy, please retry"}, status_code=503)

  for module in (auth, admin, channels, notes, rules, search, files, imports):
    app.include_router(module.router)

  @app.get("/healthz", include_in_schema=False)
  def healthz():
    return {"status": "ok"}

  @app.get("/", include_in_schema=False)
  def index():
    return FileResponse(STATIC_DIR / "index.html", media_type="text/html")

  @app.get("/manifest.json", include_in_schema=False)
  def manifest():
    return FileResponse(STATIC_DIR / "manifest.json", media_type="application/manifest+json")

  @app.get("/sw.js", include_in_schema=False)
  def service_worker():
    return FileResponse(
      STATIC_DIR / "sw.js", media_type="text/javascript", headers={"Service-Worker-Allowed": "/"}
    )

  @app.get("/favicon.ico", include_in_schema=False)
  def favicon():
    return FileResponse(STATIC_DIR / "icons" / "icon-192.png", media_type="image/png")

  # The share target never creates notes itself. The service worker normally intercepts the
  # POST and hands files to the page; this server route is the text-only fallback. Either way
  # the user confirms the destination in the app, using a CSRF-protected API call.
  @app.get("/share", include_in_schema=False)
  def share_get(title: str = "", text: str = "", url: str = ""):
    return _share_redirect(title, text, url)

  @app.post("/share", include_in_schema=False)
  async def share_post(request: Request):
    async with request.form(max_files=5, max_fields=10) as form:
      fields = [form.get(key) for key in ("title", "text", "url")]
    return _share_redirect(*(value if isinstance(value, str) else "" for value in fields))

  app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
  return app
