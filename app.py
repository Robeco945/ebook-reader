from __future__ import annotations

import base64
import csv
import gzip
import hmac
from html.parser import HTMLParser
import html as htmllib
import io
import json
import mimetypes
import os
import posixpath
import queue
import re
import secrets
import socket
import sqlite3
import subprocess
import threading
import time
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, unquote, urljoin, urlparse

import requests
from flask import (
    Flask,
    Response,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    send_from_directory,
    session,
    url_for,
)
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("EBOOK_DATA_DIR", BASE_DIR / "data"))
BOOK_CACHE_DIR = DATA_DIR / "books"
SYNC_DIR = DATA_DIR / "sync"
SYNC_UPLOADS_DIR = SYNC_DIR / "uploads"
DB_PATH = DATA_DIR / "ebooks.db"

GUTENDEX_BASE = os.environ.get(
    "GUTENDEX_BASE", "https://gutendex.com/books"
).rstrip("/")
GUTENBERG_BASE = "https://www.gutenberg.org"
USER_AGENT = "Shelf/1.0 (personal Project Gutenberg reader)"
REQUEST_TIMEOUT = 30
METADATA_TIMEOUT = 15
CATALOG_TIMEOUT = 5
CATALOG_REFRESH_TIMEOUT = 45
CATALOG_FALLBACK_TIMEOUT = 15
CATALOG_TTL = 7 * 24 * 3600
CATALOG_CACHE_LIMIT = 500

STATUS_LABELS = {"want": "Want to read", "reading": "Reading", "finished": "Finished"}
VALID_STATUSES = set(STATUS_LABELS)
SHELF_MAP = {"finished": "read", "reading": "currently-reading", "want": "to-read"}
GOODREADS_HEADER = [
    "Title",
    "Author",
    "ISBN",
    "ISBN13",
    "My Rating",
    "Average Rating",
    "Publisher",
    "Binding",
    "Year Published",
    "Original Publication Year",
    "Date Read",
    "Date Added",
    "Bookshelves",
    "Bookshelves with positions",
    "Exclusive Shelf",
    "My Review",
    "Spoiler",
    "Private Notes",
    "Read Count",
    "Owned Copies",
]

SCHEMA_PROFILES = """
CREATE TABLE IF NOT EXISTS profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""

SCHEMA_LIBRARY = """
CREATE TABLE IF NOT EXISTS library (
    profile_id INTEGER NOT NULL,
    book_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    author TEXT NOT NULL DEFAULT '',
    cover TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'reading'
        CHECK (status IN ('want', 'reading', 'finished')),
    percent REAL NOT NULL DEFAULT 0,
    page INTEGER,
    page_total INTEGER,
    bookmark_word INTEGER,
    bookmark_text TEXT,
    rating INTEGER,
    added_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    finished_at TEXT,
    progress_revision INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (profile_id, book_id)
);
"""

SCHEMA_INDEXES = """
CREATE INDEX IF NOT EXISTS idx_library_profile_status
    ON library(profile_id, status);
CREATE INDEX IF NOT EXISTS idx_library_profile_updated
    ON library(profile_id, updated_at);
