from __future__ import annotations

import csv
import hmac
from html.parser import HTMLParser
import html as htmllib
import io
import json
import os
import queue
import re
import secrets
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urljoin, urlparse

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
    rating INTEGER,
    added_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    finished_at TEXT,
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


def ensure_data_dir() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    BOOK_CACHE_DIR.mkdir(parents=True, exist_ok=True)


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

        conn.executescript(SCHEMA_INDEXES)
        conn.executescript(SCHEMA_CATALOG)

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
    try:
        page = max(1, int(request.args.get("page", 1)))
    except (TypeError, ValueError):
        page = 1

    params = {"page": page}
    if search:
        params["search"] = search
    if language:
        params["languages"] = language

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
    row = get_db().execute(
        "SELECT title, author, cover FROM library WHERE book_id = ? "
        "ORDER BY updated_at DESC LIMIT 1",
        (book_id,),
    ).fetchone()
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
        "rating": row["rating"],
        "added_at": row["added_at"],
        "updated_at": row["updated_at"],
        "finished_at": row["finished_at"],
    }


def clean_text(value, limit: int = 500) -> str:
    if value is None:
        return ""
    return " ".join(str(value).split())[:limit]


def clean_url(value) -> str:
    value = clean_text(value, 1000)
    if value.startswith(("http://", "https://")):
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


@app.get("/api/library")
def api_library():
    db = get_db()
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
    row = get_db().execute(
        "SELECT * FROM library WHERE profile_id = ? AND book_id = ?",
        (active_profile_id(), book_id),
    ).fetchone()
    if row is None:
        return jsonify({"error": "This book is not in your library."}), 404
    return jsonify({"book": row_to_dict(row)})


@app.put("/api/library/<int:book_id>")
def api_library_upsert(book_id: int):
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Expected a JSON object."}), 400

    db = get_db()
    profile_id = active_profile_id()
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
            "page_total": None,
            "rating": None,
            "added_at": now,
            "finished_at": None,
        }
    else:
        current = {
            "title": row["title"],
            "author": row["author"],
            "cover": row["cover"],
            "status": row["status"],
            "percent": row["percent"],
            "page": row["page"],
            "page_total": row["page_total"],
            "rating": row["rating"],
            "added_at": row["added_at"],
            "finished_at": row["finished_at"],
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
        current["page_total"] = clamp_page(data.get("page_total"))
    if "page" in data:
        current["page"] = clamp_page(data.get("page"), current["page_total"])
    if current["page"] is not None and current["page_total"] is not None:
        current["page"] = min(current["page"], current["page_total"])

    if current["status"] == "finished":
        current["percent"] = 100.0
    elif not explicit_status and current["percent"] >= 99.5:
        current["status"] = "finished"
        current["percent"] = 100.0

    if current["status"] == "finished":
        current["finished_at"] = current["finished_at"] or now
    else:
        current["finished_at"] = None

    if row is None:
        db.execute(
            """
            INSERT INTO library
                (profile_id, book_id, title, author, cover, status, percent,
                 page, page_total, rating, added_at, updated_at, finished_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                page = ?, page_total = ?, rating = ?, updated_at = ?,
                finished_at = ?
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
                current["rating"],
                now,
                current["finished_at"],
                profile_id,
                book_id,
            ),
        )
    db.commit()

    saved = db.execute(
        "SELECT * FROM library WHERE profile_id = ? AND book_id = ?",
        (profile_id, book_id),
    ).fetchone()
    return jsonify({"book": row_to_dict(saved)})


@app.delete("/api/library/<int:book_id>")
def api_library_delete(book_id: int):
    db = get_db()
    db.execute(
        "DELETE FROM library WHERE profile_id = ? AND book_id = ?",
        (active_profile_id(), book_id),
    )
    db.commit()
    return "", 204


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
    rows = get_db().execute(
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
    reader_data = {
        "id": book_id,
        "title": title,
        "author": author,
        "cover": cover,
        "status": row["status"] if row else None,
        "percent": round(row["percent"], 1) if row else 0,
        "gutenberg_url": f"https://www.gutenberg.org/ebooks/{book_id}",
    }
    return render_template(
        "reader.html", reader=reader_data, title=title, author=author
    )


@app.get("/api/book/<int:book_id>/content")
def api_book_content(book_id: int):
    cache_file = BOOK_CACHE_DIR / f"{book_id}.html"
    if cache_file.exists():
        try:
            content = cache_file.read_text("utf-8")
        except OSError:
            pass
        else:
            return book_content_response(
                load_cached_meta(book_id) or {"id": book_id}, content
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
        return (
            jsonify(
                {
                    "error": "No readable HTML or text edition is available "
                    "for this book."
                }
            ),
            404,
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
            return (
                jsonify(
                    {
                        "error": "Could not download this book from Project "
                        "Gutenberg. Please try again."
                    }
                ),
                502,
            )

    raw = decode_response(response)
    if used_html:
        content = sanitize_html(raw, response.url)
    else:
        content = f'<pre class="plain-text">{htmllib.escape(raw)}</pre>'

    save_cache(cache_file, content)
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
