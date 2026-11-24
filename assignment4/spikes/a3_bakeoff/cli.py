"""Command line of the bake-off harness: preregister, then run.

From the assignment directory:

    uv run --locked --no-sync python -m spikes.a3_bakeoff preregister --out-dir DIR [--prior-spend-usd ROUTE=USD ...]
    uv run --locked --no-sync python -m spikes.a3_bakeoff run --out-dir DIR [--candidate ID ...] [--env-file FILE]

preregister reads no key and calls no model. It validates the configuration, the cases and the
schemas, projects the worst-case cost of every candidate, prints each one and each route's total
against what is left of the route's approved spend and of the cap, and writes
DIR/preregistration.json, which fixes the gate, the sustained-rate threshold and the admissions
before any model is called. run refuses unless that file matches the current configuration, cases,
schemas and harness source. It runs the candidates chosen with --candidate, or all of them, and
refuses (as a usage error) a candidate that the preregistration does not list; a listed candidate
that the preregistration did not admit is refused too. One preregistration serves several runs into
the same directory, so candidates can be run a few at a time. It reads only the keys of the selected
candidates (ANTHROPIC_API_KEY, GEMINI_API_KEY), reads each model's identity from its provider's free
Models API once (models.retrieve of the Claude API, models.get of the Gemini API), runs the case phase
of every admitted candidate before any sustained-rate measurement, pauses between two phases in a row
that use the same key, and writes DIR/<candidate id>.json for every candidate it runs. A result file is
never overwritten. Each candidate's client, built once, serves its case phase and its measurement and is
closed when the candidate is done (its result written, or it could not start), and, whatever stops the
run, every client still open is closed before run_schedule reads the exit status. A local error (a failure
of the client before any answer arrived, such as a closed client) or an access error (an answer that refuses
the key, its permission or the model, or a redirect) ends that candidate's phase with status error, costs
nothing, and the run goes on with the other candidates. A Models API lookup that meets an access error, a
transport error or a timeout refuses its candidate before its marker: no paid request, no marker and no result.

A candidate runs at most once into DIR. Right before its first paid request the run creates its
marker, DIR/.<candidate id>.started, with exclusive create (markers.py); once the marker's file
exists, nothing removes it, except a stop during its own write, after which the run writes nothing
for the candidate. The run also creates the marker right before it writes the result of a candidate
that sends no paid request (one whose client cannot be built for a reason other than a refused
environment variable, or whose Models API lookup met a billing stop), because only the run that
holds a candidate's marker writes that candidate's result.
Once the run holds a candidate's marker, it registers the candidate before anything else can stop
the run, so that every stop that runs Python cleanup writes that candidate's result, with what it
measured (possibly no case and no cost); only a stop that runs no Python cleanup, or a result write
that fails, which is reported with the cost the candidate committed, leaves the marker without a
result. The candidate's "running N cases" line is printed before its marker is created, so that a
print that fails there leaves no marker. A later run skips a candidate that has a result as an
existing result, and refuses one that has a marker but no result, before its client is built and,
unless another selected candidate needs the same key, before its key is read: an earlier run of it
may have spent money that no result file records, because that run was stopped without any Python
cleanup or its result could not be written. When its marker cannot be
written whole, no paid request is sent for it: if the run created the marker's file, the file stays
and the candidate is recorded as an error with no cost; if the marker appeared since the run checked
it (another run holds it) or no file could be created, the candidate is refused and this run writes
no result for it.

A paid candidate is admitted only when its projected worst case fits in what is left of the spend
the owner approved for its route and of the project cap, after the spend so far and the worst cases
of the paid candidates admitted before it. The spend so far is the prior spend that the
preregistration holds plus the cost that the result files already in DIR record, by route, plus the
preregistered worst case of every candidate that has a marker but no result, whose spend is unknown.
Prior spend is given by route (claude_api, gemini_api), counted against that route's approval and
the cap, or as other, counted against the cap only.

A candidate whose client cannot be built is recorded as an error, in a result file of its own with the
reason, and the run goes on with the other candidates; when an environment variable that the harness
refuses kept it from being built (providers.RefusedEnvironmentError), it is refused instead, before its
marker and with no result, so that it can run into the same directory once the variable is unset. A
billing stop (a Claude API answer that the account cannot pay for any further request) stops the whole
run at once: no further case, no sustained-rate measurement and no other candidate. In a case phase or a
Models API lookup it is decided as soon as its answer ends the wait for it, before anything about it is
printed: the lines that report it are printed with the stop's lines before the final writes, so that a
print that fails cannot turn the billing stop into another stop, and a stop signal that comes after that
only sets the exit status. While the candidates run, SIGTERM and SIGHUP stop the run as SIGINT (Ctrl-C)
does (StopSignals). The first stop signal raises an interrupt that names it, but only where that is
safe: at once inside a wait (a request, a rate-limit wait, the pause after a failure without an answer,
the pause between two phases on the same key, the measurement's submissions and its wait for its
workers, building a client, a Models API lookup), and otherwise, pending until then, at the next wait or
at the next checkpoint: the checkpoint before every attempt (before the attempt reserves or sends
anything), the one at the start of each candidate and the one at the start of each sustained-rate
measurement. So no bookkeeping between two waits is cut short. Whatever breaks a phase or reaches
run_schedule while a stop signal is pending, a failure (a print that a closed terminal or a dead pipe
fails, or any other exception raised between two waits), an exit request or another interrupt, is
recorded as that signal's interrupt, by run_schedule and by the phases (Runtime.pending_signal, which
StopSignals.take_pending answers): every result that the stop cut short reads interrupted with the
signal named, as after a signal raised inside a wait, the run exits with 128 plus the signal's number,
and an exit request among them is still raised again once the results are written. A failure that came
before the signal keeps its own record, also when the signal comes while a measurement that the failure
broke waits for its requests in flight, and so does a failure that the run handles where it happens (a
marker that cannot be written whole, a client that cannot be built, a Models API lookup that fails); the
pending signal then stops the run at the next checkpoint, if one follows, and decides the exit status.
Every later stop signal, of any of the three, is held back until the run ends, so that a signal that
arrives twice (under uv run, a signal to the job's process group reaches the Python process directly and
again as uv forwards it) stops the run once. Whatever stops a run, a billing stop, an interrupt, any
other exception or an exit request (SystemExit), the result of every candidate whose case phase ran is
written, with what it measured and, when the stop kept its sustained-rate measurement from running, the
reason. The stop is decided before anything more is printed, so an output stream that fails once the run
stopped (a closed terminal answers every write with an error) changes neither the statuses nor the exit
status, and by the rule above neither does one that fails while the signal is still pending. Each line
and notice printed before the final writes, and each of these writes, is tried on its own: a line that
cannot be printed is dropped, a result that cannot be written is reported with the cost it committed,
and neither that nor a second signal or an exit request during the prints or the writes keeps the other
results from being written. The previous signal handlers come back when the run returns. A recorded
reason names a file by its path relative to the output directory and any other local path as [local
path].

Exit status: 0 when every selected candidate ran to completion; 1 when the run degraded (a candidate was
skipped for a missing key or an existing result, refused for its price, its projected cost, its
preregistration, a marker without a result, a marker that another run holds or that cannot be created, a
Models API lookup that met an access error, a transport error or a timeout, or an environment variable
that the harness refuses, recorded as an error because its client could not be built or its marker could
not be written whole, or stopped early, also by a billing stop or an
unexpected error); 2 for a usage or configuration error; 128 plus the signal's number after a signal
(130 after SIGINT, 143 after SIGTERM, 129 after SIGHUP), also one held back during the final writes, one
that came as the last phase ended and one that was pending when a failure arrived. An exit requested
from inside the run goes on once the results are written. python -m spikes.a3_bakeoff runs process_main,
which releases the standard streams before the interpreter exits, so that output which can no longer be
written is dropped instead of turning the exit status into 120.
"""

import argparse
import contextlib
import errno
import math
import os
import signal
import sys
import threading
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import FrameType
from typing import Any, Literal, TextIO

from .budget import METER_SLACK_USD, Allowance, Rates, SpendMeter, largest_prompt_tokens, projected_cost, rates_for
from .cases import DEFAULT_CASES_PATH, CaseFile, load_cases, style_for
from .config import (
    DEFAULT_CONFIG_PATH,
    BakeoffConfig,
    Candidate,
    ClaudeCandidate,
    ConfigError,
    Price,
    load_config,
    route_label,
)
from .grading import Grader
from .harness import (
    MEASURABLE,
    CandidateRun,
    CasePhase,
    Harness,
    ProbePhase,
    RunStop,
    Runtime,
    Session,
    SignalInterrupt,
    excerpt,
    failure_excerpt,
    interrupt_signal,
    signal_name,
)
from .keys import FoundKey, Redactor, load_keys
from .markers import IncompleteMarkerError, create_marker, has_marker, marker_path, marker_text
from .providers import (
    DETAIL_LIMIT,
    ClientFactory,
    ModelClient,
    ProviderError,
    RefusedEnvironmentError,
    build_client,
    check_request_options,
    close_client,
)
from .results import (
    OTHER_SPEND,
    PREREGISTRATION_NAME,
    PREREGISTRATION_SCHEMA,
    holds_result,
    preregistration_document,
    read_json_document,
    recorded_spend,
    result_document,
    source_digest,
    timestamp,
    usd_ceiling,
    write_json,
)
from .schemas import schemas_digest

