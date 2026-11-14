"""Hermes hook callbacks and the ``memory_sources`` tool of the a3_memory plugin.

Hermes tells a plugin the platform of a session in ``on_session_start`` and ``pre_llm_call``
but not in ``post_tool_call``. The callbacks here remember ``session id -> platform`` in a
bounded in-memory map, and ``post_tool_call`` uses it to write one ledger record per
successful write of the built-in ``memory`` tool.

Hermes calls ``post_tool_call`` with the arguments as the model emitted them, before its own
argument coercion, so ``write_ops`` repeats that coercion for ``operations`` (a JSON string,
a bare object, string-encoded items). A successful write from which no operation could be
derived is counted in ``unattributed`` and logged, never dropped silently.

The context block of ``pre_llm_call`` is appended to the user message by Hermes. It leaves out
every entry that the Hermes threat scanner (when it can be imported) or the built-in
conservative rule objects to; the ``memory_sources`` tool still lists those entries, as
Hermes keeps them visible in its live memory list.

Every callback accepts any arguments and never raises: a failure is counted, logged by type
name only, and the turn goes on. No message text, memory text or session id is logged.
"""

from __future__ import annotations

import enum
import importlib
import json
import logging
import os
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import sources

TOOL_NAME = "memory_sources"
TOOLSET = "a3_memory"
MEMORY_TOOL_NAME = "memory"
CONTEXT_ENV = "A3_MEMORY_SOURCES_CONTEXT"
MAX_SESSIONS = 512
MAX_TOOL_ENTRIES = 200
MAX_QUERY_CHARS = 200
HOOK_NAMES = ("on_session_start", "pre_llm_call", "post_tool_call")
SCANNER_MODULE = "tools.threat_patterns"
SCANNER_FUNCTION = "scan_for_threats"
SCANNER_SCOPE = "strict"

# A post_tool_call with one of these statuses did not write anything.
_FAILED_STATUSES = frozenset({"error", "blocked", "failed", "timeout", "cancelled", "denied"})

TOOL_DESCRIPTION = (
    "List where each saved memory entry was told: the platform (telegram, web_ui, cli or "
    "cron) and the date it was recorded. Use it to answer questions such as 'where did I "
    "tell you about X'. Pass an optional query to filter by words in the entry."
)
TOOL_PARAMETERS: dict[str, Any] = {
    "type": "object",
    "properties": {
        "query": {
            "type": "string",
            "description": "Optional words to look for in the saved entries (case-insensitive).",
        }
    },
    "required": [],
}

_logger = logging.getLogger("a3_memory")


def tool_schema() -> dict[str, Any]:
    return {"name": TOOL_NAME, "description": TOOL_DESCRIPTION, "parameters": TOOL_PARAMETERS}


def context_enabled(env: Mapping[str, str] | None = None) -> bool:
    """The live context block is on unless ``A3_MEMORY_SOURCES_CONTEXT`` says off."""
    source = os.environ if env is None else env
    value = str(source.get(CONTEXT_ENV, "")).strip().lower()
    return value not in {"off", "0", "false", "no"}


@dataclass
class _Session:
    platform_raw: str
    first_seen: float
    context_seen: bool = False


class SessionMap:
    """Bounded, thread-safe ``session id -> platform`` map (least recently used out first)."""

    def __init__(self, limit: int = MAX_SESSIONS) -> None:
        self._limit = max(1, limit)
        self._lock = threading.Lock()
        self._items: OrderedDict[str, _Session] = OrderedDict()

    def __len__(self) -> int:
        with self._lock:
            return len(self._items)

    def remember(
        self, session_id: str, platform_raw: str, now: float, *, context_turn: bool = False
    ) -> tuple[bool, float]:
        """Record what is known about a session.

        Returns ``(first_context_turn, first_seen)``: whether this is the first
        ``pre_llm_call`` seen for the session in this process, and when the session was
        first seen. An empty platform never replaces a known one.
        """
        with self._lock:
            item = self._items.get(session_id)
            if item is None:
                item = _Session(platform_raw=platform_raw, first_seen=now)
                self._items[session_id] = item
                while len(self._items) > self._limit:
                    self._items.popitem(last=False)
            else:
                if platform_raw:
                    item.platform_raw = platform_raw
                self._items.move_to_end(session_id)
            first_context_turn = context_turn and not item.context_seen
            if context_turn:
                item.context_seen = True
            return first_context_turn, item.first_seen

    def platform(self, session_id: str) -> str:
        """Platform remembered for a session id; a missing id never names a platform.

        Sessions that reach a callback without an id all share the empty key. Answering
        for it would hand the platform of one of them to a write of another.
        """
        if not session_id:
            return ""
        with self._lock:
            item = self._items.get(session_id)
            return item.platform_raw if item is not None else ""


def _as_text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _platform_text(value: object) -> str:
    """The platform a hook was given: a string, or an enum member whose value is one."""
    if isinstance(value, str):
        return str(value.value) if isinstance(value, enum.Enum) else value
    if isinstance(value, enum.Enum) and isinstance(value.value, str):
        return value.value
    return ""


