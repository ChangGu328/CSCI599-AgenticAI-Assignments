#!/usr/bin/env python3
"""The seal of the test-set specification and of the test set (check T-GATE-52).

    python3 scripts/seal_gate.py --spec planning/evidence/<sealed specification>.md
        --decision planning/decisions/NNNN-....md --seal-record planning/evidence/<seal record>.json --report FILE
        [--draft planning/evidence/m2-test-set-specification-draft-v4-20261121.md]
        [--manifest evals/manifests/sealed.json]

Reads the event ledger, Git-tracked files and the set under the assignment directory, and judges the pass condition
of T-GATE-52 literally:

1. The seal event holds the SHA-256 of the sealed specification and of the test set, equal to the files. The seal
   event is the one event whose summary says that it seals the test-set specification (the reading of
   scripts/a2a_gate.py, so T-GATE-18 and this check see the same event). It must pin the sealed specification with
   the file's digest, and its summary must state that digest and the set digest, the SHA-256 of the set manifest.
   The manifest must be a digest list of objects with path and sha256, sorted by path, whose every digest equals its
   file, with no file of the set left out; the set must hold 120 task files, 10 per class (the class read from each
   task's gold file).
2. The diff from the M2 draft is empty or touches only the A2A-dependent section. The draft is the file that the M2
   event of T-GATE-50 pins, with the pinned digest. Every line that the unified diff removes lies in Section 10 of
   the draft and every line it adds lies in Section 10 of the sealed specification (from the heading
   "## 10. " to the heading "## 11. ").
3. The diff is reproduced verbatim in a decision record: the record holds a fenced block marked diff whose text
   equals the unified diff (difflib, three lines of context, the two file names as labels). Its decision event pins
   it with the file's digest and precedes the seal event (SPEC 12.2 step 10).

It also checks the seal record of SPEC 12.2 step 9 that the seal event pins: the hashes of the draft, of the sealed
specification and of the drafting record; the A2A decision record and its event; the seal decision record; and the
seal-run record of scripts/world_release.py seal, pinned too, which passed and names the same set digest.

The report is JSON written to a new file. Standard library only. Exit status 0 when the check passes, 1 when it does
not, 2 when an input cannot be read.
"""

from __future__ import annotations

import argparse
import collections
import difflib
import hashlib
import json
import re
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

ASSIGNMENT = Path(__file__).resolve().parent.parent
CHECK = "T-GATE-52"
DRAFT = "planning/evidence/m2-test-set-specification-draft-v4-20261121.md"
DRAFTING_RECORD = "planning/evidence/m2-test-set-specification-drafting-record-v4-20261121.json"
MANIFEST = "evals/manifests/sealed.json"
SET = "sealed"
SET_DIRECTORIES = tuple(f"evals/{part}/{SET}" for part in ("worlds", "tasks", "meta", "gold", "sequences"))
TASKS = 120
PER_CLASS = 10
CLASSES = tuple(f"C{number:02d}" for number in range(1, 13))
SEALS = re.compile(r"\bseal(?:s|ed|ing)?\b[^.]*\btest-set specification\b", re.IGNORECASE)
HEX = re.compile(r"\b[0-9a-f]{64}\b")
SECTION_START = re.compile(r"^## 10\. ")
SECTION_END = re.compile(r"^## 11\. ")
DIFF_BLOCK = re.compile(r"^```diff\n(.*?)^```\s*$", re.MULTILINE | re.DOTALL)
HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
SEAL_RECORD_SCHEMA = "a4-seal-record/1"
SEAL_RUN_SCHEMA = "a4-seal-run/1"


class InputError(Exception):
    """An input cannot be read."""


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_bytes(root: Path, relative: str) -> bytes:
    try:
        return (root / relative).read_bytes()
    except OSError as error:
        raise InputError(f"{relative}: {error.strerror or error}") from error


def read_events(root: Path) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for path in sorted((root / "planning" / "events").glob("*.json")):
        try:
            event = json.loads(path.read_bytes())
        except (OSError, ValueError) as error:
            raise InputError(f"{path.name}: {error}") from error
        if isinstance(event, dict):
            events.append(event)
    events.sort(key=lambda event: (str(event.get("recorded_at_utc", "")), str(event.get("id", ""))))
    return events


def pins(event: Mapping[str, Any]) -> dict[str, str]:
    return {
        str(item.get("path")): str(item.get("sha256"))
        for item in event.get("evidence") or []
        if isinstance(item, Mapping)
    }


