"""Running one candidate in two phases: its cases, then its sustained-rate measurement.

The command line runs the case phase of every candidate before any sustained-rate measurement, so
that the load of a measurement never reaches a case. Cases run one at a time, so a latency is the
provider's and not the harness's. Every request is built in the candidate's request style
(cases.RequestStyle). A case has at most max_attempts attempts. After a rejected, malformed or
halted reply (a refusal, a stop at max_tokens) the next attempt carries a note with the reason;
after a failure without an answer (server error, timeout, broken connection) the same request is
sent again after a pause.

A rate-limit answer (HTTP 429, and 529 from the Claude API) is neither an attempt nor a model
failure: the same request is sent again after the longer of the provider's Retry-After and an
exponential backoff, and every such answer is recorded. A case whose waits would pass the bound per
case is recorded as not measured because of rate limiting, and its case phase stops there; the
gate verdict then reads incomplete.

A billing stop (an answer that the account cannot pay for any further request, such as the Claude
API's spend-limit 429) is neither an attempt nor a model failure either, and nothing waits it out:
the phase stops at once with the reason, a measurement's workers send no further request, and the
command line then stops the whole run. The case phase decides the stop as soon as its answer ends the
request's wait, before anything about it is printed: it hands the lines that report it back in
CasePhase.report, for the caller to print once its records are kept, so that a print that fails (a
closed terminal, a dead pipe) cannot turn the billing stop into another stop.

A local error (providers: the client failed before any answer arrived, such as a closed client) is not a
measurement: it uses no attempt, is never charged, and ends the phase at once with status error and the
redacted reason, decided before anything about it is printed (its case's line goes back in
CasePhase.report). The case at which it came is not measured and the cases after it are not run, so the
gate verdict reads incomplete, never fail; a measurement's workers send no further request. The command
line goes on with the other candidates. An access error (providers.is_access_refusal: the provider refused
the key, its permission or the model, such as a key that is not valid or a model that does not exist) is
no measurement of the model either and ends the phase in exactly the same way: an error answer carries no
tokens, so it is never charged.

Before every request the spend meter must accept the request's worst-case cost, so a paid candidate
stops before it can pass its limit. An answer outside the client contract fails its attempt, never
the run. Every text the harness records is redacted and stripped of hidden reasoning, and the text
of an exception names no local path (keys.Redactor.describe).

A phase returns its records however it ends: complete, at a limit, interrupted, broken by an
exception, or cut short by an exit request (SystemExit or another BaseException that is neither an
Exception nor a KeyboardInterrupt), which the phase hands back in exit_request for the caller to
raise again once the records are kept. An interrupt is a KeyboardInterrupt: a Ctrl-C, or the
SignalInterrupt that the command line raises for SIGINT, SIGTERM and SIGHUP alike. An interrupted
phase records the signal in signum and names it in its error; a KeyboardInterrupt that no
SignalInterrupt names counts as SIGINT, as Python raises it for a Ctrl-C, unless a stop signal was
pending when it came (next paragraph).

The phases tell the runtime where an interrupt is safe (Runtime.checkpoint and Runtime.waiting): each
attempt calls checkpoint before it reserves or sends anything, and a request, a pause and the
measurement's wait for its workers run inside waiting. The command line raises its SignalInterrupt
only there, so that an interrupt never cuts short the bookkeeping between two waits, such as the
record of a case or the return of a phase's records. Until then a stop signal that came between two
waits is pending, and the event that sent it can break the phase first: a closed terminal fails
every print with EIO, and a Ctrl-C that also ended the reader of a pipe fails every print with
EPIPE. So a phase that catches anything, a failure, an exit request or an interrupt, first asks
Runtime.pending_signal for a stop signal that came before it and was not raised yet: when there is
one, the phase is interrupted by that signal, recorded exactly as if the signal had been raised
inside a wait, and an exit request among them still comes back in exit_request.
"""

import re
import signal
import threading
import time
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractContextManager, nullcontext, suppress
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Literal

from .budget import Rates, SpendMeter, failure_cost, reply_cost, worst_case_cost
from .cases import PORTABLE, Case, CaseFile, RequestStyle, ToolCase, build_request, feedback_text
from .config import Gate, RateLimits, SustainedRate
from .grading import Grader, Verdict
from .keys import Redactor
from .providers import DETAIL_LIMIT, ModelClient, ModelReply, ModelRequest, ProviderError, Usage, render

EXCERPT_LIMIT = 500
# Reasoning that a model writes into its visible text between think tags is removed before any text is recorded.
HIDDEN_REASONING = re.compile(r"<think>.*?(?:</think>|\Z)", re.DOTALL)
PhaseStatus = Literal[
    "complete", "stopped_at_cap", "stopped_rate_limited", "stopped_by_billing", "interrupted", "error"
]
# A case phase that ended so is followed by its sustained-rate measurement.
MEASURABLE: frozenset[PhaseStatus] = frozenset({"complete", "stopped_rate_limited"})
Log = Callable[[str], None]


def utc_now() -> datetime:
    return datetime.now(UTC)


def signal_name(signum: int) -> str:
    """The signal's name, such as SIGTERM, or "signal N" for a number that names no signal."""
    try:
        return signal.Signals(signum).name
    except ValueError:
        return f"signal {signum}"


class SignalInterrupt(KeyboardInterrupt):
    """The interrupt that a stop signal (SIGINT, SIGTERM or SIGHUP) raises while the command line runs.

    It is a KeyboardInterrupt, so every place that answers a Ctrl-C answers SIGTERM and SIGHUP in the
    same way; signum is the signal's number.
    """

    def __init__(self, signum: int) -> None:
        super().__init__(signal_name(signum))
        self.signum = signum


def interrupt_signal(interrupt: KeyboardInterrupt) -> int:
    """The signal that raised an interrupt: a SignalInterrupt names its own, any other KeyboardInterrupt is SIGINT."""
    return interrupt.signum if isinstance(interrupt, SignalInterrupt) else int(signal.SIGINT)


def no_checkpoint() -> None:
    """The default checkpoint: nothing to raise."""


