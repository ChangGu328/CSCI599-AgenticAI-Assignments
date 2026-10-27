"""Parsing Tavily tool results and classifying MCP failures without raw messages."""

from __future__ import annotations

import json

import httpx
from langchain_core.messages import ToolMessage
from langchain_core.tools import ToolException

from src.mcp import classify_mcp_error, parse_results

TEXT_LAYOUT = """Detailed Results:

Title: Python 3.14 released
URL: https://www.python.org/downloads/release/python-3140/
Content: Python 3.14.0 is the newest major release.
It brings free threading.

Title: What's new
URL: https://docs.python.org/3.14/whatsnew/3.14.html
Content: Summary of changes.
"""


def message(content: object, artifact: object = None) -> ToolMessage:
    return ToolMessage(content=content, tool_call_id="1", artifact=artifact)  # type: ignore[arg-type]


def test_text_layout() -> None:
    results = parse_results(message([{"type": "text", "text": TEXT_LAYOUT}]))
    assert [r.url for r in results] == [
        "https://www.python.org/downloads/release/python-3140/",
        "https://docs.python.org/3.14/whatsnew/3.14.html",
    ]
    assert results[0].title == "Python 3.14 released"
    assert "free threading" in results[0].content


def test_json_and_structured_content() -> None:
    payload = {
        "results": [{"title": "T", "url": "https://x.example", "content": "C", "score": 0.9}]
    }
    assert parse_results(message(json.dumps(payload)))[0].score == 0.9
    structured = {"structured_content": {"result": json.dumps(payload)}}
    assert parse_results(message([], structured))[0].url == "https://x.example"
    extract = {"results": [{"url": "https://y.example", "raw_content": "R" * 50_000}]}
    page = parse_results(message(json.dumps(extract)), limit=30_000)[0]
    assert page.content.startswith("R" * 100) and "characters not shown" in page.content


def test_unstructured_text_becomes_one_result() -> None:
    results = parse_results(message("Some plain text answer."))
    assert len(results) == 1 and results[0].url == "" and results[0].content


def test_classification_uses_only_type_and_status() -> None:
    request = httpx.Request("POST", "https://mcp.tavily.com/mcp/?tavilyApiKey=secret")
    for code, kind in [(401, "auth"), (403, "auth"), (429, "rate_limit"), (503, "server_error")]:
        response = httpx.Response(code, request=request)
        error = httpx.HTTPStatusError(
            f"error for {request.url}", request=request, response=response
        )
        found, detail = classify_mcp_error(ExceptionGroup("group", [error]))
        assert found == kind and "secret" not in detail
    found, detail = classify_mcp_error(httpx.ConnectError("refused", request=request))
    assert found == "connection" and "secret" not in detail
    assert classify_mcp_error(TimeoutError())[0] == "timeout"
    assert classify_mcp_error(ToolException("bad"))[0] == "tool_error"
    assert classify_mcp_error(RuntimeError("secret"))[1] == "Tavily call failed (RuntimeError)."
