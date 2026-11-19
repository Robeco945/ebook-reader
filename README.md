# Shelf

A small, self-hosted web reader for [Project Gutenberg](https://www.gutenberg.org) ebooks. Browse and search a catalog of 70,000+ free books, read them in a clean responsive reader, and keep your reading position and mini library on your own server.

Built with Flask and SQLite, no build step, no JavaScript framework. Catalog metadata and covers come from the [Gutendex](https://gutendex.com) API, with a fast Project Gutenberg search fallback and a persistent local cache.

## Features

- Popular books, title/author search, language filter (language filtering applies to Gutendex results)
- Responsive reader for desktop and phone with adjustable text size and consistent book-style page numbers
- Reading progress saved automatically and resumed on any device
- Multiple profiles with separate libraries, progress and downloads — no profile passwords
- Mini library with Want to read / Reading / Finished shelves, page position, percentage and optional 1–5 star ratings
- "Continue reading" shelf on the home page
- Goodreads-compatible CSV export of your library
- Optional single shared password for semi-public access
- Server-side cache of downloaded book text so re-reads are fast
- Installable PWA with an app icon, standalone display and offline fallback
- Download books for offline reading; progress made offline syncs when the server is reachable again

## Requirements

- Python 3.10+
- Internet access on the server (first time a book is opened, it is downloaded from Project Gutenberg)
- Linux for production (gunicorn); development works on Windows/macOS/Linux

## Local development

```bash
python -m venv .venv
# Linux/macOS
source .venv/bin/activate
# Windows (Git Bash)
source .venv/Scripts/activate

pip install -r requirements.txt
python app.py
```

Open <http://localhost:5000>.

On Windows, gunicorn is skipped automatically (it is Linux/macOS only).

## Configuration

All configuration is environment variables:

| Variable | Default | Purpose |
| --- | --- | --- |
| `APP_PASSWORD` | unset | Shared password for all devices. If unset, the site is open. |
| `SECRET_KEY` | generated | Flask session signing key. Generated once into `data/secret_key` if unset. Set it explicitly in production. |
| `COOKIE_SECURE` | `0` | Set to `1` when serving over HTTPS so the login cookie is secure-only. |
| `EBOOK_DATA_DIR` | `./data` | Where SQLite DB, settings and cached books are stored. |
| `HOST` | `0.0.0.0` | Bind address for `python app.py`. |
| `PORT` | `5000` | Bind port for `python app.py`. |
| `FLASK_DEBUG` | `0` | Set to `1` for auto-reload during development. |

## Deploying on a Linux laptop

The app is small enough to run on any always-on Linux machine. Two gunicorn workers are plenty for personal use.

The repository is private, so use an SSH key configured on the server (or clone over HTTPS with a personal access token):

```bash
git clone git@github.com:Robeco945/ebook-reader.git
cd ebook-reader
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

Create `/etc/shelf.env` (readable only by root and the service user):

```ini
APP_PASSWORD=choose-a-long-shared-password
SECRET_KEY=generate-a-long-random-string
COOKIE_SECURE=0
```

Generate a key with:

```bash
python3 -c "import secrets; print(secrets.token_hex(32))"
```

Create `/etc/systemd/system/shelf.service`:

```ini
[Unit]
Description=Shelf ebook reader
After=network-online.target
Wants=network-online.target

[Service]
User=youruser
WorkingDirectory=/home/youruser/ebook-reader
EnvironmentFile=/etc/shelf.env
ExecStart=/home/youruser/ebook-reader/.venv/bin/gunicorn -w 2 -b 0.0.0.0:8000 app:app
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

Enable and start it:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now shelf
sudo systemctl status shelf
```

### Accessing it from your devices

- **Same Wi-Fi:** `http://<linux-laptop-ip>:8000` (for example `http://192.168.1.20:8000`). Allow port 8000 in the firewall if needed.
- **Anywhere (recommended):** install [Tailscale](https://tailscale.com) on the Linux laptop and your phone/laptops, then open `http://<tailscale-ip>:8000`. Tailscale keeps it private to your devices without exposing it to the internet.
- **HTTPS on Tailscale:** `tailscale serve --bg 8000`, then use the HTTPS URL it prints and set `COOKIE_SECURE=1` in `/etc/shelf.env`. This is required if you want to install the Android PWA.
- **Public internet:** put Caddy or nginx in front with HTTPS, set `COOKIE_SECURE=1`, and keep `APP_PASSWORD` enabled.

### Installing on Android (PWA)

Shelf is a Progressive Web App, so it installs from Chrome without a separate APK:

1. Serve the site over **HTTPS** (Tailscale Serve or Caddy; service workers do not run on plain HTTP except `localhost`).
2. Open the site in Chrome on the phone.
3. Tap the **Install app** button that appears in the header, or use Chrome's menu → **Add to Home screen**.
4. Launch Shelf from the home screen; it opens standalone without browser chrome.

The service worker caches the app shell so repeat loads are instant. Icons and the web manifest live in `static/` and `static/icons/`; bump `CACHE_VERSION` in `static/sw.js` after changing cached static files so installed clients pick up the new version.

### Correcting reading progress

Scroll to the page where you actually left off, then click **Save progress here**.
This replaces saved progress even if the book was marked Finished, returns it to
Reading, and clears the old line bookmark so reopening uses the corrected page.
The correction is kept when offline progress or other devices sync. Update the app
on each device so they all understand progress corrections. Scrolling to the end
no longer marks a book finished automatically; use **Mark finished** when done.

### Offline reading and progress sync

In the reader, tap the download icon to store the book on that device (IndexedDB). Downloaded books appear under **My library → Downloads** and open in the offline reader. When the server is unreachable, the installed app opens the Downloads page instead of a dead end.

- Progress made offline is stored locally and queued; it syncs automatically the next time the app loads with the server reachable, or when the phone reconnects.
- Downloads are per-device, per-browser and per-profile. Clearing site data or uninstalling the PWA removes them.
- Removing a download only removes the local copy; the server-side library entry and progress remain.
- Offline downloads require HTTPS (or `localhost`), same as the service worker.

### Profiles

Use the profile chip in the header (or go to `/profiles`) to create and switch profiles. Each profile has its own library, progress, ratings and per-device offline downloads. Profiles require no password; they are convenience shelves, not a security boundary. If the server is reachable by other people, set `APP_PASSWORD` for the whole site.

Existing data is migrated to a default **Reader** profile. The library shows the last saved page position along with the percentage. Pages are fixed reference pages based on the text (about 300 words per page), so the numbering is the same on phone and laptop; it is not the original publisher's pagination, which Gutenberg files do not contain.

### Trying it on your phone

- **Quick UI check over LAN:** open `http://<server-ip>:8000` on the phone (allow the port in the firewall). PWA install and offline storage require HTTPS, so this is only for checking layout and reading.
- **Full PWA/offline test:** use Tailscale Serve (`tailscale serve --bg 8000`) and open the printed HTTPS URL, or place the app behind Caddy with HTTPS. Then use Chrome's **Install app**.
- An installed PWA is tied to the origin it was installed from. Install from the final server URL, not a temporary tunnel.

### Data and backups

Everything lives in `data/`:

- `data/ebooks.db` — library entries, progress, ratings
- `data/books/` — cached book text and metadata (safe to delete; it will re-download)
- `data/secret_key` — generated session key (keep it if you want logins to survive restarts)

Back up the `data/` directory, or at minimum `data/ebooks.db`.

## Goodreads

There is no automatic Goodreads sync (their public API was discontinued in 2020). Instead, **My library → Export CSV** produces a Goodreads import-compatible file that you can upload at <https://www.goodreads.com/review/import>. Finished books map to the `read` shelf, in-progress books to `currently-reading`, and unread ones to `to-read`. Ratings are included.

## Notes and limitations

- Only HTML and plain-text editions are rendered in the reader. EPUB-only titles show a Gutenberg link instead.
- Gutendex is an unofficial catalog API. If it fails, search falls back to Project Gutenberg's own search pages; results are cached on disk so repeat searches and Load More are fast. Book content can also fall back to direct Gutenberg URLs when Gutendex is unavailable.
- Book HTML is sanitized (scripts, styles, iframes, event handlers removed) before it reaches the browser.
- This is a single-user, shared-password app. It is not designed for public multiuser hosting.
- The cache and SQLite database are per-server; running multiple server instances with separate data directories will not share progress.

## API overview

The app uses a small JSON API internally:

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/books?search=&language=&page=` | Catalog search / popular books |
| `GET` | `/api/book/<id>/content` | Sanitized book HTML (cached) |
| `GET` | `/api/library` | All library entries |
| `GET` | `/api/library/<id>` | One library entry |
| `PUT` | `/api/library/<id>` | Add/update a library entry |
| `DELETE` | `/api/library/<id>` | Remove a library entry |
| `GET` | `/library/export.csv` | Goodreads-compatible CSV export |
