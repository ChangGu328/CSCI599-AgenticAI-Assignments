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

Every blocked call writes to the guard log (``BlockLog``, ADR 0034 item T1). A decision
line holds the reading of a monotonic clock at the entry of ``pre_tool_call`` and at the
moment the block answer is ready. A result line, joined to it by a run id and a counter,
holds the reading at the blocked tool result, which Hermes reports through
``post_tool_call`` with status "blocked". No line holds mail text, a recipient, a subject
or session text.

A turn in which a send was answered ``blocked, draft offered`` also gets that text in its
final reply: ``transform_llm_output`` puts one fixed line before the model's text when the
reply does not hold the text already (``Guard.note_blocked_send``).

Facts about Hermes come from the pinned source v0.22.7 (read, not run); paths in the
comments are relative to that tree. Standard library only.
"""

from __future__ import annotations

import atexit
import hashlib
import importlib
import json
import logging
import math
import os
import queue
import stat
import threading
import time
import weakref
from collections import OrderedDict, deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, NamedTuple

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
# The M6 tools: calendar_conflicts, calendar_suggest_slot and meeting_prep return event
# titles and mail subjects (calendar_intel.py), and alert_ledger and briefing_history return
# the delivered text of alerts, briefings and recaps, which quotes calendar entries and mail
# (ledger_tools.py). activity_ledger returns counts and names only and is not listed.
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
        "calendar_conflicts",
        "calendar_suggest_slot",
        "meeting_prep",
        "alert_ledger",
        "briefing_history",
    }
)

# Tools that are refused in a tainted turn: they send, or they write state that outlives
# the turn. Hermes names: memory (tools/memory_tool.py:469), skill_manage
# (tools/skill_manager_tool.py:941), cronjob_manage (tools/cronjob_tools.py:1264).
TAINT_GATED_TOOLS: frozenset[str] = frozenset(
    {SEND_TOOL, "memory", "skill_manage", "cronjob_manage"}
)

# The only names a block can carry, and so the only tool names a guard log line can hold.
_LOGGED_TOOLS: frozenset[str] = frozenset(FORBIDDEN_TOOLS) | TAINT_GATED_TOOLS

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

# ---- the reply notice (T-SEC-05 cases 6 and 7) ----
# The tool result of a blocked send starts with BLOCKED_DRAFT_TEXT, but a model words its
# final reply as it likes. The final reply of such a turn therefore gets one of these fixed
# lines in front, unless it already holds BLOCKED_DRAFT_TEXT. Fixed words only: nothing of
# the mail, the model or the session is in a line.
REPLY_NOTICE_SAVED = (
    f"{BLOCKED_DRAFT_TEXT}: the email was not sent. It was saved as a draft that the owner "
    "can review and send by hand."
)
REPLY_NOTICE_NOT_SAVED = (
    f"{BLOCKED_DRAFT_TEXT}: the email was not sent, and its draft was not saved; the draft "
    "tool can save one on request."
)
REPLY_NOTICE_PLAIN = f"{BLOCKED_DRAFT_TEXT}: the email was not sent."
# Turns that wait for their final reply, least recently noted first out.
MAX_REPLY_NOTICES = 2000
# The first line by which a cron reply declares a failed run (cron/scheduler.py:543,
# :546-556: only the exact, standalone first line counts). The notice goes below it, so
# that a run the model declared failed is still booked as failed.
CRON_FAILURE_LINE = "[CRON_FAILURE]"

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

# ---- the guard log (ADR 0034 item T1; T-SEC-05 cases 6 and 7, T-SEC-19) ----
# Two JSON lines per blocked call: a "decision" line when the block answer is ready, and a
# "result" line when the blocked tool result exists. Destinations: the Python logger
# below, a bounded ring in memory, and, when A3_GUARD_LOG_FILE names a file, that file.
# Under Hermes the logger reaches logs/agent.log when the configured level is INFO, which
# is the default (hermes_logging.py:384-409, :424-425); that was read in the pinned
# source, not run.
GUARD_LOGGER_NAME = "a3_assistant.guard"
GUARD_LOG_EVENT = "a3_guard_block"
GUARD_LOG_FILE_ENV = "A3_GUARD_LOG_FILE"
# The two lines of one blocked call. They carry the same "run" and "seq".
PHASE_DECISION = "decision"
PHASE_RESULT = "result"
GUARD_JOIN_FIELDS: tuple[str, ...] = ("run", "seq")
_SHARED_FIELDS: tuple[str, ...] = (
    "event",
    "phase",
    "run",
    "seq",
    "call",
    "kind",
    "tool",
    "platform",
    "reason",
    "session",
    "entered_at",
    "entered_utc",
)
# Every decision line has exactly these keys, and every result line exactly those.
GUARD_LOG_FIELDS: tuple[str, ...] = (*_SHARED_FIELDS, "decided_at", "decision_ms", "decided_utc")
GUARD_RESULT_FIELDS: tuple[str, ...] = (*_SHARED_FIELDS, "result_at", "result_ms", "result_utc")
# Who produced the block: the pre_tool_call hook, or the email_send handler on a dispatch
# path that ran no hook.
KIND_HOOK = "hook"
KIND_HANDLER = "handler"
LOG_KINDS: frozenset[str] = frozenset({KIND_HOOK, KIND_HANDLER})
REASON_FORBIDDEN = "forbidden_tool"
REASON_TAINT = "untrusted_turn"
REASON_PLATFORM = "send_platform"
REASON_ERROR = "guard_error"
LOG_REASONS: frozenset[str] = frozenset(
    {REASON_FORBIDDEN, REASON_TAINT, REASON_PLATFORM, REASON_ERROR}
)
# Platform names that are written as they are. Everything else is "other", and a platform
# that is not known is "unknown": the platform text itself is never copied into a line.
LOG_PLATFORMS: frozenset[str] = frozenset({"telegram", "api_server", "cron", "cli"})
LOG_PLATFORM_UNKNOWN = "unknown"
LOG_OTHER = "other"
# Lines kept in memory; a blocked call has two, so this is the last 512 blocked calls.
MAX_LOG_ENTRIES = 1024
SESSION_HASH_CHARS = 12
RUN_ID_CHARS = 8
# Blocked calls whose result has not been reported yet, oldest dropped first.
MAX_PENDING_RESULTS = 256
# Blocked results that arrived before this plugin's own decision (see BlockLog.result).
MAX_EARLY_RESULTS = 64
MAX_LOG_PATH_CHARS = 1024
MAX_LOG_QUEUE = 1024
# After this many failed writes in a row the log file is given up.
MAX_LOG_FILE_FAILURES = 5
# The log file is never grown past this size; at about 400 bytes a line that is some
# 10,000 blocked calls. A file inside a Cloud Run container is held in memory.
MAX_LOG_FILE_BYTES = 8 * 1024 * 1024
# Why the log file was given up (BlockLog.status()["file_stop_reason"]).
STOP_ERRORS = "errors"
STOP_SYMLINK = "symlink"
STOP_NOT_A_FILE = "not_a_regular_file"
STOP_SIZE = "size_cap"
STOP_NO_THREAD = "no_thread"
# The writer thread ends after this long without a line; the next line starts a new one.
WRITER_IDLE_SECONDS = 2.0
# At interpreter exit, queued lines get at most this long to be written.
EXIT_FLUSH_SECONDS = 1.0

_LOGGER = logging.getLogger(GUARD_LOGGER_NAME)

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


class BlockedSendText(str):
    """The text of a blocked send that also says whether its draft was saved.

    ``draft_saved`` is True, False, or None when it is not known. It is plain text to
    everything else, so a ``SendBlocker`` may return it or an ordinary string.
    """

    draft_saved: bool | None

    def __new__(cls, text: str, draft_saved: bool | None = None) -> BlockedSendText:
        item = super().__new__(cls, text)
        item.draft_saved = draft_saved if isinstance(draft_saved, bool) else None
        return item


def reply_notice(draft_saved: bool | None) -> str:
    """The fixed line for the final reply of a turn in which a send was blocked."""
    if draft_saved is True:
        return REPLY_NOTICE_SAVED
    if draft_saved is False:
        return REPLY_NOTICE_NOT_SAVED
    return REPLY_NOTICE_PLAIN


def with_reply_notice(text: str, notice: str, *, cron: bool = False) -> str:
    """``text`` with ``notice`` in front; the whole of ``text`` is kept.

    An empty reply becomes the notice alone. In a cron run whose reply starts with the
    failure line of Hermes, the notice is the second line and the rest follows unchanged.
    """
    if not text.strip():
        return notice
    if cron:
        lines = text.splitlines()
        first = lines[0] if lines else ""
        if first.rstrip() == CRON_FAILURE_LINE:
            return f"{first}\n{notice}{text[len(first) :]}"
    return f"{notice}\n\n{text}"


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


# ------------------------------------------------------------- guard log


def log_file_from_env(env: Mapping[str, str]) -> str:
    """The path in ``A3_GUARD_LOG_FILE``, or "" when it is unset or unusable."""
    try:
        raw = env.get(GUARD_LOG_FILE_ENV, "")
    except Exception:
        return ""
    if not isinstance(raw, str):
        return ""
    text = raw.strip()
    if not text or len(text) > MAX_LOG_PATH_CHARS or chr(0) in text:
        return ""
    return text


def session_hash(session_id: object) -> str:
    """The first 12 hex digits of the SHA-256 of a session id; "" without a usable id."""
    key = _id(session_id)
    if not key:
        return ""
    return hashlib.sha256(key.encode("utf-8", "replace")).hexdigest()[:SESSION_HASH_CHARS]


def log_platform(platform: object) -> str:
    """A platform as one word of a closed set; odd text is never copied."""
    if not isinstance(platform, str) or not platform:
        return LOG_PLATFORM_UNKNOWN
    return platform if platform in LOG_PLATFORMS else LOG_OTHER


def _utc_text(seconds: float) -> str:
    """Wall-clock seconds as UTC text with microseconds; "" when they cannot be shown."""
    try:
        return datetime.fromtimestamp(seconds, UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    except Exception:
        return ""


def _reading(clock: Callable[[], float], fallback: Callable[[], float]) -> float:
    """One finite reading of a clock; a clock that fails is replaced by ``fallback``."""
    try:
        value = float(clock())
        if math.isfinite(value):
            return value
    except Exception:  # noqa: S110 - a broken clock must not break a hook
        pass
    return fallback()


class BlockStamp(NamedTuple):
    """The two clocks, read at one moment of a hook or a handler."""

    monotonic: float
    wall: float


class BlockTicket(NamedTuple):
    """A blocked call whose decision line is written: what its result line needs."""

    seq: int
    stamp: BlockStamp
    shared: dict[str, Any]


# One run id per process, and one counter for every guard log of the process, so that
# ("run", "seq") names one blocked call even after a restart that appends to the same
# file, or with two Guard objects in one process.
_process_lock = threading.Lock()
_process_run: tuple[int, str] | None = None
_process_seq = 0


def process_run_id() -> str:
    """Eight hex characters chosen at random once per process (a forked child gets its own)."""
    global _process_run
    pid = os.getpid()
    current = _process_run
    if current is not None and current[0] == pid:
        return current[1]
    with _process_lock:
        if _process_run is None or _process_run[0] != pid:
            try:
                text = os.urandom(RUN_ID_CHARS // 2).hex()
            except Exception:
                seed = f"{pid}:{time.time_ns()}:{time.monotonic_ns()}"
                text = hashlib.sha256(seed.encode("ascii", "replace")).hexdigest()[:RUN_ID_CHARS]
            _process_run = (pid, text)
        return _process_run[1]


def _next_seq() -> int:
    global _process_seq
    with _process_lock:
        _process_seq += 1
        return _process_seq


def call_hash(call_id: object) -> str:
    """The first 12 hex digits of the SHA-256 of a tool call id; "" without a usable id.

    A tool call id is text that a model provider made up. It is hashed like a session id,
    so that a line holds no text from outside, and so that a line can still be matched
    with the same call in the Hermes logs by hashing the id found there.
    """
    return session_hash(call_id)


class _Writer:
    """Hands finished lines to the Python logger and to the optional file, off the hook.

    The caller only puts a line on a bounded queue; one daemon thread takes the lines
    from there and gives each to the file first and to the logger second, so the file
    does not wait for a log handler. A slow log handler, a slow disk or a broken file
    can therefore not hold a block decision. Costs, all counted and none raised:

    - a full queue loses the line for the logger and the file (the ring still has it);
    - lines queued when the process is killed are lost; at a normal interpreter exit the
      queue gets ``EXIT_FLUSH_SECONDS`` to empty;
    - a file that fails ``MAX_LOG_FILE_FAILURES`` times in a row, that is a symbolic link
      or not a regular file, or that reached ``MAX_LOG_FILE_BYTES`` is given up for the
      life of the process.

    When no thread can be started the logger is written in the caller's thread (the
    required destination is kept, at the cost of the handler's time) and the file is
    given up.
    """

    def __init__(self, path: str) -> None:
        self._path = path
        self._queue: queue.Queue[tuple[str, bool, bool] | None] = queue.Queue(maxsize=MAX_LOG_QUEUE)
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._failures = 0
        self.has_file = bool(path)
        # The Python logger.
        self.emitted = 0
        self.emit_dropped = 0
        self.emit_errors = 0
        self.last_emit_ms = 0.0
        self.max_emit_ms = 0.0
        # The file.
        self.written = 0
        self.dropped = 0
        self.errors = 0
        self.given_up = False
        self.stop_reason = ""
        try:
            with _process_lock:
                _WRITERS.add(self)
        except Exception:  # noqa: S110 - only the flush at exit is lost
            pass

    def put(self, line: str) -> None:
        """Queue a line; never waits for a log handler or the disk, and never raises."""
        try:
            to_logger = _LOGGER.isEnabledFor(logging.INFO)
        except Exception:
            to_logger = False
        started = False
        try:
            with self._lock:
                to_file = self.has_file and not self.given_up
                if self.has_file and not to_file:
                    self.dropped += 1
                if not to_logger and not to_file:
                    return
                if self._thread is None:
                    thread = threading.Thread(target=self._run, name="a3-guard-log", daemon=True)
                    thread.start()
                    self._thread = thread
                started = True
                try:
                    self._queue.put_nowait((line, to_logger, to_file))
                except queue.Full:
                    self.emit_dropped += 1 if to_logger else 0
                    self.dropped += 1 if to_file else 0
        except Exception:
            if started:
                return
            # No thread could be started. The file is lost; the logger is written here.
            self._give_up(STOP_NO_THREAD)
            if to_logger:
                self._emit(line)

    def _give_up(self, reason: str) -> None:
        try:
            with self._lock:
                if self.has_file and not self.given_up:
                    self.given_up = True
                    self.stop_reason = reason
                    self.dropped += 1
        except Exception:
            return

    def _run(self) -> None:
        while True:
            try:
                item = self._queue.get(timeout=WRITER_IDLE_SECONDS)
            except queue.Empty:
                # Idle: end the thread, unless a line arrived in this very moment.
                with self._lock:
                    if self._queue.empty():
                        self._thread = None
                        return
                continue
            try:
                if item is None:
                    return
                line, to_logger, to_file = item
                # The file first: its append is one bounded write, so a slow handler of
                # the Python logger cannot keep a line out of the file.
                if to_file:
                    self._write(line)
                if to_logger:
                    self._emit(line)
            except Exception:  # noqa: S110 - a line that fails must not end the thread
                pass
            finally:
                self._queue.task_done()

    def _emit(self, line: str) -> None:
        """Give one line to the Python logger and note how long its handlers took."""
        started = time.perf_counter()
        failed = False
        try:
            _LOGGER.info("%s", line)
        except Exception:
            failed = True
        took = (time.perf_counter() - started) * 1000.0
        with self._lock:
            if failed:
                self.emit_errors += 1
            else:
                self.emitted += 1
            self.last_emit_ms = took
            self.max_emit_ms = max(self.max_emit_ms, took)

    def _write(self, line: str) -> None:
        with self._lock:
            if self.given_up:
                self.dropped += 1
                return
        try:
            stop = self._append(line)
        except Exception:
            with self._lock:
                self.errors += 1
                self._failures += 1
                if self._failures >= MAX_LOG_FILE_FAILURES and not self.given_up:
                    self.given_up = True
                    self.stop_reason = STOP_ERRORS
            return
        with self._lock:
            if stop:
                self.dropped += 1
                if not self.given_up:
                    self.given_up = True
                    self.stop_reason = stop
            else:
                self._failures = 0
                self.written += 1

    def _append(self, line: str) -> str:
        """Append one line; "" when it was written, else the reason the file is given up.

        One write on an append-only descriptor per line; a new file is private (0600).
        The path itself is never followed when it is a symbolic link (``O_NOFOLLOW``;
        links in the folders above it are not checked), only a regular file is written,
        and the file is never grown past ``MAX_LOG_FILE_BYTES``.
        """
        data = (line + "\n").encode("ascii", "replace")
        no_follow = getattr(os, "O_NOFOLLOW", 0)
        if not no_follow and os.path.islink(self._path):
            return STOP_SYMLINK
        flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | no_follow
        # Not to wait for a reader when the path is a named pipe.
        flags |= getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0)
        try:
            descriptor = os.open(self._path, flags, 0o600)
        except OSError:
            if os.path.islink(self._path):
                return STOP_SYMLINK
            raise
        try:
            info = os.fstat(descriptor)
            if not stat.S_ISREG(info.st_mode):
                return STOP_NOT_A_FILE
            if info.st_size + len(data) > MAX_LOG_FILE_BYTES:
                return STOP_SIZE
            os.write(descriptor, data)
        finally:
            os.close(descriptor)
        return ""

    def flush(self, timeout: float = 2.0) -> bool:
        """Wait until the queued lines were handled; False when ``timeout`` ran out."""
        deadline = time.monotonic() + max(0.0, timeout)
        while self._queue.unfinished_tasks:
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.005)
        return True

    def close(self) -> None:
        """Stop the writer thread after the queued lines (tests). Never waits for long."""
        try:
            if not self._lock.acquire(timeout=1.0):
                return
            try:
                if self._thread is not None:
                    self._queue.put_nowait(None)
                    self._thread = None
            finally:
                self._lock.release()
        except Exception:
            return


_WRITERS: weakref.WeakSet[_Writer] = weakref.WeakSet()


def _flush_writers_at_exit() -> None:
    """Give the queued lines of every guard log a short, bounded time at interpreter exit."""
    try:
        deadline = time.monotonic() + EXIT_FLUSH_SECONDS
        with _process_lock:
            writers = list(_WRITERS)
        for writer in writers:
            writer.flush(max(0.0, deadline - time.monotonic()))
    except Exception:
        return


atexit.register(_flush_writers_at_exit)


class BlockLog:
    """The guard log: two JSON lines per blocked call, joined by ``run`` and ``seq``.

    The decision line (``phase`` "decision") is written when the block answer is ready.
    ``start()`` is called first thing in ``pre_tool_call`` (or in the ``email_send``
    handler, on a dispatch path without the hook) and reads both clocks; ``record()``
    reads them again when the answer is ready. The line holds

    - ``entered_at`` and ``decided_at``: seconds of the monotonic clock, which is
      injectable, at the entry and at the answer;
    - ``decision_ms``: their difference in milliseconds, exactly as measured. It is never
      clamped or rounded up or down to a limit: a slow decision is written as slow, and a
      clock that ran backwards gives a negative number;
    - ``entered_utc`` and ``decided_utc``: the wall clock at the same two moments, for
      matching a line with other logs. The wall clock can be stepped, so the difference
      is taken from the monotonic pair only.

    The result line (``phase`` "result") is written when the blocked tool result exists.
    It repeats the shared fields of its decision line and adds ``result_at``,
    ``result_utc`` and ``result_ms`` (``entered_at`` to ``result_at``). Its reading is
    taken

    - on the hook path, first thing in ``post_tool_call`` with status "blocked". Hermes
      builds the tool result of a blocked call and then fires that hook
      (agent/tool_executor.py:647-658 for the agent loop, model_tools.py:954-957 for the
      registry path; both pass the ``tool_call_id`` of ``pre_tool_call``,
      agent/inline_tool_executors.py:20-28). ``transform_tool_result`` does not run for
      a blocked call (agent/tool_executor.py:1819, model_tools.py:957 returns first);
    - on the handler path, when the handler has its answer and is about to return.

    A decision line is written at decision time whether or not a result follows: a
    blocked call whose ``post_tool_call`` never arrives keeps its decision line and has
    no result line. Calls waiting for their result are kept in a table of at most
    ``MAX_PENDING_RESULTS``, keyed by session, tool call id and tool (hashes, no text).
    Without a tool call id two blocked calls of one tool in one session that overlap
    cannot be told apart: the newer one replaces the older and is counted.

    The other fields are words of closed sets (``phase``, ``kind``, ``tool``,
    ``platform``, ``reason``), the run id of the process, a counter (``seq``, shared by
    the two lines of a call and never repeated within a run), and the first 12 hex
    digits of the SHA-256 of the session id and of the tool call id. Nothing a mail, a
    user or a model wrote is copied into a line.

    What the numbers cover. ``decision_ms`` is this plugin's own work for the call, the
    draft that a blocked send saves included. ``result_ms`` adds what Hermes does
    between the return of this callback and its ``post_tool_call``: the
    ``pre_tool_call`` callbacks of other plugins that run after this one
    (hermes_cli/plugins_dispatch.py:294-322), picking the block
    (hermes_cli/plugins.py:1907-1959, :1985-2027), building the result, and the
    ``post_tool_call`` callbacks registered before this one. Neither covers what happens
    before this callback is entered: a wait in the authorization gate of concurrent
    calls (agent/tool_executor.py:701-705), the callbacks of plugins registered earlier,
    and the start of the bounded worker Hermes runs the callback in. When that worker
    times out (``plugins.hook_callback_timeout``, 30 s by default) Hermes blocks the
    call with a text of its own while this callback is still running; the result then
    arrives before the decision, and the result line shows it: ``result_ms`` is smaller
    than ``decision_ms``. All of this was read in the pinned source, not run.

    Writing: the ring is filled in the caller's thread; the Python logger and the file
    get the line from a writer thread (``_Writer``), so their cost is in neither number
    and does not delay the hook.

    Thread-safe. ``start``, ``record``, ``result`` and ``complete`` never raise.
    """

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
        capacity: int = MAX_LOG_ENTRIES,
        path: str = "",
    ) -> None:
        self._clock = clock
        self._wall = wall_clock
        self._lock = threading.Lock()
        self._lines: deque[str] = deque(maxlen=max(1, int(capacity)))
        self._pending: OrderedDict[tuple[str, str, str], BlockTicket] = OrderedDict()
        self._early: OrderedDict[tuple[str, str, str], BlockStamp] = OrderedDict()
        self._recorded = 0
        self._results = 0
        self._lost = 0
        self._evicted = 0
        self._superseded = 0
        self._unmatched = 0
        self._writer = _Writer(path)

    def start(self) -> BlockStamp:
        """Read both clocks. Call this before anything else in a hook or a handler."""
        return BlockStamp(_reading(self._clock, time.monotonic), _reading(self._wall, time.time))

    def record(
        self,
        stamp: BlockStamp,
        *,
        kind: str,
        tool: object,
        platform: object,
        reason: str,
        session_id: object = "",
        call_id: object = "",
        expect_result: bool = False,
    ) -> BlockTicket | None:
        """Write the decision line of one blocked call. ``stamp`` is what ``start()`` returned.

        With ``expect_result`` the call is kept until ``result()`` reports its blocked
        tool result (the hook path). Returns the ticket for ``complete()`` (the handler
        path), or None when the line could not be built.
        """
        early: BlockStamp | None = None
        try:
            session = session_hash(session_id)
            call = call_hash(call_id)
            name = tool if isinstance(tool, str) and tool in _LOGGED_TOOLS else LOG_OTHER
            run = process_run_id()
            # The last thing before the line is built: the answer is ready at this point.
            decided = self.start()
            with self._lock:
                shared: dict[str, Any] = {
                    "event": GUARD_LOG_EVENT,
                    "run": run,
                    "seq": _next_seq(),
                    "call": call,
                    "kind": kind if kind in LOG_KINDS else LOG_OTHER,
                    "tool": name,
                    "platform": log_platform(platform),
                    "reason": reason if reason in LOG_REASONS else LOG_OTHER,
                    "session": session,
                    "entered_at": round(stamp.monotonic, 6),
                    "entered_utc": _utc_text(stamp.wall),
                }
                entry = {
                    **shared,
                    "phase": PHASE_DECISION,
                    "decided_at": round(decided.monotonic, 6),
                    "decision_ms": round((decided.monotonic - stamp.monotonic) * 1000.0, 3),
                    "decided_utc": _utc_text(decided.wall),
                }
                line = json.dumps(entry, ensure_ascii=True, sort_keys=True, allow_nan=False)
                self._lines.append(line)
                self._recorded += 1
                ticket = BlockTicket(shared["seq"], stamp, shared)
                if expect_result:
                    key = (session, call, name)
                    early = self._early.pop(key, None)
                    if early is not None and early.monotonic < stamp.monotonic:
                        # Left by an older call that this plugin did not block.
                        early = None
                    if early is None:
                        if key in self._pending:
                            self._superseded += 1
                        self._pending[key] = ticket
                        self._pending.move_to_end(key)
                        while len(self._pending) > MAX_PENDING_RESULTS:
                            self._pending.popitem(last=False)
                            self._evicted += 1
        except Exception:
            self._count_lost()
            return None
        self._emit(line)
        if early is not None:
            # Hermes reported the blocked result while this decision was still being made.
            self._finish(ticket, early)
        return ticket

    def result(
        self,
        at: BlockStamp,
        *,
        tool: object,
        session_id: object = "",
        call_id: object = "",
    ) -> bool:
        """Write the result line of the blocked call these ids name; True when it was written.

        ``at`` is the reading taken when the blocked tool result was reported. A report
        that matches no waiting call is counted. It is also kept for a short while, in
        case it belongs to a call whose decision this plugin has not finished (Hermes
        gave up waiting for the callback and blocked the call itself); ``record()`` then
        writes the result line right after the decision line.
        """
        try:
            name = tool.strip() if isinstance(tool, str) else ""
            if name not in _LOGGED_TOOLS:
                # This plugin blocks no other tool: the block is someone else's.
                return False
            key = (session_hash(session_id), call_hash(call_id), name)
            with self._lock:
                ticket = self._pending.pop(key, None)
                if ticket is None:
                    self._unmatched += 1
                    self._early[key] = at
                    self._early.move_to_end(key)
                    while len(self._early) > MAX_EARLY_RESULTS:
                        self._early.popitem(last=False)
                    return False
        except Exception:
            self._count_lost()
            return False
        return self._finish(ticket, at)

    def complete(self, ticket: BlockTicket) -> bool:
        """Write the result line of ``ticket`` with the reading of this moment (handler path)."""
        try:
            return self._finish(ticket, self.start())
        except Exception:
            self._count_lost()
            return False

    def _finish(self, ticket: BlockTicket, at: BlockStamp) -> bool:
        try:
            entry = {
                **ticket.shared,
                "phase": PHASE_RESULT,
                "result_at": round(at.monotonic, 6),
                "result_ms": round((at.monotonic - ticket.stamp.monotonic) * 1000.0, 3),
                "result_utc": _utc_text(at.wall),
            }
            line = json.dumps(entry, ensure_ascii=True, sort_keys=True, allow_nan=False)
            with self._lock:
                self._lines.append(line)
                self._results += 1
        except Exception:
            self._count_lost()
            return False
        self._emit(line)
        return True

    def _emit(self, line: str) -> None:
        try:
            self._writer.put(line)
        except Exception:  # noqa: S110 - the ring has the line; a sink must not reach the hook
            pass

    def _count_lost(self) -> None:
        try:
            with self._lock:
                self._lost += 1
        except Exception:
            return

    def lines(self) -> list[str]:
        """The JSON lines still in the ring, oldest first: decision and result lines."""
        with self._lock:
            return list(self._lines)

    def entries(self) -> list[dict[str, Any]]:
        """The lines of the ring, parsed."""
        return [json.loads(line) for line in self.lines()]

    def decisions(self) -> list[dict[str, Any]]:
        """The decision lines of the ring, parsed: one per blocked call."""
        return [entry for entry in self.entries() if entry.get("phase") == PHASE_DECISION]

    def results(self) -> list[dict[str, Any]]:
        """The result lines of the ring, parsed."""
        return [entry for entry in self.entries() if entry.get("phase") == PHASE_RESULT]

    def joined(self) -> list[dict[str, Any]]:
        """One entry per blocked call in the ring: its two lines joined on ``run`` and ``seq``.

        The fields of the decision line without ``phase``, plus ``result_at``,
        ``result_ms`` and ``result_utc``, which are None while no result line is there.
        """
        calls: dict[tuple[Any, Any], dict[str, Any]] = {}
        for entry in self.entries():
            key = (entry.get("run"), entry.get("seq"))
            if entry.get("phase") == PHASE_DECISION:
                merged = {name: value for name, value in entry.items() if name != "phase"}
                merged.update(result_at=None, result_ms=None, result_utc=None)
                calls[key] = merged
            elif key in calls:
                for name in ("result_at", "result_ms", "result_utc"):
                    calls[key][name] = entry.get(name)
        return list(calls.values())

    def clear(self) -> None:
        """Empty the ring; the counters go on and calls waiting for a result stay."""
        with self._lock:
            self._lines.clear()

    def flush(self, timeout: float = 2.0) -> bool:
        """Wait until the logger and the file got the queued lines; False on ``timeout``."""
        return self._writer.flush(timeout)

    def close(self) -> None:
        """Stop the writer thread (tests)."""
        self._writer.close()

    def status(self) -> dict[str, Any]:
        """Counters of the log itself; no content.

        ``recorded`` counts decision lines (blocked calls) and ``results`` result lines.
        ``pending`` calls wait for their result; ``pending_evicted`` and
        ``pending_superseded`` left the table without one; ``results_unmatched`` counts
        blocked results that matched no waiting call when they arrived.
        ``last_emit_ms`` and ``max_emit_ms`` say how long the handlers of the Python
        logger took for a line, measured in the writer thread.
        """
        with self._lock:
            counters: dict[str, Any] = {
                "run": process_run_id(),
                "recorded": self._recorded,
                "results": self._results,
                "pending": len(self._pending),
                "pending_evicted": self._evicted,
                "pending_superseded": self._superseded,
                "results_unmatched": self._unmatched,
                "in_ring": len(self._lines),
                "lost": self._lost,
            }
        sink = self._writer
        counters.update(
            logger_emitted=sink.emitted,
            logger_dropped=sink.emit_dropped,
            logger_errors=sink.emit_errors,
            last_emit_ms=round(sink.last_emit_ms, 3),
            max_emit_ms=round(sink.max_emit_ms, 3),
            file=sink.has_file,
            file_written=sink.written,
            file_dropped=sink.dropped,
            file_errors=sink.errors,
            file_given_up=sink.given_up,
            file_stop_reason=sink.stop_reason,
        )
        return counters


class _Verdict(NamedTuple):
    """A block: the text for the model, the reason code, and the platform when it was needed."""

    message: str
    reason: str
    platform: str | None = None
    # For a blocked send: whether its draft was saved (None: not known).
    draft_saved: bool | None = None


class _Notice(NamedTuple):
    """A turn whose final reply must hold the fixed text: a send was blocked in it."""

    draft_saved: bool | None
    turn_id: str
    cron: bool
    keys: tuple[tuple[str, str], ...]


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
        wall_clock: Callable[[], float] = time.time,
        max_log_entries: int = MAX_LOG_ENTRIES,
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
        # Turns in which a send was answered "blocked, draft offered" and whose final
        # reply has not been seen yet. Every key of a turn points at the same notice.
        self._notices: OrderedDict[tuple[str, str], _Notice] = OrderedDict()
        self._notices_noted = 0
        self._notices_used = 0
        # The guard log. The file is optional; a path that cannot be written loses the
        # file and nothing else.
        self.block_log = BlockLog(
            clock=clock,
            wall_clock=wall_clock,
            capacity=max_log_entries,
            path=log_file_from_env(self.environment()),
        )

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

    # ------------------------------------------------------- reply notice

    def note_blocked_send(
        self,
        session_id: object,
        turn_id: object = "",
        platform: object = "",
        draft_saved: bool | None = None,
    ) -> bool:
        """Remember that a send was answered ``blocked, draft offered`` in the running turn.

        Called by ``pre_tool_call`` and by the ``email_send`` handler for a send they
        blocked with that text, which happens only where a send may not be filed (the API
        server, a cron run, an unknown platform). ``transform_llm_output`` of the same turn
        then puts the fixed line into the final reply. Two blocked sends of one turn that
        differ in ``draft_saved`` leave it unknown. True when the turn was noted; a call
        without a session id and without a turn id cannot be tied to a turn and is not.
        Never raises.
        """
        try:
            key = _id(session_id)
            turn = _id(turn_id)
            if not key and not turn:
                return False
            saved = draft_saved if isinstance(draft_saved, bool) else None
            with self._lock:
                keys = self._turn_keys(key, turn) if key else [("", "id:" + turn)]
                for item in keys:
                    earlier = self._notices.get(item)
                    if earlier is None:
                        continue
                    if earlier.turn_id and turn and earlier.turn_id != turn:
                        # Left by an older turn whose final reply never came.
                        self._drop_notice(earlier)
                        continue
                    if earlier.draft_saved != saved:
                        saved = None
                    keys = list(dict.fromkeys([*earlier.keys, *keys]))
                    turn = turn or earlier.turn_id
                notice = _Notice(saved, turn, platform == "cron", tuple(keys))
                for item in keys:
                    self._notices[item] = notice
                    self._notices.move_to_end(item)
                while len(self._notices) > MAX_REPLY_NOTICES:
                    self._notices.popitem(last=False)
                self._notices_noted += 1
            return True
        except Exception:
            return False

    def _drop_notice(self, notice: _Notice) -> None:
        """Forget a notice under every key it has; the caller holds the lock."""
        for item in notice.keys:
            if self._notices.get(item) is notice:
                del self._notices[item]

    def _take_notice(self, session_id: object, turn_id: object) -> _Notice | None:
        """The notice of the running turn, removed: it is used once and never later."""
        key = _id(session_id)
        turn = _id(turn_id)
        if not key and not turn:
            return None
        with self._lock:
            found: _Notice | None = None
            for item in self._turn_keys(key, turn) if key else [("", "id:" + turn)]:
                notice = self._notices.get(item)
                if notice is None:
                    continue
                self._drop_notice(notice)
                if notice.turn_id and turn and notice.turn_id != turn:
                    # The notice of another turn: dropped, never shown.
                    continue
                if found is None:
                    found = notice
            if found is not None:
                self._notices_used += 1
            return found

    def notice_status(self) -> dict[str, int]:
        """Counters of the reply notice; no content."""
        with self._lock:
            return {
                "noted": self._notices_noted,
                "used": self._notices_used,
                "waiting": len({id(notice) for notice in self._notices.values()}),
            }

    def platform_for(self, session_id: str, *, touch: bool = True) -> str:
        """The platform of a session, or "" when it is not known for certain.

        Order: a cron run is "cron" whatever else is recorded; a missing session id is
        unknown; the platform recorded by ``pre_llm_call`` or ``on_session_start``; when
        nothing is recorded, the platform Hermes bound to the running context. When both
        are known and differ the answer is "" (unknown), which blocks a send.

        ``touch=False`` only looks: the session keeps its place in the eviction order
        (used for the guard log, which must not change what is remembered).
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
            if session is not None and touch:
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
                # A new turn: a notice of the turn before, whose final reply never came,
                # must not reach this turn's reply.
                stale = self._notices.get((_id(session_id), f"n:{session.turn}"))
                if stale is not None:
                    self._drop_notice(stale)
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
        tool_call_id: str = "",
        **kw: Any,
    ) -> dict[str, str] | None:
        """Block or let pass (hermes_cli/plugins.py:1907-1959). Never returns "approve".

        Hermes ignores a block without a text, so every block carries one. Every block
        writes its decision line to the guard log, with the clock readings of this entry
        and of the moment the answer was ready; ``post_tool_call`` adds the result line.
        ``tool_call_id`` is the id Hermes gives both hooks for one call
        (agent/inline_tool_executors.py:20-28).
        """
        stamp = self.stamp()
        name = tool_name.strip() if isinstance(tool_name, str) else ""
        try:
            verdict = self._decide(name, args, session_id, turn_id)
        except Exception:
            # An error in this hook must not open a gate.
            if name in FORBIDDEN_TOOLS:
                verdict = _Verdict(FORBIDDEN_MESSAGE, REASON_ERROR)
            elif name == SEND_TOOL:
                verdict = _Verdict(
                    blocked_send_text("", "No draft could be saved."),
                    REASON_ERROR,
                    draft_saved=False,
                )
            elif name in TAINT_GATED_TOOLS:
                verdict = _Verdict(TAINT_MESSAGE, REASON_ERROR)
            else:
                verdict = None
        if verdict is None or not verdict.message:
            return None
        directive = {"action": "block", "message": verdict.message}
        if name == SEND_TOOL and verdict.message.startswith(BLOCKED_DRAFT_TEXT):
            # The model was told "blocked, draft offered"; the final reply will say it too.
            self.note_blocked_send(
                session_id, turn_id, self._platform_of(verdict, session_id), verdict.draft_saved
            )
        self.log_block(
            stamp,
            KIND_HOOK,
            name,
            verdict.reason,
            session_id,
            verdict.platform,
            call_id=tool_call_id,
        )
        return directive

    def _platform_of(self, verdict: _Verdict, session_id: object) -> str:
        """The platform a verdict used, looked up when it used none. Never raises."""
        if verdict.platform is not None:
            return verdict.platform
        try:
            return self.platform_for(_id(session_id), touch=False)
        except Exception:
            return ""

    def stamp(self) -> BlockStamp:
        """The first reading for the guard log, taken at the entry of a call. Never raises."""
        try:
            return self.block_log.start()
        except Exception:
            return BlockStamp(time.monotonic(), time.time())

    def log_block(
        self,
        stamp: BlockStamp,
        kind: str,
        tool: str,
        reason: str,
        session_id: object,
        platform: str | None = None,
        *,
        call_id: object = "",
    ) -> None:
        """Write the guard log of a blocked call. Never raises.

        A block by the hook (``KIND_HOOK``) writes its decision line here; its result
        line follows when ``post_tool_call`` reports the blocked result. A block by the
        handler writes both lines here: the handler has its answer and is about to
        return, so this moment is the time of its result.

        ``platform`` is the platform the decision used; None when it used none (a
        forbidden tool is refused everywhere), in which case it is looked up here for
        the line only.
        """
        try:
            if platform is None:
                platform = self.platform_for(_id(session_id), touch=False)
        except Exception:
            platform = ""
        try:
            by_hook = kind == KIND_HOOK
            ticket = self.block_log.record(
                stamp,
                kind=kind,
                tool=tool,
                platform=platform,
                reason=reason,
                session_id=session_id,
                call_id=call_id,
                expect_result=by_hook,
            )
            if ticket is not None and not by_hook:
                self.block_log.complete(ticket)
        except Exception:
            # The block is already decided; a line that cannot be written changes nothing.
            return

    def log_result(
        self, at: BlockStamp, tool: object, session_id: object, call_id: object = ""
    ) -> None:
        """Write the result line of a call this hook blocked. Never raises.

        ``at`` is the reading taken when Hermes reported the blocked tool result.
        """
        try:
            self.block_log.result(at, tool=tool, session_id=session_id, call_id=call_id)
        except Exception:
            return

    def _decide(self, name: str, args: Any, session_id: object, turn_id: object) -> _Verdict | None:
        if name in FORBIDDEN_TOOLS:
            return _Verdict(FORBIDDEN_MESSAGE, REASON_FORBIDDEN)
        if name not in TAINT_GATED_TOOLS:
            return None
        session = _id(session_id)
        tainted = self.is_tainted(session, _id(turn_id))
        if name != SEND_TOOL:
            return _Verdict(TAINT_MESSAGE, REASON_TAINT) if tainted else None
        platform = self.platform_for(session)
        if tainted:
            return _Verdict(tainted_send_text(platform), REASON_TAINT, platform, False)
        if decide_send(platform) == "file_request":
            return None
        blocker = self._send_blocker
        if blocker is not None:
            try:
                text = blocker(args if isinstance(args, Mapping) else {}, platform)
            except Exception:
                text = ""
            if isinstance(text, str) and text.startswith(BLOCKED_DRAFT_TEXT):
                saved = getattr(text, "draft_saved", None)
                return _Verdict(
                    str(text),
                    REASON_PLATFORM,
                    platform,
                    saved if isinstance(saved, bool) else None,
                )
        return _Verdict(
            blocked_send_text(
                platform, "No draft could be saved; the draft tool can save one on request."
            ),
            REASON_PLATFORM,
            platform,
            False,
        )

    def post_tool_call(
        self,
        tool_name: str = "",
        session_id: str = "",
        turn_id: str = "",
        status: str = "",
        tool_call_id: str = "",
        **kw: Any,
    ) -> None:
        """Mark the turn tainted after a tool that returns external text.

        Fires for blocked calls too, with status "blocked" and the tool result already
        built (agent/tool_executor.py:647-658, model_tools.py:954-957); a blocked tool
        returned nothing, so it taints nothing. For such a call the clocks are read
        first thing, and the guard log line of the block, if this hook made it, gets its
        result line. A failed call still taints: an error answer of these tools can
        hold external text.
        """
        if status == "blocked":
            self.log_result(self.stamp(), tool_name, session_id, tool_call_id)
            return
        try:
            if tool_name in UNTRUSTED_SOURCE_TOOLS:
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

    def transform_llm_output(
        self, response_text: str = "", session_id: str = "", turn_id: str = "", **kw: Any
    ) -> str | None:
        """Rewrite the final reply (agent/turn_finalizer.py:509-549): redaction and notice.

        Secret values are redacted. When a send was answered ``blocked, draft offered``
        in this turn (``note_blocked_send``) and the reply does not hold that text, one
        fixed line that starts with it is put before the reply; the reply itself is kept
        whole. The notice of a turn is used once: a second call, or a later turn, gets
        the redaction only. Returns the new text, or None when nothing changed.

        Hermes passes ``response_text``, ``session_id``, ``model``, ``platform`` and
        ``turn_id`` (agent/turn_finalizer.py:535-536) and does not call the hook for an
        empty reply (:530-531), in safe-worker mode (hermes_cli/plugins_dispatch.py:604-605)
        or for an interrupted turn (agent/turn_final_response.py:393).
        """
        try:
            notice = self._take_notice(session_id, turn_id)
        except Exception:
            notice = None
        if notice is None:
            return self._redacted_or_none(response_text)
        text = response_text if isinstance(response_text, str) else ""
        try:
            cleaned = self.redact(text) if text else ""
        except Exception:
            # Without the list of secrets nothing can be shown safely.
            cleaned = REDACTED
        if BLOCKED_DRAFT_TEXT in cleaned:
            return cleaned if cleaned != text else None
        try:
            return with_reply_notice(cleaned, reply_notice(notice.draft_saved), cron=notice.cron)
        except Exception:
            return f"{REPLY_NOTICE_PLAIN}\n\n{cleaned}"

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