def no_waiting() -> AbstractContextManager[None]:
    """The default block around a wait: it changes nothing."""
    return nullcontext()


def no_pending_signal() -> int | None:
    """The default answer to Runtime.pending_signal: no stop signal is pending."""
    return None


@dataclass(frozen=True)
class Runtime:
    """The clock, the pause and the wall time, injected so that tests never wait, and where an interrupt is safe.

    checkpoint is called before each attempt reserves or sends anything, and waiting gives the block around each
    wait of a phase in the main thread: a request, a pause, and the measurement's wait for its workers. The
    command line uses them to raise the interrupt of a stop signal only where it is safe. pending_signal is called
    where a phase catches a failure, an exit request or an interrupt: it returns the stop signal that came before and
    is still pending, and takes it as the run's stop, so that the phase records that signal's interrupt; None when
    none is. The defaults do nothing and return None.
    """

    monotonic: Callable[[], float] = time.perf_counter
    sleep: Callable[[float], None] = time.sleep
    now: Callable[[], datetime] = utc_now
    checkpoint: Callable[[], None] = no_checkpoint
    waiting: Callable[[], AbstractContextManager[object]] = no_waiting
    pending_signal: Callable[[], int | None] = no_pending_signal


def excerpt(text: object, redact: Redactor, limit: int = EXCERPT_LIMIT) -> str:
    """Text fit for a record: hidden reasoning removed, key values redacted, at most limit characters.

    A value that is not text, such as None or a JSON object from a reply outside the client
    contract, is rendered as text first.
    """
    visible = redact(HIDDEN_REASONING.sub("", render(text)))
    return visible if len(visible) <= limit else visible[: limit - 3] + "..."


def failure_excerpt(failure: BaseException, redact: Redactor, limit: int = EXCERPT_LIMIT) -> str:
    """An exception fit for a record: key values redacted, no local path (Redactor.describe), at most limit."""
    return excerpt(redact.describe(failure), redact, limit)


def _exit_request(failure: BaseException) -> BaseException | None:
    """failure when it asks the process to stop (SystemExit and the like), None for an ordinary exception or an
    interrupt."""
    return None if isinstance(failure, Exception | KeyboardInterrupt) else failure


def _milliseconds(seconds: float) -> float:
    return round(seconds * 1000, 1)


def _count(value: object) -> int | None:
    """A token count as the provider reported it, or None when it is not a count."""
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return None


@dataclass(frozen=True)
class ToolCallRecord:
    name: str
    arguments_excerpt: str


@dataclass(frozen=True)
class AttemptRecord:
    """One attempt. stop_details are the redacted stop_details of a reply that a refusal halted."""

    number: int
    latency_ms: float
    passed: bool
    outcome: str
    reason: str
    reply_received: bool
    finish_reason: str | None
    model_version: str | None
    tool_calls: tuple[ToolCallRecord, ...]
    output_excerpt: str | None
    input_tokens: int | None
    output_tokens: int | None
    reasoning_tokens: int | None
    usage_reported: bool
    cost_usd: float
    stop_details: dict[str, str | None] | None = None


@dataclass(frozen=True)
class RateLimitEvent:
    """One rate-limit answer. It used no attempt and counts as no model failure."""

    at_seconds: float  # from the start of the case, or of the sustained-rate measurement
    before_attempt: int | None  # the attempt it delayed; None in the sustained-rate measurement
    status: int | None
    retry_after_seconds: float | None  # the wait the provider asked for, when it said
    waited_seconds: float  # the pause that followed
    gave_up: bool  # the next pause would have passed the bound per case, so the case is not measured
    detail: str
    quota: tuple[str, ...]  # the quotas the answer named as exhausted


@dataclass(frozen=True)
class BillingStop:
    """An answer that the account cannot pay for any further request; it uses no attempt, and the run stops."""

    reason: str  # why, redacted: the cause first, then the provider's answer


@dataclass(frozen=True)
class LocalError:
    """A failure of the client before any answer arrived; it uses no attempt, costs nothing and ends the phase."""

    reason: str  # the client's exception, redacted and without local paths


@dataclass(frozen=True)
class AccessRefused:
    """An answer that refused the key, its permission or the model; it uses no attempt, costs nothing and ends the
    phase."""

    reason: str  # the provider's answer, redacted


# The failure kinds that end a phase at once and stop a measurement's workers: no further request is sent.
STOPPING_KINDS = frozenset({"billing_stop", "local_error", "access_error"})


@dataclass(frozen=True)
class CaseRecord:
    """One case. billing_stop is the reason when a billing stop answered its request, local_error the reason when a
    local error ended its request and access_error the reason when an access error answered it; each leaves it
    unmeasured."""

    case_id: str
    mode: str
    expected_tool: str | None
    passed: bool
    latency_ms: float
    attempts: tuple[AttemptRecord, ...]
    rate_limit_events: tuple[RateLimitEvent, ...]
    rate_limit_wait_seconds: float
    stopped_at_cap: bool
    not_measured_rate_limited: bool
    billing_stop: str | None = None
    local_error: str | None = None
    access_error: str | None = None

    @property
    def measured(self) -> bool:
        """Whether the case reached its own verdict: it passed, or it used every attempt it was allowed."""
        return (
            not self.stopped_at_cap
            and not self.not_measured_rate_limited
            and self.billing_stop is None
            and self.local_error is None
            and self.access_error is None
        )

    @property
    def expected_tool_called(self) -> bool | None:
        """For a tool case, whether the last reply's first call named the expected tool (a diagnostic only)."""
        if self.expected_tool is None:
            return None
        calls = self.attempts[-1].tool_calls if self.attempts else ()
        return bool(calls) and calls[0].name == self.expected_tool


ProbeEnd = Literal["window", "request_budget", "spend_limit", "billing_stop", "local_error", "access_error"]