def _parse_result(result: object) -> dict[str, Any] | None:
    if isinstance(result, (bytes, bytearray)):
        result = bytes(result).decode("utf-8", "replace")
    if isinstance(result, str):
        try:
            result = json.loads(result)
        except ValueError:
            return None
    return result if isinstance(result, dict) else None


def _indexed(result: Mapping[str, Any], key: str, index: int) -> str | None:
    """Value for a 1-based operation index in a batch result map (JSON keys are strings)."""
    table = result.get(key)
    if not isinstance(table, Mapping):
        return None
    value = table.get(str(index), table.get(index))
    return value if isinstance(value, str) and value.strip() else None


def _own(result: Mapping[str, Any], key: str) -> str | None:
    value = result.get(key)
    return value if isinstance(value, str) and value.strip() else None


def entry_screen() -> Callable[[str], bool]:
    """The check that decides whether an entry is left out of the context block.

    The Hermes scanner is looked up by name at call time, so the plugin never depends on
    Hermes at import time. Without it the conservative rule of ``sources`` decides alone;
    with it both must accept the entry. A scanner that raises counts as an objection.
    """
    scanner: Any = None
    try:
        scanner = getattr(importlib.import_module(SCANNER_MODULE), SCANNER_FUNCTION, None)
    except Exception:
        scanner = None
    if not callable(scanner):
        return sources.looks_like_instruction

    def screen(entry: str) -> bool:
        if sources.looks_like_instruction(entry):
            return True
        try:
            return bool(scanner(entry, scope=SCANNER_SCOPE))
        except Exception:
            return True

    return screen


def _operation_items(value: object) -> list[object]:
    """``operations`` as a list, coerced the way Hermes coerces it before running the tool.

    A JSON string is parsed, a bare object becomes a one-item list and a tuple a list.
    Anything else gives an empty list. Positions are kept: the tool result names patched and
    removed entries by the 1-based index in this list.
    """
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return []
    if isinstance(value, Mapping):
        return [value]
    if isinstance(value, (list, tuple)):
        return list(value)
    return []


def _operation(item: object) -> Mapping[Any, Any] | None:
    if isinstance(item, str):
        try:
            item = json.loads(item)
        except ValueError:
            return None
    return item if isinstance(item, Mapping) else None


def names_a_write(args: object) -> bool:
    """Whether the arguments of a ``memory`` call ask for an add, a patch or a remove."""
    if not isinstance(args, Mapping):
        return False
    try:
        if args.get("operations"):
            return True
    except Exception:
        return True
    action = args.get("action")
    return isinstance(action, str) and action in sources.ACTIONS


def write_ops(args: object, result: Mapping[str, Any]) -> list[sources.WriteOp]:
    """The writes of one successful ``memory`` tool call, in both argument shapes.

    Batch shape: ``{"target", "operations": [{"action", "content"?, "old_text"?}]}``; the
    result names patched and removed entries by 1-based operation index. Legacy shape:
    ``{"action", "target", "content"?, "old_text"?}`` with ``new_text`` as an alias of
    ``content``; the result names the one entry directly.

    ``operations`` is read after the coercion of ``_operation_items``. A value that is
    present but gives no usable operation yields no writes; the legacy fields are read only
    when ``operations`` is absent or empty.
    """
    if not isinstance(args, Mapping):
        return []
    target = args.get("target", "memory")
    if target is None:
        target = "memory"
    if target not in sources.TARGETS:
        return []
    emitted = args.get("operations")
    found: list[sources.WriteOp] = []
    if emitted:
        for index, item in enumerate(_operation_items(emitted), 1):
            operation = _operation(item)
            if operation is None:
                continue
            action = operation.get("action")
            content = _as_text(operation.get("content")) or _as_text(operation.get("new_text"))
            if action == "add":
                found.append(sources.WriteOp("add", target, entry=content, content=content))
            elif action == "patch":
                found.append(
                    sources.WriteOp(
                        "patch",
                        target,
                        entry=_indexed(result, "patched_entries_after", index),
                        previous=_indexed(result, "patched_entries", index),
                        content=content,
                    )
                )
            elif action == "remove":
                found.append(
                    sources.WriteOp(
                        "remove", target, previous=_indexed(result, "removed_entries", index)
                    )
                )
        return found
    action = args.get("action")
    content = _as_text(args.get("content")) or _as_text(args.get("new_text"))
    if action == "add":
        found.append(sources.WriteOp("add", target, entry=content, content=content))
    elif action == "patch":
        found.append(
            sources.WriteOp(
                "patch",
                target,
                entry=_own(result, "patched_entry_after"),
                previous=_own(result, "patched_entry_before"),
                content=content,
            )
        )
    elif action == "remove":
        found.append(sources.WriteOp("remove", target, previous=_own(result, "removed_entry")))
    return found


