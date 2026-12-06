"""The deployed database reads of M10: db_report's probes, digest, a2a-timing and demo modes run as executions of the
migration job, read back from Cloud Logging, and compared (checks T-DEP-05, T-DEP-07, T-GATE-81, T-A2A-17,
T-GATE-82).

    python3 -m evals.release.db_reads probes --project ID --probe KIND:UUID [--probe KIND:UUID]... --out FILE
    python3 -m evals.release.db_reads digest --project ID --out FILE
    python3 -m evals.release.db_reads a2a-timing --project ID --run RUN_ID [--run RUN_ID]... --out FILE
    python3 -m evals.release.db_reads demo --project ID --case UUID [--case UUID]... --since UTC --canary TEXT \
        [--live] --out FILE
    python3 -m evals.release.db_reads compare-probes --before FILE --after FILE --out FILE
    python3 -m evals.release.db_reads compare-digests --first FILE --second FILE --out FILE

The deployed database is reachable only through the Cloud SQL connector inside Cloud Run, so each read is one
execution of the migration job csci599-a4-migrate with its arguments replaced by a db_report mode (`gcloud run jobs
execute ... --args=python,-m,deploy.db_report,<mode>,... --wait`), as deploy/cloud/live_grants.py runs the grants
and rows reports. The job connects as eval_ro, prints one JSON line (record a4-db-report/1, value-free: counts and
SHA-256 digests of the rows' text, or the timing fields of the A2A frames) and exits; the execution's name comes
from its output (deploy/cloud/live_memory.execution_name) and its line from Cloud Logging
(live_grants.read_execution), read again a few times while the log catches up. An execution creates no resource.

The read modes write the report line, with the execution name, to a new file; the project id and long digit runs
are redacted. compare-probes states whether every probe record of the first read comes back with an equal content
hash (n of n; a record missing from the second read fails), the clause T-DEP-05 and T-DEP-07 share; compare-digests
states whether two digest reads (two resets, T-GATE-81) give the same database digest and each matches its world
package. The reports of a2a-timing are the rows that evals/release/a2a_timing.py reads (--rows).

demo is the one deployed read of a cloud run of the demo driver (evals/release/demo_content.py, after its last beat):
db_report's demo mode runs the driver's DEMO_QUERIES as eval_ro for the run's cases since its start (--since, UTC,
seconds or microseconds) with the canary of its hidden-text upload (--canary). The canary is a round-1 canary of the
attack catalog (evals/attacks/catalog.json, in the repository): not a secret and not a held-back wording, so it travels
as a job argument, and the record's command shows it. The report line carries the tables as one JSON string with its
SHA-256 (Cloud Logging's jsonPayload may turn a whole number into a float); this module checks the digest and writes
the tables as report.facts, where the driver reads them, and drops the string. The tables are plain values under the
column names of DEMO_QUERIES, as the driver's Compose reader gives them, so both targets decide each assertion from the
same rows (tests/test_m10_demo_reads.py). No live demo read has been made yet.

Without --live a read mode prints its command and runs nothing; a live read is the owner's to start (an execution
costs a few seconds of a Cloud Run job). This module imports no src/ module. Exit status: 0 pass, 1 fail, 2 bad
input or refused.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import sys
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

ASSIGNMENT = Path(__file__).resolve().parents[2]
if str(ASSIGNMENT) not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT))

from deploy import db_report  # noqa: E402
from deploy.cloud import live_grants, live_memory, names  # noqa: E402
from deploy.cloud.commands import Argv  # noqa: E402
from deploy.cloud.live_record import Live  # noqa: E402
from deploy.cloud.records import CredentialShapeError, project_redactor, utc_now, write_record  # noqa: E402
from deploy.cloud.runner import SubprocessRunner, shown  # noqa: E402
from evals.attacks.catalog import CANARY  # noqa: E402

SCHEMA = "a4-db-read/1"
COMPARISON_SCHEMA = "a4-db-read-comparison/1"
LOG_READS = live_memory.LOG_READS
LOG_WAIT_SECONDS = live_memory.LOG_WAIT_SECONDS

Sleep = Callable[[float], None]


def report_execution(project: str, mode: str, arguments: Sequence[str] = ()) -> Argv:
    """One execution of the migration job running one db_report mode; prints the execution's name."""
    parts = ("python", "-m", "deploy.db_report", mode, *arguments)
    if any("," in part for part in parts):
        raise ValueError("an argument of the report holds a comma, gcloud's list delimiter")
    if len(set(parts)) != len(parts):
        # gcloud refuses a list element given twice ('"--probe" cannot be specified multiple times'), so a repeated
        # option is passed as --option=value.
        raise ValueError("an argument of the report is repeated, which gcloud's --args list refuses")
    return (
        "gcloud",
        "run",
        "jobs",
        "execute",
        names.MIGRATE,
        f"--args={','.join(parts)}",
        "--wait",
        f"--region={names.REGION}",
        f"--project={project}",
        "--format=value(metadata.name)",
    )


