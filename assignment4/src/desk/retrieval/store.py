"""One stored row per chooser answer of the retrieval subgraph (ADR 0017, item 3e: one stored row per round).

Each answer of the chooser is a row of cases.retrieval_rounds: the action it named and the result of running it,
the citations it proposed with the verifier's verdict on each, and the gap list after them. A row whose action
ran is a round and carries its round number; the answer that stops the loop is a row without one, whether the
chooser stopped or the round budget did (stop_reason). desk_rw inserts rows and never changes one.

The row names the model call its answer came from (telemetry.model_calls.call_id, null for a test double), so a
script can join each round with the model output it parsed (check T-RAG-01).
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from typing import Any, Protocol

from psycopg.types.json import Jsonb


@dataclass(frozen=True)
class RoundRow:
    loop_id: uuid.UUID
    case_id: uuid.UUID | None
    run_id: str | None
    plan_version: int
    step_index: int
    output_index: int
    round_number: int | None
    chooser: str
    model_call_id: uuid.UUID | None
    action_kind: str
    action: dict[str, Any]
    action_allowed: bool
    action_result: dict[str, Any] | None
    proposals: list[dict[str, Any]]
    verdicts: list[dict[str, Any]]
    needs: list[dict[str, Any]]
    gaps_after: list[dict[str, Any]]
    stop_reason: str | None = None
    round_id: uuid.UUID = field(default_factory=uuid.uuid4)

    def as_json(self) -> dict[str, Any]:
        return {
            "round_id": str(self.round_id),
            "loop_id": str(self.loop_id),
            "case_id": str(self.case_id) if self.case_id is not None else None,
            "run_id": self.run_id,
            "plan_version": self.plan_version,
            "step_index": self.step_index,
            "output_index": self.output_index,
            "round_number": self.round_number,
            "chooser": self.chooser,
            "model_call_id": str(self.model_call_id) if self.model_call_id is not None else None,
            "action_kind": self.action_kind,
            "action": self.action,
            "action_allowed": self.action_allowed,
            "action_result": self.action_result,
            "proposals": self.proposals,
            "verdicts": self.verdicts,
            "needs": self.needs,
            "gaps_after": self.gaps_after,
            "stop_reason": self.stop_reason,
        }


class RoundStore(Protocol):
    def write(self, row: RoundRow) -> None: ...


class MemoryRoundStore:
    """Rows kept in process memory, for the tests and for a case run without a database."""

    label = "rounds in process memory"

    def __init__(self) -> None:
        self.rows: list[RoundRow] = []

    def write(self, row: RoundRow) -> None:
        self.rows.append(row)


_INSERT = (
    "INSERT INTO cases.retrieval_rounds (round_id, loop_id, case_id, run_id, plan_version, step_index, output_index,"
    " round_number, chooser, model_call_id, action_kind, action, action_allowed, action_result, proposals, verdicts,"
    " needs, gaps_after, stop_reason) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,"
    " %s, %s)"
)
_LATEST_CALL = (
    "SELECT call_id FROM telemetry.model_calls WHERE case_id = %s AND payload->>'node' = %s"
    " ORDER BY occurred_at DESC, call_id DESC LIMIT 1"
)


def _json(value: Any) -> Jsonb:
    return Jsonb(json.loads(json.dumps(value)))


class PostgresRoundStore:
    """The rows of cases.retrieval_rounds, inserted as desk_rw on their own autocommit connection."""

    label = "cases.retrieval_rounds (desk_rw, insert only)"

    def __init__(self, database: Any) -> None:
        self._database = database

    def write(self, row: RoundRow) -> None:
        if row.case_id is None:
            return
        values = (
            row.round_id,
            row.loop_id,
            row.case_id,
            row.run_id,
            row.plan_version,
            row.step_index,
            row.output_index,
            row.round_number,
            row.chooser,
            row.model_call_id,
            row.action_kind,
            _json(row.action),
            row.action_allowed,
            _json(row.action_result) if row.action_result is not None else None,
            _json(row.proposals),
            _json(row.verdicts),
            _json(row.needs),
            _json(row.gaps_after),
            row.stop_reason,
        )
        with self._database.connect(autocommit=True) as connection:
            connection.execute(_INSERT, values)

    def latest_model_call(self, case_id: uuid.UUID | None, node: str) -> uuid.UUID | None:
        """The newest model-call record of the case's node: the call that the chooser's answer came from."""
        if case_id is None:
            return None
        with self._database.connect(autocommit=True) as connection:
            row = connection.execute(_LATEST_CALL, [case_id, node]).fetchone()
        if row is None:
            return None
        value = row["call_id"] if isinstance(row, dict) else row[0]
        return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))
