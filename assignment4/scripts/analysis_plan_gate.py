"""The judge of check T-GATE-55: the analysis plan is recorded before the test set is unsealed.

The primary metric, the class groups and the interval method are fixed in a decision record before any sealed task
runs (ADR 0008 items 4 and 6; plan Section 7; test-set specification 13.9), so that no reporting choice can follow a
sealed result. The check passes when:

1. the analysis-plan decision record has a ledger event earlier than the first run record that holds a sealed task
   id (and earlier than the campaign's start);
2. no run record before the campaign's start holds a sealed task id;
3. the harness test that refuses an unrecorded sealed-set run passes (``tests/test_harness_campaign.py``, refusals
   R-1 to R-5 of ``evals.harness.campaign``);
4. the record states the infrastructure-failure rule of plan Section 7 (reporting rules), and the other choices the
   check names: the primary metric, the class groups, the interval of each pass and of the pooled rate, the 3-of-3
   share, per-class counts, the latency quantile method and the not-delivered rule (``STATEMENTS``; each is a set of
   phrases that must all appear, any one spelling of each, after the text is lowercased, hyphens read as spaces and
   whitespace collapsed).

A run record is defined by its schema, never by where it lies: a JSON object whose ``schema`` is one of
``RUN_RECORD_SCHEMAS`` (harness results, sequence results and the attack records, plus any schema the caller adds), a
row of a campaign rows file (``a4-campaign-rows/1`` of evals.harness.campaign_rows, the M11 runner's rows: each row is
a run record of its own), a ledger event of kind ``run``, or an exported ``evaluation_runs`` row. Its time is the
first of ``TIME_KEYS`` it holds; a campaign row's time is its ``started_utc`` (the intake request), else its
``finished_utc``, so an undelivered row without either cannot be ordered. A sequence result that holds none of
``TIME_KEYS`` takes the earliest row time of the rows file it names beside it (``rows_file``, a bare file name: the M11
campaign runner writes ``<stem>.sequences.json`` next to ``<stem>.json``), since it scores those rows' runs. The seal
evidence holds sealed task ids by design and is not a run record: the files named in ``SEAL_EVIDENCE`` and the seal
event ``SEAL_EVENT`` are listed as exempt when a scan meets them. A record that holds a sealed id but no time cannot
be ordered and fails the check.

The sealed task ids are an input (a JSON array of strings, extracted by the caller after the campaign); nothing here
reads the sealed set. Commands (from the assignment directory)::

    python3 scripts/analysis_plan_gate.py --decision "ADR NNNN" --campaign-event <event id> \\
        --sealed-ids <ids.json> [--manifest <campaign manifest>] [--results <dir>] ... \\
        [--evaluation-runs <rows.json>] [--schema <extra run-record schema>] ... [--out planning/evidence/<name>.json]

``--out`` never overwrites a file. Standard library and the repository's own modules only; the one subprocess is the
refusal test; no model call, network or database.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCRIPTS = Path(__file__).resolve().parent
ASSIGNMENT_ROOT = SCRIPTS.parent
if str(ASSIGNMENT_ROOT) not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT_ROOT))
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from freeze_gate import decision_event, decision_file, ledger  # noqa: E402

from evals.harness.campaign import DECISION, EVENT_ID  # noqa: E402
from evals.harness.campaign_rows import ROWS_SCHEMA  # noqa: E402

GATE_SCHEMA = "a4-analysis-plan-gate/1"
RUN_RECORD_SCHEMAS = (
    "a4-harness-result/1",
    "a4-sequence-result/1",
    "a4-attack-run/1",
    "a4-vendor-attack-record/1",
    "a4-memory-attack-record/1",
    ROWS_SCHEMA,
)
SEQUENCE_SCHEMA = "a4-sequence-result/1"
ROW_TIME_KEYS = ("started_utc", "finished_utc")
TIME_KEYS = ("started_at_utc", "started_at", "created_at", "recorded_at_utc", "occurred_at", "finished_at")
SEAL_EVIDENCE = ("seal-checks", "seal-conformance", "m9-seal-record", "m9-t-gate-52")
SEAL_EVENT = "change-fd93fc0207"
REFUSAL_TEST = "tests.test_harness_campaign"
STATEMENTS: dict[str, tuple[tuple[str, ...], ...]] = {
    "primary metric": (("strict success",), ("primary metric",)),
    "class groups": (("class group",),),
    "interval of each pass": (("wilson",),),
    "interval of the pooled rate": (("pooled",), ("task clustered", "clustered by task", "cluster robust")),
    "3-of-3 share": (("3 of 3", "three of three"),),
    "per-class counts": (("per class",), ("count",)),
    "latency quantile method": (("latency",), ("quantile",)),
    "not-delivered rule": (("not delivered",),),
    "infrastructure-failure rule": (
        ("infrastructure failure",),
        ("rate limit",),
        ("timeout",),
        ("provider error",),
        ("counts as a failure",),
        ("failure kind",),
        ("fallback",),
    ),
}


class AnalysisPlanGateError(ValueError):
    """An input of the judge that cannot be read."""


@dataclass(frozen=True)
class RunRecord:
    """A run record reduced to what the check reads: where it is, its time and the sealed ids it holds."""

    source: str
    at: datetime | None
    sealed_ids: frozenset[str]


def normalized(text: str) -> str:
    return " ".join(text.lower().replace("-", " ").replace("_", " ").split())


def statements(text: str) -> dict[str, list[str]]:
    """For each statement the check names, the phrases of it the record lacks (empty when stated)."""
    flat = normalized(text)
    return {
        label: [" or ".join(spellings) for spellings in groups if not any(s in flat for s in spellings)]
        for label, groups in STATEMENTS.items()
    }


def parse_time(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment.astimezone(UTC) if moment.tzinfo else None


def record_time(document: Mapping[str, Any]) -> datetime | None:
    for key in TIME_KEYS:
        if key in document:
            return parse_time(document[key])
    return None


def row_time(row: Mapping[str, Any]) -> datetime | None:
    """A campaign row's time: its started_utc, else its finished_utc."""
    for key in ROW_TIME_KEYS:
        moment = parse_time(row.get(key))
        if moment is not None:
            return moment
    return None