EXIT_OK = 0
EXIT_DEGRADED = 1
EXIT_CONFIG = 2
# A run that a signal stopped exits with 128 plus the signal's number, as a shell reports a process that the signal
# ended: 130 after SIGINT (Ctrl-C), 143 after SIGTERM and 129 after SIGHUP.
EXIT_SIGNAL_BASE = 128
# The signals that stop a run as a Ctrl-C does; SIGHUP exists on POSIX only.
STOP_SIGNALS: tuple[int, ...] = tuple(
    int(getattr(signal, name)) for name in ("SIGINT", "SIGTERM", "SIGHUP") if hasattr(signal, name)
)
# Part of the reason recorded in each result whose sustained-rate measurement a stopped run kept from running.
CUT_SHORT = "before this candidate's sustained-rate measurement ran"
# The failure kinds of a Models API lookup that refuse its candidate before its marker (look_up_identity).
LOOKUP_REFUSALS = frozenset({"access_error", "transport_error", "timeout"})
Say = Callable[[str], None]
SignalHandler = Callable[[int, FrameType | None], object]


@dataclass(frozen=True)
class Inputs:
    config: BakeoffConfig
    case_file: CaseFile
    digests: dict[str, str]


@dataclass(frozen=True)
class Admission:
    """Whether a candidate may start: rates is None exactly when it is refused, and refusal says why."""

    rates: Rates | None
    projected_usd: float | None
    refusal: str = ""


def load_inputs(config_path: Path) -> Inputs:
    config, config_sha256 = load_config(config_path)
    case_file, cases_sha256 = load_cases(DEFAULT_CASES_PATH)
    case_file.case(config.sustained_rate.probe_case_id)
    for candidate in config.candidates:
        check_request_options(candidate)
    digests = {
        "config_sha256": config_sha256,
        "cases_sha256": cases_sha256,
        "schemas_sha256": schemas_digest(),
        "harness_sha256": source_digest(),
    }
    return Inputs(config, case_file, digests)


def starting_allowance(config: BakeoffConfig, spent: Mapping[str, float]) -> Allowance:
    """The allowance after the spend so far, by route; spend under any other name counts against the cap only."""
    approvals: dict[str, float] = {approval.provider: approval.usd for approval in config.approved_spend}
    return Allowance(approvals=approvals, cap_usd=config.spend_cap.usd, spent=spent)


def check_prior_spend(prior: Mapping[str, float], config: BakeoffConfig) -> dict[str, float]:
    """The prior spend of every approved route and of other: a finite amount of zero or more, zero when not given."""
    allowed = [approval.provider for approval in config.approved_spend] + [OTHER_SPEND]
    unknown = sorted(set(prior) - set(allowed))
    if unknown:
        raise ConfigError(f"prior spend is given for {', '.join(unknown)}; give it for {', '.join(allowed)}")
    for route, amount in prior.items():
        if not math.isfinite(amount) or amount < 0:
            raise ConfigError(f"the prior spend of {route} must be a finite amount of zero or more")
    return {route: float(prior.get(route, 0.0)) for route in allowed}


def describe_spend(spend: Mapping[str, float]) -> str:
    return ", ".join(f"{route} USD {amount:.4f}" for route, amount in spend.items())


def admit(inputs: Inputs, candidate: Candidate, allowance: Allowance) -> Admission:
    """A candidate starts only with a confirmed price that applies to its requests and, when it is paid, a worst
    case that fits in what is left of its route's approved spend and of the cap."""
    config = inputs.config
    price = config.price_for(candidate)
    rates = rates_for(price)
    if rates is None:
        return Admission(None, None, f"its price is {price.status} or incomplete, so its cost cannot be projected")
    style = style_for(candidate)
    probe = inputs.case_file.case(config.sustained_rate.probe_case_id)
    probe_tokens = config.sustained_rate.max_output_tokens
    projected = projected_cost(
        inputs.case_file,
        inputs.case_file.cases,
        probe,
        rates,
        style=style,
        max_output_tokens=candidate.max_output_tokens,
        probe_max_output_tokens=probe_tokens,
        max_attempts=config.gate.max_attempts,
        probe_requests=config.sustained_rate.max_requests,
    )
    if price.prompt_token_limit is not None:
        largest = largest_prompt_tokens(
            inputs.case_file, inputs.case_file.cases, probe, style=style, probe_max_output_tokens=probe_tokens
        )
        if largest > price.prompt_token_limit:
            return Admission(
                None,
                projected,
                f"its largest request may hold {largest} prompt tokens, more than the {price.prompt_token_limit} its "
                "price applies to",
            )
    refusal = allowance.refusal(candidate.provider, projected) if price.billing == "per_token" else None
    if refusal is not None:
        return Admission(None, projected, refusal)
    return Admission(rates, projected)