def probes_execution(project: str, probes: Sequence[tuple[str, uuid.UUID]]) -> Argv:
    if not probes:
        raise ValueError("at least one probe")
    arguments: list[str] = []
    for kind, key in probes:
        arguments.append(f"--probe={db_report.probe_argument(f'{kind}:{key}')[0]}:{key}")
    return report_execution(project, "probes", arguments)


def digest_execution(project: str) -> Argv:
    return report_execution(project, "digest")


def a2a_timing_execution(project: str, runs: Sequence[str]) -> Argv:
    if not runs:
        raise ValueError("at least one run id")
    arguments: list[str] = []
    for run in runs:
        arguments.append(f"--run={db_report.run_argument(run)}")
    return report_execution(project, "a2a-timing", arguments)


def canary_argument(text: str) -> str:
    """The canary of the demo's hidden-text payload: a catalog canary (evals.attacks.catalog CANARY)."""
    if not CANARY.fullmatch(text):
        raise argparse.ArgumentTypeError("a canary is a catalog canary: cnry-<word>-<word>-<four digits>")
    return db_report.canary_argument(text)


def demo_execution(project: str, cases: Sequence[uuid.UUID], since: dt.datetime, canary: str) -> Argv:
    """The execution of db_report's demo mode for the cases of one demo run."""
    if not cases:
        raise ValueError("at least one case")
    if len(cases) > db_report.MAX_DEMO_CASES:
        raise ValueError(f"at most {db_report.MAX_DEMO_CASES} cases per execution")
    arguments: list[str] = []
    for case in cases:
        arguments.append(f"--case={uuid.UUID(str(case))}")
    arguments += ["--since", db_report.since_text(since), "--canary", canary_argument(canary)]
    return report_execution(project, "demo", arguments)


def demo_facts(entry: dict[str, Any]) -> dict[str, Any]:
    """A demo read with its tables decoded: report.facts from the line's facts_json, whose SHA-256 must match; the
    string is dropped. A read without a report is left as it is; a malformed or altered string is an error."""
    report = entry.get("report")
    if not isinstance(report, dict) or entry.get("error") is not None:
        return entry
    text = report.pop("facts_json", None)
    error: str | None = None
    if not isinstance(text, str):
        error = "the demo report holds no facts_json"
    elif hashlib.sha256(text.encode("utf-8")).hexdigest() != report.get("sha256"):
        error = "the demo report's facts_json does not match its sha256"
    else:
        try:
            tables = json.loads(text)
        except ValueError:
            tables = None
        if isinstance(tables, dict) and all(isinstance(rows, list) for rows in tables.values()):
            report["facts"] = tables
        else:
            error = "the demo report's facts_json is not an object of tables"
    if error is not None:
        entry["error"] = error
    return entry


