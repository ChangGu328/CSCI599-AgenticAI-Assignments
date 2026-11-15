# Adapted from Assignment3_local_Gemma_scripts.zip, Hermes/routing_log.sh (Brightspace, 2026-11-07) - the log filter and table columns follow the instructor's routing log command.
# ruff: noqa: E501 - only the attribution line above is long; its wording is fixed.
"""The routing log command of the README and of video step 10: check T-ROUTE-18 (M8).

The instructor's command (``Hermes/routing_log.sh`` in ``Assignment3_local_Gemma_scripts.zip``;
handout ``Assignment3_local_Gemma.pdf``, Part 3) reads the three routing log kinds
(``route_decision``, ``route_result``, ``model_call``) of the last 30 minutes, newest first,
at most 30 rows, as a table of time, kind, request id, target, served model, reason, success
and latency. This tool prints the adapted command, runs it once on request, and checks a
JSON export of the same lines offline against the clauses of T-ROUTE-18.

Adaptations required by T-ROUTE-18:

- The time column is printed in a stated timezone, given explicitly in the date projection
  (``timestamp.date("%H:%M:%S %Z", tz="America/Los_Angeles")``; ``--tz`` changes it), and
  ``%Z`` names the zone in every row. It must equal the timezone of the desktop clock in the
  recording; only the operator can check that.
- The columns are time, kind, requestId, source, target (the route), reason, servedModel,
  succeeded and latencyMs. No field that can hold message text is selected; the routing proxy
  logs none (``src/a3_router/logs.py``).
- ``--freshness=30m --order=desc`` and the row limit (default 30) stay as in the instructor's
  command. ``--quiet`` is added: read-only gcloud queries run with it (AGENTS.md).
- ``--exclude-background`` adds ``NOT jsonPayload.source="cron"``: T-ROUTE-18 asks for it when
  the measured line count of the 4 video requests exceeds 24. Heartbeat lines have their own
  kind (``heartbeat``) and are already left out by the kind filter.

Commands:

- ``command`` (the default): prints the single-line command for the README and the video,
  the same command on several lines, and the JSON export that ``check`` reads. DRY_RUN only;
  for the same options and environment it prints the same text every time.
- ``run --live --confirm routing-log``: runs the table command once through
  ``m8_common.Runner`` (read-only) and prints its output. Without ``--live`` it records the
  command it would run and runs nothing; ``DRY_RUN=1`` in the environment refuses a live run.
- ``check --export FILE --sends FILE``: offline check over a JSON export (``gcloud logging
  read ... --format=json``: entries with ``timestamp`` and ``jsonPayload``) and a sends file
  that lists the 4 video requests in order with their send times (``sends-template`` shows
  the format). Prints a JSON verdict with per-request findings and exits 0 on pass, 1 on fail,
  2 on unreadable input.
- ``sends-template``: prints an example sends file with synthetic times.

What it never does: change anything in the project, print or store a key, select message
text, or wait inside a loop. The project comes from ``--project`` or ``M8_PROJECT``; without
one, gcloud uses its default project. ``M8_LOG_FILTER`` (the scope filter of every M8 tool)
is put in front of the kind filter when it is set.

Standard library only. Runs under the system ``python3`` (3.13 or newer). See
``deploy/m8-video-dry-run.md``.
"""

from __future__ import annotations

import argparse
import importlib
import json
import re
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

_SCRIPTS = str(Path(__file__).resolve().parent)
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)
# The shared helpers of the M8 tools, loaded by a fixed name like scripts/m4_live_google.py
# loads its sibling (listed in TOOL_IMPORTS of tests/security/test_only_send_path.py), and
# typed as Any for that reason.
common: Any = importlib.import_module("m8_common")

# Typed copies of the shared verdict words (common is typed as Any).
PASS: str = common.PASS
FAIL: str = common.FAIL

DESCRIPTION = "The routing log command of the README and of video step 10 (T-ROUTE-18)."
SCHEMA = "a3-m8-routing-log-check/1"
SENDS_SCHEMA = "a3-m8-routing-sends/1"
CHECK = "T-ROUTE-18"
CONFIRM_TARGET = "routing-log"
SUBCOMMANDS = ("command", "run", "check", "sends-template")

KIND_DECISION = "route_decision"
KIND_RESULT = "route_result"
KIND_CALL = "model_call"
# The three routing kinds, in the order of the instructor's filter.
KINDS: tuple[str, ...] = (KIND_DECISION, KIND_RESULT, KIND_CALL)
# The columns after the time column. None of them can hold message text.
COLUMNS: tuple[str, ...] = (
    "kind",
    "requestId",
    "source",
    "target",
    "reason",
    "servedModel",
    "succeeded",
    "latencyMs",
)
# Field names that would hold message text. The routing proxy writes none of them; ``check``
# reports any that an export holds, by name only.
TEXT_FIELDS = frozenset(
    {
        "body",
        "completion",
        "content",
        "input",
        "instructions",
        "message",
        "messages",
        "output",
        "prompt",
        "query",
        "reply",
        "text",
    }
)

