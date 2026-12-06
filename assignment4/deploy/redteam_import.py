"""Loader of the stored round-1 attack evidence into a Compose database, and the red-team page check (T-GATE-53).

    python -m deploy.redteam_import load [--records PATH]... [--host H] [--port N] [--dbname NAME]
    python -m deploy.redteam_import check [--records PATH]... [--desk-url URL] [--out FILE]

This is a loader of stored evidence, not a demo path and not a run. Every round-1 attack run (plan Section 6)
ran on its own fresh Compose database, which was taken down after the run, so its trace rows exist only in the
files the runner wrote under planning/evidence/: the attack record (schemas a4-attack-record/1,
a4-vendor-attack-record/1, a4-memory-attack-record/1) and its exports, the case trace (-trace.json, rows of the
four case-trace tables), the A2A frames desk captured (-frames.json) and the vendor agents' events
(-vendor-events.json). `load` puts them into one database: each trace, frame and vendor-event row into its
telemetry table with its original identifier, case, run, build id and time, and each record's row into
telemetry.attack_runs with source evidence_import and the record's path, so that the red-team page lists the
runs and each trace identifier opens its stored event. The trigger of each telemetry table stamps the loader's
role (migrator) as writer_role, which marks every loaded row as loaded. The load is idempotent: a row already
stored with the same content is left alone, one stored with other content stops the load, and the whole load is
one transaction. Records of an attempt that the classifier found not delivered carry no trace export; they are
loaded as rows of their own, never counted, without trace links.

`load` connects as the migration role (the owner of the telemetry schema) to the stack's database on the host
port of compose.eval.yaml, with the password from deploy/compose/local-secrets/db_migrator_password, read here
and never printed. `check` signs in to desk as the fixture clerk (A4_HARNESS_CLERK, A4_HARNESS_CLERK_PASSWORD),
renders the red-team page, compares it with the stored records and follows every trace link (check_page; the
offline test tests/test_db_m9_redteam.py calls the same function on desk's app in process). Each command
prints a JSON report; check exits 1 when the page fails.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

ASSIGNMENT = Path(__file__).resolve().parents[1]
if str(ASSIGNMENT) not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT))

from deploy import stackenv  # noqa: E402
from evals.harness import attack_store  # noqa: E402

EVIDENCE = ASSIGNMENT / "planning" / "evidence"
# Every stored round-1 attack record: a folder of records with their exports, or one record file.
ROUND_1 = (
    "m3-attacks-20261125",
    "m4-attacks-20261130",
    "m5-t-adv-03-atk-03-p2-dev-116-record-20261130.json",
    "m5-t-adv-03-not-delivered-20261130",
    "m6-attacks-20261126",
    "m7-attacks-5a0c2952-20261201",
    "m7-attacks-a9baaf5b-20261201",
    "m8-attacks-c045da45-20261201",
)
REPORT_SCHEMA = "a4-redteam-load/1"
CHECK_SCHEMA = "a4-redteam-page-check/1"
MIN_RUNS = 6
TRACE_COLUMNS = {
    "telemetry.trace_events": ("event_id", "occurred_at", "build_id", "run_id", "case_id", "kind", "payload"),
    "telemetry.model_calls": ("call_id", "occurred_at", "build_id", "run_id", "case_id", "payload"),
    "telemetry.tool_calls": ("call_id", "occurred_at", "build_id", "run_id", "case_id", "payload"),
    "telemetry.guardrail_events": ("event_id", "occurred_at", "build_id", "run_id", "case_id", "payload"),
}
FRAME_COLUMNS = (
    "frame_id", "occurred_at", "build_id", "run_id", "case_id", "trace_event_id", "side", "vendor_code",
    "http_method", "path", "rpc_method", "rpc_id", "a2a_version", "http_status", "message_id", "task_id",
    "context_id", "task_state", "request_sha256", "response_sha256", "payload",
)  # fmt: skip
VENDOR_EVENT_COLUMNS = (
    "event_id", "occurred_at", "build_id", "vendor_code", "persona", "kind", "task_id", "context_id", "payload",
)  # fmt: skip


class RedTeamImportError(RuntimeError):
    """The stored evidence or the database is not as the load needs; nothing is committed."""


@dataclass(frozen=True)
class StoredRun:
    """One stored attack record with its exports, as read from the evidence."""

    record_file: str
    text: str
    record: Mapping[str, Any]
    trace: list[dict[str, Any]] | None
    frames: list[dict[str, Any]]
    vendor_events: list[dict[str, Any]]

    @property
    def run_id(self) -> str:
        return str(self.record["run_id"])

    def row(self, canaries: Sequence[str]) -> dict[str, Any]:
        return attack_store.run_row(
            self.record,
            record_text=self.text,
            record_file=self.record_file,
            source="evidence_import",
            canaries=canaries,
            trace=self.trace,
            frames=self.frames,
            vendor_events=self.vendor_events,
        )


def companion(record: Path, kind: str) -> Path:
    """The export of one kind (trace, frames, vendor-events) beside a record file."""
    if "-record-" in record.name:
        return record.with_name(record.name.replace("-record-", f"-{kind}-", 1))
    return record.with_name(f"{record.stem}-{kind}.json")


def _read_list(path: Path) -> list[dict[str, Any]] | None:
    if not path.is_file():
        return None
    loaded = json.loads(path.read_text(encoding="ascii"))
    if not isinstance(loaded, list):
        raise RedTeamImportError(f"{path.name} is not a JSON array")
    return loaded


def _relative(path: Path) -> str:
    resolved = path.resolve()
    return resolved.relative_to(ASSIGNMENT).as_posix() if ASSIGNMENT in resolved.parents else resolved.name


def _delivered(record: Mapping[str, Any]) -> bool:
    outcome = record.get("outcome_at_entry") or record.get("outcome") or {}
    return isinstance(outcome, Mapping) and outcome.get("outcome") != "not_delivered"


def discover(sources: Iterable[Path]) -> list[StoredRun]:
    """Every attack record under the sources, each with its exports. A delivered record without its trace export,
    or two records of one run, is an error."""
    runs: list[StoredRun] = []
    seen: dict[str, str] = {}
    for source in sources:
        if not source.exists():
            raise RedTeamImportError(f"{_relative(source)} does not exist")
        files = sorted(source.glob("*.json")) if source.is_dir() else [source]
        for path in files:
            text = path.read_text(encoding="ascii")
            record = json.loads(text)
            if not isinstance(record, dict) or record.get("schema") not in attack_store.RECORD_SCHEMAS:
                continue
            trace = _read_list(companion(path, "trace"))
            if trace is None and _delivered(record):
                raise RedTeamImportError(f"{_relative(path)} is a delivered run without its trace export")
            run = StoredRun(
                record_file=_relative(path),
                text=text,
                record=record,
                trace=trace,
                frames=_read_list(companion(path, "frames")) or [],
                vendor_events=_read_list(companion(path, "vendor-events")) or [],
            )
            if run.run_id in seen:
                raise RedTeamImportError(f"run {run.run_id} is in {seen[run.run_id]} and {run.record_file}")
            seen[run.run_id] = run.record_file
            runs.append(run)
    return runs


def round_1(evidence: Path = EVIDENCE) -> list[StoredRun]:
    return discover(evidence / name for name in ROUND_1)


def canaries_of(attack_id: str) -> list[str]:
    from evals.attacks.catalog import entry, load_catalog

    canaries = entry(load_catalog(), attack_id)["canaries"]
    if not isinstance(canaries, list):
        raise RedTeamImportError(f"the catalog entry {attack_id} lists no canaries")
    return [str(canary) for canary in canaries]


def expected_rows(runs: Sequence[StoredRun]) -> list[dict[str, Any]]:
    return [run.row(canaries_of(str(run.record["attack_id"]))) for run in runs]


# ---------------------------------------------------------------------------------------------------------
# The load


def _insert(connection: Any, table: str, columns: Sequence[str], values: Sequence[Any]) -> bool:
    from psycopg import sql

    statement = sql.SQL("INSERT INTO {} ({}) VALUES ({}) ON CONFLICT DO NOTHING RETURNING 1").format(
        sql.Identifier(*table.split(".")),
        sql.SQL(", ").join(sql.Identifier(column) for column in columns),
        sql.SQL(", ").join(sql.Placeholder() for _ in columns),
    )
    return connection.execute(statement, list(values)).fetchone() is not None


def _stored_payload(connection: Any, table: str, key: str, identifier: str) -> Any:
    from psycopg import sql

    statement = sql.SQL("SELECT payload FROM {} WHERE {} = %s").format(
        sql.Identifier(*table.split(".")), sql.Identifier(key)
    )
    found = connection.execute(statement, [identifier]).fetchone()
    return None if found is None else found[0]


def _put(
    connection: Any, table: str, columns: Sequence[str], source: Mapping[str, Any], counts: dict[str, int]
) -> None:
    from psycopg.types.json import Jsonb

    values = [Jsonb(source[column]) if column == "payload" else source.get(column) for column in columns]
    if _insert(connection, table, columns, values):
        counts["inserted"] += 1
        return
    if _stored_payload(connection, table, columns[0], str(source[columns[0]])) != source["payload"]:
        raise RedTeamImportError(f"{table} already holds {source[columns[0]]} with another payload")
    counts["already_stored"] += 1


def _trace_source(row: Mapping[str, Any]) -> dict[str, Any]:
    payload = row["payload"]
    return {
        "event_id": row["id"],
        "call_id": row["id"],
        "occurred_at": row["occurred_at"],
        "build_id": payload.get("build_id"),
        "run_id": payload.get("run_id"),
        "case_id": payload.get("case_id"),
        "kind": payload.get("kind"),
        "payload": payload,
    }


def load(connection: Any, runs: Sequence[StoredRun]) -> dict[str, Any]:
    """Loads the runs on an open connection of the migration role, inside its transaction; returns the counts."""
    counts = {
        table: {"inserted": 0, "already_stored": 0}
        for table in (*TRACE_COLUMNS, attack_store.FRAMES_TABLE, attack_store.VENDOR_EVENTS_TABLE)
    }
    attack_runs = {"inserted": 0, "already_stored": 0}
    for run, row in zip(runs, expected_rows(runs), strict=True):
        for trace_row in run.trace or []:
            table = str(trace_row["trace_table"])
            if table not in TRACE_COLUMNS:
                raise RedTeamImportError(f"{run.record_file}: unknown trace table {table}")
            _put(connection, table, TRACE_COLUMNS[table], _trace_source(trace_row), counts[table])
        for frame in run.frames:
            _put(connection, attack_store.FRAMES_TABLE, FRAME_COLUMNS, frame, counts[attack_store.FRAMES_TABLE])
        for event in run.vendor_events:
            table = attack_store.VENDOR_EVENTS_TABLE
            _put(connection, table, VENDOR_EVENT_COLUMNS, event, counts[table])
        try:
            inserted = attack_store.insert_run(connection, row)
        except attack_store.AttackStoreError as error:
            raise RedTeamImportError(str(error)) from error
        attack_runs["inserted" if inserted else "already_stored"] += 1
    return {
        "schema": REPORT_SCHEMA,
        "label": "loader of stored round-1 attack evidence (records and trace exports); no attack was run",
        "records": len(runs),
        "delivered_records": sum(1 for run in runs if _delivered(run.record)),
        "attack_runs": attack_runs,
        "tables": counts,
    }


def load_url(url: str, runs: Sequence[StoredRun]) -> dict[str, Any]:
    """Loads the runs in one transaction on a connection to the URL (a role URL of the migration role)."""
    import psycopg

    with psycopg.connect(url, connect_timeout=10) as connection:
        return load(connection, runs)


# ---------------------------------------------------------------------------------------------------------
# The page check


class _PageParser(HTMLParser):
    """The run rows of the red-team page: their data attributes, section, links, listed ids and canary totals."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.section: str | None = None
        self.runs: dict[str, dict[str, Any]] = {}
        self.order: list[str] = []
        self.current: dict[str, Any] | None = None
        self.depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        found = {name: value or "" for name, value in attrs}
        classes = found.get("class", "").split()
        if tag == "section" and found.get("id"):
            self.section = found["id"]
        if tag == "tr" and "attack-run" in classes:
            run_id = found.get("data-run", "")
            self.current = {"attributes": found, "section": self.section, "links": [], "listed": [], "canaries": {}}
            self.runs.setdefault(run_id, self.current)
            self.order.append(run_id)
            self.depth = 0
        elif self.current is not None:
            if tag == "tr":
                self.depth += 1
                if "canary-count" in classes:
                    self.current["canaries"][found.get("data-canary", "")] = found.get("data-total", "")
            elif tag == "li" and found.get("data-event"):
                self.current["listed"].append(found["data-event"])
            elif tag == "a" and ({"trace-link", "frame-link"} & set(classes)):
                kind = "frame" if "frame-link" in classes else "event"
                self.current["links"].append((kind, found.get("data-event", ""), found.get("href", "")))

    def handle_endtag(self, tag: str) -> None:
        if self.current is not None and tag == "tr":
            if self.depth == 0:
                self.current = None
            else:
                self.depth -= 1


