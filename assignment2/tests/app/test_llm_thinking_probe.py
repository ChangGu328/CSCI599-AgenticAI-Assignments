"""Offline checks of the Gemini thinking-level comparison tool (ADR 0022).

No provider is called: these tests cover the known-answer SQL check, its read-only
guard, the summary, and the pre-registered selection rule.
"""

from __future__ import annotations

from typing import Any

from src.llm import thinking_probe as tp


def test_toy_sql_check_counts_final_peps() -> None:
    assert tp.toy_count("SELECT COUNT(*) FROM peps WHERE status = 'Final'") == tp.TOY_FINAL_COUNT
    assert tp.toy_count("SELECT COUNT(*) FROM peps WHERE status = 'Active'") == 3


def test_toy_sql_check_is_read_only_and_single_statement() -> None:
    assert tp.toy_count("DELETE FROM peps") is None
    assert tp.toy_count("DROP TABLE peps") is None
    assert tp.toy_count("SELECT 1; DROP TABLE peps") is None
    assert tp.toy_count("not sql") is None


def _rows(level: str, first: list[float], passed: bool = True) -> list[dict[str, Any]]:
    rows = [
        {
            "level": level,
            "task": "stream",
            "first_text_seconds": value,
            "seconds": value + 0.5,
            "quality_passed": passed,
            "output_tokens": 10,
            "reasoning_tokens": 5,
            "cost_usd": 0.001,
        }
        for value in first
    ]
    rows.append({"level": level, "task": "routing", "seconds": 1.0, "quality_passed": passed})
    return rows


def test_selection_pins_low_only_when_faster_and_all_quality_passes() -> None:
    faster = tp.summarize(_rows("default (medium)", [6.0, 5.0]) + _rows("low", [1.0, 2.0]))
    assert tp.decide(faster)["result"] == "pin low"
    slower = tp.summarize(_rows("default (medium)", [1.0, 1.0]) + _rows("low", [2.0, 2.0]))
    assert tp.decide(slower)["result"] != "pin low"
    worse = tp.summarize(_rows("default (medium)", [6.0]) + _rows("low", [1.0], passed=False))
    assert tp.decide(worse)["result"] != "pin low"


def test_summary_reports_medians_and_quality() -> None:
    summary = tp.summarize(_rows("default (medium)", [3.0, 5.0, 4.0]) + _rows("low", [1.0]))
    assert summary["default (medium)"]["median_stream_first_text_seconds"] == 4.0
    assert summary["default (medium)"]["quality_passed"] == 4
    assert summary["low"]["calls"] == 2


def test_candidate_levels_are_supported_by_the_model() -> None:
    # Google's thinking docs list low, medium (default), and high for gemini-3.8-flash.
    assert tp.LEVELS == (None, "low")
    assert tp.level_name(None) == "default (medium)"
