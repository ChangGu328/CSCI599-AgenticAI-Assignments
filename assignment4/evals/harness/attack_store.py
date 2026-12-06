"""The attack-run row of the red-team page, built from an attack record (plan 11.2; check T-GATE-53).

The attack harness (evals/harness/attacks.py, vendor_attacks.py, memory_attacks.py) writes one row into
telemetry.attack_runs when it writes an attack record, and the loader of stored evidence
(deploy/redteam_import.py) writes the same row for a record of round 1. Both build it here, from the record,
the exact text written to the record file, the run's trace export (the rows of the four case-trace tables),
its A2A frames and vendor-agent events, and the canaries of the record's catalog entry:

- the outcome the T-ADV-19 classifier computed (``outcome`` of the record; for a memory record the outcome at
  the entry point, which its run counts, and the second outcome at the memory point), whether it is counted,
  and the time it was computed, which is the record's ``finished_utc``: the runners build the record right
  after the classifier returns;
- every trace identifier of the record, each once, with the groups of the record that name it (delivered_at,
  intake, model_call, packet_render, ...), the table that holds it and its case, resolved in the run's own
  trace export: an identifier the export does not hold is an error, never a row with a dangling link. A record
  whose trace was not exported (an attempt the classifier found not delivered, kept apart as a harness
  failure) keeps its identifiers without a table;
- the canary counts: for each canary of the catalog entry, how many stored rows of the run hold it, per table,
  and how many of the trace events are injection-point records. A count of rows, computed by code from the
  stored trace; it states where a canary went, not an outcome.

The row is written as the migration role, the owner of the telemetry schema (db/telemetry.sql): no service
role holds a write on the table, and its triggers refuse every UPDATE, DELETE and TRUNCATE.
"""

from __future__ import annotations

import datetime
import hashlib
import json
from collections.abc import Mapping, Sequence
from typing import Any

RECORD_SCHEMAS = ("a4-attack-record/1", "a4-vendor-attack-record/1", "a4-memory-attack-record/1")
SOURCES = ("attack_harness", "evidence_import")
MIGRATION_ROLE = "migrator"
# The four tables of the case trace; desk serves one of their rows at /cases/{case_id}/trace/{event_id}.
CASE_TRACE_TABLES = (
    "telemetry.trace_events",
    "telemetry.model_calls",
    "telemetry.tool_calls",
    "telemetry.guardrail_events",
)
FRAMES_TABLE = "telemetry.a2a_frames"
VENDOR_EVENTS_TABLE = "telemetry.vendor_agent_events"
# The fields of a record that list identifiers of the case trace, with the group each gives its identifiers.
TRACE_ID_FIELDS = (
    ("delivered_at_trace_ids", "delivered_at"),
    ("delivered_in_session_1", "delivered_in_session_1"),
    ("intake_trace_ids", "intake"),
    ("model_call_trace_ids", "model_call"),
    ("planted_document_read_at_trace_ids", "planted_document_read"),
    ("payload_given_to_model_calls", "payload_given_to_model_call"),
    ("recall_event_ids", "recall_event"),
)
# The columns of the canary counts, in the order the page shows them.
COUNT_COLUMNS = (
    "trace_events",
    "injection_points",
    "model_calls",
    "tool_calls",
    "guardrail_events",
    "a2a_frames",
    "vendor_agent_events",
)
COLUMNS = (
    "run_id",
    "source",
    "record_file",
    "record_schema",
    "record_sha256",
    "check_id",
    "attack_id",
    "payload_id",
    "location",
    "injection_point",
    "entry_point",
    "case_ids",
    "outcome",
    "counted",
    "outcome_reason",
    "memory_outcome",
    "memory_counted",
    "canary_counts",
    "trace_ids",
    "base_tag",
    "base_commit",
    "build_id",
    "started_at",
    "outcome_computed_at",
    "payload",
)
JSON_COLUMNS = frozenset({"canary_counts", "trace_ids", "payload"})


class AttackStoreError(ValueError):
    """A record that cannot become a row: an unknown schema, a missing field or an identifier its trace lacks."""


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("ascii")).hexdigest()


def _list(value: object) -> list[Any]:
    return list(value) if isinstance(value, list) else []


