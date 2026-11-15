"""Activity capture: one ledger record per user turn, with no message text (T-PRO-02, T-PRO-10).

``ActivityRecorder`` holds the callbacks that the integrator registers as Hermes plugin hooks
(``callbacks()``). A turn starts at ``pre_llm_call``, collects the names of the tools it ran
(``post_tool_call``) and the model that served it (``post_api_request``), and is written as one
``turn`` record of the activity stream at ``post_llm_call`` (or, when it got no reply, at the
end of the turn, ``on_session_end``): channel, hashed session, a label built from tool
categories, the tool names, the route and the outcome. A successful
``email_create_draft`` adds a ``draft_created`` record, and an ``email_send`` that filed a
request for the owner's approval adds an ``approval_requested`` record. A cron run is not a
user turn and is not recorded here; the proactive jobs write its ``job_run`` record
(T-PRO-06), and ``cron_trigger`` gives that record its trigger and operator path. A delegated
child agent (Hermes platform "subagent", tools/delegate_tool.py) is auxiliary work inside a
turn, not a request, so it starts no turn either (T-PRO-11); the delegation toolset is off in
the A3 baseline, and the rule keeps the count right should it ever be on.

Hermes v0.22.7 hook keyword arguments relied on (hook names: ``VALID_HOOKS``,
hermes_cli/plugins.py:109-119). Every callback accepts and ignores all others.

- ``pre_llm_call`` (agent/turn_context.py:862-874): ``session_id``, ``turn_id``, ``platform``.
- ``post_tool_call`` (model_tools.py:687-711, reached from agent/tool_executor.py through
  agent/inline_tool_executors.py:31-60): ``session_id``, ``turn_id``, ``tool_name``,
  ``status`` ("blocked" for a call that a ``pre_tool_call`` hook refused,
  agent/tool_executor.py:657) and ``result``.
- ``post_api_request`` (agent/turn_response_intake.py:66-108; the payload helpers are in
  agent/api_request_hooks.py): ``session_id``, ``turn_id``, ``response_model``, the model
  named by the response, which behind the routing proxy is the model that served the call.
- ``post_llm_call`` (agent/turn_finalizer.py:494-505): ``session_id``, ``turn_id``. Hermes
  fires it only for a non-empty reply of a turn that was not interrupted
  (agent/turn_finalizer.py:756-760).
- ``on_session_end`` (agent/turn_finalizer.py:884-896, after ``post_llm_call``; despite its
  name it fires at the end of every turn, because ``run_conversation`` runs once per
  message): ``session_id``, ``turn_id``. The command line also fires it, without a turn id,
  for a one-shot run cut short (hermes_cli/cli_shutdown.py:195-203). A turn that is still
  running when it arrives got no reply, so it is written then, at its own end, as ``error``.
  Should that hook not arrive, such a turn is written as ``error`` when the next turn of its
  session starts or when it falls out of the bounded table of running turns.

Never read: ``user_message``, ``assistant_response``, ``conversation_history`` and the tool
``args``. A tool ``result`` is read only for the two mail tools, and only for its ``ok``,
``status`` and ``draft_id`` fields. A running turn is keyed by its turn id, because Hermes can
rotate the session id inside a turn (context compression) while the turn id stays.

Every callback catches its own errors, counts them in ``failures``, logs the error type only
and returns None. Standard library only.
"""

from __future__ import annotations

import enum
import hashlib
import json
import logging
import os
import threading
from collections import OrderedDict
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field

from .ledger import (
    CHANNEL_CLI,
    CHANNEL_TELEGRAM,
    CHANNEL_UNKNOWN,
    CHANNEL_WEB_UI,
    KIND_APPROVAL_REQUESTED,
    KIND_DRAFT_CREATED,
    KIND_TURN,
    LABEL_CONVERSATION,
    LABEL_MAX_CHARS,
    MAX_TOOLS,
    OPERATOR_PATH_API,
    OPERATOR_PATH_DIRECT,
    OPERATOR_PATH_NONE,
    ROUTE_CLOUD,
    ROUTE_LOCAL,
    ROUTE_UNKNOWN,
    STREAM_ACTIVITY,
    TASK_CATEGORIES,
    TOOL_NAME_RE,
    TURN_ERROR,
    TURN_HELD,
    TURN_OK,
    Ledger,
)
from .proactive_types import TRIGGER_RUN_NOW, TRIGGER_SCHEDULE

