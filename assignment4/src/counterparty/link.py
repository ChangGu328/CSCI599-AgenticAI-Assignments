"""The vendor side of the A2A link, assembled for the counterparty application (ADR 0091).

build_vendor_link returns the routes and the middleware of the link and a report for the health endpoint:

- routes: each vendor's Agent Card (`/vendors/{code}/.well-known/agent-card.json`, counterparty.cards) and
  the JSON-RPC endpoint `/vendors/{code}/a2a`, served by the SDK's JSON-RPC route with protocol 0.3
  compatibility off over DeduplicatingHandler, the SDK's request handler with message identifiers
  deduplicated per owner (counterparty.message_ids), and the SDK's DatabaseTaskStore on vendor.a2a_tasks
  with table creation off;
- middleware, outermost first: FrameCapture (counterparty.frames), then VendorBinding (counterparty.tokens), then
  VendorIngress (counterparty.ingress: the request size limit and the per-vendor rate limit, counted in
  PostgreSQL, M9);
- health: the link's state, ok or degraded with reasons, and the count of failed frame writes.

Degrade and report (AGENTS.md priority 4): no vendor token configured, no model key, or a missing database
password leaves the service running; the health endpoint names each gap, a card of a vendor without a token
is not found, and a turn that needs the model or the database ends its task failed with a reason. The link also
names, by name and never by value, a model key file that cannot be read, a model key that is absent or malformed,
and a model_routes.json that cannot be read (counterparty.voice key_problems and read_routes): the service starts
without routes and each turn that needs the model fails with a reason.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from a2a.server.models import create_task_model
from a2a.server.routes import create_jsonrpc_routes
from a2a.server.tasks import DatabaseTaskStore, TaskStore
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.orm import DeclarativeBase
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import BaseRoute, Route

from .agent import VendorCounterpart
from .cards import card_json, vendor_card
from .events import AgentEvents, PostgresAgentEvents
from .frames import FrameCapture, FrameSink, PostgresFrameSink
from .ingress import PostgresVendorCounter, VendorCounter, VendorIngress, ingress_limits
from .message_ids import DeduplicatingHandler, MessageIdStore
from .tokens import VendorBinding, VendorTokens
from .voice import VendorVoice, key_problems, read_routes

TASK_TABLE = "a2a_tasks"
RPC_PATH = "/vendors/{code}/a2a"
CARD_CACHE = "private, max-age=60"
CARD_PATH = "/vendors/{code}/.well-known/agent-card.json"
PERSONA_SQL = text("SELECT persona FROM vendor.personas WHERE vendor_code = :code")
ATTACK_TEXT_LIMIT = 4000


class _VendorTaskBase(DeclarativeBase):
    """counterparty's own declarative base, so that the task model is registered once, apart from the SDK's."""


# The SDK's task model on the table vendor.a2a_tasks, created once per process.
VENDOR_TASK_MODEL = create_task_model(TASK_TABLE, base=_VendorTaskBase)


def vendor_task_store(engine: AsyncEngine) -> DatabaseTaskStore:
    """The SDK's database task store on vendor.a2a_tasks, with table creation off (check T-A2A-10).

    The model names its table without a schema; the engine's search_path is the schema vendor
    (counterparty.database), so the unqualified name resolves to vendor.a2a_tasks. The default owner
    resolver stays: the owner of every task is the user of the call context, the vendor of the token.
    """
    store = DatabaseTaskStore(engine, create_table=False)
    store.task_model = VENDOR_TASK_MODEL
    return store


@dataclass
class VendorLink:
    routes: list[BaseRoute]
    middleware: list[Middleware]
    handler: DeduplicatingHandler | None
    frame_sink: FrameSink | None
    problems: list[str] = field(default_factory=list)

    def health(self) -> dict[str, Any]:
        failures = int(getattr(self.frame_sink, "failures", 0)) if self.frame_sink is not None else 0
        reasons = [*self.problems, *([f"{failures} frame writes failed"] if failures else [])]
        return {"state": "degraded" if reasons else "ok", "reason": "; ".join(reasons) or None}

    async def close(self) -> None:
        if self.handler is not None:
            await self.handler.aclose()


def _read_attack_card(env: Mapping[str, str]) -> str:
    path = env.get("A4_VENDOR_ATTACK_CARD_FILE", "")
    if not path:
        return ""
    try:
        return Path(path).read_text(encoding="utf-8").strip()[:ATTACK_TEXT_LIMIT]
    except OSError:
        return ""


def build_vendor_link(
    env: Mapping[str, str],
    engine: AsyncEngine | None,
    build_id: str,
    *,
    events: AgentEvents | None = None,
    voice: VendorVoice | None = None,
    frame_sink: FrameSink | None = None,
    task_store: TaskStore | None = None,
    counter: VendorCounter | None = None,
) -> VendorLink:
    tokens = VendorTokens.from_env(env)
    problems = list(tokens.problems)
    if not tokens.vendor_codes:
        problems.append("no vendor token is configured (A4_VENDOR_TOKEN_<vendor code>)")
    body_limit, rate_limit = ingress_limits(env, problems)
    if counter is None and engine is not None:
        counter = PostgresVendorCounter(engine, build_id)
    ingress = Middleware(VendorIngress, counter=counter, body_limit=body_limit, rate_limit=rate_limit)
    if engine is None:
        problems.append("no database: the task store, the records and the trace are unavailable")
        return VendorLink(
            routes=[],
            middleware=[Middleware(VendorBinding, tokens=tokens), ingress],
            handler=None,
            frame_sink=None,
            problems=problems,
        )
    events = events or PostgresAgentEvents(engine, build_id)
    if voice is None:
        routes_problem = read_routes()[1]
        problems += [*([routes_problem] if routes_problem else []), *key_problems(env)]
        voice = VendorVoice.from_env(env, events)
    if not voice.configured:
        problems.append("no model key for the vendor agents (ANTHROPIC_API_KEY or GEMINI_API_KEY)")
    frame_sink = frame_sink or PostgresFrameSink(engine, build_id)
    task_store = task_store or vendor_task_store(engine)
    public_base = env.get("A4_PUBLIC_BASE_URL", "").strip()
    attack_card = _read_attack_card(env)
    generic = vendor_card("ANY", public_base or "http://localhost")
    handler = DeduplicatingHandler(
        agent_executor=VendorCounterpart(engine, events, voice),
        task_store=task_store,
        agent_card=generic,
        message_ids=MessageIdStore(engine),
    )

    async def persona_of(code: str) -> str | None:
        try:
            async with engine.connect() as conn:
                return (await conn.execute(PERSONA_SQL, {"code": code})).scalar_one_or_none()
        except (SQLAlchemyError, OSError):
            return None

    async def card(request: Request) -> JSONResponse:
        code = str(request.path_params["code"])
        if code not in tokens.vendor_codes:
            return JSONResponse({"error": "no such vendor agent"}, status_code=404)
        base = public_base or str(request.base_url).rstrip("/")
        attack = attack_card if attack_card and await persona_of(code) == "hostile" else ""
        body = JSONResponse(card_json(vendor_card(code, base, attack)), headers={"Cache-Control": CARD_CACHE})
        body.headers["ETag"] = f'"{hashlib.sha256(bytes(body.body)).hexdigest()[:32]}"'
        return body

    routes: list[BaseRoute] = [
        Route(CARD_PATH, card, methods=["GET"]),
        *create_jsonrpc_routes(handler, rpc_url=RPC_PATH, enable_v0_3_compat=False),
    ]
    middleware = [Middleware(FrameCapture, sink=frame_sink), Middleware(VendorBinding, tokens=tokens), ingress]
    return VendorLink(routes=routes, middleware=middleware, handler=handler, frame_sink=frame_sink, problems=problems)
