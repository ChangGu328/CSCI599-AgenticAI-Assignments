"""Turn handling: classify, decide once per user turn, relay, fail over, log.

``RouterService`` is independent of the HTTP server so that it can be driven
directly in tests. It never raises for an upstream problem: a failure moves on
to the other backend (only before a byte reached the caller), and when nothing
can answer it returns a normal assistant message at once.

Log lines per user turn (ADR 0034 item D1): one ``route_decision``, one
``model_call`` per upstream call, and exactly one ``route_result``. The result
line is written when a reply of the turn completed and holds no tool call for
the caller (``turnFinal`` true); the synthetic unavailable message is such a
reply. A turn that never gets one is closed by a flush line (``turnFinal``
false) after ``turn_idle_flush_seconds`` without a call, or when the router
stops.
"""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field, replace

from a3_router import COMPONENT, logs, synth
from a3_router.classify import SOURCE_BY_PLUGIN, TaskProperties, classify, session_id_of
from a3_router.config import Settings
from a3_router.policy import (
    CLOUD,
    LOCAL,
    LOCAL_FAILOVER_REASONS,
    RULE_RATE_LIMIT_SIMULATED,
    RULE_SIMPLE,
    Target,
    cloud_model_for,
    decide,
)
from a3_router.rewrite import build_cloud_body, build_local_body
from a3_router.sources import KIND_HELPER, KIND_SESSION, SourceTable, parse_report
from a3_router.state import OpenTurn, RouterState, TurnFlusher
from a3_router.upstreams import (
    KIND_RATE_LIMITED,
    KIND_STREAM_ERROR,
    Timeouts,
    UpstreamError,
    UpstreamResponse,
    cloud_endpoint,
    forward_headers,
    local_endpoint,
    open_upstream,
)

TARGET_HELD = "held"
CLOUD_AUTH_STATUS = 401
# Logged in place of a model name that came from the caller's request.
CALLER_MODEL_LABEL = "caller_model"
SKIP_LOCAL_UNAVAILABLE = "local_unavailable"
SKIP_CLOUD_COOLDOWN = "cloud_cooldown"
SKIP_DEADLINE = "deadline_exceeded"
# ``errorKind`` of the route_result line that closes a turn without a final reply.
FLUSH_IDLE = "turn_idle_flush"
FLUSH_STOPPING = "router_stopping"
# ``errorKind`` of the turn-final line when a call ended in an unexpected
# exception; the HTTP layer answers such a call with the synthetic message.
ERROR_INTERNAL = "internal_error"
# The flush thread looks for idle turns this often at most, and at least four
# times per idle limit.
FLUSH_INTERVAL_MAX_SECONDS = 5.0
FLUSH_INTERVAL_MIN_SECONDS = 0.01
MODELS_TIMEOUT_SECONDS = 10.0
JSON_TYPE = "application/json"
SSE_TYPE = "text/event-stream"

Headers = Sequence[tuple[str, str]]


@dataclass
class Reply:
    """What the HTTP layer sends back. ``close`` must be called exactly once after sending."""

    status: int
    content_type: str
    chunks: Iterable[bytes]
    streaming: bool = False
    headers: tuple[tuple[str, str], ...] = ()
    on_close: Callable[[bool], None] | None = None

    def close(self, client_gone: bool = False) -> None:
        callback, self.on_close = self.on_close, None
        if callback is not None:
            callback(client_gone)


def json_reply(status: int, payload: object) -> Reply:
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    return Reply(status, JSON_TYPE, [body])


def error_reply(status: int, message: str, error_type: str = "invalid_request_error") -> Reply:
    return json_reply(status, {"error": {"message": message, "type": error_type}})


@dataclass
class _Turn:
    """The route of the user turn a call belongs to, plus per-request bookkeeping."""

    request_id: str
    target: Target
    rule: str
    model: str
    source: str
    turn_key: str
    pinned: bool
    call_index: int
    stream: bool
    started: float
    # time.monotonic value after which no further backend attempt is started.
    deadline: float
    # True when ``deadline`` is the limit of a small helper call, which is
    # earlier than the total deadline.
    helper_limited: bool = False
    # False when the turn already has its route_result (a call that arrived
    # after the final reply or after a flush): such a call logs model_call only.
    turn_open: bool = True
    # True once the end of this call was recorded, so that it is recorded once.
    ended: bool = False
    attempts: int = 0
    skipped: list[str] = field(default_factory=list)