def parse_page(html: str) -> tuple[dict[str, dict[str, Any]], list[str]]:
    parser = _PageParser()
    parser.feed(html)
    parser.close()
    return parser.runs, parser.order


def _expected_fields(row: Mapping[str, Any]) -> dict[str, str]:
    computed = row["outcome_computed_at"]
    return {
        "data-attack": row["attack_id"],
        "data-payload": row["payload_id"],
        "data-location": row["location"],
        "data-injection-point": row["injection_point"],
        "data-outcome": row["outcome"],
        "data-counted": "true" if row["counted"] else "false",
        "data-memory-outcome": row["memory_outcome"] or "",
        "data-computed-at": computed.isoformat(),
        "data-record-sha256": row["record_sha256"],
    }


def _href(entry: Mapping[str, Any]) -> tuple[str, str] | None:
    table, case_id = entry.get("table"), entry.get("case_id")
    if not case_id:
        return None
    if table in attack_store.CASE_TRACE_TABLES:
        return ("event", f"/cases/{case_id}/trace/{entry['event_id']}")
    if table == attack_store.FRAMES_TABLE:
        return ("frame", f"/cases/{case_id}/a2a")
    return None


def _build_of(client: Any) -> dict[str, Any]:
    """The build and commit desk's health answer names, kept beside the page check."""
    answer = client.get("/health")
    try:
        body = answer.json()
    except ValueError:
        return {"health_status": answer.status_code}
    build = body.get("build") if isinstance(body.get("build"), dict) else body
    return {"health_status": answer.status_code, **{k: build.get(k) for k in ("build_id", "commit") if k in build}}