"""

SCHEMA_CATALOG = """
CREATE TABLE IF NOT EXISTS catalog_cache (
    cache_key TEXT PRIMARY KEY,
    payload TEXT NOT NULL,
    fetched_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_catalog_cache_fetched
    ON catalog_cache(fetched_at);
"""

SCHEMA_HIGHLIGHTS = """
CREATE TABLE IF NOT EXISTS highlights (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id INTEGER NOT NULL,
    book_id INTEGER NOT NULL,
    start_word INTEGER NOT NULL,
    end_word INTEGER NOT NULL,
    color TEXT NOT NULL DEFAULT 'amber',
    quote TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    page INTEGER,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_highlights_profile_book
    ON highlights(profile_id, book_id, start_word);
"""

SCHEMA_TOMBSTONES = """
CREATE TABLE IF NOT EXISTS sync_tombstones (
    entity_type TEXT NOT NULL,
    entity_key TEXT NOT NULL,
    deleted_at TEXT NOT NULL,
    PRIMARY KEY (entity_type, entity_key)
);
"""

LOCAL_BOOK_ID_MIN = 10_000_000
VALID_HIGHLIGHT_COLORS = {"amber", "sage", "sky", "rose"}


def ensure_data_dir() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    BOOK_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    SYNC_DIR.mkdir(parents=True, exist_ok=True)
    SYNC_UPLOADS_DIR.mkdir(parents=True, exist_ok=True)


def load_secret_key() -> str:
    env_key = os.environ.get("SECRET_KEY", "").strip()
    if env_key:
        return env_key
    ensure_data_dir()
    key_file = DATA_DIR / "secret_key"
    try:
        key = key_file.read_text("utf-8").strip()
        if key:
            return key
    except FileNotFoundError:
        pass
    key = secrets.token_hex(32)
    key_file.write_text(key, "utf-8")
    try:
        os.chmod(key_file, 0o600)
    except OSError:
        pass
    return key


ensure_data_dir()

app = Flask(__name__)
app.config.update(
    SECRET_KEY=load_secret_key(),
    MAX_CONTENT_LENGTH=64 * 1024 * 1024,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "").lower()
    in {"1", "true", "yes"},
    PERMANENT_SESSION_LIFETIME=timedelta(days=365),
)
app.json.ensure_ascii = False
app.json.sort_keys = False

APP_PASSWORD = os.environ.get("APP_PASSWORD", "")

_http = requests.Session()
_http.headers.update(
    {
        "User-Agent": USER_AGENT,
        "Accept": "application/json, text/html;q=0.9, text/plain;q=0.8",
    }
)
_retry = Retry(
    total=2,
    connect=2,
    read=2,
    backoff_factor=0.5,
    status_forcelist=(429, 500, 502, 503, 504),
    allowed_methods=frozenset({"GET"}),
)
_http.mount("https://", HTTPAdapter(max_retries=_retry))


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def get_db() -> sqlite3.Connection:
    if "db" not in g:
        conn = sqlite3.connect(DB_PATH, timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        g.db = conn
    return g.db


@app.teardown_appcontext
def close_db(_exc: BaseException | None) -> None:
    db = g.pop("db", None)
    if db is not None:
        db.close()


def ensure_default_profile(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT id FROM profiles ORDER BY id LIMIT 1").fetchone()
    if row:
        return int(row["id"])
    cursor = conn.execute(
        "INSERT INTO profiles (name, created_at) VALUES (?, ?)",
        ("Reader", utcnow()),
    )
    return int(cursor.lastrowid)


def init_db() -> None:
    ensure_data_dir()
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        conn.executescript(SCHEMA_PROFILES)
        default_profile_id = ensure_default_profile(conn)

        columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(library)")
        }
        if columns and "profile_id" not in columns:
            conn.executescript("ALTER TABLE library RENAME TO library_legacy;")
            conn.executescript(SCHEMA_LIBRARY)
            conn.execute(
                """
                INSERT INTO library
                    (profile_id, book_id, title, author, cover, status, percent,
                     rating, added_at, updated_at, finished_at)
                SELECT ?, book_id, title, author, cover, status, percent,
                       rating, added_at, updated_at, finished_at
                FROM library_legacy
                """,
                (default_profile_id,),
            )
            conn.executescript("DROP TABLE library_legacy;")
        else:
            conn.executescript(SCHEMA_LIBRARY)
            if columns and "page" not in columns:
                conn.execute("ALTER TABLE library ADD COLUMN page INTEGER")
                conn.execute("ALTER TABLE library ADD COLUMN page_total INTEGER")
            if columns and "bookmark_word" not in columns:
                conn.execute("ALTER TABLE library ADD COLUMN bookmark_word INTEGER")
            if columns and "bookmark_text" not in columns:
                conn.execute("ALTER TABLE library ADD COLUMN bookmark_text TEXT")

        if columns and "progress_revision" not in columns and "profile_id" in columns:
            conn.execute(
                "ALTER TABLE library ADD COLUMN progress_revision INTEGER NOT NULL DEFAULT 0"
            )

        conn.executescript(SCHEMA_INDEXES)
        conn.executescript(SCHEMA_CATALOG)
        conn.executescript(SCHEMA_HIGHLIGHTS)
        conn.executescript(SCHEMA_TOMBSTONES)

        page_version = conn.execute("PRAGMA user_version").fetchone()[0]
        if page_version < 2:
            conn.execute("UPDATE library SET page = NULL, page_total = NULL")
            conn.execute("PRAGMA user_version = 2")

        conn.commit()


_MARC_SUBFIELD_RE = re.compile(r"\s*\$[a-z]\s*")
_TITLE_RESPONSIBILITY_RE = re.compile(r"\s*/\s*\$c\b.*$", re.I)
_SPACE_BEFORE_PUNCT_RE = re.compile(r"\s+([:;,.!?])")


def clean_title(value) -> str:
    title = " ".join(str(value or "").split())
    title = _TITLE_RESPONSIBILITY_RE.sub("", title)
    title = _MARC_SUBFIELD_RE.sub(" ", title)
    title = _SPACE_BEFORE_PUNCT_RE.sub(r"\1", title)
    title = " ".join(title.split()).strip(" :;,/")
    return title or "Untitled"


def clean_existing_titles() -> None:
    with sqlite3.connect(DB_PATH) as conn:
        rows = conn.execute(
            "SELECT profile_id, book_id, title FROM library"
        ).fetchall()
        for profile_id, book_id, title in rows:
            cleaned = clean_title(title)
            if cleaned != title:
                conn.execute(
                    "UPDATE library SET title = ? "
                    "WHERE profile_id = ? AND book_id = ?",
                    (cleaned, profile_id, book_id),
                )
        conn.commit()


init_db()
clean_existing_titles()


def cover_hue(text: str) -> int:
    return sum(ord(ch) for ch in (text or "")) % 360


def safe_next(target: str | None) -> str:
    if target and target.startswith("/") and not target.startswith("//"):
        return target
    return url_for("index")


def get_current_profile():
    cached = g.get("current_profile")
    if cached is not None:
        return cached

    db = get_db()
    row = None
    selected = session.get("profile_id")
    if selected is not None:
        row = db.execute(
            "SELECT * FROM profiles WHERE id = ?", (selected,)
        ).fetchone()
    if row is None:
        row = db.execute("SELECT * FROM profiles ORDER BY id LIMIT 1").fetchone()
        if row is not None:
            session["profile_id"] = row["id"]
            session.permanent = True
    g.current_profile = row
    return row


def active_profile_id() -> int:
    profile = get_current_profile()
    return int(profile["id"]) if profile is not None else 1


def profile_url(target: str, profile_id: int) -> str:
    separator = "&" if "?" in target else "?"
    return f"{target}{separator}profile={profile_id}"


@app.context_processor
def inject_globals() -> dict:
    profile = get_current_profile()
    count = 0
    if profile is not None and (not APP_PASSWORD or session.get("auth")):
        try:
            row = get_db().execute(
                "SELECT COUNT(*) AS n FROM library WHERE profile_id = ?",
                (profile["id"],),
            ).fetchone()
            count = row["n"] if row else 0
        except sqlite3.Error:
            pass

    profile_data = None
    if profile is not None:
        profile_data = {
            "id": int(profile["id"]),
            "name": profile["name"],
            "initial": (profile["name"] or "?")[:1].upper(),
            "hue": cover_hue(profile["name"]),
        }

    return {
        "auth_enabled": bool(APP_PASSWORD),
        "library_count": count,
        "cover_hue": cover_hue,
        "current_profile": profile_data,
    }


@app.template_filter("nicedate")
def nicedate(value: str | None) -> str:
    if not value:
        return ""
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return value
    return f"{dt:%b} {dt.day}, {dt.year}"


@app.after_request
def add_security_headers(response: Response) -> Response:
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    return response


@app.before_request
def check_auth():
    if not APP_PASSWORD:
        return None
    endpoint = request.endpoint or ""
    if endpoint in {
        "login",
        "static",
        "manifest",
        "service_worker",
        "downloads",
        "offline_reader",
    }:
        return None
    if session.get("auth"):
        return None
    if request.path.startswith("/api/"):
        return jsonify({"error": "Authentication required."}), 401
    return redirect(url_for("login", next=request.full_path.rstrip("?")))


@app.route("/login", methods=["GET", "POST"])
def login():
    if not APP_PASSWORD:
        return redirect(url_for("index"))
    error = ""
    target = safe_next(request.values.get("next"))
    if request.method == "POST":
        supplied = request.form.get("password", "")
        if hmac.compare_digest(supplied, APP_PASSWORD):
            session.clear()
            session["auth"] = True
            session.permanent = True
            return redirect(target)
        time.sleep(0.4)
        error = "That password is not right."
    return render_template("login.html", error=error, next=target)


@app.get("/logout")
def logout():
    session.clear()
    return redirect(url_for("login") if APP_PASSWORD else url_for("index"))


def pretty_author(name: str) -> str:
    name = " ".join((name or "").split())
    if "," in name:
        last, first = name.split(",", 1)
        first = first.strip()
        if first:
            return f"{first} {last.strip()}"
    return name


def _pick_format(formats: dict, prefix: str, preferred: tuple[str, ...] = ()) -> str:
    keys = [key for key in formats if key.lower().startswith(prefix)]
    for wanted in preferred:
        for key in keys:
            if wanted in key.lower() and formats[key]:
                return formats[key]
    for key in keys:
        if formats[key]:
            return formats[key]
    return ""


def normalize_book(item: dict) -> dict:
    formats = item.get("formats") or {}
    authors = ", ".join(
        pretty_author(author.get("name", ""))
        for author in (item.get("authors") or [])
        if author.get("name")
    )
    languages = item.get("languages") or []
    return {
        "id": item.get("id"),
        "title": clean_title(item.get("title")),
        "author": authors or "Unknown author",
        "cover": _pick_format(formats, "image/jpeg"),
        "html_url": _pick_format(formats, "text/html", preferred=("utf-8",)),
        "text_url": _pick_format(
            formats, "text/plain", preferred=("utf-8", "us-ascii")
        ),
        "epub_url": _pick_format(formats, "application/epub+zip"),
        "language": languages[0] if languages else "",
        "download_count": item.get("download_count") or 0,
    }


_catalog_inflight: set[str] = set()
_catalog_inflight_lock = threading.Lock()


def catalog_cache_key(params: dict) -> str:
    return json.dumps(params, sort_keys=True, separators=(",", ":"))


def read_catalog_cache(key: str):
    try:
        with sqlite3.connect(DB_PATH, timeout=10) as conn:
            row = conn.execute(
                "SELECT payload, fetched_at FROM catalog_cache "
                "WHERE cache_key = ?",
                (key,),
            ).fetchone()
    except sqlite3.Error:
        return None
    if not row:
        return None
    try:
        payload = json.loads(row[0])
    except (TypeError, ValueError):
        return None
    return payload, int(row[1])


def write_catalog_cache(key: str, payload: dict) -> None:
    try:
        with sqlite3.connect(DB_PATH, timeout=15) as conn:
            conn.execute(
                """
                INSERT INTO catalog_cache (cache_key, payload, fetched_at)
                VALUES (?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    payload = excluded.payload,
                    fetched_at = excluded.fetched_at
                """,
                (key, json.dumps(payload, ensure_ascii=False), int(time.time())),
            )
            conn.execute(
                """
                DELETE FROM catalog_cache
                WHERE cache_key NOT IN (
                    SELECT cache_key FROM catalog_cache
                    ORDER BY fetched_at DESC LIMIT ?
                )
                """,
                (CATALOG_CACHE_LIMIT,),
            )
            conn.commit()
    except sqlite3.Error:
        app.logger.warning("Could not write catalog cache", exc_info=True)


def fetch_catalog_remote(params: dict, timeout: int) -> dict:
    response = requests.get(
        f"{GUTENDEX_BASE}/",
        params=params,
        timeout=timeout,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
        },
    )
    response.raise_for_status()
    return response.json()


class GutenbergSearchParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.items: list[dict] = []
        self.current: dict | None = None
        self.capture: str | None = None

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        classes = set((values.get("class") or "").split())

        if tag == "li" and "booklink" in classes:
            self.current = {
                "id": None,
                "title": "",
                "author": "",
                "cover": "",
                "downloads": 0,
            }
            self.items.append(self.current)
            self.capture = None
            return

        if self.current is None:
            return

        if tag == "a" and "link" in classes:
            href = values.get("href") or ""
            match = re.match(r"^/ebooks/(\d+)$", href)
            if match:
                self.current["id"] = int(match.group(1))
        elif tag == "img" and "cover-thumb" in classes:
            src = values.get("src") or ""
            if src:
                self.current["cover"] = urljoin(GUTENBERG_BASE, src)
        elif tag == "span":
            if "title" in classes:
                self.capture = "title"
                self.current["title"] = ""
            elif "subtitle" in classes:
                self.capture = "author"
                self.current["author"] = ""
            elif "extra" in classes:
                self.capture = "extra"
                self.current["extra"] = ""

    def handle_data(self, data):
        if self.current is not None and self.capture:
            self.current[self.capture] = (
                self.current.get(self.capture, "") + data
            )

    def handle_endtag(self, tag):
        if tag == "span":
            self.capture = None
        elif tag == "li":
            self.current = None
            self.capture = None


def normalize_gutenberg_item(item: dict) -> dict:
    book_id = int(item["id"])
    title = clean_title(item.get("title")) or f"Book #{book_id}"
    author = " ".join((item.get("author") or "").split()) or "Unknown author"
    cover = item.get("cover") or (
        f"https://www.gutenberg.org/cache/epub/{book_id}/"
        f"pg{book_id}.cover.medium.jpg"
    )
    extra = item.get("extra") or ""
    match = re.search(r"([\d,]+)\s+downloads", extra, re.I)
    downloads = int(match.group(1).replace(",", "")) if match else 0
    return {
        "id": book_id,
        "title": title,
        "author": author,
        "cover": cover,
        "html_url": f"https://www.gutenberg.org/ebooks/{book_id}.html.images",
        "text_url": f"https://www.gutenberg.org/ebooks/{book_id}.txt.utf-8",
        "epub_url": f"https://www.gutenberg.org/ebooks/{book_id}.epub3.images",
        "language": "",
        "download_count": downloads,
    }


def fetch_gutenberg_fallback(params: dict) -> dict:
    search = " ".join((params.get("search") or "").split())
    topic = " ".join((params.get("topic") or "").split())
    if topic and not search:
        search = topic
    try:
        page = max(1, int(params.get("page", 1)))
    except (TypeError, ValueError):
        page = 1

    query = {"start_index": (page - 1) * 25 + 1}
    if search:
        query["query"] = search
    else:
        query["sort_order"] = "downloads"

    response = requests.get(
        f"{GUTENBERG_BASE}/ebooks/search/",
        params=query,
        timeout=CATALOG_FALLBACK_TIMEOUT,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "text/html",
        },
    )
    response.raise_for_status()

    parser = GutenbergSearchParser()
    parser.feed(response.text)
    results = [
        normalize_gutenberg_item(item)
        for item in parser.items
        if item.get("id") is not None
    ]

    return {
        "count": 0,
        "results": results,
        "next": f"?page={page + 1}" if len(results) >= 25 else None,
        "_fallback": True,
    }


def fetch_catalog_race(params: dict, timeout: int) -> dict:
    results: queue.Queue = queue.Queue()

    def attempt(fetcher):
        try:
            results.put((True, fetcher()))
        except Exception as exc:
            results.put((False, exc))

    threading.Thread(
        target=attempt,
        args=(lambda: fetch_catalog_remote(params, timeout),),
        daemon=True,
    ).start()
    threading.Thread(
        target=attempt,
        args=(lambda: fetch_gutenberg_fallback(params),),
        daemon=True,
    ).start()

    last_error = None
    wait_for = timeout + CATALOG_FALLBACK_TIMEOUT + 5
    for _ in range(2):
        try:
            ok, value = results.get(timeout=wait_for)
        except queue.Empty:
            break
        if ok:
            return value
        last_error = value

    if last_error is not None:
        raise last_error
    raise requests.Timeout("Catalog request timed out.")


def fetch_catalog_payload(params: dict, timeout: int) -> dict:
    if params.get("languages"):
        try:
            return fetch_catalog_remote(params, timeout)
        except (requests.RequestException, ValueError) as exc:
            app.logger.warning(
                "Gutendex catalog failed; trying Project Gutenberg search: %s",
                exc,
            )
            return fetch_gutenberg_fallback(params)
    return fetch_catalog_race(params, timeout)


def start_catalog_fetch(key: str, params: dict, timeout: int) -> bool:
    with _catalog_inflight_lock:
        if key in _catalog_inflight:
            return False
        _catalog_inflight.add(key)

    def run():
        try:
            payload = fetch_catalog_payload(params, timeout)
            write_catalog_cache(key, payload)
        except (requests.RequestException, ValueError) as exc:
            app.logger.warning("Catalog refresh failed: %s", exc)
        finally:
            with _catalog_inflight_lock:
                _catalog_inflight.discard(key)

    threading.Thread(target=run, daemon=True).start()
    return True


def maybe_prefetch_next(params: dict, payload: dict) -> None:
    next_url = payload.get("next")
    if not next_url:
        return
    try:
        next_page = int(parse_qs(urlparse(next_url).query).get("page", ["0"])[0])
    except (TypeError, ValueError):
        return
    if next_page < 1:
        return
    next_params = dict(params)
    next_params["page"] = next_page
    next_key = catalog_cache_key(next_params)
    if read_catalog_cache(next_key) is None:
        start_catalog_fetch(next_key, next_params, CATALOG_REFRESH_TIMEOUT)


def get_catalog(params: dict) -> dict:
    key = catalog_cache_key(params)
    cached = read_catalog_cache(key)
    if cached is not None:
        payload, fetched_at = cached
        age = int(time.time()) - fetched_at
        if age > CATALOG_TTL or (
            payload.get("_fallback") and age > 3600
        ):
            start_catalog_fetch(key, params, CATALOG_REFRESH_TIMEOUT)
        maybe_prefetch_next(params, payload)
        return payload

    payload = fetch_catalog_payload(params, CATALOG_TIMEOUT)
    write_catalog_cache(key, payload)
    maybe_prefetch_next(params, payload)
    return payload


def warm_catalog_cache() -> None:
    params = {"page": 1}
    key = catalog_cache_key(params)
    cached = read_catalog_cache(key)
    if cached is None:
        start_catalog_fetch(key, params, CATALOG_REFRESH_TIMEOUT)
        return
    payload, fetched_at = cached
    if int(time.time()) - fetched_at > CATALOG_TTL:
        start_catalog_fetch(key, params, CATALOG_REFRESH_TIMEOUT)


@app.get("/api/books")
def api_books():
    search = " ".join((request.args.get("search") or "").split())
    language = (request.args.get("language") or "").strip()
    topic = " ".join((request.args.get("topic") or "").split())[:60]
    try:
        page = max(1, int(request.args.get("page", 1)))
    except (TypeError, ValueError):
        page = 1

    params = {"page": page}
    if search:
        params["search"] = search
    if language:
        params["languages"] = language
    if topic:
        params["topic"] = topic

    try:
        payload = get_catalog(params)
    except (requests.RequestException, ValueError) as exc:
        app.logger.warning("Catalog request failed: %s", exc)
        return (
            jsonify(
                {
                    "error": "The Project Gutenberg catalog is unreachable right now. "
                    "Please try again in a moment."
                }
            ),
            502,
        )

    next_page = None
    if payload.get("next"):
        try:
            next_page = int(
                parse_qs(urlparse(payload["next"]).query).get("page", ["0"])[0]
            )
        except (TypeError, ValueError):
            next_page = None

    if payload.get("_fallback"):
        results = payload.get("results", [])
    else:
        results = [normalize_book(item) for item in payload.get("results", [])]

    return jsonify(
        {
            "count": payload.get("count", 0),
            "page": page,
            "next_page": next_page,
            "results": results,
        }
    )


_meta_memory: dict[int, dict] = {}


def meta_path(book_id: int) -> Path:
    return BOOK_CACHE_DIR / f"{book_id}.json"


def load_cached_meta(book_id: int) -> dict | None:
    if book_id in _meta_memory:
        return _meta_memory[book_id]
    try:
        data = json.loads(meta_path(book_id).read_text("utf-8"))
    except (OSError, ValueError):
        return None
    data["title"] = clean_title(data.get("title"))
    _meta_memory[book_id] = data
    return data


def save_cache(path: Path, text: str) -> None:
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(text, "utf-8")
        tmp.replace(path)
    except OSError:
        app.logger.warning("Could not write cache file %s", path, exc_info=True)


def fetch_book_meta(book_id: int) -> dict:
    cached = load_cached_meta(book_id)
    if cached:
        return cached
    response = _http.get(f"{GUTENDEX_BASE}/{book_id}/", timeout=METADATA_TIMEOUT)
    response.raise_for_status()
    meta = normalize_book(response.json())
    save_cache(meta_path(book_id), json.dumps(meta, ensure_ascii=False))
    if len(_meta_memory) > 500:
        _meta_memory.clear()
    _meta_memory[book_id] = meta
    return meta


def fallback_book_meta(book_id: int) -> dict:
    row = None
    try:
        with sqlite3.connect(DB_PATH, timeout=10) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT title, author, cover FROM library WHERE book_id = ? "
                "ORDER BY updated_at DESC LIMIT 1",
                (book_id,),
            ).fetchone()
    except sqlite3.Error:
        row = None
    title = clean_title(row["title"]) if row else f"Book #{book_id}"
    author = row["author"] if row and row["author"] else "Unknown author"
    cover = clean_url(row["cover"]) if row else ""
    if not cover:
        cover = (
            f"https://www.gutenberg.org/cache/epub/{book_id}/"
            f"pg{book_id}.cover.medium.jpg"
        )
    meta = {
        "id": book_id,
        "title": title,
        "author": author,
        "cover": cover,
        "html_url": f"https://www.gutenberg.org/ebooks/{book_id}.html.images",
        "text_url": f"https://www.gutenberg.org/ebooks/{book_id}.txt.utf-8",
        "epub_url": f"https://www.gutenberg.org/ebooks/{book_id}.epub3.images",
        "language": "",
        "download_count": 0,
    }
    save_cache(meta_path(book_id), json.dumps(meta, ensure_ascii=False))
    if len(_meta_memory) > 500:
        _meta_memory.clear()
    _meta_memory[book_id] = meta
    return meta


_BODY_RE = re.compile(r"<body\b[^>]*>(.*?)</body\s*>", re.I | re.S)
_HEAD_RE = re.compile(r"<head\b[^>]*>.*?</head\s*>", re.I | re.S)
_COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
_BLOCK_RE = re.compile(
    r"<(script|style|iframe|object|embed|noscript|template|svg|math)\b[^>]*>"
    r".*?</\1\s*>",
    re.I | re.S,
)
_BAD_VOID_RE = re.compile(r"<(link|meta|base)\b[^>]*>", re.I)
_EVENT_ATTR_RE = re.compile(
    r"""\s+on[a-z]+\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)""", re.I
)
_JS_URL_RE = re.compile(
    r"""((?:href|src|poster)\s*=\s*)(["'])\s*javascript:[^"']*\2""", re.I
)
_URL_ATTR_RE = re.compile(
    r"""\b(src|href|poster)\s*=\s*(["'])(.*?)\2""", re.I | re.S
)
_FORM_TAG_RE = re.compile(r"</?form\b[^>]*>", re.I)
_BODY_TAG_RE = re.compile(r"</?(?:html|body)\b[^>]*>", re.I)
_IMG_TAG_RE = re.compile(r"<img\b(?![^>]*\bdecoding=)", re.I)


def sanitize_html(raw: str, base_url: str) -> str:
    match = _BODY_RE.search(raw)
    body = match.group(1) if match else _HEAD_RE.sub("", raw)
    body = _COMMENT_RE.sub("", body)
    for _ in range(3):
        cleaned = _BLOCK_RE.sub("", body)
        if cleaned == body:
            break
        body = cleaned
    body = _BAD_VOID_RE.sub("", body)
    body = _EVENT_ATTR_RE.sub("", body)
    body = _JS_URL_RE.sub("", body)
    body = _FORM_TAG_RE.sub("", body)
    body = _BODY_TAG_RE.sub("", body)
    body = _IMG_TAG_RE.sub('<img decoding="async"', body)

    def resolve_url(match: re.Match) -> str:
        attr, quote, value = match.group(1), match.group(2), match.group(3).strip()
        if not value or value.startswith(
            ("#", "http://", "https://", "data:", "mailto:", "tel:")
        ):
            return match.group(0)
        if value.startswith("//"):
            return f"{attr}={quote}https:{value}{quote}"
        return f"{attr}={quote}{urljoin(base_url, value)}{quote}"

    body = _URL_ATTR_RE.sub(resolve_url, body)
    return body.strip()


def decode_response(response: requests.Response) -> str:
    content_type = response.headers.get("Content-Type", "")
    match = re.search(r"charset=([\w-]+)", content_type, re.I)
    charset = match.group(1) if match else ""
    if not charset:
        meta = re.search(
            rb"""<meta[^>]+charset=["']?([\w-]+)""", response.content[:4096], re.I
        )
        if meta:
            charset = meta.group(1).decode("ascii", "ignore")
    for encoding in (charset, "utf-8", "cp1252"):
        if not encoding:
            continue
        try:
            return response.content.decode(encoding)
        except (LookupError, UnicodeDecodeError):
            continue
    return response.content.decode("utf-8", "replace")


WORDS_PER_PAGE = 300
_WORD_RE = re.compile(r"\S+")
_page_total_memory: dict[int, int] = {}
_page_total_inflight: set[int] = set()
_page_total_lock = threading.Lock()


class _BookWordCounter(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.words = 0

    def handle_data(self, data: str) -> None:
        if data and not data.isspace():
            self.words += len(_WORD_RE.findall(data))


def count_book_pages(html_content: str) -> int:
    parser = _BookWordCounter()
    parser.feed(html_content)
    return max(1, (parser.words + WORDS_PER_PAGE - 1) // WORDS_PER_PAGE)


def cached_book_page_total(book_id: int) -> int | None:
    if book_id in _page_total_memory:
        return _page_total_memory[book_id]
    cache_file = BOOK_CACHE_DIR / f"{book_id}.html"
    if not cache_file.exists():
        return None
    try:
        content = cache_file.read_text("utf-8")
    except OSError:
        return None
    total = count_book_pages(content)
    if len(_page_total_memory) > 1000:
        _page_total_memory.clear()
    _page_total_memory[book_id] = total
    return total


def store_book_page_total(book_id: int, page_total: int) -> None:
    if page_total < 1:
        return
    if len(_page_total_memory) > 1000:
        _page_total_memory.clear()
    _page_total_memory[book_id] = page_total
    try:
        with sqlite3.connect(DB_PATH, timeout=15) as conn:
            conn.execute(
                """
                UPDATE library
                SET page_total = ?,
                    page = CASE
                        WHEN status = 'finished' AND page IS NULL THEN ?
                        WHEN page IS NOT NULL AND page > ? THEN ?
                        ELSE page
                    END
                WHERE book_id = ? AND (page_total IS NULL OR page_total != ?)
                """,
                (page_total, page_total, page_total, page_total, book_id, page_total),
            )
            conn.commit()
    except sqlite3.Error:
        app.logger.warning("Could not store page_total for %s", book_id, exc_info=True)


def fetch_and_cache_book_content(book_id: int) -> tuple[dict, str]:
    cache_file = BOOK_CACHE_DIR / f"{book_id}.html"
    if not cache_file.exists() and book_id >= LOCAL_BOOK_ID_MIN:
        _unpack_synced_upload(book_id)
    if cache_file.exists():
        try:
            content = cache_file.read_text("utf-8")
        except OSError:
            pass
        else:
            page_total = count_book_pages(content)
            store_book_page_total(book_id, page_total)
            return load_cached_meta(book_id) or {"id": book_id}, content

    if book_id >= LOCAL_BOOK_ID_MIN:
        raise LookupError(
            "This uploaded book file is not on this device yet. Click 'Sync devices' on the other laptop first."
        )

    try:
        meta = fetch_book_meta(book_id)
    except (requests.RequestException, ValueError) as exc:
        app.logger.warning(
            "Metadata request failed for %s; using Gutenberg fallback: %s",
            book_id,
            exc,
        )
        meta = fallback_book_meta(book_id)

    html_url = meta.get("html_url") or ""
    text_url = meta.get("text_url") or ""
    url = html_url or text_url
    if not url:
        raise LookupError(
            "No readable HTML or text edition is available for this book."
        )

    used_html = bool(html_url) and url == html_url
    response = None
    try:
        response = _http.get(
            url,
            timeout=REQUEST_TIMEOUT,
            headers={"Accept": "text/html, text/plain;q=0.9, */*;q=0.5"},
        )
        response.raise_for_status()
    except requests.RequestException as exc:
        response = None
        if text_url and text_url != url:
            try:
                response = _http.get(
                    text_url,
                    timeout=REQUEST_TIMEOUT,
                    headers={"Accept": "text/plain, */*;q=0.5"},
                )
                response.raise_for_status()
                used_html = False
            except requests.RequestException:
                response = None
        if response is None:
            app.logger.warning("Book download failed for %s: %s", book_id, exc)
            raise RuntimeError(
                "Could not download this book from Project Gutenberg. Please try again."
            ) from exc

    raw = decode_response(response)
    if used_html:
        content = sanitize_html(raw, response.url)
    else:
        content = f'<pre class="plain-text">{htmllib.escape(raw)}</pre>'

    save_cache(cache_file, content)
    page_total = count_book_pages(content)
    store_book_page_total(book_id, page_total)
    return meta, content


def ensure_book_page_total_async(book_id: int) -> None:
    with _page_total_lock:
        if book_id in _page_total_inflight:
            return
        _page_total_inflight.add(book_id)

    def run():
        try:
            fetch_and_cache_book_content(book_id)
        except Exception as exc:
            app.logger.warning("Background page count failed for %s: %s", book_id, exc)
        finally:
            with _page_total_lock:
                _page_total_inflight.discard(book_id)

    threading.Thread(target=run, daemon=True).start()


def sync_library_page_totals(conn: sqlite3.Connection | None = None) -> None:
    own_conn = conn is None
    if own_conn:
        conn = sqlite3.connect(DB_PATH, timeout=15)
        conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT DISTINCT book_id FROM library WHERE page_total IS NULL"
        ).fetchall()
        updated = False
        for row in rows:
            book_id = int(row["book_id"])
            total = cached_book_page_total(book_id)
            if total is not None:
                conn.execute(
                    """
                    UPDATE library
                    SET page_total = ?,
                        page = CASE
                            WHEN status = 'finished' AND page IS NULL THEN ?
                            ELSE page
                        END
                    WHERE book_id = ? AND page_total IS NULL
                    """,
                    (total, total, book_id),
                )
                updated = True
            else:
                ensure_book_page_total_async(book_id)
        if updated:
            conn.commit()
    except sqlite3.Error:
        app.logger.warning("Could not sync library page totals", exc_info=True)
    finally:
        if own_conn and conn is not None:
            conn.close()


def book_content_response(book: dict, content: str) -> Response:
    response = jsonify({"book": book, "html": content})
    response.headers["Cache-Control"] = "private, max-age=3600"
    return response


def row_to_dict(row: sqlite3.Row) -> dict:
    return {
        "id": row["book_id"],
        "title": row["title"],
        "author": row["author"],
        "cover": row["cover"],
        "status": row["status"],
        "status_label": STATUS_LABELS.get(row["status"], row["status"]),
        "percent": round(row["percent"], 1),
        "page": row["page"],
        "page_total": row["page_total"],
        "bookmark_word": row["bookmark_word"],
        "bookmark_text": row["bookmark_text"],
        "rating": row["rating"],
        "added_at": row["added_at"],
        "updated_at": row["updated_at"],
        "finished_at": row["finished_at"],
        "progress_revision": row["progress_revision"],
    }


def clean_text(value, limit: int = 500) -> str:
    if value is None:
        return ""
    return " ".join(str(value).split())[:limit]


def clean_url(value) -> str:
    value = clean_text(value, 1000)
    if value.startswith(("http://", "https://", "/covers/")):
        return value
    return ""


def clamp_percent(value) -> float:
    try:
        percent = float(value)
    except (TypeError, ValueError):
        return 0.0
    return round(min(100.0, max(0.0, percent)), 1)


def clamp_rating(value) -> int | None:
    if value in (None, "", 0, "0"):
        return None
    try:
        rating = int(value)
    except (TypeError, ValueError):
        return None
    return rating if 1 <= rating <= 5 else None


def clamp_page(value, maximum: int | None = None) -> int | None:
    try:
        page = int(value)
    except (TypeError, ValueError):
        return None
    if page < 1:
        return None
    if maximum is not None and page > maximum:
        return maximum
    return page


def clamp_bookmark_word(value) -> int | None:
    if value in (None, ""):
        return None
    try:
        word = int(value)
    except (TypeError, ValueError):
        return None
    return word if word >= 0 else None


def progress_rank(status, percent, page) -> tuple:
    """Sortable reading-progress rank: finished > reading > want, then furthest."""
    try:
        pct = float(percent or 0.0)
    except (TypeError, ValueError):
        pct = 0.0
    try:
        pg = int(page or 0)
    except (TypeError, ValueError):
        pg = 0
    if status == "finished":
        return (2, 100.0, pg)
    if status == "reading":
        return (1, pct, pg)
    return (0, pct, pg)


@app.get("/api/library")
def api_library():
    db = get_db()
    sync_library_page_totals(db)
    profile_id = active_profile_id()
    requested = request.args.get("status", "")
    if requested in VALID_STATUSES:
        rows = db.execute(
            "SELECT * FROM library WHERE profile_id = ? AND status = ? "
            "ORDER BY updated_at DESC",
            (profile_id, requested),
        ).fetchall()
    else:
        rows = db.execute(
            "SELECT * FROM library WHERE profile_id = ? "
            "ORDER BY updated_at DESC",
            (profile_id,),
        ).fetchall()
    books = [row_to_dict(row) for row in rows]
    return jsonify({"count": len(books), "books": books})


@app.get("/api/library/<int:book_id>")
def api_library_get(book_id: int):
    db = get_db()
    sync_library_page_totals(db)
    row = db.execute(
        "SELECT * FROM library WHERE profile_id = ? AND book_id = ?",
        (active_profile_id(), book_id),
    ).fetchone()
    if row is None:
        return jsonify({"error": "This book is not in your library."}), 404
    return jsonify({"book": row_to_dict(row)})


@app.post("/api/library/<int:book_id>/pages")
def api_library_ensure_pages(book_id: int):
    db = get_db()
    profile_id = active_profile_id()
    row = db.execute(
        "SELECT * FROM library WHERE profile_id = ? AND book_id = ?",
        (profile_id, book_id),
    ).fetchone()
    if row is None:
        return jsonify({"error": "This book is not in your library."}), 404

    if row["page_total"] is None:
        total = cached_book_page_total(book_id)
        if total is None:
            try:
                _meta, content = fetch_and_cache_book_content(book_id)
                total = count_book_pages(content)
            except (LookupError, RuntimeError):
                total = None
        if total is not None:
            db.execute(
                """
                UPDATE library
                SET page_total = ?,
                    page = CASE
                        WHEN status = 'finished' AND page IS NULL THEN ?
                        ELSE page
                    END
                WHERE book_id = ? AND page_total IS NULL
                """,
                (total, total, book_id),
            )
            db.commit()
            row = db.execute(
                "SELECT * FROM library WHERE profile_id = ? AND book_id = ?",
                (profile_id, book_id),
            ).fetchone()

    return jsonify({"book": row_to_dict(row)})


@app.put("/api/library/<int:book_id>")
def api_library_upsert(book_id: int):
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Expected a JSON object."}), 400

    db = get_db()
    profile_id = active_profile_id()
    db.execute("BEGIN IMMEDIATE")
    row = db.execute(
        "SELECT * FROM library WHERE profile_id = ? AND book_id = ?",
        (profile_id, book_id),
    ).fetchone()
    now = utcnow()

    if row is None:
        title = clean_title(clean_text(data.get("title"), 500))
        if not title or title == "Untitled":
            return jsonify({"error": "A title is required to add a book."}), 400
        current = {
            "title": title,
            "author": clean_text(data.get("author"), 300) or "Unknown author",
            "cover": clean_url(data.get("cover")),
            "status": "reading",
            "percent": 0.0,
            "page": None,
            "page_total": cached_book_page_total(book_id),
            "bookmark_word": None,
            "bookmark_text": None,
            "rating": None,
            "added_at": now,
            "finished_at": None,
            "progress_revision": 0,
        }
    else:
        current = {
            "title": row["title"],
            "author": row["author"],
            "cover": row["cover"],
            "status": row["status"],
            "percent": row["percent"],
            "page": row["page"],
            "page_total": row["page_total"] or cached_book_page_total(book_id),
            "bookmark_word": row["bookmark_word"],
            "bookmark_text": row["bookmark_text"],
            "rating": row["rating"],
            "added_at": row["added_at"],
            "finished_at": row["finished_at"],
            "progress_revision": row["progress_revision"],
        }
        for field in ("title", "author", "cover"):
            if field in data:
                if field == "cover":
                    current[field] = clean_url(data.get(field))
                elif field == "title":
                    current[field] = clean_title(clean_text(data.get(field), 500))
                else:
                    current[field] = clean_text(data.get(field), 300)
        if not current["title"] or current["title"] == "Untitled":
            return jsonify({"error": "The title cannot be empty."}), 400

    # A new revision deliberately replaces earlier progress, including Finished.
    # Old tabs/offline queues must not bring progress from before the correction back.
    progress_fields = {"percent", "page", "progress_revision"}
    revision = data.get(
        "progress_revision",
        0 if progress_fields.intersection(data) else current["progress_revision"],
    )
    if type(revision) is not int or not 0 <= revision <= 9007199254740991:
        return jsonify({"error": "Invalid progress revision."}), 400
    previous_revision = current["progress_revision"]
    current["progress_revision"] = revision

    explicit_status = "status" in data
    if explicit_status:
        status = data.get("status")
        if status not in VALID_STATUSES:
            return jsonify({"error": "Unknown reading status."}), 400
        current["status"] = status
    if "percent" in data:
        current["percent"] = clamp_percent(data.get("percent"))
    if "rating" in data:
        current["rating"] = clamp_rating(data.get("rating"))
    if "page_total" in data:
        supplied_total = clamp_page(data.get("page_total"))
        if supplied_total is not None:
            current["page_total"] = supplied_total
    if "page" in data:
        current["page"] = clamp_page(data.get("page"), current["page_total"])
    if "bookmark_word" in data:
        current["bookmark_word"] = clamp_bookmark_word(data.get("bookmark_word"))
        if current["bookmark_word"] is None:
            current["bookmark_text"] = None
        elif "bookmark_text" in data:
            current["bookmark_text"] = clean_text(data.get("bookmark_text"), 200) or None
    elif "bookmark_text" in data and current["bookmark_word"] is not None:
        current["bookmark_text"] = clean_text(data.get("bookmark_text"), 200) or None

    if current["page"] is not None and current["page_total"] is not None:
        current["page"] = min(current["page"], current["page_total"])

    if current["status"] == "finished":
        current["percent"] = 100.0
        if current["page_total"] is not None:
            current["page"] = current["page_total"]

    reset_requested = explicit_status and current["status"] == "want"
    if reset_requested:
        current["percent"] = 0.0
        current["page"] = None
        current["progress_revision"] = max(
            previous_revision + 1, int(time.time() * 1000)
        )

    if row is not None:
        allow_lower = current["progress_revision"] > previous_revision
        if not allow_lower:
            existing_rank = progress_rank(
                row["status"], row["percent"], row["page"]
            )
            incoming_rank = progress_rank(
                current["status"], current["percent"], current["page"]
            )
            if revision < previous_revision or incoming_rank < existing_rank:
                current["status"] = row["status"]
                current["percent"] = row["percent"]
                current["page"] = row["page"]
                current["finished_at"] = row["finished_at"]
                current["progress_revision"] = previous_revision
                if revision < previous_revision:
                    current["bookmark_word"] = row["bookmark_word"]
                    current["bookmark_text"] = row["bookmark_text"]

    if current["status"] == "finished":
        current["finished_at"] = current["finished_at"] or now
    else:
        current["finished_at"] = None

    if row is None:
        db.execute(
            """
            INSERT INTO library
                (profile_id, book_id, title, author, cover, status, percent,
                 page, page_total, bookmark_word, bookmark_text, rating,
                 added_at, updated_at, finished_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                profile_id,
                book_id,
                current["title"],
                current["author"],
                current["cover"],
                current["status"],
                current["percent"],
                current["page"],
                current["page_total"],
                current["bookmark_word"],
                current["bookmark_text"],
                current["rating"],
                current["added_at"],
                now,
                current["finished_at"],
            ),
        )
    else:
        db.execute(
            """
            UPDATE library
            SET title = ?, author = ?, cover = ?, status = ?, percent = ?,
                page = ?, page_total = ?, bookmark_word = ?, bookmark_text = ?,
                rating = ?, updated_at = ?, finished_at = ?
            WHERE profile_id = ? AND book_id = ?
            """,
            (
                current["title"],
                current["author"],
                current["cover"],
                current["status"],
                current["percent"],
                current["page"],
                current["page_total"],
                current["bookmark_word"],
                current["bookmark_text"],
                current["rating"],
                now,
                current["finished_at"],
                profile_id,
                book_id,
            ),
        )
    db.execute(
        "UPDATE library SET progress_revision = ? WHERE profile_id = ? AND book_id = ?",
        (current["progress_revision"], profile_id, book_id),
    )
    db.commit()

    if current["page_total"] is None:
        ensure_book_page_total_async(book_id)

    prof_row = db.execute(
        "SELECT name FROM profiles WHERE id = ?", (profile_id,)
    ).fetchone()
    if prof_row:
        db.execute(
            "DELETE FROM sync_tombstones WHERE entity_type = 'library' AND entity_key = ?",
            (f"{prof_row['name'].strip().lower()}:{book_id}",),
        )
        db.commit()

    schedule_sync_export()

    saved = db.execute(
        "SELECT * FROM library WHERE profile_id = ? AND book_id = ?",
        (profile_id, book_id),
    ).fetchone()
    return jsonify({"book": row_to_dict(saved)})


@app.delete("/api/library/<int:book_id>")
def api_library_delete(book_id: int):
    db = get_db()
    profile_id = active_profile_id()
    prof_row = db.execute(
        "SELECT name FROM profiles WHERE id = ?", (profile_id,)
    ).fetchone()
    now = utcnow()
    if prof_row:
        pkey = prof_row["name"].strip().lower()
        db.execute(
            """
            INSERT INTO sync_tombstones (entity_type, entity_key, deleted_at)
            VALUES ('library', ?, ?)
            ON CONFLICT(entity_type, entity_key) DO UPDATE SET deleted_at = excluded.deleted_at
            """,
            (f"{pkey}:{book_id}", now),
        )
    db.execute(
        "DELETE FROM library WHERE profile_id = ? AND book_id = ?",
        (profile_id, book_id),
    )
    db.execute(
        "DELETE FROM highlights WHERE profile_id = ? AND book_id = ?",
        (profile_id, book_id),
    )
    db.commit()
    schedule_sync_export()
    return "", 204


def highlight_row_to_dict(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "book_id": row["book_id"],
        "start_word": row["start_word"],
        "end_word": row["end_word"],
        "color": row["color"],
        "quote": row["quote"],
        "note": row["note"],
        "page": row["page"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


@app.get("/api/book/<int:book_id>/highlights")
def api_highlights_list(book_id: int):
    rows = get_db().execute(
        """
        SELECT * FROM highlights
        WHERE profile_id = ? AND book_id = ?
        ORDER BY start_word ASC, id ASC
        """,
        (active_profile_id(), book_id),
    ).fetchall()
    return jsonify({"highlights": [highlight_row_to_dict(r) for r in rows]})


@app.post("/api/book/<int:book_id>/highlights")
def api_highlights_create(book_id: int):
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Expected a JSON object."}), 400

    start_word = clamp_bookmark_word(data.get("start_word"))
    end_word = clamp_bookmark_word(data.get("end_word"))
    if start_word is None or end_word is None:
        return jsonify({"error": "Valid word offsets are required."}), 400
    if end_word < start_word:
        start_word, end_word = end_word, start_word

    color = str(data.get("color") or "amber").strip().lower()
    if color not in VALID_HIGHLIGHT_COLORS:
        color = "amber"
    quote = clean_text(data.get("quote"), 1500)
    note = clean_text(data.get("note"), 2000)
    page = clamp_page(data.get("page"))
    now = utcnow()
    profile_id = active_profile_id()

    db = get_db()
    cursor = db.execute(
        """
        INSERT INTO highlights
            (profile_id, book_id, start_word, end_word, color, quote, note, page, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (profile_id, book_id, start_word, end_word, color, quote, note, page, now, now),
    )
    db.commit()
    schedule_sync_export()
    row = db.execute(
        "SELECT * FROM highlights WHERE id = ? AND profile_id = ?",
        (cursor.lastrowid, profile_id),
    ).fetchone()
    return jsonify({"highlight": highlight_row_to_dict(row)}), 201


@app.put("/api/book/<int:book_id>/highlights/<int:highlight_id>")
def api_highlights_update(book_id: int, highlight_id: int):
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Expected a JSON object."}), 400

    db = get_db()
    profile_id = active_profile_id()
    row = db.execute(
        "SELECT * FROM highlights WHERE id = ? AND profile_id = ? AND book_id = ?",
        (highlight_id, profile_id, book_id),
    ).fetchone()
    if row is None:
        return jsonify({"error": "Highlight not found."}), 404

    color = row["color"]
    if "color" in data:
        candidate = str(data.get("color") or "").strip().lower()
        if candidate in VALID_HIGHLIGHT_COLORS:
            color = candidate
    note = clean_text(data.get("note"), 2000) if "note" in data else row["note"]
    now = utcnow()

    db.execute(
        """
        UPDATE highlights
        SET color = ?, note = ?, updated_at = ?
        WHERE id = ? AND profile_id = ? AND book_id = ?
        """,
        (color, note, now, highlight_id, profile_id, book_id),
    )
    db.commit()
    schedule_sync_export()
    updated = db.execute(
        "SELECT * FROM highlights WHERE id = ? AND profile_id = ?",
        (highlight_id, profile_id),
    ).fetchone()
    return jsonify({"highlight": highlight_row_to_dict(updated)})


@app.delete("/api/book/<int:book_id>/highlights/<int:highlight_id>")
def api_highlights_delete(book_id: int, highlight_id: int):
    db = get_db()
    profile_id = active_profile_id()
    row = db.execute(
        """
        SELECT h.*, p.name AS profile_name
        FROM highlights h
        JOIN profiles p ON p.id = h.profile_id
        WHERE h.id = ? AND h.profile_id = ? AND h.book_id = ?
        """,
        (highlight_id, profile_id, book_id),
    ).fetchone()
    if row:
        hkey = (
            f"{row['profile_name'].strip().lower()}:{row['book_id']}:"
            f"{row['start_word']}:{row['end_word']}:{row['created_at']}"
        )
        db.execute(
            """
            INSERT INTO sync_tombstones (entity_type, entity_key, deleted_at)
            VALUES ('highlight', ?, ?)
            ON CONFLICT(entity_type, entity_key) DO UPDATE SET deleted_at = excluded.deleted_at
            """,
            (hkey, utcnow()),
        )
    db.execute(
        "DELETE FROM highlights WHERE id = ? AND profile_id = ? AND book_id = ?",
        (highlight_id, profile_id, book_id),
    )
    db.commit()
    schedule_sync_export()
    return "", 204


_dict_cache: dict[str, dict] = {}


@app.get("/api/define")
def api_define():
    raw_word = (request.args.get("word") or "").strip()
    cleaned = re.sub(r"^[^a-zA-Z]+|[^a-zA-Z]+$", "", raw_word).lower()
    if not cleaned or len(cleaned) > 60:
        return jsonify({"error": "Select a single word to look up."}), 400

    if cleaned in _dict_cache:
        return jsonify(_dict_cache[cleaned])

    try:
        resp = _http.get(
            f"https://api.dictionaryapi.dev/api/v2/entries/en/{cleaned}",
            timeout=6,
            headers={"Accept": "application/json"},
        )
        if resp.status_code == 404:
            return jsonify({"error": f"No definition found for “{cleaned}”."}), 404
        resp.raise_for_status()
        payload = resp.json()
    except (requests.RequestException, ValueError):
        return (
            jsonify(
                {
                    "error": "Dictionary service is unavailable right now. Check your connection."
                }
            ),
            502,
        )

    if not isinstance(payload, list) or not payload:
        return jsonify({"error": f"No definition found for “{cleaned}”."}), 404

    entry = payload[0] if isinstance(payload[0], dict) else {}
    phonetic = entry.get("phonetic") or ""
    if not phonetic:
        for p in entry.get("phonetics") or []:
            if isinstance(p, dict) and p.get("text"):
                phonetic = p["text"]
                break

    meanings = []
    for m in (entry.get("meanings") or [])[:4]:
        if not isinstance(m, dict):
            continue
        pos = m.get("partOfSpeech") or ""
        defs = []
        for d in (m.get("definitions") or [])[:3]:
            if isinstance(d, dict) and d.get("definition"):
                defs.append(
                    {
                        "definition": d["definition"],
                        "example": d.get("example") or "",
                    }
                )
        if defs:
            meanings.append({"partOfSpeech": pos, "definitions": defs})

    result = {
        "word": entry.get("word") or cleaned,
        "phonetic": phonetic,
        "meanings": meanings,
    }
    if len(_dict_cache) > 500:
        _dict_cache.clear()
    _dict_cache[cleaned] = result
    return jsonify(result)


_SVG_IMAGE_RE = re.compile(
    r"<image\b[^>]*?\b(?:xlink:)?href\s*=\s*([\"'])(.*?)\1[^>]*>",
    re.I | re.S,
)


def _decode_bytes(data: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "replace")


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower() if "}" in tag else tag.lower()


def _parse_epub_bytes(raw_bytes: bytes, fallback_title: str) -> tuple[str, str, str, bytes | None, str]:
    with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
        names = set(zf.namelist())
        opf_path = ""

        if "META-INF/container.xml" in names:
            try:
                container_root = ET.fromstring(zf.read("META-INF/container.xml"))
                for elem in container_root.iter():
                    if _local_tag(elem.tag) == "rootfile":
                        full_path = elem.attrib.get("full-path", "").strip()
                        if full_path and full_path in names:
                            opf_path = full_path
                            break
            except ET.ParseError:
                pass

        if not opf_path:
            for name in sorted(names):
                if name.lower().endswith(".opf"):
                    opf_path = name
                    break

        title = clean_title(fallback_title)
        author = "Uploaded book"
        manifest: dict[str, tuple[str, str, str]] = {}
        spine_ids: list[str] = []
        cover_id = ""
        opf_dir = posixpath.dirname(opf_path) if opf_path else ""

        if opf_path and opf_path in names:
            try:
                opf_root = ET.fromstring(zf.read(opf_path))
                for elem in opf_root.iter():
                    tag = _local_tag(elem.tag)
                    if tag == "title" and elem.text and elem.text.strip():
                        title = clean_title(elem.text.strip())
                    elif tag == "creator" and elem.text and elem.text.strip():
                        author = pretty_author(elem.text.strip())
                    elif tag == "meta":
                        if (elem.attrib.get("name") or "").lower() == "cover":
                            cover_id = elem.attrib.get("content", "").strip()
                    elif tag == "item":
                        item_id = elem.attrib.get("id", "").strip()
                        href = unquote(elem.attrib.get("href", "").strip())
                        media_type = (elem.attrib.get("media-type") or "").strip().lower()
                        props = (elem.attrib.get("properties") or "").strip().lower()
                        if item_id and href:
                            resolved = posixpath.normpath(
                                posixpath.join(opf_dir, href) if opf_dir else href
                            ).lstrip("/")
                            manifest[item_id] = (resolved, media_type, props)
                    elif tag == "itemref":
                        idref = elem.attrib.get("idref", "").strip()
                        if idref:
                            spine_ids.append(idref)
            except ET.ParseError:
                pass

        cover_bytes: bytes | None = None
        cover_mime = ""
        cover_candidates: list[tuple[str, str]] = []
        for item_id, (resolved, media_type, props) in manifest.items():
            if not media_type.startswith("image/"):
                continue
            if "cover-image" in props or item_id == cover_id:
                cover_candidates.insert(0, (resolved, media_type))
            elif "cover" in item_id.lower() or "cover" in resolved.lower():
                cover_candidates.append((resolved, media_type))

        for resolved, media_type in cover_candidates:
            if resolved in names:
                try:
                    data = zf.read(resolved)
                    if 0 < len(data) <= 4 * 1024 * 1024:
                        cover_bytes = data
                        cover_mime = media_type
                        break
                except OSError:
                    continue

        spine_files: list[str] = []
        for idref in spine_ids:
            if idref in manifest:
                resolved, media_type, _props = manifest[idref]
                if resolved in names and (
                    "html" in media_type or resolved.lower().endswith((".xhtml", ".html", ".htm"))
                ):
                    spine_files.append(resolved)

        if not spine_files:
            for name in sorted(names):
                if name.lower().endswith((".xhtml", ".html", ".htm")) and not name.startswith("META-INF/"):
                    spine_files.append(name)

        def inline_epub_images(raw_doc: str, doc_path: str) -> str:
            doc_dir = posixpath.dirname(doc_path)
            raw_doc = _SVG_IMAGE_RE.sub(r'<img src="\2">', raw_doc)

            def replace_attr(match: re.Match) -> str:
                attr, quote, val = match.group(1), match.group(2), match.group(3).strip()
                if attr.lower() != "src" or not val or val.startswith(("http://", "https://", "data:")):
                    return match.group(0)
                clean_val = unquote(val.split("#", 1)[0].split("?", 1)[0])
                target = posixpath.normpath(
                    posixpath.join(doc_dir, clean_val) if doc_dir else clean_val
                ).lstrip("/")
                if target not in names:
                    return match.group(0)
                try:
                    img_bytes = zf.read(target)
                except OSError:
                    return match.group(0)
                if not img_bytes or len(img_bytes) > 2 * 1024 * 1024:
                    return match.group(0)
                mime, _ = mimetypes.guess_type(target)
                if not mime or not mime.startswith("image/"):
                    mime = "image/jpeg"
                encoded = base64.b64encode(img_bytes).decode("ascii")
                return f'{attr}={quote}data:{mime};base64,{encoded}{quote}'

            return _URL_ATTR_RE.sub(replace_attr, raw_doc)

        sections: list[str] = []
        for doc_path in spine_files:
            try:
                raw_doc = _decode_bytes(zf.read(doc_path))
            except OSError:
                continue
            inlined = inline_epub_images(raw_doc, doc_path)
            cleaned_section = sanitize_html(inlined, "")
            if cleaned_section:
                sections.append(cleaned_section)

        if not sections:
            raise ValueError("Could not find readable chapters inside this EPUB file.")

        return title, author, "\n<hr>\n".join(sections), cover_bytes, cover_mime


def _next_local_book_id(db: sqlite3.Connection) -> int:
    row = db.execute(
        "SELECT MAX(book_id) AS max_id FROM library WHERE book_id >= ?",
        (LOCAL_BOOK_ID_MIN,),
    ).fetchone()
    max_id = int(row["max_id"]) if row and row["max_id"] else LOCAL_BOOK_ID_MIN - 1
    for path in BOOK_CACHE_DIR.glob("*.html"):
        try:
            stem_id = int(path.stem)
            if stem_id > max_id:
                max_id = stem_id
        except ValueError:
            continue
    for path in SYNC_UPLOADS_DIR.glob("*.html.gz"):
        try:
            stem_id = int(path.name.split(".", 1)[0])
            if stem_id > max_id:
                max_id = stem_id
        except ValueError:
            continue
    return max(LOCAL_BOOK_ID_MIN, max_id + 1)


@app.get("/covers/<int:book_id>")
def uploaded_book_cover(book_id: int):
    meta = load_cached_meta(book_id) or {}
    cover_file = BOOK_CACHE_DIR / f"{book_id}.cover"
    if not cover_file.exists():
        return "", 404
    mime = meta.get("cover_mime") or "image/jpeg"
    try:
        data = cover_file.read_bytes()
    except OSError:
        return "", 404
    return Response(
        data,
        mimetype=mime,
        headers={"Cache-Control": "public, max-age=86400"},
    )


@app.post("/api/library/upload")
def api_library_upload():
    uploaded = request.files.get("file")
    if uploaded is None or not uploaded.filename:
        return jsonify({"error": "Please select an .epub, .txt, or .html file to upload."}), 400

    filename = uploaded.filename.strip()
    ext = Path(filename).suffix.lower()
    if ext not in {".epub", ".txt", ".text", ".md", ".html", ".htm"}:
        return (
            jsonify(
                {
                    "error": "Unsupported file type. Please upload an .epub, .txt, or .html file."
                }
            ),
            400,
        )

    raw_bytes = uploaded.read()
    if not raw_bytes:
        return jsonify({"error": "The uploaded file is empty."}), 400

    fallback_title = clean_title(
        request.form.get("title") or Path(filename).stem.replace("_", " ").replace("-", " ")
    )
    supplied_author = clean_text(request.form.get("author"), 300)
    cover_bytes: bytes | None = None
    cover_mime = ""

    try:
        if ext == ".epub":
            title, epub_author, content, cover_bytes, cover_mime = _parse_epub_bytes(
                raw_bytes, fallback_title
            )
            author = supplied_author or epub_author or "Uploaded book"
        elif ext in {".html", ".htm"}:
            title = fallback_title
            author = supplied_author or "Uploaded book"
            content = sanitize_html(_decode_bytes(raw_bytes), "")
        else:
            title = fallback_title
            author = supplied_author or "Uploaded book"
            text = _decode_bytes(raw_bytes).strip()
            if not text:
                raise ValueError("The uploaded text file is empty.")
            content = f'<pre class="plain-text">{htmllib.escape(text)}</pre>'
    except (zipfile.BadZipFile, ValueError) as exc:
        return jsonify({"error": str(exc) or "Could not parse the uploaded book."}), 400

    if not content.strip():
        return jsonify({"error": "The uploaded book contains no readable text."}), 400

    db = get_db()
    book_id = _next_local_book_id(db)
    page_total = count_book_pages(content)
    cover_url = ""

    if cover_bytes:
        try:
            (BOOK_CACHE_DIR / f"{book_id}.cover").write_bytes(cover_bytes)
            cover_url = f"/covers/{book_id}"
        except OSError:
            cover_url = ""

    meta = {
        "id": book_id,
        "title": title,
        "author": author,
        "cover": cover_url,
        "cover_mime": cover_mime,
        "html_url": "",
        "text_url": "",
        "epub_url": "",
        "language": "",
        "download_count": 0,
        "uploaded": True,
    }
    save_cache(meta_path(book_id), json.dumps(meta, ensure_ascii=False))
    save_cache(BOOK_CACHE_DIR / f"{book_id}.html", content)
    _meta_memory[book_id] = meta
    _page_total_memory[book_id] = page_total

    profile_id = active_profile_id()
    now = utcnow()
    db.execute(
        """
        INSERT INTO library
            (profile_id, book_id, title, author, cover, status, percent,
             page, page_total, bookmark_word, bookmark_text, rating,
             added_at, updated_at, finished_at)
        VALUES (?, ?, ?, ?, ?, 'reading', 0.0, 1, ?, NULL, NULL, NULL, ?, ?, NULL)
        """,
        (profile_id, book_id, title, author, cover_url, page_total, now, now),
    )
    db.commit()
    schedule_sync_export()

    saved = db.execute(
        "SELECT * FROM library WHERE profile_id = ? AND book_id = ?",
        (profile_id, book_id),
    ).fetchone()
    return jsonify({"book": row_to_dict(saved)}), 201


def _resolve_device_id() -> str:
    raw = os.environ.get("SHELF_DEVICE_ID") or socket.gethostname() or "device"
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "-", raw.strip().lower()).strip("-")
    return cleaned or "device"


SYNC_DEVICE_ID = _resolve_device_id()
_sync_lock = threading.Lock()
_sync_timer: threading.Timer | None = None
_sync_status: dict = {
    "device_id": SYNC_DEVICE_ID,
    "last_synced_at": None,
    "state": "idle",
    "message": "",
    "last_error": "",
    "last_pull_error": "",
    "last_push_error": "",
}


def device_sync_path(device_id: str = SYNC_DEVICE_ID) -> Path:
    ensure_data_dir()
    return SYNC_DIR / f"{device_id}.json"


def _sync_uploaded_books_to_folder() -> None:
    ensure_data_dir()
    for html_path in BOOK_CACHE_DIR.glob("*.html"):
        try:
            bid = int(html_path.stem)
        except ValueError:
            continue
        if bid < LOCAL_BOOK_ID_MIN:
            continue
        gz_path = SYNC_UPLOADS_DIR / f"{bid}.html.gz"
        skip_marker = SYNC_UPLOADS_DIR / f"{bid}.skip"
        if not gz_path.exists() and not skip_marker.exists():
            try:
                raw_size = html_path.stat().st_size
                if raw_size > 35 * 1024 * 1024:
                    skip_marker.write_text("too-large", "utf-8")
                else:
                    raw = html_path.read_bytes()
                    compressed = gzip.compress(raw, compresslevel=6)
                    if len(compressed) <= 25 * 1024 * 1024:
                        gz_path.write_bytes(compressed)
                    else:
                        skip_marker.write_text("too-large", "utf-8")
            except OSError:
                pass
        meta_file = BOOK_CACHE_DIR / f"{bid}.json"
        sync_meta = SYNC_UPLOADS_DIR / f"{bid}.json"
        if meta_file.exists() and not sync_meta.exists():
            try:
                sync_meta.write_bytes(meta_file.read_bytes())
            except OSError:
                pass
        cover_file = BOOK_CACHE_DIR / f"{bid}.cover"
        sync_cover = SYNC_UPLOADS_DIR / f"{bid}.cover"
        if cover_file.exists() and not sync_cover.exists():
            try:
                if cover_file.stat().st_size <= 5 * 1024 * 1024:
                    sync_cover.write_bytes(cover_file.read_bytes())
            except OSError:
                pass


def _unpack_synced_upload(book_id: int) -> bool:
    ensure_data_dir()
    gz_path = SYNC_UPLOADS_DIR / f"{book_id}.html.gz"
    target_html = BOOK_CACHE_DIR / f"{book_id}.html"
    if gz_path.exists() and not target_html.exists():
        try:
            target_html.write_bytes(gzip.decompress(gz_path.read_bytes()))
        except OSError:
            return False
    sync_meta = SYNC_UPLOADS_DIR / f"{book_id}.json"
    target_meta = BOOK_CACHE_DIR / f"{book_id}.json"
    if sync_meta.exists() and not target_meta.exists():
        try:
            target_meta.write_bytes(sync_meta.read_bytes())
        except OSError:
            pass
    sync_cover = SYNC_UPLOADS_DIR / f"{book_id}.cover"
    target_cover = BOOK_CACHE_DIR / f"{book_id}.cover"
    if sync_cover.exists() and not target_cover.exists():
        try:
            target_cover.write_bytes(sync_cover.read_bytes())
        except OSError:
            pass
    return target_html.exists()


def _unpack_all_synced_uploads() -> None:
    ensure_data_dir()
    for gz_path in SYNC_UPLOADS_DIR.glob("*.html.gz"):
        try:
            bid = int(gz_path.name.split(".", 1)[0])
        except ValueError:
            continue
        _unpack_synced_upload(bid)


def export_sync_snapshot() -> Path:
    ensure_data_dir()
    with sqlite3.connect(DB_PATH, timeout=15) as conn:
        conn.row_factory = sqlite3.Row
        profiles = [
            {"name": r["name"], "created_at": r["created_at"]}
            for r in conn.execute("SELECT name, created_at FROM profiles ORDER BY id")
        ]
        lib_rows = conn.execute(
            """
            SELECT l.*, p.name AS profile_name
            FROM library l
            JOIN profiles p ON p.id = l.profile_id
            ORDER BY p.name, l.book_id
            """
        ).fetchall()
        hl_rows = conn.execute(
            """
            SELECT h.*, p.name AS profile_name
            FROM highlights h
            JOIN profiles p ON p.id = h.profile_id
            ORDER BY p.name, h.book_id, h.start_word, h.created_at
            """
        ).fetchall()
        tomb_rows = conn.execute(
            "SELECT entity_type, entity_key, deleted_at FROM sync_tombstones ORDER BY entity_type, entity_key"
        ).fetchall()

    payload = {
        "version": 1,
        "device_id": SYNC_DEVICE_ID,
        "exported_at": utcnow(),
        "profiles": profiles,
        "library": [
            {
                "profile": r["profile_name"],
                "book_id": int(r["book_id"]),
                "title": r["title"],
                "author": r["author"],
                "cover": r["cover"],
                "status": r["status"],
                "percent": round(float(r["percent"] or 0.0), 1),
                "page": r["page"],
                "page_total": r["page_total"],
                "bookmark_word": r["bookmark_word"],
                "bookmark_text": r["bookmark_text"],
                "rating": r["rating"],
                "added_at": r["added_at"],
                "updated_at": r["updated_at"],
                "finished_at": r["finished_at"],
                "progress_revision": r["progress_revision"],
            }
            for r in lib_rows
        ],
        "highlights": [
            {
                "profile": r["profile_name"],
                "book_id": int(r["book_id"]),
                "start_word": int(r["start_word"]),
                "end_word": int(r["end_word"]),
                "color": r["color"],
                "quote": r["quote"],
                "note": r["note"],
                "page": r["page"],
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
            }
            for r in hl_rows
        ],
        "tombstones": [
            {
                "entity_type": r["entity_type"],
                "entity_key": r["entity_key"],
                "deleted_at": r["deleted_at"],
            }
            for r in tomb_rows
        ],
    }

    target = device_sync_path()
    save_cache(target, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    _sync_uploaded_books_to_folder()
    return target


def merge_all_sync_snapshots() -> dict:
    ensure_data_dir()
    _unpack_all_synced_uploads()
    files = sorted(SYNC_DIR.glob("*.json"))
    snapshots: list[dict] = []
    for path in files:
        try:
            data = json.loads(path.read_text("utf-8"))
            if isinstance(data, dict):
                snapshots.append(data)
        except (OSError, ValueError):
            continue

    merged_books = 0
    merged_highlights = 0

    with sqlite3.connect(DB_PATH, timeout=15) as conn:
        conn.row_factory = sqlite3.Row

        for snap in snapshots:
            for t in snap.get("tombstones") or []:
                etype = str(t.get("entity_type") or "").strip()
                ekey = str(t.get("entity_key") or "").strip()
                del_at = str(t.get("deleted_at") or "").strip()
                if etype and ekey and del_at:
                    conn.execute(
                        """
                        INSERT INTO sync_tombstones (entity_type, entity_key, deleted_at)
                        VALUES (?, ?, ?)
                        ON CONFLICT(entity_type, entity_key) DO UPDATE SET
                            deleted_at = CASE
                                WHEN excluded.deleted_at > sync_tombstones.deleted_at
                                THEN excluded.deleted_at
                                ELSE sync_tombstones.deleted_at
                            END
                        """,
                        (etype, ekey, del_at),
                    )

        tombstones = {
            (r["entity_type"], r["entity_key"]): r["deleted_at"]
            for r in conn.execute("SELECT * FROM sync_tombstones")
        }

        profile_map = {
            r["name"].strip().lower(): int(r["id"])
            for r in conn.execute("SELECT id, name FROM profiles")
        }

        for snap in snapshots:
            for p in snap.get("profiles") or []:
                pname = clean_text(p.get("name"), 40)
                if not pname:
                    continue
                pkey = pname.lower()
                if pkey not in profile_map:
                    cur = conn.execute(
                        "INSERT INTO profiles (name, created_at) VALUES (?, ?)",
                        (pname, p.get("created_at") or utcnow()),
                    )
                    profile_map[pkey] = int(cur.lastrowid)

        candidate_rows: dict[tuple[str, int], list[dict]] = {}
        for snap in snapshots:
            for item in snap.get("library") or []:
                pname = clean_text(item.get("profile") or "Reader", 40)
                pkey = pname.lower()
                try:
                    bid = int(item["book_id"])
                except (KeyError, TypeError, ValueError):
                    continue
                candidate = dict(item)
                candidate["_profile_name"] = pname
                candidate["_updated_at"] = str(item.get("updated_at") or "")
                candidate_rows.setdefault((pkey, bid), []).append(candidate)

        for row in conn.execute(
            """
            SELECT l.*, p.name AS profile_name
            FROM library l
            JOIN profiles p ON p.id = l.profile_id
            """
        ):
            pkey = str(row["profile_name"]).strip().lower()
            bid = int(row["book_id"])
            candidate_rows.setdefault((pkey, bid), []).append(
                {
                    "profile": row["profile_name"],
                    "book_id": bid,
                    "title": row["title"],
                    "author": row["author"],
                    "cover": row["cover"],
                    "status": row["status"],
                    "percent": row["percent"],
                    "page": row["page"],
                    "page_total": row["page_total"],
                    "bookmark_word": row["bookmark_word"],
                    "bookmark_text": row["bookmark_text"],
                    "rating": row["rating"],
                    "added_at": row["added_at"],
                    "updated_at": row["updated_at"],
                    "finished_at": row["finished_at"],
                    "progress_revision": row["progress_revision"],
                    "_profile_name": row["profile_name"],
                    "_updated_at": str(row["updated_at"] or ""),
                    "_local": True,
                }
            )

        for (pkey, bid), candidates in candidate_rows.items():
            if not candidates:
                continue
            if pkey not in profile_map:
                cur = conn.execute(
                    "INSERT INTO profiles (name, created_at) VALUES (?, ?)",
                    (candidates[0]["_profile_name"] or "Reader", utcnow()),
                )
                profile_map[pkey] = int(cur.lastrowid)
            pid = profile_map[pkey]

            max_upd = max((c["_updated_at"] for c in candidates), default="")
            del_at = tombstones.get(("library", f"{pkey}:{bid}"))
            if del_at and del_at >= max_upd:
                deleted = conn.execute(
                    "DELETE FROM library WHERE profile_id = ? AND book_id = ? AND updated_at <= ?",
                    (pid, bid, del_at),
                ).rowcount
                if deleted:
                    merged_books += deleted
                continue

            # Only compare furthest progress within the newest correction revision.
            newest_revision = max(
                int(c.get("progress_revision") or 0) for c in candidates
            )
            progress_candidates = [
                c for c in candidates
                if int(c.get("progress_revision") or 0) == newest_revision
            ]
            best = max(
                progress_candidates,
                key=lambda c: (
                    progress_rank(c.get("status"), c.get("percent"), c.get("page")),
                    c["_updated_at"],
                ),
            )
            reset_candidates = [
                c
                for c in progress_candidates
                if c.get("status") == "want"
                and clamp_percent(c.get("percent")) <= 0
                and c.get("page") in (None, "", 0)
            ]
            reset_src = max(
                reset_candidates, key=lambda c: c["_updated_at"], default=None
            )
            latest_progress_upd = max(
                (
                    c["_updated_at"]
                    for c in progress_candidates
                    if c.get("status") in ("reading", "finished")
                ),
                default="",
            )
            force_reset = bool(
                reset_src
                and reset_src["_updated_at"]
                and reset_src["_updated_at"] >= latest_progress_upd
            )
            if force_reset:
                best = reset_src
            meta_src = max(candidates, key=lambda c: c["_updated_at"])
            rating_src = max(
                [c for c in candidates if c.get("rating") not in (None, "", 0)],
                key=lambda c: c["_updated_at"],
                default=meta_src,
            )
            bookmark_src = max(
                [c for c in progress_candidates if c.get("bookmark_word") is not None],
                key=lambda c: c["_updated_at"],
                default=None,
            )

            local_row = conn.execute(
                "SELECT * FROM library WHERE profile_id = ? AND book_id = ?",
                (pid, bid),
            ).fetchone()

            page_total = (
                clamp_page(best.get("page_total"))
                or (local_row["page_total"] if local_row else None)
                or cached_book_page_total(bid)
            )
            status = best.get("status") if best.get("status") in VALID_STATUSES else (
                local_row["status"] if local_row else "reading"
            )
            percent = clamp_percent(best.get("percent"))
            page = clamp_page(best.get("page"), page_total)
            if status == "finished":
                percent = 100.0
                if page_total is not None:
                    page = page_total

            title = clean_title(
                meta_src.get("title")
                or (local_row["title"] if local_row else "Untitled")
            )
            author = (
                clean_text(
                    meta_src.get("author")
                    or (local_row["author"] if local_row else ""),
                    300,
                )
                or "Unknown author"
            )
            cover = clean_url(meta_src.get("cover")) or (
                local_row["cover"] if local_row else ""
            )
            rating = (
                clamp_rating(rating_src.get("rating"))
                if rating_src
                else (local_row["rating"] if local_row else None)
            )

            if bookmark_src is not None:
                bookmark_word = clamp_bookmark_word(
                    bookmark_src.get("bookmark_word")
                )
                bookmark_text = (
                    clean_text(bookmark_src.get("bookmark_text"), 200) or None
                )
            else:
                bookmark_word = None
                bookmark_text = None

            finished_at = best.get("finished_at") if status == "finished" else None
            if status == "finished" and not finished_at and local_row is not None:
                finished_at = local_row["finished_at"]
            if status == "finished" and not finished_at:
                finished_at = best["_updated_at"] or utcnow()

            added_at = (
                (local_row["added_at"] if local_row else None)
                or best.get("added_at")
                or best["_updated_at"]
                or utcnow()
            )

            if local_row is None:
                conn.execute(
                    """
                    INSERT INTO library
                        (profile_id, book_id, title, author, cover, status, percent,
                         page, page_total, bookmark_word, bookmark_text, rating,
                         added_at, updated_at, finished_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        pid,
                        bid,
                        title,
                        author,
                        cover,
                        status,
                        percent,
                        page,
                        page_total,
                        bookmark_word,
                        bookmark_text,
                        rating,
                        added_at,
                        max_upd or utcnow(),
                        finished_at,
                    ),
                )
                conn.execute(
                    "UPDATE library SET progress_revision = ? WHERE profile_id = ? AND book_id = ?",
                    (newest_revision, pid, bid),
                )
                merged_books += 1
                if page_total is None:
                    ensure_book_page_total_async(bid)
                continue

            local_rank = progress_rank(
                local_row["status"], local_row["percent"], local_row["page"]
            )
            merged_rank = progress_rank(status, percent, page)
            if (
                merged_rank < local_rank and not force_reset
                and newest_revision <= local_row["progress_revision"]
            ):
                status = local_row["status"]
                percent = local_row["percent"]
                page = local_row["page"]
                finished_at = local_row["finished_at"]
                merged_rank = local_rank

            progress_changed = (
                newest_revision != local_row["progress_revision"]
                or status != local_row["status"]
                or round(float(percent or 0), 1)
                != round(float(local_row["percent"] or 0), 1)
                or (page or None) != (local_row["page"] or None)
                or (finished_at or None) != (local_row["finished_at"] or None)
            )

            changed = progress_changed or (
                title != local_row["title"]
                or author != local_row["author"]
                or cover != local_row["cover"]
                or rating != local_row["rating"]
                or bookmark_word != local_row["bookmark_word"]
                or bookmark_text != local_row["bookmark_text"]
                or (
                    page_total is not None
                    and page_total != local_row["page_total"]
                )
            )

            if changed:
                conn.execute(
                    """
                    UPDATE library
                    SET title = ?, author = ?, cover = ?, status = ?, percent = ?,
                        page = ?, page_total = ?, bookmark_word = ?, bookmark_text = ?,
                        rating = ?, updated_at = ?, finished_at = ?
                    WHERE profile_id = ? AND book_id = ?
                    """,
                    (
                        title,
                        author,
                        cover,
                        status,
                        percent,
                        page,
                        page_total,
                        bookmark_word,
                        bookmark_text,
                        rating,
                        max_upd or utcnow(),
                        finished_at,
                        pid,
                        bid,
                    ),
                )
                conn.execute(
                    "UPDATE library SET progress_revision = ? WHERE profile_id = ? AND book_id = ?",
                    (newest_revision, pid, bid),
                )
                merged_books += 1
                if page_total is None:
                    ensure_book_page_total_async(bid)

        for (etype, ekey), del_at in tombstones.items():
            if etype == "library" and ":" in ekey:
                pkey, bid_str = ekey.split(":", 1)
                if pkey in profile_map:
                    try:
                        bid = int(bid_str)
                    except ValueError:
                        continue
                    conn.execute(
                        "DELETE FROM library WHERE profile_id = ? AND book_id = ? AND updated_at <= ?",
                        (profile_map[pkey], bid, del_at),
                    )

        best_hl: dict[str, dict] = {}
        for snap in snapshots:
            for h in snap.get("highlights") or []:
                pname = clean_text(h.get("profile") or "Reader", 40)
                pkey = pname.lower()
                try:
                    bid = int(h["book_id"])
                    sw = int(h["start_word"])
                    ew = int(h["end_word"])
                except (KeyError, TypeError, ValueError):
                    continue
                cat = str(h.get("created_at") or "")
                upd = str(h.get("updated_at") or cat)
                hkey = f"{pkey}:{bid}:{sw}:{ew}:{cat}"
                if hkey not in best_hl or upd > str(best_hl[hkey].get("updated_at") or ""):
                    best_hl[hkey] = h

        for hkey, h in best_hl.items():
            pkey = clean_text(h.get("profile") or "Reader", 40).lower()
            if pkey not in profile_map:
                continue
            pid = profile_map[pkey]
            bid = int(h["book_id"])
            sw = int(h["start_word"])
            ew = int(h["end_word"])
            cat = str(h.get("created_at") or "")
            upd = str(h.get("updated_at") or cat)
            del_at = tombstones.get(("highlight", hkey))

            if del_at and del_at >= upd:
                conn.execute(
                    """
                    DELETE FROM highlights
                    WHERE profile_id = ? AND book_id = ? AND start_word = ?
                      AND end_word = ? AND created_at = ? AND updated_at <= ?
                    """,
                    (pid, bid, sw, ew, cat, del_at),
                )
                continue

            existing = conn.execute(
                """
                SELECT * FROM highlights
                WHERE profile_id = ? AND book_id = ? AND start_word = ?
                  AND end_word = ? AND created_at = ?
                """,
                (pid, bid, sw, ew, cat),
            ).fetchone()

            color = str(h.get("color") or "amber").lower()
            if color not in VALID_HIGHLIGHT_COLORS:
                color = "amber"

            if existing is None:
                conn.execute(
                    """
                    INSERT INTO highlights
                        (profile_id, book_id, start_word, end_word, color, quote, note, page, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        pid,
                        bid,
                        sw,
                        ew,
                        color,
                        clean_text(h.get("quote"), 1500),
                        clean_text(h.get("note"), 2000),
                        clamp_page(h.get("page")),
                        cat or utcnow(),
                        upd or utcnow(),
                    ),
                )
                merged_highlights += 1
            elif upd > str(existing["updated_at"] or ""):
                conn.execute(
                    """
                    UPDATE highlights
                    SET color = ?, note = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (color, clean_text(h.get("note"), 2000), upd, existing["id"]),
                )
                merged_highlights += 1

        conn.commit()

    export_sync_snapshot()
    return {
        "devices": [p.stem for p in sorted(SYNC_DIR.glob("*.json"))],
        "merged_books": merged_books,
        "merged_highlights": merged_highlights,
    }


def _run_git(args: list[str], timeout: int = 25) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    return subprocess.run(
        ["git", *args],
        cwd=str(BASE_DIR),
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def _short_git_error(result) -> str:
    text = (result.stderr or result.stdout or "").strip()
    return " ".join(text.split())[:400]


def describe_sync_devices() -> list[dict]:
    devices: list[dict] = []
    for path in sorted(SYNC_DIR.glob("*.json")):
        info: dict = {"device_id": path.stem}
        try:
            payload = json.loads(path.read_text("utf-8"))
            info["exported_at"] = payload.get("exported_at")
            info["books"] = len(payload.get("library") or [])
            info["highlights"] = len(payload.get("highlights") or [])
        except (OSError, ValueError):
            info["error"] = "unreadable snapshot"
        try:
            info["file_modified_at"] = datetime.fromtimestamp(
                path.stat().st_mtime, timezone.utc
            ).isoformat(timespec="seconds")
        except OSError:
            pass
        devices.append(info)
    return devices


def _git_summary() -> dict:
    summary = {
        "branch": "",
        "ahead": 0,
        "behind": 0,
        "remote": "",
        "dirty": False,
    }
    try:
        branch = _run_git(["rev-parse", "--abbrev-ref", "HEAD"])
        if branch.returncode == 0:
            summary["branch"] = branch.stdout.strip()
        remote = _run_git(["remote", "get-url", "origin"])
        if remote.returncode == 0:
            summary["remote"] = remote.stdout.strip()
        ahead = _run_git(["rev-list", "--count", "origin/main..HEAD"])
        if ahead.returncode == 0 and ahead.stdout.strip().isdigit():
            summary["ahead"] = int(ahead.stdout.strip())
        behind = _run_git(["rev-list", "--count", "HEAD..origin/main"])
        if behind.returncode == 0 and behind.stdout.strip().isdigit():
            summary["behind"] = int(behind.stdout.strip())
        dirty = _run_git(["status", "--porcelain"])
        summary["dirty"] = bool(dirty.returncode == 0 and dirty.stdout.strip())
    except Exception:
        pass
    return summary


def perform_git_sync(push: bool = True) -> dict:
    with _sync_lock:
        _sync_status["state"] = "syncing"
        try:
            export_sync_snapshot()

            pull_res = _run_git(["pull", "--rebase", "--autostash"])
            if pull_res.returncode != 0:
                _sync_status["last_pull_error"] = _short_git_error(pull_res)
                _run_git(["rebase", "--abort"])
            else:
                _sync_status["last_pull_error"] = ""

            merge_info = merge_all_sync_snapshots()
            extra = {
                "devices": describe_sync_devices(),
                "merged_books": merge_info.get("merged_books", 0),
                "merged_highlights": merge_info.get("merged_highlights", 0),
            }

            if push:
                _run_git(["add", "--", "data/sync"])
                status_res = _run_git(["status", "--porcelain", "--", "data/sync"])
                if status_res.stdout.strip():
                    stamp = datetime.now(timezone.utc).strftime(
                        "%Y-%m-%dT%H:%M:%SZ"
                    )
                    _run_git(
                        [
                            "commit",
                            "--only",
                            "data/sync",
                            "-m",
                            f"sync: {SYNC_DEVICE_ID} {stamp}",
                        ]
                    )
                push_res = _run_git(["push"])
                if push_res.returncode != 0:
                    push_error = _short_git_error(push_res)
                    _sync_status.update(
                        {
                            "last_synced_at": utcnow(),
                            "state": "local",
                            "message": "Saved locally — GitHub push failed on this device.",
                            "last_push_error": push_error,
                            "last_error": push_error,
                            "git": _git_summary(),
                            **extra,
                        }
                    )
                    return dict(_sync_status)

            _sync_status.update(
                {
                    "last_synced_at": utcnow(),
                    "state": "synced",
                    "message": f"Synced across {len(extra['devices'])} device(s).",
                    "last_push_error": "",
                    "last_error": _sync_status.get("last_pull_error", ""),
                    "git": _git_summary(),
                    **extra,
                }
            )
            return dict(_sync_status)
        except Exception as exc:
            app.logger.warning("Git sync failed: %s", exc)
            try:
                merge_info = merge_all_sync_snapshots()
            except Exception:
                merge_info = {
                    "devices": [],
                    "merged_books": 0,
                    "merged_highlights": 0,
                }
            _sync_status.update(
                {
                    "last_synced_at": utcnow(),
                    "state": "error",
                    "message": "Saved locally; remote sync unavailable.",
                    "last_error": " ".join(str(exc).split())[:400],
                    "devices": describe_sync_devices(),
                    "merged_books": merge_info.get("merged_books", 0),
                    "merged_highlights": merge_info.get("merged_highlights", 0),
                    "git": _git_summary(),
                }
            )
            return dict(_sync_status)


def schedule_sync_export() -> None:
    global _sync_timer

    if _sync_timer is not None:
        _sync_timer.cancel()

    def _bg():
        perform_git_sync(push=True)

    _sync_timer = threading.Timer(12.0, _bg)
    _sync_timer.daemon = True
    _sync_timer.start()


@app.get("/api/sync/status")
def api_sync_status():
    return jsonify(
        {
            **_sync_status,
            "devices": describe_sync_devices(),
            "git": _git_summary(),
        }
    )


@app.post("/api/sync")
def api_sync_now():
    result = perform_git_sync(push=True)
    return jsonify(result)


@app.get("/library/export.csv")
def export_library():
    rows = get_db().execute(
        "SELECT * FROM library WHERE profile_id = ? "
        "ORDER BY updated_at DESC",
        (active_profile_id(),),
    ).fetchall()
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(GOODREADS_HEADER)
    for row in rows:
        finished = row["status"] == "finished"
        writer.writerow(
            [
                row["title"],
                row["author"],
                "",
                "",
                row["rating"] or "",
                "",
                "",
                "",
                "",
                "",
                row["finished_at"][:10].replace("-", "/") if finished else "",
                row["added_at"][:10].replace("-", "/"),
                "",
                "",
                SHELF_MAP.get(row["status"], ""),
                "",
                "",
                "",
                "1" if finished else "0",
                "",
            ]
        )
    filename = f"shelf-goodreads-{datetime.now():%Y%m%d}.csv"
    return Response(
        output.getvalue(),
        mimetype="text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


warm_catalog_cache()
merge_all_sync_snapshots()
sync_library_page_totals()


@app.get("/manifest.webmanifest")
def manifest():
    response = send_from_directory(
        app.static_folder,
        "manifest.webmanifest",
        mimetype="application/manifest+json",
    )
    response.headers["Cache-Control"] = "no-cache"
    return response


@app.get("/sw.js")
def service_worker():
    response = send_from_directory(
        app.static_folder, "sw.js", mimetype="text/javascript"
    )
    response.headers["Cache-Control"] = "no-cache"
    response.headers["Service-Worker-Allowed"] = "/"
    return response


@app.get("/")
def index():
    return render_template("index.html")


@app.get("/downloads")
def downloads():
    return render_template("downloads.html")


@app.get("/offline-reader")
def offline_reader():
    response = send_from_directory(
        app.static_folder, "offline-reader.html", mimetype="text/html"
    )
    response.headers["Cache-Control"] = "no-cache"
    return response


@app.get("/profiles")
def profiles_page():
    rows = get_db().execute(
        """
        SELECT p.id, p.name, p.created_at, COUNT(l.book_id) AS book_count
        FROM profiles p
        LEFT JOIN library l ON l.profile_id = p.id
        GROUP BY p.id
        ORDER BY p.id
        """
    ).fetchall()
    profiles = [dict(row) for row in rows]
    return render_template(
        "profiles.html",
        profiles=profiles,
        current_profile_id=active_profile_id(),
        next=safe_next(request.args.get("next")),
    )


@app.post("/profiles")
def create_profile():
    name = clean_text(request.form.get("name"), 40)
    target = safe_next(request.form.get("next"))
    if not name:
        return redirect(url_for("profiles_page"))

    db = get_db()
    total = db.execute("SELECT COUNT(*) AS n FROM profiles").fetchone()["n"]
    if total >= 20:
        return redirect(url_for("profiles_page"))

    cursor = db.execute(
        "INSERT INTO profiles (name, created_at) VALUES (?, ?)",
        (name, utcnow()),
    )
    db.commit()
    profile_id = int(cursor.lastrowid)
    session["profile_id"] = profile_id
    session.permanent = True
    return redirect(profile_url(target, profile_id))


@app.post("/profiles/<int:profile_id>/select")
def select_profile(profile_id: int):
    row = get_db().execute(
        "SELECT id FROM profiles WHERE id = ?", (profile_id,)
    ).fetchone()
    target = safe_next(request.form.get("next"))
    if row is None:
        return redirect(url_for("profiles_page"))
    session["profile_id"] = profile_id
    session.permanent = True
    return redirect(profile_url(target, profile_id))


@app.get("/library")
def library():
    db = get_db()
    sync_library_page_totals(db)
    rows = db.execute(
        "SELECT * FROM library WHERE profile_id = ? "
        "ORDER BY updated_at DESC",
        (active_profile_id(),),
    ).fetchall()
    books = [dict(row) for row in rows]
    counts = {"all": len(books), "want": 0, "reading": 0, "finished": 0}
    for book in books:
        counts[book["status"]] = counts.get(book["status"], 0) + 1
    return render_template(
        "library.html", books=books, counts=counts, statuses=STATUS_LABELS
    )


@app.get("/read/<int:book_id>")
def read(book_id: int):
    row = get_db().execute(
        "SELECT * FROM library WHERE profile_id = ? AND book_id = ?",
        (active_profile_id(), book_id),
    ).fetchone()
    meta = load_cached_meta(book_id) or {}
    title = (row["title"] if row else "") or meta.get("title") or f"Book #{book_id}"
    author = (row["author"] if row else "") or meta.get("author") or ""
    cover = (row["cover"] if row else "") or meta.get("cover") or ""
    is_uploaded = bool(meta.get("uploaded")) or book_id >= LOCAL_BOOK_ID_MIN
    reader_data = {
        "id": book_id,
        "title": title,
        "author": author,
        "cover": cover,
        "status": row["status"] if row else None,
        "percent": round(row["percent"], 1) if row else 0,
        "page": row["page"] if row else None,
        "page_total": row["page_total"] if row else None,
        "progress_revision": row["progress_revision"] if row else 0,
        "bookmark_word": row["bookmark_word"] if row else None,
        "bookmark_text": row["bookmark_text"] if row else None,
        "uploaded": is_uploaded,
        "gutenberg_url": ""
        if is_uploaded
        else f"https://www.gutenberg.org/ebooks/{book_id}",
    }
    return render_template(
        "reader.html", reader=reader_data, title=title, author=author
    )


@app.get("/api/book/<int:book_id>/content")
def api_book_content(book_id: int):
    try:
        meta, content = fetch_and_cache_book_content(book_id)
    except LookupError as exc:
        return jsonify({"error": str(exc)}), 404
    except RuntimeError as exc:
        return jsonify({"error": str(exc)}), 502
    return book_content_response(meta, content)


@app.errorhandler(404)
def handle_not_found(_error):
    if request.path.startswith("/api/"):
        return jsonify({"error": "Not found."}), 404
    return (
        render_template(
            "error.html", code=404, message="That page does not exist."
        ),
        404,
    )


@app.errorhandler(500)
def handle_server_error(_error):
    if request.path.startswith("/api/"):
        return jsonify({"error": "Something went wrong."}), 500
    return (
        render_template(
            "error.html",
            code=500,
            message="Something went wrong on our side.",
        ),
        500,
    )


if __name__ == "__main__":
    app.run(
        host=os.environ.get("HOST", "0.0.0.0"),
        port=int(os.environ.get("PORT", "5000")),
        debug=os.environ.get("FLASK_DEBUG", "").lower() in {"1", "true", "yes"},
    )