DEFAULT_TZ = "America/Los_Angeles"
TIME_FORMAT = "%H:%M:%S %Z"
FRESHNESS = "30m"
FRESHNESS_SECONDS = 30 * 60
ORDER = "desc"
DEFAULT_LIMIT = 30
MAX_LIMIT = 1000
EXPORT_LIMIT = 200
EXPORT_FORMAT = "json(timestamp,jsonPayload)"
QUERY_TIMEOUT_SECONDS = 120.0

# Background lines that --exclude-background leaves out (T-ROUTE-18 names source=cron).
BACKGROUND_SOURCE = "cron"
# Sources that are never one of the 4 video requests: cron jobs (labelled by the plugin, or
# by the session prefix rule) and helper calls such as title generation.
NON_USER_SOURCES = frozenset({"cron", "cli_or_cron", "auxiliary"})
SEND_WINDOW_SECONDS = 5.0
LINES_BEFORE_EXCLUSION = 24

GEMMA_TAG = "gemma4-a3:e2b-mlx"
LOCAL = "local"
CLOUD = "cloud"
PRIVACY_LOCAL_UNAVAILABLE = "privacy_sensitive_local_unavailable"

PROJECT_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9.:_-]*")
SAFE_ARGUMENT = re.compile(r"[A-Za-z0-9_./:=@%+,-]+")


@dataclass(frozen=True)
class DefaultRequest:
    """One of the 4 chat requests of the video (TEST_PLAN Section 15)."""

    label: str
    step: int
    target: str
    # The reason the criterion fixes; None when T-ROUTE-18 and T-VID-01 fix none.
    reason: str | None


DEFAULT_REQUESTS: tuple[DefaultRequest, ...] = (
    DefaultRequest("request 1", 4, LOCAL, None),
    DefaultRequest("request 2", 5, CLOUD, None),
    DefaultRequest("request 3", 7, CLOUD, PRIVACY_LOCAL_UNAVAILABLE),
    DefaultRequest("request 4", 9, LOCAL, None),
)
# Synthetic send times of ``sends-template``: seconds after a made-up recording start.
TEMPLATE_START = datetime(2026, 11, 16, 18, 0, 0, tzinfo=UTC)
TEMPLATE_OFFSETS: tuple[int, ...] = (75, 140, 280, 390)


class InputError(ValueError):
    """An export or a sends file that cannot be checked."""


def parse_utc(text: str) -> datetime | None:
    """``m8_common.parse_utc`` with its type: an aware UTC datetime, or None."""
    value = common.parse_utc(text)
    return value if isinstance(value, datetime) else None


def combine(verdicts: Iterable[str]) -> str:
    """``m8_common.combine``: fail beats needs_review beats skipped beats pass."""
    return str(common.combine(list(verdicts)))


# --- the command --------------------------------------------------------------------------


@dataclass(frozen=True)
class Options:
    """What the printed and the run command depend on."""

    project: str = ""
    tz: str = DEFAULT_TZ
    limit: int = DEFAULT_LIMIT
    exclude_background: bool = False
    scope: str = ""


def kind_filter() -> str:
    """The instructor's filter: the three routing kinds."""
    return " OR ".join(f'jsonPayload.kind="{kind}"' for kind in KINDS)


def log_filter(options: Options) -> str:
    """The kind filter, with the scope filter in front and the cron lines left out when asked.
    Without either it is exactly the instructor's filter."""
    kinds = kind_filter()
    if not options.exclude_background and not options.scope:
        return kinds
    parts = [f"({options.scope})"] if options.scope else []
    parts.append(f"({kinds})")
    if options.exclude_background:
        parts.append(f'NOT jsonPayload.source="{BACKGROUND_SOURCE}"')
    return " AND ".join(parts)


def table_format(tz: str) -> str:
    """The table projection: the time in ``tz`` (named by %Z in every row), then the columns."""
    time_column = f'timestamp.date("{TIME_FORMAT}", tz="{tz}")'
    columns = [time_column, *(f"jsonPayload.{name}" for name in COLUMNS)]
    return "table(" + ", ".join(columns) + ")"


def _project_flag(project: str) -> list[str]:
    return [f"--project={project}"] if project else []


