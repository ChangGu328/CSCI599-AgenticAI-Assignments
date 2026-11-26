"""Runs the gate service: `python -m gate` (PYTHONPATH=src), on 0.0.0.0 and the port in PORT."""

from __future__ import annotations

import os

from servicekit.serving import serve

from .app import create_app

if __name__ == "__main__":
    raw = os.environ.get("PORT", "8080")
    port = int(raw) if raw.isdigit() else 8080
    # On SIGTERM the running requests drain within the graceful timeout and the process leaves with code 0
    # (servicekit.serving).
    serve(create_app(), port)
