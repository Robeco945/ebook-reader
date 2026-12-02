# Shelf

A small self-hosted web reader for [Project Gutenberg](https://www.gutenberg.org)
ebooks. Browse and search 70,000+ free books, read them in a responsive reader,
and keep your reading progress and mini library on your own server. Works online
and offline, including as an installable PWA.

## Usage

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python app.py
```

Open <http://localhost:5000>.

Optional environment variables:

| Variable | Default | Purpose |
| --- | --- | --- |
| `APP_PASSWORD` | unset | Shared password for all devices. If unset, the site is open. |
| `EBOOK_DATA_DIR` | `./data` | SQLite database, settings and cached books. |
| `PORT` | `5000` | Port for `python app.py`. |
| `COOKIE_SECURE` | `0` | Set to `1` when serving over HTTPS. |

For production, run it with gunicorn behind HTTPS:

```bash
gunicorn -w 2 -b 0.0.0.0:8000 app:app
```

Use Tailscale or a reverse proxy such as Caddy/nginx to keep it private. Data
lives in `data/`; back up `data/ebooks.db`.

## Tech

Python, Flask, SQLite, vanilla JavaScript, Service Worker + IndexedDB (PWA and
offline reading), [Gutendex](https://gutendex.com) / Project Gutenberg catalog,
gunicorn.
