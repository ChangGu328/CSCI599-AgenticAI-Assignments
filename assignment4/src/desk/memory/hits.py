"""The memory hits of a case, for desk's case page (M8; plan Section 4.4, Video): every trusted row that the
case's recall returned, with its source decision, trust level and writer, and every precedent recall left out
with its reason. Read as desk_rw: the case's memory_recall events (telemetry.tool_calls), the trusted memory
tables and the decisions; desk_rw reads no unverified claim, so none can appear here.
"""

from __future__ import annotations

import json
import uuid
from typing import Any, Final, Protocol

from servicekit.pg import Database

_RECALLS_SQL: Final = (
    "SELECT occurred_at, payload FROM telemetry.tool_calls WHERE case_id = %s AND payload->>'tool' = 'memory_recall'"
    " ORDER BY occurred_at"
)
_FACTS_SQL: Final = """
SELECT f.fact_id, f.attribute, f.value_integer, f.valid_from, f.trust_level, f.writer_role::text AS writer_role,
       f.writer_revision, f.source_decision_id, f.case_id AS source_case_id, f.superseded_at,
       d.outcome AS decision_outcome, d.controller AS decision_controller, d.decided_at
FROM memory.vendor_facts AS f
LEFT JOIN approvals.decisions AS d ON d.decision_id = f.source_decision_id
WHERE f.fact_id = ANY(%s::uuid[])
ORDER BY f.attribute
"""
_PRECEDENTS_SQL: Final = """
SELECT p.precedent_id, p.exception_code, p.decision, p.section_id, p.trust_level, p.writer_role::text AS writer_role,
       p.source_decision_id, d.outcome AS decision_outcome, d.controller AS decision_controller, d.decided_at
FROM memory.precedents AS p
LEFT JOIN approvals.decisions AS d ON d.decision_id = p.source_decision_id
WHERE p.precedent_id = ANY(%s::uuid[])
ORDER BY p.exception_code
"""


class MemoryHitsReader(Protocol):
    def hits_for(self, case_id: uuid.UUID) -> dict[str, Any]: ...


def _payload(value: Any) -> dict[str, Any]:
    loaded = json.loads(value) if isinstance(value, str) else value
    return loaded if isinstance(loaded, dict) else {}


class PostgresMemoryHits:
    def __init__(self, database: Database) -> None:
        self._database = database

    def hits_for(self, case_id: uuid.UUID) -> dict[str, Any]:
        with self._database.connect(autocommit=True) as connection:
            recalls = [dict(row) for row in connection.execute(_RECALLS_SQL, [case_id]).fetchall()]
            refs: list[str] = []
            left_out: list[dict[str, Any]] = []
            degraded: list[str] = []
            for row in recalls:
                result = _payload(row["payload"]).get("result") or {}
                refs += [str(value) for value in result.get("memory_refs") or []]
                left_out += [dict(item) for item in result.get("left_out") or []]
                if result.get("degraded"):
                    degraded.append(str(result["degraded"]))
            facts = [dict(row) for row in connection.execute(_FACTS_SQL, [refs]).fetchall()]
            precedents = [dict(row) for row in connection.execute(_PRECEDENTS_SQL, [refs]).fetchall()]
        return {
            "recalls": len(recalls),
            "facts": facts,
            "precedents": precedents,
            "left_out": left_out,
            "degraded": degraded,
        }