@dataclass(frozen=True)
class RateRecord:
    """The sustained-rate measurement. completed counts only well-formed replies with a tool call or text.

    The measurement ends when its window ends or when its request budget (max_requests) is used up, whichever
    comes first, or earlier at the spend limit, at a billing stop, at a local error or at an access error;
    ended_by says which, and elapsed_seconds how long it actually ran, from its start until its last worker
    returned. Its rate is the usable replies completed inside the window per minute of the whole window, so its
    ceiling is max_requests per window: 40 usable replies, 20 per minute, with the shipped settings, however early
    the budget runs out. It meets its threshold only when it ended normally (window or request budget).

    failed counts the requests that ended without an answer (local errors and access errors included),
    rate-limit answers and billing stops apart; failures_by_kind counts every request that ended without an
    answer by its kind, rate-limit answers apart (they have rate_limited and rate_limit_events), and
    first_failure is the first of them, across all workers, by the time it was sent: its kind, when (seconds from
    the start) and its redacted reason. unusable counts the replies that arrived but do not count as completed;
    unusable_by_kind counts them by cause (_unusable_cause): the halt's outcome (refusal, max_tokens or
    unexpected_stop) for a reply that halted, malformed_reply for one whose client listed problems, and empty_reply
    for one with neither a tool call nor text; first_unusable is the first of them, across all workers, by the time
    it was sent: its kind, when and its redacted reason, such as the finish reason MAX_TOKENS of a reply that thought
    past the probe's output bound. billing_stop is the reason when a billing stop ended the measurement,
    local_error the reason when a local error did and access_error the reason when an access error did.
    """

    window_seconds: float
    concurrency: int
    threshold_rpm: float
    completed: int
    unusable: int
    late: int
    rate_limited: int
    failed: int
    input_tokens: int
    output_tokens: int
    stopped_at_cap: bool
    cost_usd: float
    rate_limit_events: tuple[RateLimitEvent, ...]
    billing_stop: str | None = None
    local_error: str | None = None
    failures_by_kind: dict[str, int] = field(default_factory=dict)
    first_failure: dict[str, str | float] | None = None
    elapsed_seconds: float = 0.0
    ended_by: ProbeEnd = "window"
    access_error: str | None = None
    unusable_by_kind: dict[str, int] = field(default_factory=dict)
    first_unusable: dict[str, str | float] | None = None

    @property
    def sustained_rpm(self) -> float:
        """Usable replies completed inside the window, per minute of the window."""
        return self.completed / (self.window_seconds / 60)

    @property
    def meets_threshold(self) -> bool:
        """Whether the rate reached the threshold in a measurement that ended normally (window or request budget)."""
        return (
            not self.stopped_at_cap
            and self.billing_stop is None
            and self.local_error is None
            and self.access_error is None
            and self.sustained_rpm >= self.threshold_rpm
        )

    @property
    def first_rate_limit_detail(self) -> str | None:
        return self.rate_limit_events[0].detail if self.rate_limit_events else None


@dataclass(frozen=True)
class CasePhase:
    """The case phase; exit_request is the exit request that cut it short, for the caller to raise again, and
    signum the signal that interrupted it.

    report holds the lines that report the billing stop, the local error or the access error that ended the phase,
    empty otherwise: each is decided before anything about it is printed, and the caller prints these lines, best
    effort, once the phase's records are kept, so that a print that fails cannot turn the stop into another one.
    """

    status: PhaseStatus
    error: str | None
    started_at: datetime
    finished_at: datetime
    cases: tuple[CaseRecord, ...]
    exit_request: BaseException | None = field(default=None, compare=False, repr=False)
    signum: int | None = None
    report: tuple[str, ...] = ()


@dataclass(frozen=True)
class ProbePhase:
    """The sustained-rate measurement; exit_request is the exit request that cut it short, to raise again, and
    signum the signal that interrupted it."""

    status: PhaseStatus
    error: str | None
    started_at: datetime
    finished_at: datetime
    rate: RateRecord | None
    exit_request: BaseException | None = field(default=None, compare=False, repr=False)
    signum: int | None = None


@dataclass(frozen=True)
class RunStop:
    """Why the command line stopped before every started candidate's phases had run.

    status is interrupted after an interrupt (SIGINT, SIGTERM or SIGHUP), also when something else
    arrived while the signal was pending, stopped_by_billing after a billing stop and error after any
    other exception or an exit request; reason says what stopped the run and where, the signal of an
    interrupt included, redacted and without local paths.
    """

    status: Literal["interrupted", "stopped_by_billing", "error"]
    reason: str


@dataclass(frozen=True)
class CandidateRun:
    """One candidate's phases; probe_phase is None when its sustained-rate measurement did not run.

    stop is why the command line stopped, when it stopped before this candidate's phases were done;
    it counts only for a case phase that a measurement should have followed and none did.
    """

    case_phase: CasePhase
    probe_phase: ProbePhase | None
    committed_usd: float
    pause_before_cases_seconds: float = 0.0
    pause_before_probe_seconds: float = 0.0
    stop: RunStop | None = None

    @property
    def cut_short_by(self) -> RunStop | None:
        """The stop that kept this candidate's sustained-rate measurement from running, if one did."""
        if self.probe_phase is None and self.case_phase.status in MEASURABLE:
            return self.stop
        return None

    @property
    def status(self) -> PhaseStatus:
        """The first phase that did not complete decides; a measurement that never ran means the run was cut short.

        A run cut short reads interrupted after an interrupt (also when something else arrived while its signal was
        pending), stopped_by_billing after a billing stop and error after any other exception or an exit request.
        """
        cases = self.case_phase.status
        if cases not in MEASURABLE:
            return cases
        if self.probe_phase is None:
            return "interrupted" if self.stop is None else self.stop.status
        if self.probe_phase.status != "complete":
            return self.probe_phase.status
        return cases

    @property
    def error(self) -> str | None:
        """The error of the phase that broke or, for a run cut short, the reason the command line stopped."""
        phase_error = self.case_phase.error or (self.probe_phase.error if self.probe_phase is not None else None)
        stop = self.cut_short_by
        return phase_error or (stop.reason if stop is not None else None)

    @property
    def billing_stop(self) -> str | None:
        """The reason when a billing stop ended one of this candidate's phases, or the run before its measurement."""
        if self.case_phase.status == "stopped_by_billing":
            return self.case_phase.error
        if self.probe_phase is not None and self.probe_phase.status == "stopped_by_billing":
            return self.probe_phase.error
        stop = self.cut_short_by
        return stop.reason if stop is not None and stop.status == "stopped_by_billing" else None

    @property
    def started_at(self) -> datetime:
        return self.case_phase.started_at

    @property
    def finished_at(self) -> datetime:
        return (self.probe_phase or self.case_phase).finished_at

    @property
    def cases(self) -> tuple[CaseRecord, ...]:
        return self.case_phase.cases

    @property
    def rate(self) -> RateRecord | None:
        return self.probe_phase.rate if self.probe_phase is not None else None

    @property
    def local_error(self) -> str | None:
        """The reason when a local error ended this candidate's case phase or its measurement, else None."""
        for case in self.cases:
            if case.local_error is not None:
                return case.local_error
        return self.rate.local_error if self.rate is not None else None

    @property
    def access_error(self) -> str | None:
        """The reason when an access error ended this candidate's case phase or its measurement, else None."""
        for case in self.cases:
            if case.access_error is not None:
                return case.access_error
        return self.rate.access_error if self.rate is not None else None


