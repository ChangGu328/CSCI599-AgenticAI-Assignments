"""Offline checks of the M4 live-check tool: the v2 query set, the plan, the scoring rule,
the spending guard, ASCII output, and a stubbed run whose report must hold no secret.
These make no call; the live run itself is separate evidence."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr

from src.config import Settings
from src.graph import live_check
from src.rag.parameters import resolve

SENTINEL = "sentinel-live-report-credential-41"


def queries() -> dict[str, Any]:
    return live_check.load_queries(resolve(live_check.QUERIES_PATH))


def spec(query_id: str) -> dict[str, Any]:
    return next(q for q in queries()["queries"] if q["id"] == query_id)


def test_query_set_is_version_3_of_the_development_set() -> None:
    data = queries()
    assert data["set_type"] == "m4-development" and data["version"] == 3
    assert data["supersedes"] == "dev_live_queries_v2.json"
    assert "required_tools_any" in data["v2_result_disclosure"]
    ids = [q["id"] for q in data["queries"]]
    assert set(ids) == set(live_check.TURN_ESTIMATE_USD) - {"degraded-web"}
    for old in ("dev_live_queries.json", "dev_live_queries_v2.json"):
        assert resolve(Path("evaluation/m4") / old).is_file()  # earlier versions kept
        with pytest.raises(SystemExit):
            live_check.load_queries(resolve(Path("evaluation/m4") / old))


def test_v3_only_changes_the_tool_rule_and_the_license_notice() -> None:
    v2 = json.loads(resolve(Path("evaluation/m4/dev_live_queries_v2.json")).read_text())
    v3 = queries()
    for old, new in zip(v2["queries"], v3["queries"], strict=True):
        extra = {k: v for k, v in new.items() if k not in old}
        assert {k: new[k] for k in old} == old, old["id"]
        assert extra == (
            {"required_notice": "not in the local licensed corpus"}
            if old["id"] == "license-excluded"
            else {}
        )


def test_plan_fits_the_pre_approved_cap() -> None:
    planned = live_check.plan(queries())
    assert planned["estimated_total_usd"] <= 0.50
    assert planned["hard_limit_usd"] == 1.0


def record(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "agents": ["data"],
        "tools_by_agent": {"data": ["run_sql"]},
        "finished_tools": {"data": ["run_sql"]},
        "notices": [],
        "citations": [],
        "turn_status": "completed",
        "graph_error": False,
        "agent_errors": [],
        "companies": ["Google", "OpenAI"],
        "answer_chars": 30,
        "answer_excerpt": "There are 375 Final PEPs.",
        "_answer": "There are 375 Final PEPs.",
    }
    base.update(overrides)
    return base


def chunk(cid: str) -> dict[str, Any]:
    return {"source_kind": "chunk", "chunk_id": cid, "marker": "S1"}


def test_scoring_is_exact_and_strict() -> None:
    assert all(live_check.score(spec("metadata-count"), record(), 375).values())
    assert live_check.score(spec("metadata-count"), record(), 376)["truth_in_answer"] is False
    extra_agent = record(agents=["data", "research"])
    assert live_check.score(spec("metadata-count"), extra_agent, 375)["exact_agent_set"] is False
    one = record(companies=["Google"])
    assert live_check.score(spec("metadata-count"), one, 375)["two_companies"] is False

    summary = spec("document-summary")
    good = record(
        agents=["summary"],
        tools_by_agent={"summary": ["get_document"]},
        citations=[chunk("pep-0572#s01-c01"), chunk("pep-0572#s03-c02")],
        _answer="PEP 572 adds := (the walrus operator) [S1][S2].",
    )
    assert all(live_check.score(summary, good, None).values())
    wrong_pep = dict(good, citations=[chunk("pep-0572#s01-c01"), chunk("pep-0008#s01-c01")])
    assert live_check.score(summary, wrong_pep, None)["cited_pep_scope"] is False
    off_topic = dict(good, _answer="A summary [S1][S2].")
    assert live_check.score(summary, off_topic, None)["content_keys"] is False

    multi = spec("multi-agent")
    data_only = record(_answer="There are 9 Accepted. PEP 701 formalizes f-strings.", citations=[])
    checks = live_check.score(multi, data_only, 9)
    assert checks["exact_agent_set"] is False and checks["must_cite"] is False

    license_spec = spec("license-excluded")
    license_turn = record(
        agents=["research"],
        tools_by_agent={"research": ["search_corpus", "tavily_search"]},
        finished_tools={"research": ["search_corpus", "tavily_search"]},
        notices=[
            "PEP 3 (x) is in the metadata database, but its text is not in the local "
            "licensed corpus (license class: missing)."
        ],
        _answer="PEP 3 is withdrawn; its text is not in the local licensed corpus [W1].",
        citations=[{"source_kind": "web", "url": "https://peps.python.org/pep-0003/"}],
    )
    assert all(live_check.score(license_spec, license_turn, None).values())
    no_notice = dict(license_turn, notices=[])
    assert live_check.score(license_spec, no_notice, None)["required_notice"] is False

    greeting = live_check.score(spec("greeting"), record(agents=[], _answer="Hi!"), None)
    assert greeting["exact_agent_set"] is True and "two_companies" not in greeting


def test_suite_requires_different_routes_for_different_classes() -> None:
    def turn(turn_id: str, first: str) -> dict[str, Any]:
        return {
            "id": turn_id,
            "passed": True,
            "companies": ["Anthropic", "Google", "OpenAI"],
            "routes": [{"next_agent": first}],
            "tool_events": [
                {"type": "mcp_tool_call", "tool": "tavily_search", "agent": a, "status": "ok"}
                for a in ("research", "summary")
            ],
        }

    good = [
        turn("corpus-research", "research"),
        turn("document-summary", "summary"),
        turn("metadata-count", "data"),
    ]
    assert all(live_check.suite_checks(good, []).values())
    same = [
        turn("corpus-research", "research"),
        turn("document-summary", "research"),
        turn("metadata-count", "data"),
    ]
    assert live_check.suite_checks(same, [])["routes_differ_across_classes"] is False


def test_numbers_match_with_or_without_separators() -> None:
    assert live_check._contains_number("There are 1,234 PEPs.", 1234)
    assert live_check._contains_number("Total: 1234.", 1234)
    assert not live_check._contains_number("Total: 12345.", 1234)


def test_spend_guard_includes_the_next_turn_estimate() -> None:
    estimate = live_check.TURN_ESTIMATE_USD["document-summary"]
    assert live_check.fits(0.50 - estimate, "document-summary", 0.50)
    assert not live_check.fits(0.50 - estimate + 0.001, "document-summary", 0.50)
    # A costlier turn already seen raises the expected cost of cheaper turns.
    assert live_check.fits(0.45, "greeting", 0.50)
    assert not live_check.fits(0.45, "greeting", 0.50, largest_turn=0.09)


@pytest.mark.asyncio
async def test_stubbed_run_skips_over_budget_turns_and_keeps_secrets_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Review findings R9 and R11: the spend pre-check, and redaction of the report."""
    url = f"https://mcp.tavily.com/mcp/?tavilyApiKey={SENTINEL}"

    async def fake_mcp(settings: Settings) -> list[dict[str, Any]]:
        return [{"check": "T-MCP-03 tools/list", "status": "ok", "detail": url}]

    async def fake_degraded(settings: Settings, budget: float | None = None) -> dict[str, Any]:
        return {"id": "degraded-web", "passed": True, "cost_usd": 0.04, "tool_events": []}

    async def fake_run(
        graph: Any, deps: Any, query: str, session: str, budget: float | None = None
    ) -> Any:
        item = {
            "kind": "trace",
            "type": "llm_call",
            "total_cost_usd": 0.09,
            "attempts": [{"provider": "openai", "outcome": "success", "detail": SENTINEL}],
        }
        state = {"final_answer": f"answer {SENTINEL} {url}", "agent_results": []}
        return state, [item], 1.0, 2.0

    monkeypatch.setattr(live_check, "mcp_checks", fake_mcp)
    monkeypatch.setattr(live_check, "degraded_turn", fake_degraded)
    monkeypatch.setattr(live_check, "run_one", fake_run)
    settings = Settings.model_construct(tavily_api_key=SecretStr(SENTINEL))
    report = await live_check.online_report(settings, queries(), 0.30)
    dumped = json.dumps(report)
    assert SENTINEL not in dumped and "tavilyApiKey" not in dumped
    assert dumped.isascii()
    ran = [t["id"] for t in report["turns"]]
    assert report["skipped_turns"] and set(ran).isdisjoint(report["skipped_turns"])
    assert report["estimated_spend_usd"] <= 0.30
    assert report["passed"] is False


def test_online_mode_guards(tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="needs --env-file"):
        live_check.main(["--online"])
    existing = tmp_path / "report.json"
    existing.write_text("{}")
    args = ["--online", "--env-file", "x", "--report", str(tmp_path / "r.json"), "--max-usd", "1.5"]
    with pytest.raises(SystemExit, match="at most"):
        live_check.main(args)
    with pytest.raises(SystemExit, match="already exists"):
        live_check.main(["--online", "--env-file", "x", "--report", str(existing)])


def test_reports_are_ascii_with_visible_escapes(tmp_path: Path) -> None:
    assert (
        live_check.ascii_text("I couldn\u2019t \u2014 \u201cok\u201d \u2026")
        == 'I couldn\'t - "ok" ...'
    )
    assert live_check.ascii_text("caf\u00e9") == "caf\\u00e9"
    raw = tmp_path / "raw.json"
    raw.write_text(json.dumps({"a": ["x\u2013y"], "b": 3}), encoding="utf-8")
    out = live_check.normalize_report(raw)
    assert out["a"] == ["x-y"] and out["b"] == 3
    assert len(out["ascii_normalization"]["raw_report_sha256"]) == 64
    assert json.dumps(out, ensure_ascii=False).isascii()