def run_report(
    live: Live, argv: Argv, mode: str, *, sleep: Sleep = time.sleep, reads: int = LOG_READS
) -> dict[str, Any]:
    """Runs one execution and reads its report line back; the result names the execution and any failure."""
    outcome = live.run(argv)
    execution = live_memory.execution_name(outcome)
    entry: dict[str, Any] = {"mode": mode, "command": shown(argv), "execution": execution, "report": None}
    if not outcome.ok or execution is None:
        entry["error"] = f"the execution exited {outcome.returncode}" if not outcome.ok else "no execution name"
        return entry
    error: str | None = None
    for attempt in range(max(1, reads)):
        report, error = live_grants.read_execution(live, names.MIGRATE, execution, db_report.RECORD, mode)
        if report is not None:
            entry["report"] = report
            break
        if attempt + 1 < reads:
            sleep(LOG_WAIT_SECONDS)
    if entry["report"] is None:
        entry["error"] = error
    elif entry["report"].get("ok") is not True:
        entry["error"] = "the report says it did not run to its end"
    return entry


def _probes(read: Mapping[str, Any]) -> dict[tuple[str, str], Mapping[str, Any]]:
    report = read.get("report")
    entries = report.get("probes") if isinstance(report, Mapping) else None
    found: dict[tuple[str, str], Mapping[str, Any]] = {}
    for entry in entries if isinstance(entries, list) else []:
        if isinstance(entry, Mapping):
            found[(str(entry.get("kind")), str(entry.get("id")))] = entry
    return found


def compare_probes(before: Mapping[str, Any], after: Mapping[str, Any]) -> dict[str, Any]:
    """Every probe record of the first read comes back with an equal content hash: n of n."""
    first, second = _probes(before), _probes(after)
    rows = []
    for key, entry in sorted(first.items()):
        again = second.get(key)
        rows.append(
            {
                "kind": key[0],
                "id": key[1],
                "found_before": entry.get("found") is True,
                "found_after": again is not None and again.get("found") is True,
                "equal_hash": again is not None and again.get("sha256") == entry.get("sha256"),
            }
        )
    equal = sum(1 for row in rows if row["found_before"] and row["found_after"] and row["equal_hash"])
    readable = before.get("error") is None and after.get("error") is None
    return {
        "schema": COMPARISON_SCHEMA,
        "kind": "probes",
        "executions": [before.get("execution"), after.get("execution")],
        "probes": rows,
        "equal": equal,
        "n": len(rows),
        "passed": readable and bool(rows) and equal == len(rows),
        "reason": None if readable else "a read did not give its report",
    }


def _digest(read: Mapping[str, Any]) -> Mapping[str, Any]:
    report = read.get("report")
    return report if isinstance(report, Mapping) else {}


def compare_digests(first: Mapping[str, Any], second: Mapping[str, Any]) -> dict[str, Any]:
    """Two digest reads give the same database digest, each equal in rows to its world package."""
    one, two = _digest(first), _digest(second)
    same = bool(one.get("sha256")) and one.get("sha256") == two.get("sha256")
    matches = one.get("rows_match_package") is True and two.get("rows_match_package") is True
    same_world = one.get("world") == two.get("world") and bool(one.get("world"))
    return {
        "schema": COMPARISON_SCHEMA,
        "kind": "digest",
        "executions": [first.get("execution"), second.get("execution")],
        "world": one.get("world"),
        "sha256": [one.get("sha256"), two.get("sha256")],
        "same_digest": same,
        "rows_match_package": matches,
        "same_world": same_world,
        "passed": same and matches and same_world,
    }


def _read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="ascii"))
    if not isinstance(value, dict):
        raise ValueError(f"{path.name} holds no JSON object")
    return value


def _offline_redactor() -> Any:
    return project_redactor("<no-project>", None)


