"""The labeled UI doubles harness (`tests/app/serve_ui_doubles.py`) reports the truth in
/health (audit G73): its keyword-embedding double is the configured query embedder, so
the corpus index is not shown as degraded on the no-credential page."""

from __future__ import annotations

import time

import serve_ui_doubles
from fastapi.testclient import TestClient


def test_the_doubles_health_reports_the_index_as_working() -> None:
    app, _server = serve_ui_doubles.build(word_delay=0.0)
    with TestClient(app) as client:
        index: dict[str, object] = {}
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            body = client.get("/health").json()
            index = body["components"]["vector_index"]
            if index.get("opened") == "ok":
                break
            time.sleep(0.1)
    assert index["opened"] == "ok"
    assert index["query_embeddings_configured"] is True
    assert index["status"] == "ok", index
