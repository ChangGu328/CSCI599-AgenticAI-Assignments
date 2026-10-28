"""Offline tests of scripts/verify_live.py (M8 preparation, ADR 0081).

The unit tests feed the verifier synthetic frames, health payloads, and gcloud
projections. The integration tests run it against the LABELED TEST DOUBLES server of
`serve_ui_doubles.py` (the production app over scripted models and the in-process fake
Tavily MCP server) on 127.0.0.1. None of this is deployment, provider, or MCP evidence:
it proves the verifier's parsing, caps, and verdicts, not the deployed service.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import sqlite3
import subprocess
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from serve_ui_doubles import build
from test_api_doubles import live_server

ASSIGNMENT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ASSIGNMENT / "scripts"))

import verify_live as vl  # noqa: E402

PROJECT = "csci599-test-123456"
EXPECTED = vl.load_service_env()


# ------------------------------------------------------------- helpers


def frames(*items: tuple[str, dict[str, Any], float]) -> list[vl.Frame]:
    return [vl.Frame(event, data, at) for event, data, at in items]


def synthetic_turn(**overrides: Any) -> vl.Turn:
    turn = vl.Turn(key="t", query="q", session_id="s" * 32, status_code=200)
    turn.frames = frames(
        ("trace", {"type": "agent_route", "next_agent": "research"}, 0.1),
        (
            "trace",
            {
                "type": "mcp_tool_call",
                "agent": "research",
                "tool": "tavily_search",
                "status": "ok",
                "result_count": 3,
                "arguments": {"query": "python news", "search_depth": "advanced"},
            },
            0.2,
        ),
        (
            "trace",
            {
                "type": "llm_call",
                "total_cost_usd": 0.01,
                "attempts": [
                    {
                        "provider": "openai",
                        "model": "gpt-6-sol",
                        "outcome": "success",
                        "usage": {"input_tokens": 1000, "output_tokens": 200, "reported": True},
                    }
                ],
            },
            0.3,
        ),
        ("citation", {"marker": "W1", "source_kind": "web", "agent": "research"}, 0.4),
        ("citation", {"marker": "S1", "source_kind": "chunk", "chunk_id": "pep-0008#s01-c01"}, 0.4),
        ("token", {"text": "There are 42 "}, 1.0),
        ("token", {"text": "PEPs, says "}, 1.4),
        ("token", {"text": "the answer [W1]."}, 1.8),
        ("done", {"status": "completed", "summary": {"agents": ["research"]}}, 2.5),
    )
    for name, value in overrides.items():
        setattr(turn, name, value)
    return turn


def names(criteria: list[vl.Criterion], passed: bool) -> set[str]:
    return {c.name for c in criteria if c.passed is passed}


# --------------------------------------------------------------- parsing


def test_stream_parser_handles_split_frames_comments_and_crlf() -> None:
    parser = vl.StreamParser()
    raw = (
        b': keep-alive\n\nevent: token\ndata: {"text": "Hel'
        b'lo"}\n\nevent: done\r\ndata: {"status": "completed"}\r\n\r\n'
    )
    got: list[tuple[str, dict[str, Any]]] = []
    for index in range(0, len(raw), 7):
        got += parser.feed(raw[index : index + 7])
    assert got == [("token", {"text": "Hello"}), ("done", {"status": "completed"})]
    assert parser.comments == 1


def test_turn_facts_answer_reset_and_costs() -> None:
    turn = synthetic_turn()
    turn.frames.insert(5, vl.Frame("token", {"text": "discarded", "reset": False}, 0.9))
    turn.frames.insert(6, vl.Frame("token", {"text": "", "reset": True}, 0.95))
    assert turn.answer == "There are 42 PEPs, says the answer [W1]."
    assert turn.done_last and turn.first_token_s == 0.9
    assert turn.server_cost() == 0.01
    # 1,000 input and 200 output tokens at the dated gpt-6-sol rates (USD 2 and 10 per M).
    assert turn.client_cost() == pytest.approx(0.004)
    assert vl.tavily_credits(turn.tavily_calls()[0]) == 2
    record = turn.record()
    assert record["session_id_suffix"] == "ssssss" and "s" * 32 not in json.dumps(record)


# ----------------------------------------------------------- expectations


def test_evaluate_turn_passes_and_fails_each_kind(tmp_path: Path) -> None:
    db = tmp_path / "peps.sqlite"
    with contextlib.closing(sqlite3.connect(db)) as connection:
        connection.execute("CREATE TABLE peps (number INTEGER, status TEXT)")
        connection.executemany("INSERT INTO peps VALUES (?, 'Final')", [(i,) for i in range(42)])
        connection.commit()
    expect = {
        "done_status": "completed",
        "no_error_frame": True,
        "answer_nonempty": True,
        "agents_include": ["research", "summary"],
        "tools_ok": [{"agent": "research", "tool": "tavily_search", "min_results": 1}],
        "chunk_citations_min": 1,
        "chunk_prefixes_any": ["pep-0484#"],
        "web_citations_min": 1,
        "web_citation_agent": "research",
        "content_any": ["answer"],
        "content_none": ["secret"],
        "truth_sql": "SELECT COUNT(*) FROM peps",
        "providers_include": ["openai", "anthropic"],
    }
    criteria = vl.evaluate_turn(synthetic_turn(), expect, db, "t.")
    assert names(criteria, False) == {"t.agent_summary", "t.chunk_prefix", "t.provider_anthropic"}
    assert "t.correct_number" in names(criteria, True)
    missing_db = vl.evaluate_turn(synthetic_turn(), {"truth_sql": "SELECT 1"}, tmp_path / "x", "")
    assert names(missing_db, False) == {"correct_number"}


def test_a_web_call_without_results_does_not_count() -> None:
    turn = synthetic_turn()
    turn.frames[1].data.update(status="empty", result_count=0)
    expect = {"tools_ok": [{"agent": "research", "tool": "tavily_search", "min_results": 1}]}
    assert "tool_research_tavily_search" in names(vl.evaluate_turn(turn, expect, Path("x")), False)


def test_a_stream_stopped_at_the_cap_or_with_an_error_fails() -> None:
    stopped = synthetic_turn(stopped_at_cap=True)
    assert "stream_completed" in names(vl.evaluate_turn(stopped, {}, Path("x")), False)
    errored = synthetic_turn()
    errored.frames.insert(-1, vl.Frame("error", {"code": "turn_failed"}, 2.4))
    assert "no_error_frame" in names(
        vl.evaluate_turn(errored, {"no_error_frame": True}, Path("x")), False
    )


def test_streaming_criteria_detect_a_buffered_stream() -> None:
    assert not names(vl.streaming_criteria(synthetic_turn()), False)
    buffered = synthetic_turn()
    for frame in buffered.frames:
        frame.at = 2.5
    assert names(vl.streaming_criteria(buffered), False) == {
        "t.first_token_before_done",
        "t.tokens_spread",
    }


def health(backend: str = "firestore", durable: bool = True, configured: int = 3) -> dict[str, Any]:
    providers = {
        name: {"configured": index < configured, "circuit": "closed", "model": "m"}
        for index, name in enumerate(("openai", "anthropic", "google"))
    }
    return {
        "status": "ok",
        "started_at": "2026-10-28T05:00:00+00:00",
        "components": {
            "configuration": {"status": "ok", "credentials": {"tavily": True}},
            "providers": {"status": "ok", "detail": providers},
            "conversation_memory": {"status": "ok", "backend": backend, "durable": durable},
        },
    }


def test_health_criteria_require_durable_firestore_and_three_providers() -> None:
    assert not names(vl.health_criteria(health(), 200), False)
    # G74: a revision without STATE_BACKEND=firestore reports in-process memory as ok.
    assert names(vl.health_criteria(health("memory", False), 200), False) == {
        "memory_firestore_durable"
    }
    # G15: two configured providers still read "ok" in /health; three are required here.
    assert names(vl.health_criteria(health(configured=2), 200), False) == {
        "providers_all_configured"
    }


def test_instance_identity_reads_the_proposed_hook() -> None:
    payload = health()
    assert vl.instance_identity(payload)["instance_id"] is None
    payload["instance"] = {"revision": "csci599-a2-00002-xyz", "instance_id": "abc"}
    assert vl.instance_identity(payload)["revision"] == "csci599-a2-00002-xyz"


# --------------------------------------------------------- deployed settings


def deployed_service(**changes: Any) -> dict[str, Any]:
    secrets = [
        {
            "name": name,
            "valueFrom": {"secretKeyRef": {"name": vl.secret_id("csci599-a2", name), "key": "3"}},
        }
        for name in EXPECTED["SECRET_ENV_NAMES"].split()
    ]
    image = f"us-west2-docker.pkg.dev/{PROJECT}/csci599-a2/csci599-a2@sha256:{'ab' * 32}"
    container = {
        "image": image,
        "resources": {"limits": {"cpu": "1000m", "memory": "2Gi"}},
        "startupProbe": {"httpGet": {"path": "/health", "port": 8080}},
        "env": [{"name": "STATE_BACKEND"}, {"name": "FIRESTORE_DATABASE"}, *secrets],
    }
    service: dict[str, Any] = {
        "metadata": {
            "labels": {"app": "csci599-a2", "source_commit": "0123456789ab"},
            "annotations": {"run.googleapis.com/ingress": "all"},
        },
        "status": {"latestReadyRevisionName": "csci599-a2-00001-abc"},
        "spec": {
            "template": {
                "metadata": {
                    "annotations": {
                        "autoscaling.knative.dev/minScale": "1",
                        "autoscaling.knative.dev/maxScale": "3",
                        "run.googleapis.com/cpu-throttling": "false",
                        "run.googleapis.com/startup-cpu-boost": "true",
                        "run.googleapis.com/execution-environment": "gen2",
                    }
                },
                "spec": {
                    "containerConcurrency": 10,
                    "timeoutSeconds": 300,
                    "serviceAccountName": f"csci599-a2-runtime@{PROJECT}.iam.gserviceaccount.com",
                    "containers": [container],
                },
            }
        },
    }
    for path, value in changes.items():
        target = service
        *parents, last = path.split("/")
        for key in parents:
            target = target[int(key)] if isinstance(target, list) else target[key]
        target[last] = value
    return service


def test_compare_settings_accepts_the_deploy_script_settings() -> None:
    view, criteria = vl.compare_settings(deployed_service(), EXPECTED, PROJECT)
    assert not names(criteria, False), [c for c in criteria if not c.passed]
    assert all("value" not in entry or entry["literal"] is False for entry in view["env"])


def test_compare_settings_flags_drift_and_literal_keys_without_their_values() -> None:
    service = deployed_service(**{"spec/template/spec/timeoutSeconds": 240})
    env = service["spec"]["template"]["spec"]["containers"][0]["env"]
    env[2] = {"name": "OPENAI_API_KEY", "value": "sk-" + "x" * 40}
    view, criteria = vl.compare_settings(service, EXPECTED, PROJECT)
    assert {"timeout_covers_turn", "timeout_as_configured", "keys_are_secret_references"} <= names(
        criteria, False
    )
    assert "sk-" not in json.dumps(view) and "sk-" not in json.dumps(
        [c.as_dict() for c in criteria]
    )


def make_run(**options: Any) -> vl.Run:
    defaults: dict[str, Any] = {
        "base": "https://csci599-a2-test.a.run.app",
        "groups": ("settings",),
        "suite": json.loads(vl.SUITE_PATH.read_text(encoding="ascii")),
        "max_usd": 0.1,
        "max_turns": 5,
        "db_path": Path("x"),
        "turn_timeout": 30.0,
        "project": PROJECT,
    }
    return vl.Run(vl.Options(**{**defaults, **options}), httpx.AsyncClient())


def test_gcloud_read_refuses_any_command_that_is_not_a_read() -> None:
    run = make_run()
    for args in (["run", "deploy", "csci599-a2"], ["secrets", "versions", "access", "latest"]):
        with pytest.raises(ValueError):
            run.gcloud_read(args)


def limits_health() -> dict[str, Any]:
    payload = health()
    payload["components"]["usage_limits"] = {
        "status": "ok",
        "turns_per_hour_per_client": int(EXPECTED["RATE_LIMIT_TURNS_PER_HOUR"]),
        "daily_spend_limit_usd": float(EXPECTED["DAILY_SPEND_LIMIT_USD"]),
        "scope": "this instance",
    }
    return payload


def test_settings_reads_value_free_projections_and_scans_them(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[list[str]] = []

    def fake_run(command: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        """LABELED TEST DOUBLE for the gcloud subprocess."""
        seen.append(command)
        if command[1:4] == ["run", "services", "describe"]:
            out = json.dumps(deployed_service())
        elif command[1:4] == ["run", "services", "get-iam-policy"]:
            out = json.dumps({"bindings": [{"role": "roles/run.invoker", "members": ["allUsers"]}]})
        else:
            out = json.dumps({"status": {"imageDigest": "x@sha256:" + "ab" * 32}})
        return subprocess.CompletedProcess(command, 0, out, "")

    monkeypatch.setattr(vl.subprocess, "run", fake_run)
    run = make_run()
    run.health = limits_health()
    run.settings()
    assert run.checks["T-DEP-02"].passed is True
    assert run.checks["T-SEC-02"].passed is True
    assert all(c[-1] == "--quiet" for c in seen)
    describe = next(c for c in seen if c[1:4] == ["run", "services", "describe"])
    assert "env[].name" in describe[-2] and "env[].value)" not in describe[-2]

    def leaky(command: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        result = fake_run(command)
        out = result.stdout.replace('"app": "csci599-a2"', '"app": "AIza' + "k" * 35 + '"')
        return subprocess.CompletedProcess(command, 0, out, "")

    monkeypatch.setattr(vl.subprocess, "run", leaky)
    leaked = make_run()
    leaked.settings()
    assert leaked.checks["T-SEC-02"].passed is False
    assert "AIza" not in json.dumps(leaked.checks["T-SEC-02"].as_dict())


def test_settings_degrade_when_gcloud_prints_no_json(monkeypatch: pytest.MonkeyPatch) -> None:
    def garbage(command: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        """LABELED TEST DOUBLE: gcloud answers with text that is not JSON."""
        return subprocess.CompletedProcess(command, 0, "ERROR: (gcloud) not json", "")

    monkeypatch.setattr(vl.subprocess, "run", garbage)
    run = make_run()
    run.settings()
    assert names(run.checks["T-DEP-02"].criteria, False) == {"service_readable"}


def test_settings_without_a_project_is_not_run() -> None:
    run = make_run(project=None)
    run.settings()
    assert run.checks["T-DEP-02"].as_dict()["status"] == "not_run"


# ------------------------------------------------------------ CLI guards


def test_service_env_matches_what_deploy_sh_reads() -> None:
    names_ = sorted(EXPECTED)
    script = ". deploy/service.env; " + "; ".join(f'printf "%s\\n" "${n}"' for n in names_)
    done = subprocess.run(
        ["bash", "-c", script], cwd=ASSIGNMENT, capture_output=True, text=True, check=True, env={}
    )
    assert dict(zip(names_, done.stdout.splitlines(), strict=True)) == EXPECTED


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com",
        "https://user" + ":pw" + "@example.com",
        "https://x.run.app/?k=1",
        "ftp://x",
    ],
)
def test_base_url_refuses_insecure_or_credentialed_urls(url: str) -> None:
    with pytest.raises(ValueError):
        vl.base_url(url)


def test_base_url_keeps_scheme_and_host_only() -> None:
    assert vl.base_url("https://csci599-a2-x.a.run.app/health") == "https://csci599-a2-x.a.run.app"
    assert vl.base_url("http://127.0.0.1:8765/") == "http://127.0.0.1:8765"


@pytest.mark.parametrize(
    ("extra", "message"),
    [
        ([], "--max-usd is required"),
        (["--max-usd", "9"], "at most"),
        (["--max-usd", "1", "--max-turns", "80"], "--max-turns"),
        (["--max-usd", "1", "--checks", "everything"], "unknown check groups"),
    ],
)
def test_main_refuses_unbounded_runs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], extra: list[str], message: str
) -> None:
    code = vl.main(
        [
            "--live",
            "https://x.a.run.app",
            "--checks",
            "smoke",
            "--report",
            str(tmp_path / "r.json"),
            *extra,
        ]
    )
    assert code == 2
    assert message in capsys.readouterr().err


def test_main_refuses_an_existing_report_and_a_state_file_in_the_repository(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    existing = tmp_path / "r.json"
    existing.write_text("{}", encoding="ascii")
    assert (
        vl.main(["--live", "https://x.a.run.app", "--report", str(existing), "--max-usd", "1"]) == 2
    )
    assert "fresh evidence path" in capsys.readouterr().err
    inside = ASSIGNMENT / "durable-state.json"
    argv = ["--live", "https://x.a.run.app", "--checks", "durable", "--max-usd", "1"]
    argv += [
        "--report",
        str(tmp_path / "n.json"),
        "--durable-phase",
        "turn1",
        "--state-file",
        str(inside),
    ]
    assert vl.main(argv) == 2
    assert "outside the repository" in capsys.readouterr().err


def test_plan_needs_no_network_and_prints_the_estimates(capsys: pytest.CaptureFixture[str]) -> None:
    assert vl.main(["--plan", "--checks", "smoke"]) == 0
    out = capsys.readouterr().out
    assert "turn rag-docstring" in out and "turn smoke-summary" in out and "3 chat turns" in out


# ------------------------------------------------------- doubles integration


DOUBLES_SUITE: dict[str, Any] = {
    "default_expect": {"done_status": "completed", "no_error_frame": True, "answer_nonempty": True},
    "turns": [
        {
            "id": "corpus",
            "checks": ["T-LIVE-01", "GT-02", "T-UI-06"],
            "groups": ["smoke"],
            "query": "What does PEP 1 say about line length?",
            "estimate_usd": 0.01,
            "expect": {
                "agents_include": ["research"],
                "tools_ok": [{"agent": "research", "tool": "search_corpus"}],
                "chunk_citations_min": 1,
                "chunk_prefixes_any": ["pep-0001#"],
                "content_any": ["79"],
            },
        },
        {
            "id": "web",
            "checks": ["T-LIVE-09"],
            "groups": ["smoke"],
            "query": "What is the latest Python news?",
            "estimate_usd": 0.01,
            "expect": {
                "agents_include": ["research"],
                "tools_ok": [{"agent": "research", "tool": "tavily_search", "min_results": 1}],
                "web_citations_min": 1,
            },
        },
        {
            "id": "summary",
            "checks": ["GT-07"],
            "groups": ["smoke"],
            "query": "Summarize PEP 1.",
            "estimate_usd": 0.01,
            "expect": {
                "agents_include": ["summary"],
                "tools_ok": [{"agent": "summary", "tool": "get_document"}],
                "providers_include": ["anthropic"],
            },
        },
        {
            "id": "count",
            "checks": ["GT-06"],
            "groups": ["full"],
            "query": "How many PEPs are there?",
            "estimate_usd": 0.01,
            "expect": {"agents_include": ["data"], "truth_sql": "SELECT COUNT(*) FROM peps"},
        },
        {
            "id": "greeting",
            "checks": ["GT-09"],
            "groups": ["full"],
            "query": "Hi!",
            "estimate_usd": 0.01,
            "expect": {"no_agents": True, "no_retrieval": True},
        },
    ],
    "durable": {
        "code_word": "heliotrope-4127",
        "turn1": "Remember heliotrope-4127.",
        "followup": "What word did I ask you to remember?",
        "reset_question": "What word did I ask you to remember?",
        "estimate_usd_per_turn": 0.01,
    },
    "concurrency": {
        "groups": ["full"],
        "streams": 3,
        "query": "What does PEP 1 say about indentation?",
        "estimate_usd_per_turn": 0.01,
    },
    "cold": {
        "get_first_fallback_query": "What is the latest Python release?",
        "get_first_pause_seconds": 25,
        "post_first_query": "What does PEP 1 say?",
        # The doubles server starts with the test, minutes at most before the cold sample.
        "new_instance_skew_seconds": 600,
        "estimate_usd_per_turn": 0.01,
    },
    "validation": {"oversized_chars": 8001},
}


@contextlib.asynccontextmanager
async def doubles(wrap: Any = None) -> AsyncIterator[str]:
    """The labeled doubles app on 127.0.0.1, with its fake Tavily server running.

    `build()` wraps the production app in its labeled `HistoryDouble`; the verifier is
    tested against the production app underneath, so M6's own history route and usage
    limits answer."""
    wrapped, server = build(word_delay=0.03)
    app = wrapped.app
    async with server.running(), live_server(wrap(app) if wrap else app) as url:
        yield url


async def no_sleep(_: float) -> None:
    return None


def doubles_options(base: str, db: Path, **changes: Any) -> vl.Options:
    values: dict[str, Any] = {
        "base": base,
        "groups": ("smoke", "full", "durable", "cold"),
        "suite": DOUBLES_SUITE,
        "max_usd": 1.0,
        "max_turns": 20,
        "db_path": db,
        "turn_timeout": 60.0,
        "cold_paths": ("get-first",),
        "docs_paths": (
            ASSIGNMENT / "docs/sections/orchestration.md",
            ASSIGNMENT / "docs/sections/llm-routing.md",
        ),
        "sleep": no_sleep,
    }
    values.update(changes)
    return vl.Options(**values)


def three_pep_db(tmp_path: Path) -> Path:
    db = tmp_path / "peps.sqlite"
    if db.exists():
        return db
    with contextlib.closing(sqlite3.connect(db)) as connection:
        connection.execute("CREATE TABLE peps (number INTEGER)")
        connection.executemany("INSERT INTO peps VALUES (?)", [(1,), (2,), (3,)])
        connection.commit()
    return db


@pytest.mark.asyncio
async def test_full_run_against_the_doubles_gives_the_expected_verdicts(tmp_path: Path) -> None:
    options = doubles_options("", three_pep_db(tmp_path))
    async with doubles() as url, httpx.AsyncClient() as http:
        options.base = url
        run = vl.Run(options, http)
        await run.execute()
    status = {cid: result.passed for cid, result in run.checks.items()}
    for passing in (
        "T-LIVE-02",
        "GT-02",
        "GT-06",
        "GT-07",
        "GT-09",
        "GT-12",
        "GT-13",
        "GT-14",
        "GT-15",
        "T-LIVE-05",
        "T-LIVE-06",
        "T-LIVE-09",
        "T-REL-02",
        "T-SEC-02",
        "T-UI-06",
    ):
        assert status[passing] is True, (passing, run.checks[passing].as_dict())
    failed = {cid: names(r.criteria, False) for cid, r in run.checks.items() if r.passed is False}
    # The doubles keep conversations in process memory, in one process (G74, T-LIVE-07).
    assert "memory_firestore_durable" in failed["T-LIVE-01"]
    assert {"new_process_after_turn1", "state_loaded_from_durable_store"} <= failed["T-LIVE-07"]
    # The scripted Summary Agent never searches the web, and no turn uses two agents.
    assert "tavily_search_ok_by_summary" in failed["T-LIVE-08"]
    assert "two_agents_in_one_turn" in failed["T-LIVE-04"]
    # M6's real history route answers with the stored turns of the in-process store.
    history = next(
        c for c in run.checks["T-LIVE-07"].criteria if c.name == "history_reads_stored_turns"
    )
    assert "http 200, status ok, stored 4, backend memory" in history.detail  # two turns
    report = vl.build_report(
        run, options, vl.now_utc(), {"commit": None, "dirty": None}, vl.SUITE_PATH
    )
    text = json.dumps(report)
    assert text.isascii()
    spend = report["spend"]
    assert spend["server_usd"] > 0 and spend["server_usd"] == spend["client_recomputed_usd"]
    assert spend["turns_sent"] == 5 + 3 + 3 + 1 and spend["tavily_calls"] >= 2
    assert not any(t.session_id in text for t in run.turns)
    assert report["passed"] is False


@pytest.mark.asyncio
async def test_the_usd_cap_skips_turns_and_stops_a_running_one(tmp_path: Path) -> None:
    suite = {**DOUBLES_SUITE, "turns": [dict(DOUBLES_SUITE["turns"][0], estimate_usd=0.0)]}
    options = doubles_options(
        "", three_pep_db(tmp_path), groups=("smoke",), suite=suite, max_usd=1e-7
    )
    async with doubles() as url, httpx.AsyncClient() as http:
        options.base = url
        run = vl.Run(options, http)
        await run.execute()
    (turn,) = run.turns
    assert turn.stopped_at_cap and not turn.done_last
    assert "corpus.stream_completed" in names(run.checks["T-LIVE-01"].criteria, False)

    skipping = doubles_options("", three_pep_db(tmp_path), groups=("smoke",), max_usd=0.0105)
    async with doubles() as url, httpx.AsyncClient() as http:
        skipping.base = url
        run = vl.Run(skipping, http)
        await run.execute()
    assert len(run.turns) == 1
    assert [s["turn"] for s in run.budget.skipped] == ["web", "summary"]


@pytest.mark.asyncio
async def test_an_http_429_stops_the_run(tmp_path: Path) -> None:
    def limited(app: Any) -> Any:
        """LABELED TEST DOUBLE: answer every chat turn (a body with a session_id) with 429;
        the validation requests (no session_id) reach the app."""

        async def asgi(scope: Any, receive: Any, send: Any) -> None:
            if scope["type"] != "http" or scope["path"] != "/api/chat":
                await app(scope, receive, send)
                return
            first = await receive()
            if b"session_id" in first.get("body", b""):
                payload = json.dumps({"error": "rate_limited", "message": "limit"}).encode()
                headers = [(b"content-type", b"application/json"), (b"retry-after", b"60")]
                await send({"type": "http.response.start", "status": 429, "headers": headers})
                await send({"type": "http.response.body", "body": payload})
                return
            replayed = False

            async def replay() -> Any:
                nonlocal replayed
                if not replayed:
                    replayed = True
                    return first
                return await receive()

            await app(scope, replay, send)

        return asgi

    options = doubles_options("", three_pep_db(tmp_path), groups=("smoke",))
    async with doubles(limited) as url, httpx.AsyncClient() as http:
        options.base = url
        run = vl.Run(options, http)
        await run.execute()
    assert run.budget.rate_limited
    assert [t.status_code for t in run.turns] == [429]
    assert run.turns[0].body == {"error": "rate_limited", "message": "limit"}
    assert {s["reason"] for s in run.budget.skipped} == {"stopped after an HTTP 429"}


@pytest.mark.asyncio
async def test_m6_rate_limit_stops_the_run_with_its_own_429(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """M6's real limiter (2 turns per hour here) refuses the third turn before any stream."""
    import serve_ui_doubles

    real = serve_ui_doubles.fake_settings
    monkeypatch.setattr(
        serve_ui_doubles,
        "fake_settings",
        lambda **overrides: real(**overrides, rate_limit_turns_per_hour=2),
    )
    options = doubles_options("", three_pep_db(tmp_path), groups=("smoke",))
    async with doubles() as url, httpx.AsyncClient() as http:
        options.base = url
        run = vl.Run(options, http)
        await run.execute()
    assert [t.status_code for t in run.turns] == [200, 200, 429]
    assert run.turns[2].body["error"] == "rate_limited" and run.budget.rate_limited
    assert run.checks["GT-12"].passed is True, "validation requests are not counted"


