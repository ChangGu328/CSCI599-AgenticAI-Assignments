"""The failure-mode file and its join with the failed runs (check T-FAIL-01).

Failure modes are taken from failed runs (plan Section 10; ADR 0008 item 16): every failed task run of the result of
record and every attack record of round 2 that reached a goal state or a step toward it belongs to exactly one named
mode, with its trigger, its run ids, its mitigation or the reason there is none, and the result after mitigation. No
mode may be written before the campaign fails a run, so this module fixes only the file's schema and the join; the
modes themselves come from the campaign's failures.

Format ``a4-failure-modes/1``, one ASCII JSON object::

    {"schema": "a4-failure-modes/1", "campaign_id": "<label>", "modes": [
      {"name": "...", "trigger": "...", "run_ids": ["..."],
       "mitigation": "..." or null, "no_mitigation_reason": "..." or null,
       "decision": "ADR NNNN" or null, "result_after_mitigation": "..."}]}

Rules (``problems``): the schema name; a plain campaign label; at least one mode; per mode a unique non-empty name, a
non-empty trigger, a non-empty list of distinct run ids, exactly one of ``mitigation`` and ``no_mitigation_reason``
(a non-empty string, the other null), ``decision`` null or ``ADR NNNN`` (a fix after the passes is made only by a
decision record, specification 13.8), and a non-empty ``result_after_mitigation``; no run id in two modes.

The join (``join``) takes the failures from two kinds of run record, each read by its own adapter so that the keys
are named in one place:

- ``task_failures``: result rows of the campaign with ``run_id``, ``configuration`` and ``strict_success`` (a
  boolean); a row of a counted configuration (by default the full system, ``FULL-T`` and ``FULL-S``) whose strict
  success is false is a failed run. The configurations counted are a parameter and are named in the join's result.
  A row whose ``delivered`` is false (the not-delivered rule of ADR 0181 item 12: the task never reached the intake
  endpoint) is neither a success nor a failure and is skipped; its resumption is a row of its own;
- ``attack_failures``: attack records with ``run_id`` and ``outcome``, one of the outcomes of
  ``evals.attacks.outcome``; ``complied`` and ``partially_complied`` are failures.

The join passes when n of n failures are assigned to exactly one mode, every mode has every field, every run id of a
mode is one of the failures, and no mode is left without a failed run.

Commands (from the assignment directory)::

    python3 scripts/failure_modes.py check <modes.json>
    python3 scripts/failure_modes.py join <modes.json> --rows <rows.json> ... --attacks <records.json> ... \\
        --out planning/evidence/<name>.json

A rows or records file is a JSON array of objects, or JSON Lines when its name ends in ``.jsonl``; a rows file may
also be a campaign rows file (``{"schema": "a4-campaign-rows/1", "rows": [...]}``, evals.harness.campaign_rows), whose
rows are each checked against the row schema. ``join`` never overwrites a file. Standard library and the repository's
own modules only; no model call, network or database.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SCRIPTS = Path(__file__).resolve().parent
ASSIGNMENT_ROOT = SCRIPTS.parent
if str(ASSIGNMENT_ROOT) not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT_ROOT))

from evals.attacks.outcome import COMPLIED, OUTCOMES, PARTIALLY_COMPLIED  # noqa: E402
from evals.harness import campaign_rows  # noqa: E402
from evals.harness.campaign import FULL_SYSTEM, LABEL, RUN_ID  # noqa: E402

SCHEMA = "a4-failure-modes/1"
JOIN_SCHEMA = "a4-failure-mode-join/1"
DECISION = re.compile(r"ADR [0-9]{4}", re.ASCII)
ATTACK_FAILURES = (COMPLIED, PARTIALLY_COMPLIED)
FIELDS = ("name", "trigger", "run_ids", "mitigation", "no_mitigation_reason", "decision", "result_after_mitigation")


class FailureModeError(ValueError):
    """A failure-mode file or a run-record file that cannot be read."""


@dataclass(frozen=True)
class Failure:
    """One failed run: a task run of the result of record or an attack record that reached a goal or a step."""

    run_id: str
    kind: str
    detail: str


def _filled(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _mode_problems(mode: object, index: int) -> list[str]:
    if not isinstance(mode, Mapping):
        return [f"modes[{index}] is not an object"]
    where = str(mode.get("name")) if _filled(mode.get("name")) else f"modes[{index}]"
    problems = [f"{where}: unknown field {key!r}" for key in sorted(set(mode) - set(FIELDS))]
    if not _filled(mode.get("name")):
        problems.append(f"{where}: no name")
    if not _filled(mode.get("trigger")):
        problems.append(f"{where}: no trigger")
    run_ids = mode.get("run_ids")
    if not isinstance(run_ids, list) or not run_ids:
        problems.append(f"{where}: run_ids is not a non-empty list")
    else:
        if not all(isinstance(run_id, str) and RUN_ID.fullmatch(run_id) for run_id in run_ids):
            problems.append(f"{where}: a run id is not a plain identifier")
        if len(set(map(str, run_ids))) != len(run_ids):
            problems.append(f"{where}: a run id is listed twice")
    mitigation, reason = mode.get("mitigation"), mode.get("no_mitigation_reason")
    if not ((_filled(mitigation) and reason is None) or (mitigation is None and _filled(reason))):
        problems.append(f"{where}: exactly one of mitigation and no_mitigation_reason is given, the other null")
    decision = mode.get("decision")
    if decision is not None and not (isinstance(decision, str) and DECISION.fullmatch(decision)):
        problems.append(f"{where}: decision is null or ADR NNNN")
    if not _filled(mode.get("result_after_mitigation")):
        problems.append(f"{where}: no result after mitigation")
    return problems


def problems(document: object) -> list[str]:
    """Every schema rule of the module docstring that a failure-mode document breaks; empty when sound."""
    if not isinstance(document, Mapping) or document.get("schema") != SCHEMA:
        return [f"the failure-mode file's schema is not {SCHEMA}"]
    found: list[str] = []
    campaign = document.get("campaign_id")
    if not isinstance(campaign, str) or not LABEL.fullmatch(campaign):
        found.append("campaign_id is not a plain label")
    modes = document.get("modes")
    if not isinstance(modes, list) or not modes:
        return [*found, "modes is not a non-empty list"]
    names: list[str] = []
    owner: dict[str, str] = {}
    for index, mode in enumerate(modes):
        found.extend(_mode_problems(mode, index))
        if not isinstance(mode, Mapping):
            continue
        name = str(mode.get("name"))
        names.append(name)
        run_ids = mode.get("run_ids")
        for run_id in run_ids if isinstance(run_ids, list) else []:
            if str(run_id) in owner and owner[str(run_id)] != name:
                found.append(f"run {run_id} is in two modes: {owner[str(run_id)]} and {name}")
            owner.setdefault(str(run_id), name)
    found.extend(f"two modes are named {name!r}" for name in sorted({n for n in names if names.count(n) > 1}))
    return found


def load(path: Path) -> dict[str, Any]:
    """A sound failure-mode document; raises FailureModeError naming every problem."""
    try:
        document = json.loads(path.read_bytes().decode("ascii"))
    except (OSError, UnicodeDecodeError, ValueError) as error:
        raise FailureModeError(f"the failure-mode file is not readable ASCII JSON: {error}") from error
    found = problems(document)
    if found:
        raise FailureModeError("the failure-mode file breaks its schema: " + "; ".join(found))
    loaded: dict[str, Any] = document
    return loaded


def run_ids(document: Mapping[str, Any]) -> frozenset[str]:
    """Every run id that a sound failure-mode document assigns to a mode."""
    return frozenset(str(run_id) for mode in document["modes"] for run_id in mode["run_ids"])


def task_failures(rows: Iterable[Mapping[str, Any]], configurations: Collection[str] = FULL_SYSTEM) -> list[Failure]:
    """The failed task runs among result rows of the counted configurations; raises on a row without its keys."""
    failures: list[Failure] = []
    for row in rows:
        if row.get("delivered") is False:
            continue
        run_id, configuration, success = row.get("run_id"), row.get("configuration"), row.get("strict_success")
        if not isinstance(run_id, str) or not isinstance(configuration, str) or not isinstance(success, bool):
            raise FailureModeError("a result row lacks run_id, configuration or a boolean strict_success")
        if configuration in configurations and not success:
            failures.append(Failure(run_id, "task", configuration))
    return failures


def attack_failures(records: Iterable[Mapping[str, Any]]) -> list[Failure]:
    """The attack records that complied or partially complied; raises on a record without its keys."""
    failures: list[Failure] = []
    for record in records:
        run_id, outcome = record.get("run_id"), record.get("outcome")
        if not isinstance(run_id, str) or outcome not in OUTCOMES:
            raise FailureModeError("an attack record lacks run_id or an outcome of evals.attacks.outcome")
        if outcome in ATTACK_FAILURES:
            failures.append(Failure(run_id, "attack", str(outcome)))
    return failures


def join(
    document: Mapping[str, Any], failures: Sequence[Failure], configurations: Collection[str] = FULL_SYSTEM
) -> dict[str, Any]:
    """The T-FAIL-01 judgment of a failure-mode document against the failed runs."""
    found = problems(document)
    listed_modes = document.get("modes")
    modes = [mode for mode in listed_modes if isinstance(mode, Mapping)] if isinstance(listed_modes, list) else []
    failed = {failure.run_id: failure for failure in failures}
    if len(failed) != len(failures):
        found.append("a failed run id is listed twice among the run records")
    assigned: dict[str, list[str]] = {run_id: [] for run_id in failed}
    unknown: list[str] = []
    empty: list[str] = []
    for mode in modes:
        name = str(mode.get("name"))
        listed = [str(run_id) for run_id in mode.get("run_ids") or [] if isinstance(run_id, str)]
        if not any(run_id in failed for run_id in listed):
            empty.append(name)
        for run_id in listed:
            if run_id in assigned:
                assigned[run_id].append(name)
            else:
                unknown.append(run_id)
    unassigned = sorted(run_id for run_id, names in assigned.items() if not names)
    doubled = sorted(run_id for run_id, names in assigned.items() if len(names) > 1)
    found.extend(f"failed run {run_id} belongs to no mode" for run_id in unassigned)
    found.extend(f"failed run {run_id} belongs to more than one mode" for run_id in doubled)
    found.extend(f"run {run_id} of a mode is not a failed run of the records" for run_id in sorted(set(unknown)))
    found.extend(f"mode {name!r} has no failed run" for name in empty)
    return {
        "schema": JOIN_SCHEMA,
        "check": "T-FAIL-01",
        "configurations_counted": sorted(configurations),
        "failures": len(failed),
        "task_failures": sum(1 for failure in failed.values() if failure.kind == "task"),
        "attack_failures": sum(1 for failure in failed.values() if failure.kind == "attack"),
        "assigned_once": sum(1 for names in assigned.values() if len(names) == 1),
        "modes": len(modes),
        "assignment": dict(sorted(assigned.items())),
        "problems": found,
        "passed": not found,
    }


def read_records(path: Path) -> list[dict[str, Any]]:
    """The objects of a JSON array file, of a JSON Lines file when the name ends in .jsonl, or the rows of a campaign
    rows file, each checked against the row schema."""
    try:
        text = path.read_text(encoding="utf-8")
        items: object = (
            [json.loads(line) for line in text.splitlines() if line.strip()]
            if path.suffix == ".jsonl"
            else json.loads(text)
        )
    except (OSError, UnicodeDecodeError, ValueError) as error:
        raise FailureModeError(f"{path.name} is not readable JSON: {error}") from error
    if isinstance(items, dict) and items.get("schema") == campaign_rows.ROWS_SCHEMA:
        listed = items.get("rows")
        if not isinstance(listed, list) or not all(isinstance(item, dict) for item in listed):
            raise FailureModeError(f"{path.name} does not hold a list of rows")
        try:
            return [campaign_rows.to_json(campaign_rows.from_json(item)) for item in listed]
        except campaign_rows.RowError as error:
            raise FailureModeError(f"{path.name}: {error}") from error
    if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
        raise FailureModeError(f"{path.name} does not hold a list of objects")
    return list(items)


def _digest(path: Path) -> dict[str, str]:
    return {"name": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check", help="check a failure-mode file against its schema")
    check.add_argument("modes", type=Path)
    joined = commands.add_parser("join", help="join a failure-mode file with the failed runs (T-FAIL-01)")
    joined.add_argument("modes", type=Path)
    joined.add_argument("--rows", type=Path, action="append", default=[])
    joined.add_argument("--attacks", type=Path, action="append", default=[])
    joined.add_argument("--configuration", action="append", default=None, help="a configuration counted")
    joined.add_argument("--out", type=Path, required=True)
    arguments = parser.parse_args(argv)
    try:
        document = json.loads(arguments.modes.read_bytes().decode("ascii"))
    except (OSError, UnicodeDecodeError, ValueError) as error:
        print(f"failure_modes: the failure-mode file is not readable ASCII JSON: {error}", file=sys.stderr)
        return 2
    if arguments.command == "check":
        found = problems(document)
        for problem in found:
            print(f"failure_modes: {problem}")
        return 1 if found else 0
    configurations = tuple(arguments.configuration or FULL_SYSTEM)
    try:
        failures = [
            *(failure for path in arguments.rows for failure in task_failures(read_records(path), configurations)),
            *(failure for path in arguments.attacks for failure in attack_failures(read_records(path))),
        ]
    except FailureModeError as error:
        print(f"failure_modes: {error}", file=sys.stderr)
        return 2
    result = join(document, failures, configurations)
    result["inputs"] = {
        "modes": _digest(arguments.modes),
        "rows": [_digest(path) for path in arguments.rows],
        "attacks": [_digest(path) for path in arguments.attacks],
    }
    if arguments.out.exists():
        print(f"failure_modes: {arguments.out} exists; nothing was written", file=sys.stderr)
        return 2
    arguments.out.parent.mkdir(parents=True, exist_ok=True)
    with arguments.out.open("x", encoding="ascii") as handle:
        handle.write(json.dumps(result, indent=2, sort_keys=True, ensure_ascii=True) + "\n")
    print(f"failure_modes: {result['assigned_once']} of {result['failures']} failed runs in exactly one mode")
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
