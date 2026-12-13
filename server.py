#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import hmac
import http.client
import io
import ipaddress
import json
import math
import mimetypes
import os
import re
import secrets
import socket
import sqlite3
import ssl
import threading
import time
import traceback
import urllib.parse
import zipfile
import zlib
from concurrent.futures import Future
from contextlib import contextmanager
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from http.cookies import SimpleCookie
from pathlib import Path
from typing import Any
from uuid import uuid4


WORKSPACE_ROOT = Path(__file__).resolve().parent
DEFAULT_PORT = 19792
DEFAULT_DATA_DIR = Path(os.environ.get("WEBNAV_DATA_DIR", "/data"))
DEFAULT_REMOTE_ASSET_MAX_BYTES = 30 * 1024 * 1024
DEFAULT_REMOTE_TEXT_MAX_BYTES = 1024 * 1024
REMOTE_FETCH_TIMEOUT_SECONDS = 15
MAX_REDIRECTS = 5
MAX_JSON_BYTES = 64 * 1024
MAX_STORAGE_BYTES = 30 * 1024 * 1024
MAX_IMPORT_BYTES = 50 * 1024 * 1024
MAX_ZIP_ASSETS = 2000
MAX_ZIP_FILE_BYTES = 30 * 1024 * 1024
MAX_ZIP_TOTAL_BYTES = 100 * 1024 * 1024
SOCKET_TIMEOUT_SECONDS = 30

SESSION_COOKIE_NAME = "webnav_session"
SESSION_COOKIE_MAX_AGE = 365 * 86400
SESSION_RENEW_INTERVAL = 86400
CSRF_COOKIE_NAME = "webnav_csrf"
CSRF_TOKEN = re.compile(r"[A-Za-z0-9_-]{32,128}")
ADMIN_COOKIE_NAME = "webnav_admin_token"
ADMIN_COOKIE_MAX_AGE = 8 * 3600
MIN_PASSWORD_LENGTH = 8
DUMMY_PASSWORD_HASH = f"{'0' * 32}${'0' * 64}"

# Login rate-limiting
RATE_LIMIT_MAX_FAILURES = 10
RATE_LIMIT_WINDOW_SECONDS = 600  # 10 minutes
RATE_LIMIT_CLEANUP_INTERVAL = 3600  # 1 hour
RATE_LIMIT_CAPACITY = 10000

# Data backup (change-triggered)
BACKUP_MAX_PER_USER = 3  # keep last 3 backups per user

DATA_KEY = "MyLocalNewTabData"
SETTINGS_KEY = "MyLocalNewTabSettings"
ASSET_REFERENCE = re.compile(r"/assets/([0-9a-f]{32})", re.IGNORECASE)

EXT_BY_MIME = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "image/avif": "avif",
    "image/gif": "gif",
    "image/bmp": "bmp",
    "image/x-icon": "ico",
    "image/vnd.microsoft.icon": "ico",
    "image/svg+xml": "svg",
}
STATIC_EXTENSIONS = {
    "css": {".css"},
    "js": {".js"},
    "icons": {".svg", ".png", ".ico", ".jpg", ".jpeg", ".webp", ".gif", ".avif"},
    "default_icons": {".png", ".ico", ".jpg", ".jpeg", ".webp", ".gif", ".avif"},
}
PAGE_CSP = {
    "newtab.html": "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob: https: http:; connect-src 'self' https: http:; "
    "object-src 'none'; base-uri 'self'; frame-ancestors 'none'",
    "admin.html": "default-src 'self'; script-src 'self' 'unsafe-inline'; "
    "style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; "
    "object-src 'none'; base-uri 'self'; frame-ancestors 'none'",
}

DEFAULT_ICONS_DIR = WORKSPACE_ROOT / "default_icons"

DEFAULT_BOOKMARKS = [
    {"file": "google.png", "title": "Google", "url": "https://www.google.com"},
    {"file": "bilibili.png", "title": "Bilibili", "url": "https://www.bilibili.com"},
    {"file": "github.png", "title": "GitHub", "url": "https://github.com"},
]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def now_ts() -> int:
    return int(time.time())


def normalize_area(area: str | None) -> str:
    if area == "sync":
        return "sync"
    return "local"


class RequestError(Exception):
    def __init__(self, status: HTTPStatus, message: str) -> None:
        super().__init__(message)
        self.status = status


class VersionConflict(Exception):
    def __init__(self, version: int) -> None:
        self.version = version


def split_content_type(content_type: str | None) -> str:
    if not content_type:
        return "application/octet-stream"
    return content_type.split(";", 1)[0].strip().lower() or "application/octet-stream"


def bitmap_mime(content: bytes) -> str | None:
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if content.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if content.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if content.startswith(b"RIFF") and content[8:12] == b"WEBP":
        return "image/webp"
    if content.startswith((b"\x00\x00\x01\x00", b"\x00\x00\x02\x00")) and int.from_bytes(content[4:6], "little"):
        return "image/x-icon"
    if content.startswith(b"BM") and len(content) >= 26:
        return "image/bmp"
    if content[4:8] == b"ftyp":
        brands = (b"avif", b"avis")
        box_end = min(int.from_bytes(content[:4], "big"), len(content), 4096)
        if content[8:12] in brands or any(
            content[offset:offset + 4] in brands for offset in range(16, box_end - 3, 4)
        ):
            return "image/avif"
    return None


SVG_UNSAFE = re.compile(
    r"<!entity\b|<\s*script\b|<\s*foreignobject\b|\bon[a-z]+\s*=|(?:java|vb)script\s*:|data\s*:\s*text/html",
    re.IGNORECASE,
)


def svg_mime(content: bytes, *, strict: bool = False) -> str | None:
    if not content or len(content) > 2 * 1024 * 1024:
        return None
    try:
        text = content.decode("utf-8").lstrip("\ufeff")
    except UnicodeDecodeError:
        return None
    if re.search(r"<!entity\b", text, re.IGNORECASE):
        return None
    pos = 0
    length = len(text)
    while pos < length:
        while pos < length and text[pos].isspace():
            pos += 1
        if text.startswith("<?", pos):
            end = text.find("?>", pos + 2)
            if end < 0:
                return None
            pos = end + 2
        elif text.startswith("<!--", pos):
            end = text.find("-->", pos + 4)
            if end < 0:
                return None
            pos = end + 3
        elif text[pos:pos + 9].lower() == "<!doctype":
            end = text.find(">", pos + 9)
            if end < 0 or not re.match(r"<!doctype\s+svg\b", text[pos:end + 1], re.IGNORECASE):
                return None
            pos = end + 1
        else:
            break
    body = text[pos:]
    if not re.match(r"<svg(?:\s|>|/)", body, re.IGNORECASE):
        return None
    if "</svg>" not in body.lower() and not body.rstrip().endswith("/>"):
        return None
    if strict and SVG_UNSAFE.search(text):
        return None
    return "image/svg+xml"


def validate_username(value: Any) -> str:
    username = value.strip() if isinstance(value, str) else ""
    if not re.fullmatch(r"[A-Za-z0-9_\-\u4e00-\u9fff.]{1,64}", username):
        raise ValueError("用户名须为 1–64 位中文、英文字母、数字、下划线、连字符或点")
    return username


def validate_password(password: Any) -> None:
    if not isinstance(password, str) or len(password) < MIN_PASSWORD_LENGTH or not password.strip():
        raise ValueError("密码至少 8 位且不能全为空白字符")


def make_password_hash(password: str) -> str:
    salt = secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 260000)
    return f"{salt}${h.hex()}"


def check_password_hash(stored: str, password: str) -> bool:
    if "$" not in stored:
        return False
    salt, expected = stored.split("$", 1)
    h = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 260000)
    return hmac.compare_digest(h.hex(), expected)


class LoginRateLimiter:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._failures: dict[str, list[float]] = {}

    def record_failure(self, *keys: str) -> None:
        with self._lock:
            for key in keys:
                if key not in self._failures and len(self._failures) >= RATE_LIMIT_CAPACITY:
                    self._failures.pop(next(iter(self._failures)))
                timestamps = self._failures.pop(key, [])
                self._failures[key] = (timestamps + [time.time()])[-RATE_LIMIT_MAX_FAILURES:]

    def is_blocked(self, *keys: str) -> bool:
        with self._lock:
            cutoff = time.time() - RATE_LIMIT_WINDOW_SECONDS
            return any(
                sum(stamp > cutoff for stamp in self._failures.get(key, ())) >= RATE_LIMIT_MAX_FAILURES
                for key in keys
            )

    def clear(self, *keys: str) -> None:
        with self._lock:
            for key in keys:
                self._failures.pop(key, None)

    def cleanup_all(self) -> None:
        cutoff = time.time() - RATE_LIMIT_WINDOW_SECONDS
        with self._lock:
            to_delete = [
                ip
                for ip, timestamps in self._failures.items()
                if all(t <= cutoff for t in timestamps)
            ]
            for ip in to_delete:
                del self._failures[ip]


def _start_rate_limiter_cleanup(limiter: LoginRateLimiter) -> None:
    def _loop() -> None:
        while True:
            time.sleep(RATE_LIMIT_CLEANUP_INTERVAL)
            try:
                limiter.cleanup_all()
            except Exception:
                pass

    t = threading.Thread(target=_loop, daemon=True)
    t.start()


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------


