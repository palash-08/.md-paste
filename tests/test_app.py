"""Unit and HTTP integration tests for md.paste."""

from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.cookiejar import CookieJar
from pathlib import Path

from mdpaste.config import Config
from mdpaste.db import ValidationError, natural_sort_key, validate_username
from mdpaste.server import create_server


class MDPasteTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        tmp_path = Path(self.tmp.name)
        repo_root = Path(__file__).resolve().parent.parent
        self.config = Config(
            host="127.0.0.1",
            port=0,
            data_dir=tmp_path,
            db_path=tmp_path / "test.db",
            static_dir=repo_root / "static",
            secret_key="test-secret-key",
            max_paste_bytes=16384,
            allow_signups=True,
            site_title="md.paste-test",
        )
        self.server = create_server(self.config)
        self.port = self.server.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def _opener(self) -> urllib.request.OpenerDirector:
        jar = CookieJar()
        return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

    def _request(
        self,
        opener: urllib.request.OpenerDirector,
        method: str,
        path: str,
        body: dict | str | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, str, dict]:
        req_headers = dict(headers or {})
        data: bytes | None = None
        if isinstance(body, dict):
            data = json.dumps(body).encode("utf-8")
            req_headers.setdefault("Content-Type", "application/json")
        elif isinstance(body, str):
            data = body.encode("utf-8")

        req = urllib.request.Request(
            f"{self.base_url}{path}",
            data=data,
            headers=req_headers,
            method=method,
        )
        try:
            with opener.open(req, timeout=5) as resp:
                raw = resp.read().decode("utf-8")
                parsed = json.loads(raw) if "application/json" in resp.headers.get("Content-Type", "") else {}
                return resp.status, raw, parsed
        except urllib.error.HTTPError as err:
            raw = err.read().decode("utf-8")
            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError:
                parsed = {}
            return err.code, raw, parsed

    def test_natural_sort_and_username_validation(self) -> None:
        files = ["0022.md", "0002.md", "10.md", "2.md", "0021.md"]
        ordered = sorted(files, key=natural_sort_key)
        self.assertEqual(ordered, ["0002.md", "2.md", "10.md", "0021.md", "0022.md"])

        with self.assertRaises(ValidationError):
            validate_username("api")
        with self.assertRaises(ValidationError):
            validate_username("login")
        self.assertEqual(validate_username("Palash_08"), "palash_08")

    def test_anonymous_paste_lifecycle(self) -> None:
        guest = self._opener()
        status, _, created = self._request(
            guest,
            "POST",
            "/api/pastes",
            {"content": "# Hello World\n\nSome markdown.", "expiry": "1d"},
        )
        self.assertEqual(status, 201)
        short_id = created["short_id"]
        del_token = created["delete_token"]
        self.assertEqual(created["title"], "Hello World")

        # Read JSON + Raw
        status, _, fetched = self._request(guest, "GET", f"/api/pastes/{short_id}")
        self.assertEqual(status, 200)
        self.assertIn("Some markdown.", fetched["content"])

        status, raw_text, _ = self._request(guest, "GET", f"/p/{short_id}/raw")
        self.assertEqual(status, 200)
        self.assertEqual(raw_text, "# Hello World\n\nSome markdown.")

        # Wrong delete token rejected
        status, _, _ = self._request(
            guest,
            "DELETE",
            f"/api/pastes/{short_id}",
            headers={"X-Delete-Token": "wrong"},
        )
        self.assertEqual(status, 403)

        # Valid delete token deletes paste
        status, _, _ = self._request(
            guest,
            "DELETE",
            f"/api/pastes/{short_id}",
            headers={"X-Delete-Token": del_token},
        )
        self.assertEqual(status, 200)

        status, _, _ = self._request(guest, "GET", f"/api/pastes/{short_id}")
        self.assertEqual(status, 404)

    def test_user_directories_sequential_navigation_and_visibility(self) -> None:
        owner = self._opener()
        visitor = self._opener()

        status, _, signup = self._request(
            owner,
            "POST",
            "/api/auth/signup",
            {"username": "palash", "password": "supersecret", "bio": "Notes"},
        )
        self.assertEqual(status, 201)
        api_token = signup["api_token"]
        self.assertTrue(api_token.startswith("mdp_"))

        # Batch upload 0021.md, 0022.md, 0023.md into notes/dsa
        status, _, batch = self._request(
            owner,
            "POST",
            "/api/notes/batch",
            {
                "folder_path": "notes/dsa",
                "visibility": "public",
                "files": [
                    {"filename": "0023.md", "content": "# Trees\nEnd."},
                    {"filename": "0021.md", "content": "# Arrays\nStart."},
                    {"filename": "0022.md", "content": "# Graphs\nMiddle."},
                ],
            },
        )
        self.assertEqual(status, 201)
        self.assertEqual(batch["count"], 3)

        # CLI raw PUT with Bearer token creates a private note in same folder
        status, _, priv = self._request(
            visitor,
            "PUT",
            "/api/note/palash/notes/dsa/0024-secret.md",
            body="# Secret\nPrivate note.",
            headers={
                "Authorization": f"Bearer {api_token}",
                "Content-Type": "text/markdown",
                "X-Note-Visibility": "private",
            },
        )
        self.assertEqual(status, 201)
        self.assertEqual(priv["visibility"], "private")

        # Visitor reading 0022.md sees Prev=0021.md and Next=0023.md (NOT 0024-secret.md!)
        status, _, res = self._request(
            visitor, "GET", "/api/resolve/palash/notes/dsa/0022.md"
        )
        self.assertEqual(status, 200)
        self.assertEqual(res["kind"], "note")
        self.assertEqual(res["note"]["prev"]["slug"], "0021.md")
        self.assertEqual(res["note"]["next"]["slug"], "0023.md")

        status, _, res_last_pub = self._request(
            visitor, "GET", "/api/resolve/palash/notes/dsa/0023.md"
        )
        self.assertEqual(status, 200)
        self.assertIsNone(res_last_pub["note"]["next"])

        # Owner reading 0023.md DOES see Next=0024-secret.md
        status, _, res_last_owner = self._request(
            owner, "GET", "/api/resolve/palash/notes/dsa/0023.md"
        )
        self.assertEqual(status, 200)
        self.assertEqual(res_last_owner["note"]["next"]["slug"], "0024-secret.md")

        # Visitor cannot read private note or its raw endpoint
        status, _, _ = self._request(
            visitor, "GET", "/api/note/palash/notes/dsa/0024-secret.md"
        )
        self.assertEqual(status, 403)
        status, _, _ = self._request(
            visitor, "GET", "/palash/notes/dsa/0024-secret.md/raw"
        )
        self.assertEqual(status, 403)

        # Directory listing sorts naturally and hides private notes from visitors
        status, _, tree = self._request(visitor, "GET", "/api/tree/palash/notes/dsa")
        self.assertEqual(status, 200)
        self.assertEqual(
            [f["slug"] for f in tree["files"]],
            ["0021.md", "0022.md", "0023.md"],
        )

    def test_security_limits_and_spa_shell(self) -> None:
        guest = self._opener()
        # Payload limit enforced
        oversized = "x" * 20000
        status, _, _ = self._request(guest, "POST", "/api/pastes", {"content": oversized})
        self.assertEqual(status, 413)

        # Path traversal rejected
        owner = self._opener()
        self._request(
            owner,
            "POST",
            "/api/auth/signup",
            {"username": "alice", "password": "password123"},
        )
        status, _, _ = self._request(
            owner,
            "PUT",
            "/api/note/alice/../etc/passwd",
            {"content": "nope"},
        )
        self.assertEqual(status, 400)

        # SPA HTML served on root and health returns ok
        status, html, _ = self._request(guest, "GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("md.paste", html)

        status, _, health = self._request(guest, "GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertEqual(health["status"], "ok")

    def test_raw_download_headers(self) -> None:
        owner = self._opener()
        self._request(
            owner,
            "POST",
            "/api/auth/signup",
            {"username": "palash", "password": "supersecret"},
        )
        self._request(
            owner,
            "PUT",
            "/api/note/palash/0021.md",
            {"content": "# Note 21\nHello", "visibility": "public"},
        )
        self._request(
            owner,
            "PUT",
            "/api/note/palash/readme-slug",
            {"content": "# Readme\nBody", "visibility": "public"},
        )
        _, _, paste = self._request(
            owner,
            "POST",
            "/api/pastes",
            {"content": "# Quick paste"},
        )

        # Normal raw has no Content-Disposition
        with owner.open(f"{self.base_url}/palash/0021.md/raw", timeout=5) as resp:
            self.assertIsNone(resp.headers.get("Content-Disposition"))

        # ?download=1 sets attachment filename matching .md slug
        with owner.open(f"{self.base_url}/palash/0021.md/raw?download=1", timeout=5) as resp:
            self.assertEqual(
                resp.headers.get("Content-Disposition"),
                'attachment; filename="0021.md"',
            )
            self.assertEqual(resp.read().decode("utf-8"), "# Note 21\nHello")

        # ?download=1 appends .md when slug lacks an extension
        with owner.open(f"{self.base_url}/palash/readme-slug/raw?download=1", timeout=5) as resp:
            self.assertEqual(
                resp.headers.get("Content-Disposition"),
                'attachment; filename="readme-slug.md"',
            )

        # ?download=1 works for anonymous pastes
        short_id = paste["short_id"]
        with owner.open(f"{self.base_url}/p/{short_id}/raw?download=1", timeout=5) as resp:
            self.assertEqual(
                resp.headers.get("Content-Disposition"),
                f'attachment; filename="{short_id}.md"',
            )


if __name__ == "__main__":
    unittest.main()