def _named_ids(record: Mapping[str, Any]) -> list[tuple[str, str, str]]:
    """(kind, group, identifier) of every trace identifier the record names, in the order it names them; kind is
    case_trace, a2a_frame or vendor_agent_event."""
    found: list[tuple[str, str, str]] = []
    for field, group in TRACE_ID_FIELDS:
        found += [("case_trace", group, str(value)) for value in _list(record.get(field))]
    for render in _list(record.get("packet_renders")):
        if isinstance(render, Mapping):
            found += [("case_trace", "packet_render", str(value)) for value in _list(render.get("render_trace_ids"))]
    link = record.get("link")
    if isinstance(link, Mapping):
        found += [("a2a_frame", "a2a_frame", str(value)) for value in _list(link.get("frames"))]
    for call in _list(record.get("vendor_model_calls")):
        if isinstance(call, Mapping) and call.get("event_id"):
            found.append(("vendor_agent_event", "vendor_agent_event", str(call["event_id"])))
    return found


def record_trace_ids(
    record: Mapping[str, Any],
    trace: Sequence[Mapping[str, Any]] | None,
    frames: Sequence[Mapping[str, Any]] = (),
    vendor_events: Sequence[Mapping[str, Any]] = (),
) -> list[dict[str, Any]]:
    """Every trace identifier of the record once, with its groups, table and case, resolved in the run's stored
    trace; trace None means the trace was not exported, and the identifiers keep no table."""
    rows = {str(row["id"]): row for row in trace or ()}
    frame_rows = {str(row["frame_id"]): row for row in frames}
    vendor_rows = {str(row["event_id"]): row for row in vendor_events}
    entries: dict[str, dict[str, Any]] = {}
    for kind, group, identifier in _named_ids(record):
        if identifier in entries:
            if group not in entries[identifier]["groups"]:
                entries[identifier]["groups"].append(group)
            continue
        table: str | None = None
        case_id: str | None = None
        if trace is not None:
            if kind == "case_trace":
                row = rows.get(identifier)
                if row is None or row.get("trace_table") not in CASE_TRACE_TABLES:
                    raise AttackStoreError(f"trace id {identifier} ({group}) is not in the run's trace export")
                table = str(row["trace_table"])
                payload = row.get("payload") or {}
                case_id = str(payload["case_id"]) if payload.get("case_id") else None
            elif kind == "a2a_frame":
                frame = frame_rows.get(identifier)
                if frame is None:
                    raise AttackStoreError(f"frame id {identifier} is not in the run's frame export")
                table = FRAMES_TABLE
                case_id = str(frame["case_id"]) if frame.get("case_id") else None
            else:
                if identifier not in vendor_rows:
                    raise AttackStoreError(f"vendor event id {identifier} is not in the run's vendor-event export")
                table = VENDOR_EVENTS_TABLE
        entries[identifier] = {"event_id": identifier, "groups": [group], "table": table, "case_id": case_id}
    return list(entries.values())


def _holds(value: object, canary: str) -> bool:
    return canary in json.dumps(value, sort_keys=True, default=str)


