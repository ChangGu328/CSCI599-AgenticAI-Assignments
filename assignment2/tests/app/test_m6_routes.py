"""M6 route fixes (ADR 0040): `/index.html` opens the page (final-review R27, T-UI-01)."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
from test_api_doubles import api_world, corpus_scenario


def test_index_html_in_any_case_redirects_to_the_page(tmp_path: Path) -> None:
    api = api_world(tmp_path, corpus_scenario())
    with TestClient(api.app) as client:
        for path in ("/index.html", "/Index.html", "/INDEX.HTML"):
            for method in ("GET", "HEAD"):
                response = client.request(method, path, follow_redirects=False)
                assert response.status_code == 307, (method, path)
                assert response.headers["location"] == "./"
        followed = client.get("/index.html")
        assert followed.status_code == 200
        assert followed.headers["content-type"].startswith("text/html")
        assert str(followed.url).endswith("/")


def test_other_single_segment_paths_stay_not_found(tmp_path: Path) -> None:
    api = api_world(tmp_path, corpus_scenario())
    with TestClient(api.app) as client:
        for path in ("/index.htm", "/favicon.ico", "/nothing"):
            response = client.get(path, follow_redirects=False)
            assert response.status_code == 404, path
            assert response.json() == {"detail": "Not Found"}
        # The routes registered before the alias still answer as before.
        assert client.get("/health").status_code == 200
        assert client.get("/", follow_redirects=False).status_code == 200
        assert client.get("/openapi.json").status_code == 200