@dataclass(frozen=True)
class Session:
    """What one candidate's two phases share, its request style included."""

    client: ModelClient
    meter: SpendMeter
    rates: Rates
    redact: Redactor
    max_output_tokens: int
    log: Log
    style: RequestStyle = PORTABLE

    def worst_case(self, request: ModelRequest) -> float:
        return worst_case_cost(request, self.rates, self.max_output_tokens)


@dataclass
class _Tally:
    """What one worker of the sustained-rate measurement counted; only that worker writes it."""

    completed: int = 0
    unusable: int = 0
    late: int = 0
    rate_limited: int = 0
    failed: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    stopped_at_cap: bool = False
    cost_usd: float = 0.0
    events: list[RateLimitEvent] = field(default_factory=list)
    billing_stop: str | None = None
    billing_stop_at: float = 0.0  # when the request that met it was sent, from the start of the measurement
    local_error: str | None = None
    local_error_at: float = 0.0
    access_error: str | None = None
    access_error_at: float = 0.0
    failures: dict[str, int] = field(default_factory=dict)  # requests that ended without an answer, by kind
    first_failure: dict[str, str | float] | None = None
    unusable_kinds: dict[str, int] = field(default_factory=dict)  # replies that do not count as completed, by cause
    first_unusable: dict[str, str | float] | None = None
    finished_at: float = 0.0  # the monotonic time at which the worker returned

    def note_failure(self, kind: str, at_seconds: float, reason: str) -> None:
        """Count a request that ended without an answer (not a rate-limit answer), and keep the first one."""
        self.failures[kind] = self.failures.get(kind, 0) + 1
        if self.first_failure is None:
            self.first_failure = {"kind": kind, "at_seconds": round(at_seconds, 3), "reason": reason}

    def note_unusable(self, kind: str, at_seconds: float, reason: str) -> None:
        """Count a reply that arrived but does not count as completed, by its cause, and keep the first one."""
        self.unusable += 1
        self.unusable_kinds[kind] = self.unusable_kinds.get(kind, 0) + 1
        if self.first_unusable is None:
            self.first_unusable = {"kind": kind, "at_seconds": round(at_seconds, 3), "reason": reason}


class _WorkersStoppedError(Exception):
    """Internal to the sustained-rate measurement: what stopped its workers (caught) and the signal that it counts as
    (signum, None when it broke the measurement), decided as it arrived, before the measurement waited for the
    requests in flight. measure_sustained_rate catches it, so it never leaves the harness."""

    def __init__(self, caught: BaseException, signum: int | None) -> None:
        super().__init__(f"the sustained-rate measurement's workers were stopped by {type(caught).__name__}")
        self.caught = caught
        self.signum = signum


class _Tickets:
    """A thread-safe countdown of the requests that the measurement may still send.

    A rate-limit answer gives its ticket back: it carries no tokens and, as in the case phase, uses
    no attempt, so the requests that can be billed stay at most max_requests.
    """

    def __init__(self, count: int) -> None:
        self._left = count
        self._lock = threading.Lock()

    def take(self) -> bool:
        with self._lock:
            if self._left <= 0:
                return False
            self._left -= 1
            return True

    def give_back(self) -> None:
        with self._lock:
            self._left += 1

    def used_up(self) -> bool:
        with self._lock:
            return self._left <= 0


