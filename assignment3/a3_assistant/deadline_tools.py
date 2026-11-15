"""Plugin tools backed by the deadline-radar skill.

The skill is self-contained and lives under ``skills/deadline-radar``. This adapter loads
its script by file path (no ``sys.path`` change) and exposes four tools. Every handler
returns ``ok()`` or ``fail()`` JSON and never raises: a missing script, a corrupt store or
an unwritable disk becomes a readable message, and the agent keeps running.

The tools give the skill the clock of the assistant (``tool_now``): the local time in
A3_TIMEZONE, the clock that the briefing, recap and watcher give it as well, so that a
chat answer and a proactive delivery agree on what is due today (T-SKILL-04). On its own
the skill would read DEADLINE_RADAR_TZ, then TZ, then UTC, and nothing in the deployment
sets either variable.
"""

from __future__ import annotations

import importlib.util
import os
import sys
import threading
from collections.abc import Callable, Mapping
from datetime import datetime
from pathlib import Path
from types import ModuleType
from typing import Any

from . import calendar_tools
from .common import BadArgument, SkillInfo, ToolSpec, fail, int_arg, ok, string_arg

SCRIPT_ENV = "DEADLINE_RADAR_SCRIPT"
# The skill's own fixed clock (its --now option as a variable), for tests and demonstrations.
NOW_ENV = "DEADLINE_RADAR_NOW"
_MODULE_NAME = "_a3_deadline_radar_skill"
_SKILL_RELATIVE = Path("deadline-radar") / "scripts" / "deadline_radar.py"
_lock = threading.Lock()
_loaded: dict[str, ModuleType] = {}


def script_candidates() -> list[Path]:
    """Where the skill script may live: an explicit override, this repository, then the
    Hermes skills directory of an installed copy."""
    candidates: list[Path] = []
    override = os.environ.get(SCRIPT_ENV, "").strip()
    if override:
        candidates.append(Path(override).expanduser())
    repository = Path(__file__).resolve().parent.parent
    candidates.append(repository / "skills" / "deadline-radar" / "skills" / _SKILL_RELATIVE)
    hermes_home = os.environ.get("HERMES_HOME", "").strip()
    home = Path(hermes_home).expanduser() if hermes_home else Path.home() / ".hermes"
    candidates.append(home / "skills" / _SKILL_RELATIVE)
    candidates.append(home / "skills" / "productivity" / _SKILL_RELATIVE)
    return candidates


def load_skill_module() -> ModuleType:
    """Import the skill script by path, once per path. Raises on failure."""
    for candidate in script_candidates():
        if not candidate.is_file():
            continue
        key = str(candidate)
        with _lock:
            cached = _loaded.get(key)
            if cached is not None:
                return cached
            spec = importlib.util.spec_from_file_location(_MODULE_NAME, candidate)
            if spec is None or spec.loader is None:
                raise ImportError("the deadline-radar script could not be loaded")
            module = importlib.util.module_from_spec(spec)
            # Registered under a private name so dataclasses can resolve the module.
            sys.modules[_MODULE_NAME] = module
            # No bytecode cache: the skill directory must stay exactly as published.
            write_bytecode = sys.dont_write_bytecode
            sys.dont_write_bytecode = True
            try:
                spec.loader.exec_module(module)
            except BaseException:
                sys.modules.pop(_MODULE_NAME, None)
                raise
            finally:
                sys.dont_write_bytecode = write_bytecode
            _loaded[key] = module
            return module
    raise FileNotFoundError("the deadline-radar script was not found")


def tool_now(module: ModuleType) -> datetime:
    """The clock the tools give the skill: naive local time to the minute, as the skill
    works. The skill's fixed clock when DEADLINE_RADAR_NOW is set; otherwise the plugin's
    clock (``calendar_tools.current_time``) in A3_TIMEZONE
    (``calendar_tools.configured_timezone``), which is also the clock of the proactive jobs
    (``proactive.LiveSources.deadlines``)."""
    if os.environ.get(NOW_ENV, "").strip():
        clock: datetime = module.current_time()
        return clock
    zone = calendar_tools.configured_timezone()
    local = calendar_tools.current_time().astimezone(zone)
    return local.replace(tzinfo=None, second=0, microsecond=0)