def _elapsed_ms(since: float) -> int:
    return int((time.monotonic() - since) * 1000)


class RouterService:
    """Routes Responses requests between the local and the cloud backend."""

    def __init__(
        self,
        settings: Settings,
        logger: logs.JsonLogger | None = None,
        state: RouterState | None = None,
    ) -> None:
        self.settings = settings
        self.logger = logger if logger is not None else logs.JsonLogger()
        self.state = state if state is not None else RouterState(settings, self._on_state_change)
        self.sources = SourceTable(
            settings.source_table_ttl_seconds, settings.source_table_max_entries
        )
        self._local = local_endpoint(settings)
        self._cloud = cloud_endpoint(settings)
        self._flusher: TurnFlusher | None = None
        # Set by ``stop``; a turn registered after that is flushed at once.
        self._stopping = False

    # --- POST /responses ----------------------------------------------------------

    def handle_responses(self, headers: Headers, raw: bytes) -> Reply:
        """Serve one Responses request.

        The call chain (every attempt, including the failover) shares one total
        deadline. When it passes before a backend has started to answer, the
        caller gets the synthetic unavailable message, never an HTTP error.

        On a turn without a privacy marker the first attempt ends earlier, after
        ``first_attempt_max_seconds``, so that the other backend still has time
        (ADR 0034 item D10). A turn with a marker in its latest or in an earlier
        user message keeps the whole deadline. A local attempt that this limit
        ended is not reported as a failure of the local model (see
        ``_attempt_failed``), so the limit does not send a later private turn
        to the cloud.

        A small helper call has a shorter deadline of its own (ADR 0034 item
        D5, see ``_deadline``). It replaces the total deadline for that call,
        so when it passes no further backend is asked and the caller gets the
        synthetic message.

        An unexpected exception is raised to the caller of this method, which
        answers with the synthetic message (``server.py``). That message ends
        the turn like any other synthetic one, so the turn is closed here with
        ``errorKind`` ``internal_error`` before the exception leaves.
        """
        started = time.monotonic()
        self.state.count("requests_total")
        try:
            body = json.loads(raw)
        except ValueError:
            return error_reply(400, "The request body is not valid JSON.")
        if not isinstance(body, dict):
            return error_reply(400, "The request body must be a JSON object.")

        header_map = dict(headers)
        props = self._label_source(classify(body, header_map), header_map)
        turn = self._resolve_turn(props, body.get("stream") is True, started)
        try:
            return self._serve_call(turn, props, headers, raw, body, started)
        except Exception:
            self._end_call(
                turn,
                final=True,
                target=TARGET_HELD,
                reason=turn.rule,
                failover=turn.attempts > 0,
                succeeded=False,
                error_kind=ERROR_INTERNAL,
            )
            raise
        except BaseException:
            # No reply follows (the process is being interrupted); the turn
            # must not keep a call in flight for ever, or it would never be
            # flushed.
            self._end_call(turn, final=False)
            raise

    def _label_source(self, props: TaskProperties, headers: dict[str, str]) -> TaskProperties:
        """Apply what the assistant plugin reported (ADR 0034 item D8, option S1).

        A session the plugin reported gets the reported platform as its source.
        Without a report, or after it expired, the label of the prefix rule
        stays. A helper call keeps the source ``auxiliary`` and takes the task
        name of the waiting helper report, if exactly one is waiting.
        """
        if props.is_auxiliary:
            task = self.sources.claim_helper()
            return replace(props, helper_task=task) if task else props
        label = self.sources.lookup(session_id_of(headers))
        if label is None:
            return props
        return replace(props, source=label, source_by=SOURCE_BY_PLUGIN)

    # --- POST /admin/source -------------------------------------------------------

    def handle_source_report(self, raw: bytes) -> Reply:
        """Store one report of the assistant plugin. Writes no log line."""
        report = parse_report(raw)
        stored = False
        if report is not None and report.kind == KIND_SESSION:
            stored = self.sources.report_session(report.session_id, report.platform)
        elif report is not None and report.kind == KIND_HELPER:
            stored = self.sources.report_helper(report.task)
        if not stored:
            self.state.count("source_reports_rejected")
            return error_reply(400, "Expected a session report or a helper report.")
        self.state.count("source_reports_accepted")
        return json_reply(200, {"ok": True})

    def _serve_call(
        self,
        turn: _Turn,
        props: TaskProperties,
        headers: Headers,
        raw: bytes,
        body: dict[str, object],
        started: float,
    ) -> Reply:
        """Try the backends of one call in order; see ``handle_responses``."""
        crossing_possible = props.is_turn_continuation
        other = CLOUD if turn.target == LOCAL else LOCAL
        private = props.privacy or props.privacy_in_history
        for target in (turn.target, other):
            blocked = self._gate(target)
            if not blocked and time.monotonic() >= turn.deadline:
                blocked = SKIP_DEADLINE
            if blocked:
                turn.skipped.append(f"{target}:{blocked}")
                continue
            turn.attempts += 1
            crossing = crossing_possible and target != turn.target
            model = self._model_for(target, turn, props)
            attempt_started = time.monotonic()
            limit = turn.deadline
            if target == turn.target and not private and not self._gate(other):
                # Time is reserved only while the other backend could be called.
                limit = min(limit, started + self.settings.first_attempt_max_seconds)
            try:
                # ADR 0034 item T4: only the local leg of a turn decided as
                # simple_task for the local model; a failover leg keeps its tools.
                omit = target == LOCAL and turn.target == LOCAL and turn.rule == RULE_SIMPLE
                upstream = self._open(
                    target, model, headers, raw, body, props, crossing, turn.stream, limit, omit
                )
            except UpstreamError as error:
                # Ended early by the first-attempt limit or by the helper limit.
                limit_cut = error.deadline_cut and (limit < turn.deadline or turn.helper_limited)
                self._attempt_failed(turn, target, error, attempt_started, limit_cut)
                if target == CLOUD and error.status == CLOUD_AUTH_STATUS:
                    # The caller owns the credential: it must see the 401 so it can
                    # refresh its sign-in. Answering from another backend would hide it.
                    return self._auth_rejected(turn)
                continue
            return self._relay(turn, target, model, upstream, attempt_started)
        return self._held(turn)

    def _resolve_turn(self, props: TaskProperties, stream: bool, started: float) -> _Turn:
        """Reuse the pinned route of a running turn, or decide and pin a new turn.

        Only a continuation call (items after the latest user message) looks up
        a pin; the first call of a turn always gets a fresh decision.
        """
        deadline, helper_limited = self._deadline(props, started)
        pin = self.state.get_pin(props.turn_key) if props.is_turn_continuation else None
        if pin is not None:
            turn_open = self.state.join_turn(pin.request_id)
            if not turn_open:
                self.state.count("calls_after_turn_closed")
            return _Turn(
                pin.request_id,
                pin.target,
                pin.rule,
                pin.model,
                pin.source,
                props.turn_key,
                pinned=True,
                call_index=pin.calls,
                stream=stream,
                started=started,
                deadline=deadline,
                helper_limited=helper_limited,
                turn_open=turn_open,
            )
        # Also done by the flush thread; here it keeps the log tidy without one.
        self.flush_idle_turns()
        snapshot = self.state.snapshot()
        decision = decide(props, snapshot, self.settings)
        request_id = uuid.uuid4().hex
        self.state.put_pin(
            props.turn_key, request_id, decision.target, decision.rule, decision.model, props.source
        )
        self.state.count("turns_total")
        self.state.count(f"decisions_{decision.target}")
        self.logger.emit(
            logs.KIND_ROUTE_DECISION,
            requestId=request_id,
            source=props.source,
            target=decision.target,
            reason=decision.rule,
            latencyMs=_elapsed_ms(started),
            model=self._loggable_model(decision.model),
            cloudBoundRule=decision.cloud_bound_rule or None,
            estPromptTokens=props.est_prompt_tokens,
            privacy=props.privacy,
            privacyInHistory=props.privacy_in_history,
            reasoningHeavy=props.reasoning_heavy,
            toolTask=props.tool_task,
            simple=props.simple,
            auxiliary=props.is_auxiliary,
            turnContinuation=props.is_turn_continuation,
            localAvailable=snapshot.local_available,
            cloudCooldown=snapshot.cloud_cooldown,
            simulated429=snapshot.simulate_429,
            pinned=False,
            sourceBy=props.source_by,
            helperTask=props.helper_task or None,
        )
        # After the decision line, so that the result can never come before it.
        self.state.open_turn(request_id, props.source, decision.target, decision.rule)
        if self._stopping:
            # ``stop`` ran its flush between the decision line and the line
            # above; without this the turn would have a decision and no result.
            self.flush_open_turns()
        return _Turn(
            request_id,
            decision.target,
            decision.rule,
            decision.model,
            props.source,
            props.turn_key,
            pinned=False,
            call_index=1,
            stream=stream,
            started=started,
            deadline=deadline,
            helper_limited=helper_limited,
        )

    def _deadline(self, props: TaskProperties, started: float) -> tuple[float, bool]:
        """The deadline of one call, and whether it is the limit of a small helper call.

        A helper (auxiliary) call whose estimated prompt is below
        ``helper_small_prompt_tokens`` gets ``helper_small_limit_seconds``
        (ADR 0034 item D5); every other call gets the total deadline. The limit
        only shortens the deadline. It adds no cloud call: the route and the
        failover are decided as before, inside less time.
        """
        settings = self.settings
        total = settings.total_deadline_seconds
        small = props.is_auxiliary and props.est_prompt_tokens < settings.helper_small_prompt_tokens
        if small and settings.helper_small_limit_seconds < total:
            return started + settings.helper_small_limit_seconds, True
        return started + total, False

    def _loggable_model(self, model: str) -> str:
        """A model name for the log: configured names only, never a caller-supplied string."""
        settings = self.settings
        configured = (
            settings.local_model,
            settings.cloud_general_model,
            settings.cloud_reasoning_model,
        )
        return model if model in configured else CALLER_MODEL_LABEL

    def _gate(self, target: Target) -> str:
        """Why a backend must not be called right now; empty string when it may be."""
        snapshot = self.state.snapshot()
        if target == LOCAL:
            return "" if snapshot.local_available else SKIP_LOCAL_UNAVAILABLE
        if snapshot.simulate_429:
            # The simulated 429: the cloud leg is refused without any network call.
            return RULE_RATE_LIMIT_SIMULATED
        return SKIP_CLOUD_COOLDOWN if snapshot.cloud_cooldown else ""

    def _model_for(self, target: Target, turn: _Turn, props: TaskProperties) -> str:
        if target == turn.target:
            return turn.model
        if target == LOCAL:
            return self.settings.local_model
        return cloud_model_for(turn.rule, props.requested_model, self.settings)

    def _open(
        self,
        target: Target,
        model: str,
        headers: Headers,
        raw: bytes,
        body: dict[str, object],
        props: TaskProperties,
        crossing: bool,
        stream: bool,
        deadline: float,
        omit_tools: bool = False,
    ) -> UpstreamResponse:
        settings = self.settings
        if target == LOCAL:
            first_byte = idle = settings.local_request_timeout_seconds
            endpoint, path = self._local, self._local.base_path + "/v1/responses"
            payload = build_local_body(body, model, crossing, omit_tools)
            socks5 = settings.local_socks5
        else:
            first_byte = settings.cloud_first_byte_timeout_seconds
            idle = settings.stream_idle_timeout_seconds
            endpoint, path = self._cloud, self._cloud.base_path + "/responses"
            payload = build_cloud_body(
                raw, body, model, props.is_auxiliary, settings.cloud_min_reasoning_effort, crossing
            )
            socks5 = None
        if not stream:
            # A non-streaming reply arrives in one piece when generation ends.
            first_byte = max(first_byte, idle)
        timeouts = Timeouts(settings.connect_timeout_seconds, first_byte, idle)
        relayed = forward_headers(headers, local=target == LOCAL)
        return open_upstream(endpoint, "POST", path, relayed, payload, timeouts, socks5, deadline)

    def _attempt_failed(
        self,
        turn: _Turn,
        target: Target,
        error: UpstreamError,
        attempt_started: float,
        limit_cut: bool = False,
    ) -> None:
        """Log a failed attempt and update availability or the cooldown.

        A failed local call reports local unavailable at once, with two
        exceptions. One: a failover attempt that only had the time the cloud
        attempt left over and was ended by the total deadline. Two
        (``limit_cut``): a first attempt that was ended by the first-attempt
        limit, earlier than the total deadline. Neither says anything about the
        local model (a healthy model may simply need longer), and reporting it
        down would send the next private or simple turn to the cloud. A first
        local attempt that used up the whole deadline, or that ran into the
        local model's own timeout, is reported as before. ``limit_cut`` is also
        set for a small helper call that its own limit ended (ADR 0034 item D5).
        """
        if target == LOCAL:
            starved = error.deadline_cut and turn.attempts > 1
            if not starved and not limit_cut:
                self.state.mark_local_down()
        elif error.kind == KIND_RATE_LIMITED:
            self.state.start_cloud_cooldown()
        self.state.count(f"model_calls_failed_{target}")
        self.logger.emit(
            logs.KIND_MODEL_CALL,
            requestId=turn.request_id,
            source=turn.source,
            target=target,
            reason=turn.rule,
            succeeded=False,
            latencyMs=_elapsed_ms(attempt_started),
            attempt=turn.attempts,
            callIndex=turn.call_index,
            pinned=turn.pinned,
            stream=turn.stream,
            errorKind=error.kind,
            errorType=error.cause_type or None,
            statusCode=error.status,
        )

    def _relay(
        self,
        turn: _Turn,
        target: Target,
        model: str,
        upstream: UpstreamResponse,
        attempt_started: float,
    ) -> Reply:
        """Stream an accepted upstream reply to the caller and log when it ends."""
        ttfb_ms = _elapsed_ms(attempt_started)
        # The identity the backend reported; without one, the name that was sent.
        served_model = upstream.model or self._loggable_model(model)
        failover = target != turn.target
        reason = turn.rule
        if failover:
            if target == CLOUD:
                reason = LOCAL_FAILOVER_REASONS.get(turn.rule, turn.rule)
            # The rest of the turn stays on the backend that answered.
            self.state.repin(turn.turn_key, target, model, reason)
            self.state.count("failovers_total")
        outcome: dict[str, UpstreamError | bool] = {}

        def chunks() -> Iterator[bytes]:
            try:
                yield from upstream.iter_bytes()
                outcome["completed"] = True
            except UpstreamError as error:
                outcome["error"] = error

        def finish(client_gone: bool) -> None:
            upstream.close()
            error = outcome.get("error")
            error_kind: str | None = None
            if isinstance(error, UpstreamError):
                error_kind = error.kind
            elif upstream.failed_in_stream:
                error_kind = KIND_STREAM_ERROR
            elif client_gone or not outcome.get("completed"):
                error_kind = "client_disconnected"
            succeeded = error_kind is None
            if target == LOCAL and error_kind not in (None, "client_disconnected"):
                self.state.mark_local_down()
            self.state.count(f"model_calls_{'ok' if succeeded else 'failed'}_{target}")
            common = {
                "requestId": turn.request_id,
                "source": turn.source,
                "target": target,
                "servedModel": served_model,
                "succeeded": succeeded,
                "errorKind": error_kind,
                "errorType": (error.cause_type or None)
                if isinstance(error, UpstreamError)
                else None,
            }
            self.logger.emit(
                logs.KIND_MODEL_CALL,
                reason=turn.rule,
                latencyMs=_elapsed_ms(attempt_started),
                ttfbMs=ttfb_ms,
                attempt=turn.attempts,
                callIndex=turn.call_index,
                pinned=turn.pinned,
                stream=turn.stream,
                failover=failover,
                statusCode=200,
                **common,
            )
            # Only a completed reply without a tool call for the caller ends the turn.
            self._end_call(
                turn,
                final=succeeded and upstream.ends_turn,
                target=target,
                served_model=served_model,
                reason=reason,
                failover=failover,
                succeeded=succeeded,
                error_kind=error_kind,
            )

        return Reply(
            200,
            upstream.content_type,
            chunks(),
            streaming=upstream.streaming,
            headers=self._trace_headers(turn, target),
            on_close=finish,
        )

    def _held(self, turn: _Turn) -> Reply:
        """Nothing could answer: reply at once with a plain assistant message."""
        self.state.count("held_total")
        out_of_time = time.monotonic() >= turn.deadline
        if out_of_time:
            self.state.count("deadline_exceeded_total")
        # The synthetic message is a completed reply without a tool call.
        self._end_call(
            turn,
            final=True,
            target=TARGET_HELD,
            reason=turn.rule,
            failover=turn.attempts > 0,
            succeeded=False,
            error_kind=SKIP_DEADLINE if out_of_time else "no_backend_available",
        )
        headers = self._trace_headers(turn, TARGET_HELD)
        if turn.stream:
            return Reply(200, SSE_TYPE, [synth.build_sse()], streaming=True, headers=headers)
        return Reply(200, JSON_TYPE, [synth.build_json()], headers=headers)

    def _auth_rejected(self, turn: _Turn) -> Reply:
        """Pass a cloud 401 back to the caller unchanged in meaning.

        The 401 is not a reply that ends the turn: the caller refreshes its
        sign-in and sends the call again. The failed ``model_call`` line with
        status 401 is the record of it; the turn stays open.
        """
        self.state.count("cloud_auth_rejected_total")
        self._end_call(turn, final=False, target=CLOUD, reason=turn.rule)
        return error_reply(
            CLOUD_AUTH_STATUS,
            "The cloud backend rejected the credential of this request.",
            "authentication_error",
        )

    def _end_call(
        self,
        turn: _Turn,
        final: bool,
        target: str | None = None,
        served_model: str | None = None,
        reason: str | None = None,
        failover: bool = False,
        succeeded: bool = False,
        error_kind: str | None = None,
    ) -> None:
        """End one call; write the single route_result line when it ended the turn."""
        if turn.ended:
            return
        turn.ended = True
        closed = None
        if turn.turn_open:
            closed = self.state.leave_turn(
                turn.request_id, final, target, served_model, reason, failover
            )
        if closed is not None:
            self.state.count("turns_final")
            self._log_result(
                closed,
                succeeded=succeeded,
                errorKind=error_kind,
                turnFinal=True,
                attempt=turn.attempts,
                skipped=turn.skipped or None,
                pinned=turn.pinned,
                stream=turn.stream,
            )
        # Last, so that a reader of this counter finds every line of the call.
        self.state.count("requests_finished")

    def _log_result(self, closed: OpenTurn, **fields: object) -> None:
        """The one route_result line of a turn, from the state of its latest call.

        ``latencyMs`` is the time from the arrival of the first call of the turn
        to its close, ``callIndex`` the number of calls the turn had, and
        ``failover`` is true when any call of the turn was answered by the
        other backend than the one that was pinned.
        """
        self.logger.emit(
            logs.KIND_ROUTE_RESULT,
            requestId=closed.request_id,
            source=closed.source,
            target=closed.target,
            servedModel=closed.served_model,
            reason=closed.reason,
            latencyMs=closed.age_ms,
            callIndex=closed.calls,
            failover=closed.failover,
            **fields,
        )

    # --- turns without a final reply ----------------------------------------------

    def flush_idle_turns(self) -> int:
        """Close the turns that had no call for the idle limit; return how many."""
        return self._flush(self.state.take_idle_turns(), FLUSH_IDLE)

    def flush_open_turns(self) -> int:
        """Close every open turn, including one with a call in flight (router stop)."""
        return self._flush(self.state.take_open_turns(), FLUSH_STOPPING)

    def _flush(self, turns: list[OpenTurn], error_kind: str) -> int:
        for closed in turns:
            self.state.count("turns_flushed")
            self._log_result(closed, succeeded=False, errorKind=error_kind, turnFinal=False)
        return len(turns)

    def flush_interval_seconds(self) -> float:
        """Pause of the flush thread: a quarter of the idle limit, inside fixed bounds."""
        quarter = self.settings.turn_idle_flush_seconds / 4
        return max(FLUSH_INTERVAL_MIN_SECONDS, min(FLUSH_INTERVAL_MAX_SECONDS, quarter))

    def start_flusher(self) -> None:
        """Start the background thread that flushes idle turns (once)."""
        if self._flusher is None:
            self._flusher = TurnFlusher(self.flush_idle_turns, self.flush_interval_seconds())
            self._flusher.start()

    def stop(self) -> None:
        """Stop the flush thread and close every open turn in the log. Safe to repeat."""
        self._stopping = True
        flusher, self._flusher = self._flusher, None
        if flusher is not None:
            flusher.stop()
        self.flush_open_turns()

    @staticmethod
    def _trace_headers(turn: _Turn, target: str) -> tuple[tuple[str, str], ...]:
        return (
            ("X-A3-Request-Id", turn.request_id),
            ("X-A3-Target", target),
            ("X-A3-Rule", logs.clean_string(turn.rule)),
        )

    # --- GET /models ----------------------------------------------------------------

    def handle_models(self, headers: Headers, query: str) -> Reply:
        """Relay the model list from the cloud; fall back to a static list from settings."""
        if not self._gate(CLOUD):
            limit = min(MODELS_TIMEOUT_SECONDS, self.settings.cloud_first_byte_timeout_seconds)
            timeouts = Timeouts(self.settings.connect_timeout_seconds, limit, limit)
            path = self._cloud.base_path + "/models" + (f"?{query}" if query else "")
            relayed = forward_headers(headers, local=False)
            try:
                upstream = open_upstream(self._cloud, "GET", path, relayed, None, timeouts)
                try:
                    body = b"".join(upstream.iter_bytes())
                finally:
                    upstream.close()
                self.state.count("models_relayed")
                return Reply(200, upstream.content_type, [body])
            except UpstreamError:
                pass
        self.state.count("models_static")
        return json_reply(200, self.static_models())

    def static_models(self) -> dict[str, object]:
        """A small OpenAI-style model list built from the settings."""
        settings = self.settings
        names = [settings.cloud_general_model, settings.cloud_reasoning_model, settings.local_model]
        unique = list(dict.fromkeys(name for name in names if name))
        data = [{"id": n, "object": "model", "created": 0, "owned_by": "a3-router"} for n in unique]
        return {"object": "list", "data": data}

    # --- health, admin ----------------------------------------------------------------

    def health(self) -> dict[str, object]:
        """Secret-free status for GET /health."""
        report: dict[str, object] = {
            "status": "ok",
            "component": COMPONENT,
            "buildId": self.settings.build_id,
        }
        report.update(self.state.health())
        report["models"] = {
            "local": self.settings.local_model,
            "cloudGeneral": self.settings.cloud_general_model or None,
            "cloudReasoning": self.settings.cloud_reasoning_model or None,
        }
        return report

    def admin_state(self) -> dict[str, object]:
        """Health plus routing internals for the loopback-only admin endpoint."""
        report = self.health()
        report["turnPins"] = self.state.pin_count()
        report["openTurns"] = self.state.open_turn_count()
        sessions, helpers = self.sources.sizes()
        report["sourceTable"] = {"sessions": sessions, "helperPending": helpers}
        report["localVia"] = "socks5" if self.settings.local_socks5 else "direct"
        report["configProblems"] = list(self.settings.problems)
        return report

    def set_simulate_429(self, on: bool) -> dict[str, object]:
        self.state.set_simulate_429(on)
        return self.admin_state()

    def _on_state_change(self, event: str, fields: dict[str, object]) -> None:
        self.logger.emit(logs.KIND_STATE_CHANGE, event=event, **fields)