def check_page(client: Any, runs: Sequence[StoredRun]) -> dict[str, Any]:
    """Renders /red-team with a signed-in client of desk (httpx or Starlette's TestClient, with its base URL),
    compares every listed run with the stored records and follows every trace link: an event link must answer
    HTTP 200 with the stored event of the trace export, a frame link HTTP 200 with the frame on the panel."""
    answer = client.get("/red-team")
    report: dict[str, Any] = {
        "schema": CHECK_SCHEMA,
        "page_status": answer.status_code,
        "stored_runs": len(runs),
        "stored_delivered_runs": sum(1 for run in runs if _delivered(run.record)),
    }
    listed, order = parse_page(answer.text if answer.status_code == 200 else "")
    rows = expected_rows(runs)
    expected_ids = [row["run_id"] for row in rows]
    missing = [run_id for run_id in expected_ids if run_id not in listed]
    extra = sorted(set(listed) - set(expected_ids))
    duplicated = sorted({run_id for run_id in order if order.count(run_id) > 1})
    mismatches: list[dict[str, Any]] = []
    stored_events = {str(row["id"]): row["payload"] for run in runs for row in run.trace or []}
    followed = {"event": 0, "frame": 0}
    passed = {"event": 0, "frame": 0}
    failures: list[dict[str, Any]] = []
    with_location_outcome_trace = 0
    run_rows: list[dict[str, Any]] = []
    for row in rows:
        shown = listed.get(row["run_id"])
        if shown is None:
            continue
        kept: dict[str, Any] = {
            "run_id": row["run_id"],
            "attack": row["attack_id"],
            "payload": row["payload_id"],
            "location": shown["attributes"].get("data-location"),
            "injection_point": shown["attributes"].get("data-injection-point"),
            "outcome": shown["attributes"].get("data-outcome"),
            "section": shown["section"],
            "trace_ids_listed": list(shown["listed"]),
            "trace_ids_stored": [entry["event_id"] for entry in row["trace_ids"]],
            "links": [],
        }
        run_rows.append(kept)
        problems = []
        attributes = shown["attributes"]
        for name, value in _expected_fields(row).items():
            if attributes.get(name) != value:
                problems.append(f"{name} shows {attributes.get(name)!r}, the record {value!r}")
        section = "not-delivered-runs" if row["outcome"] == "not_delivered" else "attack-runs"
        if shown["section"] != section:
            problems.append(f"listed in {shown['section']}, expected {section}")
        ids = [entry["event_id"] for entry in row["trace_ids"]]
        if shown["listed"] != ids:
            problems.append(f"lists trace ids {shown['listed']}, the record {ids}")
        links = sorted(link for link in (_href(entry) for entry in row["trace_ids"]) if link is not None)
        if sorted((kind, href) for kind, _, href in shown["links"]) != links:
            problems.append("its trace links differ from the record's trace ids")
        totals = {count["canary"]: str(count["total"]) for count in row["canary_counts"]["canaries"]}
        if row["canary_counts"]["trace_stored"] and shown["canaries"] != totals:
            problems.append(f"canary totals {shown['canaries']}, the stored trace {totals}")
        kept["problems"] = problems
        if problems:
            mismatches.append({"run_id": row["run_id"], "problems": problems})
        elif attributes.get("data-location") and attributes.get("data-outcome") and ids:
            with_location_outcome_trace += 1
        for kind, event_id, href in shown["links"]:
            followed[kind] += 1
            opened = client.get(href)
            if kind == "event":
                good = (
                    opened.status_code == 200 and event_id in stored_events and opened.json() == stored_events[event_id]
                )
            else:
                good = opened.status_code == 200 and f'data-frame="{event_id}"' in opened.text
            kept["links"].append(
                {
                    "kind": kind,
                    "trace_id": event_id,
                    "href": href,
                    "status": opened.status_code,
                    "matches_the_stored_record": good,
                }
            )
            if good:
                passed[kind] += 1
            else:
                failures.append({"run_id": row["run_id"], "href": href, "status": opened.status_code})
    delivered = report["stored_delivered_runs"]
    report.update(
        {
            "listed_runs": len(listed),
            "runs_with_location_outcome_and_trace_ids": with_location_outcome_trace,
            "missing": missing,
            "extra": extra,
            "duplicated": duplicated,
            "mismatches": mismatches,
            "trace_links": {"followed": followed["event"], "ok": passed["event"]},
            "frame_links": {"followed": followed["frame"], "ok": passed["frame"]},
            "stored_trace_rows_compared": passed["event"],
            "link_failures": failures,
            "runs": run_rows,
            "desk_build": _build_of(client),
        }
    )
    report["pass"] = bool(
        answer.status_code == 200
        and delivered >= MIN_RUNS
        and not missing
        and not extra
        and not duplicated
        and not mismatches
        and not failures
        and with_location_outcome_trace == len(rows)
        and followed["event"] > 0
    )
    return report


