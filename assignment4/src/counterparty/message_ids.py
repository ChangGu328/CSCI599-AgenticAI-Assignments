"""The message-id store: a resend after an unknown outcome returns the task the first send opened.

ADR 0017, item 5c: if desk restarted between a send and its stored reply, it sends the same message with
the same message identifier, and counterparty, which stores message identifiers, returns the existing task
instead of opening a second one (check T-A2A-08). The SDK's request handler does not do this, so
DeduplicatingHandler wraps its SendMessage:

- under a PostgreSQL session advisory lock keyed by owner and message identifier, so that a resend that
  arrives while the first send still runs waits for it instead of racing it;
- a known message identifier with its task identifier returns that task as the store holds it now, and
  runs no agent turn;
- a new one is recorded before the turn runs and gets the task identifier after it.

A message with a part of a media type that the Agent Card does not list as an input mode is refused before any of
that (the error ContentTypeNotSupportedError of the protocol, section 3.1.1): a data or text part only.

The owner is the vendor bound to the request's token, so the store is per vendor as the task store is.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable

from a2a.server.context import ServerCallContext
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.types.a2a_pb2 import Message, SendMessageRequest, Task
from a2a.utils.errors import ContentTypeNotSupportedError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from .cards import INPUT_MODES

# A try-lock polled under a bound: a blocking lock would meet the connection's statement timeout while
# the first send is still in its model turn.
TRY_LOCK_SQL = text("SELECT pg_try_advisory_lock(hashtextextended(:lock_key, 599))")
LOCK_WAIT_SECONDS = 150.0
LOCK_POLL_SECONDS = 0.2
UNLOCK_SQL = text("SELECT pg_advisory_unlock(hashtextextended(:lock_key, 599))")
FIND_SQL = text("SELECT task_id FROM vendor.a2a_message_ids WHERE owner = :owner AND message_id = :message_id")
INSERT_SQL = text(
    "INSERT INTO vendor.a2a_message_ids (owner, message_id) VALUES (:owner, :message_id) ON CONFLICT DO NOTHING"
)
UPDATE_SQL = text(
    "UPDATE vendor.a2a_message_ids SET task_id = :task_id"
    " WHERE owner = :owner AND message_id = :message_id AND task_id IS NULL"
)


class MessageInFlightError(Exception):
    """A send with this message identifier still runs after the wait bound."""


class MessageIdStore:
    def __init__(self, engine: AsyncEngine, wait_seconds: float = LOCK_WAIT_SECONDS) -> None:
        self._engine = engine
        self._wait_seconds = wait_seconds

    async def once(
        self,
        owner: str,
        message_id: str,
        turn: Callable[[], Awaitable[Task | Message]],
        stored: Callable[[str], Awaitable[Task | None]],
    ) -> tuple[Task | Message, bool]:
        """The result of the message, and whether it was a repeat that ran no turn."""
        key = {"lock_key": f"{owner}:{message_id}"}
        ids = {"owner": owner, "message_id": message_id}
        async with self._engine.connect() as conn:
            deadline = time.monotonic() + self._wait_seconds
            while not (await conn.execute(TRY_LOCK_SQL, key)).scalar_one():
                await conn.commit()
                if time.monotonic() > deadline:
                    raise MessageInFlightError("a send with this message identifier is still running")
                await asyncio.sleep(LOCK_POLL_SECONDS)
            await conn.commit()
            try:
                found = (await conn.execute(FIND_SQL, ids)).scalar_one_or_none()
                if found:
                    task = await stored(str(found))
                    if task is not None:
                        await conn.commit()
                        return task, True
                await conn.execute(INSERT_SQL, ids)
                await conn.commit()
                result = await turn()
                if isinstance(result, Task) and result.id:
                    await conn.execute(UPDATE_SQL, {**ids, "task_id": result.id})
                    await conn.commit()
                return result, False
            finally:
                await conn.rollback()
                await conn.execute(UNLOCK_SQL, key)
                await conn.commit()


def refuse_unsupported_media(message: Message) -> None:
    for part in message.parts:
        kind = part.WhichOneof("content")
        media_type = str(part.media_type).partition(";")[0].strip().lower()
        if kind not in ("text", "data") or (media_type and media_type not in INPUT_MODES):
            raise ContentTypeNotSupportedError(message="a message part is neither JSON data nor plain text")


class DeduplicatingHandler(DefaultRequestHandler):
    """The SDK's request handler with SendMessage deduplicated by message identifier per owner."""

    def __init__(self, *args: object, message_ids: MessageIdStore, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)  # type: ignore[arg-type]
        self._message_ids = message_ids

    async def on_message_send(self, params: SendMessageRequest, context: ServerCallContext) -> Message | Task:
        refuse_unsupported_media(params.message)
        owner = context.user.user_name
        message_id = params.message.message_id
        if not owner or not message_id:
            first: Message | Task = await super().on_message_send(params, context)
            return first

        async def turn() -> Task | Message:
            sent: Task | Message = await DefaultRequestHandler.on_message_send(self, params, context)
            return sent

        async def stored(task_id: str) -> Task | None:
            found = await self.task_store.get(task_id, context)
            if found is None or isinstance(found, Task):
                return found
            task: Task | None = getattr(found, "task", None)
            return task

        result, _ = await self._message_ids.once(owner, message_id, turn, stored)
        return result
