#!/usr/bin/env python3
"""Main entrypoint for md.paste."""

from __future__ import annotations

import signal
import sys
from pathlib import Path

from mdpaste.config import Config
from mdpaste.server import create_server


def main() -> int:
    base_dir = Path(__file__).resolve().parent
    config = Config.from_env(base_dir=base_dir)
    server = create_server(config)

    def _shutdown(signum: int, _frame: object) -> None:
        print(f"\n[md.paste] Received signal {signum}, shutting down...", flush=True)
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)

    print(
        f"[md.paste] Listening on http://{config.host}:{config.port} "
        f"(db={config.db_path})",
        flush=True,
    )
    try:
        server.serve_forever()
    except (KeyboardInterrupt, SystemExit):
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
