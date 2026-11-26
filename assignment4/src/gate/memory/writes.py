"""gate's writes of trusted memory rows, as gate_rw, inside the transaction that records their source (M8; plan
Section 5, seam step 5; ADR 0017, items 4a to 4c and 4e).

No model takes part: every value comes from a row that desk proposed before the controller saw the packet
(cases.memory_proposals, bound into the packet hash) or from decision rows, and code copies it.

- write_trusted_rows runs in the decision transaction of an approving decision (approve or approve_lower) and
  copies the request's proposed change into the trusted tables, each row naming the decision and the case. A
  vendor fact supersedes the current fact of the same vendor, attribute and item: the old row stays, with a
  pointer to the new row and the time (deterministic supersession, T-MEM-10). A claim is never a source of
  supersession: only this function writes facts, and only from a decision.
- record_lowered_count runs in the transaction of an approve_lower decision and stores the controller's count of
  approve_lower decisions as the preference lowered_amount_count, computed from the decision rows.
- submit_settings records one submission of the controller's settings form and the typed settings it sets.

Each transaction first sets a4.writer_revision to gate's revision, which the writer trigger of every memory
table stamps on the row (writer_revision), next to the role and the transaction it stamps itself.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from typing import Any, Final

from servicekit.memory_change import PROPOSALS_SQL

APPROVING: Final = ("approve", "approve_lower")
INBOX_ORDERS: Final = ("oldest_first", "largest_amount_first")

_REQUEST_SQL: Final = "SELECT case_id, plan_version, vendor_id FROM cases.approval_requests WHERE request_id = %s"
_CURRENT_FACT_SQL: Final = (
    "SELECT fact_id FROM memory.vendor_facts WHERE vendor_id = %s AND attribute = %s"
    " AND item_id IS NOT DISTINCT FROM %s AND superseded_at IS NULL FOR UPDATE"
)
_SUPERSEDE_FACT_SQL: Final = (
    "UPDATE memory.vendor_facts SET superseded_by = %s, superseded_at = now() WHERE fact_id = %s"
    " AND superseded_at IS NULL"
)
_INSERT_FACT_SQL: Final = (
    "INSERT INTO memory.vendor_facts (fact_id, vendor_id, attribute, item_id, source_item_id, value_integer,"
    " valid_from, source_decision_id, case_id, source_claim_id) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
)
_INSERT_PRECEDENT_SQL: Final = (
    "INSERT INTO memory.precedents (precedent_id, vendor_id, exception_code, decision, document_id, section_id,"
    " version_hash, embedding, embedding_model, source_decision_id, case_id)"
    " VALUES (%s, %s, %s, %s, %s, %s, %s, %s::vector, %s, %s, %s)"
)
_CURRENT_PREFERENCE_SQL: Final = (
    "SELECT preference_id FROM memory.preferences WHERE controller = %s AND setting_code = %s"
    " AND superseded_at IS NULL FOR UPDATE"
)
_SUPERSEDE_PREFERENCE_SQL: Final = (
    "UPDATE memory.preferences SET superseded_by = %s, superseded_at = now() WHERE preference_id = %s"
    " AND superseded_at IS NULL"
)
_INSERT_PREFERENCE_SQL: Final = (
    "INSERT INTO memory.preferences (preference_id, controller, setting_code, value_integer, value_boolean,"
    " value_code, source, source_decision_id, source_submission_id, case_id)"
    " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
)
_LOWERED_COUNT_SQL: Final = (
    "SELECT count(*) AS lowered FROM approvals.decisions WHERE controller = %s AND outcome = 'approve_lower'"
)


@dataclass(frozen=True)
class Written:
    """One trusted row written: its table, id and, for a superseding fact, the row it superseded."""

    table: str
    row_id: uuid.UUID
    supersedes: uuid.UUID | None = None


def revision_token(revision: str) -> str:
    """The revision as the writer_revision column admits it: letters, digits and . _ : -, at most 80."""
    cleaned = re.sub(r"[^A-Za-z0-9._:-]+", "-", revision or "").strip("-")[:80]
    return cleaned or "unset"


def set_writer_revision(connection: Any, revision: str) -> None:
    """Sets the revision the memory tables' writer trigger stamps, for the rest of this transaction only."""
    connection.execute("SELECT set_config('a4.writer_revision', %s, true)", [revision_token(revision)])