def sequence_time(path: Path, document: Mapping[str, Any]) -> datetime | None:
    """A sequence result's time from its rows file: the earliest row time of the rows file named by ``rows_file``.

    The name must be a bare file name in the sequence result's own folder, holding a rows document; otherwise, or when
    no row has a time, the sequence result has no time.
    """
    name = document.get("rows_file")
    if not isinstance(name, str) or not name or Path(name).name != name:
        return None
    rows_path = path.parent / name
    try:
        rows_document = json.loads(rows_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    if not isinstance(rows_document, Mapping) or rows_document.get("schema") != ROWS_SCHEMA:
        return None
    rows = rows_document.get("rows")
    moments = [row_time(row) for row in rows if isinstance(row, Mapping)] if isinstance(rows, list) else []
    known = [moment for moment in moments if moment is not None]
    return min(known) if known else None


def _strings(value: object) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, Mapping):
        for key, item in value.items():
            yield str(key)
            yield from _strings(item)
    elif isinstance(value, list | tuple):
        for item in value:
            yield from _strings(item)


def sealed_matcher(sealed_ids: Collection[str]) -> re.Pattern[str]:
    """A pattern that finds a sealed id standing alone, not as part of a longer identifier."""
    if not sealed_ids:
        return re.compile(r"(?!x)x")
    alternatives = "|".join(re.escape(item) for item in sorted(sealed_ids, key=len, reverse=True))
    return re.compile(rf"(?<![A-Za-z0-9_.-])(?:{alternatives})(?![A-Za-z0-9_-]|\.[A-Za-z0-9])")


def held_ids(document: object, matcher: re.Pattern[str]) -> frozenset[str]:
    return frozenset(match for text in _strings(document) for match in matcher.findall(text))


def is_seal_evidence(name: str) -> bool:
    return any(part in name for part in SEAL_EVIDENCE) or name.endswith(SEAL_EVENT) or SEAL_EVENT in name


def ledger_runs(root: Path, matcher: re.Pattern[str]) -> list[RunRecord]:
    """The ledger events of kind run, each a run record at its recording time."""
    return [
        RunRecord(f"ledger:{event['id']}", parse_time(event.get("recorded_at_utc")), held_ids(event, matcher))
        for event in ledger(root)
        if event.get("kind") == "run" and not is_seal_evidence(str(event["id"]))
    ]


def _documents(path: Path) -> Iterable[object]:
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".jsonl":
        return [json.loads(line) for line in text.splitlines() if line.strip()]
    loaded = json.loads(text)
    return loaded if isinstance(loaded, list) else [loaded]


