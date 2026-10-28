"""M5 app behavior: input validation (T-UI-07 server side), health and startup that
never fail (REL-01, T-MCP-04 M5 part), the chunk viewer, and the static page
contract (T-UI-01). The graph runs over M4's LABELED TEST DOUBLES."""

from __future__ import annotations

import asyncio
import re
import time
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from test_api_doubles import (
    api_world,
    corpus_scenario,
    post_chat,
)
from test_graph_doubles import SENTINEL, fake_settings, route, unreachable_factory

from src.api.app import STATIC_DIR, create_app
from src.api.runtime import LoadedSettings, Runtime, RuntimeHolder, load_settings
from src.api.schemas import MAX_QUERY_CHARS
from src.api.sse import parse
from src.config import ASSIGNMENT_ROOT, Settings

# ------------------------------------------------------------------ validation


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("body", "fragment"),
    [
        ({"query": ""}, "message is empty"),
        ({"query": "   \n\t "}, "message is empty"),
        ({"query": "x" * (MAX_QUERY_CHARS + 1)}, "the limit is 8,000"),
        ({}, "'query' is required"),
        ({"query": 42}, "wrong type"),
        ({"query": "hi", "session_id": "bad id!"}, "session_id must be"),
        ({"query": "hi", "session_id": "short"}, "session_id must be"),
    ],
)
async def test_invalid_requests_get_a_clear_422_message(
    tmp_path: Path, body: dict[str, Any], fragment: str
) -> None:
    api = api_world(tmp_path, corpus_scenario())
    response, _ = await post_chat(api.app, body)
    assert response.status_code == 422
    payload = response.json()
    assert payload["error"] == "invalid_request"
    assert fragment in payload["message"]
    assert "input" not in str(payload)  # the rejected input is never echoed back
    assert api.scenario.calls == []  # no model was called


@pytest.mark.asyncio
async def test_a_body_that_is_not_json_gets_a_clear_message(tmp_path: Path) -> None:
    api = api_world(tmp_path, corpus_scenario())
    transport = httpx.ASGITransport(app=api.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://api.test") as client:
        response = await client.post(
            "/api/chat", content=b"{not json", headers={"Content-Type": "application/json"}
        )
    assert response.status_code == 422
    assert response.json()["message"] == "The request body is not valid JSON."


@pytest.mark.asyncio
async def test_a_query_at_the_limit_is_accepted(tmp_path: Path) -> None:
    api = api_world(tmp_path, corpus_scenario())
    async with api.running():
        response, frames = await post_chat(api.app, {"query": "y" * MAX_QUERY_CHARS})
    assert response.status_code == 200 and frames[-1][0] == "done"


# ------------------------------------------------------------------ health and startup


def test_health_is_200_and_reports_every_component(tmp_path: Path) -> None:
    api = api_world(tmp_path, corpus_scenario())
    with TestClient(api.app) as client:
        response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] in {"ok", "degraded"}
    assert {
        "configuration",
        "graph",
        "providers",
        "vector_index",
        "metadata_db",
        "tavily_mcp",
        "conversation_memory",
    } <= body["components"].keys()
    memory = body["components"]["conversation_memory"]
    assert memory["backend"] == "memory" and memory["durable"] is False
    assert response.headers["cache-control"] == "no-store"


def test_the_app_starts_with_no_configuration_at_all() -> None:
    """Defaults only: no key, no index directory; every route still answers."""
    loaded = LoadedSettings(
        Settings.model_construct(chroma_persist_dir=Path("/nonexistent/a2-index"))
    )
    app = create_app(loaded=loaded, warm_up=True)
    with TestClient(app) as client:
        health = client.get("/health")
        page = client.get("/")
        chat = client.post("/api/chat", json={"query": "Hello there"})
    assert health.status_code == 200
    body = health.json()
    assert body["status"] == "degraded"
    components = body["components"]
    assert components["providers"]["status"] == "degraded"
    assert components["tavily_mcp"]["status"] == "degraded"
    assert components["tavily_mcp"]["state"] == "not_configured"
    assert components["vector_index"]["status"] == "degraded"
    assert page.status_code == 200
    frames = parse(chat.text)
    assert frames[-1][0] == "done"
    assert any(event == "token" for event, _ in frames)  # the fallback answer streams