def preregister(inputs: Inputs, out_dir: Path, spent: Mapping[str, float], runtime: Runtime, out: TextIO) -> int:
    config = inputs.config
    prior = check_prior_spend(spent, config)
    path = out_dir / PREREGISTRATION_NAME
    if path.exists():
        raise ConfigError(f"{path} already exists; preregister into a new directory")
    allowance = starting_allowance(config, prior)
    remaining_cap = allowance.cap_left_usd
    remaining = {approval.provider: allowance.route_left_usd(approval.provider) for approval in config.approved_spend}
    rows: list[dict[str, Any]] = []
    route_totals: dict[str, float] = {}
    paid_total = 0.0
    for candidate in config.candidates:
        price = config.price_for(candidate)
        style = style_for(candidate)
        admission = admit(inputs, candidate, allowance)
        if price.billing == "per_token" and admission.projected_usd is not None:
            paid_total += admission.projected_usd
            route_totals[candidate.provider] = route_totals.get(candidate.provider, 0.0) + admission.projected_usd
            if admission.rates is not None:
                allowance.reserve(candidate.provider, admission.projected_usd)
        rows.append(
            {
                "id": candidate.id,
                "route": candidate.route,
                "provider": candidate.provider,
                "model": candidate.model,
                "billing": price.billing,
                "price_status": price.status,
                "max_output_tokens": candidate.max_output_tokens,
                "effort": candidate.effort if isinstance(candidate, ClaudeCandidate) else None,
                "request_style": style.name,
                "tool_pass_rule": style.tool_pass_rule,
                "projected_cost_usd": None if admission.projected_usd is None else usd_ceiling(admission.projected_usd),
                "admitted": admission.rates is not None,
                "refusal": admission.refusal or None,
            }
        )
    routes = [
        {
            "route": approval.route,
            "provider": approval.provider,
            "approved_usd": approval.usd,
            "remaining_approved_usd": round(remaining[approval.provider], 6),
            "paid_worst_case_total_usd": usd_ceiling(route_totals.get(approval.provider, 0.0)),
        }
        for approval in config.approved_spend
    ]
    document = preregistration_document(
        created_at=runtime.now(),
        config=config,
        digests=inputs.digests,
        prior_spend_usd=prior,
        remaining_cap_usd=remaining_cap,
        routes=routes,
        paid_worst_case_usd=paid_total,
        cases=len(inputs.case_file.cases),
        candidates=rows,
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    digest = write_json(path, document)
    print(f"preregistration written: {path} (sha256 {digest})", file=out)
    print(f"spend cap USD {config.spend_cap.usd:.2f}; prior spend: {describe_spend(prior)}", file=out)
    print(f"remaining cap USD {remaining_cap:.4f}", file=out)
    for approval in config.approved_spend:
        print(
            f"approved spend of {route_label(approval.provider)}: USD {approval.usd:.2f} (approved_spend in the "
            f"configuration), remaining USD {remaining[approval.provider]:.4f}",
            file=out,
        )
    print(
        f"sustained-rate threshold: {config.sustained_rate.threshold_rpm:g} requests per minute, measured over a "
        f"short window only (per-day quotas and trial credits are not measured)",
        file=out,
    )
    for row in rows:
        projected = "n/a" if row["projected_cost_usd"] is None else f"USD {row['projected_cost_usd']:.4f}"
        verdict = "admitted" if row["admitted"] else f"refused: {row['refusal']}"
        print(f"  {row['id']}: route {row['route']}, {row['billing']}, worst case {projected}, {verdict}", file=out)
    for approval in config.approved_spend:
        total = route_totals.get(approval.provider, 0.0)
        print(
            f"{route_label(approval.provider)}: worst case USD {usd_ceiling(total):.4f} in total for its paid "
            f"candidates, against its remaining approved spend of USD {remaining[approval.provider]:.4f} and the "
            f"remaining cap of USD {remaining_cap:.4f}",
            file=out,
        )
        if total > remaining[approval.provider]:
            print(
                f"  the total exceeds the remaining approved spend of {route_label(approval.provider)}: a paid "
                "candidate runs only after the owner approves at least its worst case and the coordinator raises "
                "that route's approved_spend entry",
                file=out,
            )
    print(
        f"paid candidates: worst case USD {usd_ceiling(paid_total):.4f} in total, against the remaining cap of "
        f"USD {remaining_cap:.4f}",
        file=out,
    )
    if paid_total > remaining_cap:
        print("  the total exceeds the remaining cap: the candidates that do not fit are refused", file=out)
    return EXIT_OK


def select(
    config: BakeoffConfig, candidate_ids: Sequence[str] | None, preregistered: Collection[str]
) -> list[Candidate]:
    """The candidates to run, in configuration order: those named, or all; each must be in the preregistration."""
    known = [candidate.id for candidate in config.candidates]
    unknown = [candidate_id for candidate_id in candidate_ids or () if candidate_id not in known]
    if unknown:
        raise ConfigError(f"unknown candidate {', '.join(unknown)}; the configuration has {', '.join(known)}")
    chosen = [candidate for candidate in config.candidates if not candidate_ids or candidate.id in candidate_ids]
    missing = [candidate.id for candidate in chosen if candidate.id not in preregistered]
    if missing:
        raise ConfigError(
            f"candidate {', '.join(missing)} is not in the preregistration; preregister again into a new directory "
            "to run it"
        )
    return chosen


def preregistered_rows(document: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The preregistration's candidate rows by id; a preregistration without readable rows is incomplete."""
    rows = document.get("candidates")
    if not isinstance(rows, list) or not all(isinstance(row, dict) and isinstance(row.get("id"), str) for row in rows):
        raise ConfigError("the preregistration file is incomplete; preregister again into a new directory")
    return {row["id"]: row for row in rows}


def check_preregistration(document: dict[str, Any], inputs: Inputs) -> tuple[dict[str, float], str]:
    """Refuse a preregistration that another harness wrote or whose inputs changed; return its prior spend and time."""
    if document.get("schema") != PREREGISTRATION_SCHEMA:
        raise ConfigError("the preregistration file was not written by this harness")
    recorded = document.get("inputs", {})
    changed = [name for name, digest in inputs.digests.items() if recorded.get(name) != digest]
    if changed:
        raise ConfigError(
            f"changed since the preregistration: {', '.join(changed)}; preregister again into a new directory"
        )
    try:
        stored = document["spend"]["prior_spend_usd"]
        created_at = str(document["created_at"])
        prior = {str(route): float(amount) for route, amount in stored.items()}
    except (KeyError, TypeError, ValueError, AttributeError):
        raise ConfigError("the preregistration file is incomplete; preregister again into a new directory") from None
    try:
        return check_prior_spend(prior, inputs.config), created_at
    except ConfigError:
        raise ConfigError("the preregistration holds an invalid prior spend") from None


def unrecorded_starts(
    config: BakeoffConfig, out_dir: Path, rows: Mapping[str, Mapping[str, Any]]
) -> dict[str, tuple[str, float]]:
    """The preregistered candidates that have a marker but no result in out_dir, each with its provider and its
    preregistered worst case.

    An earlier run of such a candidate may have spent up to that worst case, which no result file
    records: the run was stopped without any Python cleanup, or the candidate's result could not be
    written.
    """
    found: dict[str, tuple[str, float]] = {}
    for candidate in config.candidates:
        row = rows.get(candidate.id)
        if row is None or not has_marker(out_dir, candidate.id) or (out_dir / f"{candidate.id}.json").exists():
            continue
        worst = row.get("projected_cost_usd")
        if isinstance(worst, bool) or not isinstance(worst, int | float) or not math.isfinite(worst) or worst < 0:
            raise ConfigError(
                f"{candidate.id} has a marker, but the preregistration gives no worst case for it; preregister again "
                "into a new directory"
            )
        found[candidate.id] = (candidate.provider, float(worst))
    return found


def in_main_thread() -> bool:
    """Whether this is the main thread, the only one in which Python runs signal handlers."""
    return threading.current_thread() is threading.main_thread()


class StopSignals:
    """The handler of SIGINT, SIGTERM and SIGHUP while a run runs (run_schedule), and the places where they interrupt.

    The first stop signal stops the run with SignalInterrupt, a KeyboardInterrupt that names it, but only where an
    interrupt is safe: at once while the run waits, inside waiting() (a request, a pause, the measurement's
    submissions and its wait for its workers, building a client, a Models API lookup), and otherwise as soon as the
    run reaches the next wait or checkpoint(): before each attempt, at the start of each candidate and at the start
    of each measurement. Until then it is pending. So no interrupt cuts short the bookkeeping between two waits: the
    record of a case, the return of a phase's records, a candidate's marker, reservation and entry, or the write of
    a result. Whatever is caught while it is pending, a failure, an exit request or another interrupt, takes it
    (take_pending) and is recorded as its interrupt: run_schedule does so, and the phases through
    Runtime.pending_signal. Every stop signal after the first, whether the first was raised, taken or is still
    pending, is held back in held, in the order they came, until the run ends: while the phase that the first one
    stopped hands back its records, while the stop is decided and during the final writes. No wait or checkpoint
    follows the phases, so a stop signal that comes after them is never raised either. So a signal that arrives
    twice, as it can under uv run (uv forwards to its child the SIGINT, SIGTERM or SIGHUP that it receives, and a
    shell that signals its job's process group reaches that child directly as well), stops the run once. waiting(),
    checkpoint() and take_pending() act in the main thread only.
    """

    def __init__(self) -> None:
        self.stopping = False  # the first stop signal has been raised or taken: every further one is held back
        self.pending: int | None = None  # the first stop signal, while it waits for the next wait or checkpoint
        self.held: list[int] = []
        self._armed = 0  # how many waiting() blocks the main thread is in

    def __call__(self, signum: int, _frame: FrameType | None) -> None:
        if self.stopping or self.pending is not None:  # not the first one: held back
            self.held.append(signum)
            return
        self.pending = signum
        if self._armed:  # the run waits: the first one interrupts it now
            self.checkpoint()

    def take_pending(self) -> int | None:
        """Take the pending stop signal as the run's stop and return it, unless one was raised or taken already.

        Called where something is caught while the signal may be pending, a failure such as a print that the same
        closed terminal or dead pipe failed, an exit request or an interrupt: the caller then records that signal's
        interrupt, as if it had been raised inside a wait. None when no stop signal is pending, when one was raised or
        taken already, and outside the main thread, where Python runs no signal handler.
        """
        signum = self.pending
        if self.stopping or signum is None or not in_main_thread():
            return None
        self.stopping = True  # first, so that a signal that comes from here on is held back
        self.pending = None
        return signum

    def checkpoint(self) -> None:
        """Raise the interrupt of a pending stop signal, unless one was raised already; in the main thread only."""
        signum = self.take_pending()
        if signum is not None:
            raise SignalInterrupt(signum)

    @contextlib.contextmanager
    def waiting(self) -> Iterator[None]:
        """A block in which the run waits: a stop signal interrupts it at once, and a pending one on entry."""
        if not in_main_thread():
            yield
            return
        self._armed += 1  # first, so that a signal that comes from here on interrupts at once
        try:
            self.checkpoint()
            yield
        finally:
            self._armed -= 1

    def unraised(self) -> list[int]:
        """Every stop signal that came and was neither raised nor taken, in the order they came."""
        return ([] if self.pending is None else [self.pending]) + self.held


@dataclass(frozen=True)
class RunContext:
    """What a run shares. preregistered holds the preregistration's candidate rows by id; runtime carries the
    checkpoint, the waiting block and the take_pending of signals (as Runtime.pending_signal), the handler of the
    stop signals while the run runs."""

    inputs: Inputs
    out_dir: Path
    env_file: Path | None
    keys: dict[str, FoundKey]
    redact: Redactor
    harness: Harness
    client_factory: ClientFactory
    allowance: Allowance
    preregistration: dict[str, str]
    preregistered: dict[str, dict[str, Any]]
    runtime: Runtime
    out: TextIO
    err: TextIO
    signals: StopSignals

    def speaker(self, candidate: Candidate) -> Say:
        def say(message: str) -> None:
            print(f"[{candidate.id}] {message}", file=self.out, flush=True)

        return say

    def warn(self, message: str) -> None:
        """Report on the error stream after the run stopped; a stream that fails never stops a result's write."""
        with contextlib.suppress(Exception):
            print(message, file=self.err, flush=True)


@dataclass(frozen=True)
class Ready:
    """A candidate that may start: its key, its rates and its projected worst case."""

    found: FoundKey
    rates: Rates
    projected_usd: float


@dataclass
class Entry:
    """A candidate whose marker this run holds: its session, its reservation, its phases and whether its result is
    written. Every entry's result is written (finish), also after a stop (stop_run).

    session is None for a candidate recorded without a case phase because its client could not be built or its
    marker could not be written whole (record_unstarted): it sent nothing and committed nothing. write_started turns
    True right before this entry's result is first written (finish), so that a file found at the result's path later
    can be told from one that this entry wrote. model_identity is what the provider's Models API said of the model
    before its cases ran, or None when not read.
    """

    candidate: Candidate
    price: Price
    session: Session | None
    reserved_usd: float
    spend: dict[str, Any]
    case_phase: CasePhase
    pause_before_cases: float
    probe_phase: ProbePhase | None = None
    pause_before_probe: float = 0.0
    written: bool = False
    model_identity: dict[str, Any] | None = None
    write_started: bool = False

    def committed_usd(self) -> float:
        """The list-price cost this candidate committed, spent plus still reserved; nothing without a session."""
        return 0.0 if self.session is None else self.session.meter.committed_usd()


@dataclass
class Progress:
    """How far a run got: the step it was taking, every entry it registered, whether it degraded, and every client it
    built, which run_schedule closes before it returns, whatever stopped the run."""

    step: str = "starting the run"
    entries: list[Entry] = field(default_factory=list)
    degraded: bool = False
    clients: list[ModelClient] = field(default_factory=list)


@dataclass(frozen=True)
class Stop:
    """Why a run stopped early: the reason a cut-short result records, a notice, an exit request to honour, the
    signal that stopped it, if one did, and lines to print.

    lines are (candidate, message) pairs that the candidate's speaker prints, best effort, in stop_run, where every
    stop signal is held back, before the results are written. A line printed before the stop was decided could
    fail (a closed terminal answers every write with EIO) and so turn the stop into another one, so the line that
    reports a stopped case phase and the lines that report a billing stop (CasePhase.report, Lookup.report) come
    here instead.
    """

    record: RunStop
    notice: str | None = None
    request: BaseException | None = None
    signum: int | None = None
    lines: tuple[tuple[Candidate, str], ...] = ()


@dataclass(frozen=True)
class Claim:
    """What creating a candidate's marker gave (claim); only a run that holds the marker writes the candidate's result.

    outcome is held when this run created the marker and wrote it whole, incomplete when this run created the
    marker's file but could not write it whole (the file stays and still holds the candidate), taken when the marker
    existed already (another run holds the candidate) and failed when no file could be created. marker is the
    marker's file name; failure says what went wrong, for incomplete and failed.
    """

    outcome: Literal["held", "incomplete", "taken", "failed"]
    marker: str
    failure: str | None = None

    @property
    def holds(self) -> bool:
        """Whether this run holds the candidate, and so may write its result."""
        return self.outcome in ("held", "incomplete")

    def why_no_result(self) -> str:
        """Why this run writes no result for a candidate whose marker it does not hold."""
        if self.outcome == "taken":
            return (
                f"its marker ({self.marker}) appeared after this run checked for it, so another run has taken it into "
                "this directory and writes its result"
            )
        return (
            f"its marker could not be created ({self.failure}), and only the run that holds a candidate's marker "
            "writes its result"
        )


@dataclass(frozen=True)
class Unstarted:
    """A candidate that its marker or its Models API lookup kept from starting: no paid request was sent and nothing
    reserved for it.

    record is True when this run holds the marker but could not write it whole: the candidate is then recorded
    as an error with no cost, as one whose client could not be built is. Otherwise another run holds the
    marker, it could not be created, or the lookup refused the candidate before its marker (Lookup.refusal), and
    this run writes no result for the candidate. billing_stop is the reason when a billing stop answered the
    candidate's Models API lookup, which still stops the whole run, and report the line that reports that lookup,
    which stop_run prints with the stop's lines. model_identity is what the Models API said before, or None.
    """

    reason: str
    record: bool
    model_identity: dict[str, Any] | None
    billing_stop: str | None = None
    report: tuple[str, ...] = ()


@dataclass(frozen=True)
class Lookup:
    """What a model's Models API lookup gave (look_up_identity).

    identity is what the result records of it, None for a client without a Models API. billing_stop is the reason
    when a billing stop answered the lookup: the stop is then decided before anything about it is printed, and
    report holds the line that reports the failed lookup, which the caller prints with the stop's lines. refusal
    says why the candidate is refused when the lookup met an access error, a transport error or a timeout
    (LOOKUP_REFUSALS): no paid request, no marker and no result.
    """

    identity: dict[str, Any] | None
    billing_stop: str | None = None
    report: tuple[str, ...] = ()
    refusal: str | None = None


class KeyPacer:
    """Pauses between two phases in a row that use the same key, so that one phase's load never reaches the next."""

    def __init__(self, seconds: float, runtime: Runtime) -> None:
        self._seconds = seconds
        self._runtime = runtime
        self._last: str | None = None

    def before(self, key_variable: str, say: Say) -> float:
        """Pause when the previous phase used the same key; returns the pause taken. A stop signal ends the pause."""
        if self._last != key_variable or self._seconds <= 0:
            return 0.0
        say(f"pausing {self._seconds:g} s: the previous phase used {key_variable} too")
        with self._runtime.waiting():
            self._runtime.sleep(self._seconds)
        return self._seconds

    def used(self, key_variable: str) -> None:
        self._last = key_variable


def run(
    inputs: Inputs,
    arguments: argparse.Namespace,
    environ: Mapping[str, str],
    client_factory: ClientFactory,
    runtime: Runtime,
    out: TextIO,
    err: TextIO,
) -> int:
    out_dir: Path = arguments.out_dir
    document, digest = read_json_document(out_dir / PREREGISTRATION_NAME, "preregistration")
    prior, created_at = check_preregistration(document, inputs)
    rows = preregistered_rows(document)
    selected = select(inputs.config, arguments.candidate, rows)
    config = inputs.config
    unrecorded = unrecorded_starts(config, out_dir, rows)
    # A candidate with a marker but no result is refused, so its key is read only when another candidate needs it.
    names = sorted({candidate.key_variable for candidate in selected if candidate.id not in unrecorded})
    keys = load_keys(names, environ, arguments.env_file) if names else {}
    recorded = recorded_spend(out_dir, digest)
    unknown: dict[str, float] = {}
    for provider, worst in unrecorded.values():
        unknown[provider] = unknown.get(provider, 0.0) + worst
    spent = {
        route: prior.get(route, 0.0) + recorded.get(route, 0.0) + unknown.get(route, 0.0)
        for route in {*prior, *recorded, *unknown}
    }
    signals = StopSignals()  # installed as the handler of the stop signals while the phases and final writes run
    runtime = replace(
        runtime, checkpoint=signals.checkpoint, waiting=signals.waiting, pending_signal=signals.take_pending
    )
    context = RunContext(
        inputs=inputs,
        out_dir=out_dir,
        env_file=arguments.env_file,
        keys=keys,
        redact=Redactor((found.secret for found in keys.values()), out_dir),
        harness=Harness(inputs.case_file, Grader(), config.gate, config.sustained_rate, config.rate_limits, runtime),
        client_factory=client_factory,
        allowance=starting_allowance(config, spent),
        preregistration={"path": PREREGISTRATION_NAME, "sha256": digest, "created_at": created_at},
        preregistered=rows,
        runtime=runtime,
        out=out,
        err=err,
        signals=signals,
    )
    print(f"preregistration {out_dir / PREREGISTRATION_NAME} (sha256 {digest}), written {created_at}", file=out)
    for candidate_id, (provider, worst) in unrecorded.items():
        print(
            f"{candidate_id} has a marker ({marker_path(out_dir, candidate_id).name}) but no result: its spend is "
            f"unknown, so what is left below counts its preregistered worst case of USD {worst:.4f} against "
            f"{route_label(provider)} and the cap",
            file=out,
        )
    remaining = (
        f"remaining approved spend of {route_label(approval.provider)} "
        f"USD {context.allowance.route_left_usd(approval.provider):.4f}"
        for approval in config.approved_spend
    )
    print(f"{'; '.join(remaining)}; remaining cap USD {context.allowance.cap_left_usd:.4f}", file=out)
    return run_schedule(context, selected)


def run_schedule(context: RunContext, selected: Sequence[Candidate]) -> int:
    """Every admitted candidate's case phase in order, then every sustained-rate measurement in the same order.

    While it runs, the run's StopSignals answer SIGINT, SIGTERM and SIGHUP: the first one stops the run
    with an interrupt that names it, inside a wait or at the next wait or checkpoint (before each
    attempt, at the start of each candidate and at the start of each measurement), and every later one
    is held back until the run returns, also while the stop is decided and during the final writes. The
    previous handlers come back when it returns. Whatever stops the run, the result of every registered
    entry is written (stop_run), and then every client the run built is closed, in one place, whatever
    stopped the run or escaped, before the exit status is read (close_clients, exit_status). After a
    signal the run exits with 128 plus its number: 130 after SIGINT, 143 after SIGTERM, 129 after
    SIGHUP, also when the signal came as the last phase ended and so stopped nothing. Whatever reaches
    this function while a stop signal is pending, a failure (a print that a closed terminal or a dead
    pipe failed), an exit request or another interrupt, is recorded as that signal's interrupt
    (stopped_by). A billing stop, and any other exception, is reported, recorded
    as the reason in each result whose measurement it kept from running, and the run exits 1, or 128
    plus the number of the first signal that came and was not raised; an exit requested from inside the
    run (SystemExit) is recorded the same way, or as the interrupt of a signal that was pending, and
    raised again once the results are written.
    """
    progress = Progress()
    with signals_handled(context.signals):
        try:
            try:
                stop = run_phases(context, selected, progress)
            except BaseException as failure:  # recorded as the reason; an exit request is honoured after the writes
                stop = stopped_by(context, progress.step, failure)
            noted = [] if stop is None else stop_run(context, progress.entries, stop)
        finally:  # the one close of the run: whatever stopped it or escaped, before the exit status is read
            close_clients(progress.clients)
        return exit_status(context, stop, noted, progress.degraded)


def close_clients(clients: Sequence[ModelClient]) -> None:
    """Close every client the run built (providers.close_client), best effort; none of them sends anything more.

    run_schedule calls this once, after the final writes and before it reads the exit status, so that a signal
    that comes while a client closes still counts. A candidate's own client is closed earlier, once the candidate
    is done (finish, or at once when it could not start); closing a client twice is harmless.
    """
    for client in clients:
        close_client(client)


def exit_status(context: RunContext, stop: Stop | None, noted: Sequence[BaseException], degraded: bool) -> int:
    """End the run as its stop asks, once every result is written and every client closed.

    Without a stop: 128 plus the number of a signal that came as the last phase ended, else 1 when the run
    degraded and 0 when it did not. After a stop: an exit request that stopped the run or arrived during the
    prints or the writes (noted) is raised again; otherwise the run exits with 128 plus the number of the signal
    that stopped it or, when something else stopped it, of the first signal that came and was not raised, and with
    1 when no signal came, after an error or a billing stop.
    """
    if stop is None:
        arrived = context.signals.unraised()  # a signal that came as the last phase ended
        if arrived:
            return EXIT_SIGNAL_BASE + arrived[0]
        return EXIT_DEGRADED if degraded else EXIT_OK
    requests = [failure for failure in (stop.request, *noted) if failure is not None]
    for failure in requests:
        if not isinstance(failure, KeyboardInterrupt):
            raise failure
    signals = [] if stop.signum is None else [stop.signum]
    signals += context.signals.unraised()
    signals += [interrupt_signal(failure) for failure in requests if isinstance(failure, KeyboardInterrupt)]
    return EXIT_SIGNAL_BASE + signals[0] if signals else EXIT_DEGRADED


def run_phases(context: RunContext, selected: Sequence[Candidate], progress: Progress) -> Stop | None:
    """Run the phases in schedule order; returns the stop after an interrupted phase or a billing stop, None when
    every phase ran.

    A candidate whose client cannot be built is recorded as an error once this run holds its marker, and
    the run goes on, except when an environment variable refused it (RefusedEnvironmentError): it is then
    refused before its marker, with no result, so that it can run into the same directory once the variable
    is unset. One whose marker this run created but could not write whole is recorded as an error too. One
    whose marker another run holds, or whose marker cannot be created, is refused, and this run
    writes no result for it. Every candidate whose marker this run holds is registered in progress.entries
    before anything else can stop the run (begin, record_unstarted), so that stop_run writes its result
    whatever stops the run. A billing stop in a phase, or in a Claude model's identity lookup, ends the
    run at once: no other case phase and no further measurement starts. A local error or an access error
    ends only its own candidate's phase (status error), and the run goes on; a lookup that refused its
    candidate (Lookup.refusal) leaves it unstarted, and the run goes on. Each candidate's client is
    registered in progress.clients as soon as it is built and closed once the candidate is done (finish,
    or at once when it could not start); run_schedule closes every one in any case. The stop is decided
    before the case-phase line is printed: that line then goes with the stop, which stop_run prints best
    effort, and so do the lines that report a billing stop, which the phase or the lookup decided before
    printing anything about it (CasePhase.report, Unstarted.report). An
    exit request that a phase hands back is raised once its entry is registered, or, when the phase was
    interrupted by a signal that was pending when the exit request came, kept in the stop to be raised once
    the results are written. A pending stop signal stops the run before each candidate starts and before
    each measurement (StopSignals.checkpoint), and building a client and each pause between phases are
    waits that a stop signal interrupts at once.
    """
    config = context.inputs.config
    pacer = KeyPacer(config.rate_limits.pause_between_same_key_seconds, context.runtime)
    for candidate in selected:
        progress.step = f"starting {candidate.id}"
        context.signals.checkpoint()
        say = context.speaker(candidate)
        ready = prepare(context, candidate, say)
        if ready is None:
            progress.degraded = True
            continue
        try:
            with context.runtime.waiting():
                client = context.client_factory(
                    candidate, ready.found.secret, config.request_timeout_seconds, context.redact
                )
                progress.clients.append(client)  # closed when the candidate is done, or when the run stops
        except Exception as failure:  # degrade and report: nothing was sent or reserved, so the run goes on
            progress.degraded = True
            cause = failure_excerpt(failure, context.redact)
            if isinstance(failure, RefusedEnvironmentError):  # no marker: it can run into this directory once unset
                say(
                    f"refused: its client could not be built ({cause}); no marker or result is written, and it can run "
                    "into this directory once the variable is unset"
                )
                continue
            claimed = claim(context, candidate)  # only the run that holds its marker writes its result
            if claimed.holds:
                record_unstarted(context, progress, candidate, f"its client could not be built: {cause}")
            else:
                say(
                    f"refused: its client could not be built ({cause}), and {claimed.why_no_result()}; no result is "
                    "written for it here"
                )
            continue
        pause = pacer.before(candidate.key_variable, say)
        started = begin(context, candidate, ready, client, pause, say)
        if isinstance(started, Unstarted):  # its marker kept it from starting: no paid request, no reservation
            close_client(client)  # it sends nothing more
            progress.degraded = True
            if started.billing_stop is not None:  # decided before anything is printed; stop_run prints the lines
                stop = billing_stopped(candidate, started.billing_stop)
                lines = (*started.report, f"refused: {started.reason}")
                return replace(stop, lines=tuple((candidate, text) for text in lines))
            if started.record:
                record_unstarted(context, progress, candidate, started.reason, started.model_identity)
            else:
                say(f"refused: {started.reason}")
            continue
        entry = started
        progress.entries.append(entry)  # registered before anything else can fail, so that its result is written
        pacer.used(candidate.key_variable)
        # Printed because the result file waits for the sustained-rate measurement: after a hard kill, this line
        # is what tells the operator the spend to give the next preregistration. After a billing stop or an
        # interrupt the stop is decided first and the line goes with it, so that a write that fails (a closed
        # terminal) cannot turn the stop into another one.
        line = (
            f"case phase {entry.case_phase.status}: {len(entry.case_phase.cases)} cases recorded, list-price "
            f"cost committed so far USD {entry.committed_usd():.6f}"
        )
        if entry.case_phase.status == "interrupted":  # an exit request that came meanwhile waits for the writes
            stop = interrupted_while(progress.step, entry.case_phase.signum)
            return replace(stop, request=entry.case_phase.exit_request, lines=((candidate, line),))
        if entry.case_phase.exit_request is not None:
            raise entry.case_phase.exit_request
        if entry.case_phase.status == "stopped_by_billing":  # its own lines come first: they report the stop
            stop = billing_stopped(candidate, entry.case_phase.error)
            lines = (*entry.case_phase.report, line)
            return replace(stop, lines=tuple((candidate, text) for text in lines))
        for text in entry.case_phase.report:  # a local error's case line: decided already, printed best effort
            with contextlib.suppress(Exception):
                say(text)
        say(line)
        if entry.case_phase.status not in MEASURABLE:
            progress.step = f"writing the result of {candidate.id}"
            progress.degraded = finish(context, entry) != "complete" or progress.degraded
    for entry in progress.entries:
        session = entry.session
        if entry.written or session is None:  # an entry without a session was written as it was registered
            continue
        progress.step = f"measuring the sustained rate of {entry.candidate.id}"
        context.signals.checkpoint()
        say = context.speaker(entry.candidate)
        entry.pause_before_probe = pacer.before(entry.candidate.key_variable, say)
        entry.probe_phase = context.harness.measure_sustained_rate(session)
        pacer.used(entry.candidate.key_variable)
        if entry.probe_phase.status == "interrupted":  # an exit request that came meanwhile waits for the writes
            stop = interrupted_while(progress.step, entry.probe_phase.signum)
            return replace(stop, request=entry.probe_phase.exit_request)
        if entry.probe_phase.exit_request is not None:
            raise entry.probe_phase.exit_request
        if entry.probe_phase.status == "stopped_by_billing":
            return billing_stopped(entry.candidate, entry.probe_phase.error)
        progress.step = f"writing the result of {entry.candidate.id}"
        progress.degraded = finish(context, entry) != "complete" or progress.degraded
    return None


def interrupted_while(step: str, signum: int | None) -> Stop:
    """The stop after an interrupt: its reason names the signal, SIGINT when none is known, and the step it cut."""
    number = int(signal.SIGINT) if signum is None else signum
    reason = f"the run was interrupted by {signal_name(number)} while {step}, {CUT_SHORT}"
    return Stop(RunStop("interrupted", reason), signum=number)


def billing_stopped(candidate: Candidate, reason: str | None) -> Stop:
    """The stop after a billing stop: no further request of any candidate, and the reason in every result written."""
    cause = reason or "the provider answered that the account cannot pay"
    where = f"at a billing stop of {candidate.id}"
    return Stop(
        RunStop("stopped_by_billing", f"the run stopped at once {where}, {CUT_SHORT}: {cause}"),
        notice=(
            f"error: the run stopped at once at a billing stop of {candidate.id}: {cause}; no further request is sent, "
            "and the result of every started candidate is written"
        ),
    )


def stopped_by(context: RunContext, step: str, failure: BaseException) -> Stop:
    """The stop after whatever reached run_schedule from run_phases: an interrupt, an exception or an exit request.

    A stop signal that came before it and was still pending is the stop (StopSignals.take_pending takes it), so
    the failure, a print that the same closed terminal or dead pipe failed for example, is recorded as that signal's
    interrupt, exactly as one raised inside a wait; an interrupt otherwise names its own signal. An exit request is
    kept, to be raised again once the results are written. Anything else is reported and recorded as the reason.
    """
    request = None if isinstance(failure, Exception | KeyboardInterrupt) else failure
    signum = context.signals.take_pending()
    if signum is None and isinstance(failure, KeyboardInterrupt):
        signum = interrupt_signal(failure)
    if signum is not None:
        return replace(interrupted_while(step, signum), request=request)
    cause = failure_excerpt(failure, context.redact)
    return Stop(
        RunStop("error", f"the run stopped while {step}, {CUT_SHORT}: {cause}"),
        notice=f"error: the run stopped while {step}: {cause}; writing the result of every started candidate",
        request=request,
    )


def stop_run(context: RunContext, entries: Sequence[Entry], stop: Stop) -> list[BaseException]:
    """Print the stop's lines and notice, best effort, and write the result of every entry that has none yet; returns
    the interrupts and exit requests noted meanwhile, for exit_status to act on once every client is closed.

    A signal (SIGINT, SIGTERM or SIGHUP) that arrives meanwhile is held back until every result is
    written (the run's StopSignals raise none once the phases have ended), so a second signal never cuts
    these writes short. A line or a notice that cannot be printed is dropped, and an interrupt or an exit
    request raised while one is printed is noted (print_best_effort), as one raised during a write is
    (finish_all), so that no print keeps a result from being written.
    """
    printed = [print_best_effort(context.speaker(candidate), message) for candidate, message in stop.lines]
    if stop.notice is not None:
        printed.append(print_best_effort(context.warn, stop.notice))
    arrived = finish_all(context, entries, stop.record)
    return [failure for failure in (*printed, *arrived) if failure is not None]


def print_best_effort(say: Say, message: str) -> BaseException | None:
    """Print message once the run's stop is decided: a message that cannot be printed is dropped, and an interrupt or
    an exit request raised while it is printed (a BaseException that is not an Exception) comes back, for stop_run to
    act on once every result is written."""
    try:
        say(message)
    except Exception:  # an output stream that fails never stops the writes
        return None
    except BaseException as failure:  # noted, not raised: every result is written first
        return failure
    return None


@contextlib.contextmanager
def signals_handled(handler: SignalHandler) -> Iterator[None]:
    """Inside the block, handler answers SIGINT, SIGTERM and SIGHUP; the previous handlers come back afterwards.

    An ignored signal stays ignored, and a handler that Python did not install (signal.getsignal gives
    None) is left alone. Python runs signal handlers in the main thread only, so elsewhere nothing is
    installed.
    """
    replaced: list[tuple[int, Any]] = []
    try:
        for signum in STOP_SIGNALS:
            previous = signal.getsignal(signum)
            if previous is None or previous == signal.SIG_IGN:
                continue
            replaced.append((signum, previous))  # first, so that a signal right after the change still restores it
            try:
                signal.signal(signum, handler)
            except ValueError:  # outside the main thread, where Python runs no signal handler
                replaced.pop()
                break
        yield
    finally:
        for signum, previous in reversed(replaced):
            signal.signal(signum, previous)


def prepare(context: RunContext, candidate: Candidate, say: Say) -> Ready | None:
    """The candidate's key, rates and worst case, or None after saying why it is skipped or refused.

    A candidate that has a result is skipped, also when it has a marker. One that has a marker but no
    result is refused: an earlier run of it may have spent money that no result file records. A
    candidate that the preregistration did not admit is refused, whatever is left now: the
    preregistration fixed the admissions before any model call.
    """
    result_path = context.out_dir / f"{candidate.id}.json"
    if result_path.exists():
        say(f"skipped: {result_path} already exists, and a result is never overwritten")
        return None
    if has_marker(context.out_dir, candidate.id):
        say(
            f"refused: it has a marker ({marker_path(context.out_dir, candidate.id).name}) but no result, so an "
            "earlier run of it may have spent money that no result file records; to run it, preregister again into "
            "a new directory with all the spend so far given as --prior-spend-usd (the README's rule after a hard kill)"
        )
        return None
    row = context.preregistered.get(candidate.id, {})
    if row.get("admitted") is not True:
        reason = row.get("refusal") or "no reason recorded"
        say(f"refused: the preregistration did not admit it ({reason}); preregister again into a new directory")
        return None
    found = context.keys.get(candidate.key_variable)
    if found is None:
        where = "the environment" if context.env_file is None else "the env file or the environment"
        say(f"skipped: {candidate.key_variable} is not set in {where}")
        return None
    say(f"{candidate.key_variable} read from the {found.source}")
    admission = admit(context.inputs, candidate, context.allowance)
    if admission.rates is None or admission.projected_usd is None:
        say(f"refused: {admission.refusal}")
        return None
    return Ready(found, admission.rates, admission.projected_usd)


def spend_at_start(context: RunContext, candidate: Candidate, reserved: float, limit: float | None) -> dict[str, Any]:
    """What a candidate starts under: its route's approval, both remainders, its reservation and its meter limit."""
    approval = context.inputs.config.approval_for(candidate.provider)
    return {
        "route": candidate.route,
        "provider": candidate.provider,
        "approved_spend_usd": None if approval is None else approval.usd,
        "remaining_approved_usd_at_start": round(context.allowance.route_left_usd(candidate.provider), 6),
        "remaining_cap_usd_at_start": round(context.allowance.cap_left_usd, 6),
        "reserved_worst_case_usd": usd_ceiling(reserved),
        "meter_limit_usd": None if limit is None else usd_ceiling(limit),
    }


def record_unstarted(
    context: RunContext,
    progress: Progress,
    candidate: Candidate,
    reason: str,
    model_identity: dict[str, Any] | None = None,
) -> None:
    """Record a candidate that could not start, because its client could not be built or its marker could not be
    written whole: an error result with the reason that ran no case and spent nothing.

    The caller holds the candidate's marker (claim), since only the run that holds it writes the candidate's
    result. The candidate is registered as an entry without a session before its result is written (finish), so
    that a write that fails, or that a stop cuts short, is tried once more after the stop and, when it fails, is
    reported with the cost it committed, none (finish_all), as every entry's is.
    """
    now = context.runtime.now()
    price = context.inputs.config.price_for(candidate)
    spend = spend_at_start(context, candidate, 0.0, None)
    unstarted = CasePhase("error", reason, now, now, ())
    entry = Entry(candidate, price, None, 0.0, spend, unstarted, 0.0, model_identity=model_identity)
    progress.entries.append(entry)  # registered before its write, so that whatever stops the run writes it
    progress.step = f"writing the result of {candidate.id}"
    finish(context, entry)


def look_up_identity(context: RunContext, client: ModelClient, say: Say) -> Lookup:
    """The model's identity from its provider's Models API, read once before its cases, and a billing stop's reason.

    The identity is None for a client without a Models API (test doubles). Both route clients have one,
    and both lookups are free: ClaudeClient.model_identity (models.retrieve; Claude ids carry no date
    suffix, so the record keeps the release time the API reports) and GeminiClient.model_identity
    (models.get: the model's name, version and display name). The record keeps when the identity was
    read. A failed lookup is recorded and reported, and the cases still run, unless it failed with a
    billing stop (only the Claude API has one), an access error, a transport error or a timeout.
    A billing stop's reason comes back, decided before anything about it is printed, with the line that
    reports the failed lookup in report, for the caller to print with the stop's lines, so that a print
    that fails cannot turn the billing stop into another stop. An access error (the API does not accept
    the key or the model), a transport error or a timeout (the API cannot be reached, as from a machine
    that needs a proxy) refuses the candidate (refusal) before its marker and its first paid request:
    its cases could only repeat that failure, uncharged and unmeasured for an access error, and each
    charged at its bound for a connection that never reached the API. Nothing was spent, so no marker or
    result is written and the candidate can run into the same directory once the cause is fixed.
    The lookup is a wait that a stop signal interrupts at once (the interrupt is raised, not recorded).
    """
    lookup = getattr(client, "model_identity", None)
    if not callable(lookup):
        return Lookup(None)
    read_at = timestamp(context.runtime.now())
    try:
        with context.runtime.waiting():
            identity = {str(name): value for name, value in lookup().items()}
    except Exception as failure:  # degrade and report: the identity stays unread
        reason = failure_excerpt(failure, context.redact)
        unread = {"read_at": read_at, "error": reason}
        line = f"model identity not read: {reason}"
        if isinstance(failure, ProviderError) and failure.kind == "billing_stop":  # decided first, printed later
            return Lookup(unread, excerpt(failure.detail, context.redact, DETAIL_LIMIT), (line,))
        kind = failure.kind if isinstance(failure, ProviderError) else None
        say(line)
        if kind in LOOKUP_REFUSALS:  # nothing is sent, reserved or marked for the candidate
            cause = "does not accept the key or the model" if kind == "access_error" else "could not be reached"
            refusal = (
                f"its Models API lookup failed with {kind}, so the API {cause}; no paid request is sent, no marker or "
                "result is written, and it can run into this directory once the cause is fixed"
            )
            return Lookup(unread, refusal=refusal)
        return Lookup(unread)  # the cases still run
    recorded = {name: None if value is None else excerpt(value, context.redact) for name, value in identity.items()}
    if "id" in recorded:  # the Claude API: the id the alias resolves to and its release time
        say(f"model identity read: {recorded.get('id')}, created at {recorded.get('created_at')}")
    else:  # the Gemini API: the model's name, version and display name
        say(
            f"model identity read: {recorded.get('name')}, version {recorded.get('version')}, display name "
            f"{recorded.get('display_name')}"
        )
    return Lookup({**recorded, "read_at": read_at, "error": None})


def begin(
    context: RunContext, candidate: Candidate, ready: Ready, client: ModelClient, pause: float, say: Say
) -> Entry | Unstarted:
    """Read the model's identity, print the case phase's first line, create the candidate's marker, reserve its worst
    case and run its case phase.

    The identity lookup costs nothing and comes first. The "running N cases" line comes before the marker,
    so that a print that fails there (a closed terminal, a dead pipe) leaves no marker behind; a lookup that
    met a billing stop runs no case and prints nothing: it prints no such line, and the line that reports
    the failed lookup goes with the stop's lines (report). Then the marker is created (claim): right
    before the first paid request or, after a billing stop in the lookup, before the entry that records
    the stop, since only the run that holds a candidate's marker writes its result. After a billing stop in
    the lookup nothing is reserved and no case runs: the entry's case phase is stopped_by_billing with
    the reason, or, when this run does not hold the marker, Unstarted carries the reason so that the run
    still stops. When the marker is not written whole, no paid request is sent and nothing is reserved,
    and Unstarted says why, for the caller to record. Everything else that the entry needs is made before
    the marker, so that once this run holds it only the reservation and the case phase come before the
    entry is returned. The case phase returns however it ends (an exit request comes back inside it, and a
    stop signal is raised only inside a wait or at a checkpoint of the phase, StopSignals), so nothing
    stops the run before the caller registers the entry, and whatever stops the run then writes its result.
    A lookup that met an access error, a transport error or a timeout returns Unstarted with Lookup.refusal
    before its "running N cases" line is printed and before anything is marked or reserved.
    """
    config = context.inputs.config
    price = config.price_for(candidate)
    paid = price.billing == "per_token"
    style = style_for(candidate)
    lookup = look_up_identity(context, client, say)
    identity = lookup.identity
    if lookup.billing_stop is not None:  # no case runs and nothing is reserved: an entry records the stop
        now = context.runtime.now()
        session = Session(client, SpendMeter(0.0), ready.rates, context.redact, candidate.max_output_tokens, say, style)
        spend = spend_at_start(context, candidate, 0.0, None)
        stopped = CasePhase("stopped_by_billing", lookup.billing_stop, now, now, (), report=lookup.report)
        claimed = claim(context, candidate)
        if not claimed.holds:  # the run still stops, but this run writes no result for the candidate
            reason = (
                f"its Models API lookup met a billing stop, and {claimed.why_no_result()}; no result is written for "
                "it here"
            )
            return Unstarted(reason, False, identity, lookup.billing_stop, lookup.report)
        return Entry(candidate, price, session, 0.0, spend, stopped, pause, model_identity=identity)
    if lookup.refusal is not None:  # the API refused the key or the model, or could not be reached: nothing more
        return Unstarted(lookup.refusal, False, identity)
    say(f"running {len(context.inputs.case_file.cases)} cases on {candidate.model}")  # before the marker
    reserved = ready.projected_usd if paid else 0.0
    limit = reserved + METER_SLACK_USD if paid else None
    spend = spend_at_start(context, candidate, reserved, limit)
    session = Session(client, SpendMeter(limit), ready.rates, context.redact, candidate.max_output_tokens, say, style)
    claimed = claim(context, candidate)
    if claimed.outcome == "incomplete":  # it holds the candidate: recorded as an error with no cost
        reason = "its marker was created but could not be written whole, so no paid request was sent"
        return Unstarted(f"{reason}: {claimed.failure}", True, identity)
    if not claimed.holds:
        reason = f"{claimed.why_no_result()}; no paid request is sent and no result is written for it here"
        return Unstarted(reason, False, identity)
    if paid:
        context.allowance.reserve(candidate.provider, reserved)
    case_phase = context.harness.run_cases(session)
    return Entry(candidate, price, session, reserved, spend, case_phase, pause, model_identity=identity)


def claim(context: RunContext, candidate: Candidate) -> Claim:
    """Create the candidate's marker (markers.create_marker) and say whether this run now holds the candidate.

    A marker that already exists appeared after prepare checked for it, so another run took the candidate
    into this directory and writes its result (taken). A marker whose file was created but not written
    whole still holds the candidate (incomplete); one whose file could not be created holds nothing
    (failed). An interrupt or an exit request during the write is raised again, with the file removed.
    """
    path = marker_path(context.out_dir, candidate.id)
    text = marker_text(candidate.id, timestamp(context.runtime.now()), context.preregistration["sha256"])
    try:
        create_marker(path, text)
    except FileExistsError:
        return Claim("taken", path.name)
    except IncompleteMarkerError as incomplete:
        return Claim("incomplete", path.name, failure_excerpt(incomplete.failure, context.redact))
    except OSError as failure:
        return Claim("failed", path.name, failure_excerpt(failure, context.redact))
    return Claim("held", path.name)


def write_result(
    context: RunContext,
    candidate: Candidate,
    price: Price,
    run: CandidateRun,
    spend: dict[str, Any],
    model_identity: dict[str, Any] | None,
) -> tuple[Path, str, dict[str, Any]]:
    """Write the candidate's result file; returns its path, the SHA-256 of its bytes and its summary."""
    config = context.inputs.config
    document = result_document(
        candidate=candidate,
        price=price,
        style=style_for(candidate),
        run=run,
        gate=config.gate,
        sustained=config.sustained_rate,
        cases=len(context.inputs.case_file.cases),
        preregistration=context.preregistration,
        spend=spend,
        model_identity=model_identity,
    )
    path = context.out_dir / f"{candidate.id}.json"
    return path, write_json(path, document), document["summary"]


def report_result(say: Say, run: CandidateRun, path: Path, digest: str, summary: dict[str, Any]) -> None:
    say(
        f"{run.status}: {summary['passes']} of {summary['n']} cases passed (gate {summary['required_passes']}, "
        f"verdict {summary['pass_gate']}); p95 latency {summary['p95_latency_ms']} ms; sustained rate "
        f"{summary['sustained_requests_per_minute']} requests per minute (threshold "
        f"{summary['sustained_rate_threshold_rpm']:g}, verdict {summary['sustained_rate_gate']}); "
        f"A-3 verdict {summary['a3_gate']}; list-price cost USD {summary['cost_usd']:.6f}"
    )
    if run.error is not None:
        say(f"error: {run.error}")
    say(f"result written: {path} (sha256 {digest})")


def finish(context: RunContext, entry: Entry, stop: RunStop | None = None) -> str:
    """Write the entry's result file, give back the unused part of its reservation and close its client; returns its
    status.

    A result is written once the candidate is done: its phases ran, or the run stopped. So the candidate's client,
    which its session holds, is closed once its result is written; run_schedule closes it in any case.

    stop is why the run stopped, when it stopped before the entry's phases were done. This run holds the
    candidate's marker, so it alone writes this result. A file already at the result's path counts as
    written only when this entry started a write of it earlier (write_started: an interrupt cut this
    function short once the file was in place) and the file is a result of this harness for the
    candidate under the preregistration. Anything else there is never overwritten, and the write fails,
    so that the cost is reported (report_lost) instead of being taken for one that another file records.
    """
    say = context.speaker(entry.candidate)
    run = CandidateRun(
        entry.case_phase,
        entry.probe_phase,
        entry.committed_usd(),
        entry.pause_before_cases,
        entry.pause_before_probe,
        stop,
    )
    result_path = context.out_dir / f"{entry.candidate.id}.json"
    if result_path.exists():
        own = entry.write_started and holds_result(result_path, entry.candidate.id, context.preregistration["sha256"])
        if not own:
            raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), str(result_path))
        entry.written = True
        close_entry_client(entry)
        say(f"result already written: {result_path}")
        return run.status
    entry.write_started = True
    path, digest, summary = write_result(context, entry.candidate, entry.price, run, entry.spend, entry.model_identity)
    entry.written = True
    close_entry_client(entry)
    if entry.reserved_usd:
        context.allowance.settle(entry.candidate.provider, entry.reserved_usd, run.committed_usd)
    report_result(say, run, path, digest, summary)
    return run.status