class Harness:
    def __init__(
        self,
        case_file: CaseFile,
        grader: Grader,
        gate: Gate,
        sustained: SustainedRate,
        rate_limits: RateLimits,
        runtime: Runtime,
    ) -> None:
        self._case_file = case_file
        self._grader = grader
        self._gate = gate
        self._sustained = sustained
        self._rate_limits = rate_limits
        self._runtime = runtime

    def run(
        self,
        client: ModelClient,
        *,
        meter: SpendMeter,
        rates: Rates,
        redact: Redactor,
        max_output_tokens: int,
        log: Log,
        style: RequestStyle = PORTABLE,
    ) -> CandidateRun:
        """Both phases back to back, for one candidate on its own; the command line interleaves candidates.

        The lines that report a billing stop or a local error of the case phase (CasePhase.report) are printed once
        it returns, best effort. An exit request that a phase hands back is raised again. The caller owns the client
        and closes it.
        """
        session = Session(client, meter, rates, redact, max_output_tokens, log, style)
        case_phase = self.run_cases(session)
        for line in case_phase.report:
            with suppress(Exception):  # the stop is decided: a line that cannot be printed changes nothing
                log(line)
        if case_phase.exit_request is not None:
            raise case_phase.exit_request
        probe_phase = self.measure_sustained_rate(session) if case_phase.status in MEASURABLE else None
        if probe_phase is not None and probe_phase.exit_request is not None:
            raise probe_phase.exit_request
        return CandidateRun(case_phase, probe_phase, meter.committed_usd())

    def _interrupting_signal(self, caught: BaseException) -> int | None:
        """The signal that interrupted a phase that caught this, or None when it broke the phase instead.

        A stop signal that came before it and was still pending interrupted the phase, whatever was caught
        (Runtime.pending_signal takes it): a print that the same closed terminal or dead pipe failed, any other
        exception, an exit request or an interrupt. Otherwise an interrupt names its own signal (interrupt_signal).
        """
        pending = self._runtime.pending_signal()
        if pending is not None:
            return pending
        return interrupt_signal(caught) if isinstance(caught, KeyboardInterrupt) else None

    def run_cases(self, session: Session) -> CasePhase:
        """Every case in order; the phase stops at the spend limit, at a case not measured for rate limiting, or at
        once at a billing stop, whose reason becomes the phase's error, or at a local error or an access error,
        which ends it with status error and the reason.

        A billing stop is decided as soon as its answer ends the request's wait, before anything about it is
        printed: the phase prints nothing more and hands the lines that report it (the stop's line and its case's
        line) back in report, for the caller to print once these records are kept. So a print that fails, as on a
        closed terminal or into a dead pipe, cannot turn the billing stop into an error or an interrupt. A local
        error and an access error are decided in the same way, and the case's line goes back in report too.

        Whatever ends the phase, it returns its records: an exception is reported as its error, an
        exit request also comes back in exit_request, and an interrupt is named in the error and kept in
        signum. Anything caught while a stop signal was pending counts as that signal's interrupt
        (_interrupting_signal), and an exit request among them still comes back in exit_request.
        """
        started = self._runtime.now()
        records: list[CaseRecord] = []
        status: PhaseStatus = "complete"
        error: str | None = None
        request: BaseException | None = None
        signum: int | None = None
        report: tuple[str, ...] = ()
        try:
            for case in self._case_file.cases:
                record = self._run_case(session, case)
                records.append(record)
                if record.billing_stop is not None:  # decided first; its lines go back to the caller to print
                    status, error = "stopped_by_billing", record.billing_stop
                    report = (_billing_line(record), _case_line(record))
                    break
                if record.local_error is not None:  # decided first, as a billing stop is; nothing was charged
                    status, error = "error", _local_error_reason("the case phase", record.local_error, record.case_id)
                    report = (_case_line(record),)
                    break
                if record.access_error is not None:  # decided first, as a local error is; nothing was charged
                    reason = _access_error_reason("the case phase", record.access_error, record.case_id)
                    status, error, report = "error", reason, (_case_line(record),)
                    break
                session.log(_case_line(record))
                if record.stopped_at_cap:
                    status = "stopped_at_cap"
                    break
                if record.not_measured_rate_limited:
                    status = "stopped_rate_limited"
                    break
        except BaseException as failure:  # keep the records of a phase that broke or was interrupted, and say why
            signum, request = self._interrupting_signal(failure), _exit_request(failure)
            if signum is None:
                status, error = "error", failure_excerpt(failure, session.redact)
            else:
                status, error = "interrupted", f"the case phase was interrupted by {signal_name(signum)}"
        return CasePhase(status, error, started, self._runtime.now(), tuple(records), request, signum, report)

    def measure_sustained_rate(self, session: Session) -> ProbePhase:
        """The sustained-rate measurement; a measurement that breaks is reported, never raised.

        An exit request that cut it short also comes back in exit_request, and an interrupt is named
        in the error and kept in signum. Anything caught while a stop signal was pending counts as that
        signal's interrupt (_interrupting_signal), and an exit request among them still comes back in
        exit_request. What stops the workers is decided as it arrives, before the measurement waits for
        the requests in flight (_WorkersStoppedError), since a signal during that wait came after it.

        It reads complete when it ended at the end of its window or when its request budget was used up (it need not
        run its whole window), stopped_at_cap at the spend limit, stopped_by_billing at a billing stop, and error at a
        local error or an access error (with the reason) or when it broke.
        """
        started = self._runtime.now()
        try:
            rate = self._measure(session)
        except BaseException as failure:  # report why the measurement broke or was interrupted; the case phase stays
            if isinstance(failure, _WorkersStoppedError):
                caught, signum = failure.caught, failure.signum
            else:
                caught, signum = failure, self._interrupting_signal(failure)
            request = _exit_request(caught)
            if signum is None:
                error = failure_excerpt(caught, session.redact)
                return ProbePhase("error", error, started, self._runtime.now(), None, request)
            error = f"the sustained-rate measurement was interrupted by {signal_name(signum)}"
            return ProbePhase("interrupted", error, started, self._runtime.now(), None, request, signum)
        if rate.billing_stop is not None:
            return ProbePhase("stopped_by_billing", rate.billing_stop, started, self._runtime.now(), rate)
        if rate.local_error is not None:
            error = _local_error_reason("the sustained-rate measurement", rate.local_error)
            return ProbePhase("error", error, started, self._runtime.now(), rate)
        if rate.access_error is not None:
            error = _access_error_reason("the sustained-rate measurement", rate.access_error)
            return ProbePhase("error", error, started, self._runtime.now(), rate)
        status: PhaseStatus = "stopped_at_cap" if rate.stopped_at_cap else "complete"
        return ProbePhase(status, None, started, self._runtime.now(), rate)

    def _run_case(self, session: Session, case: Case) -> CaseRecord:
        attempts: list[AttemptRecord] = []
        events: list[RateLimitEvent] = []
        note: str | None = None
        stopped_at_cap = False
        not_measured = False
        billing_stop: str | None = None
        local_error: str | None = None
        access_error: str | None = None
        waited = 0.0
        bound = self._rate_limits.max_wait_per_case_seconds
        started = self._runtime.monotonic()
        number = 1
        while number <= self._gate.max_attempts:
            self._runtime.checkpoint()  # an interrupt that came since the last wait stops here, before any reservation
            request = build_request(self._case_file, case, note, session.style)
            worst = session.worst_case(request)
            if not session.meter.reserve(worst):
                stopped_at_cap = True
                break
            result = self._attempt(session, case, request, number, worst, started)
            if isinstance(result, BillingStop):  # nothing printed: run_cases reports it once the stop is decided
                billing_stop = result.reason
                break
            if isinstance(result, LocalError):  # no attempt, no cost: run_cases ends the phase and reports it
                local_error = result.reason
                break
            if isinstance(result, AccessRefused):  # the same: no measurement of the model
                access_error = result.reason
                break
            if isinstance(result, RateLimitEvent):
                wait = self._rate_limit_wait(result.retry_after_seconds, len(events))
                if waited + wait > bound:
                    events.append(replace(result, gave_up=True))
                    session.log(
                        f"{case.id}: rate limited; waiting {wait:g} s more would pass the bound of {bound:g} s "
                        "per case, so the case is not measured"
                    )
                    not_measured = True
                    break
                events.append(replace(result, waited_seconds=wait))
                session.log(f"{case.id}: rate limited before attempt {number}, which stays unused; waiting {wait:g} s")
                with self._runtime.waiting():
                    self._runtime.sleep(wait)
                waited += wait
                continue
            attempts.append(result)
            if result.passed or number == self._gate.max_attempts:
                break
            if result.reply_received:
                note = feedback_text(result.reason)
            else:
                with self._runtime.waiting():
                    self._runtime.sleep(self._gate.retry_backoff_seconds)
            number += 1
        return CaseRecord(
            case_id=case.id,
            mode=case.mode,
            expected_tool=case.expected_tool if isinstance(case, ToolCase) else None,
            passed=any(attempt.passed for attempt in attempts),
            latency_ms=_milliseconds(self._runtime.monotonic() - started),
            attempts=tuple(attempts),
            rate_limit_events=tuple(events),
            rate_limit_wait_seconds=round(waited, 3),
            stopped_at_cap=stopped_at_cap,
            not_measured_rate_limited=not_measured,
            billing_stop=billing_stop,
            local_error=local_error,
            access_error=access_error,
        )

    def _rate_limit_wait(self, retry_after_seconds: float | None, earlier_answers: int) -> float:
        """The longer of the provider's Retry-After and the exponential backoff after the earlier answers."""
        limits = self._rate_limits
        backoff = min(limits.initial_backoff_seconds * 2.0 ** min(earlier_answers, 32), limits.max_backoff_seconds)
        return max(backoff, retry_after_seconds or 0.0)

    def _attempt(
        self, session: Session, case: Case, request: ModelRequest, number: int, worst: float, case_started: float
    ) -> AttemptRecord | RateLimitEvent | BillingStop | LocalError | AccessRefused:
        redact = session.redact
        started = self._runtime.monotonic()
        sent = False
        try:
            with self._runtime.waiting():
                sent = True
                reply = session.client.send(request)
        except ProviderError as failure:
            latency = _milliseconds(self._runtime.monotonic() - started)
            cost = failure_cost(failure.kind, worst)  # nothing for a billing stop, a local error or an access error
            session.meter.settle(worst, cost)
            if failure.kind == "billing_stop":
                return BillingStop(excerpt(failure.detail, redact, DETAIL_LIMIT))
            if failure.kind == "local_error":
                return LocalError(excerpt(failure.detail, redact, DETAIL_LIMIT))
            if failure.kind == "access_error":
                return AccessRefused(excerpt(failure.detail, redact, DETAIL_LIMIT))
            if failure.kind == "rate_limited":
                return _rate_limit_event(failure, started - case_started, number, redact)
            return AttemptRecord(
                number=number,
                latency_ms=latency,
                passed=False,
                outcome=failure.kind,
                reason=excerpt(failure.detail, redact),
                reply_received=False,
                finish_reason=None,
                model_version=None,
                tool_calls=(),
                output_excerpt=None,
                input_tokens=None,
                output_tokens=None,
                reasoning_tokens=None,
                usage_reported=False,
                cost_usd=cost,
            )
        except BaseException:
            if not sent:  # the interrupt came as the wait began, so the request was never sent: it costs nothing
                session.meter.settle(worst, 0.0)
            raise
        latency = _milliseconds(self._runtime.monotonic() - started)
        cost, reported = _reply_cost(reply, session.rates, worst)
        session.meter.settle(worst, cost)
        try:
            verdict = self._grader.grade(case, reply)
            return _reply_record(reply, verdict, number, latency, cost, reported, redact)
        except Exception as failure:  # an answer outside the client contract fails this attempt, never the run
            return AttemptRecord(
                number=number,
                latency_ms=latency,
                passed=False,
                outcome="malformed_reply",
                reason=excerpt(f"the reply could not be graded ({redact.describe(failure)})", redact),
                reply_received=True,
                finish_reason=None,
                model_version=None,
                tool_calls=(),
                output_excerpt=None,
                input_tokens=None,
                output_tokens=None,
                reasoning_tokens=None,
                usage_reported=reported,
                cost_usd=cost,
            )

    def _measure(self, session: Session) -> RateRecord:
        """Send the probe case from concurrency workers and count the usable replies inside the window.

        The workers stop when the window ends or when the request budget (max_requests) is used up, whichever
        comes first; a worker starts a request only before the window ends and while a request is left, so the
        measurement can end long before its window does (RateRecord.ended_by, elapsed_seconds). Every probe
        request asks for at most the probe's own max_output_tokens. A billing stop, a local error or an access
        error stops every worker (STOPPING_KINDS): none sends a further request, and the first reason is kept.
        Whatever the thread that
        submits the workers meets from the first submission on, an interrupt above all, stops every worker
        in the same way, and the signal it counts as is decided at once (_interrupting_signal); requests
        already in flight finish, and then it is raised again inside _WorkersStoppedError. The submissions and
        the wait for the workers run inside Runtime.waiting, where the command line lets an interrupt in.
        """
        settings = self._sustained
        probe = self._case_file.case(settings.probe_case_id)
        request = build_request(
            self._case_file, probe, style=session.style, max_output_tokens=settings.max_output_tokens
        )
        worst = session.worst_case(request)
        tickets = _Tickets(settings.max_requests)
        stop = threading.Event()
        session.log(f"sustained rate: {settings.concurrency} workers for {settings.window_seconds:g} s")
        start = self._runtime.monotonic()
        deadline = start + settings.window_seconds

        def pause(seconds: float) -> float:
            """Wait, but never past the end of the window; returns the pause taken."""
            taken = max(min(seconds, deadline - self._runtime.monotonic()), 0.0)
            self._runtime.sleep(taken)
            return taken

        def worker() -> _Tally:
            tally = _Tally()
            try:
                work(tally)
            finally:
                tally.finished_at = self._runtime.monotonic()
            return tally

        def work(tally: _Tally) -> None:
            while not stop.is_set() and self._runtime.monotonic() < deadline and tickets.take():
                if not session.meter.reserve(worst):
                    tally.stopped_at_cap = True
                    break
                if stop.is_set():  # another worker met a stopping failure while this one took its ticket
                    session.meter.settle(worst, 0.0)
                    break
                sent = self._runtime.monotonic()
                try:
                    reply = session.client.send(request)
                except ProviderError as failure:
                    if failure.kind in STOPPING_KINDS:
                        stop.set()  # first: from here on no worker starts another request
                    cost = failure_cost(failure.kind, worst)  # nothing for a billing stop, local or access error
                    session.meter.settle(worst, cost)
                    tally.cost_usd += cost
                    reason = excerpt(failure.detail, session.redact, DETAIL_LIMIT)
                    if failure.kind != "rate_limited":
                        tally.note_failure(failure.kind, sent - start, reason)
                    if failure.kind == "billing_stop":
                        tally.billing_stop = reason
                        tally.billing_stop_at = sent - start
                        break
                    if failure.kind == "local_error":
                        tally.failed += 1
                        tally.local_error = reason
                        tally.local_error_at = sent - start
                        break
                    if failure.kind == "access_error":
                        tally.failed += 1
                        tally.access_error = reason
                        tally.access_error_at = sent - start
                        break
                    if failure.kind == "rate_limited":
                        tally.rate_limited += 1
                        tickets.give_back()
                        event = _rate_limit_event(failure, sent - start, None, session.redact)
                        waited = pause(max(settings.backoff_seconds, failure.retry_after_seconds or 0.0))
                        tally.events.append(replace(event, waited_seconds=round(waited, 3)))
                    else:
                        tally.failed += 1
                        pause(settings.backoff_seconds)
                    continue
                cost, _ = _reply_cost(reply, session.rates, worst)
                session.meter.settle(worst, cost)
                tally.cost_usd += cost
                input_tokens, output_tokens = _reply_tokens(reply)
                tally.input_tokens += input_tokens
                tally.output_tokens += output_tokens
                cause = _unusable_cause(reply)
                if cause is not None:
                    kind, why = cause
                    tally.note_unusable(kind, sent - start, excerpt(why, session.redact, DETAIL_LIMIT))
                elif self._runtime.monotonic() <= deadline:
                    tally.completed += 1
                else:
                    tally.late += 1

        with ThreadPoolExecutor(max_workers=settings.concurrency) as pool:
            try:  # an interrupt can arrive while a worker is submitted, which waits for its thread to start
                with self._runtime.waiting():
                    futures = [pool.submit(worker) for _ in range(settings.concurrency)]
                    tallies = [future.result() for future in futures]
            except BaseException as failure:
                stop.set()  # first: from here on no worker starts another request
                # Decided now, as it arrives: leaving this block waits for the requests in flight, which can take
                # long, and a stop signal that comes during that wait came after it.
                raise _WorkersStoppedError(failure, self._interrupting_signal(failure)) from failure
        events = sorted((event for tally in tallies for event in tally.events), key=lambda event: event.at_seconds)
        stopped = sorted((tally for tally in tallies if tally.billing_stop), key=lambda tally: tally.billing_stop_at)
        broken = sorted((tally for tally in tallies if tally.local_error), key=lambda tally: tally.local_error_at)
        refused = sorted((tally for tally in tallies if tally.access_error), key=lambda tally: tally.access_error_at)
        failures = _merged_counts(tally.failures for tally in tallies)
        first = _earliest(tally.first_failure for tally in tallies)
        unusable_kinds = _merged_counts(tally.unusable_kinds for tally in tallies)
        first_unusable = _earliest(tally.first_unusable for tally in tallies)
        ended = max([tally.finished_at for tally in tallies] + [self._runtime.monotonic()])
        ended_by: ProbeEnd
        if stopped:
            ended_by = "billing_stop"
        elif broken:
            ended_by = "local_error"
        elif refused:
            ended_by = "access_error"
        elif any(tally.stopped_at_cap for tally in tallies):
            ended_by = "spend_limit"
        else:
            ended_by = "request_budget" if tickets.used_up() else "window"
        return RateRecord(
            window_seconds=settings.window_seconds,
            concurrency=settings.concurrency,
            threshold_rpm=settings.threshold_rpm,
            completed=sum(tally.completed for tally in tallies),
            unusable=sum(tally.unusable for tally in tallies),
            late=sum(tally.late for tally in tallies),
            rate_limited=sum(tally.rate_limited for tally in tallies),
            failed=sum(tally.failed for tally in tallies),
            input_tokens=sum(tally.input_tokens for tally in tallies),
            output_tokens=sum(tally.output_tokens for tally in tallies),
            stopped_at_cap=any(tally.stopped_at_cap for tally in tallies),
            cost_usd=sum(tally.cost_usd for tally in tallies),
            rate_limit_events=tuple(events),
            billing_stop=stopped[0].billing_stop if stopped else None,
            local_error=broken[0].local_error if broken else None,
            failures_by_kind=dict(sorted(failures.items())),
            first_failure=first,
            elapsed_seconds=round(max(ended - start, 0.0), 3),
            ended_by=ended_by,
            access_error=refused[0].access_error if refused else None,
            unusable_by_kind=unusable_kinds,
            first_unusable=first_unusable,
        )


