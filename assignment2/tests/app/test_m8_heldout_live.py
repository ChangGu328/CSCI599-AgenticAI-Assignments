"""The held-out runner's live mode (`--live URL`, M8; ADR 0091 left it to M8).

The end-to-end test runs `heldout.main(["--live", ...])` against the production app over
the LABELED TEST DOUBLES of `serve_ui_doubles.build()` (scripted models, in-process
memory), served by uvicorn on 127.0.0.1 in a thread, with a LABELED TEST DOUBLE judge.
Nothing here reaches a provider, Tavily, or Cloud Run, and none of it is evidence about
the deployed service.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from serve_ui_doubles import build

from src.eval import heldout

SENTINEL_KEY = "sentinel-judge-key-for-live-mode-tests-0042"


class PassingJudge:
    """LABELED TEST DOUBLE: passes every criterion and keeps each judge input text."""

    def __init__(self) -> None:
        self.inputs: dict[str, str] = {}

    async def __call__(self, case: Any, records: list[dict[str, Any]]) -> tuple[Any, float]:
        self.inputs[case.id] = heldout.judge_input(case, records)
        verdicts = [
            {"criterion_id": c.id, "verdict": "pass", "reason": "fake"} for c in case.criteria
        ]
        return verdicts, 0.001


def a_suite() -> dict[str, Any]:
    def case(case_id: str, query: str, *, new_session: bool) -> dict[str, Any]:
        return {
            "id": case_id,
            "category": "corpus",
            "new_session": new_session,
            "turns": [query],
            "criteria": [
                {"id": f"{case_id}-a", "turn": 1, "kind": "observable", "check": "answers"}
            ],
            "rationale": "fixture",
        }

    return {
        "suite_id": "fixture-not-held-out",
        "intended_run": "unit tests only",
        "author_inputs": ["synthetic"],
        "cases": [
            case("first", "What does PEP 1 say about line length?", new_session=True),
            case("follow-up", "And what does it say about indentation?", new_session=False),
        ],
    }


@contextlib.contextmanager
def threaded_doubles() -> Iterator[str]:
    """The production app over the labeled doubles, under uvicorn in a thread, so the
    runner's own `asyncio.run` can drive it from the test's thread."""
    import uvicorn

    wrapped, _ = build(word_delay=0.0)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = int(sock.getsockname()[1])
    config = uvicorn.Config(
        wrapped.app, host="127.0.0.1", port=port, log_level="warning", lifespan="on"
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 20
    while not server.started:
        if not thread.is_alive() or time.monotonic() > deadline:
            raise RuntimeError("uvicorn did not start")
        time.sleep(0.05)
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=20)


def write_inputs(tmp_path: Path) -> tuple[Path, str, Path]:
    suite_path = tmp_path / "suite.json"
    suite_path.write_text(json.dumps(a_suite()), encoding="utf-8")
    env = tmp_path / "judge.env"
    env.write_text(f"ANTHROPIC_API_KEY={SENTINEL_KEY}\n", encoding="utf-8")
    return suite_path, hashlib.sha256(suite_path.read_bytes()).hexdigest(), env


def test_live_mode_runs_the_suite_against_a_url_with_only_the_judge_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    suite_path, digest, env = write_inputs(tmp_path)
    judge = PassingJudge()
    monkeypatch.setattr(heldout, "model_judge", lambda settings: judge)
    report_path = tmp_path / "live.json"
    with threaded_doubles() as url:
        code = heldout.main(
            [
                "--suite", str(suite_path), "--expect-sha256", digest,
                "--live", url, "--env-file", str(env),
                "--max-usd", "1.0", "--report", str(report_path),
            ]
        )  # fmt: skip
    text = report_path.read_text(encoding="utf-8")
    assert code == 0, text[:2000]
    assert text.isascii() and SENTINEL_KEY not in text
    report = json.loads(text)
    assert report["passed"] is True
    assert "live run on the deployed service" in report["check"]
    assert report["target_url"] == url
    turns = [turn for case in report["cases"] for turn in case["records"]]
    assert len(turns) == 2 and all(t["http_status"] == 200 for t in turns)
    assert {t["cost_usd_source"] for t in turns} == {"llm_calls"}
    assert all(t["cost_usd"] == t["cost_usd_llm_calls"] for t in turns)
    # The follow-up continues the first case's session on the deployed memory.
    follow_up = json.loads(judge.inputs["follow-up"])
    assert follow_up["case"]["continues_case"] == "first"
    earlier = follow_up["earlier_conversation"]["turns"]
    assert earlier and "line length" in json.dumps(earlier)
    header = json.loads(heldout.partial_path(report_path).read_text().splitlines()[0])
    assert header["line"] == "header" and header["turn_cost_basis"].startswith("llm_calls")


def test_a_live_turn_costs_its_llm_calls_even_when_the_meter_rose_more() -> None:
    before = {"components": {"usage_limits": {"spent_today_usd": 1.0}}}
    after = {"components": {"usage_limits": {"spent_today_usd": 1.5}}}
    local = heldout.turn_cost(before, after, 0.02)
    assert local["cost_usd_source"] == "meter" and local["cost_usd"] == 0.5
    live = heldout.turn_cost(before, after, 0.02, meter_reliable=False)
    assert live["cost_usd_source"] == "llm_calls" and live["cost_usd"] == 0.02
    assert live["cost_usd_meter"] == 0.5, "the meter's change is still recorded"


@pytest.mark.parametrize(
    "url",
    [
        "http://csci599-a2-example.a.run.app",
        "https://csci599-a2-example.a.run.app/api/chat",
        "https://csci599-a2-example.a.run.app/?debug=1",
        "ftp://csci599-a2-example.a.run.app",
    ],
)
def test_live_mode_refuses_urls_that_are_not_a_plain_https_service_url(url: str) -> None:
    with pytest.raises(SystemExit):
        heldout.live_base_url(url)


def test_live_base_url_keeps_scheme_and_host() -> None:
    assert heldout.live_base_url("https://x.a.run.app/") == "https://x.a.run.app"
    assert heldout.live_base_url("http://127.0.0.1:8765") == "http://127.0.0.1:8765"


def test_live_mode_needs_an_env_file_and_a_report(tmp_path: Path) -> None:
    suite_path, digest, _ = write_inputs(tmp_path)
    with pytest.raises(SystemExit):
        heldout.main(
            ["--suite", str(suite_path), "--expect-sha256", digest, "--live", "https://x.a.run.app"]
        )