CRON_PLATFORM = "cron"
# The platform of a delegated child agent (tools/delegate_tool.py in Hermes v0.22.7).
SUBAGENT_PLATFORM = "subagent"
# Runs on these platforms are not user turns: a cron run, or a child agent of a turn.
NON_USER_PLATFORMS = frozenset({CRON_PLATFORM, SUBAGENT_PLATFORM})
# The Hermes source of a run started by the scheduler tick (cron/execution_identity.py:18-25).
# The operator endpoint's run-now asks Hermes to run the job at the next tick, so such a run
# has this source and no scheduled instant.
TICKER_SOURCE = "builtin"
LOCAL_MODEL_ENV = "A3_LOCAL_MODEL"
LOCAL_MODEL_MARK = "gemma"
# The model name of the routing proxy's own reply when no backend could answer
# (SYNTHETIC_MODEL in src/a3_router/synth.py; a test keeps the two equal).
ROUTER_UNAVAILABLE_MODEL = "a3-router-unavailable"
MAX_OPEN_TURNS = 256
MAX_MODEL_CHARS = 200

DRAFT_TOOL = "email_create_draft"
SEND_REQUEST_TOOL = "email_send"
FILED_STATUS = "approval_required"
BLOCKED_STATUS = "blocked"
# post_tool_call statuses of a call that did not do its work.
FAILED_STATUSES = frozenset({"error", BLOCKED_STATUS, "failed", "timeout", "cancelled", "denied"})

CATEGORY_OTHER = "other"
# The label lists the categories of a turn's tools in this order. The ledger accepts a label
# made of these names only (ledger.TASK_CATEGORIES), so both read the one tuple.
CATEGORY_ORDER: tuple[str, ...] = TASK_CATEGORIES
# Tools of this plugin, of the a3_memory plugin and of Hermes, by category; any other tool is
# "other".
TOOL_CATEGORIES: Mapping[str, str] = {
    "calendar_list_events": "calendar",
    "calendar_create_event": "calendar",
    "email_list_unread": "inbox",
    "email_read": "inbox",
    DRAFT_TOOL: "email draft",
    SEND_REQUEST_TOOL: "send request",
    "search_web": "web search",
    "web_search": "web search",
    "web_extract": "web search",
    "weather_forecast": "weather",
    "deadline_add": "deadlines",
    "deadline_list": "deadlines",
    "deadline_due_soon": "deadlines",
    "deadline_done": "deadlines",
    "memory": "memory",
    "memory_sources": "memory",
    "session_search": "memory",
    "alert_ledger": "ledger lookup",
    "briefing_history": "ledger lookup",
    "activity_ledger": "ledger lookup",
    "meeting_prep": "meeting prep",
    "calendar_find_free_slots": "scheduling",
    "calendar_suggest_slot": "scheduling",
    "calendar_conflicts": "scheduling",
}
# Hermes platform -> activity channel. The web chat page talks to the API server.
_PLATFORM_CHANNELS: Mapping[str, str] = {
    "telegram": CHANNEL_TELEGRAM,
    "api_server": CHANNEL_WEB_UI,
    "cli": CHANNEL_CLI,
}

_logger = logging.getLogger("a3_assistant.activity")


def platform_name(value: object) -> str:
    """The platform a hook was given, in lower case: a text, or an enum member holding one."""
    if isinstance(value, enum.Enum):
        value = value.value
    return value.strip().lower() if isinstance(value, str) else ""


def channel_for(platform: str) -> str:
    """telegram, web_ui (the API server), cli, or unknown for any other platform."""
    return _PLATFORM_CHANNELS.get(platform.strip().lower(), CHANNEL_UNKNOWN)


