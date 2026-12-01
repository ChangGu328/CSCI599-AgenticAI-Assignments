#!/usr/bin/env python3
"""The second A2A go or no-go at the M7 exit (check T-GATE-18).

    python3 scripts/a2a_gate.py --decision planning/decisions/NNNN-....md --report FILE

Reads one decision record and the event ledger. Any other record that states the decision must be one that it
supersedes. The record states its decision on a line of the form
"- Second go or no-go: go" (or "no-go"). A go lists, in a table of two columns, every other M7 row of
planning/TEST_PLAN.md with its evidence file under planning/evidence/: one line per row id and file. Each file must
exist and must not state a failure: a JSON report whose `check`, `check_id` or `checks` names the row must have its
`pass` or `passed` true there. The record's decision event must be in the ledger, and no event that seals the
test-set specification may precede it (an event whose summary says that it seals the test-set specification).

The report is JSON written to a new file. Standard library only. Exit status 0 when the check passes, 1 when it does
not, 2 when an input cannot be read.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

ASSIGNMENT = Path(__file__).resolve().parent.parent
CHECK = "T-GATE-18"
ROW = re.compile(r"^\| (T-[A-Z0-9]+-\d+|GV-\d+) \|.*\| (M\d+) \| [^|]* \| [^|]* \|\s*$", re.ASCII)
CITED = re.compile(r"^\| (T-[A-Z0-9]+-\d+|GV-\d+) \| `?(planning/evidence/[A-Za-z0-9._/-]+)`? \|\s*$", re.ASCII)
DECISION = re.compile(r"^- Second go or no-go: (go|no-go)\.?\s*$", re.MULTILINE)
SEALS = re.compile(r"\bseal(?:s|ed|ing)?\b[^.]*\btest-set specification\b", re.IGNORECASE)


def m7_rows(plan: str) -> list[str]:
    return [m.group(1) for line in plan.splitlines() if (m := ROW.match(line)) and m.group(2) == "M7"]


def cited_files(record: str) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for line in record.splitlines():
        match = CITED.match(line)
        if match:
            found.setdefault(match.group(1), []).append(match.group(2))
    return found


def states_failure(row: str, body: Any) -> bool | None:
    """Whether a JSON report says that the row failed; None when it states nothing about the row."""
    if not isinstance(body, Mapping):
        return None
    for holder in (body.get("checks"), body.get("results")):
        if isinstance(holder, Mapping) and isinstance(holder.get(row), Mapping):
            part = holder[row]
            return not bool(part.get("pass", part.get("passed", False)))
    if row in (body.get("check"), body.get("check_id")):
        return not bool(body.get("pass", body.get("passed", False)))
    return None


def seal_events(events: Sequence[Mapping[str, Any]]) -> list[str]:
    return [str(event["id"]) for event in events if SEALS.search(str(event.get("summary") or ""))]


def check(decision: Path) -> dict[str, Any]:
    record = decision.read_text(encoding="ascii")
    relative = decision.resolve().relative_to(ASSIGNMENT).as_posix()
    stated = DECISION.findall(record)
    others = [row for row in m7_rows((ASSIGNMENT / "planning" / "TEST_PLAN.md").read_text("utf-8")) if row != CHECK]
    cited = cited_files(record)
    listed: list[dict[str, Any]] = []
    for row in others:
        files = []
        for name in cited.get(row, []):
            path = ASSIGNMENT / name
            body: Any = None
            if path.is_file() and path.suffix == ".json":
                body = json.loads(path.read_text(encoding="utf-8"))
            files.append(
                {
                    "path": name,
                    "exists": path.exists(),
                    "sha256": hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None,
                    "states_failure": states_failure(row, body),
                }
            )
        good = bool(files) and all(file["exists"] and file["states_failure"] is not True for file in files)
        listed.append(
            {"row": row, "evidence": files, "pass": good and any(file["states_failure"] is False for file in files)}
        )
    events = [
        json.loads(path.read_text(encoding="utf-8"))
        for path in sorted((ASSIGNMENT / "planning" / "events").glob("*.json"))
    ]
    own = [
        event
        for event in events
        if event.get("kind") == "decision" and any(item.get("path") == relative for item in event.get("evidence") or [])
    ]
    seals = seal_events(events)
    recorded = min((str(event["id"]) for event in own), default="")
    go = stated == ["go"]
    superseded = {
        f"{int(number):04d}"
        for line in record.splitlines()
        if line.startswith("- Supersedes:")
        for number in re.findall(r"ADR (\d+)", line)
    }
    others_stating = [
        path.name
        for path in sorted((ASSIGNMENT / "planning" / "decisions").glob("*.md"))
        if path.name != decision.name and DECISION.search(path.read_text(encoding="ascii"))
    ]
    criteria = [
        {
            "name": "one decision record in force states go or no-go",
            "pass": len(stated) == 1 and all(name[:4] in superseded for name in others_stating),
            "stated": stated,
            "superseded": others_stating,
        },
        {
            "name": "its ledger event precedes the event that seals the test-set specification",
            "pass": bool(own) and all(recorded < seal for seal in seals),
            "event": recorded,
            "seal_events": seals,
            "note": None if seals else "no event seals the test-set specification yet",
        },
        {
            "name": "a go cites passing evidence for every other M7 row, each listed by row id with its evidence file",
            "pass": bool(others) and (not go or all(item["pass"] for item in listed)),
            "rows": len(others),
            "failing": [item["row"] for item in listed if not item["pass"]],
        },
    ]
    return {
        "schema": "a4-gate-check/1",
        "check": CHECK,
        "decision": relative,
        "decision_sha256": hashlib.sha256(decision.read_bytes()).hexdigest(),
        "rows": listed,
        "criteria": criteria,
        "pass": all(item["pass"] for item in criteria),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--decision", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    arguments = parser.parse_args(argv)
    try:
        report = check(arguments.decision)
    except (OSError, ValueError) as error:
        print(f"cannot read an input: {type(error).__name__}", file=sys.stderr)
        return 2
    with arguments.report.open("x", encoding="ascii") as handle:
        handle.write(json.dumps(report, indent=2, sort_keys=True) + "\n")
    for item in report["criteria"]:
        print(f"{'PASS' if item['pass'] else 'FAIL'}  {item['name']}")
    return 0 if report["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