def test_a_runtime_that_cannot_be_built_degrades_instead_of_stopping(tmp_path: Path) -> None:
    def broken(_: LoadedSettings) -> Runtime:
        raise OSError("disk unavailable")

    app = create_app(loaded=LoadedSettings(fake_settings()), runtime_factory=broken)
    with TestClient(app) as client:
        health = client.get("/health")
        chat = client.post("/api/chat", json={"query": "Hello there"})
        page = client.get("/")
    assert health.status_code == 200
    graph = health.json()["components"]["graph"]
    assert graph["status"] == "degraded" and "OSError" in graph["detail"]
    assert "disk unavailable" not in health.text
    frames = parse(chat.text)
    assert [event for event, _ in frames] == ["error", "done"]
    assert frames[0][1]["code"] == "service_unavailable"
    assert page.status_code == 200


def test_the_runtime_holder_retries_after_a_failure() -> None:
    attempts: list[int] = []

    def flaky() -> Any:
        attempts.append(1)
        if len(attempts) == 1:
            raise RuntimeError("first try fails")
        return "runtime"

    holder = RuntimeHolder(flaky)
    assert holder.get() is None and holder.error == "RuntimeError"
    assert holder.get() == "runtime" and holder.error is None


def test_invalid_settings_fall_back_per_field_and_keep_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TURN_DEADLINE_SECONDS", "not-a-number")
    monkeypatch.setenv("GRAPH_HOP_LIMIT", "-3")
    monkeypatch.setenv("TAVILY_API_KEY", SENTINEL)
    loaded = load_settings(lambda **kw: Settings(_env_file=None, **kw))  # type: ignore[call-arg]
    assert loaded.rejected == ["graph_hop_limit", "turn_deadline_seconds"]
    assert not loaded.defaults_only
    assert loaded.settings.turn_deadline_seconds == 240.0
    assert loaded.settings.graph_hop_limit == 6
    assert loaded.settings.tavily_api_key == SecretStr(SENTINEL)
    app = create_app(loaded=loaded, warm_up=False)
    with TestClient(app) as client:
        body = client.get("/health").json()
    configuration = body["components"]["configuration"]
    assert configuration["status"] == "degraded"
    assert configuration["rejected"] == ["graph_hop_limit", "turn_deadline_seconds"]
    assert SENTINEL not in str(body) and "not-a-number" not in str(body)


