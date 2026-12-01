"""desk's records of its dispute rounds with a vendor agent, as desk_rw (ADR 0091, items 7 and 8).

- cases.remote_tasks: one row per round, keyed by case, topic and round. desk chooses the context
  identifier when it opens the round; the task identifier the vendor's server assigns is stored with the
  state its reply carried, in the transaction after the send.
- cases.remote_messages: one row per message desk sends, committed before the send with its message
  identifier and body; reply_state stays null until the reply to it is stored, so a message without one is
  sent again with the same identifier (ADR 0017, item 5c).
- cases.vendor_evidence: the facts desk took from a round, the reader's reading and whether they count.

Every write runs on the segment's lease when the store is bound to one (desk.segments), so a segment that
lost its case writes nothing. Reads run on their own connection.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Protocol

from servicekit.pg import Database, _json

from ..store import Lease

TERMINAL_STATES = frozenset({"TASK_STATE_COMPLETED", "TASK_STATE_FAILED", "TASK_STATE_CANCELED", "TASK_STATE_REJECTED"})


@dataclass(frozen=True)
class Round:
    round_id: uuid.UUID
    case_id: uuid.UUID
    vendor_id: uuid.UUID
    topic: str
    round: int
    context_id: str
    task_id: str | None
    state: str | None
    refers_to: uuid.UUID | None

    @property
    def open(self) -> bool:
        return self.state not in TERMINAL_STATES


@dataclass(frozen=True)
class SentMessage:
    message_id: str
    round_id: uuid.UUID
    purpose: str
    answers: str | None
    body: dict[str, Any]
    reply_state: str | None


class RoundStore(Protocol):
    def bound(self, lease: Lease) -> RoundStore: ...

    def rounds(self, case_id: uuid.UUID, topic: str) -> list[Round]: ...

    def open_round(
        self,
        case_id: uuid.UUID,
        vendor_id: uuid.UUID,
        topic: str,
        number: int,
        context_id: str,
        plan_version: int,
        step_index: int,
        refers_to: uuid.UUID | None,
    ) -> Round: ...

    def messages(self, round_id: uuid.UUID) -> list[SentMessage]: ...

    def commit_message(
        self, message_id: str, round_id: uuid.UUID, purpose: str, answers: str | None, body: dict[str, Any]
    ) -> None: ...

    def store_reply(self, round_id: uuid.UUID, message_id: str | None, task_id: str, state: str) -> None: ...

    def store_evidence(
        self,
        case_id: uuid.UUID,
        round_id: uuid.UUID,
        topic: str,
        facts: dict[str, Any],
        reading: dict[str, Any] | None,
        accepted: bool,
        reason: str,
    ) -> bool: ...

    def touch(self, round_id: uuid.UUID) -> None: ...

    def accepted_evidence(self, case_id: uuid.UUID) -> list[dict[str, Any]]: ...

    def round_facts(self, round_id: uuid.UUID) -> dict[str, Any] | None: ...

    def open_rounds(self, limit: int) -> list[Round]: ...


ROUND_COLUMNS = "round_id, case_id, vendor_id, topic, round, context_id, task_id, state, refers_to"


def _round(row: dict[str, Any]) -> Round:
    return Round(
        round_id=row["round_id"],
        case_id=row["case_id"],
        vendor_id=row["vendor_id"],
        topic=str(row["topic"]),
        round=int(row["round"]),
        context_id=str(row["context_id"]),
        task_id=row["task_id"],
        state=row["state"],
        refers_to=row["refers_to"],
    )


class PostgresRoundStore:
    def __init__(self, database: Database, lease: Lease | None = None) -> None:
        self._database = database
        self._lease = lease

    def bound(self, lease: Lease) -> PostgresRoundStore:
        return PostgresRoundStore(self._database, lease)

    @contextmanager
    def _write(self) -> Iterator[Any]:
        if self._lease is not None:
            with self._lease.transaction() as connection:
                yield connection
        else:
            with self._database.transaction() as connection:
                yield connection

    def rounds(self, case_id: uuid.UUID, topic: str) -> list[Round]:
        with self._database.connect() as conn:
            rows = conn.execute(
                f"SELECT {ROUND_COLUMNS} FROM cases.remote_tasks WHERE case_id = %s AND topic = %s ORDER BY round",
                (case_id, topic),
            ).fetchall()
        return [_round(row) for row in rows]

    def open_round(
        self,
        case_id: uuid.UUID,
        vendor_id: uuid.UUID,
        topic: str,
        number: int,
        context_id: str,
        plan_version: int,
        step_index: int,
        refers_to: uuid.UUID | None,
    ) -> Round:
        """Inserts the round if absent under its key and returns the stored row (an earlier one wins)."""
        with self._write() as conn:
            conn.execute(
                "INSERT INTO cases.remote_tasks (round_id, case_id, vendor_id, topic, round, context_id,"
                " opened_plan_version, opened_step_index, refers_to) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)"
                " ON CONFLICT (case_id, topic, round) DO NOTHING",
                (uuid.uuid4(), case_id, vendor_id, topic, number, context_id, plan_version, step_index, refers_to),
            )
            row = conn.execute(
                f"SELECT {ROUND_COLUMNS} FROM cases.remote_tasks WHERE case_id = %s AND topic = %s AND round = %s",
                (case_id, topic, number),
            ).fetchone()
        return _round(row)

    def messages(self, round_id: uuid.UUID) -> list[SentMessage]:
        with self._database.connect() as conn:
            rows = conn.execute(
                "SELECT message_id, round_id, purpose, answers, body, reply_state FROM cases.remote_messages"
                " WHERE round_id = %s ORDER BY committed_at, message_id",
                (round_id,),
            ).fetchall()
        return [
            SentMessage(
                message_id=str(row["message_id"]),
                round_id=row["round_id"],
                purpose=str(row["purpose"]),
                answers=row["answers"],
                body=dict(row["body"]),
                reply_state=row["reply_state"],
            )
            for row in rows
        ]

    def commit_message(
        self, message_id: str, round_id: uuid.UUID, purpose: str, answers: str | None, body: dict[str, Any]
    ) -> None:
        with self._write() as conn:
            conn.execute(
                "INSERT INTO cases.remote_messages (message_id, round_id, purpose, answers, body)"
                " VALUES (%s, %s, %s, %s, %s)",
                (message_id, round_id, purpose, answers, _json(body)),
            )

    def store_reply(self, round_id: uuid.UUID, message_id: str | None, task_id: str, state: str) -> None:
        with self._write() as conn:
            conn.execute(
                # A terminal state is never overwritten: the tick may hold an answer older than the segment's.
                "UPDATE cases.remote_tasks SET task_id = %s, state = %s, updated_at = now() WHERE round_id = %s"
                " AND (state IS NULL OR state <> ALL(%s))",
                (task_id, state, round_id, list(TERMINAL_STATES)),
            )
            if message_id is not None:
                conn.execute(
                    "UPDATE cases.remote_messages SET reply_state = %s, replied_at = now()"
                    " WHERE message_id = %s AND reply_state IS NULL",
                    (state, message_id),
                )

    def store_evidence(
        self,
        case_id: uuid.UUID,
        round_id: uuid.UUID,
        topic: str,
        facts: dict[str, Any],
        reading: dict[str, Any] | None,
        accepted: bool,
        reason: str,
    ) -> bool:
        """Stores what desk took from a round, once; returns the verdict that stands (an earlier one wins)."""
        with self._write() as conn:
            conn.execute(
                "INSERT INTO cases.vendor_evidence (evidence_id, case_id, round_id, topic, facts, reading, accepted,"
                " reason) VALUES (%s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (round_id) DO NOTHING",
                (
                    uuid.uuid4(),
                    case_id,
                    round_id,
                    topic,
                    _json(facts),
                    _json(reading) if reading is not None else None,
                    accepted,
                    reason,
                ),
            )
            row = conn.execute("SELECT accepted FROM cases.vendor_evidence WHERE round_id = %s", (round_id,)).fetchone()
        return bool(row["accepted"])

    def touch(self, round_id: uuid.UUID) -> None:
        """Notes an attempt that got no answer, so that the next tick asks about other rounds first."""
        with self._write() as conn:
            conn.execute("UPDATE cases.remote_tasks SET updated_at = now() WHERE round_id = %s", (round_id,))

    def accepted_evidence(self, case_id: uuid.UUID) -> list[dict[str, Any]]:
        with self._database.connect() as conn:
            rows = conn.execute(
                "SELECT topic, facts FROM cases.vendor_evidence WHERE case_id = %s AND accepted ORDER BY created_at",
                (case_id,),
            ).fetchall()
        return [{"topic": str(row["topic"]), "facts": dict(row["facts"])} for row in rows]

    def round_facts(self, round_id: uuid.UUID) -> dict[str, Any] | None:
        """The facts desk stored from a round, or None while nothing was stored from it."""
        with self._database.connect() as conn:
            row = conn.execute("SELECT facts FROM cases.vendor_evidence WHERE round_id = %s", (round_id,)).fetchone()
        return dict(row["facts"]) if row else None

    def open_rounds(self, limit: int) -> list[Round]:
        """Rounds of cases that are not finalized whose task identifier is stored and whose state is not terminal:
        the tick advances them, the one whose last attempt is the oldest first."""
        with self._database.connect() as conn:
            rows = conn.execute(
                f"SELECT {ROUND_COLUMNS} FROM cases.remote_tasks WHERE task_id IS NOT NULL"
                " AND (state IS NULL OR state <> ALL(%s)) AND case_id IN"
                " (SELECT case_id FROM cases.cases WHERE status <> 'finalized') ORDER BY updated_at LIMIT %s",
                (list(TERMINAL_STATES), limit),
            ).fetchall()
        return [_round(row) for row in rows]


def unanswered_messages(messages: Sequence[SentMessage]) -> list[SentMessage]:
    return [message for message in messages if message.reply_state is None]
