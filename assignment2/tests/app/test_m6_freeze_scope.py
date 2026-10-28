"""The freeze covers what a frozen run uses, and leaves out a2-m9's evaluation code
by name (coordinator decision 2026-10-28T01:27:34Z, ADR 0042 order).

`src/eval/ragas_eval.py` and the report files session a2-m9 adds are offline RAGAS
code. Neither the app nor the held-out evaluator nor the live T-MCP-04 tool imports
them, so their later changes must not make the freeze stale; every production
source, prompt, router rule, and dependency file stays frozen.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]


def freeze_module() -> Any:
    spec = importlib.util.spec_from_file_location(
        "freeze_record", ROOT / "scripts/freeze_record.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["freeze_record"] = module
    spec.loader.exec_module(module)
    return module


def test_the_groups_freeze_the_app_and_the_evaluators_and_name_the_rest() -> None:
    freeze = freeze_module()
    evaluators = freeze._hashes(freeze.EVALUATORS)
    every_source = freeze._hashes(freeze.APPLICATION)
    excluded = freeze._excluded(every_source, evaluators)
    assert {"src/eval/heldout.py", "src/eval/mcp_faults.py", "src/eval/__init__.py"} <= set(
        evaluators
    )
    assert "evaluation/m6/grader_tasks.json" in evaluators
    assert "src/eval/ragas_eval.py" in excluded
    assert not set(excluded) & set(evaluators)
    # Every production source stays in the application group.
    production = [n for n in every_source if not n.startswith("src/eval/")]
    assert "src/api/app.py" in production and "src/llm/rules.py" in production
    assert "src/agents/prompts.py" in production and "main.py" in production


def test_no_frozen_entry_module_imports_the_excluded_code() -> None:
    freeze = freeze_module()
    names = ["src/eval/ragas_eval.py", "src/eval/render.py", "src/eval/report.py"]
    assert freeze._loaded_excluded(names) == []


def test_an_import_of_excluded_code_is_detected() -> None:
    freeze = freeze_module()
    # src.config is imported by the app: named as excluded, the check reports it.
    assert freeze._loaded_excluded(["src/config.py"]) == ["src.config"]
