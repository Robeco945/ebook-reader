# Shelf

A self-hosted web reader for [Project Gutenberg](https://www.gutenberg.org)
ebooks. Browse and search 70,000+ free books, read them in a responsive reader,
and keep your reading progress, highlights and mini library synced across your
own devices. Works as an installable PWA and keeps downloaded books readable
offline.

## Features

- **Catalog** — browse and search 70,000+ Project Gutenberg books through
  [Gutendex](https://gutendex.com), with a Project Gutenberg search fallback when
  Gutendex is unavailable; filter by language and genre/topic.
- **Reader** — continuous reading with page counter and progress bar, auto-scroll
  reader (adjustable RPM), RSVP speed reader, font size A−/A+, in-book search,
  highlights in four colors with margin notes, line bookmarks, dictionary lookup
  for selected words, “Save progress here”, “Mark finished” and download for
  offline reading.
- **Mini library** — statuses (Want to read / Reading / Finished), 1–5 star
  ratings, status filters, EPUB/TXT/HTML upload, Export CSV and a “Sync devices”
  panel.
- **Profiles** — separate shelves, reading progress, highlights and offline
  downloads per profile on the same server; pick a profile per device without
  passwords.
- **Cross-device sync** — each device exports a snapshot to
  `data/sync/<device>.json`; “Sync devices” (or `scripts/sync-reading.sh` /
  `scripts/sync-reading.ps1`) pulls, merges and pushes the snapshots through the
  repository’s git remote, so use a fork or remote you can push to. Uploaded
  books are shared via `data/sync/uploads/`.
- **Offline reading & PWA** — a Service Worker caches the app shell, IndexedDB
  stores downloaded books and progress, highlights/notes are cached locally, and
  the app can be installed to the home screen or desktop.
- **Optional password** — set `APP_PASSWORD` to require a shared login from all
  devices; leave it unset for an open instance.

## Usage

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python app.py
```

Open <http://localhost:5000>.

### Environment variables

| Variable | Default | Purpose |
| --- | --- | --- |
| `APP_PASSWORD` | unset | Shared password for all devices. If unset, the site is open. |
| `EBOOK_DATA_DIR` | `./data` (next to `app.py`) | SQLite database, cached books, sync snapshots and uploads. |
| `PORT` | `5000` | Port for `python app.py`. |
| `COOKIE_SECURE` | `0` | Set to `1` (or `true`) when serving over HTTPS. |

`python app.py` also reads `HOST` (default `0.0.0.0`).

### Production

Run with gunicorn behind HTTPS:

```bash
gunicorn -w 2 -b 0.0.0.0:8000 app:app
```

Put it behind a reverse proxy such as Caddy or nginx, or reach it over a private
network such as Tailscale.

### Backup

Everything persistent lives under the data directory (`./data` by default):
`ebooks.db` (SQLite), `secret_key`, `books/` (cached and uploaded book content)
and `sync/` (device snapshots and uploads). Back up that directory; catalogue
cache files can be re-fetched from Project Gutenberg, but uploaded books live
there and in `data/sync/uploads/`.

## Screenshots

Taken from a live Shelf instance with real reading data.

| Home | My library |
| --- | --- |
| ![Shelf home page](docs/showcase/home.png) | ![My library](docs/showcase/library.png) |

| Reader | Profiles |
| --- | --- |
| ![Reader](docs/showcase/reader.png) | ![Profiles](docs/showcase/profiles.png) |

| Home (mobile) | Reader (mobile) |
| --- | --- |
| ![Shelf home on mobile](docs/showcase/home-mobile.png) | ![Reader on mobile](docs/showcase/reader-mobile.png) |

## Tech

Python, Flask, SQLite, vanilla JavaScript, Service Worker + IndexedDB (PWA and
offline reading), [Gutendex](https://gutendex.com) / Project Gutenberg catalog,
gunicorn.

## License

[MIT](LICENSE) © 2026 Roberto Caretto