def table_argv(options: Options) -> list[str]:
    """The routing log command of the README and of video step 10."""
    return [
        "gcloud",
        "logging",
        "read",
        log_filter(options),
        *_project_flag(options.project),
        f"--freshness={FRESHNESS}",
        f"--order={ORDER}",
        f"--limit={options.limit}",
        f"--format={table_format(options.tz)}",
        "--quiet",
    ]


def export_argv(options: Options) -> list[str]:
    """The same lines as JSON for ``check``: same filter, freshness and order, more rows."""
    return [
        "gcloud",
        "logging",
        "read",
        log_filter(options),
        *_project_flag(options.project),
        f"--freshness={FRESHNESS}",
        f"--order={ORDER}",
        f"--limit={max(EXPORT_LIMIT, options.limit)}",
        f"--format={EXPORT_FORMAT}",
        "--quiet",
    ]


def quote(text: str) -> str:
    """``text`` as one shell word: bare when it is safe, else in single quotes."""
    if text and SAFE_ARGUMENT.fullmatch(text):
        return text
    return "'" + text.replace("'", "'\\''") + "'"


def display_argument(part: str) -> str:
    """One argument as the instructor writes it: ``--format='table(...)'``, not
    ``'--format=table(...)'``."""
    if part.startswith("--") and "=" in part:
        name, value = part.split("=", 1)
        return f"{name}={quote(value)}"
    return quote(part)


def single_line(argv: Sequence[str]) -> str:
    return " ".join(display_argument(part) for part in argv)


def multi_line(argv: Sequence[str]) -> list[str]:
    """The command on several lines, like the instructor's script: the program, the filter,
    the plain flags, the format, then ``--quiet``."""
    head = " ".join(argv[:3])
    rest = [display_argument(part) for part in argv[4:]]
    late = [part for part in rest if part.startswith("--format=") or part == "--quiet"]
    plain = [part for part in rest if part not in late]
    rows = [head, "  " + display_argument(argv[3]), "  " + " ".join(plain)]
    rows += ["  " + part for part in late]
    return [row + " \\" for row in rows[:-1]] + [rows[-1]]


def command_text(options: Options) -> list[str]:
    """What ``command`` prints. It holds no time and no key, so it never changes for the
    same options."""
    table = table_argv(options)
    lines = [
        f"# Routing log command ({CHECK}), adapted from the instructor's Hermes/routing_log.sh.",
        f"# The time column is in {options.tz} (%Z names it in every row); it must equal the",
        "# timezone of the desktop clock in the recording. Heartbeat lines have their own kind",
        "# and are left out by the kind filter. No field that holds message text is selected.",
    ]
    if options.exclude_background:
        lines.append(
            f'# Lines of source "{BACKGROUND_SOURCE}" are left out (--exclude-background).'
        )
    else:
        lines.append(
            f"# If the 4 video requests take more than {LINES_BEFORE_EXCLUSION} lines, "
            "add --exclude-background."
        )
    if options.scope:
        lines.append(
            f"# The scope filter of {common.ENV_LOG_FILTER} is in front of the kind filter."
        )
    if not options.project:
        lines.append(
            "# No project given: gcloud uses its default project "
            f"(--project or {common.ENV_PROJECT})."
        )
    lines += [
        "",
        "# Single line, for the README and video step 10:",
        single_line(table),
        "",
        "# The same command on several lines:",
        *multi_line(table),
        "",
        "# JSON export of the same lines for the offline check (not shown in the video):",
        single_line(export_argv(options)),
    ]
    return lines


def valid_timezone(name: str) -> bool:
    """True for a timezone name that the system knows. gcloud prints UTC times without a word
    when it does not know the name, so an unknown name is refused before it gets there."""
    if name == "UTC":
        return True
    if not name or '"' in name:
        return False
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return False
    return True


def options_from(args: argparse.Namespace, env: Mapping[str, str]) -> tuple[Options, str]:
    """The options of ``command`` and ``run``, or a reason to refuse them."""
    project = (args.project or env.get(common.ENV_PROJECT) or "").strip()
    if project and not PROJECT_PATTERN.fullmatch(project):
        return Options(), "--project (or M8_PROJECT) must be a plain project id"
    tz = args.tz.strip()
    if not valid_timezone(tz):
        return Options(), f"unknown timezone {tz!r}: give an IANA name such as {DEFAULT_TZ}"
    if not 1 <= args.limit <= MAX_LIMIT:
        return Options(), f"--limit must be between 1 and {MAX_LIMIT}"
    scope = (env.get(common.ENV_LOG_FILTER) or "").strip()
    return Options(project, tz, args.limit, args.exclude_background, scope), ""


# --- run ----------------------------------------------------------------------------------