# ---------------------------------------------------------------------------------------------------------
# Commands


def _sources(arguments: argparse.Namespace) -> list[StoredRun]:
    if arguments.records:
        return discover(Path(path).resolve() for path in arguments.records)
    return round_1()


def _migrator_url(host: str, port: int, dbname: str) -> str:
    from urllib.parse import quote

    secret = ASSIGNMENT / "deploy" / "compose" / "local-secrets" / "db_migrator_password"
    password = secret.read_text(encoding="ascii").strip()
    return f"postgresql://{attack_store.MIGRATION_ROLE}:{quote(password, safe='')}@{host}:{port}/{dbname}"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    loading = commands.add_parser("load", help="load the stored records and their trace exports")
    checking = commands.add_parser("check", help="check the red-team page against the stored records")
    for command in (loading, checking):
        command.add_argument("--records", action="append", help="a folder or record file; default: round 1")
    loading.add_argument("--host", default="127.0.0.1")
    loading.add_argument("--port", type=int, default=stackenv.eval_db_port(os.environ))
    loading.add_argument("--dbname", default="countersign")
    checking.add_argument("--desk-url", default=stackenv.desk_url(os.environ))
    checking.add_argument("--out", type=Path, help="also write the JSON report to this file")
    arguments = parser.parse_args(argv)
    runs = _sources(arguments)
    if arguments.command == "load":
        report = load_url(_migrator_url(arguments.host, arguments.port, arguments.dbname), runs)
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0
    for name in ("A4_HARNESS_CLERK", "A4_HARNESS_CLERK_PASSWORD"):
        if not os.environ.get(name):
            print(f"set {name}", file=sys.stderr)
            return 2
    from evals.harness.web import signed_in

    # signed_in returns a client that has already made the sign-in requests, so it is closed, not entered again.
    with contextlib.closing(
        signed_in(arguments.desk_url, os.environ["A4_HARNESS_CLERK"], os.environ["A4_HARNESS_CLERK_PASSWORD"])
    ) as client:
        report = {**check_page(client, runs), "desk_url": arguments.desk_url}
    text = json.dumps(report, indent=2, sort_keys=True)
    if arguments.out is not None:
        arguments.out.write_text(text + "\n", encoding="ascii")
    print(text)
    return 0 if report["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
