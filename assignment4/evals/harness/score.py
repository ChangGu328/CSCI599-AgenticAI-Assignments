"""Scoring of a harness run: the snapshot of each task, exported as eval_ro, judged by M2's oracles.

This module, not the controller, is where gold is read: the oracles compare each task's gold file with
its snapshot (ADR 0042, item 10). The scores go into the result file with the per-field verdicts, a
count per class, the count of the generator's A-5 flag and the count of the A-5 gate's case set, so
that a reader can see strict success without rerunning.

The case set of the thin-slice gate A-5 (the owner's decision, prompt record 2026-11-25T08:31:05Z) is
every case that the generator flags (gold a5_subset) and every case of the superseding-amendment class
C05, which the flag leaves out because the specification makes all of them multi-hop; the set is a
property of the gold alone, never of a result. The harness selects it with --case-set a5.
"""

from __future__ import annotations

import json
from collections import Counter
from typing import Any

from evals.oracles import export, strict

from .run import ASSIGNMENT, Scorer, task_files

A5_ADDED_CLASSES = frozenset({"C05"})


def in_a5_gate(gold: dict[str, Any]) -> bool:
    """Whether a case belongs to the A-5 gate's case set: flagged by the generator or of class C05."""
    return bool(gold.get("a5_subset")) or gold.get("class") in A5_ADDED_CLASSES


def a5_gate_task_ids(set_name: str) -> list[str]:
    """The task ids of the A-5 gate's case set in a task set, read from its gold files."""
    gold_dir = ASSIGNMENT / "evals" / "gold" / set_name
    return sorted(
        path.stem
        for path in gold_dir.glob(f"{set_name}-*.json")
        if in_a5_gate(json.loads(path.read_text(encoding="utf-8")))
    )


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
    gate: Counter[str] = Counter()
    for task_id, snapshot in sorted(snapshots.items()):
        gold = json.loads((gold_dir / f"{task_id}.json").read_text(encoding="utf-8"))
        result = strict.score(gold, snapshot)
        per_task[task_id] = {"class": gold["class"], **result.as_json()}
        by_class[gold["class"]] += 1
        passed_by_class[gold["class"]] += int(result.passed)
        if gold.get("a5_subset"):
            a5["cases"] += 1
            a5["passed"] += int(result.passed)
        if in_a5_gate(gold):
            gate["cases"] += 1
            gate["passed"] += int(result.passed)
    total = sum(by_class.values())
    passed = sum(passed_by_class.values())
    return {
        "strict_success": {"passed": passed, "of": total},
        "by_class": {name: {"passed": passed_by_class[name], "of": count} for name, count in sorted(by_class.items())},
        "a5_subset": {"passed": a5["passed"], "of": a5["cases"]},
        "a5_gate": {"passed": gate["passed"], "of": gate["cases"]},
        "tasks": per_task,
    }