def _merged_counts(counts: Iterable[dict[str, int]]) -> dict[str, int]:
    """The counts of every worker added up, by kind, in the order of the kinds' names."""
    merged: dict[str, int] = {}
    for items in counts:
        for kind, count in items.items():
            merged[kind] = merged.get(kind, 0) + count
    return dict(sorted(merged.items()))


def _earliest(firsts: Iterable[dict[str, str | float] | None]) -> dict[str, str | float] | None:
    """The first record of every worker that was sent earliest (its at_seconds), or None when no worker has one."""
    present = [first for first in firsts if first is not None]
    return min(present, key=lambda first: float(first["at_seconds"])) if present else None


def _limited(text: str) -> str:
    return text if len(text) <= EXCERPT_LIMIT else text[: EXCERPT_LIMIT - 3] + "..."


def _local_error_reason(phase: str, reason: str, case_id: str | None = None) -> str:
    """The error of a phase that a local error ended: it is no measurement, and nothing was charged for it."""
    where = f" at {case_id}" if case_id is not None else ""
    return _limited(f"a local error ended {phase}{where}; it is no measurement and was not charged: {reason}")


def _access_error_reason(phase: str, reason: str, case_id: str | None = None) -> str:
    """The error of a phase that an access error ended: the provider refused the key, its permission or the model, so
    it is no measurement of the model, and nothing was charged for it."""
    where = f" at {case_id}" if case_id is not None else ""
    return _limited(
        f"an access error ended {phase}{where}: the provider refused the key, its permission or the model, so it is "
        f"no measurement of the model and was not charged: {reason}"
    )


