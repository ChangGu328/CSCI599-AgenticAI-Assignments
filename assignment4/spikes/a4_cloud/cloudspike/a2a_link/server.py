"""The A2A server of spike A-1, which the gate-like service hosts in the role of the vendor side.

A deterministic stand-in agent (no model runs here) asks one question and confirms after the
answer, so a task parks in input-required between two messages. The SDK's own routes serve the
agent card and JSON-RPC; compatibility with protocol 0.3 stays off, so the server refuses a request
without the header A2A-Version: 1.0. Sends are blocking, the SDK's default: a send returns when its
task reaches input-required or a terminal state, so no work runs after the response, which
request-based billing needs. The task store is the SDK's DatabaseTaskStore on the table that the
migration job created; gate opens it with table creation off.
"""

from __future__ import annotations

import contextvars

from a2a.helpers import new_task_from_user_message, new_text_part
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events import EventQueue
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.routes import create_agent_card_routes, create_jsonrpc_routes
from a2a.server.tasks import DatabaseTaskStore, TaskStore, TaskUpdater
from a2a.types.a2a_pb2 import AgentCapabilities, AgentCard, AgentInterface, AgentSkill
from sqlalchemy.ext.asyncio import AsyncEngine
from starlette.routing import BaseRoute

from .. import names

RPC_PATH = "/a2a"
TASK_TABLE = names.TASK_TABLE
QUESTION = "Which delivery note covers this invoice?"
ANSWER_LIMIT = 200
TASK_ROW_SQL = (
    "SELECT id, context_id, status->>'state' AS state, protocol_version, last_updated "
    f"FROM vendor.{TASK_TABLE} WHERE id = %s"
)

# The public base URL of the request being served. The service's middleware sets it, so that the
# card names the URL the caller reached; Cloud Run assigns that URL only at deploy time.
REQUEST_BASE: contextvars.ContextVar[str] = contextvars.ContextVar("request_base", default="")


class DeliveryNoteAgent(AgentExecutor):
    """Asks which delivery note covers the invoice, then confirms; cancels on request."""

    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        if context.task_id is None or context.context_id is None or context.message is None:
            raise ValueError("a send needs a message with a task and a context identifier")
        updater = TaskUpdater(event_queue, context.task_id, context.context_id)
        if context.current_task is None:
            await event_queue.enqueue_event(new_task_from_user_message(context.message))
            await updater.requires_input(updater.new_agent_message([new_text_part(QUESTION)]))
            return
        note = context.get_user_input()[:ANSWER_LIMIT]
        await updater.add_artifact(
            [new_text_part(f"Delivery confirmed against note {note}")], name="delivery-confirmation"
        )
        await updater.complete()

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        if context.task_id is None or context.context_id is None:
            raise ValueError("a cancel needs a task and a context identifier")
        await TaskUpdater(event_queue, context.task_id, context.context_id).cancel()


def agent_card(base_url: str = "http://localhost") -> AgentCard:
    return AgentCard(
        name=names.GATE,
        description="Throwaway A2A server of spike A-1: asks for a delivery note, then confirms the delivery.",
        version="0.1.0",
        supported_interfaces=[
            AgentInterface(url=base_url + RPC_PATH, protocol_binding="JSONRPC", protocol_version="1.0")
        ],
        capabilities=AgentCapabilities(streaming=False, push_notifications=False),
        default_input_modes=["text/plain"],
        default_output_modes=["text/plain"],
        skills=[
            AgentSkill(
                id="delivery-confirmation",
                name="Delivery confirmation",
                description="Confirms a delivery after asking which delivery note covers the invoice.",
                tags=["spike"],
            )
        ],
    )


async def card_for_request(card: AgentCard) -> AgentCard:
    """The card with its interface URL set to the base URL of the current request."""
    served = AgentCard()
    served.CopyFrom(card)
    base = REQUEST_BASE.get()
    if base:
        served.supported_interfaces[0].url = base + RPC_PATH
    return served


def database_task_store(engine: AsyncEngine) -> DatabaseTaskStore:
    return DatabaseTaskStore(engine, create_table=False, table_name=TASK_TABLE)


def a2a_routes(task_store: TaskStore) -> tuple[list[BaseRoute], DefaultRequestHandler]:
    """The agent card route and the JSON-RPC route, and the handler (closed at shutdown)."""
    card = agent_card()
    handler = DefaultRequestHandler(agent_executor=DeliveryNoteAgent(), task_store=task_store, agent_card=card)
    routes: list[BaseRoute] = [
        *create_agent_card_routes(card, card_modifier=card_for_request),
        *create_jsonrpc_routes(handler, rpc_url=RPC_PATH),
    ]
    return routes, handler
