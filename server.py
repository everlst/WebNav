#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import hmac
import io
import json
import mimetypes
import os
import re
import secrets
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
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

SESSION_COOKIE_NAME = "webnav_session"
SESSION_COOKIE_MAX_AGE = 315360000  # ~10 years

# Login rate-limiting
RATE_LIMIT_MAX_FAILURES = 10
RATE_LIMIT_WINDOW_SECONDS = 600  # 10 minutes
RATE_LIMIT_CLEANUP_INTERVAL = 3600  # 1 hour

# Data backup (change-triggered)
BACKUP_MAX_PER_USER = 3  # keep last 3 backups per user

# Default bookmark URLs used to detect data reset
DEFAULT_BOOKMARK_URLS = frozenset(
    bm["url"]
    for bm in [
        {"file": "google.png", "title": "Google", "url": "https://www.google.com"},
        {
            "file": "bilibili.png",
            "title": "Bilibili",
            "url": "https://www.bilibili.com",
        },
        {"file": "github.png", "title": "GitHub", "url": "https://github.com"},
    ]
)

EXT_BY_MIME = {
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "image/avif": "avif",
    "image/gif": "gif",
    "image/svg+xml": "svg",
    "image/x-icon": "ico",
    "image/vnd.microsoft.icon": "ico",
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


def normalize_ext(ext: str | None) -> str:
    if not ext:
        return "bin"
    clean = ext.lower().strip().lstrip(".")
    if clean == "jpeg":
        return "jpg"
    if clean == "svg+xml":
        return "svg"
    if not re.fullmatch(r"[a-z0-9]{1,8}", clean):
        return "bin"
    return clean


def split_content_type(content_type: str | None) -> str:
    if not content_type:
        return "application/octet-stream"
    return content_type.split(";", 1)[0].strip().lower() or "application/octet-stream"


def ext_from_filename(filename: str | None) -> str | None:
    if not filename:
        return None
    base = filename.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    if "." not in base:
        return None
    return normalize_ext(base.rsplit(".", 1)[-1])


def ext_from_url(url: str | None) -> str | None:
    if not url:
        return None
    try:
        parsed = urllib.parse.urlparse(url)
        name = parsed.path.rsplit("/", 1)[-1]
    except Exception:
        return None
    return ext_from_filename(name)


def resolve_asset_ext(
    mime: str, filename: str | None = None, source_url: str | None = None
) -> str:
    from_name = ext_from_filename(filename)
    if from_name:
        return from_name
    from_url = ext_from_url(source_url)
    if from_url:
        return from_url
    if mime in EXT_BY_MIME:
        return EXT_BY_MIME[mime]
    guessed = mimetypes.guess_extension(mime or "") or ""
    return normalize_ext(guessed)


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

    def record_failure(self, ip: str) -> None:
        with self._lock:
            self._failures.setdefault(ip, []).append(time.time())

    def is_blocked(self, ip: str) -> bool:
        with self._lock:
            timestamps = self._failures.get(ip)
            if not timestamps:
                return False
            cutoff = time.time() - RATE_LIMIT_WINDOW_SECONDS
            recent = [t for t in timestamps if t > cutoff]
            self._failures[ip] = recent
            return len(recent) >= RATE_LIMIT_MAX_FAILURES

    def clear(self, ip: str) -> None:
        with self._lock:
            self._failures.pop(ip, None)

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
        self.lock = threading.Lock()
        self._init_schema()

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
            self._migrate_storage_table()
            self.conn.commit()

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

    def _finish_storage_migration(self, admin_id: str) -> None:
        """Move rows from _storage_old to storage with user_id = admin_id."""
        with self.lock:
            try:
                self.conn.execute(
                    """
                    INSERT OR IGNORE INTO storage (user_id, area, key, value, updated_at)
                    SELECT ?, area, key, value, updated_at FROM _storage_old
                    """,
                    (admin_id,),
                )
                self.conn.execute("DROP TABLE IF EXISTS _storage_old")
                self.conn.commit()
            except sqlite3.OperationalError:
                pass  # _storage_old doesn't exist, nothing to migrate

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
        with self.lock:
            self.conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )
            self.conn.commit()

    def generate_admin_token(self) -> str:
        token = secrets.token_urlsafe(32)
        self.set_setting("admin_token", token)
        return token

    def verify_admin_token(self, token: str | None) -> bool:
        if not token:
            return False
        stored = self.get_setting("admin_token")
        if not stored:
            return False
        return hmac.compare_digest(stored, token)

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
        user_id = uuid4().hex
        ts = now_ts()
        pw_hash = make_password_hash(password)
        with self.lock:
            self.conn.execute(
                """
                INSERT INTO users (id, username, original_username, password_hash, role, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (user_id, username, username, pw_hash, role, ts, ts),
            )
            self.conn.commit()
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
        with self.lock:
            user = self.conn.execute(
                "SELECT id FROM users WHERE id = ?", (user_id,)
            ).fetchone()
            if not user:
                return False
            if username is not None:
                self.conn.execute(
                    "UPDATE users SET username = ?, updated_at = ? WHERE id = ?",
                    (username, ts, user_id),
                )
            if password is not None:
                pw_hash = make_password_hash(password)
                self.conn.execute(
                    "UPDATE users SET password_hash = ?, updated_at = ? WHERE id = ?",
                    (pw_hash, ts, user_id),
                )
            self.conn.commit()
        return True

    def update_user_role(self, user_id: str, new_role: str) -> bool:
        ts = now_ts()
        with self.lock:
            self.conn.execute(
                "UPDATE users SET role = ?, updated_at = ? WHERE id = ?",
                (new_role, ts, user_id),
            )
            self.conn.commit()
        return True

    def delete_user(self, user_id: str) -> bool:
        with self.lock:
            self.conn.execute("DELETE FROM storage WHERE user_id = ?", (user_id,))
            self.conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
            cursor = self.conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
            self.conn.commit()
            return cursor.rowcount > 0

    # ---- session management ----------------------------------------------

    def create_session(self, user_id: str) -> str:
        token = secrets.token_urlsafe(48)
        ts = now_ts()
        with self.lock:
            self.conn.execute(
                "INSERT INTO sessions (token, user_id, created_at) VALUES (?, ?, ?)",
                (token, user_id, ts),
            )
            self.conn.commit()
        return token

    def get_session_user(self, token: str) -> dict[str, Any] | None:
        with self.lock:
            row = self.conn.execute(
                """
                SELECT u.id, u.username, u.original_username, u.role, u.created_at, u.updated_at
                FROM sessions s JOIN users u ON s.user_id = u.id
                WHERE s.token = ?
                """,
                (token,),
            ).fetchone()
        return dict(row) if row else None

    def delete_session(self, token: str) -> None:
        with self.lock:
            self.conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
            self.conn.commit()

    def delete_other_sessions(self, user_id: str, keep_token: str) -> None:
        with self.lock:
            self.conn.execute(
                "DELETE FROM sessions WHERE user_id = ? AND token != ?",
                (user_id, keep_token),
            )
            self.conn.commit()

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
        with self.lock:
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
            self.conn.commit()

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
                "SELECT * FROM admin_logs ORDER BY created_at DESC LIMIT ? OFFSET ?",
                (page_size, offset),
            ).fetchall()
        return [dict(r) for r in rows], total

    def cleanup_admin_logs(self, before_days: int) -> tuple[list[dict], int]:
        cutoff = now_ts() - before_days * 86400
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM admin_logs WHERE created_at < ? ORDER BY created_at",
                (cutoff,),
            ).fetchall()
            exported = [dict(r) for r in rows]
            cursor = self.conn.execute(
                "DELETE FROM admin_logs WHERE created_at < ?", (cutoff,)
            )
            deleted = cursor.rowcount
            self.conn.commit()
        return exported, deleted

    # ---- default data seeding --------------------------------------------

    def seed_default_icons(self) -> None:
        """Import default bookmark icons from default_icons/ directory."""
        if not DEFAULT_ICONS_DIR.is_dir():
            return
        for entry in DEFAULT_ICONS_DIR.iterdir():
            if not entry.is_file():
                continue
            try:
                content = entry.read_bytes()
                mime_guess, _ = mimetypes.guess_type(entry.name)
                mime = mime_guess or "application/octet-stream"
                ext = normalize_ext(entry.suffix)
                self.store_asset(
                    content, mime, ext, source_url=f"default_icons/{entry.name}"
                )
            except Exception:
                pass

    def seed_user_default_data(self, user_id: str) -> None:
        """If the user has no stored data yet, insert default bookmarks."""
        existing = self.get_storage(user_id, "local", ["MyLocalNewTabData"])
        if existing:
            return  # user already has data

        bookmarks = []
        for bm in DEFAULT_BOOKMARKS:
            icon_file = DEFAULT_ICONS_DIR / bm["file"]
            icon_path = ""
            if icon_file.is_file():
                try:
                    content = icon_file.read_bytes()
                    mime_guess, _ = mimetypes.guess_type(bm["file"])
                    mime = mime_guess or "application/octet-stream"
                    ext = normalize_ext(icon_file.suffix)
                    record = self.store_asset(content, mime, ext)
                    icon_path = f"/assets/{record['id']}.{record['ext']}"
                except Exception:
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

    def set_storage(self, user_id: str, area: str, items: dict[str, Any]) -> None:
        ts = now_ts()
        with self.lock:
            for key, value in items.items():
                payload = json.dumps(value, ensure_ascii=False)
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
            self.conn.commit()

    def remove_storage(self, user_id: str, area: str, keys: list[str]) -> None:
        if not keys:
            return
        placeholders = ",".join("?" for _ in keys)
        with self.lock:
            self.conn.execute(
                f"DELETE FROM storage WHERE user_id = ? AND area = ? AND key IN ({placeholders})",
                [user_id, area, *keys],
            )
            self.conn.commit()

    def store_asset(
        self,
        content: bytes,
        mime: str,
        ext: str,
        source_url: str = "",
    ) -> dict[str, str]:
        digest = hashlib.sha256(content).hexdigest()
        with self.lock:
            existed = self.conn.execute(
                "SELECT id, ext, mime, sha256 FROM assets WHERE sha256 = ?",
                (digest,),
            ).fetchone()
            if existed:
                return {
                    "id": existed["id"],
                    "ext": existed["ext"],
                    "mime": existed["mime"],
                    "sha256": existed["sha256"],
                }

            asset_id = uuid4().hex
            self.conn.execute(
                """
                INSERT INTO assets(id, ext, mime, content, sha256, source_url, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (asset_id, ext, mime, content, digest, source_url, now_ts()),
            )
            self.conn.commit()
            return {"id": asset_id, "ext": ext, "mime": mime, "sha256": digest}

    def import_asset(
        self,
        asset_id: str,
        content: bytes,
        mime: str,
        ext: str,
    ) -> bool:
        """Import an asset preserving its original ID.

        Uses INSERT OR REPLACE on the primary key.  If a *different* row with
        the same sha256 already exists (UNIQUE constraint), that old row is
        deleted first so the imported ID wins — this keeps data.json
        references intact.

        Returns True if a row was actually written, False if skipped (same id
        and same content already present).
        """
        digest = hashlib.sha256(content).hexdigest()
        with self.lock:
            # Fast path: exact same id + content already present
            existing_by_id = self.conn.execute(
                "SELECT sha256 FROM assets WHERE id = ?", (asset_id,)
            ).fetchone()
            if existing_by_id and existing_by_id["sha256"] == digest:
                return False  # identical, skip

            # Remove any OTHER row that owns the same sha256 to avoid
            # UNIQUE-constraint violation on insert.
            self.conn.execute(
                "DELETE FROM assets WHERE sha256 = ? AND id != ?",
                (digest, asset_id),
            )

            self.conn.execute(
                """
                INSERT OR REPLACE INTO assets(id, ext, mime, content, sha256, source_url, created_at)
                VALUES (?, ?, ?, ?, ?, '', ?)
                """,
                (asset_id, ext, mime, content, digest, now_ts()),
            )
            self.conn.commit()
            return True

    def get_asset(self, asset_id: str) -> sqlite3.Row | None:
        with self.lock:
            return self.conn.execute(
                "SELECT id, ext, mime, content, sha256 FROM assets WHERE id = ?",
                (asset_id,),
            ).fetchone()

    def cleanup_unused_assets(self, active_ids: list[str], grace_days: int = 30) -> int:
        """Delete assets not in active_ids and older than grace_days."""
        if not active_ids:
            # If no active IDs provided, only clean very old orphans
            grace_days = max(grace_days, 90)
        cutoff = now_ts() - grace_days * 86400
        with self.lock:
            if active_ids:
                placeholders = ",".join("?" for _ in active_ids)
                cursor = self.conn.execute(
                    f"""DELETE FROM assets
                       WHERE id NOT IN ({placeholders})
                       AND created_at < ?""",
                    [*active_ids, cutoff],
                )
            else:
                cursor = self.conn.execute(
                    "DELETE FROM assets WHERE created_at < ?",
                    (cutoff,),
                )
            deleted = cursor.rowcount
            if deleted > 0:
                self.conn.commit()
                # Reclaim disk space after large deletions
                try:
                    self.conn.execute("PRAGMA incremental_vacuum")
                except Exception:
                    pass
            return deleted

    def auto_cleanup_stale_assets(self, max_age_days: int = 30) -> int:
        """Startup cleanup: remove assets older than max_age_days that are not
        referenced in any storage value."""
        with self.lock:
            # Collect all asset IDs referenced in storage values
            rows = self.conn.execute(
                "SELECT value FROM storage WHERE area = 'local'"
            ).fetchall()
        referenced_ids: set[str] = set()
        asset_pattern = re.compile(r"/assets/([0-9a-f]{32})", re.IGNORECASE)
        for row in rows:
            for m in asset_pattern.finditer(row["value"] or ""):
                referenced_ids.add(m.group(1))
        cutoff = now_ts() - max_age_days * 86400
        with self.lock:
            if referenced_ids:
                placeholders = ",".join("?" for _ in referenced_ids)
                cursor = self.conn.execute(
                    f"""DELETE FROM assets
                       WHERE id NOT IN ({placeholders})
                       AND created_at < ?""",
                    [*referenced_ids, cutoff],
                )
            else:
                cursor = self.conn.execute(
                    "DELETE FROM assets WHERE created_at < ?",
                    (cutoff,),
                )
            deleted = cursor.rowcount
            if deleted > 0:
                self.conn.commit()
                try:
                    self.conn.execute("PRAGMA incremental_vacuum")
                except Exception:
                    pass
            return deleted

    # ---- change-triggered backup & auto-restore -------------------------

    def create_storage_backup(self, user_id: str) -> bool:
        """Snapshot all storage rows for a user and save as a backup.
        Returns True if a backup was actually created (data changed or no prior backup).
        """
        all_data = self.get_storage(user_id, "local", None)
        snapshot = json.dumps(all_data, ensure_ascii=False, sort_keys=True)
        ts = now_ts()
        with self.lock:
            # Check if the latest backup is identical (skip if unchanged)
            last = self.conn.execute(
                "SELECT snapshot FROM storage_backups WHERE user_id = ? ORDER BY created_at DESC LIMIT 1",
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
                    ORDER BY created_at DESC
                    LIMIT ?
                )
                """,
                (user_id, user_id, BACKUP_MAX_PER_USER),
            )
            self.conn.commit()
        return True

    def count_storage_backups(self, user_id: str) -> int:
        """Return the number of backups for a user."""
        with self.lock:
            row = self.conn.execute(
                "SELECT COUNT(*) AS cnt FROM storage_backups WHERE user_id = ?",
                (user_id,),
            ).fetchone()
            return row["cnt"] if row else 0

    def _is_default_data(self, data: dict[str, Any] | None) -> bool:
        """Check if storage data looks like a freshly-seeded default dataset.

        Default data has:
        - Only MyLocalNewTabData key (possibly with MyLocalNewTabSettings)
        - A single category named '常用'
        - Only bookmarks whose URLs match DEFAULT_BOOKMARK_URLS
        """
        if not data or not isinstance(data, dict):
            return True  # empty = default
        tab_data = data.get("MyLocalNewTabData")
        if not tab_data or not isinstance(tab_data, dict):
            return True
        categories = tab_data.get("categories")
        if not isinstance(categories, list):
            return True
        # More than 1 category means user customised
        if len(categories) != 1:
            return False
        cat = categories[0]
        if not isinstance(cat, dict):
            return True
        # Category must be named '常用' (default seed name)
        if cat.get("name") != "常用":
            return False
        bookmarks = cat.get("bookmarks")
        if not isinstance(bookmarks, list):
            return True
        # Empty bookmarks also counts as default/lost
        if not bookmarks:
            return True
        # All bookmark URLs must be in the default set
        bm_urls = {bm.get("url") for bm in bookmarks if isinstance(bm, dict)}
        return bm_urls <= DEFAULT_BOOKMARK_URLS

    def auto_restore_if_data_lost(
        self, user_id: str, current_data: dict[str, Any]
    ) -> dict[str, Any] | None:
        """If the user has >= BACKUP_MAX_PER_USER backups and current data is
        default/empty, this is abnormal data loss. Auto-restore from the most
        recent backup and return the restored data.
        Returns None if no restore was needed."""
        if not self._is_default_data(current_data):
            return None
        backup_count = self.count_storage_backups(user_id)
        if backup_count < BACKUP_MAX_PER_USER:
            return None  # not enough history, could be a new user
        # Data looks like default but user had real data before — data loss!
        with self.lock:
            latest = self.conn.execute(
                "SELECT id, snapshot FROM storage_backups WHERE user_id = ? ORDER BY created_at DESC LIMIT 1",
                (user_id,),
            ).fetchone()
        if not latest:
            return None
        snapshot = json.loads(latest["snapshot"])
        # Verify the backup itself is not default data
        if self._is_default_data(snapshot):
            return None
        # Restore: clear current storage and write snapshot
        with self.lock:
            self.conn.execute(
                "DELETE FROM storage WHERE user_id = ? AND area = 'local'",
                (user_id,),
            )
            self.conn.commit()
        self.set_storage(user_id, "local", snapshot)
        print(
            f"Auto-restore: recovered data for user {user_id} from backup #{latest['id']}"
        )
        return snapshot

    def list_storage_backups(
        self, user_id: str, limit: int = 24
    ) -> list[dict[str, Any]]:
        """Return recent backups for a user (without full snapshot data)."""
        with self.lock:
            rows = self.conn.execute(
                "SELECT id, user_id, area, created_at FROM storage_backups "
                "WHERE user_id = ? ORDER BY created_at DESC LIMIT ?",
                (user_id, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def restore_storage_backup(self, user_id: str, backup_id: int) -> bool:
        """Restore a user's storage from a backup snapshot.
        Creates a new backup of current data before restoring.
        Returns True on success."""
        with self.lock:
            row = self.conn.execute(
                "SELECT snapshot FROM storage_backups WHERE id = ? AND user_id = ?",
                (backup_id, user_id),
            ).fetchone()
        if not row:
            return False
        snapshot = json.loads(row["snapshot"])
        # Create a safety backup of current data before restoring
        self.create_storage_backup(user_id)
        # Clear current storage and write snapshot
        with self.lock:
            self.conn.execute(
                "DELETE FROM storage WHERE user_id = ? AND area = 'local'",
                (user_id,),
            )
            self.conn.commit()
        self.set_storage(user_id, "local", snapshot)
        return True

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


def fetch_remote_binary(url: str, max_bytes: int) -> tuple[bytes, str, str]:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError("只允许 http/https 地址")

    import ssl

    ssl_ctx = ssl.create_default_context()

    req = urllib.request.Request(
        url,
        method="GET",
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; WebNav/1.0)",
            "Accept": "image/*,*/*;q=0.8",
            "Accept-Encoding": "identity",
        },
    )
    with urllib.request.urlopen(
        req, timeout=REMOTE_FETCH_TIMEOUT_SECONDS, context=ssl_ctx
    ) as resp:
        content_type = split_content_type(resp.headers.get("Content-Type"))
        chunks: list[bytes] = []
        size = 0
        while True:
            chunk = resp.read(64 * 1024)
            if not chunk:
                break
            size += len(chunk)
            if size > max_bytes:
                raise ValueError(f"远程文件超过限制（>{max_bytes} bytes）")
            chunks.append(chunk)
        body = b"".join(chunks)
        if not body:
            raise ValueError("远程文件为空")
        final_url = resp.geturl() or url
        return body, content_type, final_url


def fetch_remote_text(url: str, max_bytes: int) -> tuple[str, str, str]:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError("只允许 http/https 地址")

    import ssl

    ssl_ctx = ssl.create_default_context()

    req = urllib.request.Request(
        url,
        method="GET",
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; WebNav/1.0)",
            "Accept": (
                "text/html,application/xhtml+xml,application/xml;q=0.9,"
                "application/json;q=0.8,text/plain;q=0.7,*/*;q=0.5"
            ),
            "Accept-Encoding": "identity",
        },
    )
    with urllib.request.urlopen(
        req, timeout=REMOTE_FETCH_TIMEOUT_SECONDS, context=ssl_ctx
    ) as resp:
        content_type_header = resp.headers.get("Content-Type")
        content_type = split_content_type(content_type_header)
        chunks: list[bytes] = []
        size = 0
        while True:
            chunk = resp.read(64 * 1024)
            if not chunk:
                break
            size += len(chunk)
            if size > max_bytes:
                raise ValueError(f"远程文本超过限制（>{max_bytes} bytes）")
            chunks.append(chunk)
        body = b"".join(chunks)
        if not body:
            raise ValueError("远程文本为空")
        charset = resp.headers.get_content_charset() or "utf-8"
        try:
            text = body.decode(charset, errors="replace")
        except LookupError:
            text = body.decode("utf-8", errors="replace")
        final_url = resp.geturl() or url
        return text, content_type, final_url


class WebNavHandler(BaseHTTPRequestHandler):
    db: Database
    static_root: Path
    rate_limiter: LoginRateLimiter

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A003
        super().log_message(format, *args)

    def handle(self) -> None:
        try:
            super().handle()
        except (BrokenPipeError, ConnectionError, ConnectionResetError, OSError):
            self.close_connection = True

    def handle_one_request(self) -> None:
        try:
            super().handle_one_request()
        except (BrokenPipeError, ConnectionError, ConnectionResetError):
            self.close_connection = True

    def finish(self) -> None:
        try:
            super().finish()
        except (BrokenPipeError, ConnectionError, ConnectionResetError, OSError):
            pass

    def _add_cors_headers(self) -> None:
        origin = self.headers.get("Origin", "*")
        self.send_header("Access-Control-Allow-Origin", origin)
        self.send_header(
            "Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS"
        )
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Max-Age", "86400")

    def do_OPTIONS(self) -> None:  # noqa: N802
        try:
            self.send_response(HTTPStatus.NO_CONTENT)
            self._add_cors_headers()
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
            self._handle_import()
            return
        if parsed.path.startswith("/api/admin/"):
            self._route_admin_post(parsed)
            return
        self._send_error_json(HTTPStatus.NOT_FOUND, "接口不存在")

    def do_PUT(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path.startswith("/api/admin/"):
            self._route_admin_put(parsed)
            return
        self._send_error_json(HTTPStatus.NOT_FOUND, "接口不存在")

    def do_DELETE(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path.startswith("/api/admin/"):
            self._route_admin_delete(parsed)
            return
        self._send_error_json(HTTPStatus.NOT_FOUND, "接口不存在")

    def _read_body(self) -> bytes:
        raw_len = self.headers.get("Content-Length", "0").strip()
        try:
            content_len = int(raw_len)
        except ValueError:
            content_len = 0
        if content_len <= 0:
            return b""
        return self.rfile.read(content_len)

    def _read_json(self) -> dict[str, Any]:
        body = self._read_body()
        if not body:
            return {}
        try:
            return json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ValueError("无效的 JSON 请求体")

    def _send_json(self, status: HTTPStatus, payload: dict[str, Any]) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self._add_cors_headers()
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionError, OSError):
            pass

    def _send_error_json(self, status: HTTPStatus, message: str) -> None:
        self._send_json(status, {"ok": False, "error": message})

    def _absolute_url(self, path: str) -> str:
        proto = (self.headers.get("X-Forwarded-Proto") or "").split(",")[0].strip()
        if not proto:
            proto = "http"
        host = (
            (self.headers.get("X-Forwarded-Host") or "").split(",")[0].strip()
            or self.headers.get("Host")
            or f"127.0.0.1:{DEFAULT_PORT}"
        )
        return f"{proto}://{host}{path}"

    def _get_client_ip(self) -> str:
        forwarded = self.headers.get("X-Forwarded-For", "")
        if forwarded:
            return forwarded.split(",")[0].strip()
        return self.client_address[0] if self.client_address else ""

    def _get_session_token(self) -> str | None:
        cookie_header = self.headers.get("Cookie", "")
        if not cookie_header:
            return None
        cookies = SimpleCookie()
        try:
            cookies.load(cookie_header)
        except Exception:
            return None
        morsel = cookies.get(SESSION_COOKIE_NAME)
        return morsel.value if morsel else None

    def _get_current_user(self) -> dict[str, Any] | None:
        token = self._get_session_token()
        if not token:
            return None
        return self.db.get_session_user(token)

    def _require_auth(self) -> dict[str, Any] | None:
        user = self._get_current_user()
        if not user:
            self._send_error_json(HTTPStatus.UNAUTHORIZED, "请先登录")
            return None
        return user

    def _require_admin(self) -> dict[str, Any] | None:
        user = self._require_auth()
        if user is None:
            return None
        if user.get("role") != "admin":
            self._send_error_json(HTTPStatus.FORBIDDEN, "需要管理员权限")
            return None
        return user

    def _require_admin_token(self, parsed: urllib.parse.ParseResult) -> bool:
        qs = urllib.parse.parse_qs(parsed.query or "")
        token = (qs.get("token") or [None])[0]
        if not self.db.verify_admin_token(token):
            self._send_error_json(HTTPStatus.FORBIDDEN, "无效的管理员令牌")
            return False
        return True

    def _set_session_cookie(self, token: str) -> None:
        self.send_header(
            "Set-Cookie",
            f"{SESSION_COOKIE_NAME}={token}; Path=/; Max-Age={SESSION_COOKIE_MAX_AGE}; HttpOnly; SameSite=Lax",
        )

    def _clear_session_cookie(self) -> None:
        self.send_header(
            "Set-Cookie",
            f"{SESSION_COOKIE_NAME}=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax",
        )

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
            username = (payload.get("username") or "").strip()
            password = payload.get("password") or ""
            if not username:
                raise ValueError("用户名不能为空")
            if not password:
                raise ValueError("密码不能为空")

            # Concurrent safety: lock and re-check
            with self.db.lock:
                if (
                    self.db.conn.execute(
                        "SELECT COUNT(*) AS cnt FROM users"
                    ).fetchone()["cnt"]
                    > 0
                ):
                    self._send_error_json(
                        HTTPStatus.FORBIDDEN, "系统已初始化，无法重复设置"
                    )
                    return

                # Create admin inside the lock
                user_id = uuid4().hex
                ts = now_ts()
                pw_hash = make_password_hash(password)
                self.db.conn.execute(
                    "INSERT INTO users (id, username, original_username, password_hash, role, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, 'admin', ?, ?)",
                    (user_id, username, username, pw_hash, ts, ts),
                )
                self.db.conn.commit()

            admin_user = {
                "id": user_id,
                "username": username,
                "original_username": username,
                "role": "admin",
                "created_at": ts,
                "updated_at": ts,
            }
            admin_token = self.db.generate_admin_token()

            # Seed default data for this new admin
            self.db._finish_storage_migration(user_id)
            print("Seeding default icons...")
            self.db.seed_default_icons()
            self.db.seed_user_default_data(user_id)

            # Log
            self.db.add_admin_log(
                admin_id=user_id,
                admin_username=username,
                action="init_admin",
                target_id=user_id,
                target_username=username,
                detail=json.dumps({"method": "web_setup"}),
                ip=ip,
            )

            # Auto-login
            session_token = self.db.create_session(user_id)
            safe_user = {k: v for k, v in admin_user.items() if k != "password_hash"}
            data = json.dumps(
                {"ok": True, "token": admin_token, "user": safe_user},
                ensure_ascii=False,
            ).encode("utf-8")
            try:
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self._set_session_cookie(session_token)
                self._add_cors_headers()
                self.end_headers()
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionError, OSError):
                pass
            self.rate_limiter.clear(ip)
            print(f"\n{'=' * 50}")
            print("  WebNav 管理员账户已通过 Web 界面创建")
            print(f"  用户名: {username}")
            print(f"  管理面板令牌: {admin_token}")
            print(f"{'=' * 50}\n")
        except ValueError as error:
            self.rate_limiter.record_failure(ip)
            self._send_error_json(HTTPStatus.BAD_REQUEST, str(error))
        except Exception as error:
            self.rate_limiter.record_failure(ip)
            self._send_error_json(
                HTTPStatus.INTERNAL_SERVER_ERROR, f"初始化失败: {error}"
            )

    # ---- auth endpoints --------------------------------------------------

    def _handle_auth_login(self) -> None:
        ip = self._get_client_ip()
        if self.rate_limiter.is_blocked(ip):
            self._send_error_json(
                HTTPStatus.TOO_MANY_REQUESTS, "登录尝试过于频繁，请 10 分钟后再试"
            )
            return
        try:
            payload = self._read_json()
            username = (payload.get("username") or "").strip()
            password = payload.get("password") or ""
            if not username or not password:
                raise ValueError("用户名和密码不能为空")

            user = self.db.get_user_by_username(username)
            if not user or not check_password_hash(user["password_hash"], password):
                self.rate_limiter.record_failure(ip)
                self._send_error_json(HTTPStatus.UNAUTHORIZED, "用户名或密码错误")
                return

            self.rate_limiter.clear(ip)
            session_token = self.db.create_session(user["id"])
            safe_user = {k: v for k, v in user.items() if k != "password_hash"}
            data = json.dumps(
                {"ok": True, "user": safe_user}, ensure_ascii=False
            ).encode("utf-8")
            try:
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self._set_session_cookie(session_token)
                self._add_cors_headers()
                self.end_headers()
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionError, OSError):
                pass
        except ValueError as error:
            self._send_error_json(HTTPStatus.BAD_REQUEST, str(error))

    def _handle_auth_logout(self) -> None:
        token = self._get_session_token()
        if token:
            self.db.delete_session(token)
        data = json.dumps({"ok": True}, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self._clear_session_cookie()
            self._add_cors_headers()
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionError, OSError):
            pass

    def _handle_auth_me(self) -> None:
        user = self._get_current_user()
        if not user:
            self._send_error_json(HTTPStatus.UNAUTHORIZED, "未登录")
            return
        safe_user = {k: v for k, v in user.items() if k != "password_hash"}
        self._send_json(HTTPStatus.OK, {"ok": True, "user": safe_user})

    def _handle_auth_profile(self) -> None:
        user = self._require_auth()
        if not user:
            return
        try:
            payload = self._read_json()
            new_username = (payload.get("username") or "").strip()
            new_password = payload.get("password") or ""
            invalidate_others = payload.get("invalidateOtherSessions", False)

            if new_username and new_username != user["username"]:
                existing = self.db.get_user_by_username(new_username)
                if existing and existing["id"] != user["id"]:
                    raise ValueError("用户名已被占用")
                self.db.update_user_profile(user["id"], username=new_username)

            if new_password:
                self.db.update_user_profile(user["id"], password=new_password)
                if invalidate_others:
                    session_token = self._get_session_token()
                    if session_token:
                        self.db.delete_other_sessions(user["id"], session_token)

            updated = self.db.get_user_by_id(user["id"])
            safe = (
                {k: v for k, v in updated.items() if k != "password_hash"}
                if updated
                else user
            )
            self._send_json(HTTPStatus.OK, {"ok": True, "user": safe})
        except ValueError as error:
            self._send_error_json(HTTPStatus.BAD_REQUEST, str(error))

    # ---- export / import -------------------------------------------------

    def _handle_export(self) -> None:
        user = self._require_auth()
        if not user:
            return
        try:
            all_data = self.db.get_storage(user["id"], "local", None)
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
                zf.writestr(
                    "data.json", json.dumps(all_data, ensure_ascii=False, indent=2)
                )
                # Include referenced assets
                asset_pattern = re.compile(r"/assets/([0-9a-f]{32})", re.IGNORECASE)
                referenced_ids: set[str] = set()
                for v in all_data.values():
                    text = (
                        json.dumps(v, ensure_ascii=False)
                        if not isinstance(v, str)
                        else v
                    )
                    for m in asset_pattern.finditer(text):
                        referenced_ids.add(m.group(1))
                for aid in referenced_ids:
                    row = self.db.get_asset(aid)
                    if row:
                        zf.writestr(f"assets/{aid}.{row['ext']}", row["content"])
            export_bytes = buf.getvalue()
            try:
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "application/zip")
                self.send_header("Content-Length", str(len(export_bytes)))
                self.send_header(
                    "Content-Disposition", "attachment; filename=webnav-export.zip"
                )
                self._add_cors_headers()
                self.end_headers()
                self.wfile.write(export_bytes)
            except (BrokenPipeError, ConnectionError, OSError):
                pass
        except Exception as error:
            self._send_error_json(
                HTTPStatus.INTERNAL_SERVER_ERROR, f"导出失败: {error}"
            )

    def _handle_import(self) -> None:
        user = self._require_auth()
        if not user:
            return
        try:
            # Create backup before import overwrites data
            try:
                self.db.create_storage_backup(user["id"])
            except Exception as e:
                print(f"Pre-import backup failed for user {user['id']}: {e}")

            body = self._read_body()
            if not body:
                raise ValueError("请求体为空")

            content_type = self.headers.get("Content-Type", "")
            is_json = "application/json" in content_type

            if is_json:
                # ---- JSON format import (legacy or manually extracted data.json) ----
                raw = json.loads(body.decode("utf-8"))
                if not isinstance(raw, dict):
                    raise ValueError("JSON 数据必须是对象")
                storage_items = self._normalize_import_json(raw)
                self.db.set_storage(user["id"], "local", storage_items)
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "ok": True,
                        "stats": {"iconsImported": 0, "format": "json"},
                    },
                )
            else:
                # ---- ZIP format import (default) ----
                buf = io.BytesIO(body)
                icons_imported = 0
                with zipfile.ZipFile(buf, "r") as zf:
                    # Import assets first — preserve original asset IDs
                    for name in zf.namelist():
                        if name.startswith("assets/") and not name.endswith("/"):
                            content = zf.read(name)
                            basename = name.rsplit("/", 1)[-1]
                            asset_id_match = re.fullmatch(
                                r"([0-9a-f]{32})\.([a-z0-9]{1,8})", basename
                            )
                            if asset_id_match:
                                asset_id = asset_id_match.group(1)
                                ext = asset_id_match.group(2)
                                mime_guess, _ = mimetypes.guess_type(f"file.{ext}")
                                mime = mime_guess or "application/octet-stream"
                                if self.db.import_asset(asset_id, content, mime, ext):
                                    icons_imported += 1
                    # Import data
                    if "data.json" in zf.namelist():
                        raw = json.loads(zf.read("data.json").decode("utf-8"))
                        if isinstance(raw, dict):
                            self.db.set_storage(user["id"], "local", raw)
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "ok": True,
                        "stats": {"iconsImported": icons_imported},
                    },
                )
        except (zipfile.BadZipFile, json.JSONDecodeError) as error:
            self._send_error_json(HTTPStatus.BAD_REQUEST, f"无效的导入文件: {error}")
        except ValueError as error:
            self._send_error_json(HTTPStatus.BAD_REQUEST, str(error))
        except Exception as error:
            self._send_error_json(
                HTTPStatus.INTERNAL_SERVER_ERROR, f"导入失败: {error}"
            )

    def _normalize_import_json(self, raw: dict) -> dict:
        """Normalize imported JSON to storage-dump format.

        Accepts two shapes:
          1. New-format storage dump: { "MyLocalNewTabData": {...}, ... }
          2. Legacy direct format:    { "categories": [...], "activeCategory": "...", ... }

        Returns a dict suitable for ``set_storage``.
        """
        data_key = "MyLocalNewTabData"
        settings_key = "MyLocalNewTabSettings"

        # Already in storage-dump format
        if data_key in raw and isinstance(raw[data_key], (dict, list)):
            return raw

        # Legacy direct format — wrap into storage-dump structure
        if "categories" in raw and isinstance(raw.get("categories"), list):
            storage: dict = {data_key: raw}
            # Extract settings-level fields if present
            bg = raw.get("background")
            ui_opacity = raw.get("uiOpacity")
            if bg or ui_opacity is not None:
                settings = {}
                if bg:
                    settings["background"] = bg
                if ui_opacity is not None:
                    settings["uiOpacity"] = ui_opacity
                storage[settings_key] = settings
            return storage

        raise ValueError(
            "无法识别的 JSON 数据格式：缺少 categories 或 MyLocalNewTabData 字段"
        )

    # ---- storage endpoints (require auth) --------------------------------

    def _handle_storage_get(self) -> None:
        user = self._require_auth()
        if not user:
            return
        try:
            payload = self._read_json()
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
            items = self.db.get_storage(user["id"], area, keys)
            # Auto-restore if data looks like unexpected reset to defaults
            if area == "local" and (
                keys is None or "MyLocalNewTabData" in (keys or [])
            ):
                restored = self.db.auto_restore_if_data_lost(user["id"], items)
                if restored is not None:
                    items = restored
            self._send_json(HTTPStatus.OK, {"ok": True, "items": items})
        except ValueError as error:
            self._send_error_json(HTTPStatus.BAD_REQUEST, str(error))
        except Exception as error:
            self._send_error_json(
                HTTPStatus.INTERNAL_SERVER_ERROR, f"读取存储失败: {error}"
            )

    def _handle_storage_set(self) -> None:
        user = self._require_auth()
        if not user:
            return
        try:
            payload = self._read_json()
            area = normalize_area(payload.get("area"))
            items = payload.get("items") or {}
            if not isinstance(items, dict):
                raise ValueError("items 必须是对象")
            # Create backup before modifying bookmark data
            if area == "local" and "MyLocalNewTabData" in items:
                try:
                    self.db.create_storage_backup(user["id"])
                except Exception as e:
                    print(f"Pre-write backup failed for user {user['id']}: {e}")
            self.db.set_storage(user["id"], area, items)
            self._send_json(HTTPStatus.OK, {"ok": True})
        except ValueError as error:
            self._send_error_json(HTTPStatus.BAD_REQUEST, str(error))
        except Exception as error:
            self._send_error_json(
                HTTPStatus.INTERNAL_SERVER_ERROR, f"写入存储失败: {error}"
            )

    def _handle_storage_remove(self) -> None:
        user = self._require_auth()
        if not user:
            return
        try:
            payload = self._read_json()
            area = normalize_area(payload.get("area"))
            keys = payload.get("keys") or []
            if not isinstance(keys, list):
                raise ValueError("keys 必须是数组")
            self.db.remove_storage(user["id"], area, [str(k) for k in keys])
            self._send_json(HTTPStatus.OK, {"ok": True})
        except ValueError as error:
            self._send_error_json(HTTPStatus.BAD_REQUEST, str(error))
        except Exception as error:
            self._send_error_json(
                HTTPStatus.INTERNAL_SERVER_ERROR, f"删除存储失败: {error}"
            )

    def _handle_storage_list_backups(self) -> None:
        user = self._require_auth()
        if not user:
            return
        try:
            backups = self.db.list_storage_backups(user["id"])
            self._send_json(HTTPStatus.OK, {"ok": True, "backups": backups})
        except Exception as error:
            self._send_error_json(
                HTTPStatus.INTERNAL_SERVER_ERROR, f"获取备份列表失败: {error}"
            )

    def _handle_storage_restore(self) -> None:
        user = self._require_auth()
        if not user:
            return
        try:
            payload = self._read_json()
            backup_id = payload.get("backupId")
            if not backup_id:
                raise ValueError("backupId 不能为空")
            backup_id = int(backup_id)
            ok = self.db.restore_storage_backup(user["id"], backup_id)
            if not ok:
                self._send_error_json(HTTPStatus.NOT_FOUND, "备份记录不存在")
                return
            self._send_json(HTTPStatus.OK, {"ok": True})
        except ValueError as error:
            self._send_error_json(HTTPStatus.BAD_REQUEST, str(error))
        except Exception as error:
            self._send_error_json(
                HTTPStatus.INTERNAL_SERVER_ERROR, f"恢复备份失败: {error}"
            )

    def _handle_assets_create(self, parsed: urllib.parse.ParseResult) -> None:
        body = self._read_body()
        if not body:
            self._send_error_json(HTTPStatus.BAD_REQUEST, "请求体为空")
            return

        qs = urllib.parse.parse_qs(parsed.query or "")
        filename = (qs.get("filename") or [None])[0]
        source_url = (qs.get("source_url") or [""])[0]
        mime = split_content_type(self.headers.get("Content-Type"))
        ext = resolve_asset_ext(mime, filename=filename, source_url=source_url)
        if mime == "application/octet-stream":
            mime = mimetypes.types_map.get(f".{ext}", mime) or mime

        try:
            record = self.db.store_asset(body, mime, ext, source_url=source_url)
            asset_path = f"/assets/{record['id']}.{record['ext']}"
            asset_url = self._absolute_url(asset_path)
            self._send_json(
                HTTPStatus.OK,
                {
                    "ok": True,
                    "id": record["id"],
                    "ext": record["ext"],
                    "mime": record["mime"],
                    "path": asset_path,
                    "url": asset_url,
                },
            )
        except Exception as error:
            self._send_error_json(
                HTTPStatus.INTERNAL_SERVER_ERROR, f"保存资源失败: {error}"
            )

    def _handle_assets_fetch(self) -> None:
        try:
            payload = self._read_json()
            source_url = (payload.get("url") or "").strip()
            if not source_url:
                raise ValueError("url 不能为空")
            max_bytes = int(payload.get("maxBytes") or DEFAULT_REMOTE_ASSET_MAX_BYTES)
            if max_bytes <= 0:
                max_bytes = DEFAULT_REMOTE_ASSET_MAX_BYTES

            body, mime, final_url = fetch_remote_binary(source_url, max_bytes=max_bytes)
            ext = resolve_asset_ext(mime, filename=None, source_url=final_url)
            image_exts = {"jpg", "jpeg", "png", "webp", "avif", "gif", "svg", "ico"}
            if not mime.startswith("image/") and ext not in image_exts:
                raise ValueError("远程资源不是图片文件")
            record = self.db.store_asset(body, mime, ext, source_url=source_url)
            asset_path = f"/assets/{record['id']}.{record['ext']}"
            asset_url = self._absolute_url(asset_path)
            self._send_json(
                HTTPStatus.OK,
                {
                    "ok": True,
                    "id": record["id"],
                    "ext": record["ext"],
                    "mime": record["mime"],
                    "path": asset_path,
                    "url": asset_url,
                    "sourceUrl": source_url,
                    "finalUrl": final_url,
                },
            )
        except ValueError as error:
            self._send_error_json(HTTPStatus.BAD_REQUEST, str(error))
        except urllib.error.HTTPError as error:
            self._send_error_json(
                HTTPStatus.BAD_GATEWAY, f"远程请求失败: HTTP {error.code}"
            )
        except urllib.error.URLError as error:
            self._send_error_json(
                HTTPStatus.BAD_GATEWAY, f"远程请求失败: {error.reason}"
            )
        except Exception as error:
            self._send_error_json(
                HTTPStatus.INTERNAL_SERVER_ERROR, f"拉取远程资源失败: {error}"
            )

    def _handle_text_fetch(self) -> None:
        try:
            payload = self._read_json()
            source_url = (payload.get("url") or "").strip()
            if not source_url:
                raise ValueError("url 不能为空")
            max_bytes = int(payload.get("maxBytes") or DEFAULT_REMOTE_TEXT_MAX_BYTES)
            if max_bytes <= 0:
                max_bytes = DEFAULT_REMOTE_TEXT_MAX_BYTES

            text, content_type, final_url = fetch_remote_text(
                source_url, max_bytes=max_bytes
            )
            self._send_json(
                HTTPStatus.OK,
                {
                    "ok": True,
                    "text": text,
                    "contentType": content_type,
                    "sourceUrl": source_url,
                    "finalUrl": final_url,
                },
            )
        except ValueError as error:
            self._send_error_json(HTTPStatus.BAD_REQUEST, str(error))
        except urllib.error.HTTPError as error:
            self._send_error_json(
                HTTPStatus.BAD_GATEWAY, f"远程请求失败: HTTP {error.code}"
            )
        except urllib.error.URLError as error:
            self._send_error_json(
                HTTPStatus.BAD_GATEWAY, f"远程请求失败: {error.reason}"
            )
        except Exception as error:
            self._send_error_json(
                HTTPStatus.INTERNAL_SERVER_ERROR, f"拉取远程文本失败: {error}"
            )

    def _handle_assets_cleanup(self) -> None:
        user = self._require_auth()
        if not user:
            return
        try:
            payload = self._read_json()
            active_ids = payload.get("activeIds") or []
            if not isinstance(active_ids, list):
                raise ValueError("activeIds 必须是数组")
            active_ids = [str(i) for i in active_ids if i]
            # Reject empty activeIds to prevent accidental deletion of all assets
            if not active_ids:
                self._send_json(
                    HTTPStatus.OK,
                    {"ok": True, "deleted": 0, "skipped": "empty activeIds"},
                )
                return
            grace_days = int(payload.get("graceDays", 30))
            deleted = self.db.cleanup_unused_assets(active_ids, grace_days=grace_days)
            self._send_json(
                HTTPStatus.OK,
                {"ok": True, "deleted": deleted},
            )
        except ValueError as error:
            self._send_error_json(HTTPStatus.BAD_REQUEST, str(error))
        except Exception as error:
            self._send_error_json(
                HTTPStatus.INTERNAL_SERVER_ERROR, f"清理资产失败: {error}"
            )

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
        mime = row["mime"] or "application/octet-stream"
        try:
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "public, max-age=31536000, immutable")
            self.send_header("ETag", row["sha256"])
            self._add_cors_headers()
            self.end_headers()
            self.wfile.write(content)
        except (BrokenPipeError, ConnectionError, OSError):
            pass

    def _handle_static(
        self, request_path: str, parsed: urllib.parse.ParseResult | None = None
    ) -> None:
        path = request_path or "/"
        if path == "/":
            rel = "newtab.html"
        elif path == "/admin":
            # Verify admin token from query parameter
            if parsed:
                qs = urllib.parse.parse_qs(parsed.query or "")
                token = (qs.get("token") or [None])[0]
            else:
                token = None
            if not self.db.verify_admin_token(token):
                self._send_error_json(
                    HTTPStatus.FORBIDDEN,
                    "无效的管理员令牌，请使用正确的带 token 的链接访问管理面板",
                )
                return
            rel = "admin.html"
        else:
            rel = urllib.parse.unquote(path.lstrip("/"))
            if not rel:
                rel = "newtab.html"

        candidate = (self.static_root / rel).resolve()
        if not str(candidate).startswith(str(self.static_root.resolve())):
            self._send_error_json(HTTPStatus.FORBIDDEN, "禁止访问")
            return
        if not candidate.exists() or not candidate.is_file():
            self._send_error_json(HTTPStatus.NOT_FOUND, "文件不存在")
            return

        try:
            data = candidate.read_bytes()
        except OSError as error:
            self._send_error_json(
                HTTPStatus.INTERNAL_SERVER_ERROR, f"读取文件失败: {error}"
            )
            return

        mime, _ = mimetypes.guess_type(str(candidate))
        content_type = mime or "application/octet-stream"
        try:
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
            if candidate.suffix.lower() == ".html":
                self.send_header("Cache-Control", "no-store")
            else:
                self.send_header("Cache-Control", "public, max-age=3600")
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
            username = (payload.get("username") or "").strip()
            password = payload.get("password") or ""
            role = payload.get("role", "user")
            if not username:
                raise ValueError("用户名不能为空")
            if not password:
                raise ValueError("密码不能为空")
            if role not in ("user", "admin"):
                raise ValueError("角色必须是 user 或 admin")
            if self.db.get_user_by_username(username):
                raise ValueError("用户名已存在")

            new_user = self.db.create_user(username, password, role=role)
            self.db.seed_user_default_data(new_user["id"])
            ip = self._get_client_ip()
            self.db.add_admin_log(
                admin_id=admin["id"],
                admin_username=admin["username"],
                action="create_user",
                target_id=new_user["id"],
                target_username=username,
                detail=json.dumps({"role": role}),
                ip=ip,
            )
            self._send_json(HTTPStatus.OK, {"ok": True, "user": new_user})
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
        admin = self._require_admin()
        if not admin:
            return
        if target_id == admin["id"]:
            self._send_error_json(HTTPStatus.BAD_REQUEST, "不能修改自己的角色")
            return
        target = self.db.get_user_by_id(target_id)
        if not target:
            self._send_error_json(HTTPStatus.NOT_FOUND, "用户不存在")
            return
        try:
            payload = self._read_json()
            new_role = payload.get("role", "")
            if new_role not in ("user", "admin"):
                raise ValueError("角色必须是 user 或 admin")
            if target["role"] == "admin" and new_role == "user":
                if self.db.count_admins() <= 1:
                    raise ValueError("至少需要保留一个管理员")
            old_role = target["role"]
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
        except ValueError as error:
            self._send_error_json(HTTPStatus.BAD_REQUEST, str(error))

    def _handle_admin_reset_password(self, target_id: str) -> None:
        admin = self._require_admin()
        if not admin:
            return
        target = self.db.get_user_by_id(target_id)
        if not target:
            self._send_error_json(HTTPStatus.NOT_FOUND, "用户不存在")
            return
        if target["role"] == "admin" and target_id != admin["id"]:
            self._send_error_json(HTTPStatus.BAD_REQUEST, "不能重置其他管理员的密码")
            return
        try:
            payload = self._read_json()
            new_password = payload.get("password", "")
            if not new_password:
                raise ValueError("密码不能为空")
            self.db.update_user_profile(target_id, password=new_password)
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
        qs = urllib.parse.parse_qs(parsed.query or "")
        page = int((qs.get("page") or ["1"])[0])
        page_size = int((qs.get("pageSize") or ["30"])[0])
        logs, total = self.db.get_admin_logs(page, page_size)
        self._send_json(HTTPStatus.OK, {"ok": True, "logs": logs, "total": total})

    def _handle_admin_cleanup_logs(self) -> None:
        admin = self._require_admin()
        if not admin:
            return
        try:
            payload = self._read_json()
            before_days = int(payload.get("beforeDays", 30))
            if before_days < 1:
                raise ValueError("天数必须大于 0")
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
        self._send_json(HTTPStatus.OK, {"ok": True, "token": new_token})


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
        if not db.get_setting("admin_token"):
            token = db.generate_admin_token()
            print(f"\n{'=' * 50}")
            print("  WebNav 管理员令牌已自动生成（升级兼容）")
            print(f"  令牌: {token}")
            print(f"  管理面板: /admin?token={token}")
            print(f"{'=' * 50}\n")
        return admin_id

    # No users yet
    admin_user = os.environ.get("WEBNAV_ADMIN_USER", "").strip()
    admin_pass = os.environ.get("WEBNAV_ADMIN_PASSWORD", "").strip()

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
        print(f"  管理员令牌: {token}")
        print(f"  管理面板: /admin?token={token}")
        print(f"  请妥善保管此令牌！")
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
    db = Database(data_dir / "webnav.db")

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
        cleaned = db.auto_cleanup_stale_assets(max_age_days=30)
        if cleaned > 0:
            print(f"Startup cleanup: removed {cleaned} stale asset(s)")
    except Exception as e:
        print(f"Startup cleanup warning: {e}")

    server = ThreadingHTTPServer((args.host, args.port), WebNavHandler)
    print(f"\nWebNav server listening on http://{args.host}:{args.port}")
    print(f"SQLite DB: {data_dir / 'webnav.db'}")
    admin_token = db.get_setting("admin_token")
    if admin_token:
        print(
            f"Admin panel: http://{args.host}:{args.port}/admin?token={admin_token}\n"
        )
    else:
        print("Admin panel: 待初始化后可用\n")

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        db.close()


if __name__ == "__main__":
    main()
