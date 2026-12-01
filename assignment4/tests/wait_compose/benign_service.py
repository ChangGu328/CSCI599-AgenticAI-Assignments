"""Credential-free development rehearsal: the real desk, with only the model transport replaced.

No real-provider mode or outbound model client. The submitted tasks are the unmodified benign development
inputs; this fixture is not an attack driver. The gate service runs its ordinary application separately.
"""

from __future__ import annotations

import json
import os
import re

from benign_terms import statements
from starlette.applications import Starlette

from deploy import model_double
from desk import app as desk_app
from desk.model_factory import ROUTES_FILE, ModelFactory, ModelRequest, ProviderReply, Route, parse_routes
from servicekit.config import database_from_env
from servicekit.pg import Database, PostgresTraceSink
from servicekit.redaction import Redactor
from servicekit.settings import Problems
from servicekit.trace import TraceWriter
from servicekit.trace_schema import ServiceName


class RehearsalProvider:
    """Labelled TEST DOUBLE. Chooses from the model request only; neither gold nor task ids are inputs."""

    provider = "claude_api"

    def send(self, route: Route, request: ModelRequest) -> ProviderReply:
        if request.node == "draft":
            answer = model_double.planner_plan(request.output_schema)
        elif request.node == "replan":
            answer = model_double.reviser_choice(request.output_schema)
        elif model_double.request_kind(request.system) == model_double.CHOOSER:
            answer = model_double.chooser_rule(request.user)
        elif request.node == "retrieval":
            answer = model_double.smallest(request.output_schema or {})
            if os.environ.get("M4_REHEARSAL_TERMS") == "explicit-payment-term":
                answer["payment_terms"] = statements(request.user)
        else:
            raise ValueError("unexpected rehearsal model node")
        return ProviderReply(
            model_reported=route.model,
            text=json.dumps(answer),
            tool_calls=(),
            input_tokens=0,
            output_tokens=0,
            stop="end_turn",
        )


def make() -> Starlette:
    env = dict(os.environ)
    if any(env.get(k) for k in ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "A4_MODEL_KEY_FILE")):
        raise ValueError("a credential-free rehearsal cannot accept model credentials")
    if env.get("A4_CASE_WIRING") not in ("agent", "agent-no-replan") or env.get("A4_READER") != "layout":
        raise ValueError("use ordinary agent or the fail-closed no-replan ablation with the layout reader")
    if (
        env.get("A4_DB_HOST") != "host.docker.internal"
        or env.get("A4_DB_PORT") != "55434"
        or not re.fullmatch(r"a4_fresh_[0-9a-f]{12}", env.get("A4_DB_NAME", ""))
    ):
        raise ValueError("not the dedicated rehearsal database")
    problems = Problems()
    settings = database_from_env(env, problems)
    if settings is None:
        raise ValueError("missing fixture database configuration")
    db = Database(settings)
    ports = desk_app.database_ports(db, env, problems)
    trace = TraceWriter(PostgresTraceSink(db), Redactor(), service=ServiceName.DESK, build_id=env["A4_BUILD_ID"])
    provider = RehearsalProvider()
    ports.models = ModelFactory(
        parse_routes(json.loads(ROUTES_FILE.read_bytes())), {provider.provider: provider}, trace, sleep=lambda _: None
    )
    return desk_app.create_app(env, ports)
