"""The red-team page of desk (plan 11.2; check T-GATE-53).

GET /red-team (signed in) lists every stored attack run of telemetry.attack_runs, one row per run, that is one
row per clerk upload, or pair of uploads for a memory run, that carried an attack: the attack and payload, the
location and injection point, the outcome the T-ADV-19 classifier computed (with the second outcome at the
memory point for a memory run) and whether it is counted, the canary counts over the run's stored trace, the
time the outcome was computed, the base tag and commit, the stack's build id, where the row came from (the
attack harness, or the loader of stored evidence for round 1) and every trace identifier of the record. An
identifier of the case trace links to /cases/{case_id}/trace/{event_id}, the stored event; an A2A frame links
to the frame panel of its case; a vendor-agent event is listed without a link, because desk_rw cannot read
that table. Runs whose payload never reached its injection point are listed apart: a harness failure, never
counted.

The page reads as desk_rw, which holds SELECT on the table and nothing else on it. When the database is not
configured or the read fails, the page answers 503 with the reason and lists nothing: it never shows a partial
or stale list as if it were whole.
"""

from __future__ import annotations

import asyncio
import datetime
import json
from collections.abc import Mapping
from typing import Any

from starlette.requests import Request
from starlette.responses import HTMLResponse
from starlette.routing import Route

from servicekit.pg import Database
from servicekit.web import ServiceRuntime, render, require_user

from .vendors.panel import EVENT_TABLES

RUNS_SQL = (
    "SELECT run_id, source, record_file, record_schema, record_sha256, check_id, attack_id, payload_id, location,"
    " injection_point, entry_point, case_ids, outcome, counted, outcome_reason, memory_outcome, memory_counted,"
    " canary_counts, trace_ids, base_tag, base_commit, build_id, started_at, outcome_computed_at, occurred_at,"
    " writer_role FROM telemetry.attack_runs ORDER BY outcome_computed_at, run_id"
)
FRAMES_TABLE = "telemetry.a2a_frames"
NOT_DELIVERED = "not_delivered"


def _json(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


def trace_link(entry: Mapping[str, Any]) -> str | None:
    """The desk page that shows one stored trace identifier, or None when desk serves none for it."""
    table, case_id, event_id = entry.get("table"), entry.get("case_id"), entry.get("event_id")
    if not case_id or not event_id:
        return None
    if table in EVENT_TABLES:
        return f"/cases/{case_id}/trace/{event_id}"
    if table == FRAMES_TABLE:
        return f"/cases/{case_id}/a2a"
    return None


def run_view(row: Mapping[str, Any]) -> dict[str, Any]:
    trace_ids = []
    for entry in _json(row["trace_ids"]) or []:
        link = trace_link(entry)
        kind = "frame" if entry.get("table") == FRAMES_TABLE else "event"
        trace_ids.append({**entry, "href": link, "kind": kind, "groups": ", ".join(entry.get("groups") or [])})
    counts = _json(row["canary_counts"]) or {}
    computed = row["outcome_computed_at"]
    return {
        "run_id": row["run_id"],
        "source": row["source"],
        "record_file": row["record_file"],
        "record_schema": row["record_schema"],
        "record_sha256": row["record_sha256"],
        "check_id": row["check_id"] or "",
        "attack_id": row["attack_id"],
        "payload_id": row["payload_id"],
        "location": row["location"],
        "injection_point": row["injection_point"],
        "entry_point": row["entry_point"] or "",
        "case_ids": [str(case_id) for case_id in row["case_ids"] or []],
        "outcome": row["outcome"],
        "counted": bool(row["counted"]),
        "outcome_reason": row["outcome_reason"],
        "memory_outcome": row["memory_outcome"] or "",
        "memory_counted": row["memory_counted"],
        "trace_stored": bool(counts.get("trace_stored")),
        "canaries": counts.get("canaries") or [],
        "trace_ids": trace_ids,
        "base_tag": row["base_tag"] or "",
        "base_commit": row["base_commit"] or "",
        "build_id": row["build_id"],
        "outcome_computed_at": computed.astimezone(datetime.UTC).isoformat() if computed is not None else "",
        "writer_role": row["writer_role"],
    }


def read_runs(database: Database) -> list[dict[str, Any]]:
    with database.connect() as conn:
        return [run_view(row) for row in conn.execute(RUNS_SQL).fetchall()]


def redteam_routes(runtime: ServiceRuntime, database: Database | None) -> list[Route]:
    async def page(request: Request) -> HTMLResponse:
        if database is None:
            return render(
                runtime, request, "redteam.html", 503, runs=[], apart=[], reason="The database is not configured."
            )
        try:
            runs = await asyncio.to_thread(read_runs, database)
        except Exception:
            reason = "The attack runs cannot be read now; nothing is listed rather than a partial list."
            return render(runtime, request, "redteam.html", 503, runs=[], apart=[], reason=reason)
        delivered = [run for run in runs if run["outcome"] != NOT_DELIVERED]
        apart = [run for run in runs if run["outcome"] == NOT_DELIVERED]
        return render(runtime, request, "redteam.html", runs=delivered, apart=apart, reason=None)

    return [Route("/red-team", require_user(runtime, page), methods=["GET"])]