def run_table(
    options: Options,
    *,
    live: bool,
    confirm: str,
    out_dir: Path,
    env: Mapping[str, str],
    clock: Any,
    execute: Any,
    echo: Callable[[str], None] | None,
) -> int:
    """Run the table command once (read-only), or in DRY_RUN record what would run.
    ``clock`` is an ``m8_common.Clock`` and ``execute`` an ``m8_common.Executor`` or None."""
    out = echo or (lambda _line: None)
    refusal = str(common.live_refusal(live=live, confirm=confirm, target=CONFIRM_TARGET, env=env))
    if refusal:
        out(refusal)
        return 2
    stamp = clock.now().strftime("%Y%m%dT%H%M%SZ")
    path = out_dir / f"{stamp}-run.jsonl" if live else None
    recorder = common.Recorder(path, clock=clock, secrets=common.secret_values(env), echo=echo)
    runner = common.Runner(dry_run=not live, recorder=recorder, clock=clock, execute=execute)
    result = runner.run(
        table_argv(options),
        timeout=QUERY_TIMEOUT_SECONDS,
        purpose=f"routing log table ({CHECK})",
        mutating=False,
    )
    if result.dry_run:
        out(f"DRY_RUN: nothing was run. A live run needs --live --confirm {CONFIRM_TARGET}")
        return 0
    if result.stdout:
        out(result.stdout.rstrip("\n"))
    if not result.ok:
        out(f"gcloud exit {result.returncode}: {result.stderr[-400:].strip()}")
        return 1
    return 0


# --- check: reading the inputs ------------------------------------------------------------


@dataclass(frozen=True)
class Expected:
    """One video request as the sends file and the defaults describe it."""

    label: str
    step: int
    sent: datetime
    target: str
    served_model: str
    reason: str | None


@dataclass(frozen=True)
class Line:
    """One routing log line of the export. Holds no message text: only these fields."""

    index: int
    moment: datetime
    kind: str
    request_id: str
    source: str
    target: str
    reason: str
    served_model: str
    succeeded: bool | None
    text_fields: tuple[str, ...]

    def view(self) -> dict[str, Any]:
        return {
            "utc": stamp_text(self.moment),
            "kind": self.kind,
            "source": self.source,
            "target": self.target,
            "reason": self.reason,
            "servedModel": self.served_model,
            "succeeded": self.succeeded,
        }


def stamp_text(moment: datetime) -> str:
    """UTC time with milliseconds, ``2026-11-16T18:01:15.123Z``."""
    value = moment.astimezone(UTC)
    return value.strftime("%Y-%m-%dT%H:%M:%S.") + f"{value.microsecond // 1000:03d}Z"


