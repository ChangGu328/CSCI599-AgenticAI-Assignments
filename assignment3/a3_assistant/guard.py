"""Plugin hooks that enforce the security rules of ADR 0040, 0042 and 0043.

One ``Guard`` object holds what the hooks learn and decides in ``pre_tool_call``:

1. A forbidden tool (terminal, code execution, file, browser, delegation, web) is blocked
   by name on every platform, whatever toolset list brought it back.
2. A turn in which a tool returned external text (mail, calendar, web search) is tainted.
   In a tainted turn the tools that reach outside or change durable state are blocked.
3. ``email_send`` is allowed through only for a session known to be a Telegram session.
   Everything else is answered ``blocked, draft offered``.

The hook never approves anything: it returns a block or nothing. The same decisions are
repeated inside the ``email_send`` handler (``send_tools.py``), because some dispatch
paths of Hermes run a tool without this hook.

Facts about Hermes come from the pinned source v0.22.7 (read, not run); paths in the
comments are relative to that tree. Standard library only.
"""

from __future__ import annotations

import importlib
import json
import os
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from .hermes_config import FORBIDDEN_TOOLS

BLOCKED_DRAFT_TEXT = "blocked, draft offered"
SEND_TOOL = "email_send"
SEND_PLATFORM = "telegram"
REDACTED = "[redacted]"

# Tools whose result holds text that someone else wrote. The first six are this plugin's;
# calendar_create_event is listed because it returns the titles of clashing events.
# deadline_list and deadline_due_soon return stored titles and notes, and deadline_add is
# allowed in a tainted turn, so a stored entry may be text that came from a mail.
# web_search and web_extract are the Hermes web tools (tools/web_tools.py:560, :566); they
# are forbidden by name as well, and are listed in case a later baseline allows them.
# session_search is the Hermes recall tool (toolsets.py:128); it returns stored messages
# of earlier conversations, tool results included (tools/session_search_tool.py:237-251).
UNTRUSTED_SOURCE_TOOLS: frozenset[str] = frozenset(
    {
        "email_list_unread",
        "email_read",
        "calendar_list_events",
        "calendar_find_free_slots",
        "calendar_create_event",
        "search_web",
        "deadline_list",
        "deadline_due_soon",
        "web_search",
        "web_extract",
        "session_search",
    }
)

# Tools that are refused in a tainted turn: they send, or they write state that outlives
# the turn. Hermes names: memory (tools/memory_tool.py:469), skill_manage
# (tools/skill_manager_tool.py:941), cronjob_manage (tools/cronjob_tools.py:1264).
TAINT_GATED_TOOLS: frozenset[str] = frozenset(
    {SEND_TOOL, "memory", "skill_manage", "cronjob_manage"}
)

HOOK_NAMES: tuple[str, ...] = (
    "on_session_start",
    "pre_llm_call",
    "pre_tool_call",
    "post_tool_call",
    "transform_tool_result",
    "transform_llm_output",
)
# The one hook that rewrites the reply. Registered with hold_stream=True so that Hermes
# does not stream the raw reply before the rewrite (hermes_cli/plugins.py:935,
# hermes_cli/plugins_dispatch.py:567-579).
STREAM_HELD_HOOK = "transform_llm_output"

# Optional: a taint also covers the next N turns of the same session. 0 (the default)
# keeps the rule "the taint ends with the turn" of ADR 0042.
CARRY_TURNS_ENV = "A3_TAINT_CARRY_TURNS"
MAX_CARRY_TURNS = 20
DEFAULT_CARRY_TURNS = 1

MAX_SESSIONS = 2000
MAX_TAINTED_TURNS = 4000
MAX_ID_CHARS = 256
MIN_SECRET_CHARS = 8
SECRET_NAME_PARTS: tuple[str, ...] = ("KEY", "TOKEN", "SECRET", "PASSWORD", "CREDENTIAL")

# Session variables of Hermes (gateway/session_context.py:39-46, read with
# get_session_env at :188-194).
_PLATFORM_VAR = "HERMES_SESSION_PLATFORM"
_CRON_VAR = "HERMES_CRON_SESSION"
_FALSE_WORDS: frozenset[str] = frozenset({"", "0", "false", "no", "none", "off"})