def close_entry_client(entry: Entry) -> None:
    """Close the client of a candidate whose result is written: it sends nothing more."""
    if entry.session is not None:
        close_client(entry.session.client)


def finish_all(context: RunContext, entries: Sequence[Entry], stop: RunStop) -> list[BaseException]:
    """After the run stopped: write the result of every entry that has none yet, with what it measured.

    Each write is tried on its own, and whatever one of them raises never keeps the others from being
    written. A result that cannot be written is reported with the cost its candidate committed,
    which then is in no result file; an entry whose write failed before the run stopped is tried once
    more. An interrupt or an exit request raised during a write (a BaseException that is not an
    Exception) is noted, the write it cut short is tried once more, and every one noted is returned
    for the caller to act on once every write was tried.
    """
    arrived: list[BaseException] = []
    for entry in entries:
        tries = 0
        while not entry.written and tries < 2:
            tries += 1
            try:
                finish(context, entry, stop)
            except Exception as failure:  # the write failed: report it and go on with the next entry
                if not entry.written:
                    report_lost(context, entry, failure)
                break
            except BaseException as failure:  # an interrupt or an exit request: noted, and the write tried again
                arrived.append(failure)
                if not entry.written and tries == 2:
                    report_lost(context, entry, failure)
    return arrived


def report_lost(context: RunContext, entry: Entry, failure: BaseException) -> None:
    """Report a result that could not be written, with the list-price cost its candidate committed."""
    context.warn(
        f"error: [{entry.candidate.id}] its result could not be written ({failure_excerpt(failure, context.redact)}); "
        f"the list-price cost it committed, USD {entry.committed_usd():.6f}, is in no result file: "
        f"count it in --prior-spend-usd {entry.candidate.provider}=USD when you preregister again"
    )


