"""The M3 evidence CLI: offline report content and the live-run guards.

No provider is called here. The online scenarios are only inspected.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from src.llm import probe


def test_offline_report_passes_and_covers_three_companies() -> None:
    report = probe.offline_report()
    assert report["passed"] is True
    checks = report["checks"]
    assert checks["T-ROUTE-03"]["companies_selected"] == ["Anthropic", "Google", "OpenAI"]
    assert checks["T-ROUTE-03"]["fallback_dimension_used"] is False
    assert checks["T-DOC-04"]["differences"] == []
    assert all(r["dimension"] == "fallback" for r in checks["T-ROUTE-05-routing"]["decisions"])


def test_online_scenarios_cover_every_provider_and_three_fallbacks() -> None:
    scenarios = probe.online_scenarios()
    normal = [s for s in scenarios if not s.name.startswith("fallback-")]
    assert {p for s in normal for p in s.expected_providers} == {"openai", "anthropic", "google"}
    assert {s.executor_options for s in scenarios if s.name.startswith("fallback-")} == {
        "missing_model",
        "tiny_timeout",
        "open_circuit",
    }
    assert {s.mode for s in normal} == {"stream", "structured"}
    expected = {s.expected_rule for s in normal}
    assert {"research.grounded", "finalize.integrate", "finalize.direct"} <= expected


def test_offline_report_includes_the_typical_turns() -> None:
    check = probe.offline_report()["checks"]["T-ROUTE-03"]
    assert check["knowledge_turns"] == check["knowledge_turns_with_two_or_more_companies"]
    assert check["knowledge_turns"] >= 8


def test_live_runs_refuse_a_budget_above_one_dollar(tmp_path: Path) -> None:
    for mode in ("--online", "--gemini-thinking"):
        with pytest.raises(SystemExit):
            probe.main([mode, "--max-usd", "1.5", "--output", str(tmp_path / "x.json")])


def test_evidence_is_never_overwritten(tmp_path: Path) -> None:
    existing = tmp_path / "existing.json"
    existing.write_text("{}", encoding="utf-8")
    with pytest.raises(SystemExit):
        probe.main(["--offline", "--output", str(existing)])
    assert existing.read_text(encoding="utf-8") == "{}"


def test_offline_cli_writes_ascii_json(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    output = tmp_path / "report.json"
    assert probe.main(["--offline", "--output", str(output)]) == 0
    text = output.read_text(encoding="utf-8")
    assert text.isascii() and '"passed": true' in text
    capsys.readouterr()