def section_10(lines: Sequence[str]) -> range:
    """The 1-based line numbers of Section 10, from its heading to the line before Section 11's heading."""
    start = next((index for index, line in enumerate(lines, 1) if SECTION_START.match(line)), None)
    end = next((index for index, line in enumerate(lines, 1) if SECTION_END.match(line)), None)
    if start is None or end is None or end <= start:
        return range(0)
    return range(start, end)


def unified_diff(draft: str, sealed: str, draft_name: str, sealed_name: str) -> str:
    return "".join(
        difflib.unified_diff(
            draft.splitlines(keepends=True), sealed.splitlines(keepends=True), draft_name, sealed_name, n=3
        )
    )


def changed_lines(diff: str) -> tuple[list[int], list[int]]:
    """The draft line numbers that the diff removes and the sealed line numbers that it adds."""
    removed: list[int] = []
    added: list[int] = []
    old = new = 0
    for line in diff.splitlines():
        if line.startswith(("--- ", "+++ ")) and not old and not new:
            continue
        hunk = HUNK.match(line)
        if hunk:
            old, new = int(hunk.group(1)), int(hunk.group(3))
            continue
        if line.startswith("-"):
            removed.append(old)
            old += 1
        elif line.startswith("+"):
            added.append(new)
            new += 1
        elif line.startswith(" ") or line == "":
            old += 1
            new += 1
    return removed, added


def criterion(name: str, passed: bool, **observed: Any) -> dict[str, Any]:
    return {"name": name, "pass": bool(passed), **observed}


def judge_manifest(root: Path, manifest_relative: str) -> tuple[dict[str, Any], str | None]:
    """The manifest criterion and the set digest (None when the manifest cannot be read)."""
    problems: list[str] = []
    try:
        data = read_bytes(root, manifest_relative)
        entries = json.loads(data)
    except (InputError, ValueError) as error:
        return criterion(
            "the set manifest lists every file of the set with its digest", False, problems=[str(error)]
        ), None
    if not isinstance(entries, list) or not all(
        isinstance(entry, dict) and set(entry) == {"path", "sha256"} for entry in entries
    ):
        problems.append("the manifest is not a list of objects with exactly path and sha256")
        entries = [entry for entry in entries if isinstance(entry, dict)] if isinstance(entries, list) else []
    paths = [str(entry.get("path")) for entry in entries]
    if paths != sorted(paths):
        problems.append("the manifest is not sorted by path")
    if len(set(paths)) != len(paths):
        problems.append("the manifest lists a path twice")
    on_disk = sorted(
        path.relative_to(root).as_posix()
        for directory in SET_DIRECTORIES
        for path in (root / directory).rglob("*")
        if path.is_file()
    )
    missing = sorted(set(on_disk) - set(paths))
    absent = sorted(set(paths) - set(on_disk))
    changed = [
        str(entry.get("path"))
        for entry in entries
        if str(entry.get("path")) in on_disk
        and sha256_bytes((root / str(entry.get("path"))).read_bytes()) != entry.get("sha256")
    ]
    for label, found in (("unlisted", missing), ("missing", absent), ("changed", changed)):
        if found:
            problems.append(f"{len(found)} {label} file(s): {', '.join(found[:5])}")
    digest = sha256_bytes(data)
    return (
        criterion(
            "the set manifest lists every file of the set with its digest, and every digest equals its file",
            not problems,
            manifest=manifest_relative,
            files=len(paths),
            set_sha256=digest,
            problems=problems,
        ),
        digest,
    )


def judge_tasks(root: Path) -> dict[str, Any]:
    tasks = sorted((root / "evals" / "tasks" / SET).glob("*.json"))
    classes: collections.Counter[str] = collections.Counter()
    problems: list[str] = []
    for task in tasks:
        gold = root / "evals" / "gold" / SET / task.name
        try:
            klass = json.loads(gold.read_bytes()).get("class")
        except (OSError, ValueError, AttributeError) as error:
            problems.append(f"{task.name}: no gold class ({error})")
            continue
        classes[str(klass)] += 1
    counts = {klass: classes.get(klass, 0) for klass in CLASSES}
    extra = sorted(set(classes) - set(CLASSES))
    passed = len(tasks) == TASKS and all(count == PER_CLASS for count in counts.values()) and not extra and not problems
    return criterion(
        f"the test set holds {TASKS} task files, {PER_CLASS} per class",
        passed,
        tasks=len(tasks),
        per_class=counts,
        unknown_classes=extra,
        problems=problems,
    )


