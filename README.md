# Oui Notes

A self-hosted, multi-user note-taking app that feels like a private chat server: notes live in **channels**, you capture by typing, pasting or dropping files, and everything is searchable (including text inside images).

FastAPI + SQLite (WAL, FTS5) on the back end; plain HTML/CSS/ES modules on the front end (no build step, no CDN). Installable as a PWA with Android share-sheet support.

## Features

- **Channels**: create, rename, drag-to-reorder (or menu, for touch), delete. Mobile drawer layout.
- **Capture**: Markdown (code blocks, links, `#tags`, interactive `- [ ]` checklists), clipboard image paste, drag-and-drop, file picker, automatic link previews.
- **Post actions**: edit, delete, pin to the channel header, move to another channel.
- **Auto-sort rules**: ordered if/then rules run on every new note. Conditions: keyword, regex (case-insensitive or sensitive), `#tag`, link domain, attachment type (`image`, `pdf`, `audio`, `file`). Actions: move to a channel and/or add tags. The first matching rule with a channel decides routing; tags from all matching rules accumulate and later rules can react to them. The bolt button in the composer switches rules on or off (remembered per browser); with it off, notes stay in the current channel.
- **Search**: FTS5 across note text, tags, file names and OCR text (Tesseract runs in the background on uploaded images).
- **Discord import**: DiscordChatExporter ZIP, with channels, timestamps, pins and attachments.
- **Accounts**: only `oui` (admin) creates users; per-user isolated database and upload folder; admin panel with usage stats; every user can change their password and revoke sessions.

## Storage layout

```
/data/storage/                          (host: /mnt/data/storage)
  _system/auth.db                       accounts, password hashes, sessions
  _system/archive/                      folders of deleted users kept on request
  <username>/notes/notes.db             that user's notes, rules, FTS index
  <username>/notes/uploads/<uuid>       that user's attachments (never served statically)
```

## Run locally (development)

```bash
python -m venv .venv && . .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt                 # Windows pulls python-magic-bin automatically
pytest                                              # the full suite, no Docker or Tesseract needed

export STORAGE_ROOT=./storage ADMIN_INITIAL_PASSWORD='a long password' COOKIE_SECURE=false
uvicorn app.main:create_app --factory --port 8000   # http://localhost:8000, user "oui"
```

OCR needs the `tesseract` binary; without it uploads still work and OCR is simply skipped. Run a **single** worker: SQLite writers, the OCR queue and login throttling live in one process.

## Configuration

| Variable | Default | Meaning |
| --- | --- | --- |
| `ADMIN_INITIAL_PASSWORD` | none | Creates admin `oui` on first start when no admin exists. At least 10 characters; the placeholder from `.env.example` is rejected. Ignored afterwards. |
| `SESSION_TTL_DAYS` | `30` | Login lifetime. |
| `MAX_UPLOAD_MB` | `250` | Largest request (attachments or an import ZIP). Imports may expand to 4x this. Keep nginx `client_max_body_size` at or above it. |
| `COOKIE_SECURE` | `true` | Session cookie over HTTPS only. Set `false` only for local HTTP. |
| `LINK_PREVIEWS` | `true` | Server-side OpenGraph fetching (private and internal addresses are always blocked). |
| `OCR_LANGS` | `eng+fra` | Tesseract languages (the image ships `eng` and `fra`). |
| `APP_UID` / `APP_GID` | `1000` | Build args: container user. Must match the owner of the storage folder. |

## Deploy with Docker Compose / Portainer

1. **Prepare the host folder** (ownership must match `APP_UID:APP_GID`):
   ```bash
   sudo mkdir -p /mnt/data/storage
   stat -c '%u:%g' /mnt/data/storage          # e.g. 1000:1000
   sudo chown 1000:1000 /mnt/data/storage     # use the values you intend to build with
   sudo chmod 750 /mnt/data/storage
   ```
2. **Configure**: `cp .env.example .env`, set `ADMIN_INITIAL_PASSWORD` (and `APP_UID`/`APP_GID` if not 1000).
3. **Start**: `docker compose up -d --build`. The app listens on `127.0.0.1:8085` only.
4. Sign in as `oui` through nginx (below), then create other accounts from the shield icon.

**Portainer**: *Stacks → Add stack → Repository* (`https://github.com/Galactic57/oui-notes`, compose path `docker-compose.yml`). Portainer builds the image from the Dockerfile. Enter the variables from `.env.example` under *Environment variables* (including `APP_UID`/`APP_GID`), then *Deploy the stack*. Requires Docker Compose v2.24+.
A stack pasted into the *Web editor* cannot run `build:`. In that case build the image on the host first (`docker build -t oui-notes:latest --build-arg UID=1000 --build-arg GID=1000 .`) and delete the `build:` section from the pasted file.

The container runs as a non-root user with a read-only root filesystem, all capabilities dropped and `no-new-privileges`. Check health with `docker ps` (`healthy`) or `curl http://127.0.0.1:8085/healthz`.

## Nginx and HTTPS

