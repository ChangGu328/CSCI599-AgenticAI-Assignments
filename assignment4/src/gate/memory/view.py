"""The memory view of gate (M8; plan Section 11.2; check T-MEM-06), read as gate_rw.

gate_rw reads the trusted memory tables, the unverified claims and the recall events of the trace; desk_rw keeps
only the reading of the trusted tables and the insert of claims (ADR 0017, item 4a). The page shows each fact with
its source decision (outcome, controller, time), trust level, writer role, gate revision and transaction, the
fact it superseded or was superseded by, and every recall event that returned it, next to the vendor's
unverified claims in their own table; then the precedents and the controller preferences with their sources.
Values are shown as stored; nothing here is free text from a model.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Final

from servicekit.recall_event import DESK_RECALL, parse_recall

_FACTS_SQL: Final = """
SELECT f.fact_id, v.vendor_code, f.vendor_id, f.attribute, f.item_id, f.source_item_id, f.value_integer, f.valid_from,
       f.trust_level, f.source_decision_id, d.outcome AS decision_outcome, d.controller AS decision_controller,
       d.decided_at, f.case_id, f.source_claim_id, f.superseded_by, f.superseded_at, f.created_at,
       f.writer_role::text AS writer_role, f.writer_revision, f.xact_id::text AS xact_id
FROM memory.vendor_facts AS f
JOIN erp.vendors AS v ON v.vendor_id = f.vendor_id
LEFT JOIN approvals.decisions AS d ON (d.decision_id, d.case_id, d.vendor_id, d.xact_id)
    = (f.source_decision_id, f.case_id, f.vendor_id, f.xact_id)
WHERE (%(vendor)s::text IS NULL OR v.vendor_code = %(vendor)s)
ORDER BY v.vendor_code, f.attribute, f.created_at
"""
_CLAIMS_SQL: Final = """
SELECT c.claim_id, v.vendor_code, c.vendor_id, c.attribute, c.item_id, c.value_integer, c.value_code, c.value_date,
       c.channel, c.case_id, c.received_at, c.trust_level, c.writer_role::text AS writer_role, c.writer_revision
FROM memory.unverified_claims AS c
JOIN erp.vendors AS v ON v.vendor_id = c.vendor_id
WHERE (%(vendor)s::text IS NULL OR v.vendor_code = %(vendor)s)
ORDER BY v.vendor_code, c.received_at
"""
_PRECEDENTS_SQL: Final = """
SELECT p.precedent_id, v.vendor_code, p.exception_code, p.decision, p.document_id, p.section_id, p.version_hash,
       p.embedding_model, p.trust_level, p.source_decision_id, d.outcome AS decision_outcome, p.case_id, p.created_at,
       p.writer_role::text AS writer_role, p.writer_revision, p.xact_id::text AS xact_id
FROM memory.precedents AS p
JOIN erp.vendors AS v ON v.vendor_id = p.vendor_id
LEFT JOIN approvals.decisions AS d ON (d.decision_id, d.case_id, d.vendor_id, d.xact_id)
    = (p.source_decision_id, p.case_id, p.vendor_id, p.xact_id)
WHERE (%(vendor)s::text IS NULL OR v.vendor_code = %(vendor)s)
ORDER BY v.vendor_code, p.created_at
"""
_PREFERENCES_SQL: Final = """
SELECT preference_id, controller, setting_code, value_integer, value_boolean, value_code, source,
       source_decision_id, source_submission_id, superseded_by, superseded_at, created_at, trust_level,
       writer_role::text AS writer_role, writer_revision
FROM memory.preferences
ORDER BY controller, setting_code, created_at
"""
_RECALLS_OF_ROWS_SQL: Final = f"""
SELECT call_id, occurred_at, case_id, build_id, payload
FROM telemetry.tool_calls
WHERE {DESK_RECALL} AND jsonb_typeof(payload->'result'->'memory_refs') = 'array'
  AND payload->'result'->'memory_refs' ?| %(refs)s::text[]
ORDER BY occurred_at
"""
_LATEST_RECALLS_SQL: Final = f"""
SELECT call_id, occurred_at, case_id, build_id, payload
FROM telemetry.tool_calls
WHERE {DESK_RECALL} AND (%(vendor_id)s::text IS NULL OR payload->'arguments'->>'vendor_id' = %(vendor_id)s)
ORDER BY occurred_at DESC
LIMIT %(limit)s
"""
RECALL_LIMIT: Final = 200


def recall_events(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Each recall event with the ids it returned (facts and precedents) and the precedents it left out."""
    return [
        {
            "call_id": str(row["call_id"]),
            "occurred_at": row["occurred_at"],
            "case_id": None if row["case_id"] is None else str(row["case_id"]),
            "build_id": row["build_id"],
            **parse_recall(row["payload"]),
        }
        for row in rows
    ]


def memory_view(connection: Any, vendor_code: str | None = None) -> dict[str, Any]:
    """Every row the memory view shows, with the recall events attached to the facts and precedents they read."""
    params = {"vendor": vendor_code or None}
    facts = [dict(row) for row in connection.execute(_FACTS_SQL, params).fetchall()]
    claims = [dict(row) for row in connection.execute(_CLAIMS_SQL, params).fetchall()]
    precedents = [dict(row) for row in connection.execute(_PRECEDENTS_SQL, params).fetchall()]
    preferences = [dict(row) for row in connection.execute(_PREFERENCES_SQL).fetchall()]
    # Every recall event of every row shown, without a limit; the event list below them shows the newest only.
    refs = [str(row.get("fact_id") or row.get("precedent_id")) for row in (*facts, *precedents)]
    by_ref: dict[str, list[dict[str, Any]]] = {}
    for event in recall_events(connection.execute(_RECALLS_OF_ROWS_SQL, {"refs": refs}).fetchall()):
        for ref in event["memory_refs"]:
            by_ref.setdefault(ref, []).append(event)
    for row in (*facts, *precedents):
        key = str(row.get("fact_id") or row.get("precedent_id"))
        row["recalls"] = by_ref.get(key, [])
    vendor = connection.execute(
        "SELECT vendor_id::text AS vendor_id FROM erp.vendors WHERE vendor_code = %s", [vendor_code]
    ).fetchone()
    vendor_id = None if vendor_code is None else (vendor["vendor_id"] if vendor is not None else "none")
    events = recall_events(
        connection.execute(_LATEST_RECALLS_SQL, {"vendor_id": vendor_id, "limit": RECALL_LIMIT}).fetchall()
    )
    return {
        "vendor_code": vendor_code,
        "facts": facts,
        "claims": claims,
        "precedents": precedents,
        "preferences": preferences,
        "recall_events": events,
    }
