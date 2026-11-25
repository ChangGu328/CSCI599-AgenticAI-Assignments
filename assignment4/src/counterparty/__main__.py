"""Runs the counterparty service: `python -m counterparty` (PYTHONPATH=src), on 0.0.0.0 and the port in PORT."""

from __future__ import annotations

import os

import uvicorn

from .app import create_app

if __name__ == "__main__":
    raw = os.environ.get("PORT", "8080")
    port = int(raw) if raw.isdigit() else 8080
    # uvicorn stops on SIGTERM after in-flight requests finish, within the graceful timeout.
    uvicorn.run(create_app(), host="0.0.0.0", port=port, timeout_graceful_shutdown=8, log_level="info")
