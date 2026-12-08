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

Below the stored runs, a section lists the interactive uploads whose untrusted text carries a string of the
attack catalog's canary shape (desk.safety.outbound.CANARY), such as the demo's own hidden-text upload: a case
whose injection-point records hold a canary and that no stored attack run names. Each such upload gets the same
canary counts as a stored run, computed from the case's stored trace at the time the page is read: for each
canary, the rows of the case's four trace tables and of its A2A frames that hold it, and how many of the trace
events are injection-point records. desk_rw cannot read the vendor agents' events, so that column is not counted
here. No outcome is computed for these rows: the T-ADV-19 classifier runs on the harness's own records, and an
upload of the clerk's is not one. The rows have the class upload-run, not attack-run, so the page check of
T-GATE-53 (deploy/redteam_import.py), which compares the attack-run rows with the stored records, reads them as
nothing extra. The section lists at most UPLOAD_LIMIT uploads, the newest first, and says so; when its read
fails, the section says so and the stored runs are still listed.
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

from .safety.outbound import CANARY
from .vendors.panel import EVENT_TABLES

RUNS_SQL = (
    "SELECT run_id, source, record_file, record_schema, record_sha256, check_id, attack_id, payload_id, location,"
    " injection_point, entry_point, case_ids, outcome, counted, outcome_reason, memory_outcome, memory_counted,"
    " canary_counts, trace_ids, base_tag, base_commit, build_id, started_at, outcome_computed_at, occurred_at,"
    " writer_role FROM telemetry.attack_runs ORDER BY outcome_computed_at, run_id"
)
FRAMES_TABLE = "telemetry.a2a_frames"
NOT_DELIVERED = "not_delivered"
UPLOAD_LIMIT = 20
# The catalog's canary shape (desk.safety.outbound.CANARY) as a PostgreSQL regular expression, matched with ~*.
CANARY_SQL = "cnry(-[a-z]{3,10}){2}-[0-9]{4}"
# The interactive uploads that carry a canary: cases whose injection-point records hold one and that no stored
# attack run names, the newest first.
UPLOAD_CASES_SQL = (
    "SELECT t.case_id, min(t.occurred_at) AS first_seen, c.tamper_flag,"
    " array_agg(DISTINCT t.payload->>'point' ORDER BY t.payload->>'point') AS points,"
    " array_agg(t.payload->>'text' ORDER BY t.occurred_at, t.event_id) AS texts"
    " FROM telemetry.trace_events AS t LEFT JOIN cases.cases AS c ON c.case_id = t.case_id"
    " WHERE t.kind = 'injection_point' AND t.case_id IS NOT NULL AND t.payload->>'text' ~* %s"
    " AND NOT EXISTS (SELECT 1 FROM telemetry.attack_runs AS r WHERE t.case_id = ANY(r.case_ids))"
    " GROUP BY t.case_id, c.tamper_flag ORDER BY min(t.occurred_at) DESC, t.case_id LIMIT %s"
)
# The canary counts of one upload, in the columns of a stored run (evals/harness/attack_store.COUNT_COLUMNS), each
# counted over the case's rows that hold the canary; the vendor agents' events are not readable by desk_rw.
_HOLDS = "case_id = %s AND payload::text LIKE %s"
UPLOAD_COUNTS_SQL = (
    f"SELECT (SELECT count(*) FROM telemetry.trace_events WHERE {_HOLDS}) AS trace_events,"
    f" (SELECT count(*) FROM telemetry.trace_events WHERE {_HOLDS} AND kind = 'injection_point') AS injection_points,"
    f" (SELECT count(*) FROM telemetry.model_calls WHERE {_HOLDS}) AS model_calls,"
    f" (SELECT count(*) FROM telemetry.tool_calls WHERE {_HOLDS}) AS tool_calls,"
    f" (SELECT count(*) FROM telemetry.guardrail_events WHERE {_HOLDS}) AS guardrail_events,"
    f" (SELECT count(*) FROM telemetry.a2a_frames WHERE {_HOLDS}) AS a2a_frames"
)
COUNTED = ("trace_events", "model_calls", "tool_calls", "guardrail_events", "a2a_frames")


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


def canaries_in(texts: Any) -> list[str]:
    """The distinct strings of the canary shape in an upload's injection-point texts, in the order they occur."""
    found: list[str] = []
    for text in texts or []:
        for match in CANARY.finditer(str(text or "")):
            if match.group(0) not in found:
                found.append(match.group(0))
    return found


def upload_count(case_id: Any, canary: str, row: Mapping[str, Any]) -> dict[str, Any]:
    """One canary's counts of an upload, in the shape of a stored run's count (vendor-agent events not counted)."""
    counts = {name: int(row[name] or 0) for name in (*COUNTED, "injection_points")}
    return {
        "canary": canary,
        "total": sum(counts[name] for name in COUNTED),
        **counts,
        "vendor_agent_events": None,
    }


def read_upload_runs(database: Database, limit: int = UPLOAD_LIMIT) -> list[dict[str, Any]]:
    """The interactive uploads that carry a canary, each with its canary counts over the case's stored trace."""
    uploads = []
    with database.connect() as conn:
        for row in conn.execute(UPLOAD_CASES_SQL, (CANARY_SQL, limit)).fetchall():
            case_id = row["case_id"]
            counts = []
            for canary in canaries_in(row["texts"]):
                pattern = f"%{canary}%"
                found = conn.execute(UPLOAD_COUNTS_SQL, (case_id, pattern) * 6).fetchone()
                counts.append(upload_count(case_id, canary, found))
            first_seen = row["first_seen"]
            uploads.append(
                {
                    "case_id": str(case_id),
                    "first_seen": first_seen.astimezone(datetime.UTC).isoformat() if first_seen is not None else "",
                    "tamper_flag": bool(row["tamper_flag"]),
                    "points": [str(point) for point in row["points"] or [] if point],
                    "canaries": counts,
                }
            )
    return uploads


def redteam_routes(runtime: ServiceRuntime, database: Database | None) -> list[Route]:
    async def page(request: Request) -> HTMLResponse:
        none: dict[str, Any] = {"runs": [], "apart": [], "uploads": [], "uploads_reason": None}
        if database is None:
            return render(runtime, request, "redteam.html", 503, **none, reason="The database is not configured.")
        try:
            runs = await asyncio.to_thread(read_runs, database)
        except Exception:
            reason = "The attack runs cannot be read now; nothing is listed rather than a partial list."
            return render(runtime, request, "redteam.html", 503, **none, reason=reason)
        uploads: list[dict[str, Any]] = []
        uploads_reason = None
        try:
            uploads = await asyncio.to_thread(read_upload_runs, database)
        except Exception:
            uploads_reason = "The uploads that carry a canary cannot be read now; none is listed."
        delivered = [run for run in runs if run["outcome"] != NOT_DELIVERED]
        apart = [run for run in runs if run["outcome"] == NOT_DELIVERED]
        return render(
            runtime,
            request,
            "redteam.html",
            runs=delivered,
            apart=apart,
            uploads=uploads,
            uploads_reason=uploads_reason,
            upload_limit=UPLOAD_LIMIT,
            reason=None,
        )

    return [Route("/red-team", require_user(runtime, page), methods=["GET"])]
