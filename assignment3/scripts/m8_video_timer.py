"""Timed 16-step video dry run: check T-VID-01 (M8; TEST_PLAN Section 15).

T-VID-01 runs the 16 steps of the video in order on the deployed frozen candidate, with the
real recording setup and a timer, in three rehearsals. This tool is the timer. It only times
the operator: it calls no system, no gcloud, no instance and no messaging service, so it has
no live mode and no ``--live`` flag.

Commands:

- ``plan``: the 16 steps with their budgets (645 s in all; hard limit 720 s), the planned
  start of each step and the pass rule. Deterministic text.
- ``run --rehearsal N`` (N is 1, 2 or 3): operator-paced. The operator presses Enter at the
  START of each step and once at the end of step 16; the tool reads the clock at each press.
  At any of these prompts the operator may instead type ``s`` (the web UI request of the
  current step was just sent: steps 4, 5, 7 and 9), ``a`` (the alert just arrived in
  Telegram) or ``q`` (stop the run); after ``s`` or ``a`` the same prompt comes back. Then
  the tool asks four yes/no questions and the alert arrival time (the planned alert time is
  asked first unless ``--planned-alert`` gives it), and computes the step durations, the
  overruns, the total and the pass rule of Section 15 and T-VID-01:

  - 16 of 16 steps complete, the total at most 720 s, step 10 ended within 30 minutes of the
    start of step 4 (it always is in one run, but it is computed), 0 secrets visible;
  - a step more than 30 s over its budget is flagged for investigation even when the total
    passes;
  - the alert arrived between the start of step 13 and the end of step 15 with no operator
    action, and within 150 s of the planned alert time.

  It writes one JSON-lines file through ``m8_common.Recorder``,
  ``.artifacts/m8/video/<UTC stamp>-rehearsal-<N>.jsonl``, and beside it
  ``<UTC stamp>-rehearsal-<N>-sends.json``, the sends file for
  ``scripts/m8_routing_log.py check`` (the send marks; null where none was typed).
  ``--replay-start TIME`` times a rehearsal from its recording instead: play the recording
  at normal speed and press Enter at each step start; every time is shifted so that the
  press of step 1 equals TIME (the desktop clock at the start of step 1 in the recording).
  ``--no-input`` attaches no operator: every step is recorded as skipped (for tests).
- ``summary --results DIR``: over the rehearsal files, the total and verdict of each
  rehearsal (the latest file of each number counts; earlier ones are listed as superseded),
  the alert offsets, and the T-VID-01 clause "3 of 3 rehearsals with the alert inside the
  window".
- ``alert-plan --slot TIME``: the times for the planted test meeting of step 14 (item 12 of
  the pre-recording checklist): from a watcher slot (the watcher polls at */5 on the wall
  clock), the measured delay from the slot to the alert in Telegram and the lead time, it
  prints the planned alert time, the recording start that puts the alert in the middle of
  the window, the meeting start, and the time before which the meeting must be created.

Times typed by the operator are RFC 3339 UTC times (``2026-11-16T18:09:40Z``) or a clock
time ``HH:MM[:SS]`` of the desktop clock in ``--tz`` (default America/Los_Angeles).

What it never does: call any system or service, store typed text (only the times it parsed
and the yes/no verdicts are recorded), or wait inside a loop: it blocks on the operator's
input and reads the clock.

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
from dataclasses import dataclass, field
from datetime import UTC, datetime, time, timedelta, tzinfo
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
REVIEW: str = common.REVIEW
SKIPPED: str = common.SKIPPED

DESCRIPTION = "Timed 16-step video dry run (T-VID-01, TEST_PLAN Section 15)."
SCHEMA = "a3-m8-video-timer/1"
CHECK = "T-VID-01 (TEST_PLAN Section 15)"
HARD_LIMIT_SECONDS = 720
INVESTIGATE_OVER_SECONDS = 30
STEP10_LIMIT_SECONDS = 30 * 60
ALERT_TOLERANCE_SECONDS = 150
REHEARSALS: tuple[int, ...] = (1, 2, 3)
DEFAULT_TZ = "America/Los_Angeles"
DEFAULT_OUT_DIR: Path = Path(common.DEFAULT_OUT_DIR) / "video"

MARK_SEND = "s"
MARK_ALERT = "a"
MARK_QUIT = "q"

# The watcher job polls every five minutes on fixed wall-clock minutes
# (src/a3_state/registration.py); a meeting alert fires at the first poll inside the lead
# window (start minus lead <= now < start; a3_assistant/watcher.py, default lead 30 min).
WATCHER_SLOT_MINUTES = 5
DEFAULT_LEAD_MINUTES = 30
MAX_LEAD_MINUTES = 12 * 60
DEFAULT_PHASE_SECONDS = 30.0
MAX_PHASE_SECONDS = 180.0
WINDOW_OPENS_BEFORE_SLOT = timedelta(minutes=1)
CREATE_BEFORE_SLOT = timedelta(minutes=15)
MEETING_LENGTH = timedelta(minutes=30)


@dataclass(frozen=True)
class Step:
    """One step of the table of TEST_PLAN Section 15 (backticks left out)."""

    number: int
    action: str
    visible: str
    budget: int


STEPS: tuple[Step, ...] = (
    Step(1, "Show the laptop Hardware UUID", "System Report, Hardware Overview", 20),
    Step(
        2,
        "Show the running Hermes version",
        "Startup log line or /health, never only a Dockerfile line",
        30,
    ),
    Step(3, "ollama list", "The configured Gemma 4 tag", 15),
    Step(4, "Web UI: What is 12 times 9?", "Full reply 108, from local Gemma", 60),
    Step(5, "Web UI: Explain step by step why the sky is blue.", "Full cloud reply", 90),
    Step(
        6,
        "Quit Ollama; run the handout curl line; wait",
        '"Ollama is off" and the health signal showing local down',
        50,
    ),
    Step(
        7,
        "Web UI: the confidential locker-code message",
        "A normal cloud answer, equal to the README policy",
        60,
    ),
    Step(8, "Start Ollama; ollama list; wait", "Health signal showing local up", 50),
    Step(9, "Web UI: the confidential back online message", "Full reply from local Gemma", 60),
    Step(
        10,
        "Run the routing log command",
        "Four requests, newest first: local, cloud, cloud (policy), local, with models and "
        "reasons and no message text",
        40,
    ),
    Step(11, "ollama ps", "Gemma model loaded", 10),
    Step(12, "Telegram desktop: Hi, what can you do?", "The reply", 30),
    Step(
        13,
        "Run the briefing job now with the T-PRO-12 operator command, never a chat prompt",
        "Briefing delivered in Telegram with real test-account content",
        45,
    ),
    Step(14, "Wait for the planted meeting alert", "Alert arriving unprompted", 30),
    Step(
        15,
        "Run the recap job now with the T-PRO-12 operator command",
        "Recap reflecting the requests of this recording (4 web UI turns, 1 Telegram turn, "
        "the alert and the briefing)",
        45,
    ),
    Step(16, "Stop, End Meeting, locate the MP4", "The converted file", 10),
)
PLANNED_TOTAL_SECONDS = sum(step.budget for step in STEPS)
ALERT_FIRST_STEP = 13
ALERT_LAST_STEP = 15
# The steps that send the 4 web UI requests, in the order of the routing log check: the
# steps of DEFAULT_REQUESTS in scripts/m8_routing_log.py (a test holds the two equal). The
# sends file of a run gives label, step and send time only; the check fills in the expected
# route, model and reason from its own defaults.
REQUEST_STEPS: tuple[int, ...] = (4, 5, 7, 9)
SENDS_SCHEMA = "a3-m8-routing-sends/1"


def planned_start(number: int) -> int:
    """Seconds from the start of step 1 to the planned start of step ``number``; 17 is the
    planned end of step 16."""
    return sum(step.budget for step in STEPS if step.number < number)


WINDOW_START_OFFSET = planned_start(ALERT_FIRST_STEP)
WINDOW_END_OFFSET = planned_start(ALERT_LAST_STEP + 1)
DEFAULT_TARGET_OFFSET = (WINDOW_START_OFFSET + WINDOW_END_OFFSET) / 2

QUESTIONS: tuple[tuple[str, str], ...] = (
    (
        "alert_window",
        "Did the alert arrive in Telegram between the start of step 13 and the end of "
        "step 15, with no operator action?",
    ),
    (
        "routes",
        "Were the routes of the four requests local, cloud, cloud, local in the routing log "
        "of step 10?",
    ),
    ("no_secrets", "Were 0 secrets visible on screen during the whole run?"),
    ("recap_counts", "Did the recap counts by channel equal the activity ledger?"),
)
CRITERIA: tuple[str, ...] = (
    "steps_complete_16_of_16",
    "total_at_most_720_s",
    "step10_within_30_min_of_step4",
    "alert_in_window",
    "alert_offset_within_150_s",
    "routes_local_cloud_cloud_local",
    "no_secrets_visible",
    "recap_counts_equal_activity_ledger",
)
COMPLETE = "complete"
INCOMPLETE = "incomplete"

CLOCK_TIME = re.compile(r"(\d{1,2}):(\d{2})(?::(\d{2}))?")
TIME_HINT = "UTC such as 2026-11-16T18:09:40Z, or HH:MM:SS of the desktop clock"


# --- time -----------------------------------------------------------------------------------


def load_zone(name: str) -> tzinfo | None:
    """The timezone of the desktop clock, or None when the system does not know the name."""
    if name == "UTC":
        return UTC
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return None


def parse_utc(text: str) -> datetime | None:
    """``m8_common.parse_utc`` with its type: an aware UTC datetime, or None."""
    value = common.parse_utc(text)
    return value if isinstance(value, datetime) else None


def combine(verdicts: Iterable[str]) -> str:
    """``m8_common.combine``: fail beats needs_review beats skipped beats pass."""
    return str(common.combine(list(verdicts)))


def utc_text(moment: datetime) -> str:
    """``2026-11-16T18:10:00Z``."""
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_operator_time(text: str, *, reference: datetime, zone: tzinfo | None) -> datetime | None:
    """A time the operator typed: an RFC 3339 time, or ``HH:MM[:SS]`` of the desktop clock in
    ``zone`` on the day (one before, the same or one after) nearest to ``reference``."""
    value = text.strip()
    moment = parse_utc(value)
    if moment is not None:
        return moment
    match = CLOCK_TIME.fullmatch(value)
    if match is None or zone is None:
        return None
    hour, minute, second = int(match.group(1)), int(match.group(2)), int(match.group(3) or 0)
    if hour > 23 or minute > 59 or second > 59:
        return None
    day = reference.astimezone(zone).date()
    wall = time(hour, minute, second)
    candidates = [
        datetime.combine(day + timedelta(days=shift), wall, tzinfo=zone) for shift in (-1, 0, 1)
    ]
    best = min(candidates, key=lambda candidate: abs((candidate - reference).total_seconds()))
    return best.astimezone(UTC)


def stamp_text(moment: datetime | None) -> str | None:
    """UTC time with milliseconds, ``2026-11-16T18:01:15.123Z``, or None."""
    if moment is None:
        return None
    value = moment.astimezone(UTC)
    return value.strftime("%Y-%m-%dT%H:%M:%S.") + f"{value.microsecond // 1000:03d}Z"


def show(moment: datetime, zone: tzinfo | None) -> str:
    """``2026-11-16T18:10:00Z (10:10:00 PST)``: UTC, then the desktop clock."""
    if zone is None:
        return utc_text(moment)
    return f"{utc_text(moment)} ({moment.astimezone(zone).strftime('%H:%M:%S %Z')})"


def clock_text(seconds: float) -> str:
    """``9:35`` for 575 s."""
    minutes, rest = divmod(int(round(seconds)), 60)
    return f"{minutes}:{rest:02d}"


def _seconds(later: datetime | None, earlier: datetime | None) -> float | None:
    if later is None or earlier is None:
        return None
    return (later - earlier).total_seconds()


def _rounded(value: float | None) -> float | None:
    return round(value, 1) if value is not None else None


# --- the plan -------------------------------------------------------------------------------


def plan_lines() -> list[str]:
    """What ``plan`` prints: the same text every time."""
    lines = [
        f"Timed 16-step video dry run: {CHECK}.",
        "Budgets are the proposals of Section 15, to confirm after rehearsal 1.",
        "",
        "Step  Starts  Budget  Action",
    ]
    for step in STEPS:
        start = clock_text(planned_start(step.number))
        lines.append(f"{step.number:>4}  {start:>6}  {step.budget:>4} s  {step.action}")
        lines.append(f"{'':>22}visible: {step.visible}")
    lines += [
        "",
        f"Total budget {PLANNED_TOTAL_SECONDS} s ({clock_text(PLANNED_TOTAL_SECONDS)}); hard "
        f"limit {HARD_LIMIT_SECONDS} s ({clock_text(HARD_LIMIT_SECONDS)}).",
        "Pass: 16 of 16 steps complete; total at most 720 s; step 10 within 30 minutes of "
        "step 4; 0 secrets visible.",
        f"A step that misses its budget by more than {INVESTIGATE_OVER_SECONDS} s is "
        "investigated before the freeze even when the total passes.",
        f"Alert window: start of step {ALERT_FIRST_STEP} ({clock_text(WINDOW_START_OFFSET)}) "
        f"to end of step {ALERT_LAST_STEP} ({clock_text(WINDOW_END_OFFSET)}); planned "
        f"arrival about {clock_text(DEFAULT_TARGET_OFFSET)} into the recording, within "
        f"{ALERT_TOLERANCE_SECONDS} s of the planned time (alert-plan computes it).",
        f"Web UI requests are sent in steps {', '.join(str(n) for n in REQUEST_STEPS)}.",
    ]
    return lines


# --- run: the presses -----------------------------------------------------------------------


class Operator:
    """The operator's input. After the end of input every answer is empty and ``closed`` is
    set, so that no prompt asks again for ever."""

    def __init__(self, input_fn: Callable[[str], str]) -> None:
        self._input_fn = input_fn
        self.closed = False

    def __call__(self, prompt: str) -> str:
        if self.closed:
            return ""
        try:
            return self._input_fn(prompt)
        except EOFError:
            self.closed = True
            return ""


class Stamper:
    """Reads the clock for a press or a mark. In replay mode every time is shifted so that
    the press of step 1 equals the given recording time; a mark before that press has none."""

    def __init__(self, clock: Any, replay_start: datetime | None) -> None:
        # ``clock`` is an ``m8_common.Clock``: only its ``now`` is used, never a pause.
        self._clock = clock
        self._replay_start = replay_start
        self._shift: timedelta | None = None if replay_start is not None else timedelta(0)

    def press(self, *, first: bool) -> datetime:
        now: datetime = self._clock.now()
        if first and self._replay_start is not None:
            self._shift = self._replay_start - now
        return now + (self._shift or timedelta(0))

    def mark(self) -> datetime | None:
        if self._shift is None:
            return None
        now: datetime = self._clock.now()
        return now + self._shift


@dataclass
class Timing:
    """The presses and marks of one run."""

    starts: dict[int, datetime] = field(default_factory=dict)
    end: datetime | None = None
    alert_mark: datetime | None = None
    send_marks: dict[int, datetime] = field(default_factory=dict)
    stopped_at: int | None = None


def step_prompt(step: Step) -> str:
    marks = f"{MARK_SEND} = request sent, {MARK_ALERT} = alert arrived, {MARK_QUIT} = stop"
    return (
        f"Step {step.number:>2}/{len(STEPS)} ({step.budget} s) {step.action}. "
        f"Enter at its START [{marks}]: "
    )


END_PROMPT = (
    f"End of step {len(STEPS)} (the MP4 is located). Enter [{MARK_SEND} = request sent, "
    f"{MARK_ALERT} = alert arrived, {MARK_QUIT} = stop]: "
)


def note_mark(mark: str, *, current: int, timing: Timing, stamper: Stamper, recorder: Any) -> None:
    """Record a send or alert mark during step ``current`` (0 before step 1)."""
    moment = stamper.mark()
    if moment is None:
        recorder.record("mark", summary="ignored: in replay mode marks count from step 1")
        return
    if mark == MARK_ALERT:
        timing.alert_mark = moment
        recorder.record(
            "mark",
            summary=f"alert arrived at {stamp_text(moment)}",
            mark="alert",
            step=current,
            utc=stamp_text(moment),
        )
        return
    if current in REQUEST_STEPS:
        timing.send_marks[current] = moment
        recorder.record(
            "mark",
            summary=f"request of step {current} sent at {stamp_text(moment)}",
            mark="send",
            step=current,
            utc=stamp_text(moment),
        )
        return
    recorder.record("mark", summary=f"ignored: step {current} sends no web UI request", mark="send")


def read_press(
    prompt: str,
    *,
    current: int,
    first: bool,
    timing: Timing,
    stamper: Stamper,
    operator: Operator,
    recorder: Any,
) -> datetime | None:
    """Block until the operator presses Enter (the clock is read then) or stops the run.
    A send or alert mark is recorded and the same prompt is asked again."""
    while True:
        answer = operator(prompt).strip().lower()
        if operator.closed or answer == MARK_QUIT:
            recorder.record("operator", summary="the operator stopped the run")
            return None
        if answer in (MARK_SEND, MARK_ALERT):
            note_mark(answer, current=current, timing=timing, stamper=stamper, recorder=recorder)
            continue
        return stamper.press(first=first)


def collect_presses(*, stamper: Stamper, operator: Operator, recorder: Any) -> Timing:
    """One press at the start of each step and one at the end of step 16."""
    timing = Timing()
    for step in STEPS:
        moment = read_press(
            step_prompt(step),
            current=step.number - 1,
            first=step.number == 1,
            timing=timing,
            stamper=stamper,
            operator=operator,
            recorder=recorder,
        )
        if moment is None:
            timing.stopped_at = step.number
            return timing
        timing.starts[step.number] = moment
        recorder.record(
            "press",
            summary=f"step {step.number} starts",
            step=step.number,
            utc=stamp_text(moment),
        )
    end = read_press(
        END_PROMPT,
        current=len(STEPS),
        first=False,
        timing=timing,
        stamper=stamper,
        operator=operator,
        recorder=recorder,
    )
    if end is None:
        timing.stopped_at = len(STEPS) + 1
        return timing
    timing.end = end
    recorder.record("press", summary=f"end of step {len(STEPS)}", utc=stamp_text(end))
    return timing


def ask_time(
    question: str,
    *,
    default: datetime | None,
    operator: Operator,
    recorder: Any,
    zone: tzinfo | None,
    reference: datetime,
) -> datetime | None:
    """A time from the operator; Enter keeps ``default``. Asks again after text that is not
    a time. Only the parsed time is recorded, never the typed text."""
    keep = f"Enter = {stamp_text(default)}" if default is not None else "Enter = none"
    while True:
        answer = operator(f"{question} [{TIME_HINT}; {keep}]: ").strip()
        if not answer:
            return default
        moment = parse_operator_time(answer, reference=reference, zone=zone)
        if moment is not None:
            recorder.record("operator", summary=f"{question}: {stamp_text(moment)}")
            return moment
        recorder.record("operator", summary=f"{question}: not a time, asked again")


# --- run: the verdict -----------------------------------------------------------------------


def judge(
    timing: Timing,
    answers: Mapping[str, str],
    *,
    rehearsal: int,
    planned: datetime | None,
    arrival: datetime | None,
    no_input: bool,
    replay: bool,
) -> dict[str, Any]:
    """Durations, overruns, total, the alert offset and the pass rule of one rehearsal."""
    rows: list[dict[str, Any]] = []
    for step in STEPS:
        start = timing.starts.get(step.number)
        finish = timing.starts.get(step.number + 1) if step.number < len(STEPS) else timing.end
        seconds = _seconds(finish, start)
        over = seconds - step.budget if seconds is not None else None
        if no_input:
            status = SKIPPED
        else:
            status = COMPLETE if seconds is not None else INCOMPLETE
        rows.append(
            {
                "step": step.number,
                "action": step.action,
                "budget_seconds": step.budget,
                "start_utc": stamp_text(start),
                "seconds": _rounded(seconds),
                "over_budget_seconds": _rounded(over),
                "investigate": over is not None and over > INVESTIGATE_OVER_SECONDS,
                "status": status,
            }
        )
    first = timing.starts.get(1)
    complete = sum(1 for row in rows if row["status"] == COMPLETE)
    total = _seconds(timing.end, first)
    step10_span = _seconds(timing.starts.get(11), timing.starts.get(4))
    window_start = timing.starts.get(ALERT_FIRST_STEP)
    window_end = timing.starts.get(ALERT_LAST_STEP + 1)
    in_window: bool | None = None
    if arrival is not None and window_start is not None and window_end is not None:
        in_window = window_start <= arrival <= window_end
    offset = _seconds(arrival, planned)
    if no_input:
        criteria = dict.fromkeys(CRITERIA, SKIPPED)
    else:
        window_verdicts = [answers["alert_window"]]
        if in_window is not None:
            window_verdicts.append(PASS if in_window else FAIL)
        if offset is None:
            offset_verdict = REVIEW
        else:
            within = abs(offset) <= ALERT_TOLERANCE_SECONDS
            offset_verdict = PASS if within else FAIL
        criteria = {
            "steps_complete_16_of_16": _verdict(complete == len(STEPS)),
            "total_at_most_720_s": _verdict(total is not None and total <= HARD_LIMIT_SECONDS),
            "step10_within_30_min_of_step4": _verdict(
                step10_span is not None and step10_span <= STEP10_LIMIT_SECONDS
            ),
            "alert_in_window": combine(window_verdicts),
            "alert_offset_within_150_s": offset_verdict,
            "routes_local_cloud_cloud_local": answers["routes"],
            "no_secrets_visible": answers["no_secrets"],
            "recap_counts_equal_activity_ledger": answers["recap_counts"],
        }
    return {
        "schema": SCHEMA,
        "check": CHECK,
        "rehearsal": rehearsal,
        "no_input": no_input,
        "replay": replay,
        "utc_start": stamp_text(first),
        "utc_end": stamp_text(timing.end),
        "stopped_at_step": timing.stopped_at,
        "steps": rows,
        "steps_complete": complete,
        "total_seconds": _rounded(total),
        "planned_total_seconds": PLANNED_TOTAL_SECONDS,
        "hard_limit_seconds": HARD_LIMIT_SECONDS,
        "investigate_steps": [row["step"] for row in rows if row["investigate"]],
        "step10_end_minus_step4_start_seconds": _rounded(step10_span),
        "alert": {
            "planned_utc": stamp_text(planned),
            "arrival_utc": stamp_text(arrival),
            "marked_utc": stamp_text(timing.alert_mark),
            "offset_seconds": _rounded(offset),
            "in_window_computed": in_window,
            "window_start_utc": stamp_text(window_start),
            "window_end_utc": stamp_text(window_end),
            "arrival_seconds_into_recording": _rounded(_seconds(arrival, first)),
            "step14_start_seconds_into_recording": _rounded(_seconds(timing.starts.get(14), first)),
        },
        "send_marks": {
            str(step): stamp_text(moment) for step, moment in sorted(timing.send_marks.items())
        },
        "answers": dict(answers),
        "criteria": criteria,
        "verdict": combine(criteria.values()),
    }


def _verdict(ok: bool) -> str:
    return PASS if ok else FAIL


def run_rehearsal(
    rehearsal: int,
    *,
    operator: Operator | None,
    clock: Any,
    recorder: Any,
    zone: tzinfo | None,
    planned: datetime | None,
    replay_start: datetime | None,
) -> tuple[dict[str, Any], Timing]:
    """One rehearsal: the presses, the questions and the verdict, all recorded."""
    recorder.record(
        "rehearsal_start",
        summary=f"rehearsal {rehearsal}, {CHECK}",
        rehearsal=rehearsal,
        budgets={str(step.number): step.budget for step in STEPS},
        no_input=operator is None,
        replay=replay_start is not None,
        planned_alert_utc=stamp_text(planned),
    )
    arrival: datetime | None = None
    if operator is None:
        for step in STEPS:
            recorder.record(
                "step",
                summary=f"step {step.number} skipped: no operator attached",
                step=step.number,
                status=SKIPPED,
            )
        timing = Timing()
        answers = {name: SKIPPED for name, _question in QUESTIONS}
    else:
        if planned is None:
            planned = ask_time(
                "Planned alert time (from alert-plan)",
                default=None,
                operator=operator,
                recorder=recorder,
                zone=zone,
                reference=clock.now(),
            )
        stamper = Stamper(clock, replay_start)
        timing = collect_presses(stamper=stamper, operator=operator, recorder=recorder)
        answers = {
            name: str(common.ask_operator(question, recorder=recorder, input_fn=operator))
            for name, question in QUESTIONS
        }
        arrival = ask_time(
            "Alert arrival time in Telegram",
            default=timing.alert_mark,
            operator=operator,
            recorder=recorder,
            zone=zone,
            reference=timing.starts.get(1) or clock.now(),
        )
    result = judge(
        timing,
        answers,
        rehearsal=rehearsal,
        planned=planned,
        arrival=arrival,
        no_input=operator is None,
        replay=replay_start is not None,
    )
    recorder.record(
        "rehearsal_result", summary=f"rehearsal {rehearsal}: {result['verdict']}", result=result
    )
    return result, timing


def result_lines(result: Mapping[str, Any]) -> list[str]:
    """A short report of one rehearsal for the terminal."""
    lines = [f"Rehearsal {result['rehearsal']}, {CHECK}: {result['verdict']}"]
    for row in result["steps"]:
        if row["seconds"] is None:
            lines.append(f"  step {row['step']:>2}: {row['status']}")
            continue
        flag = "  investigate (more than 30 s over)" if row["investigate"] else ""
        lines.append(
            f"  step {row['step']:>2}: {row['seconds']:6.1f} s of {row['budget_seconds']:>2} s "
            f"({row['over_budget_seconds']:+.1f}){flag}"
        )
    total = result["total_seconds"]
    total_text = "not complete" if total is None else f"{total:.1f} s"
    lines.append(
        f"  total: {total_text} (budget {PLANNED_TOTAL_SECONDS} s, limit {HARD_LIMIT_SECONDS} s)"
    )
    offset = result["alert"]["offset_seconds"]
    if offset is not None:
        lines.append(f"  alert offset from the planned time: {offset:+.1f} s")
    for name, verdict in result["criteria"].items():
        lines.append(f"  {name}: {verdict}")
    return lines


def sends_document(rehearsal: int, timing: Timing) -> dict[str, Any]:
    """The sends file of the routing log check from the send marks of this run: label, step
    and send time of each request (null without a send mark). The check adds the expected
    route, model and reason of each request from its own defaults."""
    requests = [
        {
            "label": f"request {position}",
            "step": step,
            "sent_utc": stamp_text(timing.send_marks.get(step)),
        }
        for position, step in enumerate(REQUEST_STEPS, start=1)
    ]
    return {
        "schema": SENDS_SCHEMA,
        "note": (
            f"Send marks of rehearsal {rehearsal} (scripts/m8_video_timer.py). A null sent_utc "
            "had no send mark: read the time from the desktop clock in the recording. Pass the "
            "exact cloud model ID to the check with --cloud-model."
        ),
        "requests": requests,
    }


def write_sends(path: Path, rehearsal: int, timing: Timing) -> None:
    document = sends_document(rehearsal, timing)
    path.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")


# --- summary --------------------------------------------------------------------------------


def load_results(folder: Path) -> tuple[list[dict[str, Any]], int]:
    """The rehearsal results of every ``*-rehearsal-*.jsonl`` file in name (time) order, and
    the number of files that could not be read."""
    found: list[dict[str, Any]] = []
    unreadable = 0
    for path in sorted(folder.glob("*-rehearsal-*.jsonl")):
        try:
            records = common.read_records(path)
        except (OSError, ValueError):
            unreadable += 1
            continue
        found.extend(
            record["result"]
            for record in records
            if record.get("kind") == "rehearsal_result" and isinstance(record.get("result"), dict)
        )
    return found, unreadable


def brief(result: Mapping[str, Any]) -> dict[str, Any]:
    criteria = result.get("criteria") if isinstance(result.get("criteria"), Mapping) else {}
    alert = result.get("alert") if isinstance(result.get("alert"), Mapping) else {}
    assert isinstance(criteria, Mapping) and isinstance(alert, Mapping)
    return {
        "rehearsal": result.get("rehearsal"),
        "recorded": True,
        "utc_start": result.get("utc_start"),
        "replay": result.get("replay"),
        "total_seconds": result.get("total_seconds"),
        "steps_complete": result.get("steps_complete"),
        "investigate_steps": result.get("investigate_steps"),
        "alert_offset_seconds": alert.get("offset_seconds"),
        "alert_seconds_into_recording": alert.get("arrival_seconds_into_recording"),
        "step14_start_seconds_into_recording": alert.get("step14_start_seconds_into_recording"),
        "alert_in_window": criteria.get("alert_in_window"),
        "alert_offset_within_150_s": criteria.get("alert_offset_within_150_s"),
        "verdict": result.get("verdict"),
    }


def summarize(results: Sequence[Mapping[str, Any]], unreadable: int = 0) -> dict[str, Any]:
    """T-VID-01 over the rehearsals: the latest result of each number 1 to 3 counts."""
    latest: dict[int, Mapping[str, Any]] = {}
    superseded: list[dict[str, Any]] = []
    ignored = 0
    for result in results:
        number = result.get("rehearsal")
        if result.get("no_input") or type(number) is not int or number not in REHEARSALS:
            ignored += 1
            continue
        if number in latest:
            superseded.append(brief(latest[number]))
        latest[number] = result
    rows = [
        brief(latest[number]) if number in latest else {"rehearsal": number, "recorded": False}
        for number in REHEARSALS
    ]
    inside = [
        row
        for row in rows
        if row.get("alert_in_window") == PASS and row.get("alert_offset_within_150_s") == PASS
    ]
    passed = [row for row in rows if row.get("verdict") == PASS]
    return {
        "schema": SCHEMA,
        "check": CHECK,
        "rehearsals": rows,
        "superseded_runs": superseded,
        "ignored_runs": ignored,
        "unreadable_files": unreadable,
        "totals_seconds": [row.get("total_seconds") for row in rows],
        "alert_offsets_seconds": [row.get("alert_offset_seconds") for row in rows],
        "alert_clause": (
            f"{len(inside)} of {len(REHEARSALS)} rehearsals with the alert inside the window "
            f"and within {ALERT_TOLERANCE_SECONDS} s of the planned time"
        ),
        "alert_clause_verdict": _verdict(len(inside) == len(REHEARSALS)),
        "rehearsals_passed": f"{len(passed)} of {len(REHEARSALS)}",
        "verdict": _verdict(len(passed) == len(REHEARSALS)),
    }


# --- alert plan -----------------------------------------------------------------------------


def alert_plan(
    slot: datetime,
    *,
    phase_seconds: float = DEFAULT_PHASE_SECONDS,
    lead_minutes: int = DEFAULT_LEAD_MINUTES,
    target_offset: float = DEFAULT_TARGET_OFFSET,
) -> dict[str, datetime]:
    """The times of one recording whose alert comes from the watcher poll of ``slot``.

    The meeting's lead window opens 1 minute before the slot, so the poll of the slot is the
    first poll inside it while the poll 5 minutes earlier is still outside (for a delay from
    slot to poll under 4 minutes). The recording starts so that the planned alert lands
    ``target_offset`` seconds in (by default the middle of the window, step 13 to step 15).
    The meeting is created before the poll 15 minutes ahead of the slot, so that its "new
    event" notice comes before the recording and its key is known when the window opens.
    """
    planned = slot + timedelta(seconds=phase_seconds)
    start = planned - timedelta(seconds=target_offset)
    opens = slot - WINDOW_OPENS_BEFORE_SLOT
    meeting = opens + timedelta(minutes=lead_minutes)
    return {
        "slot": slot,
        "planned_alert": planned,
        "recording_start": start,
        "window_start": start + timedelta(seconds=WINDOW_START_OFFSET),
        "window_end": start + timedelta(seconds=WINDOW_END_OFFSET),
        "lead_window_opens": opens,
        "meeting_start": meeting,
        "meeting_end": meeting + MEETING_LENGTH,
        "create_before": slot - CREATE_BEFORE_SLOT,
        "poll_minus_10": slot - timedelta(minutes=10),
        "poll_minus_5": slot - timedelta(minutes=5),
    }


def alert_plan_lines(
    plan: Mapping[str, datetime],
    zone: tzinfo | None,
    *,
    phase_seconds: float,
    lead_minutes: int,
    target_offset: float,
) -> list[str]:
    def at(name: str) -> str:
        return show(plan[name], zone)

    return [
        f"Alert plan for step 14: {CHECK}, pre-recording checklist item 12.",
        f"Watcher slot of the alert:   {at('slot')} (the watcher polls at */5 on the wall clock)",
        f"Planned alert time:          {at('planned_alert')} (slot + {phase_seconds:g} s, "
        "the measured delay from slot to Telegram)",
        f"Recording start (step 1):    {at('recording_start')} (planned alert - "
        f"{target_offset:g} s)",
        f"Alert window (steps 13-15):  {at('window_start')} to {at('window_end')} (by the "
        "planned budgets)",
        f"Test meeting:                {at('meeting_start')} to {at('meeting_end')}; busy, not "
        "all-day, on the test calendar",
        f"Its lead window opens:       {at('lead_window_opens')} ({lead_minutes} min before the "
        "meeting, 1 min before the slot)",
        f"Create the meeting before:   {at('create_before')}; wait for its new-event notice in "
        "Telegram before the recording starts",
        f"Polls that stay silent:      {at('poll_minus_10')} and {at('poll_minus_5')}; the poll "
        f"of {at('slot')} sends the alert",
        "Give the planned alert time to the timer: run --planned-alert <time>.",
    ]


# --- command line ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=DESCRIPTION)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("plan", help="the 16 steps with their budgets")
    run = sub.add_parser("run", help="time one rehearsal (operator-paced)")
    run.add_argument("--rehearsal", type=int, required=True, help="1, 2 or 3")
    run.add_argument("--planned-alert", default="", help="planned alert time (from alert-plan)")
    run.add_argument("--replay-start", default="", help="time a recording: start of step 1")
    run.add_argument("--tz", default=DEFAULT_TZ, help="timezone of the desktop clock")
    run.add_argument("--no-input", action="store_true", help="no operator: every step skipped")
    run.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR))
    summary = sub.add_parser("summary", help="the T-VID-01 verdict over the rehearsals")
    summary.add_argument("--results", default=str(DEFAULT_OUT_DIR))
    plan = sub.add_parser("alert-plan", help="times of the test meeting for step 14")
    plan.add_argument(
        "--slot", required=True, help="watcher slot of the alert: a whole minute divisible by 5"
    )
    plan.add_argument(
        "--phase",
        type=float,
        default=DEFAULT_PHASE_SECONDS,
        help="seconds from the slot to the alert in Telegram (measured in the rehearsals)",
    )
    plan.add_argument(
        "--lead", type=int, default=DEFAULT_LEAD_MINUTES, help="alert lead time in minutes"
    )
    plan.add_argument(
        "--target-offset",
        type=float,
        default=DEFAULT_TARGET_OFFSET,
        help="seconds into the recording where the alert should land",
    )
    plan.add_argument("--tz", default=DEFAULT_TZ, help="timezone of the desktop clock")
    return parser


def run_alert_plan(
    args: argparse.Namespace, *, zone: tzinfo, clock: Any, out: Callable[[str], None]
) -> int:
    slot = parse_operator_time(args.slot, reference=clock.now(), zone=zone)
    if slot is None:
        out(f"--slot must be a time: {TIME_HINT}")
        return 2
    if slot.second or slot.microsecond or slot.minute % WATCHER_SLOT_MINUTES:
        out("--slot must be a watcher slot: a whole minute divisible by 5 (the watcher polls */5)")
        return 2
    if not 0 <= args.phase <= MAX_PHASE_SECONDS:
        out(f"--phase must be between 0 and {MAX_PHASE_SECONDS:g} seconds")
        return 2
    if not 1 <= args.lead <= MAX_LEAD_MINUTES:
        out(f"--lead must be between 1 and {MAX_LEAD_MINUTES} minutes")
        return 2
    if not 0 < args.target_offset < HARD_LIMIT_SECONDS:
        out(f"--target-offset must be between 0 and {HARD_LIMIT_SECONDS} seconds")
        return 2
    plan = alert_plan(
        slot, phase_seconds=args.phase, lead_minutes=args.lead, target_offset=args.target_offset
    )
    for line in alert_plan_lines(
        plan,
        zone,
        phase_seconds=args.phase,
        lead_minutes=args.lead,
        target_offset=args.target_offset,
    ):
        out(line)
    return 0


def run_command(
    args: argparse.Namespace,
    *,
    zone: tzinfo,
    env: Mapping[str, str],
    clock: Any,
    input_fn: Callable[[str], str] | None,
    echo: Callable[[str], None] | None,
    out: Callable[[str], None],
) -> int:
    if args.rehearsal not in REHEARSALS:
        out("--rehearsal must be 1, 2 or 3")
        return 2
    planned = None
    if args.planned_alert:
        planned = parse_operator_time(args.planned_alert, reference=clock.now(), zone=zone)
        if planned is None:
            out(f"--planned-alert must be a time: {TIME_HINT}")
            return 2
    replay_start = None
    if args.replay_start:
        replay_start = parse_operator_time(args.replay_start, reference=clock.now(), zone=zone)
        if replay_start is None:
            out(f"--replay-start must be a time: {TIME_HINT}")
            return 2
    out_dir = Path(args.out_dir)
    stamp = clock.now().strftime("%Y%m%dT%H%M%SZ")
    path = out_dir / f"{stamp}-rehearsal-{args.rehearsal}.jsonl"
    recorder = common.Recorder(path, clock=clock, secrets=common.secret_values(env), echo=echo)
    operator = None if args.no_input or input_fn is None else Operator(input_fn)
    result, timing = run_rehearsal(
        args.rehearsal,
        operator=operator,
        clock=clock,
        recorder=recorder,
        zone=zone,
        planned=planned,
        replay_start=replay_start,
    )
    for line in result_lines(result):
        out(line)
    out(f"Result: {path}")
    if operator is None:
        out("No operator attached: every step was skipped and nothing was timed.")
        return 0
    sends = out_dir / f"{stamp}-rehearsal-{args.rehearsal}-sends.json"
    write_sends(sends, args.rehearsal, timing)
    out(f"Sends file for scripts/m8_routing_log.py check: {sends}")
    return 0 if result["verdict"] == PASS else 1


def main(
    argv: Sequence[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    clock: Any = None,
    input_fn: Callable[[str], str] | None = input,
    echo: Callable[[str], None] | None = print,
) -> int:
    args = build_parser().parse_args(argv)
    env = dict(common.environment() if env is None else env)
    clock = clock or common.SystemClock()
    out = echo or (lambda _line: None)
    if args.command == "plan":
        for line in plan_lines():
            out(line)
        return 0
    if args.command == "summary":
        results, unreadable = load_results(Path(args.results))
        report = summarize(results, unreadable)
        out(json.dumps(report, indent=2, sort_keys=True))
        return 0 if report["verdict"] == PASS else 1
    zone = load_zone(args.tz.strip())
    if zone is None:
        out(f"unknown timezone {args.tz!r}: give an IANA name such as {DEFAULT_TZ}")
        return 2
    if args.command == "alert-plan":
        return run_alert_plan(args, zone=zone, clock=clock, out=out)
    return run_command(args, zone=zone, env=env, clock=clock, input_fn=input_fn, echo=echo, out=out)


if __name__ == "__main__":
    raise SystemExit(main())