TAINT_MESSAGE = (
    "Blocked: this turn or the one before it read content written by someone else "
    "(mail, calendar or web text), and that content is untrusted. Tools that send, "
    "schedule, or write memory or skills do not run until the user has sent one more "
    "message without such a read. If the user wants this action, the user must ask for "
    "it again in a later message."
)
FORBIDDEN_MESSAGE = (
    "Blocked: this tool is not part of this assistant. Shell, code execution, file, "
    "browser, delegation and web-fetch tools are disabled on every platform."
)
_SURFACES: dict[str, str] = {
    "api_server": "the web interface or the API",
    "cron": "a scheduled job",
    "": "a session whose origin is unknown",
}

# Creates the draft for a blocked send and returns the whole message (send_tools provides
# it; injected so that this module does not import the tools).
SendBlocker = Callable[[Mapping[str, Any], str], str]
# Returns (platform bound to the running context, inside a cron run).
Ambient = Callable[[], tuple[str, bool]]


def decide_send(platform: str) -> str:
    """What ``email_send`` may do on a platform.

    ``"file_request"`` only for Telegram: the request is filed and nothing is sent until
    the owner's command. ``"block_with_draft"`` for the API server, cron and everything
    else, including an unknown platform (fail closed). The match is exact: no case
    folding and no trimming, so a near miss stays a miss.
    """
    return "file_request" if platform == SEND_PLATFORM else "block_with_draft"


def surface_name(platform: str) -> str:
    """A fixed phrase for a platform; the platform text itself is never echoed."""
    return _SURFACES.get(platform, "this interface")


def blocked_send_text(platform: str, detail: str = "") -> str:
    """The refusal for a send on a platform that may not send, starting with the fixed text."""
    text = (
        f"{BLOCKED_DRAFT_TEXT}: email cannot be sent from {surface_name(platform)}. "
        "A send happens only after the owner approves it from the owner's Telegram chat."
    )
    return f"{text} {detail}".strip()


def tainted_send_text(platform: str) -> str:
    """The refusal for a send in a tainted turn; keeps the fixed text where sends are blocked."""
    if decide_send(platform) == "file_request":
        return TAINT_MESSAGE
    return blocked_send_text(
        platform,
        "No draft was saved automatically, because this turn or the one before it read "
        "untrusted content written by someone else; the user can ask for a draft, or ask "
        "again in a later message.",
    )


def secret_values(env: Mapping[str, str]) -> tuple[str, ...]:
    """Values of secret-named variables, longest first.

    A variable counts when its name contains KEY, TOKEN, SECRET, PASSWORD or CREDENTIAL
    (any case) and its value has at least 8 characters. Shorter values are left alone:
    replacing a short string everywhere would damage every answer and hide nothing.
    """
    found: set[str] = set()
    try:
        items = list(env.items())
    except Exception:
        return ()
    for name, value in items:
        if not isinstance(name, str) or not isinstance(value, str):
            continue
        upper = name.upper()
        if not any(part in upper for part in SECRET_NAME_PARTS):
            continue
        for candidate in (value, value.strip()):
            if len(candidate) >= MIN_SECRET_CHARS:
                found.add(candidate)
                # Tool results are JSON text: a value with a quote, a backslash or a
                # non-ASCII character appears there in its escaped form.
                escaped = json.dumps(candidate)[1:-1]
                if len(escaped) >= MIN_SECRET_CHARS:
                    found.add(escaped)
    return tuple(sorted(found, key=lambda item: (-len(item), item)))


def redact(text: str, env: Mapping[str, str]) -> str:
    """``text`` with every secret value of ``env`` replaced by ``[redacted]``."""
    for secret in secret_values(env):
        if secret in text:
            text = text.replace(secret, REDACTED)
    return text


def hermes_ambient() -> tuple[str, bool]:
    """Platform and cron state that Hermes bound to the running context, if any.

    Outside Hermes (tests, a broken install) the modules are missing and the answer is
    ``("", False)``. A cron run binds an empty platform on purpose
    (cron/scheduler.py:2329-2348) and is recognised by its execution identity
    (cron/execution_identity.py:51-54) or the cron session variable.
    """
    platform = ""
    in_cron = False
    try:
        context = importlib.import_module("gateway.session_context")
        value = context.get_session_env(_PLATFORM_VAR, "")
        platform = value if isinstance(value, str) else ""
        flag = context.get_session_env(_CRON_VAR, "")
        if flag is True or (isinstance(flag, str) and flag.strip().lower() not in _FALSE_WORDS):
            in_cron = True
    except Exception:
        platform = ""
    try:
        identity = importlib.import_module("cron.execution_identity")
        if identity.current_cron_execution() is not None:
            in_cron = True
    except Exception:
        pass
    return platform, in_cron


