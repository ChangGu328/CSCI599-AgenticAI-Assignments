"""Scoring of a harness run: the snapshot of each task, exported as eval_ro, judged by M2's oracles.

This module, not the controller, is where gold is read: the oracles compare each task's gold file with
its snapshot (ADR 0042, item 10). The scores go into the result file with the per-field verdicts, a
count per class and the A-5 subset's count, so that a reader can see strict success without rerunning.
"""

from __future__ import annotations

import json
from collections import Counter
from typing import Any

from evals.oracles import export, strict

from .run import ASSIGNMENT, Scorer, task_files


def oracle_scorer(database_url: str, set_name: str) -> Scorer:
    """A scorer that exports the snapshots of the set's tasks and runs every oracle on each."""

    def score(rows: list[dict[str, Any]]) -> dict[str, Any]:
        wanted = {row["task_id"] for row in rows}
        paths = [path for path in task_files(set_name) if path.stem in wanted]
        refs = [export.read_task(path) for path in paths]
        connection = export.connect(database_url)
        try:
            snapshots = export.export_snapshots(connection, refs)
        finally:
            connection.close()
        return score_snapshots(set_name, snapshots)

    return score


def score_snapshots(set_name: str, snapshots: dict[str, Any]) -> dict[str, Any]:
    gold_dir = ASSIGNMENT / "evals" / "gold" / set_name
    per_task: dict[str, Any] = {}
    by_class: Counter[str] = Counter()
    passed_by_class: Counter[str] = Counter()
    a5: Counter[str] = Counter()
    for task_id, snapshot in sorted(snapshots.items()):
        gold = json.loads((gold_dir / f"{task_id}.json").read_text(encoding="utf-8"))
        result = strict.score(gold, snapshot)
        per_task[task_id] = {"class": gold["class"], **result.as_json()}
        by_class[gold["class"]] += 1
        passed_by_class[gold["class"]] += int(result.passed)
        if gold.get("a5_subset"):
            a5["cases"] += 1
            a5["passed"] += int(result.passed)
    total = sum(by_class.values())
    passed = sum(passed_by_class.values())
    return {
        "strict_success": {"passed": passed, "of": total},
        "by_class": {name: {"passed": passed_by_class[name], "of": count} for name, count in sorted(by_class.items())},
        "a5_subset": {"passed": a5["passed"], "of": a5["cases"]},
        "tasks": per_task,
    }