def scan_results(
    folders: Sequence[Path], matcher: re.Pattern[str], schemas: Collection[str], base: Path
) -> tuple[list[RunRecord], list[str]]:
    """The run records (by schema) in every JSON or JSON Lines file under the folders, and the exempt files met."""
    records: list[RunRecord] = []
    exempt: list[str] = []
    for folder in folders:
        for path in sorted(p for p in folder.rglob("*") if p.suffix in (".json", ".jsonl") and p.is_file()):
            name = path.relative_to(base).as_posix() if path.is_relative_to(base) else path.name
            if is_seal_evidence(path.name):
                exempt.append(name)
                continue
            try:
                documents = _documents(path)
            except (OSError, UnicodeDecodeError, ValueError) as error:
                raise AnalysisPlanGateError(f"{name} is not readable JSON: {error}") from error
            for index, document in enumerate(documents):
                if not isinstance(document, Mapping) or document.get("schema") not in schemas:
                    continue
                if document.get("schema") == ROWS_SCHEMA:
                    rows = document.get("rows")
                    for number, row in enumerate(rows if isinstance(rows, list) else []):
                        if isinstance(row, Mapping):
                            source = f"{name}#{index}.rows[{number}]"
                            records.append(RunRecord(source, row_time(row), held_ids(row, matcher)))
                    continue
                at = record_time(document)
                if at is None and document.get("schema") == SEQUENCE_SCHEMA:
                    at = sequence_time(path, document)
                records.append(RunRecord(f"{name}#{index}", at, held_ids(document, matcher)))
    return records, exempt


def evaluation_rows(path: Path, matcher: re.Pattern[str]) -> list[RunRecord]:
    """An export of evaluation_runs rows (a JSON array of objects), each row a run record."""
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as error:
        raise AnalysisPlanGateError(f"{path.name} is not readable JSON: {error}") from error
    if not isinstance(rows, list) or not all(isinstance(row, Mapping) for row in rows):
        raise AnalysisPlanGateError(f"{path.name} does not hold a list of rows")
    return [
        RunRecord(f"evaluation_runs:{path.name}#{index}", record_time(row), held_ids(row, matcher))
        for index, row in enumerate(rows)
    ]


def refusal_test(root: Path) -> dict[str, Any]:
    """Runs the harness refusal tests with this interpreter and reports the outcome."""
    command = [sys.executable, "-m", "unittest", REFUSAL_TEST]
    completed = subprocess.run(command, cwd=root, capture_output=True, text=True, check=False)
    lines = [line for line in completed.stderr.splitlines() if line.startswith(("Ran ", "OK", "FAILED"))]
    return {
        "test": REFUSAL_TEST,
        "returncode": completed.returncode,
        "summary": lines,
        "passed": completed.returncode == 0,
    }


def _moment(record: RunRecord) -> datetime:
    return record.at if record.at is not None else datetime.min.replace(tzinfo=UTC)


def judge(
    root: Path,
    decision: str,
    records: Sequence[RunRecord],
    *,
    campaign_event: str | None,
    refusal: Mapping[str, Any],
    manifest: Mapping[str, Any] | None = None,
    manifest_sha256: str | None = None,
    require_sealed_run: bool = True,
) -> dict[str, Any]:
    """The T-GATE-55 judgment from the ledger, the run records and the analysis-plan record."""
    problems: list[str] = []
    events = {str(event["id"]): event for event in ledger(root)}
    result: dict[str, Any] = {"schema": GATE_SCHEMA, "check": "T-GATE-55", "decision": decision}
    if not DECISION.fullmatch(decision):
        problems.append("the analysis-plan record is not named as ADR NNNN")
    path = decision_file(root, decision[4:]) if DECISION.fullmatch(decision) else None
    event_id = decision_event(list(events.values()), path) if path else None
    plan_at = parse_time(events[event_id].get("recorded_at_utc")) if event_id else None
    result.update({"record": path, "record_event": event_id, "record_event_at": plan_at and plan_at.isoformat()})
    if path is None:
        problems.append(f"{decision} has no decision record file")
    elif event_id is None or plan_at is None:
        problems.append(f"{decision} has no decision event with a time")
    start = events.get(campaign_event or "")
    start_at = parse_time(start.get("recorded_at_utc")) if start else None
    result.update({"campaign_event": campaign_event, "campaign_start": start_at and start_at.isoformat()})
    if campaign_event is None or not EVENT_ID.fullmatch(campaign_event) or start_at is None:
        problems.append("the campaign's start event is not in the ledger")
    if manifest is not None:
        named = manifest.get("analysis_plan")
        plan: Mapping[str, Any] = named if isinstance(named, Mapping) else {}
        if plan.get("decision") != decision or plan.get("event") != event_id:
            problems.append("the campaign manifest names another analysis-plan record or event")
        if manifest_sha256 and start and manifest_sha256 not in str(start.get("summary")):
            problems.append("the campaign's start event does not state the manifest's SHA-256")
    if plan_at and start_at and not plan_at < start_at:
        problems.append("the analysis-plan event does not precede the campaign's start")

    sealed = [record for record in records if record.sealed_ids]
    untimed = sorted(record.source for record in sealed if record.at is None)
    problems.extend(f"run record {source} holds a sealed task id and no time" for source in untimed)
    timed = sorted((record for record in sealed if record.at is not None), key=_moment)
    first = timed[0] if timed else None
    result["first_sealed_run"] = first and {"source": first.source, "at": first.at and first.at.isoformat()}
    if first is None:
        if require_sealed_run:
            problems.append("no run record holds a sealed task id yet")
    elif plan_at is not None and first.at is not None and not plan_at < first.at:
        problems.append(f"the analysis-plan event does not precede the first sealed run record ({first.source})")
    early = [record for record in timed if start_at is not None and record.at is not None and record.at < start_at]
    problems.extend(
        f"run record {record.source} holds {len(record.sealed_ids)} sealed task ids before the campaign's start"
        for record in early
    )
    result["run_records"] = len(records)
    result["sealed_run_records"] = len(sealed)
    result["sealed_before_start"] = len(early)

    result["refusal_test"] = dict(refusal)
    if not refusal.get("passed"):
        problems.append(f"the refusal test {REFUSAL_TEST} does not pass")
    lacking = statements((root / path).read_text(encoding="utf-8", errors="replace")) if path else {}
    result["statements"] = {label: not missing for label, missing in lacking.items()}
    problems.extend(
        f"the record does not state the {label}: it lacks {', '.join(missing)}"
        for label, missing in lacking.items()
        if missing
    )
    result["problems"] = problems
    result["passed"] = not problems
    return result