def test_usage_limits_criterion_reads_the_m6_health_component() -> None:
    payload = limits_health()
    assert vl.usage_limits_criterion(payload, EXPECTED).passed
    payload["components"]["usage_limits"]["turns_per_hour_per_client"] = 60
    assert not vl.usage_limits_criterion(payload, EXPECTED).passed
    assert not vl.usage_limits_criterion(health(), EXPECTED).passed


SPOOF_SUITE: dict[str, Any] = {
    **DOUBLES_SUITE,
    "spoof": json.loads(vl.SUITE_PATH.read_text(encoding="ascii"))["spoof"],
}


# The address the test client really connects from. uvicorn trusts X-Forwarded-For from
# loopback and rewrites scope["client"] to the spoofed value, so the double uses this.
LOOPBACK_CLIENT = "127.0.0.1"


def front_end(app: Any) -> Any:
    """LABELED TEST DOUBLE of Google's front end: it appends the address it saw (the
    loopback client) as the last X-Forwarded-For hop, after whatever the client sent."""

    async def asgi(scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "http":
            sent = [v.decode() for k, v in scope["headers"] if k == b"x-forwarded-for"]
            others = [(k, v) for k, v in scope["headers"] if k != b"x-forwarded-for"]
            value = ", ".join([*sent, LOOPBACK_CLIENT]).encode()
            scope = {**scope, "headers": [*others, (b"x-forwarded-for", value)]}
        await app(scope, receive, send)

    return asgi


def limited_doubles(monkeypatch: pytest.MonkeyPatch, turns_per_hour: int) -> None:
    """M6's real limiter at a probe limit, reading X-Forwarded-For as on Cloud Run."""
    import serve_ui_doubles

    real = serve_ui_doubles.fake_settings
    monkeypatch.setattr(
        serve_ui_doubles,
        "fake_settings",
        lambda **overrides: real(**overrides, rate_limit_turns_per_hour=turns_per_hour),
    )
    monkeypatch.setenv("K_SERVICE", "csci599-a2-test")


@pytest.mark.asyncio
async def test_spoof_probe_passes_when_the_limit_follows_the_front_end_address(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    limited_doubles(monkeypatch, 2)
    options = doubles_options("", three_pep_db(tmp_path), groups=("spoof",), suite=SPOOF_SUITE)
    async with doubles(front_end) as url, httpx.AsyncClient() as http:
        options.base = url
        run = vl.Run(options, http)
        await run.execute()
    probe = run.checks["T-SPOOF"]
    assert probe.passed is True, probe.as_dict()
    shapes = [row["shape"] for row in run.extra["spoof_probe"]]
    assert "two field lines" in shapes and len(shapes) == 2 + 3
    text = json.dumps(run.extra["spoof_probe"]) + json.dumps(probe.as_dict())
    assert "192.0.2" not in text and "198.51.100" not in text and "127.0.0.1" not in text


@pytest.mark.asyncio
async def test_spoof_probe_fails_when_a_spoofed_hop_becomes_the_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without a front end appending the real address, the rightmost hop is the client's
    own value, so a spoofed request gets a fresh limit: the probe must notice."""
    limited_doubles(monkeypatch, 2)
    options = doubles_options("", three_pep_db(tmp_path), groups=("spoof",), suite=SPOOF_SUITE)
    async with doubles() as url, httpx.AsyncClient() as http:
        options.base = url
        run = vl.Run(options, http)
        await run.execute()
    assert run.checks["T-SPOOF"].passed is False


def test_spoof_probe_is_not_run_against_the_approved_limit() -> None:
    run = make_run(groups=("spoof",))
    run.health = limits_health()  # 120 turns per hour: too many to spend in a probe
    asyncio.run(run.spoof())
    assert run.checks["T-SPOOF"].as_dict()["status"] == "not_run"
    assert run.turns == []