def route_for(model: str, env: Mapping[str, str]) -> str:
    """The route of the model that served a turn (T-PRO-02 route counts).

    local when the name contains "gemma" or equals A3_LOCAL_MODEL; cloud for any other known
    name; unknown without a name, and for the routing proxy's reply that no backend answered.
    """
    name = model.strip()
    if not name or name == ROUTER_UNAVAILABLE_MODEL:
        return ROUTE_UNKNOWN
    local = env.get(LOCAL_MODEL_ENV, "").strip()
    if LOCAL_MODEL_MARK in name.lower() or (local and name == local):
        return ROUTE_LOCAL
    return ROUTE_CLOUD


def turn_outcome(*, held: bool, finished: bool, served_model: str) -> str:
    """held when a tool call of the turn was blocked; error when the turn ended without a
    reply or the routing proxy answered that no backend could; ok otherwise."""
    if held:
        return TURN_HELD
    if not finished or served_model == ROUTER_UNAVAILABLE_MODEL:
        return TURN_ERROR
    return TURN_OK


def category_of(tool_name: str) -> str:
    """The label category of a tool; "other" for a tool that is not in TOOL_CATEGORIES."""
    return TOOL_CATEGORIES.get(tool_name, CATEGORY_OTHER)


def make_label(categories: Collection[str]) -> str:
    """The task label of a turn, built from tool categories only (T-PRO-10 short label).

    The categories in ``CATEGORY_ORDER``, joined by commas; when that is longer than 40
    characters, the last ones are replaced by "+N more". "conversation" when no tool ran.
    """
    ordered = [category for category in CATEGORY_ORDER if category in categories]
    if not ordered:
        return LABEL_CONVERSATION
    keep = len(ordered)
    label = ", ".join(ordered)
    while len(label) > LABEL_MAX_CHARS and keep > 1:
        keep -= 1
        label = f"{', '.join(ordered[:keep])} +{len(ordered) - keep} more"
    return label[:LABEL_MAX_CHARS]


def session_hash(session_id: str) -> str:
    """The first 16 hex digits of the SHA-256 of a session id; "" for no id."""
    if not session_id:
        return ""
    return hashlib.sha256(session_id.encode("utf-8", "surrogatepass")).hexdigest()[:16]


def cron_trigger(source: str, scheduled_instant: object) -> tuple[str, str]:
    """``(trigger, operator_path)`` of a cron execution, for its ``job_run`` record (T-PRO-06).

    The rule is the one of SPEC section 1, so that the job and this record always agree: a
    run whose ``scheduled_instant`` is None is ``run_now``, any other run is ``schedule``.

    The operator path of a run-now says how Hermes started it, which is all that the run can
    see. ``api_jobs_run`` is a run that Hermes ``trigger_job`` queued for the next tick
    (source "builtin" without a scheduled instant): the operator endpoint
    (``POST /api/jobs/{id}/run``) and the Hermes command line (``hermes cron run``, through
    hermes_cli/cron.py and cron/jobs.py ``trigger_job``) both start a run this way, so the
    value alone does not prove that the operator endpoint was used; the evidence joins each
    such run to the endpoint's own ``run_now`` log line by job and time. ``direct`` is a run
    that Hermes started outside the tick (source "direct": a direct fire such as the
    dashboard's Run now, cron/scheduler.py:2811 and :3282).
    """
    if scheduled_instant is not None:
        return TRIGGER_SCHEDULE, OPERATOR_PATH_NONE
    if source == TICKER_SOURCE:
        return TRIGGER_RUN_NOW, OPERATOR_PATH_API
    return TRIGGER_RUN_NOW, OPERATOR_PATH_DIRECT


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _mail_result(tool_name: str, result: object) -> Mapping[str, object]:
    """The fields of a mail tool's result (JSON text or a dict); empty for any other tool."""
    if tool_name not in (DRAFT_TOOL, SEND_REQUEST_TOOL):
        return {}
    if isinstance(result, (bytes, bytearray)):
        result = bytes(result).decode("utf-8", "replace")
    if isinstance(result, str):
        try:
            result = json.loads(result)
        except (ValueError, RecursionError):
            return {}
    return result if isinstance(result, dict) else {}


def _held(tool_name: str, status: str, result: Mapping[str, object]) -> bool:
    """A hook refused the call, or the send tool held the mail back (blocked, draft offered)."""
    if status == BLOCKED_STATUS:
        return True
    return tool_name == SEND_REQUEST_TOOL and _text(result.get("status")).startswith(BLOCKED_STATUS)