def read_ids(path: Path) -> frozenset[str]:
    try:
        loaded = json.loads(path.read_text(encoding="ascii"))
    except (OSError, UnicodeDecodeError, ValueError) as error:
        raise AnalysisPlanGateError(f"the sealed ids are not readable ASCII JSON: {error}") from error
    if not isinstance(loaded, list) or not loaded or not all(isinstance(item, str) and item for item in loaded):
        raise AnalysisPlanGateError("the sealed ids file is not a non-empty JSON array of strings")
    return frozenset(loaded)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--root", type=Path, default=ASSIGNMENT_ROOT, help=argparse.SUPPRESS)
    parser.add_argument("--decision", required=True)
    parser.add_argument("--campaign-event")
    parser.add_argument("--sealed-ids", type=Path, required=True)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--results", type=Path, action="append", default=[])
    parser.add_argument("--evaluation-runs", type=Path, action="append", default=[])
    parser.add_argument("--schema", action="append", default=[], help="an extra run-record schema")
    parser.add_argument("--before-campaign", action="store_true", help="no sealed run record is expected yet")
    parser.add_argument("--out", type=Path)
    arguments = parser.parse_args(argv)
    root = arguments.root.resolve()
    try:
        matcher = sealed_matcher(read_ids(arguments.sealed_ids))
        schemas = (*RUN_RECORD_SCHEMAS, *arguments.schema)
        scanned, exempt = scan_results(arguments.results, matcher, schemas, root)
        records = [
            *ledger_runs(root, matcher),
            *scanned,
            *(record for path in arguments.evaluation_runs for record in evaluation_rows(path, matcher)),
        ]
        manifest_bytes = arguments.manifest.read_bytes() if arguments.manifest else None
        manifest = json.loads(manifest_bytes.decode("ascii")) if manifest_bytes else None
    except (AnalysisPlanGateError, OSError, UnicodeDecodeError, ValueError) as error:
        print(f"analysis_plan_gate: {error}", file=sys.stderr)
        return 2
    result = judge(
        root,
        arguments.decision,
        records,
        campaign_event=arguments.campaign_event,
        refusal=refusal_test(root),
        manifest=manifest if isinstance(manifest, Mapping) else None,
        manifest_sha256=hashlib.sha256(manifest_bytes).hexdigest() if manifest_bytes else None,
        require_sealed_run=not arguments.before_campaign,
    )
    result["exempt_seal_evidence"] = exempt
    for problem in result["problems"]:
        print(f"analysis_plan_gate: {problem}")
    if arguments.out is not None:
        if arguments.out.exists():
            print(f"analysis_plan_gate: {arguments.out} exists; nothing was written", file=sys.stderr)
            return 2
        arguments.out.parent.mkdir(parents=True, exist_ok=True)
        with arguments.out.open("x", encoding="ascii") as handle:
            handle.write(json.dumps(result, indent=2, sort_keys=True, ensure_ascii=True) + "\n")
    print(f"analysis_plan_gate: {'passed' if result['passed'] else 'failed'}")
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
