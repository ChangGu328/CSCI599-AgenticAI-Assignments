"""Citation precision and recall against the gold sections (check T-GATE-15; plan Section 4.3 exit checks).

    python3 -m evals.harness.citations --snapshots FILE --sha256 HEX --gold-dir DIR --run-id ID --build-id ID

A run's citations are the sections its final decisions cite (the snapshot citations whose in_final_decision is
true, as (document id, version hash, section number), the form of the clauses oracle); the gold sections are
each task's gold clauses. Over every task of the gold directory, micro-averaged:

- precision: cited sections that are gold sections of their task, over all cited sections;
- recall: gold sections that the task's final decision cites, over all gold sections.

Each figure keeps its numerator and denominator, with the task count, the run id and the build id. A task whose
snapshot holds no citation (a parked case) cites nothing: it adds to recall's denominator only. A task with no
snapshot, or whose snapshot holds no case, adds to recall's denominator as well and is listed as missing, and a
run with a missing task is never complete.

The offline replay recomputes both figures from the snapshots as evals.oracles.export wrote them to a side file
(schema a4-snapshot-export/1), in a process of its own with no database and no model call; it refuses a side
file whose SHA-256 is not the expected one. The command prints the recomputed figures as JSON and exits 1 when
the file is refused or a task is missing. Standard library only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections.abc import Mapping, Sequence
from fractions import Fraction
from pathlib import Path
from typing import Any

from evals.harness.results import print_result
from evals.oracles.export import EXPORT_SCHEMA

SCHEMA = "a4-citation-precision-recall/2"

type Section = tuple[str, str, str]


class ReplayError(Exception):
    """A side file from which no figure can be recomputed."""


def _section(row: Mapping[str, Any]) -> Section:
    return (str(row["document_id"]), str(row["version_hash"]), str(row["section_number"]))


def cited_sections(snapshot: Mapping[str, Any]) -> set[Section]:
    rows = snapshot.get("citations") or []
    return {_section(row) for row in rows if row.get("in_final_decision") is True}


def gold_sections(gold: Mapping[str, Any]) -> set[Section]:
    return {_section(row) for row in gold.get("clauses") or []}


def score(
    tasks: Sequence[tuple[str, Mapping[str, Any], Mapping[str, Any] | None]],
    *,
    run_id: str | None = None,
    build_id: str | None = None,
) -> dict[str, Any]:
    """Precision and recall over (task id, gold, snapshot or None) triples, with the counts, the run's ids, each
    task's counts and the tasks that have no snapshot or no case."""
    correct = cited_total = gold_total = 0
    per_task: dict[str, Any] = {}
    missing: list[str] = []
    for task_id, gold, snapshot in tasks:
        if task_id in per_task:
            raise ValueError(f"task {task_id} is given twice")
        if snapshot is None or snapshot.get("case") is None:
            missing.append(task_id)
        cited = cited_sections(snapshot) if snapshot is not None else set()
        expected = gold_sections(gold)
        hits = cited & expected
        correct += len(hits)
        cited_total += len(cited)
        gold_total += len(expected)
        per_task[task_id] = {"cited": len(cited), "gold": len(expected), "correct": len(hits)}
    return {
        "schema": SCHEMA,
        "run_id": run_id,
        "build_id": build_id,
        "tasks": len(per_task),
        "tasks_scored": len(per_task) - len(missing),
        "missing_tasks": missing,
        "precision": _ratio(correct, cited_total),
        "recall": _ratio(correct, gold_total),
        "per_task": per_task,
    }


def _ratio(numerator: int, denominator: int) -> dict[str, Any]:
    value = Fraction(numerator, denominator) if denominator else None
    return {
        "numerator": numerator,
        "denominator": denominator,
        "value": None if value is None else round(float(value), 6),
        "exact": None if value is None else f"{value.numerator}/{value.denominator}",
    }


def read_gold(gold_dir: Path) -> dict[str, dict[str, Any]]:
    """The gold labels of every task of a gold directory, by task id. A file that is not a gold file is refused: a
    task left out would shrink the recall denominator."""
    found: dict[str, dict[str, Any]] = {}
    for path in sorted(gold_dir.glob("*.json")):
        gold = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(gold, dict) or gold.get("schema") != "a4-gold/1":
            raise ReplayError(f"{path.name} is not a gold file of schema a4-gold/1")
        found[path.stem] = gold
    if not found:
        raise ReplayError("the gold directory holds no gold file")
    return found


def score_run(
    snapshots: Mapping[str, Mapping[str, Any]],
    gold: Mapping[str, Mapping[str, Any]],
    *,
    run_id: str | None,
    build_id: str | None,
) -> dict[str, Any]:
    """Both figures over every gold task; a snapshot of a task without gold is refused."""
    strangers = sorted(set(snapshots) - set(gold))
    if strangers:
        raise ReplayError(f"snapshots of tasks without gold: {', '.join(strangers[:5])}")
    triples = [(task_id, gold[task_id], snapshots.get(task_id)) for task_id in sorted(gold)]
    return score(triples, run_id=run_id, build_id=build_id)


def read_snapshots(data: bytes, sha256: str | None = None) -> dict[str, dict[str, Any]]:
    """The snapshots of a side file as evals.oracles.export renders it; the digest is compared when given."""
    digest = hashlib.sha256(data).hexdigest()
    if sha256 is not None and digest != sha256:
        raise ReplayError(f"the side file's SHA-256 is {digest}, not {sha256}")
    try:
        document = json.loads(data)
    except ValueError:
        raise ReplayError("the side file is not JSON") from None
    if not isinstance(document, dict) or document.get("schema") != EXPORT_SCHEMA:
        raise ReplayError(f"the side file is not of schema {EXPORT_SCHEMA}")
    snapshots = document.get("snapshots")
    if not isinstance(snapshots, dict) or not snapshots:
        raise ReplayError("the side file holds no snapshot")
    if not all(isinstance(snapshot, dict) for snapshot in snapshots.values()):
        raise ReplayError("the side file holds a snapshot that is no object")
    return snapshots


def replay(
    path: Path, gold_dir: Path, *, sha256: str | None, run_id: str | None = None, build_id: str | None = None
) -> dict[str, Any]:
    """The offline replay: both figures recomputed from the side file's snapshots and the gold directory."""
    data = path.read_bytes()
    snapshots = read_snapshots(data, sha256)
    result = score_run(snapshots, read_gold(gold_dir), run_id=run_id, build_id=build_id)
    return {**result, "snapshots_sha256": hashlib.sha256(data).hexdigest()}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python3 -m evals.harness.citations",
        description="Recompute citation precision and recall offline from exported snapshots and gold.",
    )
    parser.add_argument("--snapshots", required=True, type=Path, help="side file of schema a4-snapshot-export/1")
    parser.add_argument("--sha256", required=True, help="the side file's SHA-256 as the report records it")
    parser.add_argument("--gold-dir", required=True, type=Path)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--build-id", required=True)
    arguments = parser.parse_args(argv)
    try:
        result = replay(
            arguments.snapshots,
            arguments.gold_dir,
            sha256=arguments.sha256,
            run_id=arguments.run_id,
            build_id=arguments.build_id,
        )
    except (OSError, ReplayError) as error:
        print_result({"schema": SCHEMA, "error": str(error)}, indent=None)
        return 1
    print_result(result)
    return 1 if result["missing_tasks"] else 0


if __name__ == "__main__":
    sys.exit(main())
