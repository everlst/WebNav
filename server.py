#!/usr/bin/env python3
from __future__ import annotations

import argparse
import gzip
import hashlib
import hmac
import http.client
import io
import ipaddress
import json
import mimetypes
import os
import re
import secrets
import shutil
import socket
import sqlite3
import ssl
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from contextlib import contextmanager
from functools import lru_cache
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
REMOTE_FETCH_SLOTS = threading.Semaphore(16)
SSL_CONTEXT = ssl.create_default_context()
MAX_REDIRECTS = 5
MAX_SVG_BYTES = 2 * 1024 * 1024
MAX_JSON_BYTES = 16 * 1024 * 1024
MAX_IMPORT_BYTES = 100 * 1024 * 1024
MAX_ZIP_ENTRIES = 5000
MAX_ZIP_FILE_BYTES = 30 * 1024 * 1024
MAX_ZIP_TOTAL_BYTES = 150 * 1024 * 1024
SPOOL_THRESHOLD = 4 * 1024 * 1024

SESSION_COOKIE_NAME = "webnav_session"
SESSION_COOKIE_MAX_AGE = 365 * 86400
ADMIN_COOKIE_NAME = "webnav_admin_token"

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

ASSET_REFERENCE = re.compile(r"/assets/([0-9a-f]{32})(?:\.[a-z0-9]{1,8})?", re.I)
ICON_EXTENSIONS = {".svg", ".png", ".jpg", ".jpeg", ".webp", ".ico", ".gif"}
STATIC_EXTENSIONS = {
    "css": {".css"},
    "js": {".js"},
    "icons": ICON_EXTENSIONS,
    "default_icons": ICON_EXTENSIONS,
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


def split_content_type(content_type: str | None) -> str:
    if not content_type:
        return "application/octet-stream"
    return content_type.split(";", 1)[0].strip().lower() or "application/octet-stream"


SVG_PROLOG = re.compile(
    r"<\?.*?\?>|<!--.*?-->|<!DOCTYPE\s+svg\b(?:[^>\"'\[]|\"[^\"]*\"|'[^']*')*(?:\[[^\]]*\]\s*)?>",
    re.I | re.S,
)
SVG_BLOCKED_ELEMENTS = {
    "script", "foreignobject", "iframe", "object", "embed", "applet", "base", "meta",
}
ET.register_namespace("", "http://www.w3.org/2000/svg")
ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")


def is_svg_bytes(content: bytes) -> bool:
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        return False
    if re.search(r"<!ENTITY\b", text, re.I):
        return False
    position = 0
    while True:
        while position < len(text) and text[position].isspace():
            position += 1
        prolog = SVG_PROLOG.match(text, position)
        if not prolog:
            break
        position = prolog.end()
    body = text[position:]
    return bool(re.match(r"<svg(?:\s|/?>)", body, re.I) and re.search(r"</svg\s*>|/>", body, re.I))


def detect_image_mime(content: bytes) -> tuple[str, str] | None:
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png", "png"
    if content.startswith(b"\xff\xd8\xff"):
        return "image/jpeg", "jpg"
    if content.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif", "gif"
    if content.startswith(b"RIFF") and content[8:12] == b"WEBP":
        return "image/webp", "webp"
    if content.startswith((b"\x00\x00\x01\x00", b"\x00\x00\x02\x00")):
        return "image/x-icon", "ico"
    if content.startswith(b"BM") and len(content) >= 26:
        return "image/bmp", "bmp"
    if content[4:8] == b"ftyp":
        brands = (b"avif", b"avis", b"mif1", b"msf1")
        box_end = min(int.from_bytes(content[:4], "big") or len(content), len(content))
        if content[8:12] in brands or any(
            content[offset:offset + 4] in brands for offset in range(16, box_end - 3, 4)
        ):
            return "image/avif", "avif"
    if is_svg_bytes(content):
        return "image/svg+xml", "svg"
    return None


def sanitize_svg(content: bytes) -> bytes:
    if len(content) > MAX_SVG_BYTES:
        raise ValueError("SVG 文件超过 2 MB")
    if re.search(br"<!ENTITY\b", content, re.I):
        raise ValueError("无效的 SVG 文件")
    source = content.decode("utf-8-sig").lstrip()
    try:
        root = ET.fromstring(source)
    except ET.ParseError as error:
        if "unbound prefix" in str(error).lower() and "xmlns:xlink=" not in source.lower():
            patched = re.sub(
                r"(<svg\b)",
                r'\1 xmlns:xlink="http://www.w3.org/1999/xlink"',
                source,
                count=1,
                flags=re.I,
            )
            try:
                root = ET.fromstring(patched)
            except ET.ParseError as retry_error:
                raise ValueError("无效的 SVG 文件") from retry_error
        else:
            raise ValueError("无效的 SVG 文件") from error
    except (ET.ParseError, UnicodeDecodeError) as error:
        raise ValueError("无效的 SVG 文件") from error
    if root.tag.rsplit("}", 1)[-1].lower() != "svg":
        raise ValueError("无效的 SVG 文件")
    changed = False
    for element in root.iter():
        children = [
            child for child in element
            if child.tag.rsplit("}", 1)[-1].lower() not in SVG_BLOCKED_ELEMENTS
        ]
        if len(children) != len(element):
            element[:] = children
            changed = True
        for name, value in list(element.attrib.items()):
            if re.fullmatch(r"on[a-z]+", name.rsplit("}", 1)[-1], re.I):
                del element.attrib[name]
                changed = True
            elif re.search(r"(?:java|vb)script:|data:text/html", re.sub(r"\s+", "", value), re.I):
                element.set(name, "")
                changed = True
    return ET.tostring(root, encoding="utf-8") if changed else content


def prepare_image(content: bytes) -> tuple[bytes, str, str]:
    detected = detect_image_mime(content)
    if not detected:
        raise ValueError("资源不是有效的图片文件")
    mime, ext = detected
    if ext == "svg":
        content = sanitize_svg(content)
    return content, mime, ext


def remap_asset_reference(match: re.Match, id_remap: dict[str, tuple[str, str]]) -> str:
    mapped = id_remap.get(match.group(1).lower())
    if not mapped:
        return match.group(0)
    asset_id, ext = mapped
    return f"/assets/{asset_id}.{ext}"


def comparable_storage(data: dict) -> dict:
    tab = data.get("MyLocalNewTabData")
    if isinstance(tab, dict) and "activeCategory" in tab:
        tab = {key: value for key, value in tab.items() if key != "activeCategory"}
        return {**data, "MyLocalNewTabData": tab}
    return data


def parse_ip(address: str):
    parsed = ipaddress.ip_address(address)
    if isinstance(parsed, ipaddress.IPv6Address) and parsed.ipv4_mapped:
        return parsed.ipv4_mapped
    return parsed


DEFAULT_TRUSTED_PROXY_NETS = tuple(
    ipaddress.ip_network(network) for network in (
        "127.0.0.0/8", "::1/128", "10.0.0.0/8", "172.16.0.0/12",
        "192.168.0.0/16", "fc00::/7", "fe80::/10",
    )
)


@lru_cache(maxsize=8)
def trusted_proxy_networks(configured: str | None) -> tuple:
    if configured is None:
        return DEFAULT_TRUSTED_PROXY_NETS
    if configured.strip().lower() in ("", "none", "off", "0"):
        return ()
    networks = []
    for entry in configured.split(","):
        try:
            networks.append(ipaddress.ip_network(entry.strip(), strict=False))
        except ValueError:
            continue
    return tuple(networks)


def trusted_proxy(address: str) -> bool:
    try:
        peer = parse_ip(address)
    except ValueError:
        return False
    return any(peer in network for network in trusted_proxy_networks(os.getenv("WEBNAV_TRUSTED_PROXIES")))


def normalized_origin(value: str, *, referer: bool = False) -> str:
    try:
        if re.search(r"[\s\\\x00-\x1f\x7f]", value):
            return ""
        parsed = urllib.parse.urlsplit(value)
        if parsed.scheme not in ("http", "https", "chrome-extension") or not parsed.hostname or "@" in parsed.netloc:
            return ""
        if not referer and (parsed.path or "?" in value or "#" in value):
            return ""
        host = parsed.hostname
        if ":" in host:
            if not re.fullmatch(r"\[[0-9a-fA-F:.]+\](?::[0-9]+)?", parsed.netloc):
                return ""
            host = f"[{ipaddress.IPv6Address(host).compressed}]"
        elif not re.fullmatch(r"[a-z0-9_.-]+", host):
            return ""
        if parsed.netloc.endswith(":") or parsed.port == 0:
            return ""
        port = parsed.port
        if port == {"https": 443, "http": 80}.get(parsed.scheme):
            port = None
        return f"{parsed.scheme}://{host}" + (f":{port}" if port else "")
    except ValueError:
        return ""


@lru_cache(maxsize=128)
def static_content(path: Path, mtime_ns: int, size: int) -> tuple[bytes, bytes | None, str]:
    data = path.read_bytes()
    compressed = None
    if path.suffix.lower() in (".html", ".css", ".js", ".svg"):
        compressed = gzip.compress(data, compresslevel=6, mtime=0)
    return data, compressed, hashlib.sha256(data).hexdigest()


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
        self.default_asset_ids: set[str] = set()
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
                    expires_at INTEGER,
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
            columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(sessions)")}
            if "expires_at" not in columns:
                self.conn.execute("ALTER TABLE sessions ADD COLUMN expires_at INTEGER")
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
        if not token or not token.isascii():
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
        self, username: str, password: str, role: str = "user", *, initial: bool = False
    ) -> dict[str, Any]:
        user_id = uuid4().hex
        ts = now_ts()
        pw_hash = make_password_hash(password)
        with self.lock, self.conn:
            if initial and self.conn.execute("SELECT 1 FROM users LIMIT 1").fetchone():
                raise PermissionError("系统已初始化，无法重复设置")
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
        self, user_id: str, username: str | None = None, password: str | None = None,
        *, previous_hash: str | None = None, revoke_sessions: bool = False,
        keep_session: str = "",
    ) -> bool:
        ts = now_ts()
        pw_hash = make_password_hash(password) if password is not None else None
        with self.lock, self.conn:
            cursor = self.conn.execute(
                "UPDATE users SET username = COALESCE(?, username), "
                "password_hash = COALESCE(?, password_hash), updated_at = ? "
                "WHERE id = ? AND (? IS NULL OR password_hash = ?)",
                (username, pw_hash, ts, user_id, previous_hash, previous_hash),
            )
            if not cursor.rowcount:
                return False
            if revoke_sessions:
                self.conn.execute(
                    "DELETE FROM sessions WHERE user_id = ? AND token != ?",
                    (user_id, keep_session),
                )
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
        with self.lock, self.conn:
            self.conn.execute("DELETE FROM storage WHERE user_id = ?", (user_id,))
            self.conn.execute("DELETE FROM storage_backups WHERE user_id = ?", (user_id,))
            self.conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
            cursor = self.conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
            return cursor.rowcount > 0

    # ---- session management ----------------------------------------------

    def create_session(self, user_id: str, password_hash: str | None = None) -> str:
        token = secrets.token_urlsafe(48)
        ts = now_ts()
        with self.lock, self.conn:
            cursor = self.conn.execute(
                "INSERT INTO sessions (token, user_id, created_at, expires_at) "
                "SELECT ?, id, ?, ? FROM users WHERE id = ? AND (? IS NULL OR password_hash = ?)",
                (token, ts, ts + SESSION_COOKIE_MAX_AGE, user_id, password_hash, password_hash),
            )
            if not cursor.rowcount:
                raise ValueError("账号或密码已更改，请重新登录")
        return token

    def resolve_session(self, token: str) -> tuple[dict[str, Any] | None, bool]:
        ts = now_ts()
        with self.lock, self.conn:
            row = self.conn.execute(
                """
                SELECT u.id, u.username, u.original_username, u.role, u.created_at, u.updated_at,
                       COALESCE(s.expires_at, s.created_at + ?) AS expires_at
                FROM sessions s JOIN users u ON s.user_id = u.id
                WHERE s.token = ?
                """,
                (SESSION_COOKIE_MAX_AGE, token),
            ).fetchone()
            if not row:
                return None, False
            user = dict(row)
            remaining = user.pop("expires_at") - ts
            if remaining <= 0:
                self.conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
                return None, False
            renew = remaining < SESSION_COOKIE_MAX_AGE - 86400
            if renew:
                self.conn.execute(
                    "UPDATE sessions SET expires_at = ? WHERE token = ?",
                    (ts + SESSION_COOKIE_MAX_AGE, token),
                )
            return user, renew

    def get_session_user(self, token: str) -> dict[str, Any] | None:
        return self.resolve_session(token)[0]

    def delete_session(self, token: str) -> None:
        with self.lock:
            self.conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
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
            cursor = self.conn.execute(
                "DELETE FROM admin_logs WHERE created_at < ?", (cutoff,)
            )
            deleted = cursor.rowcount
            self.conn.commit()
        return [dict(row) for row in rows], deleted

    # ---- default data seeding --------------------------------------------

    def seed_default_icons(self) -> None:
        """Import default bookmark icons from default_icons/ directory."""
        if not DEFAULT_ICONS_DIR.is_dir():
            return
        for entry in DEFAULT_ICONS_DIR.iterdir():
            if not entry.is_file():
                continue
            try:
                content, mime, ext = prepare_image(entry.read_bytes())
                record = self.store_asset(
                    content, mime, ext, source_url=f"default_icons/{entry.name}"
                )
                self.default_asset_ids.add(record["id"])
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
                    content, mime, ext = prepare_image(icon_file.read_bytes())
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
        values = {key: json.dumps(value, ensure_ascii=False) for key, value in items.items()}
        with self.lock, self.conn:
            self._write_storage(user_id, area, values)

    def _write_storage(self, user_id: str, area: str, values: dict[str, str]) -> None:
        ts = now_ts()
        self.conn.executemany(
            """
            INSERT INTO storage(user_id, area, key, value, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(user_id, area, key) DO UPDATE SET
                value = excluded.value,
                updated_at = excluded.updated_at
            """,
            ((user_id, area, key, value, ts) for key, value in values.items()),
        )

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
        with self.lock, self.conn:
            asset_id, _ = self.import_asset(None, content, mime, ext, digest, source_url)
        return {"id": asset_id, "ext": ext, "mime": mime, "sha256": digest}

    def import_asset(
        self,
        asset_id: str | None,
        content: bytes,
        mime: str,
        ext: str,
        digest: str,
        source_url: str = "",
    ) -> tuple[str, bool]:
        """Store a validated image in the caller's transaction and return its ID and insertion status."""
        existing = self.conn.execute(
            "SELECT id, ext, mime FROM assets WHERE sha256 = ?", (digest,)
        ).fetchone()
        if existing:
            if existing["mime"] != mime or existing["ext"] != ext:
                self.conn.execute(
                    "UPDATE assets SET mime = ?, ext = ? WHERE id = ?",
                    (mime, ext, existing["id"]),
                )
            return existing["id"], False
        if not asset_id or self.conn.execute("SELECT 1 FROM assets WHERE id = ?", (asset_id,)).fetchone():
            asset_id = uuid4().hex
        self.conn.execute(
            "INSERT INTO assets(id, ext, mime, content, sha256, source_url, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (asset_id, ext, mime, content, digest, source_url, now_ts()),
        )
        return asset_id, True

    def import_archive(self, user_id: str, items: dict, images: list, spool) -> int:
        values = {key: json.dumps(value, ensure_ascii=False) for key, value in items.items()}
        id_remap: dict[str, tuple[str, str]] = {}
        inserted = 0
        spool.seek(0)
        with self.lock, self.conn:
            for old_id, mime, ext, digest, size in images:
                new_id, created = self.import_asset(old_id, spool.read(size), mime, ext, digest)
                id_remap[old_id] = (new_id, ext)
                inserted += int(created)
            if id_remap:
                values = {
                    key: ASSET_REFERENCE.sub(lambda match: remap_asset_reference(match, id_remap), value)
                    for key, value in values.items()
                }
            self._write_storage(user_id, "local", values)
        return inserted

    def get_asset_metadata(self, asset_id: str) -> sqlite3.Row | None:
        with self.lock:
            return self.conn.execute(
                "SELECT id, ext, mime, sha256 FROM assets WHERE id = ?", (asset_id,)
            ).fetchone()

    def get_asset(self, asset_id: str) -> sqlite3.Row | None:
        with self.lock:
            return self.conn.execute(
                "SELECT id, ext, mime, content, sha256 FROM assets WHERE id = ?",
                (asset_id,),
            ).fetchone()

    def cleanup_unused_assets(self, grace_days: int = 30) -> int:
        cutoff = now_ts() - max(7, grace_days) * 86400
        if cutoff <= 0:
            return 0
        with self.lock, self.conn:
            candidates = {
                row["id"] for row in self.conn.execute(
                    "SELECT id FROM assets WHERE created_at < ? AND source_url NOT GLOB 'default_icons/*'",
                    (cutoff,),
                )
            }
            candidates.difference_update(self.default_asset_ids)
            if not candidates:
                return 0
            query = "SELECT value FROM storage UNION ALL SELECT snapshot FROM storage_backups"
            if self.conn.execute("SELECT 1 FROM sqlite_master WHERE name = '_storage_old'").fetchone():
                query += " UNION ALL SELECT value FROM _storage_old"
            for row in self.conn.execute(query):
                candidates.difference_update(match.group(1).lower() for match in ASSET_REFERENCE.finditer(row[0]))
                if not candidates:
                    return 0
            cursor = self.conn.executemany(
                "DELETE FROM assets WHERE id = ?", ((asset_id,) for asset_id in candidates)
            )
            return cursor.rowcount

    def auto_cleanup_stale_assets(self, max_age_days: int = 30) -> int:
        return self.cleanup_unused_assets(max_age_days)

    # ---- change-triggered backup & auto-restore -------------------------

    def create_storage_backup(self, user_id: str) -> bool:
        """Snapshot all storage rows for a user and save as a backup.
        Returns True if a backup was actually created (data changed or no prior backup).
        """
        all_data = self.get_storage(user_id, "local", None)
        with self.lock:
            last = self.conn.execute(
                "SELECT snapshot FROM storage_backups WHERE user_id = ? ORDER BY created_at DESC, id DESC LIMIT 1",
                (user_id,),
            ).fetchone()
        if last and comparable_storage(json.loads(last["snapshot"])) == comparable_storage(all_data):
            return False
        snapshot = json.dumps(all_data, ensure_ascii=False, sort_keys=True)
        with self.lock, self.conn:
            if not self.conn.execute("SELECT 1 FROM users WHERE id = ?", (user_id,)).fetchone():
                return False
            self.conn.execute(
                "INSERT INTO storage_backups (user_id, area, snapshot, created_at) VALUES (?, 'local', ?, ?)",
                (user_id, snapshot, now_ts()),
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
                "SELECT id, snapshot FROM storage_backups WHERE user_id = ? ORDER BY created_at DESC, id DESC LIMIT 1",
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
                "WHERE user_id = ? ORDER BY created_at DESC, id DESC LIMIT ?",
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


def read_limited(stream, max_bytes: int) -> bytes:
    buffer = io.BytesIO()
    while True:
        chunk = stream.read(min(64 * 1024, max_bytes + 1 - buffer.tell()))
        if not chunk:
            return buffer.getvalue()
        buffer.write(chunk)
        if buffer.tell() > max_bytes:
            raise ValueError(f"文件超过大小限制（>{max_bytes} bytes）")


class ArchiveBuffer(tempfile.SpooledTemporaryFile):
    def seekable(self) -> bool:
        return True


def read_archive(archive: zipfile.ZipFile, spool) -> tuple[dict, list]:
    entries = archive.infolist()
    if len(entries) > MAX_ZIP_ENTRIES:
        raise ValueError("ZIP 文件条目过多")
    if any(entry.file_size > MAX_ZIP_FILE_BYTES for entry in entries):
        raise ValueError("ZIP 单个文件超过 30 MB")
    if sum(entry.file_size for entry in entries) > MAX_ZIP_TOTAL_BYTES:
        raise ValueError("ZIP 解压总大小超过 150 MB")
    items = None
    images = []
    seen = set()
    remaining = MAX_ZIP_TOTAL_BYTES
    for entry in entries:
        match = re.fullmatch(r"assets/([0-9a-f]{32})(?:\.[a-z0-9]{1,8})?", entry.filename, re.I)
        if entry.filename != "data.json" and not match:
            continue
        with archive.open(entry) as stream:
            content = read_limited(stream, min(MAX_ZIP_FILE_BYTES, remaining))
        remaining -= len(content)
        if entry.filename == "data.json":
            if items is not None:
                raise ValueError("ZIP 包含多个 data.json")
            items = json.loads(content.decode("utf-8-sig"))
            if not isinstance(items, dict):
                raise ValueError("JSON 数据必须是对象")
        else:
            asset_id = match.group(1).lower()
            if asset_id in seen:
                raise ValueError("ZIP 包含重复的资源 ID")
            seen.add(asset_id)
            content, mime, ext = prepare_image(content)
            images.append((asset_id, mime, ext, hashlib.sha256(content).hexdigest(), len(content)))
            spool.write(content)
    if items is None:
        raise ValueError("ZIP 缺少 data.json")
    return items, images


CGNAT_NETWORK = ipaddress.ip_network("100.64.0.0/10")
FAKE_IP_NETWORK = ipaddress.ip_network("198.18.0.0/15")
PRIVATE_HOST_SUFFIXES = (
    ".localhost",
    ".local",
    ".internal",
    ".lan",
    ".home.arpa",
    ".localdomain",
)


def _validate_target_ip(ip_obj, allow_private: bool, allow_fake_ip: bool = False) -> None:
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped:
        ip_obj = ip_obj.ipv4_mapped
    if allow_fake_ip and isinstance(ip_obj, ipaddress.IPv4Address) and ip_obj in FAKE_IP_NETWORK:
        return
    if (ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_unspecified
            or ip_obj.is_multicast or ip_obj.is_reserved or ip_obj in CGNAT_NETWORK
            or (not allow_private and ip_obj.is_private)):
        raise ValueError("不允许访问该网络地址")


def resolve_fetch_target(url: str) -> tuple[urllib.parse.SplitResult, list, str | None]:
    if re.search(r"[\x00-\x1f\x7f\\]", url):
        raise ValueError("无效的远程地址")
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError("只允许 http/https 地址")
    if not parsed.hostname or "@" in parsed.netloc or parsed.netloc.endswith(":") or parsed.port == 0:
        raise ValueError("远程主机或端口无效")
    host = parsed.hostname.encode("idna").decode("ascii").lower().rstrip(".")
    if not re.fullmatch(r"[a-z0-9_.:-]+", host):
        raise ValueError("无效的远程主机")
    if host in ("localhost", "metadata.google.internal", "metadata.goog") or host.endswith(".localhost"):
        raise ValueError("不允许访问该主机")
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    authority = f"[{host}]" if ":" in host else host
    if parsed.port:
        authority += f":{port}"
    parsed = parsed._replace(
        netloc=authority,
        path=urllib.parse.quote(parsed.path or "/", safe="/:@!$&'()*+,;=%"),
        query=urllib.parse.quote(parsed.query, safe="/?:@!$&'()*+,;=%"),
        fragment="",
    )
    proxies = urllib.request.getproxies()
    proxy = proxies.get(parsed.scheme) or proxies.get("all")
    if proxy and urllib.request.proxy_bypass(authority):
        proxy = None
    allow_private = os.getenv("WEBNAV_ALLOW_PRIVATE_FETCH") == "1"
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        _validate_target_ip(literal, allow_private)
    try:
        addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror:
        if not proxy:
            raise
        addresses = []
    allow_fake_ip = (
        literal is None
        and "." in host
        and not any(host.endswith(suffix) for suffix in PRIVATE_HOST_SUFFIXES)
    )
    for address in addresses:
        _validate_target_ip(ipaddress.ip_address(address[4][0]), allow_private, allow_fake_ip=allow_fake_ip)
    return parsed, addresses, proxy


class PinnedHTTPConnection(http.client.HTTPConnection):
    def __init__(self, host: str, port: int | None, addresses: list):
        super().__init__(host, port, timeout=REMOTE_FETCH_TIMEOUT_SECONDS)
        self.addresses = addresses

    def connect(self) -> None:
        last_error = OSError("无法解析远程主机")
        for family, kind, protocol, _, endpoint in self.addresses:
            connection = socket.socket(family, kind, protocol)
            try:
                connection.settimeout(self.timeout)
                connection.connect(endpoint)
            except OSError as error:
                connection.close()
                last_error = error
                continue
            self.sock = connection
            return
        raise last_error


class PinnedHTTPSConnection(PinnedHTTPConnection):
    default_port = 443

    def connect(self) -> None:
        super().connect()
        self.sock = SSL_CONTEXT.wrap_socket(self.sock, server_hostname=self.host)


class ManualRedirectHandler(urllib.request.HTTPErrorProcessor):
    def http_response(self, request, response):
        return response

    https_response = http_response


@contextmanager
def open_remote(parsed: urllib.parse.SplitResult, addresses: list, proxy: str | None, headers: dict):
    if proxy:
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({parsed.scheme: proxy}),
            urllib.request.HTTPSHandler(context=SSL_CONTEXT),
            ManualRedirectHandler(),
        )
        request = urllib.request.Request(parsed.geturl(), headers=headers)
        with opener.open(request, timeout=REMOTE_FETCH_TIMEOUT_SECONDS) as response:
            yield response
        return
    connection_type = PinnedHTTPSConnection if parsed.scheme == "https" else PinnedHTTPConnection
    connection = connection_type(parsed.hostname, parsed.port, addresses)
    try:
        target = parsed.path + (f"?{parsed.query}" if parsed.query else "")
        connection.request("GET", target, headers=headers)
        with connection.getresponse() as response:
            yield response
    finally:
        connection.close()