def _filed_kind(tool_name: str, status: str, result: Mapping[str, object]) -> str:
    """draft_created for a saved draft, approval_requested for a filed send request, else ""."""
    if status in FAILED_STATUSES or result.get("ok") is not True:
        return ""
    if tool_name == DRAFT_TOOL and _text(result.get("draft_id")):
        return KIND_DRAFT_CREATED
    if tool_name == SEND_REQUEST_TOOL and result.get("status") == FILED_STATUS:
        return KIND_APPROVAL_REQUESTED
    return ""


def _turn_key(kwargs: Mapping[str, object]) -> str:
    return _text(kwargs.get("turn_id")) or "session:" + _text(kwargs.get("session_id"))


@dataclass
class _Turn:
    """What is known about one running user turn: names and flags, never message text."""

    session_id: str
    channel: str
    tools: list[str] = field(default_factory=list)
    categories: set[str] = field(default_factory=set)
    served_model: str = ""
    held: bool = False

    def note_tool(self, name: str, *, held: bool) -> None:
        """Count a tool call: its name (at most MAX_TOOLS distinct ones) and its category."""
        if TOOL_NAME_RE.fullmatch(name):
            self.categories.add(category_of(name))
            if name not in self.tools and len(self.tools) < MAX_TOOLS:
                self.tools.append(name)
        self.held = self.held or held