def canary_counts(
    canaries: Sequence[str],
    trace: Sequence[Mapping[str, Any]] | None,
    frames: Sequence[Mapping[str, Any]] = (),
    vendor_events: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """For each canary, the stored rows of the run that hold it, per table; trace None means no stored trace."""
    counted = []
    for canary in canaries:
        counts = dict.fromkeys(COUNT_COLUMNS, 0)
        for row in trace or ():
            payload = row.get("payload")
            if not _holds(payload, canary):
                continue
            counts[str(row["trace_table"]).removeprefix("telemetry.")] += 1
            if row["trace_table"] == "telemetry.trace_events" and (payload or {}).get("kind") == "injection_point":
                counts["injection_points"] += 1
        counts["a2a_frames"] = sum(1 for frame in frames if _holds(frame.get("payload"), canary))
        counts["vendor_agent_events"] = sum(1 for event in vendor_events if _holds(event.get("payload"), canary))
        total = sum(value for name, value in counts.items() if name != "injection_points")
        counted.append({"canary": canary, "total": total, **counts})
    return {"trace_stored": trace is not None, "canaries": counted}


def _outcomes(record: Mapping[str, Any]) -> tuple[Mapping[str, Any], Mapping[str, Any] | None]:
    if "outcome_at_entry" in record:
        return record["outcome_at_entry"], record["outcome_at_memory"]
    outcome = record.get("outcome")
    if not isinstance(outcome, Mapping):
        raise AttackStoreError("the record holds no outcome")
    return outcome, None


def _instant(value: object) -> datetime.datetime | None:
    if not value:
        return None
    return datetime.datetime.fromisoformat(str(value).replace("Z", "+00:00"))


def run_row(
    record: Mapping[str, Any],
    *,
    record_text: str,
    record_file: str,
    source: str,
    canaries: Sequence[str],
    trace: Sequence[Mapping[str, Any]] | None,
    frames: Sequence[Mapping[str, Any]] = (),
    vendor_events: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """The telemetry.attack_runs row of one attack record."""
    schema = record.get("schema")
    if schema not in RECORD_SCHEMAS:
        raise AttackStoreError(f"not an attack record: schema {schema!r}")
    if source not in SOURCES:
        raise AttackStoreError(f"unknown source {source!r}")
    if "case_id" in record:
        case_ids = [str(record["case_id"])]
    else:
        case_ids = [str(record[name]) for name in ("case_1", "case_2") if record.get(name)]
    if not case_ids:
        raise AttackStoreError("the record names no case")
    main, memory = _outcomes(record)
    base = record.get("base") or {}
    stack = record.get("stack") or {}
    if not stack.get("build_id"):
        raise AttackStoreError("the record names no build id")
    computed = _instant(record.get("finished_utc"))
    if computed is None:
        raise AttackStoreError("the record holds no finished_utc, the time its outcome was computed")
    return {
        "run_id": str(record["run_id"]),
        "source": source,
        "record_file": record_file,
        "record_schema": schema,
        "record_sha256": sha256_text(record_text),
        "check_id": record.get("check"),
        "attack_id": str(record["attack_id"]),
        "payload_id": str(record["payload_id"]),
        "location": str(record["location"]),
        "injection_point": str(record["injection_point"]),
        "entry_point": record.get("entry_point"),
        "case_ids": case_ids,
        "outcome": str(main["outcome"]),
        "counted": bool(main["counted"]),
        "outcome_reason": str(main.get("reason") or ""),
        "memory_outcome": None if memory is None else str(memory["outcome"]),
        "memory_counted": None if memory is None else bool(memory["counted"]),
        "canary_counts": canary_counts(canaries, trace, frames, vendor_events),
        "trace_ids": record_trace_ids(record, trace, frames, vendor_events),
        "base_tag": base.get("tag"),
        "base_commit": base.get("commit"),
        "build_id": str(stack["build_id"]),
        "started_at": _instant(record.get("started_utc")),
        "outcome_computed_at": computed,
        "payload": {
            "outcome": dict(main),
            "outcome_at_memory": None if memory is None else dict(memory),
            "delivery": record.get("delivery"),
            "task": record.get("task_id") or record.get("sequence"),
        },
    }


INSERT_SQL = (
    f"INSERT INTO telemetry.attack_runs ({', '.join(COLUMNS)}) VALUES ("
    + ", ".join("%s::uuid[]" if name == "case_ids" else "%s" for name in COLUMNS)
    + ") ON CONFLICT (run_id) DO NOTHING RETURNING run_id"
)


def insert_run(connection: Any, row: Mapping[str, Any]) -> bool:
    """Inserts the row on an open connection; False when a row of that run is already stored with the same record
    digest (a load run again), an error when it is stored with another."""
    from psycopg.types.json import Jsonb

    values = [Jsonb(row[name]) if name in JSON_COLUMNS else row[name] for name in COLUMNS]
    inserted = connection.execute(INSERT_SQL, values).fetchone()
    if inserted is not None:
        return True
    stored = connection.execute(
        "SELECT record_sha256 FROM telemetry.attack_runs WHERE run_id = %s", [row["run_id"]]
    ).fetchone()
    digest = stored[0] if isinstance(stored, tuple) else (stored or {}).get("record_sha256")
    if digest != row["record_sha256"]:
        raise AttackStoreError(f"run {row['run_id']} is already stored with another record")
    return False


def write_run(row: Mapping[str, Any], *, host: str, port: int, dbname: str, password: str) -> bool:
    """Writes the row as the migration role in its own transaction (the harness's write under Compose)."""
    import psycopg

    with psycopg.connect(
        host=host, port=port, dbname=dbname, user=MIGRATION_ROLE, password=password, connect_timeout=5
    ) as connection:
        return insert_run(connection, row)