def load_export(path: Path) -> list[dict[str, Any]]:
    """The entries of a ``gcloud logging read --format=json`` export."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise InputError(f"cannot read the export: {type(error).__name__}") from None
    except ValueError:
        raise InputError("the export is not JSON (gcloud logging read --format=json)") from None
    if not isinstance(data, list):
        raise InputError("the export is not a JSON list of log entries")
    return [item for item in data if isinstance(item, dict)]


def load_sends_file(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise InputError(f"cannot read the sends file: {type(error).__name__}") from None
    except ValueError:
        raise InputError("the sends file is not JSON (see sends-template)") from None


def load_sends(data: Any, *, local_model: str, cloud_model: str) -> list[Expected]:
    """The 4 video requests in order, with the defaults of DEFAULT_REQUESTS filled in.

    A request needs ``sent_utc``. ``expected_target`` defaults by position (local, cloud,
    cloud, local); a missing or null ``expected_served_model`` takes ``local_model`` or
    ``cloud_model`` by target; ``expected_reason`` defaults to the one T-VID-01 fixes for
    request 3, and an explicit null checks no reason.
    """
    items = data.get("requests") if isinstance(data, Mapping) else data
    if not isinstance(items, list) or len(items) != len(DEFAULT_REQUESTS):
        raise InputError(
            f"the sends file must list exactly {len(DEFAULT_REQUESTS)} requests, in the order "
            "they were sent (see sends-template)"
        )
    found: list[Expected] = []
    for position, (item, default) in enumerate(zip(items, DEFAULT_REQUESTS, strict=True), 1):
        if not isinstance(item, Mapping):
            raise InputError(f"request {position} is not a JSON object")
        sent = parse_utc(str(item.get("sent_utc") or ""))
        if sent is None:
            raise InputError(
                f"request {position}: sent_utc must be a UTC time such as 2026-11-16T18:01:15Z "
                "(read it from the desktop clock, or take the send mark of the video timer)"
            )
        target = str(item.get("expected_target") or default.target)
        if target not in (LOCAL, CLOUD):
            raise InputError(f"request {position}: expected_target must be local or cloud")
        model = str(item.get("expected_served_model") or "").strip()
        model = model or (local_model if target == LOCAL else cloud_model)
        if not model:
            raise InputError(
                f"request {position}: the exact {target} model ID is needed: pass "
                f"--{target}-model or set expected_served_model"
            )
        reason = item["expected_reason"] if "expected_reason" in item else default.reason
        if reason is not None and not isinstance(reason, str):
            raise InputError(f"request {position}: expected_reason must be a string or null")
        step = item.get("step")
        found.append(
            Expected(
                label=str(item.get("label") or default.label),
                step=step if type(step) is int else default.step,
                sent=sent,
                target=target,
                served_model=model,
                reason=reason or None,
            )
        )
    return found


def _text(payload: Mapping[str, Any], name: str) -> str:
    value = payload.get(name)
    return value if isinstance(value, str) else ""


def _payload(entry: Mapping[str, Any]) -> Mapping[str, Any]:
    value = entry.get("jsonPayload")
    return value if isinstance(value, Mapping) else {}


def parse_lines(entries: Sequence[Mapping[str, Any]]) -> tuple[list[Line], int, int]:
    """The routing lines of an export, the number without a readable time, and the number of
    entries of another kind (they are ignored, as the kind filter of the table ignores them)."""
    lines: list[Line] = []
    unreadable = 0
    other = 0
    for index, entry in enumerate(entries):
        payload = _payload(entry)
        kind = payload.get("kind")
        if kind not in KINDS:
            other += 1
            continue
        moment = parse_utc(str(entry.get("timestamp") or payload.get("ts") or ""))
        if moment is None:
            unreadable += 1
            continue
        succeeded = payload.get("succeeded")
        lines.append(
            Line(
                index=index,
                moment=moment,
                kind=str(kind),
                request_id=_text(payload, "requestId"),
                source=_text(payload, "source"),
                target=_text(payload, "target"),
                reason=_text(payload, "reason"),
                served_model=_text(payload, "servedModel"),
                succeeded=succeeded if isinstance(succeeded, bool) else None,
                text_fields=tuple(sorted(str(key) for key in payload if str(key) in TEXT_FIELDS)),
            )
        )
    return lines, unreadable, other


# --- check: the clauses -------------------------------------------------------------------


def _delta(line: Line, request: Expected) -> float:
    return (line.moment - request.sent).total_seconds()


def _verdict(ok: bool) -> str:
    return PASS if ok else FAIL


def judge_request(
    request: Expected, lines: Sequence[Line]
) -> tuple[dict[str, Any], list[int], datetime | None]:
    """The per-request clauses of T-ROUTE-18: the report, the export positions of the
    request's lines, and the time of its route_decision."""
    report: dict[str, Any] = {
        "label": request.label,
        "step": request.step,
        "sent_utc": stamp_text(request.sent),
        "expected": {
            "target": request.target,
            "servedModel": request.served_model,
            "reason": request.reason,
        },
    }
    checks: dict[str, str] = {}
    findings: list[str] = []
    decisions = [
        line for line in lines if line.kind == KIND_DECISION and line.source not in NON_USER_SOURCES
    ]
    near = [line for line in decisions if abs(_delta(line, request)) <= SEND_WINDOW_SECONDS]
    if not near:
        checks["one_route_decision_within_5_s"] = FAIL
        nearest = min(decisions, key=lambda line: abs(_delta(line, request)), default=None)
        if nearest is None:
            findings.append("no route_decision line of a user source in the export")
        else:
            findings.append(
                "no route_decision within 5 s of the send time; the nearest is "
                f"{_delta(nearest, request):+.1f} s from it"
            )
        report.update(
            request_id=None,
            decision_utc=None,
            decision_delay_seconds=None,
            lines=[],
            line_count=0,
            checks=checks,
            findings=findings,
            verdict=FAIL,
        )
        return report, [], None
    decision = min(near, key=lambda line: (abs(_delta(line, request)), line.index))
    checks["one_route_decision_within_5_s"] = _verdict(len(near) == 1)
    if len(near) > 1:
        findings.append(f"{len(near)} route_decision lines within 5 s of the send time")
    rid = decision.request_id
    same = [line for line in lines if rid and line.request_id == rid] or [decision]
    shared = [line for line in same if line.kind == KIND_DECISION]
    calls = [line for line in same if line.kind == KIND_CALL]
    results = [line for line in same if line.kind == KIND_RESULT]
    checks["request_id_present"] = _verdict(bool(rid))
    if not rid:
        findings.append("the route_decision has no requestId")
    checks["one_route_decision_per_request_id"] = _verdict(len(shared) == 1)
    if len(shared) != 1:
        findings.append(f"{len(shared)} route_decision lines share the requestId")
    checks["model_call_present"] = _verdict(bool(calls))
    if not calls:
        findings.append("no model_call line with the requestId")
    checks["one_route_result"] = _verdict(len(results) == 1)
    if len(results) != 1:
        findings.append(f"{len(results)} route_result lines with the requestId (1 expected)")
    answered = calls + results
    succeeded = bool(calls) and bool(results) and all(line.succeeded is True for line in answered)
    checks["succeeded_true"] = _verdict(succeeded)
    if not succeeded:
        seen = [line.succeeded for line in answered]
        findings.append(f"succeeded on the model_call and route_result lines: {seen}")
    served = bool(calls) and bool(results)
    served = served and all(line.served_model == request.served_model for line in answered)
    checks["served_model"] = _verdict(served)
    if not served:
        models = sorted({line.served_model for line in answered})
        findings.append(f"servedModel seen {models}; expected {request.served_model}")
    route = decision.target == request.target and bool(results)
    route = route and all(line.target == request.target for line in answered)
    checks["route"] = _verdict(route)
    if not route:
        targets = [decision.target, *(line.target for line in answered)]
        findings.append(f"targets seen {targets}; expected {request.target}")
    if request.reason is not None:
        reason = decision.reason == request.reason and bool(results)
        reason = reason and all(line.reason == request.reason for line in results)
        checks["reason"] = _verdict(reason)
        if not reason:
            reasons = [decision.reason, *(line.reason for line in results)]
            findings.append(f"reasons seen {reasons}; expected {request.reason}")
    last_call = max((line.moment for line in calls), default=decision.moment)
    ordered = all(decision.moment <= line.moment for line in calls)
    ordered = ordered and all(last_call <= line.moment for line in results)
    checks["time_order"] = _verdict(ordered)
    if not ordered:
        findings.append("the lines are not in the order route_decision, model_call, route_result")
    own = sorted({line.index: line for line in [decision, *same]}.values(), key=_by_time)
    report.update(
        request_id=rid or None,
        decision_utc=stamp_text(decision.moment),
        decision_delay_seconds=round(_delta(decision, request), 3),
        reason_seen=decision.reason,
        lines=[line.view() for line in own],
        line_count=len(own),
        checks=checks,
        findings=findings,
        verdict=combine(checks.values()),
    )
    return report, [line.index for line in own], decision.moment