def run(
    root: Path,
    spec_relative: str,
    decision_relative: str,
    seal_record_relative: str,
    draft_relative: str = DRAFT,
    manifest_relative: str = MANIFEST,
) -> dict[str, Any]:
    events = read_events(root)
    spec_data = read_bytes(root, spec_relative)
    spec_sha = sha256_bytes(spec_data)
    draft_data = read_bytes(root, draft_relative)
    draft_sha = sha256_bytes(draft_data)
    decision_data = read_bytes(root, decision_relative)
    decision_sha = sha256_bytes(decision_data)
    criteria: list[dict[str, Any]] = []

    # 1. The seal event.
    seal_events = [event for event in events if SEALS.search(str(event.get("summary", "")))]
    seal = seal_events[0] if len(seal_events) == 1 else None
    criteria.append(
        criterion(
            "exactly one event seals the test-set specification",
            seal is not None,
            seal_events=[str(event.get("id")) for event in seal_events],
        )
    )
    summary = str(seal.get("summary", "")) if seal else ""
    summary_digests = set(HEX.findall(summary))
    seal_pins = pins(seal) if seal else {}
    criteria.append(
        criterion(
            "the seal event pins the sealed specification with the file's SHA-256 and states it",
            seal_pins.get(spec_relative) == spec_sha and spec_sha in summary_digests,
            spec=spec_relative,
            file_sha256=spec_sha,
            pinned_sha256=seal_pins.get(spec_relative),
            stated=spec_sha in summary_digests,
        )
    )
    manifest_result, set_sha = judge_manifest(root, manifest_relative)
    criteria.append(manifest_result)
    criteria.append(
        criterion(
            "the seal event states the set digest, the SHA-256 of the set manifest",
            set_sha is not None and set_sha in summary_digests,
            set_sha256=set_sha,
        )
    )
    criteria.append(judge_tasks(root))

    # 2. The diff from the M2 draft.
    draft_events = [
        str(event.get("id"))
        for event in events
        if pins(event).get(draft_relative) == draft_sha and "T-GATE-50" in str(event.get("summary", ""))
    ]
    criteria.append(
        criterion(
            "the M2 draft is the file that the T-GATE-50 event pins, with the pinned digest",
            bool(draft_events),
            draft=draft_relative,
            sha256=draft_sha,
            events=draft_events,
        )
    )
    draft_text = draft_data.decode("ascii", errors="replace")
    spec_text = spec_data.decode("ascii", errors="replace")
    diff = unified_diff(draft_text, spec_text, Path(draft_relative).name, Path(spec_relative).name)
    removed, added = changed_lines(diff)
    draft_section = section_10(draft_text.splitlines())
    spec_section = section_10(spec_text.splitlines())
    outside = [f"draft line {n}" for n in removed if n not in draft_section] + [
        f"sealed line {n}" for n in added if n not in spec_section
    ]
    criteria.append(
        criterion(
            "the diff from the M2 draft is empty or touches only Section 10, the A2A-dependent part",
            bool(draft_section) and bool(spec_section) and not outside,
            draft_section_10=[draft_section.start, draft_section.stop - 1] if draft_section else None,
            sealed_section_10=[spec_section.start, spec_section.stop - 1] if spec_section else None,
            removed_lines=len(removed),
            added_lines=len(added),
            outside=outside[:20],
            diff_sha256=sha256_bytes(diff.encode("utf-8")),
        )
    )

    # 3. The decision record.
    blocks = DIFF_BLOCK.findall(decision_data.decode("ascii", errors="replace"))
    criteria.append(
        criterion(
            "a decision record reproduces the diff verbatim",
            (bool(diff) and diff in blocks) or (not diff and not blocks),
            decision=decision_relative,
            diff_blocks=len(blocks),
        )
    )
    decision_events = [
        event
        for event in events
        if event.get("kind") == "decision" and pins(event).get(decision_relative) == decision_sha
    ]
    before_seal = bool(decision_events) and seal is not None and events.index(decision_events[0]) < events.index(seal)
    criteria.append(
        criterion(
            "the decision record's event pins it with the file's digest and precedes the seal event",
            before_seal,
            decision_events=[str(event.get("id")) for event in decision_events],
        )
    )

    # The seal record of SPEC 12.2 step 9 and the seal-run record.
    problems: list[str] = []
    try:
        record_data = read_bytes(root, seal_record_relative)
        record = json.loads(record_data)
    except (InputError, ValueError) as error:
        record_data, record = b"", {}
        problems.append(str(error))
    if seal_pins.get(seal_record_relative) != sha256_bytes(record_data):
        problems.append("the seal event does not pin the seal record with its digest")
    if record.get("schema") != SEAL_RECORD_SCHEMA:
        problems.append(f"the seal record's schema is not {SEAL_RECORD_SCHEMA}")
    hashes = record.get("hashes") or {}
    drafting_sha = sha256_bytes(read_bytes(root, DRAFTING_RECORD))
    for key, path, value in (
        ("draft", draft_relative, draft_sha),
        ("sealed_specification", spec_relative, spec_sha),
        ("drafting_record", DRAFTING_RECORD, drafting_sha),
        ("seal_decision_record", decision_relative, decision_sha),
    ):
        held = hashes.get(key) or {}
        if held.get("path") != path or held.get("sha256") != value:
            problems.append(f"the seal record's {key} is not {path} with its digest")
    a2a = record.get("a2a_decision") or {}
    a2a_path = str(a2a.get("path", ""))
    a2a_event = next((event for event in events if event.get("id") == a2a.get("event")), None)
    if not a2a_path or a2a_event is None or a2a_path not in pins(a2a_event):
        problems.append("the seal record names no A2A decision record with its ledger event")
    run_record = record.get("seal_run") or {}
    run_path = str(run_record.get("path", ""))
    try:
        run_data = read_bytes(root, run_path) if run_path else b""
        run_body = json.loads(run_data) if run_data else {}
    except (InputError, ValueError) as error:
        run_data, run_body = b"", {}
        problems.append(str(error))
    if (
        not run_path
        or sha256_bytes(run_data) != run_record.get("sha256")
        or seal_pins.get(run_path) != run_record.get("sha256")
    ):
        problems.append("the seal-run record is not pinned by the seal event with the digest the seal record holds")
    if run_body.get("schema") != SEAL_RUN_SCHEMA or run_body.get("passed") is not True or run_body.get("test_run"):
        problems.append("the seal-run record is not a passed run of record")
    if (run_body.get("manifest") or {}).get("set_sha256") != set_sha:
        problems.append("the seal-run record names another set digest")
    for report in run_body.get("reports") or []:
        path = str(report.get("path", ""))
        if seal_pins.get(path) != report.get("sha256"):
            problems.append(f"the seal event does not pin the conformance report {path} with its digest")
    criteria.append(
        criterion(
            "the seal record of SPEC 12.2 step 9 and the seal-run record are pinned and consistent",
            not problems,
            seal_record=seal_record_relative,
            seal_run=run_path,
            problems=problems,
        )
    )
    return {
        "schema": "a4-seal-gate/1",
        "check": CHECK,
        "pass": all(item["pass"] for item in criteria),
        "seal_event": str(seal.get("id")) if seal else None,
        "sealed_specification": {"path": spec_relative, "sha256": spec_sha},
        "set_sha256": set_sha,
        "criteria": criteria,
        "diff": diff,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--spec", required=True)
    parser.add_argument("--decision", required=True)
    parser.add_argument("--seal-record", required=True)
    parser.add_argument("--draft", default=DRAFT)
    parser.add_argument("--manifest", default=MANIFEST)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--root", type=Path, default=ASSIGNMENT)
    arguments = parser.parse_args(argv)
    if arguments.report.exists():
        print(f"refused: {arguments.report} exists and is never overwritten", file=sys.stderr)
        return 2
    try:
        report = run(
            arguments.root,
            arguments.spec,
            arguments.decision,
            arguments.seal_record,
            arguments.draft,
            arguments.manifest,
        )
    except InputError as error:
        print(f"cannot read an input: {error}", file=sys.stderr)
        return 2
    arguments.report.parent.mkdir(parents=True, exist_ok=True)
    with arguments.report.open("x", encoding="ascii") as handle:
        handle.write(json.dumps(report, indent=1, sort_keys=True, ensure_ascii=True) + "\n")
    for item in report["criteria"]:
        print(("PASS  " if item["pass"] else "FAIL  ") + item["name"])
    return 0 if report["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