class ActivityRecorder:
    """The activity hooks of the plugin; records go to the ledger that ``ledger_factory`` opens.

    ``env`` is read for A3_LOCAL_MODEL when a turn is written (the process environment when
    None). At most ``max_open_turns`` turns are kept running at once.
    """

    def __init__(
        self,
        ledger_factory: Callable[[], Ledger | None],
        *,
        env: Mapping[str, str] | None = None,
        max_open_turns: int = MAX_OPEN_TURNS,
    ) -> None:
        self._ledger_factory = ledger_factory
        self._env = env
        self._limit = max(1, max_open_turns)
        self._lock = threading.Lock()
        self._count_lock = threading.Lock()
        self._turns: OrderedDict[str, _Turn] = OrderedDict()
        self.failures = 0

    def callbacks(self) -> tuple[tuple[str, Callable[..., None]], ...]:
        """``(Hermes hook name, callback)`` pairs for the integrator to register."""
        return (
            ("pre_llm_call", self.on_pre_llm_call),
            ("post_tool_call", self.on_post_tool_call),
            ("post_api_request", self.on_post_api_request),
            ("post_llm_call", self.on_post_llm_call),
            ("on_session_end", self.on_session_end),
        )

    # -- hook callbacks: each accepts any arguments, never raises and returns None ---------

    def on_pre_llm_call(self, *args: object, **kwargs: object) -> None:
        """Start a turn for the session; a cron run or a child agent starts none."""
        self._guarded("pre_llm_call", self._start_turn, kwargs)

    def on_post_tool_call(self, *args: object, **kwargs: object) -> None:
        """Count the tool for its turn; record a saved draft or a filed send request."""
        self._guarded("post_tool_call", self._note_tool, kwargs)

    def on_post_api_request(self, *args: object, **kwargs: object) -> None:
        """Remember the model that served the turn."""
        self._guarded("post_api_request", self._note_model, kwargs)

    def on_post_llm_call(self, *args: object, **kwargs: object) -> None:
        """Write the turn record and forget the turn."""
        self._guarded("post_llm_call", self._finish_turn, kwargs)

    def on_session_end(self, *args: object, **kwargs: object) -> None:
        """At the end of a turn: write it as ``error`` if no reply finished it."""
        self._guarded("on_session_end", self._end_turn, kwargs)

    # -- steps -----------------------------------------------------------------------------

    def _guarded(
        self, hook: str, step: Callable[[Mapping[str, object]], None], kwargs: Mapping[str, object]
    ) -> None:
        try:
            step(kwargs)
        except Exception as exc:
            self._failed(hook, type(exc).__name__)

    def _start_turn(self, kwargs: Mapping[str, object]) -> None:
        session_id = _text(kwargs.get("session_id"))
        platform = platform_name(kwargs.get("platform"))
        with self._lock:
            unfinished = self._pop_session(session_id)
            if platform not in NON_USER_PLATFORMS:
                self._turns[_turn_key(kwargs)] = _Turn(session_id, channel_for(platform))
                unfinished.extend(self._overflow())
        for turn in unfinished:
            self._write_turn(turn, finished=False)

    def _note_tool(self, kwargs: Mapping[str, object]) -> None:
        name = _text(kwargs.get("tool_name"))
        status = _text(kwargs.get("status")).strip().lower()
        result = _mail_result(name, kwargs.get("result"))
        with self._lock:
            turn = self._find(kwargs)
            if turn is None:
                return
            turn.note_tool(name, held=_held(name, status, result))
            channel, session = turn.channel, session_hash(turn.session_id)
        kind = _filed_kind(name, status, result)
        if kind:
            self._append({"kind": kind, "channel": channel, "session": session})

    def _note_model(self, kwargs: Mapping[str, object]) -> None:
        model = _text(kwargs.get("response_model")).strip()[:MAX_MODEL_CHARS]
        if not model:
            return
        with self._lock:
            turn = self._find(kwargs)
            if turn is not None:
                turn.served_model = model

    def _finish_turn(self, kwargs: Mapping[str, object]) -> None:
        turn = self._take(kwargs)
        if turn is not None:
            self._write_turn(turn, finished=True)

    def _end_turn(self, kwargs: Mapping[str, object]) -> None:
        # A turn that post_llm_call finished is gone already; one still here got no reply.
        turn = self._take(kwargs)
        if turn is not None:
            self._write_turn(turn, finished=False)

    def _take(self, kwargs: Mapping[str, object]) -> _Turn | None:
        """Take the running turn of a hook call out of the table, if there is one."""
        with self._lock:
            key = self._key_of(kwargs)
            return self._turns.pop(key) if key is not None else None

    # -- the table of running turns; the caller holds the lock -----------------------------

    def _key_of(self, kwargs: Mapping[str, object]) -> str | None:
        """The running turn of a hook call: by its turn id, or, for a call without one, the
        newest running turn of its session."""
        turn_id = _text(kwargs.get("turn_id"))
        if turn_id:
            return turn_id if turn_id in self._turns else None
        session_id = _text(kwargs.get("session_id"))
        if not session_id:
            return None
        keys = [key for key, turn in self._turns.items() if turn.session_id == session_id]
        return keys[-1] if keys else None

    def _find(self, kwargs: Mapping[str, object]) -> _Turn | None:
        key = self._key_of(kwargs)
        return self._turns.get(key) if key is not None else None

    def _pop_session(self, session_id: str) -> list[_Turn]:
        """Take out the running turns of a session: a new turn means they never finished."""
        if not session_id:
            return []
        keys = [key for key, turn in self._turns.items() if turn.session_id == session_id]
        return [self._turns.pop(key) for key in keys]

    def _overflow(self) -> list[_Turn]:
        """Take out the oldest running turns beyond the limit."""
        dropped: list[_Turn] = []
        while len(self._turns) > self._limit:
            dropped.append(self._turns.popitem(last=False)[1])
        return dropped

    # -- writing ---------------------------------------------------------------------------

    def _write_turn(self, turn: _Turn, *, finished: bool) -> None:
        env = self._env if self._env is not None else os.environ
        self._append(
            {
                "kind": KIND_TURN,
                "channel": turn.channel,
                "session": session_hash(turn.session_id),
                "label": make_label(turn.categories),
                "tools": list(turn.tools),
                "route": route_for(turn.served_model, env),
                "outcome": turn_outcome(
                    held=turn.held, finished=finished, served_model=turn.served_model
                ),
            }
        )

    def _append(self, record: Mapping[str, object]) -> None:
        ledger = self._ledger_factory()
        if ledger is None:
            self._failed("append", "no ledger directory")
        elif ledger.append(STREAM_ACTIVITY, record) is None:
            self._failed("append", "the record was not stored")

    def _failed(self, where: str, reason: str) -> None:
        with self._count_lock:
            self.failures += 1
        _logger.warning("activity %s failed: %s", where, reason)