def prior_spend_item(text: str) -> tuple[str, float]:
    """One --prior-spend-usd value, ROUTE=USD, as a route name and an amount."""
    route, separator, amount = text.partition("=")
    if not separator or not route.strip():
        raise argparse.ArgumentTypeError("expected ROUTE=USD, for example claude_api=1.25")
    try:
        return route.strip(), float(amount)
    except ValueError:
        raise argparse.ArgumentTypeError(f"the amount given for {route.strip()} is not a number") from None


def prior_spend_by_route(items: Sequence[tuple[str, float]] | None) -> dict[str, float]:
    """The --prior-spend-usd values by route; a route given twice is a usage error."""
    spend: dict[str, float] = {}
    for route, amount in items or ():
        if route in spend:
            raise ConfigError(f"--prior-spend-usd gives {route} twice")
        spend[route] = amount
    return spend


def parse_arguments(argv: Sequence[str] | None) -> argparse.Namespace:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH, help="bake-off configuration (JSON)")
    common.add_argument("--out-dir", type=Path, required=True, help="directory of the preregistration and results")
    parser = argparse.ArgumentParser(
        prog="python -m spikes.a3_bakeoff",
        description=(
            "Spike A-3: model bake-off on the project's draft tool schemas (plan Section 13; ADR 0006, ADR 0036)."
        ),
    )
    commands = parser.add_subparsers(dest="command", required=True)
    preregistration = commands.add_parser(
        "preregister", parents=[common], help="validate, project costs and write the preregistration; no key, no call"
    )
    preregistration.add_argument(
        "--prior-spend-usd",
        type=prior_spend_item,
        action="append",
        metavar="ROUTE=USD",
        help=(
            "paid model spend so far, by route: claude_api or gemini_api (counted against that route's approved "
            f"spend and the cap) or {OTHER_SPEND} (counted against the cap only); repeatable"
        ),
    )
    run_command = commands.add_parser("run", parents=[common], help="run candidates and write one result file each")
    run_command.add_argument(
        "--candidate", action="append", metavar="ID", help="candidate id from the configuration; repeatable"
    )
    run_command.add_argument(
        "--env-file", type=Path, help="dotenv-style file; only ANTHROPIC_API_KEY and GEMINI_API_KEY are read from it"
    )
    return parser.parse_args(argv)