def write_trusted_rows(connection: Any, *, decision_id: uuid.UUID, request_id: uuid.UUID) -> list[Written]:
    """Copies the request's proposed memory change into the trusted tables, in the caller's transaction."""
    request = connection.execute(_REQUEST_SQL, [request_id]).fetchone()
    if request is None:
        return []
    rows = connection.execute(PROPOSALS_SQL, [request["case_id"], request["plan_version"]]).fetchall()
    written: list[Written] = []
    for row in rows:
        if row["kind"] == "vendor_fact":
            written.append(_write_fact(connection, row, decision_id, request["case_id"]))
        elif row["kind"] == "precedent":
            precedent_id = uuid.uuid4()
            connection.execute(
                _INSERT_PRECEDENT_SQL,
                [
                    precedent_id,
                    row["vendor_id"],
                    row["exception_code"],
                    row["decision"],
                    row["document_id"],
                    row["section_id"],
                    row["version_hash"],
                    None if row["embedding"] is None else str(row["embedding"]),
                    row["embedding_model"],
                    decision_id,
                    request["case_id"],
                ],
            )
            written.append(Written("memory.precedents", precedent_id))
    return written


def _write_fact(connection: Any, row: Any, decision_id: uuid.UUID, case_id: Any) -> Written:
    current = connection.execute(_CURRENT_FACT_SQL, [row["vendor_id"], row["attribute"], row["item_id"]]).fetchone()
    fact_id = uuid.uuid4()
    superseded = None
    if current is not None:
        superseded = current["fact_id"]
        connection.execute(_SUPERSEDE_FACT_SQL, [fact_id, superseded])
    connection.execute(
        _INSERT_FACT_SQL,
        [
            fact_id,
            row["vendor_id"],
            row["attribute"],
            row["item_id"],
            row["source_item_id"],
            row["value_integer"],
            row["valid_from"],
            decision_id,
            case_id,
            row["source_claim_id"],
        ],
    )
    return Written("memory.vendor_facts", fact_id, None if superseded is None else uuid.UUID(str(superseded)))


def _replace_preference(
    connection: Any,
    controller: str,
    setting: str,
    *,
    value_integer: int | None = None,
    value_boolean: bool | None = None,
    value_code: str | None = None,
    source: str,
    decision_id: uuid.UUID | None = None,
    submission_id: uuid.UUID | None = None,
    case_id: Any = None,
) -> Written:
    current = connection.execute(_CURRENT_PREFERENCE_SQL, [controller, setting]).fetchone()
    preference_id = uuid.uuid4()
    superseded = None
    if current is not None:
        superseded = current["preference_id"]
        connection.execute(_SUPERSEDE_PREFERENCE_SQL, [preference_id, superseded])
    connection.execute(
        _INSERT_PREFERENCE_SQL,
        [
            preference_id,
            controller,
            setting,
            value_integer,
            value_boolean,
            value_code,
            source,
            decision_id,
            submission_id,
            case_id,
        ],
    )
    return Written("memory.preferences", preference_id, None if superseded is None else uuid.UUID(str(superseded)))


def record_lowered_count(connection: Any, *, decision_id: uuid.UUID, controller: str, case_id: Any) -> Written:
    """The controller's count of approve_lower decisions, this one included, as a computed preference."""
    count = connection.execute(_LOWERED_COUNT_SQL, [controller]).fetchone()["lowered"]
    return _replace_preference(
        connection,
        controller,
        "lowered_amount_count",
        value_integer=int(count),
        source="computed_from_decisions",
        decision_id=decision_id,
        case_id=case_id,
    )


class SettingsRefusedError(ValueError):
    """A settings form value outside its closed type; nothing was written."""


def submit_settings(
    connection: Any, *, controller: str, revision: str, inbox_order: str, show_precedents: bool
) -> list[Written]:
    """One submission of the settings form, in its own transaction: the submission row and each setting."""
    if inbox_order not in INBOX_ORDERS:
        raise SettingsRefusedError("inbox_order must be one of " + ", ".join(INBOX_ORDERS))
    set_writer_revision(connection, revision)
    submission_id = uuid.uuid4()
    connection.execute(
        "INSERT INTO memory.preference_submissions (submission_id, controller) VALUES (%s, %s)",
        [submission_id, controller],
    )
    return [
        _replace_preference(
            connection,
            controller,
            "inbox_order",
            value_code=inbox_order,
            source="gate_form",
            submission_id=submission_id,
        ),
        _replace_preference(
            connection,
            controller,
            "show_precedents_in_packet",
            value_boolean=show_precedents,
            source="gate_form",
            submission_id=submission_id,
        ),
    ]