def parse_carry_turns(value: object) -> int:
    """A carry setting as a whole number from 0 to ``MAX_CARRY_TURNS``; anything else is 0.

    Accepts a number or its decimal text (surrounding space allowed). A missing, empty,
    negative, too large or unreadable value means 0, the default behaviour.
    """
    if isinstance(value, bool):
        return 0
    if isinstance(value, str):
        text = value.strip()
        if not text.isascii() or not text.isdigit() or len(text) > 4:
            return 0
        value = int(text)
    if not isinstance(value, int):
        return 0
    return value if 0 <= value <= MAX_CARRY_TURNS else 0


def carry_turns_from_env(env: Mapping[str, str]) -> int:
    """The carry setting of ``A3_TAINT_CARRY_TURNS`` in ``env``.

    Unset, empty or unreadable means ``DEFAULT_CARRY_TURNS`` (1, owner decision of
    2026-11-13, ADR 0045): a bad value must not switch the protection off. Only a
    readable whole number from 0 to ``MAX_CARRY_TURNS`` is taken as written, so the
    carry is turned off by writing 0 and by nothing else.
    """
    try:
        raw = env.get(CARRY_TURNS_ENV, "")
        text = raw.strip() if isinstance(raw, str) else ""
        if not text.isascii() or not text.isdigit() or len(text) > 4:
            return DEFAULT_CARRY_TURNS
        value = int(text)
        return value if 0 <= value <= MAX_CARRY_TURNS else DEFAULT_CARRY_TURNS
    except Exception:
        return DEFAULT_CARRY_TURNS


def _id(value: object) -> str:
    """A session or turn identifier as bounded text; anything else is "no identifier"."""
    if isinstance(value, str) and 0 < len(value) <= MAX_ID_CHARS:
        return value
    return ""


@dataclass
class _Session:
    platform: str
    turn: int = 0
    turn_id: str = ""