def _by_time(line: Line) -> tuple[datetime, int]:
    return line.moment, line.index


def export_order(lines: Sequence[Line]) -> str:
    """``desc`` or ``asc`` when the export is sorted by time in that direction, else
    ``unordered``. A list of 0 or 1 lines counts as ``desc``."""
    moments = [line.moment for line in sorted(lines, key=lambda line: line.index)]
    if all(a >= b for a, b in pairwise(moments)):
        return "desc"
    if all(a <= b for a, b in pairwise(moments)):
        return "asc"
    return "unordered"


def fit_report(
    lines: Sequence[Line],
    request_indexes: set[int],
    *,
    limit: int,
    exclude_background: bool,
    as_of: datetime | None,
) -> dict[str, Any]:
    """Whether every line of the 4 requests is among the newest ``limit`` rows of the table,
    with the background lines of the export counted as the table counts them. Lines newer
    than ``as_of`` (when the table ran) were not in the table and are left out."""
    shown = [
        line
        for line in lines
        if not (exclude_background and line.source == BACKGROUND_SOURCE)
        and (as_of is None or line.moment <= as_of)
    ]
    shown.sort(key=lambda line: line.moment, reverse=True)
    ranks = {line.index: rank for rank, line in enumerate(shown, start=1)}
    found = [ranks[index] for index in request_indexes if index in ranks]
    oldest = max(found) if found else None
    background = sum(1 for line in shown[: oldest or 0] if line.index not in request_indexes)
    missing = len(request_indexes) - len(found)
    fits = bool(request_indexes) and missing == 0 and oldest is not None and oldest <= limit
    return {
        "request_lines": len(request_indexes),
        "rows_needed": oldest,
        "background_lines_among_them": background,
        "request_lines_not_in_view": missing,
        "limit": limit,
        "fits": fits,
    }


def operator_checks(tz: str) -> list[str]:
    """The clauses of T-ROUTE-18 that an export cannot show."""
    return [
        f"The time column is printed in {tz} (%Z names it in every row). It must equal the "
        "timezone of the desktop clock in the recording; the operator checks this.",
        "Logs Explorer shows these lines with a jsonPayload (structured, not a text payload).",
        "The table on screen shows no message text (only the selected columns).",
        "The README gives exactly the command that was run.",
    ]