The ready-made site is `deploy/notes.ouiserver.fr.nginx.conf` (it proxies to `127.0.0.1:8085`, allows 250 MB bodies and rate-limits the login endpoint). The file has two stages because nginx will not load a TLS block before the certificate exists:

```bash
sudo cp deploy/notes.ouiserver.fr.nginx.conf /etc/nginx/sites-available/notes.ouiserver.fr
sudo ln -s /etc/nginx/sites-available/notes.ouiserver.fr /etc/nginx/sites-enabled/
sudo mkdir -p /var/www/certbot
sudo nginx -t && sudo systemctl reload nginx                          # stage 1: port 80 only
sudo certbot certonly --webroot -w /var/www/certbot -d notes.ouiserver.fr
# uncomment the "STEP 2" server block in the file, then:
sudo nginx -t && sudo systemctl reload nginx
```

Use `certonly --webroot` (not `certbot --nginx`, which would turn the redirect block into a redirect loop). Renewal is handled by certbot's timer; verify with `sudo certbot renew --dry-run`. DNS for `notes.ouiserver.fr` must point at the server first.

## Importing from Discord

1. Export with [DiscordChatExporter](https://github.com/Tyrrrz/DiscordChatExporter) in **JSON** format with **`--media`** so attachments are downloaded, for example:
   ```
   DiscordChatExporter.Cli export -t <token> -c <channel id> -f Json --media
   DiscordChatExporter.Cli exportguild -t <token> -g <server id> -f Json --media
   ```
2. Zip the output folder: the `.json` files together with their `*_Files` media folders.
3. In Oui Notes: *Settings → Import*, choose the ZIP.

Channels are created (or merged into an existing channel with the same name), original timestamps and pinned state are kept, attachments are re-validated, stripped of EXIF and stored under random UUIDs, and images are queued for OCR. Importing the same export again skips messages already imported. System messages (joins, pin notices) and empty messages are skipped, and author names are not imported. Attachments not downloaded by the exporter become plain links. Very large single channels (JSON over 128 MB) should be exported in date ranges.

## Phone: install and share

Open the site in Chrome on Android and use *Install app*. Afterwards "Oui Notes" appears in the system share sheet: shared text, URLs and images are held locally, then you pick a channel or **Auto-sort** and confirm. iOS Safari does not support the Web Share Target API (installing to the home screen still works). The service worker caches only the static app shell; it never caches API data and has no offline queue.

## Security notes

- **Isolation**: usernames match `^[a-z0-9_]{2,32}$` (and `_system` is reserved); every path is resolved and checked to stay inside the owner's folder; every authenticated query runs on the caller's own database, using the username from the server-side session, never from the request.
- **Sessions**: Argon2id hashes, random tokens stored only as SHA-256, `HttpOnly; Secure; SameSite=Strict` cookie (`__Host-` prefixed), per-session CSRF token plus Origin check on every state-changing request, failed-login throttling by account and by IP.
- **Uploads**: type decided by libmagic, never by name or client header; HTML, SVG, scripts and executables are rejected; images are validated and re-encoded without EXIF/XMP; files get UUID names and are served only through `/api/files/<id>` with `Content-Security-Policy: default-src 'none'; sandbox`, `nosniff`, and `attachment` disposition for anything that is not an image, audio or mp4/webm.
- **Front end**: Markdown is escaped, rendered, then sanitised by the bundled DOMPurify; the page CSP forbids inline scripts, inline styles and any external origin.
- **Link previews**: the server resolves each host itself, refuses non-public addresses, ports other than 80/443 and every redirect hop that violates this, and connects to the validated IP.
- **Admin**: `oui` is the only administrator and cannot be disabled or deleted. Deleting a user either purges the folder or moves it to `_system/archive`.
- Behind nginx the app trusts `X-Forwarded-For` (`FORWARDED_ALLOW_IPS=*`); this is safe only because the port is published on `127.0.0.1` and nginx overwrites that header.

## Backups

SQLite runs in WAL mode, so copy databases with `sqlite3 <db> ".backup <dest>"` or snapshot while the container is stopped. Back up the whole `/mnt/data/storage` tree: databases and uploads belong together.

## Troubleshooting

- *Container restarts, log says `ADMIN_INITIAL_PASSWORD`*: set a real password (10+ characters) in `.env` for the first start.
- *`PermissionError` writing to `/data/storage`*: the host folder owner differs from `APP_UID:APP_GID`; fix with `chown`, or rebuild with matching values.
- *Login works but you are logged out immediately*: the site must be served over HTTPS (cookie is `Secure`); for local HTTP set `COOKIE_SECURE=false`.
- *403 "Cross-origin request blocked"*: nginx must forward the original `Host` (`proxy_set_header Host $host;`, as in the shipped config).

## Tests

`pytest` covers path traversal and user isolation, auth and admin RBAC (including an audit of every route), upload filtering and EXIF stripping, auto-sort rules, FTS5 search and OCR indexing, link-preview SSRF protection, the PWA files, and Discord ZIP import (including zip-slip and zip-bomb cases). OCR is mocked, so Tesseract is not required.
