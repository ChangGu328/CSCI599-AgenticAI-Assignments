"""Offline checks of the M4 live-check tool: the query set, the plan, the scoring rule,
and the spending guard. These make no call; the live run itself is separate evidence."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from src.graph import live_check
from src.rag.parameters import resolve


def queries() -> dict[str, Any]:
    return live_check.load_queries(resolve(live_check.QUERIES_PATH))


def test_query_set_is_the_labeled_development_set() -> None:
    data = queries()
    ids = [q["id"] for q in data["queries"]]
    assert data["set_type"] == "m4-development"
    assert set(ids) == set(live_check.TURN_ESTIMATE_USD) - {"degraded-web"}
    for spec in data["queries"]:
        assert set(spec["required_tools"]) <= {"research", "summary", "data"}


def test_plan_stays_under_the_hard_limit() -> None:
    planned = live_check.plan(queries())
    assert planned["estimated_total_usd"] < live_check.HARD_LIMIT_USD
    assert planned["hard_limit_usd"] == 1.0


def record(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "agents": ["data"],
        "tools_by_agent": {"data": ["run_sql"]},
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


def spec(query_id: str) -> dict[str, Any]:
    return next(q for q in queries()["queries"] if q["id"] == query_id)


def test_score_passes_a_correct_data_turn_and_fails_wrong_numbers() -> None:
    assert all(live_check.score(spec("metadata-count"), record(), 375).values())
    wrong = live_check.score(spec("metadata-count"), record(), 376)
    assert wrong["truth_in_answer"] is False
    one_company = live_check.score(spec("metadata-count"), record(companies=["Google"]), 375)
    assert one_company["two_companies"] is False


def test_score_requires_citations_tools_and_disclosure() -> None:
    corpus = spec("corpus-research")
    result = live_check.score(corpus, record(agents=["research"], tools_by_agent={}), None)
    assert result["required_tools"] is False and result["corpus_citations"] is False
    license_spec = spec("license-excluded")
    bad = record(agents=["research"], _answer="PEP 3 does not exist.")
    checks = live_check.score(license_spec, bad, None)
    assert checks["answer_must_not_contain"] is False
    assert checks["answer_must_contain_any"] is False
    greeting = live_check.score(spec("greeting"), record(agents=[]), None)
    assert greeting["no_agents"] is True


def test_numbers_match_with_or_without_separators() -> None:
    assert live_check._contains_number("There are 1,234 PEPs.", 1234)
    assert live_check._contains_number("Total: 1234.", 1234)
    assert not live_check._contains_number("Total: 12345.", 1234)


def test_online_mode_guards(tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="needs --env-file"):
        live_check.main(["--online"])
    existing = tmp_path / "report.json"
    existing.write_text("{}")
    with pytest.raises(SystemExit, match="at most"):
        live_check.main(
            [
                "--online",
                "--env-file",
                "x",
                "--report",
                str(tmp_path / "r.json"),
                "--max-usd",
                "1.5",
            ]
        )
    with pytest.raises(SystemExit, match="already exists"):
        live_check.main(["--online", "--env-file", "x", "--report", str(existing)])


def test_reports_are_ascii_with_visible_escapes(tmp_path: Path) -> None:
    import json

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