class Database:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        self._in_transaction = False
        self._init_schema()

    @contextmanager
    def _transaction(self, *, write: bool = True):
        with self.lock:
            if self._in_transaction:
                yield
                return
            with self.conn:
                if not self.conn.in_transaction:
                    self.conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                self._in_transaction = True
                try:
                    yield
                finally:
                    self._in_transaction = False

    def _init_schema(self) -> None:
        with self.lock:
            self.conn.executescript(
                """
                PRAGMA journal_mode = WAL;

                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY,
                    username TEXT NOT NULL UNIQUE,
                    original_username TEXT NOT NULL,
                    password_hash TEXT NOT NULL,
                    role TEXT NOT NULL DEFAULT 'user',
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS sessions (
                    token TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    last_active_at INTEGER,
                    FOREIGN KEY (user_id) REFERENCES users(id)
                );
                CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);

                CREATE TABLE IF NOT EXISTS admin_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    admin_id TEXT NOT NULL,
                    admin_username TEXT NOT NULL,
                    action TEXT NOT NULL,
                    target_id TEXT NOT NULL DEFAULT '',
                    target_username TEXT NOT NULL DEFAULT '',
                    detail TEXT NOT NULL DEFAULT '',
                    ip TEXT NOT NULL DEFAULT '',
                    created_at INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_admin_logs_created ON admin_logs(created_at DESC);

                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS storage (
                    user_id TEXT NOT NULL,
                    area TEXT NOT NULL,
                    key TEXT NOT NULL,
                    value TEXT NOT NULL,
                    updated_at INTEGER NOT NULL,
                    PRIMARY KEY (user_id, area, key)
                );

                CREATE TABLE IF NOT EXISTS storage_versions (
                    user_id TEXT PRIMARY KEY,
                    version INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS assets (
                    id TEXT PRIMARY KEY,
                    ext TEXT NOT NULL,
                    mime TEXT NOT NULL,
                    content BLOB NOT NULL,
                    sha256 TEXT NOT NULL UNIQUE,
                    source_url TEXT NOT NULL DEFAULT '',
                    created_at INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_assets_created_at ON assets(created_at DESC);

                CREATE TABLE IF NOT EXISTS storage_backups (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    area TEXT NOT NULL,
                    snapshot TEXT NOT NULL,
                    created_at INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_storage_backups_user_created
                    ON storage_backups(user_id, created_at DESC);
                """
            )
            # Migrate old storage table (no user_id column) to new schema
            with self._transaction():
                self._migrate_storage_table()
                self._migrate_sessions_table()
                legacy_token = self.get_setting("admin_token")
                if legacy_token is not None:
                    if legacy_token and not self.get_setting("admin_token_hash"):
                        self.set_setting("admin_token_hash", hashlib.sha256(legacy_token.encode()).hexdigest())
                    self.conn.execute("DELETE FROM settings WHERE key = 'admin_token'")

    def _migrate_storage_table(self) -> None:
        """Add user_id column if missing (upgrade from single-user schema)."""
        cursor = self.conn.execute("PRAGMA table_info(storage)")
        columns = {row["name"] for row in cursor.fetchall()}
        if "user_id" not in columns:
            # Old schema had (area, key) as PK without user_id
            self.conn.execute("ALTER TABLE storage RENAME TO _storage_old")
            self.conn.execute(
                """
                CREATE TABLE storage (
                    user_id TEXT NOT NULL,
                    area TEXT NOT NULL,
                    key TEXT NOT NULL,
                    value TEXT NOT NULL,
                    updated_at INTEGER NOT NULL,
                    PRIMARY KEY (user_id, area, key)
                )
                """
            )
            # Data will be migrated in _finish_storage_migration once admin_id is known

    def _migrate_sessions_table(self) -> None:
        """Add last_active_at column for sliding session renewal."""
        columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(sessions)").fetchall()}
        if "last_active_at" not in columns:
            self.conn.execute("ALTER TABLE sessions ADD COLUMN last_active_at INTEGER")
            self.conn.execute("UPDATE sessions SET last_active_at = created_at WHERE last_active_at IS NULL")

    def _finish_storage_migration(self, admin_id: str) -> None:
        """Move rows from _storage_old to storage with user_id = admin_id."""
        with self._transaction():
            if self._migration_pending():
                self.conn.execute(
                    """
                    INSERT OR IGNORE INTO storage (user_id, area, key, value, updated_at)
                    SELECT ?, area, key, value, updated_at FROM _storage_old
                    """,
                    (admin_id,),
                )
                self.conn.execute("DROP TABLE IF EXISTS _storage_old")

    def _migration_pending(self) -> bool:
        return self.conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = '_storage_old'"
        ).fetchone() is not None

    def close(self) -> None:
        with self.lock:
            self.conn.close()

    # ---- settings --------------------------------------------------------

    def get_setting(self, key: str) -> str | None:
        with self.lock:
            row = self.conn.execute(
                "SELECT value FROM settings WHERE key = ?", (key,)
            ).fetchone()
        return row["value"] if row else None

    def set_setting(self, key: str, value: str) -> None:
        with self._transaction():
            self.conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )

    def generate_admin_token(self) -> str:
        token = secrets.token_urlsafe(32)
        self.set_setting("admin_token_hash", hashlib.sha256(token.encode()).hexdigest())
        return token

    def verify_admin_token(self, token: str | None) -> bool:
        if not token or not re.fullmatch(r"[A-Za-z0-9_-]+", token):
            return False
        stored = self.get_setting("admin_token_hash")
        if not stored:
            return False
        return hmac.compare_digest(stored, hashlib.sha256(token.encode()).hexdigest())

    # ---- user management -------------------------------------------------

    def count_users(self) -> int:
        with self.lock:
            row = self.conn.execute("SELECT COUNT(*) AS cnt FROM users").fetchone()
            return row["cnt"] if row else 0

    def count_admins(self) -> int:
        with self.lock:
            row = self.conn.execute(
                "SELECT COUNT(*) AS cnt FROM users WHERE role = 'admin'"
            ).fetchone()
            return row["cnt"] if row else 0

    def create_user(
        self, username: str, password: str, role: str = "user"
    ) -> dict[str, Any]:
        username = validate_username(username)
        validate_password(password)
        user_id = uuid4().hex
        ts = now_ts()
        pw_hash = make_password_hash(password)
        with self._transaction():
            self.conn.execute(
                """
                INSERT INTO users (id, username, original_username, password_hash, role, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (user_id, username, username, pw_hash, role, ts, ts),
            )
        return {
            "id": user_id,
            "username": username,
            "original_username": username,
            "role": role,
            "created_at": ts,
            "updated_at": ts,
        }

    def get_user_by_username(self, username: str) -> dict[str, Any] | None:
        with self.lock:
            row = self.conn.execute(
                "SELECT id, username, original_username, password_hash, role, created_at, updated_at "
                "FROM users WHERE username = ?",
                (username,),
            ).fetchone()
        return dict(row) if row else None

    def get_user_by_id(self, user_id: str) -> dict[str, Any] | None:
        with self.lock:
            row = self.conn.execute(
                "SELECT id, username, original_username, password_hash, role, created_at, updated_at "
                "FROM users WHERE id = ?",
                (user_id,),
            ).fetchone()
        return dict(row) if row else None

    def list_users(self) -> list[dict[str, Any]]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT id, username, original_username, role, created_at, updated_at "
                "FROM users ORDER BY created_at"
            ).fetchall()
        return [dict(r) for r in rows]

    def update_user_profile(
        self, user_id: str, username: str | None = None, password: str | None = None
    ) -> bool:
        ts = now_ts()
        with self._transaction():
            user = self.conn.execute(
                "SELECT id FROM users WHERE id = ?", (user_id,)
            ).fetchone()
            if not user:
                return False
            if username is not None:
                username = validate_username(username)
                self.conn.execute(
                    "UPDATE users SET username = ?, updated_at = ? WHERE id = ?",
                    (username, ts, user_id),
                )
            if password is not None:
                validate_password(password)
                pw_hash = make_password_hash(password)
                self.conn.execute(
                    "UPDATE users SET password_hash = ?, updated_at = ? WHERE id = ?",
                    (pw_hash, ts, user_id),
                )
        return True

    def update_user_role(self, user_id: str, new_role: str) -> bool:
        ts = now_ts()
        with self._transaction():
            self.conn.execute(
                "UPDATE users SET role = ?, updated_at = ? WHERE id = ?",
                (new_role, ts, user_id),
            )
        return True

    def delete_user(self, user_id: str) -> bool:
        with self._transaction():
            self.conn.execute("DELETE FROM storage WHERE user_id = ?", (user_id,))
            self.conn.execute("DELETE FROM storage_backups WHERE user_id = ?", (user_id,))
            self.conn.execute("DELETE FROM storage_versions WHERE user_id = ?", (user_id,))
            self.conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
            cursor = self.conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
            return cursor.rowcount > 0

    # ---- session management ----------------------------------------------

    def create_session(self, user_id: str) -> str:
        token = secrets.token_urlsafe(48)
        ts = now_ts()
        with self._transaction():
            self.conn.execute(
                "INSERT INTO sessions (token, user_id, created_at, last_active_at) VALUES (?, ?, ?, ?)",
                (token, user_id, ts, ts),
            )
        return token

    def resolve_session(self, token: str) -> tuple[dict[str, Any] | None, bool]:
        with self.lock:
            row = self.conn.execute(
                """
                SELECT u.id, u.username, u.original_username, u.role, u.created_at, u.updated_at,
                       COALESCE(s.last_active_at, s.created_at) AS session_active
                FROM sessions s JOIN users u ON s.user_id = u.id
                WHERE s.token = ?
                """,
                (token,),
            ).fetchone()
            if not row:
                return None, False
            user = dict(row)
            last_active = user.pop("session_active")
            ts = now_ts()
            if last_active + SESSION_COOKIE_MAX_AGE <= ts:
                self.delete_session(token)
                return None, False
            return user, (ts - last_active >= SESSION_RENEW_INTERVAL)

    def touch_session(self, token: str) -> None:
        with self._transaction():
            self.conn.execute(
                "UPDATE sessions SET last_active_at = ? WHERE token = ?",
                (now_ts(), token),
            )

    def get_session_user(self, token: str) -> dict[str, Any] | None:
        return self.resolve_session(token)[0]

    def delete_session(self, token: str) -> None:
        with self._transaction():
            self.conn.execute("DELETE FROM sessions WHERE token = ?", (token,))

    def delete_user_sessions(self, user_id: str) -> None:
        with self._transaction():
            self.conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))

    # ---- admin log -------------------------------------------------------

    def add_admin_log(
        self,
        admin_id: str,
        admin_username: str,
        action: str,
        target_id: str = "",
        target_username: str = "",
        detail: str = "",
        ip: str = "",
    ) -> None:
        ts = now_ts()
        with self._transaction():
            self.conn.execute(
                """
                INSERT INTO admin_logs (admin_id, admin_username, action, target_id, target_username, detail, ip, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    admin_id,
                    admin_username,
                    action,
                    target_id,
                    target_username,
                    detail,
                    ip,
                    ts,
                ),
            )

    def get_admin_logs(
        self, page: int = 1, page_size: int = 30
    ) -> tuple[list[dict], int]:
        with self.lock:
            total_row = self.conn.execute(
                "SELECT COUNT(*) AS cnt FROM admin_logs"
            ).fetchone()
            total = total_row["cnt"] if total_row else 0
            offset = (page - 1) * page_size
            rows = self.conn.execute(
                "SELECT * FROM admin_logs ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
                (page_size, offset),
            ).fetchall()
        return [dict(r) for r in rows], total

    def cleanup_admin_logs(self, before_days: int) -> tuple[list[dict], int]:
        cutoff = now_ts() - before_days * 86400
        with self._transaction():
            rows = self.conn.execute(
                "SELECT * FROM admin_logs WHERE created_at < ? ORDER BY created_at",
                (cutoff,),
            ).fetchall()
            exported = [dict(r) for r in rows]
            cursor = self.conn.execute(
                "DELETE FROM admin_logs WHERE created_at < ?", (cutoff,)
            )
            deleted = cursor.rowcount
        return exported, deleted

    # ---- default data seeding --------------------------------------------

    def seed_default_icons(self) -> None:
        """Import default bookmark icons from default_icons/ directory."""
        if not DEFAULT_ICONS_DIR.is_dir():
            return
        for entry in DEFAULT_ICONS_DIR.iterdir():
            if not entry.is_file() or entry.is_symlink():
                continue
            try:
                content = entry.read_bytes()
                self.store_asset(content, source_url=f"default_icons/{entry.name}")
            except (OSError, ValueError):
                pass

    def seed_user_default_data(self, user_id: str) -> None:
        """If the user has no stored data yet, insert default bookmarks."""
        existing, version = self.get_versioned_storage(user_id, "local", [DATA_KEY])
        if existing or version:
            return

        bookmarks = []
        for bm in DEFAULT_BOOKMARKS:
            icon_file = DEFAULT_ICONS_DIR / bm["file"]
            icon_path = ""
            if icon_file.is_file() and not icon_file.is_symlink():
                try:
                    content = icon_file.read_bytes()
                    record = self.store_asset(content, source_url=f"default_icons/{bm['file']}")
                    icon_path = f"/assets/{record['id']}.{record['ext']}"
                except (OSError, ValueError):
                    pass
            bookmarks.append(
                {
                    "id": f"bm_{uuid4().hex[:12]}",
                    "title": bm["title"],
                    "url": bm["url"],
                    "iconType": "custom" if icon_path else "favicon",
                    "icon": icon_path if icon_path else f"{bm['url']}/favicon.ico",
                }
            )

        default_cat_id = f"cat_{uuid4().hex[:12]}"
        default_data = {
            "activeCategory": default_cat_id,
            "categories": [
                {"id": default_cat_id, "name": "常用", "bookmarks": bookmarks}
            ],
        }
        self.set_storage(user_id, "local", {"MyLocalNewTabData": default_data})

    def get_storage(
        self, user_id: str, area: str, keys: list[str] | None
    ) -> dict[str, Any]:
        with self.lock:
            if keys is None:
                rows = self.conn.execute(
                    "SELECT key, value FROM storage WHERE user_id = ? AND area = ?",
                    (user_id, area),
                ).fetchall()
            elif not keys:
                return {}
            else:
                placeholders = ",".join("?" for _ in keys)
                rows = self.conn.execute(
                    f"SELECT key, value FROM storage WHERE user_id = ? AND area = ? AND key IN ({placeholders})",
                    [user_id, area, *keys],
                ).fetchall()

        result: dict[str, Any] = {}
        for row in rows:
            try:
                result[row["key"]] = json.loads(row["value"])
            except json.JSONDecodeError:
                result[row["key"]] = None
        return result

    def _storage_version(self, user_id: str) -> int:
        row = self.conn.execute(
            "SELECT version FROM storage_versions WHERE user_id = ?", (user_id,)
        ).fetchone()
        return row["version"] if row else 0

    def _check_storage_write(self, user_id: str, expected_version: int | None = None) -> None:
        row = self.conn.execute(
            "SELECT COALESCE(v.version, 0) AS version FROM users u "
            "LEFT JOIN storage_versions v ON v.user_id = u.id WHERE u.id = ?",
            (user_id,),
        ).fetchone()
        if row is None:
            raise RequestError(HTTPStatus.UNAUTHORIZED, "账户已不存在")
        if expected_version is not None and expected_version != row["version"]:
            raise VersionConflict(row["version"])

    def _bump_version(self, user_id: str) -> int:
        self.conn.execute(
            "INSERT INTO storage_versions (user_id, version) VALUES (?, 1) "
            "ON CONFLICT(user_id) DO UPDATE SET version = version + 1", (user_id,)
        )
        return self._storage_version(user_id)

    def get_versioned_storage(
        self, user_id: str, area: str, keys: list[str] | None
    ) -> tuple[dict[str, Any], int]:
        with self._transaction(write=False):
            return self.get_storage(user_id, area, keys), self._storage_version(user_id)

    def set_storage(
        self, user_id: str, area: str, items: dict[str, Any],
        expected_version: int | None = None, *, replace: bool = False,
    ) -> int:
        ts = now_ts()
        with self._transaction():
            self._check_storage_write(user_id, expected_version)
            if area == "local":
                self.create_storage_backup(user_id)
            if replace:
                self.conn.execute(
                    "DELETE FROM storage WHERE user_id = ? AND area = ?", (user_id, area)
                )
            for key, value in items.items():
                payload = json.dumps(value, ensure_ascii=False, allow_nan=False)
                self.conn.execute(
                    """
                    INSERT INTO storage(user_id, area, key, value, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(user_id, area, key) DO UPDATE SET
                        value = excluded.value,
                        updated_at = excluded.updated_at
                    """,
                    (user_id, area, key, payload, ts),
                )
            return self._bump_version(user_id)

    def remove_storage(self, user_id: str, area: str, keys: list[str]) -> int:
        with self._transaction():
            self._check_storage_write(user_id)
            if area == "local" and keys:
                self.create_storage_backup(user_id)
            self.conn.executemany(
                "DELETE FROM storage WHERE user_id = ? AND area = ? AND key = ?",
                ((user_id, area, key) for key in keys),
            )
            return self._bump_version(user_id)

    def store_asset(
        self,
        content: bytes,
        source_url: str = "",
        *,
        asset_id: str | None = None,
    ) -> dict[str, Any]:
        mime = bitmap_mime(content) or svg_mime(content, strict=True)
        if not mime or len(content) > DEFAULT_REMOTE_ASSET_MAX_BYTES:
            raise ValueError("不支持的图片格式或大小")
        ext = EXT_BY_MIME[mime]
        digest = hashlib.sha256(content).hexdigest()
        with self._transaction():
            existed = self.conn.execute(
                "SELECT id FROM assets WHERE sha256 = ?",
                (digest,),
            ).fetchone()
            if existed:
                asset_id = existed["id"]
                self.conn.execute("UPDATE assets SET created_at = ? WHERE id = ?", (now_ts(), asset_id))
            else:
                if not asset_id or self.conn.execute(
                    "SELECT 1 FROM assets WHERE id = ?", (asset_id,)
                ).fetchone():
                    asset_id = uuid4().hex
                self.conn.execute(
                    """
                    INSERT INTO assets(id, ext, mime, content, sha256, source_url, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (asset_id, ext, mime, content, digest, source_url, now_ts()),
                )
            return {"id": asset_id, "ext": ext, "mime": mime, "sha256": digest, "created": not existed}

    def import_storage(self, user_id: str, items: dict, assets, mode: str) -> tuple[int, int]:
        with self._transaction():
            mapping = {}
            imported = 0
            for asset_id, content in assets:
                record = self.store_asset(content, asset_id=asset_id)
                mapping[asset_id] = record["id"]
                imported += record["created"]
            sanitize_import(items, mapping)
            if mode == "merge":
                existing = self.get_storage(user_id, "local", None)
                if DATA_KEY in items:
                    items[DATA_KEY] = merge_tab_data(existing.get(DATA_KEY), items[DATA_KEY])
                if SETTINGS_KEY in items:
                    settings = existing.get(SETTINGS_KEY)
                    if isinstance(settings, dict):
                        items[SETTINGS_KEY] = {**settings, **items[SETTINGS_KEY]}
            version = self.set_storage(user_id, "local", items, replace=mode == "overwrite")
            return imported, version

    def get_asset(self, asset_id: str) -> sqlite3.Row | None:
        with self.lock:
            return self.conn.execute(
                "SELECT id, ext, mime, content, sha256 FROM assets WHERE id = ?",
                (asset_id,),
            ).fetchone()

    def cleanup_unused_assets(self, grace_days: int = 30) -> int:
        cutoff = max(0, now_ts() - grace_days * 86400)
        with self._transaction():
            if self._migration_pending():
                return 0
            protected = set()
            for row in self.conn.execute(
                "SELECT value FROM storage UNION ALL SELECT snapshot FROM storage_backups"
            ):
                protected.update(match[1].lower() for match in ASSET_REFERENCE.finditer(row[0]))
            if DEFAULT_ICONS_DIR.is_dir():
                for entry in DEFAULT_ICONS_DIR.iterdir():
                    if entry.is_file() and not entry.is_symlink():
                        digest = hashlib.sha256(entry.read_bytes()).hexdigest()
                        record = self.conn.execute(
                            "SELECT id FROM assets WHERE sha256 = ?", (digest,)
                        ).fetchone()
                        if record:
                            protected.add(record["id"])
            stale = [
                (row["id"],)
                for row in self.conn.execute(
                    "SELECT id FROM assets WHERE created_at < ? AND source_url NOT GLOB 'default_icons/*'",
                    (cutoff,),
                )
                if row["id"] not in protected
            ]
            return self.conn.executemany("DELETE FROM assets WHERE id = ?", stale).rowcount

    def create_storage_backup(self, user_id: str) -> bool:
        """Snapshot all storage rows for a user and save as a backup.
        Returns True if a backup was actually created (data changed or no prior backup).
        """
        with self._transaction():
            all_data = self.get_storage(user_id, "local", None)
            if not all_data and not self._storage_version(user_id):
                return False
            snapshot = json.dumps(all_data, ensure_ascii=False, sort_keys=True)
            ts = now_ts()
            # Check if the latest backup is identical (skip if unchanged)
            last = self.conn.execute(
                "SELECT snapshot FROM storage_backups WHERE user_id = ? ORDER BY created_at DESC, id DESC LIMIT 1",
                (user_id,),
            ).fetchone()
            if last and last["snapshot"] == snapshot:
                return False
            self.conn.execute(
                "INSERT INTO storage_backups (user_id, area, snapshot, created_at) VALUES (?, 'local', ?, ?)",
                (user_id, snapshot, ts),
            )
            # Prune old backups beyond BACKUP_MAX_PER_USER
            self.conn.execute(
                """
                DELETE FROM storage_backups
                WHERE user_id = ? AND id NOT IN (
                    SELECT id FROM storage_backups
                    WHERE user_id = ?
                    ORDER BY created_at DESC, id DESC
                    LIMIT ?
                )
                """,
                (user_id, user_id, BACKUP_MAX_PER_USER),
            )
        return True

    def list_storage_backups(
        self, user_id: str, limit: int = 24
    ) -> list[dict[str, Any]]:
        """Return recent backups for a user (without full snapshot data)."""
        with self.lock:
            rows = self.conn.execute(
                "SELECT id, user_id, area, created_at FROM storage_backups "
                "WHERE user_id = ? ORDER BY created_at DESC, id DESC LIMIT ?",
                (user_id, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def restore_storage_backup(self, user_id: str, backup_id: int) -> int | None:
        with self._transaction():
            row = self.conn.execute(
                "SELECT snapshot FROM storage_backups WHERE id = ? AND user_id = ? AND area = 'local'",
                (backup_id, user_id),
            ).fetchone()
            if not row:
                return None
            snapshot = json.loads(row["snapshot"])
            if not isinstance(snapshot, dict):
                raise ValueError("备份数据无效")
            return self.set_storage(user_id, "local", snapshot, replace=True)

    def backup_all_users(self) -> int:
        """Create backups for all users. Returns count of backups created."""
        users = self.list_users()
        count = 0
        for u in users:
            try:
                if self.create_storage_backup(u["id"]):
                    count += 1
            except Exception as e:
                print(f"Backup failed for user {u['username']}: {e}")
        return count


def sanitize_import(value: Any, mapping: dict[str, str], field: str = "") -> None:
    if isinstance(value, dict):
        value.pop("customDomain", None)
        for key, item in value.items():
            is_image = key in ("icon", "MyLocalNewTabBgImage", "background") or (
                field == "background" and key == "image"
            )
            if is_image and isinstance(item, str) and mapping:
                value[key] = ASSET_REFERENCE.sub(
                    lambda match: "/assets/" + mapping.get(match[1].lower(), match[1]), item, count=1
                )
            elif isinstance(item, (dict, list)):
                sanitize_import(item, mapping, key)
    elif isinstance(value, list):
        for item in value:
            sanitize_import(item, mapping)


def bookmark_url_key(node: dict) -> str:
    value = node.get("url") or node.get("target") or ""
    if not isinstance(value, str):
        raise ValueError("书签地址无效")
    value = value.strip()
    if not value or value[0] in "/?#" or re.search(r"[\x00-\x1f\\]", value):
        return ""
    parsed = urllib.parse.urlsplit(value if "://" in value else "https://" + value)
    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username is not None:
        return ""
    host = parsed.hostname.encode("idna").decode("ascii")
    if ":" in host:
        host = f"[{host}]"
    if parsed.port is not None:
        host += f":{parsed.port}"
    origin = normalized_origin(f"{parsed.scheme}://{host}")
    if not origin:
        return ""
    return origin + urllib.parse.urlunsplit(("", "", parsed.path or "/", parsed.query, parsed.fragment))


def merge_tab_data(current: dict | None, incoming: dict) -> dict:
    base = current if isinstance(current, dict) else {}
    categories = base.get("categories", [])
    result = {**base, **incoming, "categories": categories}
    by_id = {}
    by_name = {}
    used_ids = set()
    urls = {}

    def unique_id(raw_id: Any, prefix: str) -> str:
        candidate = raw_id if isinstance(raw_id, str) else ""
        while not candidate or candidate in used_ids:
            candidate = f"{prefix}_{uuid4().hex[:12]}"
        used_ids.add(candidate)
        return candidate

    def index_nodes(nodes: list, known: set) -> None:
        for node in nodes:
            used_ids.add(node.get("id"))
            if node.get("type") == "folder":
                index_nodes(node.get("children", []), known)
            elif url := bookmark_url_key(node):
                known.add(url)

    def merge_nodes(target: list, nodes: list, known: set) -> None:
        folders = {
            folder.get("title"): folder for folder in target if folder.get("type") == "folder"
        }
        for node in nodes:
            if node.get("type") == "folder":
                title = node.get("title", "")
                folder = folders.get(title)
                children = folder.setdefault("children", []) if folder else []
                merge_nodes(children, node.get("children", []), known)
                if folder is None and (children or not node.get("children")):
                    folder = {**node, "id": unique_id(node.get("id"), "folder"), "children": children}
                    target.append(folder)
                    folders[title] = folder
                continue
            url = bookmark_url_key(node)
            if not url or url in known:
                continue
            known.add(url)
            target.append({**node, "id": unique_id(node.get("id"), "bm")})

    for category in categories:
        category_id = category["id"] = unique_id(category.get("id"), "cat")
        by_id[category_id] = category
        by_name[category.get("name", "").strip().casefold()] = category
        urls[category_id] = set()
        index_nodes(category.setdefault("bookmarks", []), urls[category_id])

    imported_active = None
    for category in incoming.get("categories", []):
        source_id = category.get("id")
        if not isinstance(source_id, str):
            source_id = None
        name = category.get("name", "").strip().casefold()
        target = by_id.get(source_id) or (by_name.get(name) if name else None)
        if target is None:
            target = {**category, "id": unique_id(source_id, "cat"), "bookmarks": []}
            categories.append(target)
            by_id[target["id"]] = target
            by_name[name] = target
            urls[target["id"]] = set()
        if source_id == incoming.get("activeCategory"):
            imported_active = target["id"]
        merge_nodes(target["bookmarks"], category.get("bookmarks", []), urls[target["id"]])
    result["activeCategory"] = (
        base.get("activeCategory") if base.get("activeCategory") in by_id
        else imported_active or next(iter(by_id), None)
    )
    return result


def finite_number(text: str) -> float:
    number = float(text)
    if not math.isfinite(number):
        raise ValueError("JSON 数值无效")
    return number


def parse_json_object(body: bytes) -> dict:
    try:
        value = json.loads(body.decode("utf-8"), parse_constant=finite_number, parse_float=finite_number)
        if isinstance(value, dict):
            return value
    except (ValueError, RecursionError):
        pass
    raise RequestError(HTTPStatus.BAD_REQUEST, "无效的 JSON 对象")


def read_archive(archive: zipfile.ZipFile):
    entries = archive.infolist()
    if len(entries) > MAX_ZIP_ASSETS + 2:
        raise RequestError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "ZIP 条目过多")
    declared = 0
    total = 0
    data_file = None
    assets = {}
    for entry in entries:
        declared += entry.file_size
        if entry.file_size > MAX_ZIP_FILE_BYTES or declared > MAX_ZIP_TOTAL_BYTES:
            raise RequestError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "ZIP 解压大小超限")
        if entry.flag_bits & 1 or entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            raise ValueError("不支持的 ZIP 压缩格式")
        if entry.filename == "data.json" and data_file is None:
            data_file = entry
        elif entry.filename == "assets/" and entry.is_dir():
            continue
        else:
            match = re.fullmatch(
                r"assets/([0-9a-f]{32})\.(?:png|jpe?g|webp|gif|ico|avif|bmp|svg|bin)", entry.filename, re.I
            )
            if not match or match[1].lower() in assets:
                raise ValueError("ZIP 条目无效或重复")
            assets[match[1].lower()] = entry
    if len(assets) > MAX_ZIP_ASSETS:
        raise RequestError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "ZIP 资产过多")
    if data_file is None:
        raise ValueError("缺少 data.json")

    def read_entry(entry: zipfile.ZipInfo) -> bytes:
        nonlocal total
        content = io.BytesIO()
        with archive.open(entry) as source:
            while chunk := source.read(64 * 1024):
                total += len(chunk)
                if total > MAX_ZIP_TOTAL_BYTES or content.tell() + len(chunk) > MAX_ZIP_FILE_BYTES:
                    raise RequestError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "ZIP 解压大小超限")
                content.write(chunk)
        return content.getvalue()

    raw = parse_json_object(read_entry(data_file))
    return raw, ((asset_id, read_entry(entry)) for asset_id, entry in assets.items())


DNS_SLOTS = threading.BoundedSemaphore(16)


def remaining_time(deadline: float) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError
    return remaining


def public_ip(address: str) -> bool:
    parsed = ipaddress.ip_address(address)
    if isinstance(parsed, ipaddress.IPv6Address):
        if parsed.ipv4_mapped:
            return public_ip(str(parsed.ipv4_mapped))
        if parsed.is_site_local or parsed.sixtofour or parsed.teredo or parsed.scope_id:
            return False
        if parsed in ipaddress.ip_network("64:ff9b::/96"):
            return False
    return (
        parsed.is_global and not parsed.is_multicast and not parsed.is_reserved
        and not parsed.is_loopback and not parsed.is_link_local and not parsed.is_unspecified
        and str(parsed) != "168.63.129.16"
    )


def resolve_public_addresses(host: str, port: int, deadline: float) -> list:
    result = Future()

    def resolve() -> None:
        try:
            result.set_result(socket.getaddrinfo(host, port, type=socket.SOCK_STREAM))
        except Exception as error:
            result.set_exception(error)
        finally:
            DNS_SLOTS.release()

    if not DNS_SLOTS.acquire(timeout=remaining_time(deadline)):
        raise TimeoutError
    threading.Thread(target=resolve, daemon=True).start()
    addresses = result.result(timeout=remaining_time(deadline))
    if not addresses or not all(public_ip(item[4][0]) for item in addresses):
        raise RequestError(HTTPStatus.BAD_REQUEST, "不允许的远程地址")
    return addresses


def connect_pinned(host: str, port: int, secure: bool, deadline: float) -> socket.socket:
    addresses = resolve_public_addresses(host, port, deadline)
    for family, kind, protocol, _, address in addresses:
        connection = socket.socket(family, kind, protocol)
        try:
            connection.settimeout(remaining_time(deadline))
            connection.connect(address)
            if secure:
                context = ssl.create_default_context()
                connection.settimeout(remaining_time(deadline))
                connection = context.wrap_socket(connection, server_hostname=host)
            return connection
        except OSError:
            connection.close()
    raise OSError


class DeadlineReader(io.RawIOBase):
    def __init__(self, connection: socket.socket, deadline: float) -> None:
        self.connection = connection
        self.deadline = deadline

    def makefile(self, _mode: str) -> io.BufferedReader:
        return io.BufferedReader(self)

    def readable(self) -> bool:
        return True

    def readinto(self, buffer) -> int:
        self.connection.settimeout(remaining_time(self.deadline))
        return self.connection.recv_into(buffer)


def fetch_remote(url: str, max_bytes: int, accept: str) -> tuple[bytes, str, str, str]:
    deadline = time.monotonic() + REMOTE_FETCH_TIMEOUT_SECONDS
    try:
        for hop in range(MAX_REDIRECTS + 1):
            if not url or len(url) > 8192 or re.search(r"[\x00-\x20\x7f\\]", url):
                raise ValueError
            parsed = urllib.parse.urlsplit(url)
            if (parsed.scheme not in ("http", "https") or not parsed.hostname
                    or parsed.username is not None or "%" in parsed.netloc):
                raise ValueError
            host = parsed.hostname.encode("idna").decode("ascii")
            secure = parsed.scheme == "https"
            port = parsed.port if parsed.port is not None else (443 if secure else 80)
            if not port:
                raise ValueError
            authority = f"[{host}]" if ":" in host else host
            if parsed.port is not None:
                authority += f":{port}"
            target = parsed.path or "/"
            if parsed.query:
                target += "?" + parsed.query
            target = urllib.parse.quote(target, safe="/%?&=;:+@!$'()*,-._~")
            with connect_pinned(host, port, secure, deadline) as connection:
                client = http.client.HTTPConnection(host, port)
                client.auto_open = False
                client.sock = connection
                connection.settimeout(remaining_time(deadline))
                client.request("GET", target, headers={
                    "Host": authority, "User-Agent": "Mozilla/5.0 (compatible; WebNav/1.0)",
                    "Accept": accept, "Accept-Encoding": "identity", "Connection": "close",
                })
                with http.client.HTTPResponse(DeadlineReader(connection, deadline)) as response:
                    response.begin()
                    if response.status in (301, 302, 303, 307, 308):
                        location = response.getheader("Location")
                        if hop == MAX_REDIRECTS:
                            raise RequestError(HTTPStatus.BAD_GATEWAY, "远程重定向次数超限")
                        if not location:
                            raise RequestError(HTTPStatus.BAD_GATEWAY, "远程重定向地址缺失")
                        url = urllib.parse.urljoin(url, location)
                        continue
                    if not 200 <= response.status < 300:
                        raise RequestError(HTTPStatus.BAD_GATEWAY, "远程服务返回错误")
                    if response.length is not None and response.length > max_bytes:
                        raise RequestError(HTTPStatus.BAD_REQUEST, "远程文件超过大小限制")
                    body = io.BytesIO()
                    while chunk := response.read1(min(65536, max_bytes + 1 - body.tell())):
                        body.write(chunk)
                        if body.tell() > max_bytes:
                            raise RequestError(HTTPStatus.BAD_REQUEST, "远程文件超过大小限制")
                    if not body.tell():
                        raise RequestError(HTTPStatus.BAD_GATEWAY, "远程响应为空")
                    if response.length:
                        raise RequestError(HTTPStatus.BAD_GATEWAY, "远程响应不完整")
                    mime = split_content_type(response.getheader("Content-Type"))
                    charset = response.headers.get_content_charset() or "utf-8"
                    return body.getvalue(), mime, url, charset
    except ValueError:
        raise RequestError(HTTPStatus.BAD_REQUEST, "远程地址无效") from None
    except (OSError, http.client.HTTPException):
        raise RequestError(HTTPStatus.BAD_GATEWAY, "远程请求失败") from None


def remote_limit(requested: Any, maximum: int) -> int:
    if type(requested) is not int or requested <= 0:
        return maximum
    return min(requested, maximum)


def fetch_remote_binary(url: str, max_bytes: int) -> tuple[bytes, str, str]:
    body, mime, final_url, _ = fetch_remote(url, max_bytes, "image/*")
    return body, mime, final_url


def fetch_remote_text(url: str, max_bytes: int) -> tuple[str, str, str]:
    body, mime, final_url, charset = fetch_remote(
        url, max_bytes, "text/html,application/xhtml+xml,application/xml,application/json,text/plain,*/*;q=0.5"
    )
    try:
        text = body.decode(charset, errors="replace")
    except (LookupError, ValueError):
        text = body.decode("utf-8", errors="replace")
    return text, mime, final_url


def normalized_origin(value: str, *, referer: bool = False) -> str:
    try:
        if re.search(r"[\s\\\x00-\x1f\x7f]", value):
            return ""
        parsed = urllib.parse.urlsplit(value)
        if parsed.scheme not in ("http", "https") or not parsed.hostname or "@" in parsed.netloc:
            return ""
        if not referer and (parsed.path or parsed.query or parsed.fragment or "?" in value or "#" in value):
            return ""
        host = parsed.hostname
        if ":" in host:
            if not re.fullmatch(r"\[[0-9a-fA-F:.]+\](?::[0-9]+)?", parsed.netloc):
                return ""
            host = f"[{ipaddress.IPv6Address(host).compressed}]"
        elif len(host) > 254 or not all(
            re.fullmatch(r"[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?", label)
            for label in host.removesuffix(".").split(".")
        ):
            return ""
        if parsed.netloc.endswith(":") or parsed.port == 0:
            return ""
        port = parsed.port
        if port == (443 if parsed.scheme == "https" else 80):
            port = None
        return f"{parsed.scheme}://{host}" + (f":{port}" if port else "")
    except ValueError:
        return ""


def allowed_origin(origin: str) -> bool:
    origins = [entry.strip() for entry in os.environ.get("WEBNAV_CORS_ORIGINS", "").split(",")]
    if re.fullmatch(r"chrome-extension://[a-z0-9_-]+", origin):
        return origin in origins
    normalized = normalized_origin(origin)
    return bool(normalized) and any(normalized == normalized_origin(entry) for entry in origins)


DEFAULT_TRUSTED_PROXY_NETS = (
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
)


def trusted_proxy(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    configured = os.environ.get("WEBNAV_TRUSTED_PROXIES")
    if configured is not None:
        if configured.strip().lower() in ("", "none", "off", "0"):
            return False
        for entry in configured.split(","):
            if entry.strip():
                try:
                    if ip in ipaddress.ip_network(entry.strip(), strict=False):
                        return True
                except ValueError:
                    continue
        return False
    return any(ip in net for net in DEFAULT_TRUSTED_PROXY_NETS)


class WebNavServer(ThreadingHTTPServer):
    def __init__(self, *args, **kwargs):
        self.slots = threading.BoundedSemaphore(64)
        super().__init__(*args, **kwargs)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()


class WebNavHandler(BaseHTTPRequestHandler):
    db: Database
    static_root: Path
    rate_limiter: LoginRateLimiter
    timeout = SOCKET_TIMEOUT_SECONDS

    def log_message(self, format: str, *args: Any) -> None:
        line = format % args
        super().log_message("%s", re.sub(r"\?[^ \t\r\n]*", "?[redacted]", line))

    def handle(self) -> None:
        try:
            super().handle()
        except (BrokenPipeError, ConnectionError, ConnectionResetError, OSError):
            self.close_connection = True

    def handle_one_request(self) -> None:
        self._renewed_session: str | None = None
        try:
            super().handle_one_request()
        except (BrokenPipeError, ConnectionError, ConnectionResetError):
            self.close_connection = True
        except RequestError as error:
            self._send_error_json(error.status, str(error))
        except VersionConflict as conflict:
            self._send_json(HTTPStatus.CONFLICT, {
                "ok": False, "code": "VERSION_CONFLICT",
                "error": "数据已被其他窗口修改，请刷新后重试", "serverVersion": conflict.version,
            })
        except Exception:
            self._headers_buffer = []
            traceback.print_exc()
            self._send_error_json(HTTPStatus.INTERNAL_SERVER_ERROR, "服务器内部错误")

    def finish(self) -> None:
        try:
            super().finish()
        except (BrokenPipeError, ConnectionError, ConnectionResetError, OSError):
            pass

    def end_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        if getattr(self, "path", "").startswith("/assets/"):
            self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; sandbox")
        self._add_cors_headers()
        super().end_headers()

    def _add_cors_headers(self) -> None:
        self.send_header("Vary", "Origin")
        origin = getattr(self, "headers", {}).get("Origin", "")
        if not allowed_origin(origin):
            return
        self.send_header("Access-Control-Allow-Origin", origin)
        self.send_header("Access-Control-Allow-Credentials", "true")
        self.send_header(
            "Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS"
        )
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-CSRF-Token, X-Admin-Token")
        self.send_header("Access-Control-Max-Age", "86400")

    def do_OPTIONS(self) -> None:  # noqa: N802
        try:
            self.send_response(HTTPStatus.NO_CONTENT)
            self.send_header("Content-Length", "0")
            self.end_headers()
        except (BrokenPipeError, ConnectionError, OSError):
            pass

    def do_GET(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)

        if parsed.path == "/api/health":
            self._send_json(HTTPStatus.OK, {"ok": True, "ts": now_ts()})
            return
        if parsed.path == "/api/setup/status":
            self._handle_setup_status()
            return
        if parsed.path == "/api/auth/me":
            self._handle_auth_me()
            return
        if parsed.path == "/api/storage/backups":
            self._handle_storage_list_backups()
            return
        if parsed.path.startswith("/api/admin/"):
            self._route_admin_get(parsed)
            return
        if parsed.path.startswith("/assets/"):
            self._handle_get_asset(parsed.path)
            return
        self._handle_static(parsed.path, parsed)

    def do_POST(self) -> None:  # noqa: N802
        self._check_write()
        parsed = urllib.parse.urlparse(self.path)

        if parsed.path == "/api/setup/init":
            self._handle_setup_init()
            return
        if parsed.path == "/api/auth/login":
            self._handle_auth_login()
            return
        if parsed.path == "/api/auth/logout":
            self._handle_auth_logout()
            return
        if parsed.path == "/api/auth/profile":
            self._handle_auth_profile()
            return
        if parsed.path == "/api/storage/get":
            self._handle_storage_get()
            return
        if parsed.path == "/api/storage/set":
            self._handle_storage_set()
            return
        if parsed.path == "/api/storage/remove":
            self._handle_storage_remove()
            return
        if parsed.path == "/api/storage/restore":
            self._handle_storage_restore()
            return
        if parsed.path == "/api/assets":
            self._handle_assets_create(parsed)
            return
        if parsed.path == "/api/assets/fetch":
            self._handle_assets_fetch()
            return
        if parsed.path == "/api/assets/cleanup":
            self._handle_assets_cleanup()
            return
        if parsed.path == "/api/fetch/text":
            self._handle_text_fetch()
            return
        if parsed.path == "/api/export":
            self._handle_export()
            return
        if parsed.path == "/api/import":
            self._handle_import(parsed)
            return
        if parsed.path.startswith("/api/admin/"):
            self._route_admin_post(parsed)
            return
        self._send_error_json(HTTPStatus.NOT_FOUND, "接口不存在")

    def do_PUT(self) -> None:  # noqa: N802
        self._check_write()
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path.startswith("/api/admin/"):
            self._route_admin_put(parsed)
            return
        self._send_error_json(HTTPStatus.NOT_FOUND, "接口不存在")

    def do_DELETE(self) -> None:  # noqa: N802
        self._check_write()
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path.startswith("/api/admin/"):
            self._route_admin_delete(parsed)
            return
        self._send_error_json(HTTPStatus.NOT_FOUND, "接口不存在")

    def _check_write(self) -> None:
        expected = self._expected_origins()
        for name in ("Origin", "Referer", "Host", "Content-Length", "Content-Type", "X-CSRF-Token"):
            if len(self.headers.get_all(name, [])) > 1:
                raise RequestError(HTTPStatus.BAD_REQUEST, "请求头重复")
        if "Transfer-Encoding" in self.headers:
            raise RequestError(HTTPStatus.BAD_REQUEST, "不支持此请求编码")
        origin = self.headers.get("Origin")
        referer = self.headers.get("Referer")
        if origin is not None:
            if normalized_origin(origin) not in expected and not allowed_origin(origin):
                raise RequestError(HTTPStatus.FORBIDDEN, "请求来源无效")
        elif referer is not None and normalized_origin(referer, referer=True) not in expected:
            raise RequestError(HTTPStatus.FORBIDDEN, "请求来源无效")

    def _read_body(self, max_bytes: int) -> bytes:
        raw_len = self.headers.get("Content-Length", "0").strip()
        if not re.fullmatch(r"[0-9]+", raw_len):
            raise RequestError(HTTPStatus.BAD_REQUEST, "请求长度无效")
        if len(raw_len) > 20 or int(raw_len) > max_bytes:
            raise RequestError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "请求体过大")
        content_len = int(raw_len)
        body = self.rfile.read(content_len)
        if len(body) != content_len:
            raise RequestError(HTTPStatus.BAD_REQUEST, "请求体不完整")
        return body

    def _read_json(self, max_bytes: int = MAX_JSON_BYTES) -> dict[str, Any]:
        if split_content_type(self.headers.get("Content-Type")) != "application/json":
            raise RequestError(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "需要 application/json 请求体")
        return parse_json_object(self._read_body(max_bytes))

    def _send_json(
        self, status: HTTPStatus, payload: dict[str, Any], *, session: str | None = None,
        csrf: str | None = None, admin_token: str | None = None, logout: bool = False,
    ) -> None:
        if session:
            csrf = secrets.token_urlsafe(32)
        if csrf:
            payload["csrfToken"] = csrf
        renewed = None if (session or logout) else getattr(self, "_renewed_session", None)
        cookie_session = session or renewed
        cookie_csrf = csrf
        if renewed and not cookie_csrf:
            existing_csrf = self._cookie(CSRF_COOKIE_NAME) or ""
            if CSRF_TOKEN.fullmatch(existing_csrf):
                cookie_csrf = existing_csrf
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            if cookie_session or logout:
                self._set_cookie(SESSION_COOKIE_NAME, cookie_session)
            if cookie_csrf or logout:
                self._set_cookie(CSRF_COOKIE_NAME, cookie_csrf)
            if admin_token or logout:
                self._set_cookie(ADMIN_COOKIE_NAME, admin_token)
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionError, OSError):
            pass

    def _send_error_json(self, status: HTTPStatus, message: str) -> None:
        self._send_json(status, {"ok": False, "error": message})

    def _expected_origins(self) -> set[str]:
        secure = self._is_secure()
        schemes = ("https",) if secure else ("http", "https")
        hosts: list[str] = []
        raw_host = self.headers.get("Host", "").strip()
        if raw_host:
            hosts.append(raw_host)
        if trusted_proxy(self.client_address[0]):
            xf_host = self.headers.get("X-Forwarded-Host", "").split(",")[0].strip()
            if xf_host:
                hosts.append(xf_host)
            xf_port = self.headers.get("X-Forwarded-Port", "").split(",")[0].strip()
            if re.fullmatch(r"[0-9]{1,5}", xf_port):
                for host in list(hosts):
                    if not (host.startswith("[") and "]:" in host) and (":" not in host or host.endswith("]")):
                        hosts.append(f"{host}:{xf_port}")
        origins = {
            origin
            for scheme in schemes
            for host in hosts
            if (origin := normalized_origin(f"{scheme}://{host}"))
        }
        if not origins:
            raise RequestError(HTTPStatus.BAD_REQUEST, "Host 无效")
        return origins

    def _absolute_url(self, path: str) -> str:
        proto = "https" if self._is_secure() else "http"
        host = self.headers.get("Host", "").strip()
        if trusted_proxy(self.client_address[0]):
            forwarded = self.headers.get("X-Forwarded-Host", "").split(",")[0].strip()
            if forwarded and normalized_origin(f"{proto}://{forwarded}"):
                host = forwarded
        origin = normalized_origin(f"{proto}://{host}")
        if not origin:
            raise RequestError(HTTPStatus.BAD_REQUEST, "Host 无效")
        return origin + path

    def _is_secure(self) -> bool:
        if os.environ.get("WEBNAV_SECURE_COOKIES") == "1" or isinstance(self.connection, ssl.SSLSocket):
            return True
        proto = self.headers.get("X-Forwarded-Proto", "").split(",")[0].strip().lower()
        return trusted_proxy(self.client_address[0]) and proto == "https"

    def _get_client_ip(self) -> str:
        peer = self.client_address[0]
        for forwarded in reversed(self.headers.get("X-Forwarded-For", "").split(",")):
            if not trusted_proxy(peer):
                break
            try:
                if "%" in forwarded:
                    break
                peer = str(ipaddress.ip_address(forwarded.strip()))
            except ValueError:
                break
        return peer

    def _cookie(self, name: str) -> str | None:
        cookie_header = self.headers.get("Cookie", "")
        if not cookie_header:
            return None
        cookies = SimpleCookie()
        try:
            cookies.load(cookie_header)
        except Exception:
            return None
        morsel = cookies.get(name)
        return morsel.value if morsel else None

    def _renew_session(self, token: str) -> None:
        self.db.touch_session(token)
        self._renewed_session = token

    def _get_current_user(self) -> dict[str, Any] | None:
        token = self._cookie(SESSION_COOKIE_NAME)
        if not token:
            return None
        user, needs_renew = self.db.resolve_session(token)
        if user and needs_renew:
            self._renew_session(token)
        return user

    def _require_auth(self) -> dict[str, Any] | None:
        token = self._cookie(SESSION_COOKIE_NAME)
        user, needs_renew = self.db.resolve_session(token) if token else (None, False)
        if not user:
            self._send_error_json(HTTPStatus.UNAUTHORIZED, "请先登录")
            return None
        if self.command in ("POST", "PUT", "DELETE"):
            self._require_csrf()
        if needs_renew and token:
            self._renew_session(token)
        return user

    def _require_csrf(self) -> None:
        csrf = self._cookie(CSRF_COOKIE_NAME) or ""
        header = self.headers.get("X-CSRF-Token", "")
        if not CSRF_TOKEN.fullmatch(csrf) or not header.isascii() or not hmac.compare_digest(csrf, header):
            raise RequestError(HTTPStatus.FORBIDDEN, "CSRF 校验失败")

    def _require_admin(self) -> dict[str, Any] | None:
        user = self._require_auth()
        if user is None:
            return None
        if user.get("role") != "admin":
            self._send_error_json(HTTPStatus.FORBIDDEN, "需要管理员权限")
            return None
        return user

    def _require_admin_token(self, parsed: urllib.parse.ParseResult) -> bool:
        qs = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
        token = self.headers.get("X-Admin-Token") or self._cookie(ADMIN_COOKIE_NAME)
        if "token" in qs or not self.db.verify_admin_token(token):
            self._send_error_json(HTTPStatus.FORBIDDEN, "无效的管理员令牌")
            return False
        return True

    def _set_cookie(self, name: str, token: str | None) -> None:
        admin = name == ADMIN_COOKIE_NAME
        lifetime = ADMIN_COOKIE_MAX_AGE if admin else SESSION_COOKIE_MAX_AGE
        cookie = f"{name}={token or ''}; Path=/; Max-Age={lifetime if token else 0}"
        if name != CSRF_COOKIE_NAME:
            cookie += "; HttpOnly"
        cookie += "; SameSite=Strict" if admin else "; SameSite=Lax"
        if self._is_secure():
            cookie += "; Secure"
        self.send_header("Set-Cookie", cookie)

    # ---- setup endpoints -------------------------------------------------

    def _handle_setup_status(self) -> None:
        self._send_json(
            HTTPStatus.OK,
            {
                "ok": True,
                "needsSetup": self.db.count_users() == 0,
            },
        )

    def _handle_setup_init(self) -> None:
        ip = self._get_client_ip()
        if self.rate_limiter.is_blocked(ip):
            self._send_error_json(
                HTTPStatus.TOO_MANY_REQUESTS, "请求过于频繁，请稍后再试"
            )
            return
        try:
            payload = self._read_json()
            with self.db._transaction():
                if self.db.count_users():
                    raise RequestError(HTTPStatus.FORBIDDEN, "系统已初始化，无法重复设置")
                admin_user = self.db.create_user(payload.get("username"), payload.get("password"), role="admin")
                username = admin_user["username"]
                user_id = admin_user["id"]
                admin_token = self.db.generate_admin_token()
                self.db._finish_storage_migration(user_id)
                self.db.seed_default_icons()
                self.db.seed_user_default_data(user_id)
                self.db.add_admin_log(
                    admin_id=user_id, admin_username=username, action="init_admin",
                    target_id=user_id, target_username=username,
                    detail=json.dumps({"method": "web_setup"}), ip=ip,
                )
                session_token = self.db.create_session(user_id)
            self._send_json(
                HTTPStatus.OK, {"ok": True, "token": admin_token, "user": admin_user},
                session=session_token,
            )
            self.rate_limiter.clear(ip)
            print(f"\n{'=' * 50}")
            print("  WebNav 管理员账户已通过 Web 界面创建")
            print(f"  用户名: {username}")
            print(f"  管理面板令牌: {admin_token}")
            print(f"{'=' * 50}\n")
        except ValueError as error:
            self.rate_limiter.record_failure(ip)
            self._send_error_json(HTTPStatus.BAD_REQUEST, str(error))

    # ---- auth endpoints --------------------------------------------------

    def _handle_auth_login(self) -> None:
        ip = self._get_client_ip()
        payload = self._read_json()
        username = payload.get("username")
        password = payload.get("password")
        if not isinstance(username, str) or not isinstance(password, str) or not username.strip() or not password:
            raise RequestError(HTTPStatus.BAD_REQUEST, "用户名和密码不能为空")
        username = username.strip()
        account = "user:" + hashlib.sha256(username.encode()).hexdigest()
        if self.rate_limiter.is_blocked(ip, account):
            self._send_error_json(
                HTTPStatus.TOO_MANY_REQUESTS, "登录尝试过于频繁，请 10 分钟后再试"
            )
            return
        user = self.db.get_user_by_username(username)
        stored = user["password_hash"] if user else DUMMY_PASSWORD_HASH
        if not check_password_hash(stored, password) or not user:
            self.rate_limiter.record_failure(ip, account)
            self._send_error_json(HTTPStatus.UNAUTHORIZED, "用户名或密码错误")
            return
        with self.db._transaction():
            current = self.db.get_user_by_id(user["id"])
            if not current or current.pop("password_hash") != stored:
                raise RequestError(HTTPStatus.UNAUTHORIZED, "用户名或密码错误")
            session_token = self.db.create_session(user["id"])
        self.rate_limiter.clear(ip, account)
        self._send_json(HTTPStatus.OK, {"ok": True, "user": current}, session=session_token)

    def _handle_auth_logout(self) -> None:
        self._require_csrf()
        if token := self._cookie(SESSION_COOKIE_NAME):
            self.db.delete_session(token)
        self._send_json(HTTPStatus.OK, {"ok": True}, logout=True)

    def _handle_auth_me(self) -> None:
        user = self._get_current_user()
        if not user:
            self._send_error_json(HTTPStatus.UNAUTHORIZED, "未登录")
            return
        csrf = self._cookie(CSRF_COOKIE_NAME) or ""
        if not CSRF_TOKEN.fullmatch(csrf):
            csrf = secrets.token_urlsafe(32)
        self._send_json(HTTPStatus.OK, {"ok": True, "user": user}, csrf=csrf)

    def _handle_auth_profile(self) -> None:
        user = self._require_auth()
        if not user:
            return
        try:
            payload = self._read_json()
            username = payload.get("username")
            if isinstance(username, str) and not username.strip():
                username = None
            password = payload.get("password", "")
            if not isinstance(password, str):
                raise ValueError("密码无效")
            invalidate = payload.get("invalidateOtherSessions", True)
            if not isinstance(invalidate, bool):
                raise ValueError("invalidateOtherSessions 必须为布尔值")
            session = None
            with self.db._transaction():
                if password:
                    old_password = payload.get("currentPassword")
                    stored = self.db.get_user_by_id(user["id"])["password_hash"]
                    if not isinstance(old_password, str) or not check_password_hash(stored, old_password):
                        raise ValueError("当前密码错误")
                self.db.update_user_profile(user["id"], username, password or None)
                if password:
                    if invalidate:
                        self.db.delete_user_sessions(user["id"])
                    else:
                        self.db.delete_session(self._cookie(SESSION_COOKIE_NAME))
                    session = self.db.create_session(user["id"])
                updated = self.db.get_user_by_id(user["id"])
                updated.pop("password_hash")
            self._send_json(HTTPStatus.OK, {"ok": True, "user": updated}, session=session)
        except sqlite3.IntegrityError:
            self._send_error_json(HTTPStatus.BAD_REQUEST, "用户名已被占用")
        except ValueError as error:
            self._send_error_json(HTTPStatus.BAD_REQUEST, str(error))

    # ---- export / import -------------------------------------------------

    def _handle_export(self) -> None:
        user = self._require_auth()
        if not user:
            return
        all_data = self.db.get_storage(user["id"], "local", None)
        text = json.dumps(all_data, ensure_ascii=False, indent=2)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("data.json", text)
            referenced_ids = {match[1].lower() for match in ASSET_REFERENCE.finditer(text)}
            for asset_id in referenced_ids:
                row = self.db.get_asset(asset_id)
                if row and (mime := bitmap_mime(row["content"]) or svg_mime(row["content"])):
                    archive.writestr(f"assets/{asset_id}.{EXT_BY_MIME[mime]}", row["content"])
        export_bytes = buf.getvalue()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "application/zip")
        self.send_header("Content-Length", str(len(export_bytes)))
        self.send_header("Content-Disposition", "attachment; filename=webnav-export.zip")
        self.send_header("Cache-Control", "no-store")
        if self._renewed_session:
            self._set_cookie(SESSION_COOKIE_NAME, self._renewed_session)
            existing_csrf = self._cookie(CSRF_COOKIE_NAME) or ""
            if CSRF_TOKEN.fullmatch(existing_csrf):
                self._set_cookie(CSRF_COOKIE_NAME, existing_csrf)
        self.end_headers()
        self.wfile.write(export_bytes)

    def _handle_import(self, parsed: urllib.parse.ParseResult) -> None:
        user = self._require_auth()
        if not user:
            return
        params = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
        query = dict(params)
        if len(query) != len(params):
            raise RequestError(HTTPStatus.BAD_REQUEST, "导入参数重复")
        if not self._check_storage_account(query, user["id"]):
            return
        mode = query.get("mode", "merge")
        if mode not in ("merge", "overwrite"):
            raise RequestError(HTTPStatus.BAD_REQUEST, "导入模式无效")
        body = self._read_body(MAX_IMPORT_BYTES)
        is_json = split_content_type(self.headers.get("Content-Type")) == "application/json"
        try:
            if is_json:
                items = self._normalize_import_json(parse_json_object(body), mode, legacy=True)
                imported, version = self.db.import_storage(user["id"], items, (), mode)
            else:
                with zipfile.ZipFile(io.BytesIO(body)) as archive:
                    raw, assets = read_archive(archive)
                    items = self._normalize_import_json(raw, mode)
                    imported, version = self.db.import_storage(user["id"], items, assets, mode)
        except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError):
            raise RequestError(HTTPStatus.BAD_REQUEST, "无效的 ZIP 文件") from None
        except ValueError as error:
            raise RequestError(HTTPStatus.BAD_REQUEST, str(error)) from None
        self._send_json(HTTPStatus.OK, {
            "ok": True, "version": version,
            "stats": {"iconsImported": imported, "format": "json" if is_json else "zip"},
        })

    def _normalize_import_json(self, raw: dict, mode: str, *, legacy: bool = False) -> dict:
        """Normalize imported JSON to storage-dump format.

        Accepts two shapes:
          1. New-format storage dump: { "MyLocalNewTabData": {...}, ... }
          2. Legacy direct format:    { "categories": [...], "activeCategory": "...", ... }

        Returns a dict suitable for ``set_storage``.
        """
        if (legacy or mode == "merge") and DATA_KEY not in raw and "categories" in raw:
            settings = {key: raw[key] for key in ("background", "uiOpacity") if key in raw}
            raw = {DATA_KEY: raw}
            if settings:
                raw[SETTINGS_KEY] = settings
        if not isinstance(raw.get(SETTINGS_KEY, {}), dict):
            raise ValueError("设置格式无效")
        if mode == "overwrite" and DATA_KEY not in raw:
            raise ValueError("覆盖导入缺少书签数据")
        if DATA_KEY in raw:
            self._validate_tab_data(raw[DATA_KEY])
        return raw

    def _validate_tab_data(self, data: dict) -> None:
        if not isinstance(data, dict) or not isinstance(data.get("categories"), list):
            raise ValueError("分类数据无效")
        for category in data["categories"]:
            if not isinstance(category, dict) or not isinstance(category.get("name", ""), str):
                raise ValueError("分类数据无效")
            self._validate_bookmarks(category.get("bookmarks"))

    def _validate_bookmarks(self, nodes: list) -> None:
        if not isinstance(nodes, list):
            raise ValueError("书签格式无效")
        for node in nodes:
            if not isinstance(node, dict) or not isinstance(node.get("title", ""), str):
                raise ValueError("书签格式无效")
            if node.get("type") == "folder":
                self._validate_bookmarks(node.get("children"))
            elif not bookmark_url_key(node):
                raise ValueError("书签地址无效")

    # ---- storage endpoints (require auth) --------------------------------

    def _handle_storage_get(self) -> None:
        user = self._require_auth()
        if not user:
            return
        try:
            payload = self._read_json()
            if not self._check_storage_account(payload, user["id"]):
                return
            area = normalize_area(payload.get("area"))
            keys_raw = payload.get("keys")
            if keys_raw is None:
                keys = None
            elif isinstance(keys_raw, list):
                keys = [str(k) for k in keys_raw]
            elif isinstance(keys_raw, str):
                keys = [keys_raw]
            else:
                keys = []
            if keys is not None and len(keys) > 10000:
                raise ValueError("查询键过多")
            items, version = self.db.get_versioned_storage(user["id"], area, keys)
            self._send_json(HTTPStatus.OK, {"ok": True, "items": items, "version": version})
        except ValueError as error:
            self._send_error_json(HTTPStatus.BAD_REQUEST, str(error))

    def _check_storage_account(self, payload: dict, user_id: str) -> bool:
        if "expectedUserId" not in payload:
            return True
        if not isinstance(payload["expectedUserId"], str):
            raise ValueError("expectedUserId 必须是字符串")
        if payload["expectedUserId"] == user_id:
            return True
        self._send_json(HTTPStatus.CONFLICT, {
            "ok": False, "code": "ACCOUNT_MISMATCH", "error": "当前登录账户已切换，请刷新页面",
        })
        return False

    def _handle_storage_set(self) -> None:
        user = self._require_auth()
        if not user:
            return
        try:
            payload = self._read_json(MAX_STORAGE_BYTES)
            if not self._check_storage_account(payload, user["id"]):
                return
            area = normalize_area(payload.get("area"))
            items = payload.get("items")
            if not isinstance(items, dict):
                raise ValueError("items 必须是对象")
            if DATA_KEY in items:
                self._validate_tab_data(items[DATA_KEY])
            expected = payload.get("expectedVersion")
            if "expectedVersion" in payload and type(expected) is not int:
                raise ValueError("expectedVersion 必须是整数")
            version = self.db.set_storage(user["id"], area, items, expected)
            self._send_json(HTTPStatus.OK, {"ok": True, "version": version})
        except ValueError as error:
            self._send_error_json(HTTPStatus.BAD_REQUEST, str(error))

    def _handle_storage_remove(self) -> None:
        user = self._require_auth()
        if not user:
            return
        try:
            payload = self._read_json()
            if not self._check_storage_account(payload, user["id"]):
                return
            area = normalize_area(payload.get("area"))
            keys = payload.get("keys") or []
            if not isinstance(keys, list):
                raise ValueError("keys 必须是数组")
            version = self.db.remove_storage(user["id"], area, [str(key) for key in keys])
            self._send_json(HTTPStatus.OK, {"ok": True, "version": version})
        except ValueError as error:
            self._send_error_json(HTTPStatus.BAD_REQUEST, str(error))

    def _handle_storage_list_backups(self) -> None:
        user = self._require_auth()
        if not user:
            return
        backups = self.db.list_storage_backups(user["id"])
        self._send_json(HTTPStatus.OK, {"ok": True, "backups": backups})

    def _handle_storage_restore(self) -> None:
        user = self._require_auth()
        if not user:
            return
        try:
            payload = self._read_json()
            backup_id = payload.get("backupId")
            if isinstance(backup_id, str) and re.fullmatch(r"[0-9]{1,19}", backup_id):
                backup_id = int(backup_id)
            if type(backup_id) is not int or not 0 < backup_id < 2**63:
                raise ValueError("backupId 无效")
            version = self.db.restore_storage_backup(user["id"], backup_id)
            if version is None:
                self._send_error_json(HTTPStatus.NOT_FOUND, "备份记录不存在")
                return
            self._send_json(HTTPStatus.OK, {"ok": True, "version": version})
        except ValueError as error:
            self._send_error_json(HTTPStatus.BAD_REQUEST, str(error))

    def _handle_assets_create(self, parsed: urllib.parse.ParseResult) -> None:
        if not self._require_auth():
            return
        body = self._read_body(DEFAULT_REMOTE_ASSET_MAX_BYTES)
        qs = urllib.parse.parse_qs(parsed.query or "")
        source_url = (qs.get("source_url") or [""])[0]
        if not source_url.startswith(("http://", "https://")):
            source_url = ""
        self._save_bitmap(body, source_url)

    def _save_bitmap(self, body: bytes, source_url: str, final_url: str | None = None) -> None:
        try:
            record = self.db.store_asset(body, source_url=source_url)
        except ValueError as error:
            raise RequestError(HTTPStatus.BAD_REQUEST, str(error)) from None
        path = f"/assets/{record['id']}.{record['ext']}"
        payload = {
            "ok": True, "id": record["id"], "ext": record["ext"], "mime": record["mime"],
            "path": path, "url": self._absolute_url(path),
        }
        if final_url:
            payload.update(sourceUrl=source_url, finalUrl=final_url)
        self._send_json(HTTPStatus.OK, payload)

    def _fetch_parameters(self, maximum: int) -> tuple[str, int]:
        payload = self._read_json()
        source_url = payload.get("url")
        if not isinstance(source_url, str) or not source_url.strip():
            raise RequestError(HTTPStatus.BAD_REQUEST, "url 不能为空")
        return source_url.strip(), remote_limit(payload.get("maxBytes"), maximum)

    def _handle_assets_fetch(self) -> None:
        if not self._require_auth():
            return
        source_url, limit = self._fetch_parameters(DEFAULT_REMOTE_ASSET_MAX_BYTES)
        body, _, final_url = fetch_remote_binary(source_url, max_bytes=limit)
        self._save_bitmap(body, source_url, final_url)

    def _handle_text_fetch(self) -> None:
        if not self._require_auth():
            return
        source_url, limit = self._fetch_parameters(DEFAULT_REMOTE_TEXT_MAX_BYTES)
        text, content_type, final_url = fetch_remote_text(source_url, max_bytes=limit)
        self._send_json(HTTPStatus.OK, {
            "ok": True, "text": text, "contentType": content_type,
            "sourceUrl": source_url, "finalUrl": final_url,
        })

    def _handle_assets_cleanup(self) -> None:
        user = self._require_auth()
        if not user:
            return
        payload = self._read_json(1024 * 1024)
        grace_days = payload.get("graceDays", 30)
        if type(grace_days) is not int or grace_days < 0:
            raise RequestError(HTTPStatus.BAD_REQUEST, "graceDays 必须是非负整数")
        if user["role"] != "admin":
            grace_days = max(30, grace_days)
        deleted = self.db.cleanup_unused_assets(grace_days=grace_days)
        self._send_json(HTTPStatus.OK, {"ok": True, "deleted": deleted})

    def _handle_get_asset(self, path: str) -> None:
        match = re.fullmatch(r"/assets/([0-9a-f]{32})(?:\.([a-z0-9]{1,8}))?", path)
        if not match:
            self._send_error_json(HTTPStatus.NOT_FOUND, "资源不存在")
            return
        asset_id = match.group(1)
        row = self.db.get_asset(asset_id)
        if not row:
            self._send_error_json(HTTPStatus.NOT_FOUND, "资源不存在")
            return

        content: bytes = row["content"]
        mime = bitmap_mime(content) or svg_mime(content)
        safe = mime is not None
        try:
            self.send_response(HTTPStatus.OK)
            if mime == "image/svg+xml":
                self.send_header("Content-Type", "image/svg+xml; charset=utf-8")
            else:
                self.send_header("Content-Type", mime if safe else "application/octet-stream")
            self.send_header("Content-Length", str(len(content)))
            if safe:
                self.send_header("Cache-Control", "public, max-age=31536000, immutable")
                if re.fullmatch(r"[0-9a-f]{64}", row["sha256"]):
                    self.send_header("ETag", row["sha256"])
            else:
                self.send_header("Content-Disposition", "attachment")
                self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(content)
        except (BrokenPipeError, ConnectionError, OSError):
            pass

    def _handle_static(
        self, request_path: str, parsed: urllib.parse.ParseResult | None = None
    ) -> None:
        path = urllib.parse.unquote(request_path)
        token = None
        if path in ("/", "/newtab.html"):
            rel = "newtab.html"
        elif path == "/admin":
            qs = urllib.parse.parse_qs(parsed.query if parsed else "", keep_blank_values=True)
            token = qs.get("token", [self._cookie(ADMIN_COOKIE_NAME)])[0]
            if not self.db.verify_admin_token(token):
                self._send_error_json(
                    HTTPStatus.FORBIDDEN,
                    "无效的管理员令牌，请使用正确的带 token 的链接访问管理面板",
                )
                return
            rel = "admin.html"
        else:
            rel = path.removeprefix("/")
            parts = rel.split("/")
            if (not path.startswith("/") or len(parts) < 2 or "\\" in rel or "\x00" in rel
                    or any(not part or part.startswith(".") for part in parts)
                    or Path(rel).suffix.lower() not in STATIC_EXTENSIONS.get(parts[0], ())):
                raise RequestError(HTTPStatus.NOT_FOUND, "文件不存在")

        root = self.static_root.resolve()
        candidate = root
        try:
            for part in rel.split("/"):
                candidate = candidate / part
                if candidate.is_symlink():
                    raise RequestError(HTTPStatus.FORBIDDEN, "禁止访问")
            candidate = candidate.resolve(strict=True)
            if not candidate.is_relative_to(root) or not candidate.is_file():
                raise RequestError(HTTPStatus.FORBIDDEN, "禁止访问")
            data = candidate.read_bytes()
        except OSError:
            raise RequestError(HTTPStatus.NOT_FOUND, "文件不存在") from None

        etag = f'"{hashlib.sha256(data).hexdigest()[:16]}"'
        cache_control = (
            "no-store"
            if rel in PAGE_CSP
            else ("no-cache" if rel.endswith((".js", ".css")) else "public, max-age=3600")
        )
        mime, _ = mimetypes.guess_type(str(candidate))
        content_type = mime or "application/octet-stream"
        try:
            if rel not in PAGE_CSP and self.headers.get("If-None-Match") == etag:
                self.send_response(HTTPStatus.NOT_MODIFIED)
                self.send_header("ETag", etag)
                self.send_header("Cache-Control", cache_control)
                self.end_headers()
                return
            self.send_response(HTTPStatus.OK)
            self.send_header(
                "Content-Type",
                (
                    f"{content_type}; charset=utf-8"
                    if content_type.startswith("text/")
                    else content_type
                ),
            )
            self.send_header("Content-Length", str(len(data)))
            if token:
                self._set_cookie(ADMIN_COOKIE_NAME, token)
            if rel in PAGE_CSP:
                self.send_header("Content-Security-Policy", PAGE_CSP[rel])
            else:
                self.send_header("ETag", etag)
            self.send_header("Cache-Control", cache_control)
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionError, OSError):
            pass

    # ---- admin API -------------------------------------------------------

    def _route_admin_get(self, parsed: urllib.parse.ParseResult) -> None:
        if not self._require_admin_token(parsed):
            return
        if parsed.path == "/api/admin/users":
            self._handle_admin_list_users()
        elif parsed.path == "/api/admin/logs":
            self._handle_admin_get_logs(parsed)
        else:
            self._send_error_json(HTTPStatus.NOT_FOUND, "接口不存在")

    def _route_admin_post(self, parsed: urllib.parse.ParseResult) -> None:
        if not self._require_admin_token(parsed):
            return
        if parsed.path == "/api/admin/users":
            self._handle_admin_create_user()
        elif parsed.path == "/api/admin/logs/cleanup":
            self._handle_admin_cleanup_logs()
        elif parsed.path == "/api/admin/token/regenerate":
            self._handle_admin_regenerate_token()
        else:
            self._send_error_json(HTTPStatus.NOT_FOUND, "接口不存在")

    def _route_admin_put(self, parsed: urllib.parse.ParseResult) -> None:
        if not self._require_admin_token(parsed):
            return
        m = re.fullmatch(r"/api/admin/users/([0-9a-f]{32})/role", parsed.path)
        if m:
            self._handle_admin_update_role(m.group(1))
            return
        m = re.fullmatch(r"/api/admin/users/([0-9a-f]{32})", parsed.path)
        if m:
            self._handle_admin_reset_password(m.group(1))
            return
        self._send_error_json(HTTPStatus.NOT_FOUND, "接口不存在")

    def _route_admin_delete(self, parsed: urllib.parse.ParseResult) -> None:
        if not self._require_admin_token(parsed):
            return
        m = re.fullmatch(r"/api/admin/users/([0-9a-f]{32})", parsed.path)
        if m:
            self._handle_admin_delete_user(m.group(1))
            return
        self._send_error_json(HTTPStatus.NOT_FOUND, "接口不存在")

    def _handle_admin_list_users(self) -> None:
        admin = self._require_admin()
        if not admin:
            return
        self._send_json(HTTPStatus.OK, {"ok": True, "users": self.db.list_users()})

    def _handle_admin_create_user(self) -> None:
        admin = self._require_admin()
        if not admin:
            return
        try:
            payload = self._read_json()
            role = payload.get("role", "user")
            if role not in ("user", "admin"):
                raise ValueError("角色必须是 user 或 admin")
            with self.db._transaction():
                new_user = self.db.create_user(payload.get("username"), payload.get("password"), role=role)
                self.db.seed_user_default_data(new_user["id"])
            ip = self._get_client_ip()
            self.db.add_admin_log(
                admin_id=admin["id"],
                admin_username=admin["username"],
                action="create_user",
                target_id=new_user["id"],
                target_username=new_user["username"],
                detail=json.dumps({"role": role}),
                ip=ip,
            )
            self._send_json(HTTPStatus.OK, {"ok": True, "user": new_user})
        except sqlite3.IntegrityError:
            self._send_error_json(HTTPStatus.BAD_REQUEST, "用户名已存在")
        except ValueError as error:
            self._send_error_json(HTTPStatus.BAD_REQUEST, str(error))

    def _handle_admin_delete_user(self, target_id: str) -> None:
        admin = self._require_admin()
        if not admin:
            return
        if target_id == admin["id"]:
            self._send_error_json(HTTPStatus.BAD_REQUEST, "不能删除自己")
            return
        target = self.db.get_user_by_id(target_id)
        if not target:
            self._send_error_json(HTTPStatus.NOT_FOUND, "用户不存在")
            return
        if target["role"] == "admin":
            self._send_error_json(
                HTTPStatus.BAD_REQUEST, "不能删除管理员账户，请先降级"
            )
            return
        self.db.delete_user(target_id)
        ip = self._get_client_ip()
        self.db.add_admin_log(
            admin_id=admin["id"],
            admin_username=admin["username"],
            action="delete_user",
            target_id=target_id,
            target_username=target["username"],
            ip=ip,
        )
        self._send_json(HTTPStatus.OK, {"ok": True})

    def _handle_admin_update_role(self, target_id: str) -> None:
        new_role = self._read_json().get("role")
        with self.db._transaction():
            admin = self._require_admin()
            if not admin:
                return
            if target_id == admin["id"]:
                raise RequestError(HTTPStatus.BAD_REQUEST, "不能修改自己的角色")
            if new_role not in ("user", "admin"):
                raise RequestError(HTTPStatus.BAD_REQUEST, "角色必须是 user 或 admin")
            target = self.db.get_user_by_id(target_id)
            if not target:
                raise RequestError(HTTPStatus.NOT_FOUND, "用户不存在")
            old_role = target["role"]
            if old_role == "admin" and new_role == "user" and self.db.count_admins() <= 1:
                raise RequestError(HTTPStatus.BAD_REQUEST, "至少需要保留一个管理员")
            self.db.update_user_role(target_id, new_role)
            ip = self._get_client_ip()
            self.db.add_admin_log(
                admin_id=admin["id"],
                admin_username=admin["username"],
                action="role_change",
                target_id=target_id,
                target_username=target["username"],
                detail=json.dumps({"old_role": old_role, "new_role": new_role}),
                ip=ip,
            )
        self._send_json(HTTPStatus.OK, {"ok": True})

    def _handle_admin_reset_password(self, target_id: str) -> None:
        admin = self._require_admin()
        if not admin:
            return
        try:
            payload = self._read_json()
            new_password = payload.get("password") or ""
            with self.db._transaction():
                target = self.db.get_user_by_id(target_id)
                if not target:
                    raise RequestError(HTTPStatus.NOT_FOUND, "用户不存在")
                if target["role"] == "admin" and target_id != admin["id"]:
                    raise ValueError("不能重置其他管理员的密码")
                self.db.update_user_profile(target_id, password=new_password)
                self.db.delete_user_sessions(target_id)
            ip = self._get_client_ip()
            self.db.add_admin_log(
                admin_id=admin["id"],
                admin_username=admin["username"],
                action="reset_password",
                target_id=target_id,
                target_username=target["username"],
                ip=ip,
            )
            self._send_json(HTTPStatus.OK, {"ok": True})
        except ValueError as error:
            self._send_error_json(HTTPStatus.BAD_REQUEST, str(error))

    def _handle_admin_get_logs(self, parsed: urllib.parse.ParseResult) -> None:
        admin = self._require_admin()
        if not admin:
            return
        qs = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)

        def page_param(key: str, default: int, maximum: int) -> int:
            values = qs.get(key, [str(default)])
            if (len(values) != 1 or not re.fullmatch(r"[0-9]{1,7}", values[0])
                    or not 1 <= int(values[0]) <= maximum):
                raise RequestError(HTTPStatus.BAD_REQUEST, "分页参数无效")
            return int(values[0])

        page = page_param("page", 1, 1000000)
        page_size = page_param("pageSize", 30, 100)
        logs, total = self.db.get_admin_logs(page, page_size)
        self._send_json(HTTPStatus.OK, {"ok": True, "logs": logs, "total": total})

    def _handle_admin_cleanup_logs(self) -> None:
        admin = self._require_admin()
        if not admin:
            return
        try:
            payload = self._read_json()
            before_days = payload.get("beforeDays", 30)
            if type(before_days) is not int or not 1 <= before_days <= 10**9:
                raise ValueError("天数必须为有效正整数")
            exported, deleted = self.db.cleanup_admin_logs(before_days)
            ip = self._get_client_ip()
            self.db.add_admin_log(
                admin_id=admin["id"],
                admin_username=admin["username"],
                action="cleanup_logs",
                detail=json.dumps({"deleted": deleted, "before_days": before_days}),
                ip=ip,
            )
            self._send_json(
                HTTPStatus.OK, {"ok": True, "deleted": deleted, "exported": exported}
            )
        except ValueError as error:
            self._send_error_json(HTTPStatus.BAD_REQUEST, str(error))

    def _handle_admin_regenerate_token(self) -> None:
        admin = self._require_admin()
        if not admin:
            return
        new_token = self.db.generate_admin_token()
        ip = self._get_client_ip()
        self.db.add_admin_log(
            admin_id=admin["id"],
            admin_username=admin["username"],
            action="regenerate_token",
            detail=json.dumps({"note": "admin token regenerated"}),
            ip=ip,
        )
        self._send_json(HTTPStatus.OK, {"ok": True, "token": new_token}, admin_token=new_token)


# ---------------------------------------------------------------------------
# Startup
# ---------------------------------------------------------------------------


def setup_admin(db: Database) -> str | None:
    """Ensure at least one admin exists. Returns admin user_id or None if
    waiting for web-based setup."""
    if db.count_users() > 0:
        users = db.list_users()
        admin_id = None
        for u in users:
            if u["role"] == "admin":
                admin_id = u["id"]
                break
        if not admin_id:
            first = users[0]
            db.update_user_role(first["id"], "admin")
            admin_id = first["id"]
            print(f"Promoted user '{first['username']}' to admin")

        # Ensure admin token exists (compatibility with upgrades)
        if not db.get_setting("admin_token_hash"):
            token = db.generate_admin_token()
            print(f"\n{'=' * 50}")
            print("  WebNav 管理员令牌已自动生成（升级兼容）")
            print(f"  管理面板: /admin?token={token}")
            print(f"{'=' * 50}\n")
        return admin_id

    # No users yet
    admin_user = os.environ.get("WEBNAV_ADMIN_USER", "").strip()
    admin_pass = os.environ.get("WEBNAV_ADMIN_PASSWORD", "")

    if admin_user and admin_pass:
        print(f"Creating admin user from environment: {admin_user}")
        new_admin = db.create_user(admin_user, admin_pass, role="admin")
        token = db.generate_admin_token()
        db.add_admin_log(
            admin_id=new_admin["id"],
            admin_username=admin_user,
            action="init_admin",
            target_id=new_admin["id"],
            target_username=admin_user,
            detail=json.dumps({"method": "env"}),
        )
        print(f"Admin user created: {admin_user} (id: {new_admin['id']})")
        print(f"\n{'=' * 50}")
        print(f"  管理面板: /admin?token={token}")
        print("  请妥善保管此令牌！")
        print(f"{'=' * 50}\n")
        return new_admin["id"]

    # No env vars, no users → wait for web setup
    print(f"\n{'=' * 50}")
    print("  WebNav 首次启动 — 等待通过 Web 界面完成初始化")
    print("  请在浏览器中打开服务地址来设置管理员账户")
    print(f"{'=' * 50}\n")
    return None


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="WebNav local web server with SQLite persistence"
    )
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR))
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    data_dir = Path(args.data_dir).resolve()
    db_path = data_dir / "webnav.db"
    for path in (data_dir, db_path, data_dir / "webnav.db-wal", data_dir / "webnav.db-shm"):
        if path.exists() and not os.access(path, os.W_OK):
            raise SystemExit(
                f"无法写入 {path}。请检查数据目录及 SQLite 文件的写权限。"
            )
    db = Database(db_path)

    admin_id = setup_admin(db)

    if admin_id is not None:
        db._finish_storage_migration(admin_id)
        print("Seeding default icons...")
        db.seed_default_icons()
        db.seed_user_default_data(admin_id)
    else:
        print("Seeding default icons...")
        db.seed_default_icons()

    rate_limiter = LoginRateLimiter()
    _start_rate_limiter_cleanup(rate_limiter)

    WebNavHandler.db = db
    WebNavHandler.static_root = WORKSPACE_ROOT
    WebNavHandler.rate_limiter = rate_limiter

    # Startup: create initial backup for all users
    try:
        backup_count = db.backup_all_users()
        if backup_count > 0:
            print(f"Startup backup: created {backup_count} backup(s)")
    except Exception as e:
        print(f"Startup backup warning: {e}")

    print(
        "Change-triggered backup enabled (backup before each data write, keep last 3 per user)"
    )

    # Startup: auto-cleanup stale orphan assets (>30 days, unreferenced)
    try:
        cleaned = db.cleanup_unused_assets(30)
        if cleaned > 0:
            print(f"Startup cleanup: removed {cleaned} stale asset(s)")
    except Exception as e:
        print(f"Startup cleanup warning: {e}")

    server = WebNavServer((args.host, args.port), WebNavHandler)
    print(f"\nWebNav server listening on http://{args.host}:{args.port}")
    print(f"SQLite DB: {data_dir / 'webnav.db'}")

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        db.close()


if __name__ == "__main__":
    main()