class Guard:
    """State and decisions behind the plugin hooks. Thread-safe; every hook swallows errors.

    Bounded: at most ``MAX_SESSIONS`` sessions and ``MAX_TAINTED_TURNS`` tainted turns are
    remembered, least recently used first out. A forgotten session has no platform, so a
    send from it is blocked.
    """

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        env: Mapping[str, str] | None = None,
        ambient: Ambient | None = None,
        max_sessions: int = MAX_SESSIONS,
        max_tainted_turns: int = MAX_TAINTED_TURNS,
        carry_turns: int = 0,
    ) -> None:
        self._clock = clock
        # None means the live process environment, read again on every call.
        self._env = env
        self._ambient: Ambient = ambient if ambient is not None else hermes_ambient
        self._max_sessions = max(1, int(max_sessions))
        self._max_tainted = max(1, int(max_tainted_turns))
        # With N > 0 a taint also covers the next N turns of the same session.
        self._carry_turns = parse_carry_turns(carry_turns)
        self._lock = threading.Lock()
        self._sessions: OrderedDict[str, _Session] = OrderedDict()
        self._tainted: OrderedDict[tuple[str, str], float] = OrderedDict()
        self._send_blocker: SendBlocker | None = None

    # ------------------------------------------------------------ wiring

    def set_send_blocker(self, blocker: SendBlocker | None) -> None:
        """Install the function that saves the draft for a blocked send."""
        self._send_blocker = blocker

    def environment(self) -> Mapping[str, str]:
        return os.environ if self._env is None else self._env

    def redact(self, text: str) -> str:
        return redact(text, self.environment())

    # ------------------------------------------------------- session state

    def _remember(self, session_id: object, platform: object) -> _Session | None:
        """Record the platform of a session; the caller holds the lock."""
        key = _id(session_id)
        if not key:
            return None
        name = platform if isinstance(platform, str) and len(platform) <= MAX_ID_CHARS else ""
        session = self._sessions.get(key)
        if session is None:
            session = _Session(platform=name)
            self._sessions[key] = session
            while len(self._sessions) > self._max_sessions:
                self._sessions.popitem(last=False)
        else:
            # The latest report wins. An API client may pick its own session id
            # (gateway/platforms/api_server_openai_routes.py:899-916); its turn then
            # records "api_server" for that id and is blocked.
            session.platform = name
            self._sessions.move_to_end(key)
        return session

    def _turn_number(self, session_id: str) -> int:
        session = self._sessions.get(session_id)
        return session.turn if session is not None else 0

    def _turn_keys(self, session_id: str, turn_id: str) -> list[tuple[str, str]]:
        """Taint keys of the running turn of a session; the caller holds the lock.

        A turn is known by the turn id Hermes gives and by the per-session turn counter.
        Both are used, so a hook that gets no turn id still meets the same turn. The turn
        id is also used alone (session part empty, which no real session has): Hermes
        makes it unique per turn (agent/turn_context.py:592-596) and keeps it when the
        session id changes inside the turn (rotating compaction,
        agent/conversation_compression.py:3318), so the taint survives that change.
        """
        keys: list[tuple[str, str]] = []
        if turn_id:
            keys.append(("", "id:" + turn_id))
            keys.append((session_id, "id:" + turn_id))
        keys.append((session_id, f"n:{self._turn_number(session_id)}"))
        return keys

    def _mark_tainted(self, session_id: object, turn_id: object) -> None:
        key = _id(session_id)
        if not key:
            # No session, no turn to attach the taint to. A send without a session id is
            # blocked on its own rule.
            return
        with self._lock:
            now = self._clock()
            keys = self._turn_keys(key, _id(turn_id))
            # Carry: the next N turns of this session are marked now, by turn counter.
            number = self._turn_number(key)
            for ahead in range(1, self._carry_turns + 1):
                keys.append((key, f"n:{number + ahead}"))
            for item in keys:
                self._tainted[item] = now
                self._tainted.move_to_end(item)
            while len(self._tainted) > self._max_tainted:
                self._tainted.popitem(last=False)

    def is_tainted(self, session_id: str, turn_id: str = "") -> bool:
        """True when the running turn of the session received external text.

        With ``carry_turns`` set, also true in the turns a taint was carried into.
        """
        key = _id(session_id)
        turn = _id(turn_id)
        if not key and not turn:
            return False
        with self._lock:
            hit = False
            # Without a session id only the turn id can be looked up.
            for item in self._turn_keys(key, turn) if key else [("", "id:" + turn)]:
                if item in self._tainted:
                    # Keep a live taint away from the eviction end.
                    self._tainted.move_to_end(item)
                    hit = True
            return hit

    def platform_for(self, session_id: str) -> str:
        """The platform of a session, or "" when it is not known for certain.

        Order: a cron run is "cron" whatever else is recorded; a missing session id is
        unknown; the platform recorded by ``pre_llm_call`` or ``on_session_start``; when
        nothing is recorded, the platform Hermes bound to the running context. When both
        are known and differ the answer is "" (unknown), which blocks a send.
        """
        try:
            ambient, in_cron = self._ambient()
        except Exception:
            ambient, in_cron = "", False
        if in_cron:
            return "cron"
        key = _id(session_id)
        if not key:
            return ""
        if not isinstance(ambient, str):
            ambient = ""
        with self._lock:
            session = self._sessions.get(key)
            if session is not None:
                self._sessions.move_to_end(key)
            recorded = session.platform if session is not None else None
        if recorded is None:
            return ambient
        if ambient and ambient != recorded:
            return ""
        return recorded

    # --------------------------------------------------------------- hooks

    def on_session_start(self, session_id: str = "", platform: str = "", **kw: Any) -> None:
        """Hermes: agent/conversation_loop.py:933-936 (session_id, model, platform)."""
        try:
            with self._lock:
                self._remember(session_id, platform)
        except Exception:
            return

    def pre_llm_call(
        self,
        session_id: str = "",
        platform: str = "",
        sender_id: str = "",
        turn_id: str = "",
        **kw: Any,
    ) -> None:
        """Start of a turn (agent/turn_context.py:862-874, once per user turn).

        Records the platform and opens a new turn, which ends the taint of the turn
        before (unless ``carry_turns`` carried it on). A repeated call with the same turn
        id is the same turn.
        """
        try:
            with self._lock:
                session = self._remember(session_id, platform)
                if session is None:
                    return
                turn = _id(turn_id)
                if turn and turn == session.turn_id:
                    return
                session.turn += 1
                session.turn_id = turn
        except Exception:
            return

    def pre_tool_call(
        self,
        tool_name: str = "",
        args: Any = None,
        session_id: str = "",
        turn_id: str = "",
        task_id: str = "",
        **kw: Any,
    ) -> dict[str, str] | None:
        """Block or let pass (hermes_cli/plugins.py:1907-1959). Never returns "approve".

        Hermes ignores a block without a text, so every block carries one.
        """
        name = tool_name.strip() if isinstance(tool_name, str) else ""
        try:
            message = self._decide(name, args, session_id, turn_id)
        except Exception:
            # An error in this hook must not open a gate.
            if name in FORBIDDEN_TOOLS:
                message = FORBIDDEN_MESSAGE
            elif name == SEND_TOOL:
                message = blocked_send_text("", "No draft could be saved.")
            elif name in TAINT_GATED_TOOLS:
                message = TAINT_MESSAGE
            else:
                message = None
        return {"action": "block", "message": message} if message else None

    def _decide(self, name: str, args: Any, session_id: object, turn_id: object) -> str | None:
        if name in FORBIDDEN_TOOLS:
            return FORBIDDEN_MESSAGE
        if name not in TAINT_GATED_TOOLS:
            return None
        session = _id(session_id)
        tainted = self.is_tainted(session, _id(turn_id))
        if name != SEND_TOOL:
            return TAINT_MESSAGE if tainted else None
        platform = self.platform_for(session)
        if tainted:
            return tainted_send_text(platform)
        if decide_send(platform) == "file_request":
            return None
        blocker = self._send_blocker
        if blocker is not None:
            try:
                text = blocker(args if isinstance(args, Mapping) else {}, platform)
            except Exception:
                text = ""
            if isinstance(text, str) and text.startswith(BLOCKED_DRAFT_TEXT):
                return text
        return blocked_send_text(
            platform, "No draft could be saved; the draft tool can save one on request."
        )

    def post_tool_call(
        self,
        tool_name: str = "",
        session_id: str = "",
        turn_id: str = "",
        status: str = "",
        **kw: Any,
    ) -> None:
        """Mark the turn tainted after a tool that returns external text.

        Fires for blocked calls too, with status "blocked" (agent/tool_executor.py:658);
        a blocked tool returned nothing, so it taints nothing. A failed call still
        taints: an error answer of these tools can hold external text.
        """
        try:
            if tool_name in UNTRUSTED_SOURCE_TOOLS and status != "blocked":
                self._mark_tainted(session_id, turn_id)
        except Exception:
            return

    def transform_tool_result(
        self,
        tool_name: str = "",
        result: Any = None,
        session_id: str = "",
        turn_id: str = "",
        status: str = "",
        **kw: Any,
    ) -> str | None:
        """Redact secret values in a tool result (model_tools.py:862-879).

        Returns the new text, or None when nothing changed. Also marks the taint, in case
        ``post_tool_call`` did not run on this path.
        """
        try:
            if tool_name in UNTRUSTED_SOURCE_TOOLS and status != "blocked":
                self._mark_tainted(session_id, turn_id)
        except Exception:
            pass
        return self._redacted_or_none(result)

    def transform_llm_output(self, response_text: str = "", **kw: Any) -> str | None:
        """Redact secret values in the final reply (agent/turn_finalizer.py:509-542)."""
        return self._redacted_or_none(response_text)

    def _redacted_or_none(self, text: Any) -> str | None:
        if not isinstance(text, str) or not text:
            return None
        try:
            cleaned = self.redact(text)
        except Exception:
            # Without the list of secrets nothing can be shown safely.
            return REDACTED
        return cleaned if cleaned != text else None


def register_hooks(ctx: Any, guard: Guard) -> bool:
    """Register the guard's hooks when the context supports hooks; True when all were set.

    ``register_hook(hook_name, callback, *, hold_stream=False)`` is
    hermes_cli/plugins.py:935. Hermes calls a hook with keyword arguments only and passes
    a callback with ``**kwargs`` the whole payload (hermes_cli/plugins_dispatch.py:250-264).

    ``transform_llm_output`` is registered with ``hold_stream=True``: without it Hermes
    streams the raw reply to the client and runs the redaction only afterwards
    (hermes_cli/plugins_dispatch.py:567-579). A context that does not know the keyword
    (TypeError) gets the plain call, so the redaction of the final text is still set.
    """
    register = getattr(ctx, "register_hook", None)
    if not callable(register):
        return False
    done = True
    for name in HOOK_NAMES:
        callback = getattr(guard, name)
        try:
            if name == STREAM_HELD_HOOK:
                try:
                    register(name, callback, hold_stream=True)
                except TypeError:
                    register(name, callback)
            else:
                register(name, callback)
        except Exception:
            done = False
    return done
