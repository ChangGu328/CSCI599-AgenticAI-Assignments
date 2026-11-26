"""Citation precision and recall against the gold sections (check T-GATE-15; plan Section 4.3 exit checks).

A run's citations are the sections its final decisions cite (the snapshot citations whose in_final_decision is
true, as (document id, version hash, section number), the form of the clauses oracle); the gold sections are
each task's gold clauses. Over the tasks of a run, micro-averaged:

- precision: cited sections that are gold sections of their task, over all cited sections;
- recall: gold sections that the task's final decision cites, over all gold sections.

Each figure keeps its numerator and denominator, with the task count. A task whose snapshot holds no final
decision (a parked case) cites nothing: it adds to recall's denominator only. The offline replay recomputes
both figures from the snapshots stored in a result file, with no database and no model call. Standard library
only.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from fractions import Fraction
from pathlib import Path
from typing import Any

SCHEMA = "a4-citation-precision-recall/1"

type Section = tuple[str, str, str]


def _section(row: Mapping[str, Any]) -> Section:
    return (str(row["document_id"]), str(row["version_hash"]), str(row["section_number"]))


def cited_sections(snapshot: Mapping[str, Any]) -> set[Section]:
    rows = snapshot.get("citations") or []
    return {_section(row) for row in rows if row.get("in_final_decision") is True}


def gold_sections(gold: Mapping[str, Any]) -> set[Section]:
    return {_section(row) for row in gold.get("clauses") or []}


def score(pairs: Sequence[tuple[str, Mapping[str, Any], Mapping[str, Any]]]) -> dict[str, Any]:
    """Precision and recall over (task id, gold, snapshot) triples, with the counts and each task's sets."""
    true_cited = cited_total = true_gold = gold_total = 0
    tasks: dict[str, Any] = {}
    for task_id, gold, snapshot in pairs:
        cited = cited_sections(snapshot)
        expected = gold_sections(gold)
        hits = cited & expected
        true_cited += len(hits)
        cited_total += len(cited)
        true_gold += len(hits)
        gold_total += len(expected)
        tasks[task_id] = {"cited": len(cited), "gold": len(expected), "correct": len(hits)}
    return {
        "schema": SCHEMA,
        "tasks_scored": len(pairs),
        "precision": _ratio(true_cited, cited_total),
        "recall": _ratio(true_gold, gold_total),
        "per_task": tasks,
    }


def _ratio(numerator: int, denominator: int) -> dict[str, Any]:
    value = Fraction(numerator, denominator) if denominator else None
    return {
        "numerator": numerator,
        "denominator": denominator,
        "value": None if value is None else round(float(value), 6),
        "exact": None if value is None else f"{value.numerator}/{value.denominator}",
    }


def replay(result: Mapping[str, Any], gold_dir: Path) -> dict[str, Any]:
    """The offline replay: both figures recomputed from the snapshots a result file stores."""
    snapshots: Mapping[str, Any] = result["snapshots"]
    pairs = [
        (task_id, json.loads((gold_dir / f"{task_id}.json").read_text(encoding="utf-8")), snapshot)
        for task_id, snapshot in sorted(snapshots.items())
    ]
    return score(pairs)
