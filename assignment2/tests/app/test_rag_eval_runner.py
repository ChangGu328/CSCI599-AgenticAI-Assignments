"""Offline checks for the RAGAS runner and the M2 development question sets.

No provider is called. The live dry run is `python -m src.eval.ragas_eval`.
"""

from __future__ import annotations

import ast
import json
import os
from pathlib import Path

import pytest

from src.config import Settings
from src.eval import ragas_eval

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "src" / "eval" / "ragas_eval.py"


def test_ragas_analytics_are_disabled_before_any_ragas_import() -> None:
    assert os.environ.get("RAGAS_DO_NOT_TRACK") == "true"
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    for node in tree.body:  # module level: no RAGAS import at all
        if isinstance(node, ast.Import | ast.ImportFrom):
            names = (
                [node.module or ""]
                if isinstance(node, ast.ImportFrom)
                else [alias.name for alias in node.names]
            )
            assert not any(name.split(".")[0] == "ragas" for name in names)


def test_prices_are_dated_and_matched_by_model_prefix() -> None:
    key, price = ragas_eval.price_for("gpt-6-sol-2026-09-30")
    assert key == "gpt-6-sol" and price.read_on == "2026-10-25"
    assert ragas_eval.price_for("models/gemini-3.8-flash")[0] == "gemini-3.8-flash"
    with pytest.raises(ragas_eval.UnpricedModel):
        ragas_eval.price_for("claude-sonnet-5-5")
    with pytest.raises(ragas_eval.UnpricedModel):
        ragas_eval.price_for("gpt-6-solar")


def test_usage_cost_counts_cached_input_and_output() -> None:
    usage = {
        "gpt-6-sol": {
            "input_tokens": 1_000_000,
            "output_tokens": 100_000,
            "input_token_details": {"cache_read": 500_000},
        },
        "gemini-3.8-flash": {"input_tokens": 1_000_000, "output_tokens": 0},
    }
    expected = 0.5 * 2.00 + 0.5 * 0.20 + 0.1 * 10.00 + 0.75
    assert ragas_eval.usage_cost(usage) == pytest.approx(expected)
    assert ragas_eval.plain_usage(usage)["gpt-6-sol"]["output_tokens"] == 100_000


def test_generator_choices_exclude_unpriced_providers(tmp_path: Path) -> None:
    settings = Settings(_env_file=tmp_path / "absent.env")  # type: ignore[call-arg]
    with pytest.raises(ValueError):
        ragas_eval.make_generator(settings, "anthropic")


def test_scrub_removes_secrets_and_non_ascii() -> None:
    assert ragas_eval.scrub("key=abc123 caf" + chr(0xE9), ["abc123"]) == "key=[REDACTED] caf\\xe9"


def test_dry_run_set_is_a_labeled_development_set() -> None:
    data = ragas_eval.load_questions(ROOT / "evaluation" / "m2" / "dev_ragas_dry_run.json")
    assert data["set_type"] == "development"
    assert "must not reuse" in data["reuse_policy"]
    assert len(data["questions"]) == 5
    assert all(item["reference"] and item["reference_sections"] for item in data["questions"])


def test_retrieval_set_is_labeled_and_documented() -> None:
    folder = ROOT / "evaluation" / "m2"
    data = json.loads((folder / "dev_retrieval_questions.json").read_text(encoding="utf-8"))
    assert "development set" in data["authorship"]
    readme = (folder / "README.md").read_text(encoding="utf-8")
    assert "development sets" in readme and "must not reuse" in readme
    for path in folder.iterdir():
        assert path.read_text(encoding="utf-8").isascii()