def _guarded(action: Callable[[ModuleType, Mapping[str, Any]], str]) -> Callable[..., str]:
    """Wrap a tool body so that every failure becomes ``fail()`` JSON."""

    def handler(args: dict[str, Any], **kwargs: Any) -> str:
        try:
            module = load_skill_module()
        except Exception:
            return fail("skill_unavailable", "The deadline-radar skill is not available.")
        try:
            return action(module, args if isinstance(args, Mapping) else {})
        except Exception as exc:
            if isinstance(exc, module.DeadlineError):
                return fail(str(exc.code), str(exc.message))
            if isinstance(exc, OSError):
                return fail("store_unavailable", "The deadline store could not be read or written.")
            if isinstance(exc, BadArgument):
                # A refused argument (common.int_arg: a number that is not finite).
                return fail(exc.code, exc.message)
            return fail("internal_error", "The deadline tool failed unexpectedly.")

    return handler


def _hours(args: Mapping[str, Any]) -> float | None:
    """Estimated hours as a number, or None when absent. NaN reaches the skill's own check."""
    raw = args.get("hours")
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return float("nan")


def _add(module: ModuleType, args: Mapping[str, Any]) -> str:
    now = tool_now(module)
    item = module.add_deadline(
        module.resolve_store_path(),
        string_arg(args, "title", max_length=1000),
        string_arg(args, "due", max_length=40),
        course=string_arg(args, "course", max_length=200),
        notes=string_arg(args, "notes", max_length=4000),
        hours=_hours(args),
        now=now,
    )
    return ok(item=module.describe(item, now))


def _list(module: ModuleType, args: Mapping[str, Any]) -> str:
    items = module.list_deadlines(module.resolve_store_path(), tool_now(module))
    return ok(count=len(items), items=items)


def _due_soon(module: ModuleType, args: Mapping[str, Any]) -> str:
    days = int_arg(args, "days", default=3, low=0, high=365)
    now = tool_now(module)
    path = module.resolve_store_path()
    items = module.due_soon(path, now, days)
    summary = module.summarize(path, now, days=days)
    return ok(count=len(items), days=days, items=items, summary=summary["text"])


def _done(module: ModuleType, args: Mapping[str, Any]) -> str:
    now = tool_now(module)
    item = module.mark_done(module.resolve_store_path(), string_arg(args, "id", max_length=40), now)
    return ok(item=module.describe(item, now))


deadline_add = _guarded(_add)
deadline_list = _guarded(_list)
deadline_due_soon = _guarded(_due_soon)
deadline_done = _guarded(_done)

_NO_PARAMETERS: dict[str, Any] = {"type": "object", "properties": {}, "required": []}

SKILL = SkillInfo(
    name="deadline_radar",
    summary=(
        "Tracks assignment and project deadlines in a local JSON store and reports what is "
        "overdue, due today, or due soon."
    ),
    tools=(
        ToolSpec(
            name="deadline_add",
            description=(
                "Remember an assignment or project deadline. Use when the user states a due "
                "date. Returns the stored item with its id."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "What is due (max 200 chars)."},
                    "due": {
                        "type": "string",
                        "description": "Due date: YYYY-MM-DD or YYYY-MM-DDTHH:MM (local time).",
                    },
                    "course": {"type": "string", "description": "Optional course or label."},
                    "notes": {"type": "string", "description": "Optional notes."},
                    "hours": {"type": "number", "description": "Optional estimated hours."},
                },
                "required": ["title", "due"],
            },
            handler=deadline_add,
        ),
        ToolSpec(
            name="deadline_list",
            description="List every open deadline, soonest first, with days_left and urgency.",
            parameters=_NO_PARAMETERS,
            handler=deadline_list,
        ),
        ToolSpec(
            name="deadline_due_soon",
            description=(
                "List overdue deadlines and those due within the next N days (default 3), "
                "with a one-paragraph summary. Use for 'what is due soon' and for briefings."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "days": {"type": "integer", "description": "Window in days, 0 to 365."}
                },
                "required": [],
            },
            handler=deadline_due_soon,
        ),
        ToolSpec(
            name="deadline_done",
            description="Mark a deadline as done by its id (see deadline_list for ids).",
            parameters={
                "type": "object",
                "properties": {"id": {"type": "string", "description": "The deadline id."}},
                "required": ["id"],
            },
            handler=deadline_done,
        ),
    ),
)
