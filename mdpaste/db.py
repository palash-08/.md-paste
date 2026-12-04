"""SQLite storage layer for md.paste."""

from __future__ import annotations

import re
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from .auth import generate_token, hash_password, hash_token, verify_password

RESERVED_USERNAMES = frozenset(
    {
        "api",
        "p",
        "u",
        "login",
        "signup",
        "logout",
        "settings",
        "explore",
        "new",
        "static",
        "assets",
        "raw",
        "health",
        "favicon.ico",
        "robots.txt",
        "sitemap.xml",
        "admin",
        "root",
        "system",
        "help",
        "docs",
        "about",
    }
)

USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,31}$")
SEGMENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
SHORT_ID_ALPHABET = "23456789abcdefghijkmnopqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ"
VALID_VISIBILITIES = frozenset({"public", "unlisted", "private"})
EXPIRY_SECONDS = {
    "never": None,
    "1h": 3600,
    "1d": 86400,
    "7d": 7 * 86400,
    "30d": 30 * 86400,
}


class ValidationError(ValueError):
    """Raised when user input fails validation."""


class ConflictError(ValueError):
    """Raised on uniqueness conflicts."""


class NotFoundError(LookupError):
    """Raised when a requested resource does not exist."""


class ForbiddenError(PermissionError):
    """Raised when a user lacks permission for an action."""


def natural_sort_key(value: str) -> list[tuple[int, int, str]]:
    """Return a deterministic natural sort key so 0021.md < 0022.md and 2.md < 10.md."""
    parts = re.split(r"(\d+)", value.lower())
    key: list[tuple[int, int, str]] = []
    for part in parts:
        if not part:
            continue
        if part.isdigit():
            key.append((0, int(part), part))
        else:
            key.append((1, 0, part))
    return key


def validate_username(username: str) -> str:
    cleaned = (username or "").strip().lower()
    if not USERNAME_RE.match(cleaned):
        raise ValidationError(
            "Username must be 2–32 chars (a-z, 0-9, '-', '_'), starting with a letter or digit."
        )
    if cleaned in RESERVED_USERNAMES:
        raise ValidationError(f"Username '{cleaned}' is reserved.")
    return cleaned


def normalize_folder_path(raw_folder: str) -> str:
    """Normalize a folder path like '/dsa/trees/' -> 'dsa/trees'."""
    if not raw_folder:
        return ""
    segments = [seg.strip() for seg in raw_folder.strip("/").split("/") if seg.strip()]
    if len(segments) > 8:
        raise ValidationError("Folder depth cannot exceed 8 levels.")
    for seg in segments:
        if seg in {".", ".."} or not SEGMENT_RE.match(seg):
            raise ValidationError(
                f"Invalid folder name '{seg}'. Use letters, digits, '.', '_', or '-'."
            )
    return "/".join(segments)


def normalize_note_path(raw_path: str) -> tuple[str, str]:
    """Split and validate 'folder/0021.md' into ('folder', '0021.md')."""
    if not raw_path or not raw_path.strip("/"):
        raise ValidationError("Note path is required.")
    if len(raw_path) > 240:
        raise ValidationError("Note path cannot exceed 240 characters.")
    segments = [seg.strip() for seg in raw_path.strip("/").split("/") if seg.strip()]
    if not segments:
        raise ValidationError("Note path is required.")
    if len(segments) > 9:
        raise ValidationError("Path depth cannot exceed 8 folders plus filename.")
    for seg in segments:
        if seg in {".", ".."} or not SEGMENT_RE.match(seg):
            raise ValidationError(
                f"Invalid path segment '{seg}'. Use letters, digits, '.', '_', or '-'."
            )
    slug = segments[-1]
    if slug.lower() == "raw":
        raise ValidationError("Note filename cannot be 'raw'.")
    folder = "/".join(segments[:-1])
    return folder, slug


def extract_title(content: str, fallback: str) -> str:
    """Extract the first Markdown heading if present, otherwise use fallback."""
    for line in content.splitlines()[:25]:
        stripped = line.strip()
        if stripped.startswith("#"):
            heading = stripped.lstrip("#").strip()
            if heading:
                return heading[:140]
    return fallback[:140]


def _short_id(length: int = 8) -> str:
    return "".join(secrets.choice(SHORT_ID_ALPHABET) for _ in range(length))