def test_turn_bounds_that_do_not_fit_fall_back_together(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_ATTEMPT_TIMEOUT_SECONDS", "170")
    loaded = load_settings(lambda **kw: Settings(_env_file=None, **kw))  # type: ignore[call-arg]
    assert set(loaded.rejected) == {
        "finalize_reserve_seconds",
        "llm_attempt_timeout_seconds",
        "turn_deadline_seconds",
    }
    assert loaded.settings.llm_attempt_timeout_seconds == 45.0


def test_an_unreadable_environment_falls_back_to_defaults_only() -> None:
    def unreadable(**_: Any) -> Settings:
        raise PermissionError("cannot read .env")

    loaded = load_settings(unreadable)
    assert loaded.defaults_only
    assert loaded.settings.openai_api_key is None


@pytest.mark.asyncio
async def test_warm_up_with_tavily_unreachable_reports_degraded_with_200(tmp_path: Path) -> None:
    """T-MCP-04 (M5 part, in process): startup succeeds, and after the warm-up's
    failed discovery `/health` reports Tavily degraded with HTTP 200."""
    api = api_world(tmp_path, corpus_scenario(), warm_up=True, http_factory=unreachable_factory)
    with TestClient(api.app) as client:
        for _ in range(200):
            body = client.get("/health").json()
            if body["warmup"].get("state") == "finished":
                break
            time.sleep(0.02)
        response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["warmup"]["tavily_mcp"].startswith("failed")
    tavily = body["components"]["tavily_mcp"]
    # A failed background discovery degrades Tavily without opening the retry window,
    # so the first request discovers again (rubric audit G40, ADR 0044).
    assert tavily["status"] == "degraded" and tavily["state"] == "degraded"
    assert tavily["retry_in_seconds"] == 0
    assert body["status"] == "degraded"
    assert tavily["endpoint"] == "http://fake-tavily.test/mcp/"
    assert SENTINEL not in response.text


def test_shutdown_cancels_a_warm_up_that_hangs(tmp_path: Path) -> None:
    api = api_world(tmp_path, corpus_scenario(), warm_up=True)

    async def hang(*args: Any, **kwargs: Any) -> Any:
        await asyncio.sleep(3600)

    api.world.deps.tools.tavily.discover = hang  # type: ignore[method-assign]
    with TestClient(api.app) as client:
        assert client.get("/health").json()["warmup"]["state"] == "running"
    # Leaving the context ran the lifespan shutdown without raising or hanging.


# ------------------------------------------------------------------ chunk viewer


@pytest.mark.asyncio
async def test_the_chunk_route_returns_the_cited_chunk_text(tmp_path: Path) -> None:
    api = api_world(tmp_path, corpus_scenario())
    transport = httpx.ASGITransport(app=api.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://api.test") as client:
        found = await client.get("/api/chunks/pep-0001%23s02-c01")
        unknown = await client.get("/api/chunks/pep-0999%23s01-c01")
        malformed = await client.get("/api/chunks/drop%20table")
    assert found.status_code == 200
    body = found.json()
    assert body["chunk_id"] == "pep-0001#s02-c01" and body["pep_number"] == 1
    assert body["text"] and body["url"].startswith("https://peps.python.org/")
    assert unknown.status_code == 404 and malformed.status_code == 404


def test_the_chunk_route_degrades_when_the_index_is_missing() -> None:
    loaded = LoadedSettings(Settings.model_construct(chroma_persist_dir=Path("/nonexistent/a2")))
    with TestClient(create_app(loaded=loaded, warm_up=False)) as client:
        response = client.get("/api/chunks/pep-0001%23s01-c01")
    assert response.status_code == 503
    assert "index is unavailable" in response.json()["message"]


# ------------------------------------------------------------------ static page (T-UI-01)

FRAMEWORK_PATTERNS = [
    r"\breact\b",
    r"\bvue\b",
    r"\bangular\b",
    r"\bsvelte\b",
    r"\bjquery\b",
    r"\bhtmx\b",
    r"\bimport\s+[\w{*]",
    r"\brequire\(",
    r"\bEventSource\b(?!`)",
]


def static_text(name: str) -> str:
    return (STATIC_DIR / name).read_text(encoding="utf-8")


# T-UI-01's intent, "nothing from another origin", checked precisely (option A, approved by
# the coordinator on 2026-10-28; ADR 0049 section 7). It replaced a blanket "no http(s)
# text anywhere in index.html", which the Summary-URL example's label (G70) cannot meet.
# The only http(s) text index.html may hold is in this list, as an example button's label.
EXAMPLE_URLS = ["https://docs.python.org/3/tutorial/venv.html"]
URL_ATTRIBUTES = {"src", "href", "action", "formaction", "srcset", "poster", "data"}
OTHER_ORIGIN = re.compile(r"(?:^|[\s,])(?:[a-z][a-z0-9+.-]*:)?//", re.IGNORECASE)
HTTP_TEXT = re.compile(r"https?://[^\s<>\"']*", re.IGNORECASE)
CSS_OTHER_ORIGIN = re.compile(r"@import|url\(\s*[\"']?\s*(?:[a-z][a-z0-9+.-]*:)?//", re.IGNORECASE)


class PageScan(HTMLParser):
    """Every way index.html could load or link something from another origin, and the
    http(s) texts that are example-button labels."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.problems: list[str] = []
        self.example_urls: list[str] = []
        self.example_depth = 0
        self.in_style = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {name: value or "" for name, value in attrs}
        if tag == "base":
            self.problems.append("a <base> element")
        if tag == "meta" and values.get("http-equiv", "").lower() == "refresh":
            self.problems.append("a <meta http-equiv=refresh>")
        for name, value in values.items():
            if name in URL_ATTRIBUTES and OTHER_ORIGIN.search(value.strip()):
                self.problems.append(f"<{tag} {name}> to another origin")
            elif name == "style" and "url(" in value.lower():
                self.problems.append(f"<{tag} style> with url()")
            elif HTTP_TEXT.search(value):
                self.problems.append(f"an http(s) URL in <{tag} {name}>")
        if tag == "style":
            self.in_style = True
        classes = values.get("class", "").split()
        if tag == "button" and "example" in classes:
            self.example_depth += 1

    def handle_endtag(self, tag: str) -> None:
        if tag == "style":
            self.in_style = False
        if tag == "button" and self.example_depth:
            self.example_depth -= 1

    def handle_data(self, data: str) -> None:
        if self.in_style and CSS_OTHER_ORIGIN.search(data):
            self.problems.append("an inline <style> that imports or loads from another origin")
        for url in HTTP_TEXT.findall(data):
            if self.example_depth:
                self.example_urls.append(url)
            else:
                self.problems.append(f"an http(s) URL outside an example label: {url}")

    def handle_comment(self, data: str) -> None:
        if HTTP_TEXT.search(data):
            self.problems.append("an http(s) URL in a comment")


def page_code() -> str:
    """app.js without its comment lines."""
    script = static_text("app.js")
    return "\n".join(line for line in script.splitlines() if not line.lstrip().startswith("//"))


def other_origin_problems(html: str, css: str, code: str) -> list[str]:
    """Why the page could reach another origin, or [] when it cannot."""
    scan = PageScan()
    scan.feed(html)
    scan.close()
    problems = list(scan.problems)
    if scan.example_urls != EXAMPLE_URLS:
        problems.append(f"example-label URLs {scan.example_urls} are not {EXAMPLE_URLS}")
    if len(HTTP_TEXT.findall(html)) != len(scan.example_urls):
        problems.append("an http(s) URL the scan did not place in an example label")
    if CSS_OTHER_ORIGIN.search(css):
        problems.append("styles.css imports or loads from another origin")
    if "http://" in code or "https://" in code:
        problems.append("app.js code names an http(s) URL")
    return problems


def test_the_page_is_three_vanilla_static_files_with_no_build_output() -> None:
    assert sorted(p.name for p in STATIC_DIR.iterdir()) == ["app.js", "index.html", "styles.css"]
    for forbidden in ("node_modules", "package.json", "package-lock.json", "dist", "build"):
        assert not (ASSIGNMENT_ROOT / forbidden).exists()
        assert not (STATIC_DIR / forbidden).exists()
    code = page_code()
    for pattern in FRAMEWORK_PATTERNS:
        assert not re.search(pattern, code, re.IGNORECASE), pattern
    html = static_text("index.html")
    # Only the two local assets are loaded; nothing from another origin.
    assert re.findall(r'<script[^>]*src="([^"]+)"', html) == ["static/app.js"]
    assert re.findall(r'<link[^>]*rel="stylesheet"[^>]*href="([^"]+)"', html) == [
        "static/styles.css"
    ]
    # Nothing from another origin: no loading or linking attribute, <base>, refresh,
    # style url() or @import reaches one, app.js code names no http(s) URL, and the only
    # http(s) text is the label of an example button (EXAMPLE_URLS).
    assert other_origin_problems(html, static_text("styles.css"), code) == []


ORIGIN_MUTATIONS = {
    # The four the coordinator named (a to d), then the other ways in.
    "a_script_src": ("html", '<script src="https://example.com/x.js"></script>'),
    "b_link_stylesheet": ("html", '<link rel="stylesheet" href="https://example.com/x.css">'),
    "c_img_src": ("html", '<img src="http://example.com/x.png" alt="">'),
    "d_url_in_other_element": ("html", "<p>See https://example.com/ for more.</p>"),
    "protocol_relative_script": ("html", '<script src="//cdn.example.com/x.js"></script>'),
    "base": ("html", '<base href="https://example.com/">'),
    "meta_refresh": ("html", '<meta http-equiv="refresh" content="0; url=https://example.com/">'),
    "form_action": ("html", '<form action="https://example.com/post"></form>'),
    "button_formaction": ("html", '<button formaction="https://example.com/">Go</button>'),
    "img_srcset": ("html", '<img srcset="a.png 1x, https://example.com/b.png 2x" alt="">'),
    "video_poster": ("html", '<video poster="https://example.com/p.png"></video>'),
    "object_data": ("html", '<object data="https://example.com/x.svg"></object>'),
    "style_attribute_url": ("html", '<div style="background: url(/x.png)"></div>'),
    "inline_style_import": ("html", '<style>@import url("https://example.com/x.css");</style>'),
    "url_in_comment": ("html", "<!-- https://example.com/ -->"),
    "url_in_data_attribute": ("html", '<span data-src="https://example.com/x"></span>'),
    "second_example_url": (
        "html",
        '<button type="button" class="example">Summarize https://example.com/</button>',
    ),
    "css_import": ("css", "@import url('https://example.com/x.css');"),
    "css_url": ("css", ".x { background: url(https://example.com/x.png); }"),
    "css_protocol_relative_url": ("css", ".x { background: url(//cdn.example.com/x.png); }"),
    "app_js_fetch": ("code", 'fetch("https://example.com/x");'),
}


@pytest.mark.parametrize("name", list(ORIGIN_MUTATIONS))
def test_the_other_origin_check_fails_on_each_way_to_another_origin(name: str) -> None:
    """Mutation proof for the refined T-UI-01 check: each change that would load, link, or
    show a URL from another origin, added to today's page, makes the check fail."""
    where, snippet = ORIGIN_MUTATIONS[name]
    html, css, code = static_text("index.html"), static_text("styles.css"), page_code()
    assert other_origin_problems(html, css, code) == []  # today's page passes
    if where == "html":
        assert html.count("</body>") == 1
        html = html.replace("</body>", f"{snippet}\n</body>")
    elif where == "css":
        css += f"\n{snippet}\n"
    else:
        code += f"\n{snippet}\n"
    assert other_origin_problems(html, css, code) != []


def test_the_script_reads_the_post_stream_with_fetch_and_relative_urls() -> None:
    script = static_text("app.js")
    assert 'const CHAT_URL = "api/chat";' in script
    assert 'method: "POST"' in script and "session_id: state.sessionId" in script
    assert ".getReader()" in script and "new TextDecoder" in script
    assert "new EventSource" not in script
    for frame in ("token", "trace", "citation", "error", "done"):
        assert f'case "{frame}"' in script
    for badge in ("agent_route", "llm_route", "rag_retrieval", "mcp_tool_call"):
        assert f".badge-{badge}" in static_text("styles.css")
    # Untrusted text never becomes HTML.
    assert "innerHTML" not in script and "insertAdjacentHTML" not in script
    assert "document.write" not in script


def test_fastapi_serves_the_page_and_its_assets(tmp_path: Path) -> None:
    api = api_world(tmp_path, corpus_scenario())
    with TestClient(api.app) as client:
        page = client.get("/")
        script = client.get("/static/app.js")
        styles = client.get("/static/styles.css")
        missing = client.get("/static/nothing.js")
    assert page.status_code == 200 and page.headers["content-type"].startswith("text/html")
    assert "default-src 'self'" in page.headers["content-security-policy"]
    assert script.status_code == 200 and "javascript" in script.headers["content-type"]
    assert styles.status_code == 200 and styles.headers["content-type"].startswith("text/css")
    assert script.headers["cache-control"] == "no-cache"
    assert missing.status_code == 404


def test_a_build_without_the_page_still_serves_the_api(tmp_path: Path) -> None:
    app = create_app(
        loaded=LoadedSettings(fake_settings()), static_dir=tmp_path / "none", warm_up=False
    )
    with TestClient(app) as client:
        assert client.get("/").status_code == 503
        assert client.get("/health").status_code == 200


# ------------------------------------------------------------------ sessions (GT-13)


@pytest.mark.asyncio
async def test_a_new_session_after_reset_sees_none_of_the_old_conversation(
    tmp_path: Path,
) -> None:
    """The page's Reset sends a new session_id; the server keeps sessions apart, and the
    same session continues its own conversation."""
    scenario = corpus_scenario()
    scenario.scripts["supervisor"] = [route("finish", reason="direct reply")]
    scenario.scripts["finalize"] = ["Noted."]
    api = api_world(tmp_path, scenario)
    old, new = "session-before-reset", "session-after-reset"
    await post_chat(api.app, {"query": "My project codename is BLUEHERON.", "session_id": old})
    await post_chat(api.app, {"query": "What is my project codename?", "session_id": old})
    await post_chat(api.app, {"query": "What is my project codename?", "session_id": new})
    prompts = ["\n".join(str(m.content) for m in call) for call in scenario.seen["finalize"]]
    assert "BLUEHERON" in prompts[1]  # the same session remembers its first turn
    assert "BLUEHERON" not in prompts[2]  # the new session does not
    assert "Earlier conversation:\n(none)" in prompts[2]
