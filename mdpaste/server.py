"""HTTP server and REST/SPA router for md.paste."""

from __future__ import annotations

import json
import mimetypes
import posixpath
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from .config import Config
from .db import (
    ConflictError,
    Database,
    ForbiddenError,
    NotFoundError,
    ValidationError,
    normalize_folder_path,
)

SESSION_COOKIE = "mdpaste_session"

# Ensure consistent MIME types even on minimal container OSes.
mimetypes.add_type("text/css; charset=utf-8", ".css")
mimetypes.add_type("application/javascript; charset=utf-8", ".js")
mimetypes.add_type("image/svg+xml", ".svg")
mimetypes.add_type("text/markdown; charset=utf-8", ".md")


class PayloadTooLargeError(Exception):
    """Raised when an HTTP request body exceeds allowed limits."""


class BadRequestError(Exception):
    """Raised on malformed request bodies."""


class MDPasteApp:
    """Shared application state injected into each HTTP request handler."""

    def __init__(self, config: Config, db: Database) -> None:
        self.config = config
        self.db = db
        self._index_html_cache: bytes | None = None

    def get_index_html(self) -> bytes:
        index_path = self.config.static_dir / "index.html"
        return index_path.read_bytes()


class MDPasteHandler(BaseHTTPRequestHandler):
    """HTTP request handler supporting API endpoints, /raw views, and SPA routes."""

    server_version = "mdpaste/1.0"

    @property
    def app(self) -> MDPasteApp:
        return self.server.app  # type: ignore[attr-defined]

    def log_message(self, format: str, *args: Any) -> None:
        # Clean concise stdout logs suitable for Docker / Pelican Panel consoles.
        message = format % args
        print(f"[md.paste] {self.address_string()} - {message}", flush=True)

    # ── Request Helpers ───────────────────────────────────────────────────────

    def _current_user(self) -> dict[str, Any] | None:
        auth_header = self.headers.get("Authorization", "")
        if auth_header.lower().startswith("bearer "):
            token = auth_header[7:].strip()
            user = self.app.db.get_user_by_api_token(token)
            if user:
                return user

        cookie_header = self.headers.get("Cookie", "")
        if cookie_header:
            jar = SimpleCookie()
            try:
                jar.load(cookie_header)
            except Exception:
                return None
            morsel = jar.get(SESSION_COOKIE)
            if morsel and morsel.value:
                return self.app.db.get_user_by_session(morsel.value)
        return None

    def _read_body_bytes(self, max_bytes: int) -> bytes:
        raw_len = self.headers.get("Content-Length")
        if raw_len is None:
            return b""
        try:
            length = int(raw_len)
        except ValueError as exc:
            raise BadRequestError("Invalid Content-Length header.") from exc
        if length < 0:
            raise BadRequestError("Invalid Content-Length header.")
        if length > max_bytes:
            raise PayloadTooLargeError(
                f"Payload exceeds limit of {max_bytes} bytes."
            )
        if length == 0:
            return b""
        return self.rfile.read(length)

    def _read_json(self, max_bytes: int | None = None) -> dict[str, Any]:
        limit = max_bytes if max_bytes is not None else self.app.config.max_paste_bytes + 16384
        raw = self._read_body_bytes(limit)
        if not raw:
            return {}
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise BadRequestError("Request body must be valid UTF-8 JSON.") from exc
        if not isinstance(data, dict):
            raise BadRequestError("JSON body must be an object.")
        return data

    # ── Response Helpers ──────────────────────────────────────────────────────

    def _send_bytes(
        self,
        status: int,
        body: bytes,
        content_type: str,
        extra_headers: list[tuple[str, str]] | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
        if extra_headers:
            for key, val in extra_headers:
                self.send_header(key, val)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_json(
        self,
        status: int,
        payload: Any,
        extra_headers: list[tuple[str, str]] | None = None,
    ) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = [("Cache-Control", "no-store")]
        if extra_headers:
            headers.extend(extra_headers)
        self._send_bytes(status, body, "application/json; charset=utf-8", headers)

    def _send_error_json(self, status: int, message: str) -> None:
        self._send_json(status, {"error": message})

    def _send_spa(self, status: int = HTTPStatus.OK) -> None:
        html = self.app.get_index_html()
        self._send_bytes(
            status,
            html,
            "text/html; charset=utf-8",
            [("Cache-Control", "no-cache")],
        )

    def _raw_headers(self, filename: str, is_download: bool) -> list[tuple[str, str]]:
        headers = [("Cache-Control", "no-store")]
        if is_download:
            safe_name = filename.replace('"', "").replace("\\", "").replace("\r", "").replace("\n", "")
            headers.append(("Content-Disposition", f'attachment; filename="{safe_name}"'))
        return headers

    def _session_cookie_header(self, raw_token: str | None, max_age: int) -> tuple[str, str]:
        if raw_token is None:
            return (
                "Set-Cookie",
                f"{SESSION_COOKIE}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0",
            )
        return (
            "Set-Cookie",
            f"{SESSION_COOKIE}={raw_token}; Path=/; HttpOnly; SameSite=Lax; Max-Age={max_age}",
        )

    # ── HTTP Methods ──────────────────────────────────────────────────────────

    def do_HEAD(self) -> None:
        self.do_GET()

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        query = parse_qs(parsed.query)
        is_download = query.get("download", [""])[0].strip().lower() in {"1", "true", "yes"}

        try:
            if path == "/api/health":
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "status": "ok",
                        "site_title": self.app.config.site_title,
                        "allow_signups": self.app.config.allow_signups,
                        "max_paste_bytes": self.app.config.max_paste_bytes,
                    },
                )
                return

            if path == "/api/auth/me":
                user = self._current_user()
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "user": user,
                        "allow_signups": self.app.config.allow_signups,
                        "max_paste_bytes": self.app.config.max_paste_bytes,
                        "site_title": self.app.config.site_title,
                    },
                )
                return

            if path == "/api/explore":
                users = self.app.db.list_public_directory_highlights()
                self._send_json(HTTPStatus.OK, {"users": users})
                return

            if path.startswith("/api/pastes/"):
                short_id = path[len("/api/pastes/") :].strip("/")
                if not short_id or "/" in short_id:
                    raise NotFoundError("Paste not found.")
                paste = self.app.db.get_anonymous_paste(short_id)
                self._send_json(HTTPStatus.OK, paste)
                return

            if path.startswith("/api/resolve/"):
                rest = path[len("/api/resolve/") :]
                self._handle_api_resolve(rest)
                return

            if path.startswith("/api/tree/"):
                rest = path[len("/api/tree/") :]
                parts = [p for p in rest.strip("/").split("/") if p]
                if not parts:
                    raise NotFoundError("Username is required.")
                username = parts[0]
                folder = "/".join(parts[1:])
                viewer = self._current_user()
                tree = self.app.db.list_user_directory(
                    username, folder, viewer["id"] if viewer else None
                )
                self._send_json(HTTPStatus.OK, tree)
                return

            if path.startswith("/api/note/"):
                rest = path[len("/api/note/") :]
                parts = [p for p in rest.strip("/").split("/") if p]
                if len(parts) < 2:
                    raise NotFoundError("Note path is required.")
                username = parts[0]
                note_path = "/".join(parts[1:])
                viewer = self._current_user()
                note = self.app.db.get_user_note(
                    username, note_path, viewer["id"] if viewer else None
                )
                self._send_json(HTTPStatus.OK, note)
                return

            # Static files
            if path == "/favicon.svg" or path.startswith("/static/"):
                self._serve_static(path)
                return

            # Raw markdown endpoints
            if path.startswith("/p/") and path.endswith("/raw"):
                short_id = path[len("/p/") : -len("/raw")].strip("/")
                if not short_id or "/" in short_id:
                    raise NotFoundError("Paste not found.")
                paste = self.app.db.get_anonymous_paste(short_id)
                self._send_bytes(
                    HTTPStatus.OK,
                    paste["content"].encode("utf-8"),
                    "text/markdown; charset=utf-8",
                    self._raw_headers(f"{short_id}.md", is_download),
                )
                return

            if path.endswith("/raw") and len(path) > 5:
                inner = path[: -len("/raw")].strip("/")
                parts = [p for p in inner.split("/") if p]
                if len(parts) >= 2 and parts[0] not in {"api", "static", "p"}:
                    viewer = self._current_user()
                    note = self.app.db.get_user_note(
                        parts[0],
                        "/".join(parts[1:]),
                        viewer["id"] if viewer else None,
                    )
                    slug = note["slug"]
                    filename = (
                        slug
                        if slug.lower().endswith((".md", ".markdown"))
                        else f"{slug}.md"
                    )
                    self._send_bytes(
                        HTTPStatus.OK,
                        note["content"].encode("utf-8"),
                        "text/markdown; charset=utf-8",
                        self._raw_headers(filename, is_download),
                    )
                    return

            # All remaining GET paths are handled by the SPA router.
            self._send_spa(HTTPStatus.OK)
        except ValidationError as exc:
            self._send_error_json(HTTPStatus.BAD_REQUEST, str(exc))
        except ForbiddenError as exc:
            if path.startswith("/api/") or path.endswith("/raw"):
                self._send_error_json(HTTPStatus.FORBIDDEN, str(exc))
            else:
                self._send_spa(HTTPStatus.FORBIDDEN)
        except NotFoundError as exc:
            if path.startswith("/api/") or path.endswith("/raw"):
                self._send_error_json(HTTPStatus.NOT_FOUND, str(exc))
            else:
                self._send_spa(HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = unquote(parsed.path)

        try:
            if path == "/api/auth/signup":
                if not self.app.config.allow_signups:
                    raise ForbiddenError("Public signups are currently disabled.")
                data = self._read_json(4096)
                user = self.app.db.create_user(
                    str(data.get("username", "")),
                    str(data.get("password", "")),
                    str(data.get("bio", "")),
                )
                sess_token, _ = self.app.db.create_session(
                    user["id"], self.app.config.session_ttl_seconds
                )
                self._send_json(
                    HTTPStatus.CREATED,
                    {"user": user, "api_token": user["api_token"]},
                    [
                        self._session_cookie_header(
                            sess_token, self.app.config.session_ttl_seconds
                        )
                    ],
                )
                return

            if path == "/api/auth/login":
                data = self._read_json(4096)
                user = self.app.db.authenticate_user(
                    str(data.get("username", "")),
                    str(data.get("password", "")),
                )
                if not user:
                    self._send_error_json(
                        HTTPStatus.UNAUTHORIZED, "Invalid username or password."
                    )
                    return
                sess_token, _ = self.app.db.create_session(
                    user["id"], self.app.config.session_ttl_seconds
                )
                self._send_json(
                    HTTPStatus.OK,
                    {"user": user},
                    [
                        self._session_cookie_header(
                            sess_token, self.app.config.session_ttl_seconds
                        )
                    ],
                )
                return

            if path == "/api/auth/logout":
                cookie_header = self.headers.get("Cookie", "")
                if cookie_header:
                    jar = SimpleCookie()
                    try:
                        jar.load(cookie_header)
                        morsel = jar.get(SESSION_COOKIE)
                        if morsel and morsel.value:
                            self.app.db.delete_session(morsel.value)
                    except Exception:
                        pass
                self._send_json(
                    HTTPStatus.OK,
                    {"ok": True},
                    [self._session_cookie_header(None, 0)],
                )
                return

            if path == "/api/auth/token":
                user = self._current_user()
                if not user:
                    self._send_error_json(HTTPStatus.UNAUTHORIZED, "Authentication required.")
                    return
                new_token = self.app.db.rotate_api_token(user["id"])
                self._send_json(HTTPStatus.OK, {"api_token": new_token})
                return

            if path == "/api/auth/bio":
                user = self._current_user()
                if not user:
                    self._send_error_json(HTTPStatus.UNAUTHORIZED, "Authentication required.")
                    return
                data = self._read_json(4096)
                updated = self.app.db.update_bio(user["id"], str(data.get("bio", "")))
                self._send_json(HTTPStatus.OK, {"user": updated})
                return

            if path == "/api/pastes":
                data = self._read_json()
                content = str(data.get("content", ""))
                if len(content.encode("utf-8")) > self.app.config.max_paste_bytes:
                    raise PayloadTooLargeError(
                        f"Paste exceeds {self.app.config.max_paste_bytes} bytes."
                    )
                paste = self.app.db.create_anonymous_paste(
                    content=content,
                    title=str(data.get("title", "")),
                    expiry=str(data.get("expiry", "never")),
                )
                self._send_json(HTTPStatus.CREATED, paste)
                return

            if path == "/api/notes/batch":
                user = self._current_user()
                if not user:
                    self._send_error_json(HTTPStatus.UNAUTHORIZED, "Authentication required.")
                    return
                # Allow larger batch payloads up to 10x single paste size (capped at 5MB)
                batch_limit = min(self.app.config.max_paste_bytes * 10, 5 * 1024 * 1024)
                data = self._read_json(batch_limit)
                folder = normalize_folder_path(str(data.get("folder_path", "")))
                visibility = str(data.get("visibility", "public"))
                files = data.get("files")
                if not isinstance(files, list) or not files:
                    raise ValidationError("Provide a non-empty 'files' array.")
                if len(files) > 100:
                    raise ValidationError("Batch upload supports up to 100 files per request.")

                results = []
                for item in files:
                    if not isinstance(item, dict):
                        raise ValidationError("Each file entry must be an object.")
                    filename = str(item.get("filename", "")).strip()
                    content = str(item.get("content", ""))
                    if len(content.encode("utf-8")) > self.app.config.max_paste_bytes:
                        raise PayloadTooLargeError(
                            f"File '{filename}' exceeds {self.app.config.max_paste_bytes} bytes."
                        )
                    target_path = f"{folder}/{filename}" if folder else filename
                    saved = self.app.db.upsert_user_note(
                        user_id=user["id"],
                        username=user["username"],
                        raw_path=target_path,
                        content=content,
                        title=str(item.get("title", "")),
                        visibility=visibility,
                    )
                    results.append(
                        {
                            "path": saved["path"],
                            "slug": saved["slug"],
                            "title": saved["title"],
                            "url": saved["url"],
                            "created": saved["created"],
                        }
                    )
                self._send_json(
                    HTTPStatus.CREATED,
                    {
                        "count": len(results),
                        "folder_path": folder,
                        "folder_url": f"/{user['username']}/{folder}"
                        if folder
                        else f"/{user['username']}",
                        "uploaded": results,
                    },
                )
                return

            self._send_error_json(HTTPStatus.NOT_FOUND, "Endpoint not found.")
        except BadRequestError as exc:
            self._send_error_json(HTTPStatus.BAD_REQUEST, str(exc))
        except PayloadTooLargeError as exc:
            self._send_error_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, str(exc))
        except ValidationError as exc:
            self._send_error_json(HTTPStatus.BAD_REQUEST, str(exc))
        except ConflictError as exc:
            self._send_error_json(HTTPStatus.CONFLICT, str(exc))
        except ForbiddenError as exc:
            self._send_error_json(HTTPStatus.FORBIDDEN, str(exc))
        except NotFoundError as exc:
            self._send_error_json(HTTPStatus.NOT_FOUND, str(exc))

    def do_PUT(self) -> None:
        parsed = urlparse(self.path)
        path = unquote(parsed.path)

        try:
            if not path.startswith("/api/note/"):
                self._send_error_json(HTTPStatus.NOT_FOUND, "Endpoint not found.")
                return

            user = self._current_user()
            if not user:
                self._send_error_json(HTTPStatus.UNAUTHORIZED, "Authentication required.")
                return

            rest = path[len("/api/note/") :]
            parts = [p for p in rest.strip("/").split("/") if p]
            if len(parts) < 2:
                raise ValidationError("Target path must be /api/note/<username>/<path>.")
            target_username = parts[0].lower()
            if target_username != user["username"]:
                raise ForbiddenError("You can only write to your own namespace.")
            note_path = "/".join(parts[1:])

            ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
            if ctype in {"text/markdown", "text/plain"}:
                raw = self._read_body_bytes(self.app.config.max_paste_bytes)
                try:
                    content = raw.decode("utf-8")
                except UnicodeDecodeError as exc:
                    raise BadRequestError("Markdown body must be valid UTF-8.") from exc
                title = self.headers.get("X-Note-Title", "")
                visibility = self.headers.get("X-Note-Visibility", "public")
            else:
                data = self._read_json()
                content = str(data.get("content", ""))
                if len(content.encode("utf-8")) > self.app.config.max_paste_bytes:
                    raise PayloadTooLargeError(
                        f"Note exceeds {self.app.config.max_paste_bytes} bytes."
                    )
                title = str(data.get("title", ""))
                visibility = str(data.get("visibility", "public"))

            saved = self.app.db.upsert_user_note(
                user_id=user["id"],
                username=user["username"],
                raw_path=note_path,
                content=content,
                title=title,
                visibility=visibility,
            )
            status = HTTPStatus.CREATED if saved["created"] else HTTPStatus.OK
            self._send_json(status, saved)
        except BadRequestError as exc:
            self._send_error_json(HTTPStatus.BAD_REQUEST, str(exc))
        except PayloadTooLargeError as exc:
            self._send_error_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, str(exc))
        except ValidationError as exc:
            self._send_error_json(HTTPStatus.BAD_REQUEST, str(exc))
        except ForbiddenError as exc:
            self._send_error_json(HTTPStatus.FORBIDDEN, str(exc))
        except NotFoundError as exc:
            self._send_error_json(HTTPStatus.NOT_FOUND, str(exc))

    def do_DELETE(self) -> None:
        parsed = urlparse(self.path)
        path = unquote(parsed.path)

        try:
            if path.startswith("/api/pastes/"):
                short_id = path[len("/api/pastes/") :].strip("/")
                if not short_id or "/" in short_id:
                    raise NotFoundError("Paste not found.")
                delete_token = self.headers.get("X-Delete-Token", "").strip()
                if not delete_token:
                    data = self._read_json(4096)
                    delete_token = str(data.get("delete_token", "")).strip()
                self.app.db.delete_anonymous_paste(short_id, delete_token)
                self._send_json(HTTPStatus.OK, {"deleted": True})
                return

            if path.startswith("/api/note/"):
                user = self._current_user()
                if not user:
                    self._send_error_json(HTTPStatus.UNAUTHORIZED, "Authentication required.")
                    return
                rest = path[len("/api/note/") :]
                parts = [p for p in rest.strip("/").split("/") if p]
                if len(parts) < 2:
                    raise ValidationError("Target path must be /api/note/<username>/<path>.")
                if parts[0].lower() != user["username"]:
                    raise ForbiddenError("You can only delete your own notes.")
                self.app.db.delete_user_note(user["id"], "/".join(parts[1:]))
                self._send_json(HTTPStatus.OK, {"deleted": True})
                return

            self._send_error_json(HTTPStatus.NOT_FOUND, "Endpoint not found.")
        except BadRequestError as exc:
            self._send_error_json(HTTPStatus.BAD_REQUEST, str(exc))
        except ValidationError as exc:
            self._send_error_json(HTTPStatus.BAD_REQUEST, str(exc))
        except ForbiddenError as exc:
            self._send_error_json(HTTPStatus.FORBIDDEN, str(exc))
        except NotFoundError as exc:
            self._send_error_json(HTTPStatus.NOT_FOUND, str(exc))

    # ── Routing Helpers ───────────────────────────────────────────────────────

    def _handle_api_resolve(self, rest: str) -> None:
        trailing_slash = rest.endswith("/")
        parts = [p for p in rest.strip("/").split("/") if p]
        if not parts:
            raise NotFoundError("Username is required.")
        username = parts[0]
        subpath = "/".join(parts[1:])
        viewer = self._current_user()
        viewer_id = viewer["id"] if viewer else None

        if not subpath:
            tree = self.app.db.list_user_directory(username, "", viewer_id)
            self._send_json(HTTPStatus.OK, {"kind": "directory", "directory": tree})
            return

        if not trailing_slash:
            try:
                note = self.app.db.get_user_note(username, subpath, viewer_id)
                self._send_json(HTTPStatus.OK, {"kind": "note", "note": note})
                return
            except NotFoundError:
                pass

        tree = self.app.db.list_user_directory(username, subpath, viewer_id)
        self._send_json(HTTPStatus.OK, {"kind": "directory", "directory": tree})

    def _serve_static(self, req_path: str) -> None:
        static_root = self.app.config.static_dir.resolve()
        if req_path == "/favicon.svg":
            rel = "favicon.svg"
        else:
            rel = req_path[len("/static/") :]
        normalized = posixpath.normpath("/" + rel).lstrip("/")
        if not normalized or normalized.startswith(".."):
            self._send_error_json(HTTPStatus.NOT_FOUND, "Static asset not found.")
            return
        target = (static_root / normalized).resolve()
        if not str(target).startswith(str(static_root)) or not target.is_file():
            self._send_error_json(HTTPStatus.NOT_FOUND, "Static asset not found.")
            return
        ctype, _ = mimetypes.guess_type(str(target))
        if ctype is None:
            ctype = "application/octet-stream"
        self._send_bytes(
            HTTPStatus.OK,
            target.read_bytes(),
            ctype,
            [("Cache-Control", "public, max-age=300")],
        )


def create_server(config: Config) -> ThreadingHTTPServer:
    """Create and bind the ThreadingHTTPServer instance."""
    db = Database(config.db_path, config.secret_key)
    app = MDPasteApp(config=config, db=db)

    class ConfiguredHTTPServer(ThreadingHTTPServer):
        allow_reuse_address = True
        daemon_threads = True

    server = ConfiguredHTTPServer((config.host, config.port), MDPasteHandler)
    server.app = app  # type: ignore[attr-defined]
    return server
