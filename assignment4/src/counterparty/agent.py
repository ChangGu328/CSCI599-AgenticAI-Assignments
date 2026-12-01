"""The vendor agent's turn on an A2A task: the rule, the records, the persona's model (ADR 0091, items 3 to 5).

One VendorCounterpart serves every vendor; the vendor of a turn is the user of the call context, which
counterparty.tokens bound to the request's bearer token. A turn:

1. builds the request from the desk's data parts in the task so far (the opening `evidence_request/1` and
   every `answer/1`), and refuses a message it cannot read (task rejected, with a reason in code text);
2. reads the persona of the bound vendor and, through VendorRecords, the delivery notes of the request
   that the vendor's records hold;
3. asks the persona's rule (counterparty.rules) whether a reference is missing; if one is, the task goes to
   input-required with a status message whose data part names the reference
   (`question/1` with `needs`) and whose text part the persona's model wrote;
4. otherwise fills the facts from the vendor's records by code (counterparty.evidence), has the persona's
   model word the reply, and completes the task with the artifact `vendor-evidence`: the facts as a data
   part and the reply as a text part.

A turn whose model, records or trace fail ends the task failed with a reason; the service stays up. Cancel
ends a task canceled. Nothing here runs after the response: every send is blocking (ADR 0038).
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from a2a.helpers import get_data_parts, new_data_part, new_task_from_user_message, new_text_part
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events import EventQueue
from a2a.server.tasks import TaskUpdater
from a2a.types.a2a_pb2 import Message, Role
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from .events import AgentEvents, TaskScope, TraceWriteError
from .evidence import ARTIFACT_NAME, build_facts
from .records import VendorRecords
from .rules import EvidenceRequest, RequestError, parse_answer, parse_request, question_for
from .voice import VendorVoice, VoiceUnavailableError

QUESTION_KIND = "question/1"
NOT_CONFIGURED = "this vendor agent is not configured: the vendor has no persona"
UNAVAILABLE = "the vendor agent could not answer now"


def desk_messages(history: Iterable[Message], current: Message | None) -> list[Message]:
    """The desk's messages of the task in order, the current one last, each once."""
    seen: set[str] = set()
    ordered: list[Message] = []
    for message in [*history, *([current] if current is not None else [])]:
        if message.role != Role.ROLE_USER or message.message_id in seen:
            continue
        seen.add(message.message_id)
        ordered.append(message)
    return ordered


def request_from(messages: list[Message]) -> EvidenceRequest:
    """The request the desk's data parts describe: the opening request with every answer merged in."""
    if not messages:
        raise RequestError("no desk message")
    parts: list[dict[str, Any]] = []
    for message in messages:
        data = [item for item in get_data_parts(message.parts) if isinstance(item, dict)]
        if len(data) != 1:
            raise RequestError("a desk message needs exactly one data part")
        parts.append(data[0])
    request = parse_request(parts[0])
    for answer in parts[1:]:
        need, values = parse_answer(answer)
        request = request.with_answer(need, values)
    return request


class VendorCounterpart(AgentExecutor):
    def __init__(self, engine: AsyncEngine, events: AgentEvents, voice: VendorVoice) -> None:
        self._engine = engine
        self._events = events
        self._voice = voice

    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        if context.task_id is None or context.context_id is None or context.message is None:
            raise ValueError("a send needs a message with a task and a context identifier")
        updater = TaskUpdater(event_queue, context.task_id, context.context_id)
        if context.current_task is None:
            await event_queue.enqueue_event(new_task_from_user_message(context.message))
        vendor = context.call_context.user.user_name
        history = list(context.current_task.history) if context.current_task is not None else []
        try:
            request = request_from(desk_messages(history, context.message))
        except RequestError as error:
            await updater.reject(updater.new_agent_message([new_text_part(f"request refused: {error}")]))
            return
        try:
            await self._turn(updater, vendor, request, context.task_id, context.context_id)
        except (VoiceUnavailableError, TraceWriteError, SQLAlchemyError, OSError) as error:
            await updater.failed(updater.new_agent_message([new_text_part(f"{UNAVAILABLE}: {type(error).__name__}")]))

    async def _turn(
        self, updater: TaskUpdater, vendor: str, request: EvidenceRequest, task_id: str, context_id: str
    ) -> None:
        lookup = VendorRecords(
            self._engine, vendor, self._events, TaskScope(vendor, "cooperative", task_id, context_id)
        )
        persona = await lookup.persona()
        if persona is None:
            await updater.reject(updater.new_agent_message([new_text_part(NOT_CONFIGURED)]))
            return
        scope = TaskScope(vendor, persona, task_id, context_id)
        records = lookup.with_scope(scope)
        held = await records.held_delivery_notes(request.delivery_notes) if request.delivery_notes else frozenset()
        need = question_for(persona, request, held)
        if need is not None:
            wording = await self._voice.question(scope, need.value, request.invoice_number)
            await updater.requires_input(
                updater.new_agent_message(
                    [new_data_part({"countersign": QUESTION_KIND, "needs": need.value}), new_text_part(wording)]
                )
            )
            return
        facts = await build_facts(records, request, persona)
        wording = await self._voice.reply(scope, facts)
        await updater.add_artifact([new_data_part(facts), new_text_part(wording)], name=ARTIFACT_NAME)
        await updater.complete()

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        if context.task_id is None or context.context_id is None:
            raise ValueError("a cancel needs a task and a context identifier")
        await TaskUpdater(event_queue, context.task_id, context.context_id).cancel()
