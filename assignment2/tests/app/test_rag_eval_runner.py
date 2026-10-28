"""Offline checks for the RAGAS entry point and the M2 development question sets.

No provider is called. The M9a graph-path runner is tested in
`test_eval_graph_path.py` and `test_eval_frozen_set.py`.
"""

from __future__ import annotations

import ast
import json
import os
from pathlib import Path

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


def test_dry_run_set_is_a_labeled_development_set() -> None:
    path = ROOT / "evaluation" / "m2" / "dev_ragas_dry_run.json"
    data = json.loads(path.read_text(encoding="utf-8"))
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