def fetch_remote(url: str, max_bytes: int, *, text: bool) -> tuple[bytes, str, str, str]:
    limit = DEFAULT_REMOTE_TEXT_MAX_BYTES if text else DEFAULT_REMOTE_ASSET_MAX_BYTES
    max_bytes = min(max_bytes, limit) if max_bytes > 0 else limit
    headers = {
        "User-Agent": "Mozilla/5.0 (compatible; WebNav/1.0)",
        "Accept": (
            "text/html,application/xhtml+xml,application/xml;q=0.9,"
            "application/json;q=0.8,text/plain;q=0.7,*/*;q=0.5"
            if text else "image/*,*/*;q=0.8"
        ),
        "Accept-Encoding": "gzip" if text else "identity",
        "Connection": "close",
    }
    with REMOTE_FETCH_SLOTS:
        for hop in range(MAX_REDIRECTS + 1):
            parsed, addresses, proxy = resolve_fetch_target(url)
            with open_remote(parsed, addresses, proxy, headers) as response:
                if response.status in (301, 302, 303, 307, 308):
                    location = response.headers.get("Location")
                    if not location or hop == MAX_REDIRECTS:
                        raise ValueError("远程重定向无效或次数过多")
                    url = urllib.parse.urljoin(parsed.geturl(), location)
                    continue
                if not 200 <= response.status < 300:
                    raise urllib.error.HTTPError(url, response.status, response.reason, response.headers, None)
                body = read_limited(response, max_bytes)
                if response.headers.get("Content-Encoding", "").lower() == "gzip":
                    with gzip.GzipFile(fileobj=io.BytesIO(body)) as decompressed:
                        body = read_limited(decompressed, max_bytes)
                if not body:
                    raise ValueError("远程文件为空")
                content_type = split_content_type(response.headers.get("Content-Type"))
                charset = response.headers.get_content_charset() or "utf-8"
                return body, content_type, parsed.geturl(), charset


