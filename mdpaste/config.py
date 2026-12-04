"""Runtime configuration loaded from environment variables."""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from pathlib import Path


def _parse_bool(value: str | None, default: bool) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _parse_int(value: str | None, default: int) -> int:
    if value is None or not value.strip():
        return default
    try:
        return int(value)
    except ValueError:
        return default


def _load_or_create_secret(data_dir: Path) -> str:
    env_secret = os.environ.get("SECRET_KEY", "").strip()
    if env_secret:
        return env_secret
    data_dir.mkdir(parents=True, exist_ok=True)
    secret_file = data_dir / ".secret"
    if secret_file.exists():
        stored = secret_file.read_text(encoding="utf-8").strip()
        if stored:
            return stored
    generated = secrets.token_urlsafe(48)
    secret_file.write_text(generated, encoding="utf-8")
    try:
        os.chmod(secret_file, 0o600)
    except OSError:
        pass
    return generated


@dataclass(frozen=True)
class Config:
    host: str
    port: int
    data_dir: Path
    db_path: Path
    static_dir: Path
    secret_key: str
    max_paste_bytes: int
    allow_signups: bool
    site_title: str
    session_ttl_seconds: int = 30 * 24 * 3600

    @classmethod
    def from_env(cls, base_dir: Path | None = None) -> "Config":
        root = base_dir or Path(__file__).resolve().parent.parent
        data_dir = Path(os.environ.get("DATA_DIR", str(root / "data"))).resolve()
        db_path = Path(os.environ.get("DB_PATH", str(data_dir / "mdpaste.db"))).resolve()
        static_dir = Path(os.environ.get("STATIC_DIR", str(root / "static"))).resolve()
        port = _parse_int(
            os.environ.get("SERVER_PORT") or os.environ.get("PORT"),
            8080,
        )
        host = os.environ.get("HOST", "0.0.0.0")
        max_paste_bytes = _parse_int(os.environ.get("MAX_PASTE_BYTES"), 524288)
        allow_signups = _parse_bool(os.environ.get("ALLOW_SIGNUPS"), True)
        site_title = os.environ.get("SITE_TITLE", "md.paste").strip() or "md.paste"
        secret_key = _load_or_create_secret(data_dir)
        return cls(
            host=host,
            port=port,
            data_dir=data_dir,
            db_path=db_path,
            static_dir=static_dir,
            secret_key=secret_key,
            max_paste_bytes=max_paste_bytes,
            allow_signups=allow_signups,
            site_title=site_title,
        )
