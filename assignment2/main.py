"""Assignment 2 entry point: `uvicorn main:app` (handout Section 4.2).

`app` serves the chat page at `/`, streams answers from `POST /api/chat` as
Server-Sent Events, and reports per-dependency status at `/health`. Creating it
makes no network call and never fails because a dependency is missing.

Local run, from this directory:

    uv run --frozen uvicorn main:app --host 127.0.0.1 --port 8080

`python main.py` does the same. It reads `PORT` (Cloud Run sets it) and `HOST`. It
binds `HOST` when that is set; otherwise `0.0.0.0` on Cloud Run (where `K_SERVICE`
is set), as a container must, and `127.0.0.1` everywhere else, so a shell that
happens to export `PORT` never opens the API to the network. Binding `0.0.0.0` prints
a notice. An empty `PORT` counts as unset (8080); an invalid one falls back to 8080
with a warning instead of stopping the app.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping

from src.api.app import create_app

app = create_app()
DEFAULT_PORT = 8080


def server_address(environ: Mapping[str, str]) -> tuple[str, int]:
    """The host and port `python main.py` binds; never raises."""
    raw = (environ.get("PORT") or "").strip()
    port = DEFAULT_PORT
    if raw:
        try:
            port = int(raw)
        except ValueError:
            port = 0
        if not 0 < port < 65536:
            print(f"PORT is not a valid port number; using {DEFAULT_PORT}.", file=sys.stderr)
            port = DEFAULT_PORT
    host = (environ.get("HOST") or "").strip()
    if not host:
        host = "0.0.0.0" if (environ.get("K_SERVICE") or "").strip() else "127.0.0.1"
    if host == "0.0.0.0":
        print("Binding 0.0.0.0: the app is reachable from other hosts.", file=sys.stderr)
    return host, port


if __name__ == "__main__":
    import uvicorn

    host, port = server_address(os.environ)
    uvicorn.run(app, host=host, port=port)