def fetch_remote_binary(url: str, max_bytes: int) -> tuple[bytes, str, str]:
    body, content_type, final_url, _ = fetch_remote(url, max_bytes, text=False)
    return body, content_type, final_url


def fetch_remote_text(url: str, max_bytes: int) -> tuple[str, str, str]:
    body, content_type, final_url, charset = fetch_remote(url, max_bytes, text=True)
    try:
        text = body.decode(charset, errors="replace")
    except LookupError:
        text = body.decode("utf-8", errors="replace")
    return text, content_type, final_url


class WebNavServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, *args, **kwargs):
        self.slots = threading.BoundedSemaphore(128)
        super().__init__(*args, **kwargs)

    def process_request(self, request, client_address):
        if not self.slots.acquire(timeout=1):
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
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True
    db: Database
    static_root: Path
    rate_limiter: LoginRateLimiter

    def setup(self) -> None:
        super().setup()
        self.connection.settimeout(30)

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A003
        line = re.sub(r"(?i)token=[^&\s]*", "token=***", format % args)
        if re.search(r"(?i)token=", urllib.parse.unquote(line)) and "%" in line:
            line = re.sub(r"\?[^\s]*", "?token=***", line)
        super().log_message("%s", line)

    def handle(self) -> None:
        try:
            super().handle()
        except (BrokenPipeError, ConnectionError, ConnectionResetError, OSError):
            self.close_connection = True

    def handle_one_request(self) -> None:
        self._body_remaining = 0
        self._body_chunked = False
        self._session_cookie: str | None = None
        self._admin_cookie: str | None = None
        self.path = ""
        self.headers = self.MessageClass()
        try:
            super().handle_one_request()
        except (BrokenPipeError, ConnectionError, ConnectionResetError):
            self.close_connection = True
        except (ValueError, TypeError, OverflowError):
            self.close_connection = True
            self._send_error_json(HTTPStatus.BAD_REQUEST, "请求参数无效")

    def handle_expect_100(self) -> bool:
        return True

    def parse_request(self) -> bool:
        if not super().parse_request():
            return False
        lengths = self.headers.get_all("Content-Length", [])
        transfer_encodings = [
            value.strip().lower() for value in self.headers.get_all("Transfer-Encoding", []) if value.strip()
        ]
        if transfer_encodings:
            if lengths or transfer_encodings != ["chunked"]:
                self.close_connection = True
                self._send_error_json(HTTPStatus.BAD_REQUEST, "无效的请求体长度")
                return False
            self._body_chunked = True
            self._body_remaining = 0
        else:
            raw_len = lengths[0].strip() if lengths else "0"
            if len(lengths) > 1 or not re.fullmatch(r"[0-9]+", raw_len):
                self.close_connection = True
                self._send_error_json(HTTPStatus.BAD_REQUEST, "无效的请求体长度")
                return False
            path = urllib.parse.urlparse(self.path).path
            limit = {
                "/api/assets": DEFAULT_REMOTE_ASSET_MAX_BYTES,
                "/api/import": MAX_IMPORT_BYTES,
            }.get(path, MAX_JSON_BYTES)
            if len(raw_len) > 16 or int(raw_len) > limit:
                self._body_too_large()
                return False
            self._body_remaining = int(raw_len)
        if self.command in ("POST", "PUT", "DELETE") and not self._check_origin():
            self.close_connection = True
            self._send_error_json(HTTPStatus.FORBIDDEN, "不允许来自该来源的请求")
            return False
        if self.headers.get("Expect", "").lower() == "100-continue" and self.request_version >= "HTTP/1.1":
            self.send_response_only(HTTPStatus.CONTINUE)
            super().end_headers()
        return True

    def _body_too_large(self) -> None:
        self.close_connection = True
        self._send_error_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "请求体过大")

    def finish(self) -> None:
        try:
            super().finish()
        except (BrokenPipeError, ConnectionError, ConnectionResetError, OSError):
            pass

    def end_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        if self.path.startswith("/assets/"):
            self.send_header(
                "Content-Security-Policy",
                "default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'; sandbox",
            )
        if self._session_cookie is not None:
            age = SESSION_COOKIE_MAX_AGE if self._session_cookie else 0
            self._set_cookie(SESSION_COOKIE_NAME, self._session_cookie, age)
        if self._admin_cookie is not None:
            self._set_cookie(ADMIN_COOKIE_NAME, self._admin_cookie)
        self._add_cors_headers()
        if self._body_remaining or self._body_chunked or self.close_connection:
            self.send_header("Connection", "close")
        super().end_headers()

    def _forwarded(self, name: str) -> str:
        if not trusted_proxy(self.client_address[0]):
            return ""
        return self.headers.get(name, "").split(",")[0].strip()

    def _is_secure(self) -> bool:
        return (
            os.getenv("WEBNAV_SECURE_COOKIES") == "1"
            or isinstance(self.connection, ssl.SSLSocket)
            or self._forwarded("X-Forwarded-Proto").lower() == "https"
        )

    def _expected_origins(self) -> set[str]:
        schemes = ("https",) if self._is_secure() else ("http", "https")
        hosts = {self.headers.get("Host", "").strip(), self._forwarded("X-Forwarded-Host")}
        port = self._forwarded("X-Forwarded-Port")
        if re.fullmatch(r"[0-9]{1,5}", port):
            for host in list(hosts):
                if normalized_origin(f"http://{host}"):
                    base = host.split("]")[0] + "]" if host.startswith("[") else host.split(":")[0]
                    hosts.add(f"{base}:{port}")
        origins = {normalized_origin(f"{scheme}://{host}") for host in hosts for scheme in schemes}
        for allowed in os.getenv("WEBNAV_ALLOWED_ORIGINS", "").split(","):
            origins.add(normalized_origin(allowed.strip().rstrip("/")))
        origins.discard("")
        return origins

    def _check_origin(self) -> bool:
        referer = "Origin" not in self.headers
        values = self.headers.get_all("Referer" if referer else "Origin", [])
        if not values:
            return True
        if len(values) != 1:
            return False
        origin = normalized_origin(values[0], referer=referer)
        return origin.startswith("chrome-extension://") or origin in self._expected_origins()

    def _add_cors_headers(self) -> None:
        origin = self.headers.get("Origin")
        if not origin or not self._check_origin():
            return
        self.send_header("Access-Control-Allow-Origin", origin)
        self.send_header("Vary", "Origin")
        self.send_header(
            "Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS"
        )
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Admin-Token")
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

    def _read_body(self, max_bytes: int = MAX_JSON_BYTES, *, destination=None) -> bytes:
        stream = destination if destination is not None else io.BytesIO()
        if self._body_chunked:
            total = 0
            while True:
                size_line = self.rfile.readline(1024)
                if not size_line or not size_line.endswith(b"\n"):
                    self.close_connection = True
                    raise ValueError("无效的分块请求体")
                size_token = size_line.split(b";", 1)[0].strip()
                if not re.fullmatch(rb"[0-9a-fA-F]{1,16}", size_token):
                    self.close_connection = True
                    raise ValueError("无效的分块请求体")
                chunk_size = int(size_token, 16)
                if chunk_size == 0:
                    while True:
                        trailer = self.rfile.readline(8192)
                        if not trailer or trailer in (b"\r\n", b"\n"):
                            break
                    self._body_chunked = False
                    break
                total += chunk_size
                if total > max_bytes:
                    self._body_too_large()
                    raise ConnectionAbortedError
                remaining_chunk = chunk_size
                while remaining_chunk:
                    part = self.rfile.read(min(64 * 1024, remaining_chunk))
                    if not part:
                        self.close_connection = True
                        raise ValueError("请求体不完整")
                    stream.write(part)
                    remaining_chunk -= len(part)
                ending = self.rfile.readline(4)
                if ending not in (b"\r\n", b"\n"):
                    self.close_connection = True
                    raise ValueError("无效的分块请求体")
            return b"" if destination is not None else stream.getvalue()
        if self._body_remaining > max_bytes:
            self._body_too_large()
            raise ConnectionAbortedError
        while self._body_remaining:
            chunk = self.rfile.read(min(64 * 1024, self._body_remaining))
            if not chunk:
                raise ValueError("请求体不完整")
            stream.write(chunk)
            self._body_remaining -= len(chunk)
        return b"" if destination is not None else stream.getvalue()

    def _read_json(self) -> dict[str, Any]:
        body = self._read_body()
        if not body:
            return {}
        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ValueError("无效的 JSON 请求体")
        if not isinstance(payload, dict):
            raise ValueError("JSON 数据必须是对象")
        return payload

    def _accepts_gzip(self) -> bool:
        for encoding in self.headers.get("Accept-Encoding", "").lower().split(","):
            name, _, params = encoding.strip().partition(";")
            if name.strip() == "gzip" and not re.search(r"\bq\s*=\s*0(?:\.0*)?\s*$", params):
                return True
        return False

    def _etag_matches(self, etag: str) -> bool:
        return any(
            value.strip().removeprefix("W/") in ("*", etag, etag.strip('"'))
            for value in self.headers.get("If-None-Match", "").split(",")
        )

    def _send_json(self, status: HTTPStatus, payload: dict[str, Any]) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            if len(data) > 1024:
                self.send_header("Vary", "Accept-Encoding")
                if self._accepts_gzip():
                    data = gzip.compress(data, compresslevel=4)
                    self.send_header("Content-Encoding", "gzip")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionError, OSError):
            self.close_connection = True

    def _send_error_json(self, status: HTTPStatus, message: str) -> None:
        self._send_json(status, {"ok": False, "error": message})

    def _absolute_url(self, path: str) -> str:
        proto = "https" if self._is_secure() else "http"
        host = self._forwarded("X-Forwarded-Host") or self.headers.get("Host", "")
        port = self._forwarded("X-Forwarded-Port")
        if re.fullmatch(r"[0-9]{1,5}", port) and (":" not in host or host.endswith("]")):
            host += ":" + port
        return normalized_origin(f"{proto}://{host}") + path

    def _get_client_ip(self) -> str:
        peer = self.client_address[0]
        forwarded = ",".join(self.headers.get_all("X-Forwarded-For", []))
        for address in reversed(forwarded.split(",")):
            if not trusted_proxy(peer) or "%" in address:
                break
            try:
                peer = str(parse_ip(address.strip()))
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

    def _get_current_user(self) -> dict[str, Any] | None:
        token = self._cookie(SESSION_COOKIE_NAME)
        if not token:
            return None
        user, renew = self.db.resolve_session(token)
        if renew:
            self._session_cookie = token
        return user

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
        token = self.headers.get("X-Admin-Token") or self._cookie(ADMIN_COOKIE_NAME) or qs.get("token", [None])[0]
        if not self.db.verify_admin_token(token):
            self._send_error_json(HTTPStatus.FORBIDDEN, "无效的管理员令牌")
            return False
        return True

    def _set_cookie(self, name: str, token: str, max_age: int | None = None) -> None:
        cookie = f"{name}={token}; Path=/; HttpOnly; SameSite=Lax"
        if max_age is not None:
            cookie += f"; Max-Age={max_age}"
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
            username = (payload.get("username") or "").strip()
            password = payload.get("password") or ""
            if not username:
                raise ValueError("用户名不能为空")
            if not password:
                raise ValueError("密码不能为空")

            if self.db.count_users():
                self._send_error_json(HTTPStatus.FORBIDDEN, "系统已初始化，无法重复设置")
                return
            admin_user = self.db.create_user(username, password, role="admin", initial=True)
            user_id = admin_user["id"]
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
            self._session_cookie = self.db.create_session(user_id)
            self._send_json(HTTPStatus.OK, {"ok": True, "token": admin_token, "user": admin_user})
            self.rate_limiter.clear(ip)
            print(f"\n{'=' * 50}")
            print("  WebNav 管理员账户已通过 Web 界面创建")
            print(f"  用户名: {username}")
            print(f"  管理面板令牌: {admin_token}")
            print(f"{'=' * 50}\n")
        except PermissionError as error:
            self._send_error_json(HTTPStatus.FORBIDDEN, str(error))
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
            self._session_cookie = self.db.create_session(user["id"], user.pop("password_hash"))
            self._send_json(HTTPStatus.OK, {"ok": True, "user": user})
        except ValueError as error:
            self._send_error_json(HTTPStatus.BAD_REQUEST, str(error))

    def _handle_auth_logout(self) -> None:
        self._read_body()
        token = self._cookie(SESSION_COOKIE_NAME)
        if token:
            self.db.delete_session(token)
        self._session_cookie = ""
        self._send_json(HTTPStatus.OK, {"ok": True})

    def _handle_auth_me(self) -> None:
        user = self._get_current_user()
        if not user:
            self._send_json(HTTPStatus.UNAUTHORIZED, {
                "ok": False, "error": "未登录", "needsSetup": self.db.count_users() == 0,
            })
            return
        self._send_json(HTTPStatus.OK, {"ok": True, "user": user, "needsSetup": False})

    def _handle_auth_profile(self) -> None:
        user = self._require_auth()
        if not user:
            return
        try:
            payload = self._read_json()
            new_username = (payload.get("username") or "").strip()
            new_password = payload.get("password") or ""
            invalidate_others = payload.get("invalidateOtherSessions", False)

            previous_hash = None
            if new_password:
                current_password = payload.get("currentPassword")
                current = self.db.get_user_by_id(user["id"])
                if not current or not isinstance(current_password, str) or not current_password:
                    raise ValueError("请输入当前密码")
                previous_hash = current["password_hash"]
                if not check_password_hash(previous_hash, current_password):
                    raise ValueError("当前密码错误")

            if new_username and new_username != user["username"]:
                existing = self.db.get_user_by_username(new_username)
                if existing and existing["id"] != user["id"]:
                    raise ValueError("用户名已被占用")
            else:
                new_username = None

            if new_username or new_password:
                updated_ok = self.db.update_user_profile(
                    user["id"], username=new_username, password=new_password or None,
                    previous_hash=previous_hash, revoke_sessions=bool(new_password and invalidate_others),
                    keep_session=self._cookie(SESSION_COOKIE_NAME) or "",
                )
                if not updated_ok:
                    raise ValueError("账号或密码已更改，请重新登录")

            updated = self.db.get_user_by_id(user["id"])
            safe = (
                {k: v for k, v in updated.items() if k != "password_hash"}
                if updated
                else user
            )
            self._send_json(HTTPStatus.OK, {"ok": True, "user": safe})
        except sqlite3.IntegrityError:
            self._send_error_json(HTTPStatus.BAD_REQUEST, "用户名已被占用")
        except ValueError as error:
            self._send_error_json(HTTPStatus.BAD_REQUEST, str(error))

    # ---- export / import -------------------------------------------------

    def _handle_export(self) -> None:
        user = self._require_auth()
        if not user:
            return
        self._read_body()
        with tempfile.SpooledTemporaryFile(max_size=SPOOL_THRESHOLD) as buf:
            try:
                all_data = self.db.get_storage(user["id"], "local", None)
                serialized = json.dumps(all_data, ensure_ascii=False, indent=2)
                with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
                    archive.writestr("data.json", serialized)
                    for asset_id in {match.group(1).lower() for match in ASSET_REFERENCE.finditer(serialized)}:
                        row = self.db.get_asset(asset_id)
                        if row:
                            ext = row["ext"]
                            stored = ext.lower() in ("png", "jpg", "jpeg", "webp", "avif", "gif")
                            archive.writestr(
                                f"assets/{asset_id}.{ext}", row["content"],
                                compress_type=zipfile.ZIP_STORED if stored else zipfile.ZIP_DEFLATED,
                            )
            except Exception as error:
                self._send_error_json(HTTPStatus.INTERNAL_SERVER_ERROR, f"导出失败: {error}")
                return
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Length", str(buf.tell()))
            self.send_header(
                "Content-Disposition", "attachment; filename=webnav-export.zip"
            )
            self.end_headers()
            buf.seek(0)
            shutil.copyfileobj(buf, self.wfile)

    def _handle_import(self) -> None:
        user = self._require_auth()
        if not user:
            return
        try:
            if not self._body_remaining and not self._body_chunked:
                raise ValueError("请求体为空")
            with ArchiveBuffer(max_size=SPOOL_THRESHOLD) as buf:
                self._read_body(MAX_IMPORT_BYTES, destination=buf)
                if buf.tell() == 0:
                    raise ValueError("请求体为空")
                buf.seek(0)
                if split_content_type(self.headers.get("Content-Type")) == "application/json":
                    raw = json.load(buf)
                    if not isinstance(raw, dict):
                        raise ValueError("JSON 数据必须是对象")
                    storage_items = self._normalize_import_json(raw)
                    self.db.create_storage_backup(user["id"])
                    self.db.set_storage(user["id"], "local", storage_items)
                    stats = {"iconsImported": 0, "format": "json"}
                else:
                    with tempfile.SpooledTemporaryFile(max_size=SPOOL_THRESHOLD) as spool:
                        with zipfile.ZipFile(buf) as archive:
                            items, images = read_archive(archive, spool)
                        self.db.create_storage_backup(user["id"])
                        count = self.db.import_archive(user["id"], items, images, spool)
                        stats = {"iconsImported": count}
            self._send_json(HTTPStatus.OK, {"ok": True, "stats": stats})
        except (zipfile.BadZipFile, json.JSONDecodeError, RuntimeError, EOFError) as error:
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
        if not self._require_auth():
            return
        body = self._read_body(DEFAULT_REMOTE_ASSET_MAX_BYTES)
        if not body:
            self._send_error_json(HTTPStatus.BAD_REQUEST, "请求体为空")
            return

        qs = urllib.parse.parse_qs(parsed.query or "")
        source_url = (qs.get("source_url") or [""])[0]
        try:
            self._save_image(body, source_url)
        except ValueError as error:
            self._send_error_json(HTTPStatus.BAD_REQUEST, str(error))
        except Exception as error:
            self._send_error_json(
                HTTPStatus.INTERNAL_SERVER_ERROR, f"保存资源失败: {error}"
            )

    def _save_image(self, content: bytes, source_url: str, final_url: str | None = None) -> None:
        content, mime, ext = prepare_image(content)
        record = self.db.store_asset(content, mime, ext, source_url=source_url)
        path = f"/assets/{record['id']}.{ext}"
        payload = {
            "ok": True, "id": record["id"], "ext": ext, "mime": mime,
            "path": path, "url": self._absolute_url(path),
        }
        if final_url is not None:
            payload.update(sourceUrl=source_url, finalUrl=final_url)
        self._send_json(HTTPStatus.OK, payload)

    def _handle_assets_fetch(self) -> None:
        if not self._require_auth():
            return
        try:
            payload = self._read_json()
            source_url = (payload.get("url") or "").strip()
            if not source_url:
                raise ValueError("url 不能为空")
            max_bytes = int(payload.get("maxBytes") or DEFAULT_REMOTE_ASSET_MAX_BYTES)
            if max_bytes <= 0:
                max_bytes = DEFAULT_REMOTE_ASSET_MAX_BYTES

            body, _, final_url = fetch_remote_binary(source_url, max_bytes=max_bytes)
            self._save_image(body, source_url, final_url)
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
        except (OSError, http.client.HTTPException, EOFError) as error:
            self._send_error_json(HTTPStatus.BAD_GATEWAY, f"远程请求失败: {error}")
        except Exception as error:
            self._send_error_json(
                HTTPStatus.INTERNAL_SERVER_ERROR, f"拉取远程资源失败: {error}"
            )

    def _handle_text_fetch(self) -> None:
        if not self._require_auth():
            return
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
        except (OSError, http.client.HTTPException, EOFError) as error:
            self._send_error_json(HTTPStatus.BAD_GATEWAY, f"远程请求失败: {error}")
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
            grace_days = int(payload.get("graceDays", 30))
            deleted = self.db.cleanup_unused_assets(grace_days=grace_days)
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

    def _send_not_modified(self, etag: str, cache_control: str, vary_encoding: bool) -> None:
        self.send_response(HTTPStatus.NOT_MODIFIED)
        self.send_header("ETag", etag)
        self.send_header("Cache-Control", cache_control)
        if vary_encoding:
            self.send_header("Vary", "Accept-Encoding")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _handle_get_asset(self, path: str) -> None:
        match = ASSET_REFERENCE.fullmatch(path)
        if not match:
            self._send_error_json(HTTPStatus.NOT_FOUND, "资源不存在")
            return
        asset_id = match.group(1).lower()
        metadata = self.db.get_asset_metadata(asset_id)
        if not metadata:
            self._send_error_json(HTTPStatus.NOT_FOUND, "资源不存在")
            return
        cache_control = "public, max-age=31536000, immutable"
        etag = f'"{metadata["sha256"]}"'
        if self._etag_matches(etag):
            self._send_not_modified(etag, cache_control, True)
            return
        row = self.db.get_asset(asset_id)
        if not row:
            self._send_error_json(HTTPStatus.NOT_FOUND, "资源不存在")
            return

        content: bytes = row["content"]
        detected = detect_image_mime(content)
        self.send_response(HTTPStatus.OK)
        if detected:
            mime, ext = detected
            if ext == "svg":
                mime += "; charset=utf-8"
                self.send_header("Vary", "Accept-Encoding")
                if len(content) > 512 and self._accepts_gzip():
                    content = gzip.compress(content, compresslevel=4, mtime=0)
                    self.send_header("Content-Encoding", "gzip")
                    etag = "W/" + etag
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", cache_control)
        else:
            mime = "application/octet-stream"
            self.send_header("Content-Disposition", "attachment")
            self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def _handle_static(
        self, request_path: str, parsed: urllib.parse.ParseResult | None = None
    ) -> None:
        path = urllib.parse.unquote(request_path)
        root = self.static_root.resolve()
        allowed_dir = root
        if path in ("/", "/newtab.html"):
            filename = "newtab.html"
        elif path == "/admin.html":
            self._send_error_json(HTTPStatus.FORBIDDEN, "禁止访问")
            return
        elif path == "/admin":
            qs = urllib.parse.parse_qs(parsed.query if parsed else "", keep_blank_values=True)
            token = qs["token"][0] if "token" in qs else self._cookie(ADMIN_COOKIE_NAME)
            if not self.db.verify_admin_token(token):
                self._send_error_json(
                    HTTPStatus.FORBIDDEN,
                    "无效的管理员令牌，请使用正确的带 token 的链接访问管理面板",
                )
                return
            if "token" in qs:
                self._admin_cookie = token
                self.send_response(HTTPStatus.FOUND)
                self.send_header("Location", "/admin")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            filename = "admin.html"
        else:
            match = re.fullmatch(r"/([^/]+)/([^./\\\x00][^/\\\x00]*)", path)
            if not match or Path(match.group(2)).suffix.lower() not in STATIC_EXTENSIONS.get(match.group(1), ()):
                self._send_error_json(HTTPStatus.NOT_FOUND, "文件不存在")
                return
            directory, filename = match.groups()
            allowed_dir = root / directory
        try:
            requested = allowed_dir / filename
            if allowed_dir.is_symlink() or requested.is_symlink():
                self._send_error_json(HTTPStatus.FORBIDDEN, "禁止访问")
                return
            candidate = requested.resolve(strict=True)
            if not candidate.is_relative_to(allowed_dir) or not candidate.is_file():
                self._send_error_json(HTTPStatus.FORBIDDEN, "禁止访问")
                return
            stat = candidate.stat()
            data, compressed, digest = static_content(candidate, stat.st_mtime_ns, stat.st_size)
        except (OSError, RuntimeError):
            self._send_error_json(HTTPStatus.NOT_FOUND, "文件不存在")
            return

        suffix = candidate.suffix.lower()
        if suffix == ".html":
            cache_control = "no-store"
        elif suffix in (".js", ".css"):
            cache_control = "no-cache"
        else:
            cache_control = "public, max-age=3600"
        encoded = compressed is not None and self._accepts_gzip()
        etag = f'"{digest}-gzip"' if encoded else f'"{digest}"'
        if self._etag_matches(etag):
            self._send_not_modified(etag, cache_control, compressed is not None)
            return
        content_type = mimetypes.guess_type(candidate.name)[0] or "application/octet-stream"
        if content_type.startswith("text/") or suffix in (".js", ".svg"):
            content_type += "; charset=utf-8"
        self.send_response(HTTPStatus.OK)
        if compressed is not None:
            self.send_header("Vary", "Accept-Encoding")
            if encoded:
                data = compressed
                self.send_header("Content-Encoding", "gzip")
        self.send_header("ETag", etag)
        self.send_header("Cache-Control", cache_control)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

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
        self._read_body()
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
            self.db.update_user_profile(target_id, password=new_password, revoke_sessions=True)
            if target_id == admin["id"]:
                self._session_cookie = ""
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
        self._read_body()
        new_token = self.db.generate_admin_token()
        self._admin_cookie = new_token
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


def startup_maintenance(db: Database) -> None:
    time.sleep(1)
    try:
        backup_count = db.backup_all_users()
        if backup_count > 0:
            print(f"Startup backup: created {backup_count} backup(s)")
    except Exception as error:
        print(f"Startup backup warning: {error}")
    try:
        cleaned = db.auto_cleanup_stale_assets(max_age_days=30)
        if cleaned > 0:
            print(f"Startup cleanup: removed {cleaned} stale asset(s)")
    except Exception as error:
        print(f"Startup cleanup warning: {error}")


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

    print(
        "Change-triggered backup enabled (backup before each data write, keep last 3 per user)"
    )

    server = WebNavServer((args.host, args.port), WebNavHandler)
    threading.Thread(target=startup_maintenance, args=(db,), daemon=True).start()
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