class Database:
    """SQLite database wrapper with schema setup and thread-safe short-lived connections."""

    def __init__(self, db_path: Path, secret_key: str) -> None:
        self.db_path = Path(db_path)
        self.secret_key = secret_key
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_schema()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_schema(self) -> None:
        with self.connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL,
                    api_token_hash TEXT UNIQUE,
                    bio TEXT NOT NULL DEFAULT '',
                    created_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS sessions (
                    token_hash TEXT PRIMARY KEY,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    expires_at INTEGER NOT NULL,
                    created_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS notes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
                    short_id TEXT UNIQUE,
                    folder_path TEXT NOT NULL DEFAULT '',
                    slug TEXT NOT NULL DEFAULT '',
                    title TEXT NOT NULL DEFAULT '',
                    content TEXT NOT NULL,
                    visibility TEXT NOT NULL DEFAULT 'public',
                    delete_token_hash TEXT,
                    expires_at INTEGER,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                );

                CREATE UNIQUE INDEX IF NOT EXISTS idx_notes_user_path
                    ON notes(user_id, folder_path, slug)
                    WHERE user_id IS NOT NULL;

                CREATE INDEX IF NOT EXISTS idx_notes_user_folder
                    ON notes(user_id, folder_path);

                CREATE INDEX IF NOT EXISTS idx_notes_expires
                    ON notes(expires_at)
                    WHERE expires_at IS NOT NULL;

                CREATE INDEX IF NOT EXISTS idx_sessions_expires
                    ON sessions(expires_at);
                """
            )

    def purge_expired(self, conn: sqlite3.Connection | None = None) -> None:
        now = int(time.time())
        if conn is not None:
            conn.execute(
                "DELETE FROM notes WHERE expires_at IS NOT NULL AND expires_at <= ?",
                (now,),
            )
            conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
            return
        with self.connect() as c:
            c.execute(
                "DELETE FROM notes WHERE expires_at IS NOT NULL AND expires_at <= ?",
                (now,),
            )
            c.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))

    # ── Users & Auth ──────────────────────────────────────────────────────────

    def create_user(self, username: str, password: str, bio: str = "") -> dict[str, Any]:
        clean_user = validate_username(username)
        if not password or len(password) < 6:
            raise ValidationError("Password must be at least 6 characters.")
        if len(password) > 256:
            raise ValidationError("Password is too long.")
        now = int(time.time())
        pw_hash = hash_password(password)
        raw_api_token = generate_token("mdp_")
        api_hash = hash_token(raw_api_token, self.secret_key)
        try:
            with self.connect() as conn:
                cur = conn.execute(
                    """
                    INSERT INTO users (username, password_hash, api_token_hash, bio, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (clean_user, pw_hash, api_hash, bio.strip()[:280], now),
                )
                user_id = cur.lastrowid
        except sqlite3.IntegrityError as exc:
            raise ConflictError(f"Username '{clean_user}' is already taken.") from exc

        return {
            "id": user_id,
            "username": clean_user,
            "bio": bio.strip()[:280],
            "created_at": now,
            "api_token": raw_api_token,
        }

    def authenticate_user(self, username: str, password: str) -> dict[str, Any] | None:
        clean_user = (username or "").strip().lower()
        if not clean_user or not password:
            return None
        with self.connect() as conn:
            row = conn.execute(
                "SELECT id, username, password_hash, bio, created_at FROM users WHERE username = ?",
                (clean_user,),
            ).fetchone()
        if not row or not verify_password(password, row["password_hash"]):
            return None
        return {
            "id": row["id"],
            "username": row["username"],
            "bio": row["bio"],
            "created_at": row["created_at"],
        }

    def create_session(self, user_id: int, ttl_seconds: int) -> tuple[str, int]:
        raw_token = generate_token("sess_")
        token_hash = hash_token(raw_token, self.secret_key)
        now = int(time.time())
        expires_at = now + ttl_seconds
        with self.connect() as conn:
            self.purge_expired(conn)
            conn.execute(
                """
                INSERT INTO sessions (token_hash, user_id, expires_at, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (token_hash, user_id, expires_at, now),
            )
        return raw_token, expires_at

    def get_user_by_session(self, raw_token: str) -> dict[str, Any] | None:
        if not raw_token:
            return None
        token_hash = hash_token(raw_token, self.secret_key)
        now = int(time.time())
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT u.id, u.username, u.bio, u.created_at
                FROM sessions s
                JOIN users u ON u.id = s.user_id
                WHERE s.token_hash = ? AND s.expires_at > ?
                """,
                (token_hash, now),
            ).fetchone()
        return dict(row) if row else None

    def get_user_by_api_token(self, raw_token: str) -> dict[str, Any] | None:
        if not raw_token:
            return None
        token_hash = hash_token(raw_token, self.secret_key)
        with self.connect() as conn:
            row = conn.execute(
                "SELECT id, username, bio, created_at FROM users WHERE api_token_hash = ?",
                (token_hash,),
            ).fetchone()
        return dict(row) if row else None

    def delete_session(self, raw_token: str) -> None:
        if not raw_token:
            return
        token_hash = hash_token(raw_token, self.secret_key)
        with self.connect() as conn:
            conn.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))

    def rotate_api_token(self, user_id: int) -> str:
        raw_api_token = generate_token("mdp_")
        api_hash = hash_token(raw_api_token, self.secret_key)
        with self.connect() as conn:
            conn.execute(
                "UPDATE users SET api_token_hash = ? WHERE id = ?",
                (api_hash, user_id),
            )
        return raw_api_token

    def update_bio(self, user_id: int, bio: str) -> dict[str, Any]:
        clean_bio = (bio or "").strip()[:280]
        with self.connect() as conn:
            conn.execute("UPDATE users SET bio = ? WHERE id = ?", (clean_bio, user_id))
            row = conn.execute(
                "SELECT id, username, bio, created_at FROM users WHERE id = ?",
                (user_id,),
            ).fetchone()
        if not row:
            raise NotFoundError("User not found.")
        return dict(row)

    def get_user_by_username(self, username: str) -> dict[str, Any] | None:
        clean_user = (username or "").strip().lower()
        with self.connect() as conn:
            row = conn.execute(
                "SELECT id, username, bio, created_at FROM users WHERE username = ?",
                (clean_user,),
            ).fetchone()
        return dict(row) if row else None

    # ── Anonymous Pastes ──────────────────────────────────────────────────────

    def create_anonymous_paste(
        self,
        content: str,
        title: str = "",
        expiry: str = "never",
    ) -> dict[str, Any]:
        if not content or not content.strip():
            raise ValidationError("Paste content cannot be empty.")
        if expiry not in EXPIRY_SECONDS:
            raise ValidationError(
                f"Invalid expiry '{expiry}'. Choose from: {', '.join(EXPIRY_SECONDS)}."
            )
        now = int(time.time())
        ttl = EXPIRY_SECONDS[expiry]
        expires_at = (now + ttl) if ttl is not None else None
        clean_title = (title or "").strip()[:140] or extract_title(content, "Untitled paste")
        raw_delete_token = generate_token("del_")
        delete_hash = hash_token(raw_delete_token, self.secret_key)

        with self.connect() as conn:
            self.purge_expired(conn)
            short_id = ""
            for _ in range(8):
                candidate = _short_id(8)
                exists = conn.execute(
                    "SELECT 1 FROM notes WHERE short_id = ?",
                    (candidate,),
                ).fetchone()
                if not exists:
                    short_id = candidate
                    break
            if not short_id:
                raise RuntimeError("Failed to allocate unique paste ID.")

            conn.execute(
                """
                INSERT INTO notes (
                    user_id, short_id, folder_path, slug, title, content,
                    visibility, delete_token_hash, expires_at, created_at, updated_at
                ) VALUES (NULL, ?, '', ?, ?, ?, 'unlisted', ?, ?, ?, ?)
                """,
                (short_id, short_id, clean_title, content, delete_hash, expires_at, now, now),
            )

        return {
            "short_id": short_id,
            "title": clean_title,
            "content": content,
            "expiry": expiry,
            "expires_at": expires_at,
            "created_at": now,
            "delete_token": raw_delete_token,
            "url": f"/p/{short_id}",
            "raw_url": f"/p/{short_id}/raw",
        }

    def get_anonymous_paste(self, short_id: str) -> dict[str, Any]:
        now = int(time.time())
        with self.connect() as conn:
            self.purge_expired(conn)
            row = conn.execute(
                """
                SELECT short_id, title, content, expires_at, created_at, updated_at
                FROM notes
                WHERE user_id IS NULL AND short_id = ?
                  AND (expires_at IS NULL OR expires_at > ?)
                """,
                (short_id, now),
            ).fetchone()
        if not row:
            raise NotFoundError("Paste not found or expired.")
        data = dict(row)
        data["url"] = f"/p/{short_id}"
        data["raw_url"] = f"/p/{short_id}/raw"
        return data

    def delete_anonymous_paste(self, short_id: str, delete_token: str) -> None:
        if not delete_token:
            raise ForbiddenError("Delete token is required.")
        token_hash = hash_token(delete_token, self.secret_key)
        with self.connect() as conn:
            row = conn.execute(
                "SELECT id, delete_token_hash FROM notes WHERE user_id IS NULL AND short_id = ?",
                (short_id,),
            ).fetchone()
            if not row:
                raise NotFoundError("Paste not found.")
            if not row["delete_token_hash"] or row["delete_token_hash"] != token_hash:
                raise ForbiddenError("Invalid delete token.")
            conn.execute("DELETE FROM notes WHERE id = ?", (row["id"],))

    # ── User Directory Notes ──────────────────────────────────────────────────

    def upsert_user_note(
        self,
        user_id: int,
        username: str,
        raw_path: str,
        content: str,
        title: str = "",
        visibility: str = "public",
    ) -> dict[str, Any]:
        if not content or not content.strip():
            raise ValidationError("Note content cannot be empty.")
        vis = (visibility or "public").strip().lower()
        if vis not in VALID_VISIBILITIES:
            raise ValidationError("Visibility must be 'public', 'unlisted', or 'private'.")
        folder_path, slug = normalize_note_path(raw_path)
        clean_title = (title or "").strip()[:140] or extract_title(content, slug)
        now = int(time.time())

        with self.connect() as conn:
            existing = conn.execute(
                """
                SELECT id, created_at FROM notes
                WHERE user_id = ? AND folder_path = ? AND slug = ?
                """,
                (user_id, folder_path, slug),
            ).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE notes
                    SET title = ?, content = ?, visibility = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (clean_title, content, vis, now, existing["id"]),
                )
                note_id = existing["id"]
                created_at = existing["created_at"]
                created = False
            else:
                cur = conn.execute(
                    """
                    INSERT INTO notes (
                        user_id, short_id, folder_path, slug, title, content,
                        visibility, delete_token_hash, expires_at, created_at, updated_at
                    ) VALUES (?, NULL, ?, ?, ?, ?, ?, NULL, NULL, ?, ?)
                    """,
                    (user_id, folder_path, slug, clean_title, content, vis, now, now),
                )
                note_id = cur.lastrowid
                created_at = now
                created = True

        full_path = f"{folder_path}/{slug}" if folder_path else slug
        return {
            "id": note_id,
            "username": username,
            "folder_path": folder_path,
            "slug": slug,
            "path": full_path,
            "title": clean_title,
            "content": content,
            "visibility": vis,
            "created": created,
            "created_at": created_at,
            "updated_at": now,
            "url": f"/{username}/{full_path}",
            "raw_url": f"/{username}/{full_path}/raw",
        }

    def get_user_note(
        self,
        username: str,
        raw_path: str,
        viewer_user_id: int | None = None,
    ) -> dict[str, Any]:
        user = self.get_user_by_username(username)
        if not user:
            raise NotFoundError(f"User '{username}' not found.")
        folder_path, slug = normalize_note_path(raw_path)
        is_owner = viewer_user_id is not None and viewer_user_id == user["id"]

        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT id, folder_path, slug, title, content, visibility, created_at, updated_at
                FROM notes
                WHERE user_id = ? AND folder_path = ? AND slug = ?
                """,
                (user["id"], folder_path, slug),
            ).fetchone()
            if not row:
                raise NotFoundError("Note not found.")
            if row["visibility"] == "private" and not is_owner:
                raise ForbiddenError("This note is private.")

            # Build sequential Prev / Next navigation within the same directory.
            if is_owner:
                siblings = conn.execute(
                    """
                    SELECT slug, title, visibility
                    FROM notes
                    WHERE user_id = ? AND folder_path = ?
                    """,
                    (user["id"], folder_path),
                ).fetchall()
            else:
                siblings = conn.execute(
                    """
                    SELECT slug, title, visibility
                    FROM notes
                    WHERE user_id = ? AND folder_path = ? AND visibility = 'public'
                    """,
                    (user["id"], folder_path),
                ).fetchall()

        sorted_siblings = sorted(siblings, key=lambda r: natural_sort_key(r["slug"]))
        prev_note = None
        next_note = None
        if row["visibility"] == "public" or is_owner:
            idx = next(
                (i for i, item in enumerate(sorted_siblings) if item["slug"] == slug),
                None,
            )
            if idx is not None:
                if idx > 0:
                    p = sorted_siblings[idx - 1]
                    p_path = f"{folder_path}/{p['slug']}" if folder_path else p["slug"]
                    prev_note = {
                        "slug": p["slug"],
                        "title": p["title"],
                        "url": f"/{user['username']}/{p_path}",
                    }
                if idx + 1 < len(sorted_siblings):
                    n = sorted_siblings[idx + 1]
                    n_path = f"{folder_path}/{n['slug']}" if folder_path else n["slug"]
                    next_note = {
                        "slug": n["slug"],
                        "title": n["title"],
                        "url": f"/{user['username']}/{n_path}",
                    }

        full_path = f"{folder_path}/{slug}" if folder_path else slug
        return {
            "id": row["id"],
            "username": user["username"],
            "is_owner": is_owner,
            "folder_path": folder_path,
            "slug": slug,
            "path": full_path,
            "title": row["title"],
            "content": row["content"],
            "visibility": row["visibility"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "url": f"/{user['username']}/{full_path}",
            "raw_url": f"/{user['username']}/{full_path}/raw",
            "folder_url": (
                f"/{user['username']}/{folder_path}"
                if folder_path
                else f"/{user['username']}"
            ),
            "prev": prev_note,
            "next": next_note,
            "sibling_count": len(sorted_siblings),
        }

    def delete_user_note(self, user_id: int, raw_path: str) -> None:
        folder_path, slug = normalize_note_path(raw_path)
        with self.connect() as conn:
            cur = conn.execute(
                "DELETE FROM notes WHERE user_id = ? AND folder_path = ? AND slug = ?",
                (user_id, folder_path, slug),
            )
            if cur.rowcount == 0:
                raise NotFoundError("Note not found.")

    def list_user_directory(
        self,
        username: str,
        raw_folder: str = "",
        viewer_user_id: int | None = None,
    ) -> dict[str, Any]:
        user = self.get_user_by_username(username)
        if not user:
            raise NotFoundError(f"User '{username}' not found.")
        folder_path = normalize_folder_path(raw_folder)
        is_owner = viewer_user_id is not None and viewer_user_id == user["id"]

        with self.connect() as conn:
            if is_owner:
                rows = conn.execute(
                    """
                    SELECT folder_path, slug, title, visibility, length(content) AS size_bytes,
                           created_at, updated_at
                    FROM notes
                    WHERE user_id = ?
                    """,
                    (user["id"],),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT folder_path, slug, title, visibility, length(content) AS size_bytes,
                           created_at, updated_at
                    FROM notes
                    WHERE user_id = ? AND visibility = 'public'
                    """,
                    (user["id"],),
                ).fetchall()

        prefix = f"{folder_path}/" if folder_path else ""
        files: list[dict[str, Any]] = []
        subfolder_counts: dict[str, int] = {}

        for row in rows:
            row_folder = row["folder_path"]
            if row_folder == folder_path:
                full_path = f"{folder_path}/{row['slug']}" if folder_path else row["slug"]
                files.append(
                    {
                        "slug": row["slug"],
                        "title": row["title"],
                        "path": full_path,
                        "visibility": row["visibility"],
                        "size_bytes": row["size_bytes"],
                        "created_at": row["created_at"],
                        "updated_at": row["updated_at"],
                        "url": f"/{user['username']}/{full_path}",
                        "raw_url": f"/{user['username']}/{full_path}/raw",
                    }
                )
            elif not folder_path and row_folder:
                top = row_folder.split("/", 1)[0]
                subfolder_counts[top] = subfolder_counts.get(top, 0) + 1
            elif folder_path and row_folder.startswith(prefix):
                remainder = row_folder[len(prefix) :]
                if remainder:
                    sub = remainder.split("/", 1)[0]
                    subfolder_counts[sub] = subfolder_counts.get(sub, 0) + 1

        if folder_path and not files and not subfolder_counts and not is_owner:
            raise NotFoundError("Directory not found or empty.")

        files.sort(key=lambda item: natural_sort_key(item["slug"]))
        folders = [
            {
                "name": name,
                "path": f"{folder_path}/{name}" if folder_path else name,
                "url": f"/{user['username']}/{folder_path}/{name}"
                if folder_path
                else f"/{user['username']}/{name}",
                "note_count": count,
            }
            for name, count in sorted(
                subfolder_counts.items(),
                key=lambda kv: natural_sort_key(kv[0]),
            )
        ]

        return {
            "username": user["username"],
            "bio": user["bio"],
            "is_owner": is_owner,
            "folder_path": folder_path,
            "folders": folders,
            "files": files,
        }

    def list_public_directory_highlights(self, limit: int = 12) -> list[dict[str, Any]]:
        """List recent public user directories and public notes for /explore."""
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT u.username, u.bio,
                       COUNT(n.id) AS public_notes,
                       MAX(n.updated_at) AS last_updated
                FROM users u
                LEFT JOIN notes n ON n.user_id = u.id AND n.visibility = 'public'
                GROUP BY u.id
                HAVING public_notes > 0
                ORDER BY last_updated DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [
            {
                "username": r["username"],
                "bio": r["bio"],
                "public_notes": r["public_notes"],
                "last_updated": r["last_updated"],
                "url": f"/{r['username']}",
            }
            for r in rows
        ]