class MemoryHooks:
    """The callbacks registered with Hermes, bound to one plugin context."""

    def __init__(
        self,
        ctx: Any = None,
        *,
        home: Path | None = None,
        clock: Callable[[], float] = time.time,
        max_sessions: int = MAX_SESSIONS,
    ) -> None:
        self._ctx = ctx
        self._home = home
        self._clock = clock
        self.sessions = SessionMap(max_sessions)
        self._counter_lock = threading.Lock()
        self.failures = 0
        self.records_written = 0
        self.unattributed = 0

    def home(self) -> Path:
        return self._home if self._home is not None else sources.resolve_home()

    def _failed(self, where: str, exc: BaseException) -> None:
        with self._counter_lock:
            self.failures += 1
        try:
            _logger.warning("a3_memory %s failed: %s", where, type(exc).__name__)
        except Exception:
            pass

    def _unattributed(self) -> None:
        """A memory write succeeded but no operation could be read from its arguments."""
        with self._counter_lock:
            self.unattributed += 1
        try:
            _logger.warning(
                "a3_memory post_tool_call: a successful memory write has no source record "
                "(unattributed, the argument shape was not recognised)"
            )
        except Exception:
            pass

    # -- callbacks ---------------------------------------------------------------------

    def on_session_start(self, *args: Any, **kwargs: Any) -> None:
        try:
            self.sessions.remember(
                _as_text(kwargs.get("session_id")),
                _platform_text(kwargs.get("platform")),
                self._clock(),
            )
        except Exception as exc:
            self._failed("on_session_start", exc)
        return None

    def pre_llm_call(self, *args: Any, **kwargs: Any) -> str | None:
        try:
            first_turn, first_seen = self.sessions.remember(
                _as_text(kwargs.get("session_id")),
                _platform_text(kwargs.get("platform")),
                self._clock(),
                context_turn=True,
            )
            if not context_enabled():
                return None
            found = sources.lookup(self.home(), screen=entry_screen())
            rows = [row for row in found if row.known and not row.flagged]
            if not first_turn:
                rows = [
                    row for row in rows if (sources.parse_ts(row.recorded_utc) or 0.0) > first_seen
                ]
            return sources.format_context(rows)
        except Exception as exc:
            self._failed("pre_llm_call", exc)
            return None

    def post_tool_call(self, *args: Any, **kwargs: Any) -> None:
        try:
            if kwargs.get("tool_name") != MEMORY_TOOL_NAME:
                return None
            status = kwargs.get("status")
            if isinstance(status, str) and status.strip().lower() in _FAILED_STATUSES:
                return None
            result = _parse_result(kwargs.get("result"))
            if result is None or result.get("success") is not True or result.get("staged"):
                return None
            ops = write_ops(kwargs.get("args"), result)
            if not ops:
                if names_a_write(kwargs.get("args")):
                    self._unattributed()
                return None
            session_id = _as_text(kwargs.get("session_id"))
            written = sources.record_writes(
                self.home(),
                ops,
                platform_raw=self.platform_for(session_id),
                session_id=session_id,
                clock=self._clock,
            )
            with self._counter_lock:
                self.records_written += len(written)
        except Exception as exc:
            self._failed("post_tool_call", exc)
        return None

    def memory_sources(self, args: Any = None, **kwargs: Any) -> str:
        try:
            query = ""
            if isinstance(args, Mapping):
                query = _as_text(args.get("query")).strip()[:MAX_QUERY_CHARS]
            rows = sources.lookup(self.home(), query or None)
            payload: dict[str, Any] = {
                "ok": True,
                "entries": [row.to_json() for row in rows[:MAX_TOOL_ENTRIES]],
            }
            if len(rows) > MAX_TOOL_ENTRIES:
                payload["truncated"] = True
            return json.dumps(payload, ensure_ascii=True, sort_keys=True)
        except Exception as exc:
            self._failed("memory_sources", exc)
            return json.dumps(
                {
                    "ok": False,
                    "error": {
                        "code": "memory_sources_failed",
                        "message": "the memory source ledger could not be read",
                    },
                },
                ensure_ascii=True,
                sort_keys=True,
            )

    # -- platform resolution -----------------------------------------------------------

    def platform_for(self, session_id: str) -> str:
        """Raw platform of a session: the map, then the session surface, then cron."""
        known = self.sessions.platform(session_id)
        if known:
            return known
        surface = ""
        try:
            surface = _platform_text(self._ctx.session_surface()).strip()
        except Exception:
            surface = ""
        if not surface:
            try:
                if self._ctx.current_cron_execution() is not None:
                    surface = "cron"
            except Exception:
                surface = ""
        if surface and session_id:
            try:
                self.sessions.remember(session_id, surface, self._clock())
            except Exception:
                pass
        return surface

    def callbacks(self) -> tuple[tuple[str, Callable[..., Any]], ...]:
        return (
            ("on_session_start", self.on_session_start),
            ("pre_llm_call", self.pre_llm_call),
            ("post_tool_call", self.post_tool_call),
        )
