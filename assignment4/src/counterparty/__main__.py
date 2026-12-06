"""Runs the counterparty service: `python -m counterparty` (PYTHONPATH=src), on 0.0.0.0 and the port in PORT.

Before it serves, the log redaction is installed for the process and the pages and error answers are redacted
(counterparty.redaction.harden; check T-SAFE-06); the handlers that uvicorn configures get the redacting filter
once they exist.
"""

from __future__ import annotations

import os
import sys

import uvicorn

from .app import create_app
from .redaction import harden, install_log_redaction

if __name__ == "__main__":
    raw = os.environ.get("PORT", "8080")
    port = int(raw) if raw.isdigit() else 8080
    # uvicorn stops on SIGTERM after in-flight requests finish, within the graceful timeout.
    config = uvicorn.Config(
        harden(create_app(), os.environ), host="0.0.0.0", port=port, timeout_graceful_shutdown=8, log_level="info"
    )
    install_log_redaction(os.environ)
    server = uvicorn.Server(config)
    server.run()
    if not server.started:
        sys.exit(3)  # uvicorn.run's exit code when the server cannot start
