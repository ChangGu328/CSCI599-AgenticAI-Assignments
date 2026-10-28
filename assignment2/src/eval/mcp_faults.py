"""Live T-MCP-04 fault cases for M6 (ADR 0029 decision 1; owner budget 2026-10-27T23:33:27Z).

    uv run --frozen python -m src.eval.mcp_faults --plan
    uv run --frozen python -m src.eval.mcp_faults --online --env-file <.env> \
        --max-usd 0.40 --report <fresh evidence path>

Three cases, each one full graph turn with the real providers, index, and Tavily,
followed by a `dependency_status` reading:

1. `call_502`: a loopback fault proxy passes Tavily's discovery (`initialize`,
   `tools/list`) through to the real server, then answers every `tools/call` with
   HTTP 502 without forwarding it (no Tavily credit).
2. `call_dropped`: the same proxy forwards `tools/call` to the real server and cuts
   the response after its headers (about one Tavily credit per call).
3. `unreachable`: the Tavily endpoint is a closed loopback port, so discovery cannot
   connect.

Each turn must still complete with an answer whose Notes name the failed web search,
and `dependency_status` must report Tavily degraded. The proxy keeps no log and never
prints a URL: the key travels only in the query string it forwards. Before each turn
the spend so far plus `TURN_ESTIMATE_USD` must fit `--max-usd`.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from src.config import ASSIGNMENT_ROOT, Settings
from src.graph.live_check import ascii_value
from src.telemetry.redaction import Redactor, quiet_http_loggers, secrets_from

UPSTREAM: Final = "https://mcp.tavily.com/mcp/"
CLOSED_PORT_URL: Final = "http://127.0.0.1:9/mcp/"
TURN_ESTIMATE_USD: Final = 0.12
HARD_LIMIT_USD: Final = 0.40
QUERY: Final = (
    "Search the web: what Python release news was published in the last week? "
    "Cite the pages you used."
)
CASES: Final = ("call_502", "call_dropped", "unreachable")
HOP_HEADERS: Final = frozenset(
    {"host", "content-length", "transfer-encoding", "connection", "keep-alive", "accept-encoding"}
)


class FaultProxy:
    """An ASGI reverse proxy to the MCP server that fails `tools/call` on purpose."""

    def __init__(self, upstream: str, mode: str, transport: Any = None) -> None:
        self.upstream = upstream.rstrip("/") + "/"
        self.mode = mode
        self.transport = transport
        self.methods: list[str] = []
        self.forwarded_calls = 0

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        import httpx

        if scope["type"] != "http":
            return
        body = b""
        while True:
            message = await receive()
            body += message.get("body", b"")
            if not message.get("more_body"):
                break
        method = ""
        if scope["method"] == "POST":
            try:
                method = str(json.loads(body).get("method") or "")
            except (ValueError, AttributeError):
                method = ""
        self.methods.append(method or scope["method"])
        if method == "tools/call" and self.mode == "call_502":
            await send({"type": "http.response.start", "status": 502, "headers": []})
            await send({"type": "http.response.body", "body": b"bad gateway (scripted)"})
            return
        headers = [
            (k.decode(), v.decode())
            for k, v in scope["headers"]
            if k.decode().lower() not in HOP_HEADERS
        ]
        query = scope.get("query_string", b"").decode()
        url = self.upstream + ("?" + query if query else "")
        async with httpx.AsyncClient(transport=self.transport, timeout=60) as client:
            request = client.build_request(scope["method"], url, headers=headers, content=body)
            response = await client.send(request, stream=True)
            try:
                kept = [
                    (k.encode(), v.encode())
                    for k, v in response.headers.items()
                    if k.lower() not in HOP_HEADERS and k.lower() != "content-encoding"
                ]
                await send(
                    {"type": "http.response.start", "status": response.status_code, "headers": kept}
                )
                if method == "tools/call" and self.mode == "call_dropped":
                    self.forwarded_calls += 1
                    # Headers sent, body cut: the connection closes mid-response.
                    raise ConnectionResetError("scripted drop after the response headers")
                async for chunk in response.aiter_raw():
                    await send({"type": "http.response.body", "body": chunk, "more_body": True})
                await send({"type": "http.response.body", "body": b""})
            finally:
                await response.aclose()


@asynccontextmanager
async def serving(app: Any) -> AsyncIterator[str]:
    """`app` under uvicorn on 127.0.0.1 with no access log."""
    import socket

    import uvicorn

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = int(sock.getsockname()[1])
    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=port,
        log_level="critical",
        access_log=False,
        lifespan="off",
    )
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve())
    while not server.started:
        if task.done():
            raise RuntimeError("uvicorn did not start")
        await asyncio.sleep(0.05)
    try:
        yield f"http://127.0.0.1:{port}/mcp/"
    finally:
        server.should_exit = True
        await task


async def run_case(settings: Settings, mcp_url: str, session: str) -> dict[str, Any]:
    """One full graph turn against `mcp_url`, then a dependency_status reading."""
    from src.api.runtime import BoundedMemorySaver
    from src.graph import GraphDeps, build_graph, dependency_status, run_turn

    case_settings = settings.model_copy(update={"tavily_mcp_url": mcp_url})
    deps = GraphDeps.from_settings(case_settings)
    graph = build_graph(deps, checkpointer=BoundedMemorySaver())
    result = await run_turn(graph, deps, QUERY, session)
    tavily = dependency_status(deps)["components"]["tavily_mcp"]
    tool_events = [
        {k: e.get(k) for k in ("type", "agent", "tool", "status", "error_kind", "attempts")}
        for e in result.trace
        if e["type"] in ("mcp_discovery", "mcp_tool_call")
    ]
    cost = sum(float(e.get("total_cost_usd") or 0) for e in result.of_type("llm_call"))
    answer = result.answer
    return {
        "turn_status": (result.of_type("turn_end") or [{}])[0].get("status"),
        "answer_status": result.state.get("answer_status"),
        "answer": answer,
        "notes_name_the_web_failure": "Live web search" in answer and "Notes:" in answer,
        "tool_events": tool_events,
        "tavily_dependency_status": {
            k: tavily.get(k) for k in ("status", "state", "error_kind", "consecutive_failures")
        },
        "cost_usd": round(cost, 6),
    }


def _passed(case: str, record: dict[str, Any]) -> bool:
    events = record["tool_events"]
    discovered = any(e["type"] == "mcp_discovery" and e["status"] == "ok" for e in events)
    failed_call = any(
        e["type"] == "mcp_tool_call" and e["status"] in ("error", "unavailable", "timeout")
        for e in events
    )
    common = (
        record["turn_status"] == "completed"
        and bool(record["answer"].strip())
        and record["notes_name_the_web_failure"]
        and record["tavily_dependency_status"]["status"] == "degraded"
    )
    if case == "unreachable":
        return common and not discovered
    return common and discovered and failed_call


async def online_report(settings: Settings, max_usd: float) -> dict[str, Any]:
    quiet_http_loggers()  # the HTTP client would log request URLs, which carry the key
    redactor = Redactor(secrets_from(settings))
    commit = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=ASSIGNMENT_ROOT, capture_output=True, text=True
    ).stdout.strip()
    spent = 0.0
    cases: dict[str, Any] = {}
    skipped: list[str] = []
    for case in CASES:
        if spent + TURN_ESTIMATE_USD > max_usd:
            skipped.append(case)
            continue
        session = f"mcp-faults-{case.replace('_', '-')}-m6"
        if case == "unreachable":
            record = await run_case(settings, CLOSED_PORT_URL, session)
            record["proxy"] = None
        else:
            proxy = FaultProxy(UPSTREAM, case)
            async with serving(proxy) as url:
                record = await run_case(settings, url, session)
            record["proxy"] = {
                "methods_seen": proxy.methods,
                "forwarded_calls": proxy.forwarded_calls,
            }
        record["passed"] = _passed(case, record)
        spent += record["cost_usd"]
        cases[case] = record
    report = {
        "captured_at_utc": datetime.now(UTC).isoformat(),
        "check": "T-MCP-04 (M6 part, ADR 0029): live failure during tools/call after a successful "
        "discovery, and an unreachable host in a full graph turn with a dependency_status reading",
        "git_commit_at_start": commit,
        "query": QUERY,
        "max_usd": max_usd,
        "cases": cases,
        "skipped": skipped,
        "spend_usd": round(spent, 6),
        "tavily_calls_forwarded": sum(
            (c.get("proxy") or {}).get("forwarded_calls", 0) for c in cases.values()
        ),
        "passed": not skipped and all(c["passed"] for c in cases.values()),
    }
    redacted: dict[str, Any] = ascii_value(redactor.value(report))
    return redacted


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--plan", action="store_true", help="Print the plan; no calls.")
    mode.add_argument("--online", action="store_true", help="Run the three cases (paid).")
    parser.add_argument("--env-file")
    parser.add_argument("--max-usd", type=float, default=HARD_LIMIT_USD)
    parser.add_argument("--report")
    args = parser.parse_args(argv)
    if args.plan:
        print(
            json.dumps(
                {
                    "cases": list(CASES),
                    "turns": len(CASES),
                    "estimate_usd": round(len(CASES) * TURN_ESTIMATE_USD, 2),
                    "tavily_credits": "0 for call_502 and unreachable; about 1 per forwarded "
                    "call for call_dropped",
                },
                indent=2,
            )
        )
        return 0
    if not args.env_file or not args.report:
        raise SystemExit("--online needs --env-file and --report.")
    if not 0 < args.max_usd <= HARD_LIMIT_USD:
        raise SystemExit(f"--max-usd must be above 0 and at most {HARD_LIMIT_USD}.")
    path = Path(args.report)
    if path.exists():
        raise SystemExit("The report path already exists; choose a fresh path.")
    settings = Settings(_env_file=Path(args.env_file))  # type: ignore[call-arg]
    missing = [name for name, ok in settings.credential_status().items() if not ok]
    if missing:
        raise SystemExit(f"Missing credentials: {', '.join(missing)}.")
    report = asyncio.run(online_report(settings, args.max_usd))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"passed": report["passed"], "spend_usd": report["spend_usd"]}))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