def _rate_limit_event(
    failure: ProviderError, at_seconds: float, before_attempt: int | None, redact: Redactor
) -> RateLimitEvent:
    return RateLimitEvent(
        at_seconds=round(at_seconds, 3),
        before_attempt=before_attempt,
        status=failure.status,
        retry_after_seconds=failure.retry_after_seconds,
        waited_seconds=0.0,
        gave_up=False,
        detail=excerpt(failure.detail, redact, DETAIL_LIMIT),
        quota=tuple(excerpt(name, redact) for name in failure.quota),
    )


def _reply_record(
    reply: ModelReply,
    verdict: Verdict,
    number: int,
    latency: float,
    cost: float,
    reported: bool,
    redact: Redactor,
) -> AttemptRecord:
    return AttemptRecord(
        number=number,
        latency_ms=latency,
        passed=verdict.passed,
        outcome=verdict.outcome,
        reason=excerpt(verdict.reason, redact),
        reply_received=True,
        finish_reason=None if reply.finish_reason is None else excerpt(reply.finish_reason, redact),
        model_version=None if reply.model_version is None else excerpt(reply.model_version, redact),
        tool_calls=tuple(
            ToolCallRecord(excerpt(call.name, redact), excerpt(call.arguments, redact)) for call in reply.tool_calls
        ),
        output_excerpt=None if reply.text is None else excerpt(reply.text, redact),
        input_tokens=_count(reply.usage.input_tokens),
        output_tokens=_count(reply.usage.output_tokens),
        reasoning_tokens=_count(reply.usage.reasoning_tokens),
        usage_reported=reported,
        cost_usd=cost,
        stop_details=_stop_details(reply, redact),
    )