def main(
    argv: Sequence[str] | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    client_factory: ClientFactory = build_client,
    runtime: Runtime | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> int:
    out = sys.stdout if stdout is None else stdout
    err = sys.stderr if stderr is None else stderr
    arguments = parse_arguments(argv)
    try:
        inputs = load_inputs(arguments.config)
        if arguments.command == "preregister":
            spend = prior_spend_by_route(arguments.prior_spend_usd)
            return preregister(inputs, arguments.out_dir, spend, runtime or Runtime(), out)
        return run(
            inputs,
            arguments,
            os.environ if environ is None else environ,
            client_factory,
            runtime or Runtime(),
            out,
            err,
        )
    except ConfigError as error:
        print(f"error: {error}", file=err)
        return EXIT_CONFIG


def release_standard_streams(streams: Sequence[TextIO | None] | None = None) -> None:
    """Flush the standard streams (sys.stdout and sys.stderr by default), best effort, before the interpreter exits.

    Python flushes sys.stdout and sys.stderr once more while it shuts down and exits with status 120 when
    that flush fails, which would replace the run's own exit status: after a closed terminal, whose every
    write fails with EIO, 129 would read 120. A stream whose flush fails here gets its file descriptor
    pointed at the null device, so that what it still holds is dropped and the flush at shutdown
    succeeds. Nothing here raises.
    """
    for stream in (sys.stdout, sys.stderr) if streams is None else streams:
        if stream is None:
            continue
        try:
            stream.flush()
        except Exception:  # the stream cannot take its output any more: point it at the null device
            with contextlib.suppress(Exception):
                null = os.open(os.devnull, os.O_WRONLY)
                try:
                    os.dup2(null, stream.fileno())
                finally:
                    os.close(null)
                stream.flush()


def process_main(
    argv: Sequence[str] | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    client_factory: ClientFactory = build_client,
    runtime: Runtime | None = None,
) -> int:
    """main() on the process's own standard streams, as python -m spikes.a3_bakeoff runs it: whatever main() returns
    or raises, the standard streams are released afterwards (release_standard_streams), so that the exit status
    stays the run's own."""
    try:
        return main(argv, environ=environ, client_factory=client_factory, runtime=runtime)
    finally:
        release_standard_streams()