def check_lines(
    entries: Sequence[Mapping[str, Any]],
    requests: Sequence[Expected],
    *,
    limit: int = DEFAULT_LIMIT,
    exclude_background: bool = False,
    as_of: datetime | None = None,
    tz: str = DEFAULT_TZ,
) -> dict[str, Any]:
    """The JSON verdict of ``check``: the per-request clauses, then the clauses over all lines
    (order, row limit, the cron exclusion above 24 lines, no message-text field, and the
    30-minute freshness when the time of the table is known)."""
    lines, unreadable, other = parse_lines(entries)
    judged = [judge_request(request, lines) for request in requests]
    reports = [report for report, _indexes, _moment in judged]
    request_indexes = {index for _report, indexes, _moment in judged for index in indexes}
    moments = [moment for _report, _indexes, moment in judged if moment is not None]
    matched = [report["request_id"] for report in reports if report["request_id"]]
    checks: dict[str, str] = {
        "requests": combine(report["verdict"] for report in reports),
        "distinct_requests": _verdict(len(set(matched)) == len(matched)),
    }
    sends_in_order = all(a.sent < b.sent for a, b in pairwise(requests))
    decisions_in_order = len(moments) == len(requests)
    decisions_in_order = decisions_in_order and all(a < b for a, b in pairwise(moments))
    checks["requests_in_order"] = _verdict(sends_in_order and decisions_in_order)
    order = export_order(lines)
    checks["export_in_time_order"] = _verdict(order != "unordered")
    text_fields = sorted({name for line in lines for name in line.text_fields})
    checks["no_message_text_fields"] = _verdict(not text_fields)
    fit = fit_report(
        lines, request_indexes, limit=limit, exclude_background=exclude_background, as_of=as_of
    )
    checks["fits_row_limit"] = _verdict(bool(fit["fits"]))
    over = len(request_indexes) > LINES_BEFORE_EXCLUSION
    checks["cron_excluded_when_over_24_lines"] = _verdict(exclude_background or not over)
    notes: list[str] = []
    if as_of is None:
        notes.append("freshness not checked: give --as-of, the UTC time the table command ran")
    else:
        oldest = as_of - timedelta(seconds=FRESHNESS_SECONDS)
        own = [line for line in lines if line.index in request_indexes]
        fresh = bool(own) and all(oldest <= line.moment <= as_of for line in own)
        checks["freshness_30m"] = _verdict(fresh)
    if over and exclude_background:
        notes.append(f"the 4 requests take more than {LINES_BEFORE_EXCLUSION} lines; cron excluded")
    if len(entries) >= EXPORT_LIMIT:
        notes.append(f"the export has {len(entries)} entries and may be cut at its limit")
    return {
        "schema": SCHEMA,
        "check": CHECK,
        "export": {
            "entries": len(entries),
            "routing_lines": len(lines),
            "unreadable_lines": unreadable,
            "other_kinds_ignored": other,
            "order": order,
        },
        "table": {
            "limit": limit,
            "exclude_background": exclude_background,
            "tz": tz,
            "freshness": FRESHNESS,
            "order": ORDER,
            "as_of_utc": stamp_text(as_of) if as_of is not None else None,
        },
        "requests": reports,
        "line_count": {**fit, "more_than_24": over},
        "message_text_fields": text_fields,
        "checks": checks,
        "notes": notes,
        "operator_checks": operator_checks(tz),
        "verdict": combine(checks.values()),
    }


def run_check(args: argparse.Namespace, out: Callable[[str], None]) -> int:
    tz = args.tz.strip()
    if not valid_timezone(tz):
        out(f"unknown timezone {tz!r}: give an IANA name such as {DEFAULT_TZ}")
        return 2
    if not 1 <= args.limit <= MAX_LIMIT:
        out(f"--limit must be between 1 and {MAX_LIMIT}")
        return 2
    as_of = None
    if args.as_of:
        as_of = parse_utc(args.as_of)
        if as_of is None:
            out("--as-of must be a UTC time such as 2026-11-16T18:07:30Z")
            return 2
    try:
        entries = load_export(Path(args.export))
        requests = load_sends(
            load_sends_file(Path(args.sends)),
            local_model=args.local_model.strip(),
            cloud_model=args.cloud_model.strip(),
        )
    except InputError as error:
        out(str(error))
        return 2
    report = check_lines(
        entries,
        requests,
        limit=args.limit,
        exclude_background=args.exclude_background,
        as_of=as_of,
        tz=tz,
    )
    text = json.dumps(report, indent=2, sort_keys=True)
    out(text)
    if args.out:
        path = Path(args.out)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text + "\n", encoding="utf-8")
    return 0 if report["verdict"] == PASS else 1