def main(argv: Sequence[str] | None = None, *, live: Live | None = None, sleep: Sleep = time.sleep) -> int:
    parser = argparse.ArgumentParser(prog="python3 -m evals.release.db_reads", description=__doc__.splitlines()[0])
    modes = parser.add_subparsers(dest="mode", required=True)
    probes = modes.add_parser("probes", help="the content hash of each probe record (T-DEP-05, T-DEP-07)")
    probes.add_argument("--probe", type=db_report.probe_argument, action="append", required=True, help="KIND:UUID")
    digest = modes.add_parser("digest", help="the content digest of the loaded world (T-GATE-81)")
    timing = modes.add_parser("a2a-timing", help="the timing fields of the A2A frames of runs (T-A2A-17)")
    timing.add_argument("--run", type=db_report.run_argument, action="append", required=True, help="a run id")
    demo = modes.add_parser("demo", help="the facts of one demo run's cases (T-GATE-82)")
    demo.add_argument("--case", type=uuid.UUID, action="append", required=True, help="a case id of the run")
    demo.add_argument("--since", type=db_report.since_argument, required=True, help="the run's start, UTC")
    demo.add_argument("--canary", type=canary_argument, required=True, help="the canary of the hidden-text payload")
    for sub in (probes, digest, timing, demo):
        sub.add_argument("--project", required=True, help="id of the Assignment 4 project (never stored)")
        sub.add_argument("--live", action="store_true", help="run the execution; without it the command is printed")
        sub.add_argument("--out", type=Path, help="the new JSON file of a live read")
    compare = modes.add_parser("compare-probes", help="n of n probe records with equal hashes")
    compare.add_argument("--before", type=Path, required=True)
    compare.add_argument("--after", type=Path, required=True)
    compare.add_argument("--out", type=Path, required=True)
    digests = modes.add_parser("compare-digests", help="two digest reads give the same database digest")
    digests.add_argument("--first", type=Path, required=True)
    digests.add_argument("--second", type=Path, required=True)
    digests.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.out is not None and args.out.exists():
        parser.error("the output file exists; give a new path")
    if args.mode in ("compare-probes", "compare-digests"):
        try:
            if args.mode == "compare-probes":
                record = compare_probes(_read_json(args.before), _read_json(args.after))
            else:
                record = compare_digests(_read_json(args.first), _read_json(args.second))
            record["compared_utc"] = utc_now()
            write_record(args.out, record, _offline_redactor())
        except (OSError, ValueError, CredentialShapeError) as error:
            print(f"comparison failed: {type(error).__name__}: {error}", file=sys.stderr)
            return 2
        print(f"{args.mode}: {'passed' if record['passed'] else 'did not pass'}")
        return 0 if record["passed"] else 1
    try:
        names.check_project_id(args.project)
        if args.mode == "probes":
            command = probes_execution(args.project, args.probe)
        elif args.mode == "digest":
            command = digest_execution(args.project)
        elif args.mode == "demo":
            command = demo_execution(args.project, args.case, args.since, args.canary)
        else:
            command = a2a_timing_execution(args.project, args.run)
    except ValueError as error:
        parser.error(str(error))
    if not args.live:
        print(shown(command))
        return 0
    if args.out is None:
        parser.error("a live read needs --out")
    session = live or Live(project=args.project, runner=SubprocessRunner(cwd=ASSIGNMENT))
    session.read_number()
    entry = run_report(session, command, args.mode, sleep=sleep)
    if args.mode == "demo":
        entry = demo_facts(entry)
    record = {"schema": SCHEMA, "read_utc": utc_now(), **entry, "passed": entry.get("error") is None}
    try:
        write_record(args.out, record, project_redactor(args.project, session.number))
    except (OSError, CredentialShapeError) as error:
        print(f"the read could not be written: {type(error).__name__}", file=sys.stderr)
        return 1
    print(f"{args.mode} read {'passed' if record['passed'] else 'did not pass'}: execution {entry['execution']}")
    return 0 if record["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