def _stop_details(reply: ModelReply, redact: Redactor) -> dict[str, str | None] | None:
    """The stop_details of a halted reply, each value redacted and cut to the excerpt limit."""
    details = reply.halt.details if reply.halt is not None else None
    if details is None:
        return None
    return {str(name): None if value is None else excerpt(value, redact) for name, value in details.items()}


def _reply_cost(reply: ModelReply, rates: Rates, worst: float) -> tuple[float, bool]:
    """The cost of an answer; usage that is missing or not made of counts is charged at the bound."""
    try:
        usage = reply.usage
        written = _count(usage.cache_write_tokens)
        counted = Usage(_count(usage.input_tokens), _count(usage.output_tokens), None, written or 0)
    except AttributeError:  # a reply outside the client contract
        return worst, False
    if written is None:  # a cache-write count that is not a count leaves the price unknown
        return worst, False
    return reply_cost(counted, rates, worst)


def _reply_tokens(reply: ModelReply) -> tuple[int, int]:
    try:
        return _count(reply.usage.input_tokens) or 0, _count(reply.usage.output_tokens) or 0
    except AttributeError:  # a reply outside the client contract
        return 0, 0


def _unusable_cause(reply: ModelReply) -> tuple[str, str] | None:
    """Why a measurement reply does not count as completed, as its kind and its reason, or None when it does.

    A reply counts when it is well formed, not halted and holds a tool call or non-empty text. Otherwise its kind is
    malformed_reply when its client listed problems (or it is outside the client contract), the halt's outcome
    (refusal, max_tokens or unexpected_stop) when it halted, and empty_reply when it holds neither; the reason is the
    problems, the halt's reason (which names the finish or stop reason) or that it was empty, as the grader words
    them.
    """
    try:
        if reply.problems:
            return "malformed_reply", f"the reply is malformed: {'; '.join(reply.problems)}"
        if reply.halt is not None:
            return render(reply.halt.outcome), render(reply.halt.reason)
        if reply.tool_calls or (reply.text and reply.text.strip()):
            return None
        return "empty_reply", "the reply held no tool call and no text"
    except (AttributeError, TypeError):  # a reply outside the client contract
        return "malformed_reply", "the reply is outside the client contract"


def _billing_line(record: CaseRecord) -> str:
    """The line that reports the billing stop of a case: the attempt it kept from being sent follows the last one."""
    return (
        f"{record.case_id}: billing stop before attempt {len(record.attempts) + 1}: {record.billing_stop}; no further "
        "request"
    )


def _case_line(record: CaseRecord) -> str:
    if record.billing_stop is not None:
        verdict = "NOT MEASURED (billing stop)"
    elif record.local_error is not None:
        verdict = "NOT MEASURED (local error)"
    elif record.access_error is not None:
        verdict = "NOT MEASURED (access error)"
    elif record.not_measured_rate_limited:
        verdict = "NOT MEASURED (rate limited)"
    elif record.stopped_at_cap:
        verdict = "NOT MEASURED (spend limit reached)"
    else:
        verdict = "pass" if record.passed else "FAIL"
    last = record.attempts[-1].outcome if record.attempts else "none"
    line = f"{record.case_id} {verdict} after {len(record.attempts)} attempt(s), last outcome {last}"
    line += f", {record.latency_ms:g} ms"
    if record.rate_limit_events:
        line += f", {len(record.rate_limit_events)} rate-limit answer(s), {record.rate_limit_wait_seconds:g} s waited"
    return line