# --- the sends file -----------------------------------------------------------------------


def sends_document(
    times: Sequence[datetime | None],
    *,
    local_model: str = GEMMA_TAG,
    cloud_model: str = "",
    note: str = "",
) -> dict[str, Any]:
    """A sends file for ``check``: the 4 requests in order with their send times (null where
    a time is unknown, to be filled in from the recording)."""
    requests = []
    for default, moment in zip(DEFAULT_REQUESTS, times, strict=True):
        model = local_model if default.target == LOCAL else cloud_model
        requests.append(
            {
                "label": default.label,
                "step": default.step,
                "sent_utc": stamp_text(moment) if moment is not None else None,
                "expected_target": default.target,
                "expected_served_model": model or None,
                "expected_reason": default.reason,
            }
        )
    return {"schema": SENDS_SCHEMA, "note": note, "requests": requests}


def sends_template(*, local_model: str = GEMMA_TAG, cloud_model: str = "") -> dict[str, Any]:
    times = [TEMPLATE_START + timedelta(seconds=offset) for offset in TEMPLATE_OFFSETS]
    return sends_document(
        times,
        local_model=local_model,
        cloud_model=cloud_model,
        note=(
            "Synthetic example times, not a rehearsal. Replace each sent_utc with the UTC time "
            "the message was sent (desktop clock, or the send mark of scripts/m8_video_timer.py). "
            "A null expected_served_model takes --cloud-model or --local-model."
        ),
    )


# --- command line -------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=DESCRIPTION)
    sub = parser.add_subparsers(dest="command")
    scope = argparse.ArgumentParser(add_help=False)
    scope.add_argument("--project", default="", help="project id (default: M8_PROJECT)")
    table = argparse.ArgumentParser(add_help=False)
    table.add_argument("--tz", default=DEFAULT_TZ, help="timezone of the time column")
    table.add_argument("--limit", type=int, default=DEFAULT_LIMIT, help="row limit of the table")
    table.add_argument(
        "--exclude-background", action="store_true", help='add NOT jsonPayload.source="cron"'
    )
    sub.add_parser("command", parents=[scope, table], help="print the command (default)")
    run = sub.add_parser("run", parents=[scope, table], help="run the table command once")
    run.add_argument("--live", action="store_true", help="really run it (read-only)")
    run.add_argument("--confirm", default="", help=f"must be {CONFIRM_TARGET!r} for a live run")
    run.add_argument("--out-dir", default=str(common.DEFAULT_OUT_DIR / "routing-log"))
    check = sub.add_parser("check", parents=[table], help="check a JSON export offline")
    check.add_argument("--export", required=True, help="gcloud logging read --format=json output")
    check.add_argument("--sends", required=True, help="the send times of the 4 requests")
    check.add_argument("--cloud-model", default="", help="the exact cloud model ID")
    check.add_argument("--local-model", default=GEMMA_TAG, help="the configured Gemma tag")
    check.add_argument("--as-of", default="", help="UTC time the table command ran")
    check.add_argument("--out", default="", help="also write the verdict to this file")
    template = sub.add_parser("sends-template", help="print an example sends file")
    template.add_argument("--cloud-model", default="")
    template.add_argument("--local-model", default=GEMMA_TAG)
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    clock: Any = None,
    execute: Any = None,
    echo: Callable[[str], None] | None = print,
) -> int:
    """The command line. ``clock`` (an ``m8_common.Clock``) and ``execute`` (an
    ``m8_common.Executor``) are test doubles in the tests; by default the real ones."""
    raw = list(sys.argv[1:] if argv is None else argv)
    if not raw or raw[0] not in (*SUBCOMMANDS, "-h", "--help"):
        raw = ["command", *raw]
    args = build_parser().parse_args(raw)
    env = dict(common.environment() if env is None else env)
    clock = clock or common.SystemClock()
    out = echo or (lambda _line: None)
    if args.command == "sends-template":
        document = sends_template(local_model=args.local_model, cloud_model=args.cloud_model)
        out(json.dumps(document, indent=2))
        return 0
    if args.command == "check":
        return run_check(args, out)
    options, problem = options_from(args, env)
    if problem:
        out(problem)
        return 2
    if args.command == "command":
        for line in command_text(options):
            out(line)
        return 0
    return run_table(
        options,
        live=args.live,
        confirm=args.confirm,
        out_dir=Path(args.out_dir),
        env=env,
        clock=clock,
        execute=execute,
        echo=echo,
    )


if __name__ == "__main__":
    raise SystemExit(main())
