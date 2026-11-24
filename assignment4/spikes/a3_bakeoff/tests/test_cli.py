"""The command line end to end; CannedClient and FakeModelClient (test doubles) stand in for the providers."""

import contextlib
import errno
import functools
import hashlib
import io
import json
import os
import re
import select
import signal
import subprocess
import sys
import tempfile
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any
from unittest import mock

from .. import cli as cli_module
from .. import harness as harness_module
from ..cases import TOOL_CHOICE_SCOPE, TOOL_PASS_RULE
from ..cli import CUT_SHORT, STOP_SIGNALS, StopSignals, main, release_standard_streams, signals_handled
from ..config import DEFAULT_CONFIG_PATH, PACKAGE_DIRECTORY, Candidate, ClaudeCandidate, ConfigError
from ..harness import Runtime, SignalInterrupt, signal_name
from ..keys import REDACTED, Redactor, Secret, load_keys
from ..localpaths import LOCAL_PATH
from ..markers import create_marker, marker_path
from ..providers import (
    ClientFactory,
    FailureKind,
    ModelClient,
    ModelReply,
    ModelRequest,
    ProviderError,
    RefusedEnvironmentError,
    build_client,
)
from ..results import PREREGISTRATION_NAME, RESULT_SCHEMA, recorded_spend, write_json
from .fakes import (
    FIXED_NOW,
    SENTINEL_ANTHROPIC,
    SENTINEL_GEMINI,
    CannedClient,
    FakeClock,
    FakeModelClient,
    OfflineTestCase,
    anthropic_environment,
)
from .test_config import CLAUDE_APPROVAL_RECORD, GEMINI_APPROVAL_RECORD

GEMINI = ("gemini-3-5-flash-lite", "gemini-3-1-flash-lite")
CLAUDE = ("claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5")
CANDIDATES = (*GEMINI, *CLAUDE)
BOTH_KEYS = {"ANTHROPIC_API_KEY": SENTINEL_ANTHROPIC, "GEMINI_API_KEY": SENTINEL_GEMINI}
# Phases that follow another phase on the same key pause first: the second Gemini and the later Claude candidates.
PAUSED = ("gemini-3-1-flash-lite", "claude-sonnet-5-5", "claude-opus-5-5")
IDENTITY = {
    "requested_model": "claude-test-model",
    "id": "claude-test-model",
    "display_name": "Claude Test",
    "lifecycle": "active",
    "created_at": "2026-10-01T00:00:00Z",
}
BILLING_CAUSE = "the spend limit is reached (HTTP 429, error_code enforced_spend_limit_reached)"
# A billing stop's reason as the results record it: its detail, redacted.
BILLING_REASON = f"{BILLING_CAUSE}: over the limit for {REDACTED}"
# The signals a run must take, fixed here rather than read from the harness (cli.STOP_SIGNALS): the guard of the
# tests that send signals covers all three, so that a narrowed set in the harness fails a test instead of ending the
# test run.
GUARDED_SIGNALS: tuple[int, ...] = tuple(
    int(getattr(signal, name)) for name in ("SIGINT", "SIGTERM", "SIGHUP") if hasattr(signal, name)
)
# The directory that holds the spikes package, from which a child process imports it.
PACKAGE_ROOT = Path(cli_module.__file__).resolve().parents[2]
WAITING = b"waiting for the hang-up"
# A child process of test_a_process_whose_terminal_closes_during_a_case_phase_exits_129: the command line as
# python -m spikes.a3_bakeoff runs it (process_main), on this test's pseudo-terminal, with test doubles for the
# providers and the clock and sentinel keys. Its third candidate's tenth request says so and waits for a signal (a
# failsafe ends the wait after 60 seconds). The result of its first candidate cannot be written (a stand-in for a
# full disk, which first writes the file named by its third argument), so the final writes report that result on the
# error stream after the hang-up. It refuses the network as OfflineTestCase does.
CLOSED_TERMINAL_CHILD = f"""
import errno
import os
import socket
import sys
import time
from pathlib import Path

def refuse(*_arguments, **_options):
    raise AssertionError("a bake-off test tried to use the network")

socket.socket.connect = refuse
socket.socket.connect_ex = refuse
socket.getaddrinfo = refuse

from spikes.a3_bakeoff import cli
from spikes.a3_bakeoff.cli import process_main
from spikes.a3_bakeoff.results import write_json
from spikes.a3_bakeoff.tests.fakes import SENTINEL_ANTHROPIC, SENTINEL_GEMINI, CannedClient, FakeClock

clock = FakeClock()
config, out_dir, attempted = sys.argv[1], sys.argv[2], Path(sys.argv[3])
lost = Path(out_dir) / "{GEMINI[0]}.json"

def write_or_fail(path, document):
    if path == lost:
        attempted.write_text("the write was attempted\\n", encoding="ascii")
        raise OSError(errno.ENOSPC, "No space left on device")
    return write_json(path, document)

cli.write_json = write_or_fail

class WaitingClient(CannedClient):
    def send(self, request):
        if self.requests == 9:
            os.write(1, {WAITING!r} + b"\\n")
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                time.sleep(0.01)
            raise AssertionError("no signal arrived")
        return super().send(request)

def factory(candidate, key, timeout, redact):
    return WaitingClient(clock) if candidate.id == "{CLAUDE[0]}" else CannedClient(clock)

keys = {{"ANTHROPIC_API_KEY": SENTINEL_ANTHROPIC, "GEMINI_API_KEY": SENTINEL_GEMINI}}
arguments = ["run", "--config", config, "--out-dir", out_dir]
arguments += ["--candidate", "{GEMINI[0]}", "--candidate", "{GEMINI[1]}", "--candidate", "{CLAUDE[0]}"]
raise SystemExit(process_main(arguments, environ=keys, client_factory=factory, runtime=clock.runtime()))
"""


def billing_stop() -> ProviderError:
    """A billing stop as ClaudeClient raises one; its detail names a sentinel key, which must never be recorded."""
    return ProviderError("billing_stop", f"{BILLING_CAUSE}: over the limit for {SENTINEL_ANTHROPIC}", 429)


class BrokenPipeStream(io.StringIO):
    """Test double of an output stream whose reader went away: every write fails from the first that holds trigger."""

    def __init__(self, trigger: str) -> None:
        super().__init__()
        self._trigger = trigger
        self.broken = False

    def write(self, text: str) -> int:
        if self.broken or self._trigger in text:
            self.broken = True
            raise BrokenPipeError(errno.EPIPE, "Broken pipe")
        return super().write(text)


class SignallingStream(io.StringIO):
    """Test double of an error stream: writing the trigger sends this process a real signal, SIGINT by default, as a
    second Ctrl-C does; signal.raise_signal delivers it to the main thread before the write goes on."""

    def __init__(self, trigger: str, signum: int = signal.SIGINT) -> None:
        super().__init__()
        self._trigger = trigger
        self._signum = signum
        self.signalled = False

    def write(self, text: str) -> int:
        if self._trigger in text and not self.signalled:
            self.signalled = True
            signal.raise_signal(self._signum)
        return super().write(text)


class InterruptingClient:
    """Test double of a ModelClient: a CannedClient that raises failure, an interrupt by default, after N answers."""

    def __init__(self, clock: FakeClock, answers: int, failure: BaseException | None = None) -> None:
        self._inner = CannedClient(clock)
        self._answers = answers
        self._failure = failure

    def send(self, request: ModelRequest) -> ModelReply:
        if self._inner.requests >= self._answers:
            raise KeyboardInterrupt if self._failure is None else self._failure
        return self._inner.send(request)


class ClosingClient(CannedClient):
    """Test double of a route client: a CannedClient with a close method, which notes for each close whether its
    candidate's result existed then, and which refuses a request after a close. failure, when given, is raised once
    answers requests were answered. events, when given, is shared by several such clients: each notes there, in
    order, every request it gets ("case" or "probe") and every close, with its candidate's id."""

    def __init__(
        self,
        clock: FakeClock,
        result: Path,
        failure: BaseException | None = None,
        answers: int = 0,
        events: list[tuple[str, str]] | None = None,
    ) -> None:
        super().__init__(clock)
        self.result = result
        self.closes: list[bool] = []
        self._failure = failure
        self._answers = answers
        self.events: list[tuple[str, str]] = [] if events is None else events

    def close(self) -> None:
        self.closes.append(self.result.exists())
        self.events.append(("close", self.result.stem))

    def send(self, request: ModelRequest) -> ModelReply:
        if self.closes:
            raise AssertionError("a request was sent after the client was closed")
        self.events.append(("probe" if request.max_output_tokens else "case", self.result.stem))
        if self._failure is not None and self.requests >= self._answers:
            raise self._failure
        return super().send(request)


class ClosingLookupClient(ClosingClient):
    """Test double of a route client: a ClosingClient whose Models API lookup raises failure (an exception, or an
    interrupt as a stop signal raises one inside the lookup's wait)."""

    def __init__(self, clock: FakeClock, result: Path, failure: BaseException, events: list[tuple[str, str]]) -> None:
        super().__init__(clock, result, events=events)
        self._lookup_failure = failure

    def model_identity(self) -> dict[str, str | None]:
        self.events.append(("identity", self.result.stem))
        raise self._lookup_failure


class IdentifiedClient(CannedClient):
    """Test double of a ClaudeClient: a CannedClient that also answers the Models API lookup, or fails it."""

    def __init__(self, clock: FakeClock, events: list[str], failure: Exception | None = None) -> None:
        super().__init__(clock)
        self._events = events
        self._failure = failure

    def model_identity(self) -> dict[str, str | None]:
        self._events.append("identity")
        if self._failure is not None:
            raise self._failure
        return dict(IDENTITY)

    def send(self, request: ModelRequest) -> ModelReply:
        self._events.append("request")
        return super().send(request)


class SignallingIdentityClient(IdentifiedClient):
    """Test double of a ClaudeClient: an IdentifiedClient whose Models API lookup first sends this process a real
    signal, which signal.raise_signal delivers to the main thread, which waits in the lookup, at once."""

    def __init__(self, clock: FakeClock, signum: int) -> None:
        super().__init__(clock, [])
        self._signum = signum

    def model_identity(self) -> dict[str, str | None]:
        signal.raise_signal(self._signum)
        return super().model_identity()


class MarkerWatchingClient(IdentifiedClient):
    """Test double of a ClaudeClient: an IdentifiedClient that notes whether the candidate's marker exists when the
    Models API is asked and when the first paid request is sent, and what the marker says then."""

    def __init__(self, clock: FakeClock, marker: Path) -> None:
        super().__init__(clock, [])
        self._marker = marker
        self.at_lookup: bool | None = None
        self.at_first_request: bool | None = None
        self.text: str | None = None

    def model_identity(self) -> dict[str, str | None]:
        self.at_lookup = self._marker.exists()
        return super().model_identity()

    def send(self, request: ModelRequest) -> ModelReply:
        if self.at_first_request is None:
            self.at_first_request = self._marker.exists()
            self.text = self._marker.read_text(encoding="ascii") if self.at_first_request else None
        return super().send(request)


class SignallingClock:
    """Test double of the wall clock (Runtime.now): every reading gives FIXED_NOW, but once armed, its next reading
    first sends this process a real signal, which signal.raise_signal delivers to the main thread at once. So a
    signal comes at a chosen point of the run, outside any wait: the first reading after a client armed it."""

    def __init__(self, signum: int) -> None:
        self._signum = signum
        self.armed = False
        self.sent = 0

    def now(self) -> datetime:
        if self.armed:
            self.armed = False
            self.sent += 1
            signal.raise_signal(self._signum)
        return FIXED_NOW

    def runtime(self, clock: FakeClock) -> Runtime:
        return Runtime(monotonic=clock.monotonic, sleep=clock.sleep, now=self.now)


class ClosingAtNextReading:
    """Test double of the monotonic clock (Runtime.monotonic): once armed, its next reading sets closed, so that every
    later write of a TerminalStream or a DeadPipeStream on that event fails, and sends this process a real signal
    (signal.raise_signal delivers it to the main thread at once), as closing a terminal window does with SIGHUP and a
    Ctrl-C that also ends the reader of a pipe does with SIGINT. An ArmingClient arms it at a request, so that the
    reading comes right after that request returns, outside any wait, and the signal stays pending."""

    def __init__(self, clock: FakeClock, closed: threading.Event, signum: int) -> None:
        self._clock = clock
        self._closed = closed
        self._signum = signum
        self.armed = False
        self.sent = 0

    def monotonic(self) -> float:
        if self.armed:
            self.armed = False
            self.sent += 1
            self._closed.set()
            signal.raise_signal(self._signum)
        return self._clock.monotonic()

    def runtime(self) -> Runtime:
        return Runtime(monotonic=self.monotonic, sleep=self._clock.sleep, now=lambda: FIXED_NOW)


class SignallingClient(CannedClient):
    """Test double of a ModelClient: a CannedClient that sends this process a real signal when its (answers + 1)-th
    request arrives; signal.raise_signal delivers it to the main thread, which runs the case phase, at once. Given
    then, a SignallingClock, it first arms that clock, so that a second signal follows at its next reading."""

    def __init__(self, clock: FakeClock, answers: int, signum: int, then: SignallingClock | None = None) -> None:
        super().__init__(clock)
        self._answers = answers
        self._signum = signum
        self._then = then

    def send(self, request: ModelRequest) -> ModelReply:
        if self.requests == self._answers:
            if self._then is not None:
                self._then.armed = True
            signal.raise_signal(self._signum)
        return super().send(request)


class ArmingClient(CannedClient):
    """Test double of a ModelClient: a CannedClient that arms a SignallingClock or a ClosingAtNextReading when its
    (answers + 1)-th request arrives and answers it as usual, so that a signal comes at the clock's next reading."""

    def __init__(self, clock: FakeClock, answers: int, then: SignallingClock | ClosingAtNextReading) -> None:
        super().__init__(clock)
        self._answers = answers
        self._then = then

    def send(self, request: ModelRequest) -> ModelReply:
        if self.requests == self._answers:
            self._then.armed = True
        return super().send(request)


class TerminalStream(io.StringIO):
    """Test double of an output stream on a terminal: once its terminal hung up, every write fails with EIO, as every
    write to a terminal that was closed does."""

    def __init__(self, hung_up: threading.Event) -> None:
        super().__init__()
        self._hung_up = hung_up

    def write(self, text: str) -> int:
        if self._hung_up.is_set():
            raise OSError(errno.EIO, "Input/output error")
        return super().write(text)


class DeadPipeStream(TerminalStream):
    """Test double of an output stream into a pipe whose reader (tee, for example) ended with the same Ctrl-C that
    stops the run: once closed is set, every write fails with EPIPE."""

    def write(self, text: str) -> int:
        if self._hung_up.is_set():
            raise BrokenPipeError(errno.EPIPE, "Broken pipe")
        return io.StringIO.write(self, text)


class ClosingStream(TerminalStream):
    """Test double of an output stream on a terminal that is closed while the line that holds trigger is written: this
    process first gets a real signal, SIGHUP as a rule (signal.raise_signal delivers it to the main thread at once,
    and it stays pending, since no wait is under way), and then that write and every later one fails with EIO."""

    def __init__(self, hung_up: threading.Event, trigger: str, signum: int) -> None:
        super().__init__(hung_up)
        self._trigger = trigger
        self._signum = signum

    def write(self, text: str) -> int:
        if not self._hung_up.is_set() and self._trigger in text:
            self._hung_up.set()
            signal.raise_signal(self._signum)
        return super().write(text)


class RaisingAfterSignalStream(io.StringIO):
    """Test double of an output stream: writing the line that holds trigger first sends this process a real signal,
    which stays pending, since no wait is under way, and then raises failure in place of that write, a stand-in for
    whatever else arrives between two waits while the signal is pending (an exit request, or an interrupt that no
    signal raised). Every other write goes through."""

    def __init__(self, trigger: str, signum: int, failure: BaseException) -> None:
        super().__init__()
        self._trigger = trigger
        self._signum = signum
        self._failure = failure
        self.raised = False

    def write(self, text: str) -> int:
        if not self.raised and self._trigger in text:
            self.raised = True
            signal.raise_signal(self._signum)
            raise self._failure
        return super().write(text)


class RaisingStream(io.StringIO):
    """Test double of an output stream: writing the line that holds trigger raises failure in place of that write, a
    stand-in for an exit request or an interrupt that no signal raised arriving while that line is printed; no signal
    comes with it. Every other write goes through."""

    def __init__(self, trigger: str, failure: BaseException) -> None:
        super().__init__()
        self._trigger = trigger
        self._failure = failure
        self.raised = False

    def write(self, text: str) -> int:
        if not self.raised and self._trigger in text:
            self.raised = True
            raise self._failure
        return super().write(text)


class BillingStopClient(CannedClient):
    """Test double of a ClaudeClient: canned answers, but its (answers + 1)-th request is answered with a billing stop
    (billing_stop). Given broken, that request first sets it, so that the output stream breaks while the request is in
    flight, as when the reader of the output's pipe ends (no signal). Given then, a ClosingAtNextReading, it arms that
    clock, so that the terminal closes, or the pipe's reader ends, and a stop signal comes at the clock reading right
    after the answer, outside any wait."""

    def __init__(
        self,
        clock: FakeClock,
        answers: int,
        broken: threading.Event | None = None,
        then: ClosingAtNextReading | None = None,
    ) -> None:
        super().__init__(clock)
        self._answers = answers
        self._broken = broken
        self._then = then

    def send(self, request: ModelRequest) -> ModelReply:
        if self.requests != self._answers:
            return super().send(request)
        with self._lock:
            self.requests += 1
            self.received.append(request)
        if self._broken is not None:
            self._broken.set()
        if self._then is not None:
            self._then.armed = True
        raise billing_stop()


class HangingUpClient(CannedClient):
    """Test double of a ModelClient: a CannedClient whose (answers + 1)-th request closes the terminal, as closing a
    terminal window does: every later write to the terminal's streams fails, then this process gets a real SIGHUP
    (signal.raise_signal), which the main thread, running the case phase, takes at once."""

    def __init__(self, clock: FakeClock, answers: int, hung_up: threading.Event) -> None:
        super().__init__(clock)
        self._answers = answers
        self._hung_up = hung_up

    def send(self, request: ModelRequest) -> ModelReply:
        if self.requests == self._answers:
            self._hung_up.set()
            signal.raise_signal(signal.SIGHUP)
        return super().send(request)


class ForeignResultClient(CannedClient):
    """Test double of a ModelClient: a CannedClient that, at the first probe request, writes document to path, as
    something other than the run that holds the candidate's marker could."""

    def __init__(self, clock: FakeClock, path: Path, document: dict[str, Any]) -> None:
        super().__init__(clock)
        self._path = path
        self._document = document

    def send(self, request: ModelRequest) -> ModelReply:
        if request.max_output_tokens is not None and not self._path.exists():
            write_json(self._path, self._document)
        return super().send(request)


class HandlerWatchingClient(CannedClient):
    """Test double of a ModelClient: a CannedClient that notes the handler of each stop signal at its first request."""

    def __init__(self, clock: FakeClock) -> None:
        super().__init__(clock)
        self.handlers: dict[int, object] = {}

    def send(self, request: ModelRequest) -> ModelReply:
        if not self.handlers:
            self.handlers = {signum: signal.getsignal(signum) for signum in GUARDED_SIGNALS}
        return super().send(request)


class PoolEvents:
    """What the test doubles of one measurement tell each other: a held probe request is in flight, the pool holds
    every worker, and the pool has begun to shut down."""

    def __init__(self) -> None:
        self.in_flight = threading.Event()
        self.submitted = threading.Event()
        self.shutting_down = threading.Event()


class WatchedPool(ThreadPoolExecutor):
    """Test double of the measurement's thread pool: a real ThreadPoolExecutor that sets events.submitted once it holds
    every worker and events.shutting_down when it begins to shut down. Given signum, it sends that real signal to this
    process in place of submitting the second worker, once the first worker's request is in flight; raise_signal
    delivers it to the main thread, which submits the workers, before it goes on."""

    def __init__(self, max_workers: int, events: PoolEvents, signum: int | None = None) -> None:
        super().__init__(max_workers=max_workers)
        self._events = events
        self._signum = signum
        self._workers = max_workers
        self._submitted = 0

    def submit[**P, T](self, fn: Callable[P, T], /, *args: P.args, **kwargs: P.kwargs) -> Future[T]:
        self._submitted += 1
        if self._signum is not None and self._submitted == 2:
            if not self._events.in_flight.wait(timeout=10):
                raise AssertionError("the first worker never sent its request")
            signal.raise_signal(self._signum)
        future = super().submit(fn, *args, **kwargs)
        if self._submitted == self._workers:
            self._events.submitted.set()
        return future

    def shutdown(self, wait: bool = True, *, cancel_futures: bool = False) -> None:
        self._events.shutting_down.set()
        super().shutdown(wait=wait, cancel_futures=cancel_futures)


class HeldProbeClient(CannedClient):
    """Test double of a ModelClient: canned answers, except for the first `held` probe requests of the measurement.

    Each of those sets events.in_flight and waits until all of them are in flight. Given signum, the first then waits
    until the pool holds every worker and sends that real signal to the main thread of this process
    (signal.pthread_kill). Each returns its answer only once the pool begins to shut down, which the measurement does
    only after it has told its workers to stop. Every later probe request is answered at once, so that a request sent
    after the stop shows in probes.
    """

    def __init__(self, clock: FakeClock, events: PoolEvents, held: int, signum: int | None = None) -> None:
        super().__init__(clock)
        self._events = events
        self._held = held
        self._signum = signum
        self._barrier = threading.Barrier(held, timeout=10)
        self._probe_lock = threading.Lock()
        self.probes = 0

    def send(self, request: ModelRequest) -> ModelReply:
        if request.max_output_tokens is None:  # a request of the case phase
            return super().send(request)
        with self._probe_lock:
            self.probes += 1
            number = self.probes
        if number <= self._held:
            self._events.in_flight.set()
            self._barrier.wait()
            if number == 1 and self._signum is not None:
                if not self._events.submitted.wait(timeout=10):
                    raise AssertionError("the pool never held every worker")
                main_thread = threading.main_thread().ident
                assert main_thread is not None
                signal.pthread_kill(main_thread, self._signum)
            if not self._events.shutting_down.wait(timeout=10):
                raise AssertionError("the measurement never stopped its workers")
        return super().send(request)


class CliTest(OfflineTestCase):
    def setUp(self) -> None:
        super().setUp()
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.out_dir = self.root / "run"
        self.config_path = self.root / "bakeoff.json"
        self.write_config()
        self.clock = FakeClock()
        self.built: list[tuple[str, str]] = []
        self.clients: dict[str, ModelClient] = {}
        self.make_client: Callable[[], ModelClient] = lambda: CannedClient(
            self.clock, query=f"price {SENTINEL_ANTHROPIC}"
        )
        self.client_for: dict[str, Callable[[], ModelClient]] = {}  # a candidate's own client, else make_client

    def write_config(self, change: Callable[[dict[str, Any]], None] | None = None, *, shipped: bool = False) -> None:
        """The shipped configuration, or by default a quicker one with a short sustained-rate measurement."""
        document: dict[str, Any] = json.loads(DEFAULT_CONFIG_PATH.read_text(encoding="utf-8"))
        if not shipped:
            document["sustained_rate"].update({"window_seconds": 20.0, "concurrency": 1, "max_requests": 5})
        if change is not None:
            change(document)
        self.config_path.write_text(json.dumps(document), encoding="utf-8")

    def factory(self, candidate: Candidate, key: Secret, timeout: float, redact: Redactor) -> ModelClient:
        self.built.append((candidate.id, key.reveal()))
        client = self.client_for.get(candidate.id, self.make_client)()
        self.clients[candidate.id] = client
        return client

    def cli(
        self,
        *arguments: str,
        environ: dict[str, str] | None = None,
        out_dir: Path | None = None,
        stdout: io.StringIO | None = None,
        stderr: io.StringIO | None = None,
        factory: ClientFactory | None = None,
        runtime: Runtime | None = None,
    ) -> tuple[int, str, str]:
        out = io.StringIO() if stdout is None else stdout
        err = io.StringIO() if stderr is None else stderr
        directory = self.out_dir if out_dir is None else out_dir
        code = main(
            [*arguments[:1], "--config", str(self.config_path), "--out-dir", str(directory), *arguments[1:]],
            environ=environ or {},
            client_factory=factory or self.factory,
            runtime=self.clock.runtime() if runtime is None else runtime,
            stdout=out,
            stderr=err,
        )
        return code, out.getvalue(), err.getvalue()

    def cli_without_escape(self, *arguments: str, **options: Any) -> tuple[int, str, str]:
        """cli(), failing this test, rather than the whole test run, when an interrupt escapes the command line."""
        try:
            return self.cli(*arguments, **options)
        except KeyboardInterrupt:
            self.fail("an interrupt escaped the command line")

    @contextlib.contextmanager
    def no_escape(self) -> Iterator[None]:
        """Fail this test, rather than the whole test run, when an interrupt escapes the block."""
        try:
            yield
        except KeyboardInterrupt as interrupt:
            self.fail(f"an interrupt escaped: {interrupt!r}")

    def preregister(self, *extra: str, out_dir: Path | None = None) -> dict[str, Any]:
        code, _, err = self.cli("preregister", *extra, out_dir=out_dir)
        self.assertEqual(code, 0, err)
        directory = self.out_dir if out_dir is None else out_dir
        document: dict[str, Any] = json.loads((directory / PREREGISTRATION_NAME).read_text(encoding="utf-8"))
        return document

    def result(self, candidate_id: str, out_dir: Path | None = None) -> dict[str, Any]:
        directory = self.out_dir if out_dir is None else out_dir
        document: dict[str, Any] = json.loads((directory / f"{candidate_id}.json").read_text(encoding="utf-8"))
        return document

    def rows(self, document: dict[str, Any]) -> dict[str, dict[str, Any]]:
        return {row["id"]: row for row in document["candidates"]}

    def guard_signals(self) -> list[int]:
        """Give SIGINT, SIGTERM and SIGHUP (GUARDED_SIGNALS, not the harness's own set) handlers of this test, which
        only note a signal, and restore the earlier handlers of all three when the test ends.

        A signal that the harness failed to take then reaches one of them instead of ending the test run.
        Returns the list of the signals they noted; self.guards holds them, to check that a run restores them.
        """
        if threading.current_thread() is not threading.main_thread():
            self.skipTest("Python runs signal handlers in the main thread only")
        noted: list[int] = []
        self.guards: dict[int, object] = {}
        for signum in GUARDED_SIGNALS:
            previous = signal.signal(signum, lambda number, _frame: noted.append(number))
            self.addCleanup(signal.signal, signum, signal.SIG_DFL if previous is None else previous)
            self.guards[signum] = signal.getsignal(signum)
        return noted

    def assert_handlers_restored(self) -> None:
        for signum, guard in self.guards.items():
            self.assertIs(signal.getsignal(signum), guard, signal_name(signum))

    def test_preregistration_fixes_the_gate_and_the_threshold_without_any_key_or_call(self) -> None:
        """Checks: T-LLM-01"""
        document = self.preregister()
        self.assertEqual(document["schema"], "a4-a3-bakeoff-preregistration/5")
        self.assertEqual(document["sustained_rate"]["threshold_rpm"], 10.0)
        self.assertIn("cannot see per-day", document["sustained_rate"]["scope"])
        self.assertEqual((document["gate"]["cases"], document["gate"]["required_passes"]), (50, 48))
        self.assertEqual([row["id"] for row in document["candidates"]], list(CANDIDATES))
        self.assertTrue(all(row["admitted"] for row in document["candidates"]))
        self.assertEqual(self.built, [])
        code, _, err = self.cli("preregister")
        self.assertEqual(code, 2)
        self.assertIn("already exists", err)

    def test_the_preregistered_rules_say_when_the_probe_ends_and_what_its_verdict_needs(self) -> None:
        """The texts that the pinned preregistration carries: the probe ends at the end of its window or when its
        request budget is used up, its ceiling is 40 usable replies, 20 per minute, and its verdict needs it to have
        ended normally, not to have run its whole window.

        Checks: T-LLM-01
        """
        document = self.preregister()
        scope = " ".join(document["sustained_rate"]["scope"].split())
        for words in (
            "ends when its window of window_seconds ends or when its request budget is used up, whichever comes first",
            "so it can end long before its window does",
            "its ceiling is max_requests per window (40 usable replies, 20 per minute, with the shipped settings)",
        ):
            self.assertIn(words, scope)
        verdict = " ".join(document["gate"]["verdict_rule"].split())
        for words in (
            "sustained_rate_gate is pass or fail only when the measurement ended normally, at the end of its window or "
            "when its request budget was used up (it need not run its whole window)",
            "incomplete when it was stopped early",
        ):
            self.assertIn(words, verdict)
        self.assertNotIn("ran its whole window", verdict)

    def test_the_live_procedure_checks_one_candidate_of_each_route_alone_before_the_others(self) -> None:
        """The README's live steps: claude-haiku-5-5 alone, then one Gemini candidate alone, each read for client_error
        before the next step, which a request that the API refused would fill on every case; every candidate of the
        configuration is named exactly once."""
        readme = (PACKAGE_DIRECTORY / "README.md").read_text(encoding="utf-8")
        section = readme.split("## Run it live")[1].split("\n## ")[0]
        commands = re.findall(r"`uv run [^`]* run [^`]*`", section)
        runs = [re.findall(r"--candidate ([a-z0-9-]+)", command) for command in commands]
        self.assertEqual(runs[0], ["claude-haiku-5-5"])
        self.assertEqual(len(runs[1]), 1)
        self.assertIn(runs[1][0], GEMINI)
        self.assertEqual(sorted(name for run in runs for name in run), sorted(CANDIDATES))
        words = " ".join(section.split())
        self.assertEqual(words.count("`summary.outcomes` holds no `client_error` and every case was measured"), 2)
        self.assertIn("A `client_error` on every case means that the request was refused", words)

    def test_each_row_names_its_route_its_request_style_and_its_effort_and_every_row_states_one_tool_rule(self) -> None:
        document = self.preregister()
        rows = self.rows(document)
        for candidate_id in GEMINI:
            self.assertEqual((rows[candidate_id]["route"], rows[candidate_id]["request_style"]), (3, "portable"))
            self.assertIsNone(rows[candidate_id]["effort"])
        for candidate_id in CLAUDE:
            row = rows[candidate_id]
            self.assertEqual((row["route"], row["request_style"], row["effort"]), (4, "claude_strict", "medium"))
            self.assertEqual(row["max_output_tokens"], 6144)
        self.assertEqual({row["tool_pass_rule"] for row in rows.values()}, {TOOL_PASS_RULE})
        self.assertEqual(
            (document["gate"]["tool_pass_rule"], document["gate"]["tool_choice"]), (TOOL_PASS_RULE, TOOL_CHOICE_SCOPE)
        )
        self.assertIn("not measured", document["gate"]["tool_choice"])
        self.assertIn("enforced_spend_limit_reached", document["billing_stop_rule"])
        self.assertIn("stops the whole run at once", document["billing_stop_rule"])
        self.assertIn("is a billing stop", document["rate_limits"]["rule"])
        self.assertIn("503 UNAVAILABLE", document["rate_limits"]["rule"])
        for rule, words in (
            ("local_error_rule", ("closed client", "never charged", "could not be read, charged at its bound")),
            ("access_error_rule", ("API_KEY_INVALID", "never charged", "incomplete rather than fail")),
            ("identity_lookup_rule", ("models.get", "transport error", "no marker or result is written")),
        ):
            for word in words:
                self.assertIn(word, document[rule], rule)
        self.assertIn("MAX_TOKENS or CONTINUATION", document["gate"]["stop_rule"])
        self.assertIn("access error", document["gate"]["verdict_rule"])

    def test_a_run_needs_a_preregistration_that_matches_its_inputs(self) -> None:
        code, _, err = self.cli("run", environ=BOTH_KEYS)
        self.assertEqual(code, 2)
        self.assertIn("cannot read the preregistration", err)
        self.preregister()
        self.write_config(lambda document: document["sustained_rate"].update({"threshold_rpm": 1.0}))
        code, _, err = self.cli("run", environ=BOTH_KEYS)
        self.assertEqual(code, 2)
        self.assertIn("changed since the preregistration: config_sha256", err)
        self.assertEqual(self.built, [])

    def test_a_missing_key_skips_its_candidates_and_the_run_degrades(self) -> None:
        self.preregister()
        code, out, _ = self.cli("run", environ={"GEMINI_API_KEY": SENTINEL_GEMINI, "NVIDIA_API_KEY": "unused"})
        self.assertEqual(code, 1)
        for candidate_id in CLAUDE:
            self.assertIn(f"[{candidate_id}] skipped: ANTHROPIC_API_KEY is not set in the environment", out)
            self.assertFalse((self.out_dir / f"{candidate_id}.json").exists())
        self.assertEqual([candidate_id for candidate_id, _ in self.built], list(GEMINI))
        for candidate_id in GEMINI:
            self.assertEqual(self.result(candidate_id)["status"], "complete")

    def test_a_full_run_writes_one_result_per_candidate_and_records_no_key(self) -> None:
        """Checks: T-LLM-01"""
        preregistration = self.preregister()
        env_file = self.root / "keys-for-test.env"
        env_file.write_text(
            f"ANTHROPIC_API_KEY={SENTINEL_ANTHROPIC}\nGEMINI_API_KEY='{SENTINEL_GEMINI}'\n", encoding="utf-8"
        )
        code, out, err = self.cli("run", "--env-file", str(env_file))
        self.assertEqual(code, 0, out + err)
        self.assertEqual([candidate_id for candidate_id, _ in self.built], list(CANDIDATES))
        self.assertEqual(dict(self.built)["claude-opus-5-5"], SENTINEL_ANTHROPIC)
        self.assertEqual(dict(self.built)["gemini-3-1-flash-lite"], SENTINEL_GEMINI)
        digest = hashlib.sha256((self.out_dir / PREREGISTRATION_NAME).read_bytes()).hexdigest()
        rows = self.rows(preregistration)
        for candidate_id in CANDIDATES:
            text = (self.out_dir / f"{candidate_id}.json").read_text(encoding="utf-8")
            self.assertTrue(text.isascii())
            self.assertNotIn(SENTINEL_ANTHROPIC, text)
            self.assertNotIn(SENTINEL_GEMINI, text)
            self.assertIn(REDACTED, text)
            document = self.result(candidate_id)
            summary = document["summary"]
            self.assertEqual(document["schema"], "a4-a3-bakeoff-result/5")
            self.assertEqual((document["status"], document["preregistration"]["sha256"]), ("complete", digest))
            self.assertEqual((summary["billing_stop"], summary["cases_not_measured_billing_stop"]), (None, 0))
            self.assertEqual((summary["n"], summary["passes"], summary["required_passes"]), (50, 50, 48))
            self.assertEqual(summary["sustained_requests_per_minute"], 15.0)
            self.assertEqual((summary["pass_gate"], summary["sustained_rate_gate"], summary["a3_gate"]), ("pass",) * 3)
            self.assertTrue(summary["a3_gate_met"])
            self.assertEqual(summary["key_tier"]["tier"], "unknown")
            self.assertEqual(summary["p95_latency_ms"], 2000.0)
            self.assertGreater(summary["cost_usd"], 0.0)
            spend = document["spend"]
            self.assertEqual(spend["reserved_worst_case_usd"], rows[candidate_id]["projected_cost_usd"])
            self.assertAlmostEqual(spend["meter_limit_usd"], rows[candidate_id]["projected_cost_usd"], delta=2e-6)
        self.assertEqual(preregistration["created_at"], "2026-11-20T12:00:00Z")
        self.assertNotIn(SENTINEL_ANTHROPIC, out + err)
        self.assertNotIn(SENTINEL_GEMINI, out + err)

    def test_a_claude_result_records_its_route_its_request_style_and_its_effort(self) -> None:
        """Checks: T-LLM-01"""
        self.preregister()
        code, out, err = self.cli("run", "--candidate", CLAUDE[2], "--candidate", GEMINI[0], environ=BOTH_KEYS)
        self.assertEqual(code, 0, out + err)
        claude, gemini = self.result(CLAUDE[2]), self.result(GEMINI[0])
        self.assertEqual(
            (claude["candidate"]["effort"], claude["candidate"]["base_url"]), ("medium", "https://api.anthropic.com")
        )
        self.assertEqual(
            (claude["request_style"]["name"], gemini["request_style"]["name"]), ("claude_strict", "portable")
        )
        for document in (claude, gemini):
            style = document["request_style"]
            self.assertEqual((style["names_expected_tool"], style["tool_pass_rule"]), (True, TOOL_PASS_RULE))
            self.assertEqual(style["tool_choice"], TOOL_CHOICE_SCOPE)
        self.assertIn("no forced function-calling mode", gemini["request_style"]["description"])
        self.assertEqual(
            (claude["spend"]["route"], claude["spend"]["provider"], claude["spend"]["approved_spend_usd"]),
            (4, "claude_api", 25.0),
        )
        self.assertEqual((gemini["spend"]["route"], gemini["spend"]["approved_spend_usd"]), (3, 3.0))
        self.assertEqual((claude["model_identity"], gemini["model_identity"]), (None, None))  # a CannedClient has none
        claude_client, gemini_client = self.clients[CLAUDE[2]], self.clients[GEMINI[0]]
        assert isinstance(claude_client, CannedClient) and isinstance(gemini_client, CannedClient)
        claude_tools = [request for request in claude_client.received if request.tools]
        gemini_tools = [request for request in gemini_client.received if request.tools]
        self.assertEqual((len(claude_tools), len(gemini_tools)), (26 + 5, 26 + 5))  # 26 tool cases and 5 probes each
        for request in claude_tools + gemini_tools:  # both routes name the expected tool, in the same words
            self.assertRegex(request.user, r"\n\nUse the [a-z_]+ tool\.\Z")
        for client in (claude_client, gemini_client):
            probes = [request for request in client.received if request.max_output_tokens is not None]
            self.assertEqual((len(probes), {request.max_output_tokens for request in probes}), (5, {2048}))

    def test_every_case_phase_runs_before_any_measurement_and_same_key_phases_pause(self) -> None:
        self.preregister()
        code, out, err = self.cli("run", environ=BOTH_KEYS)
        self.assertEqual(code, 0, out + err)
        lines = out.splitlines()
        case_phases = [index for index, line in enumerate(lines) if "] running 50 cases on " in line]
        measurements = [index for index, line in enumerate(lines) if "] sustained rate: " in line]
        self.assertEqual((len(case_phases), len(measurements)), (5, 5))
        self.assertLess(max(case_phases), min(measurements))
        self.assertEqual([lines[index].split("]")[0][1:] for index in measurements], list(CANDIDATES))
        ended = [index for index, line in enumerate(lines) if "] case phase complete: 50 cases recorded" in line]
        self.assertEqual(len(ended), 5)
        self.assertLess(max(ended), min(measurements))
        pauses = [line.split("]")[0][1:] for line in lines if "] pausing 60 s: the previous phase used" in line]
        self.assertEqual(pauses, list(PAUSED) * 2)
        self.assertEqual(self.clock.sleeps, [60.0] * 6)
        for candidate_id in CANDIDATES:
            phases = self.result(candidate_id)["phases"]
            expected = 60.0 if candidate_id in PAUSED else 0.0
            self.assertEqual(phases["cases"]["pause_before_seconds"], expected)
            self.assertEqual(phases["sustained_rate"]["pause_before_seconds"], expected)
            self.assertEqual((phases["cases"]["status"], phases["sustained_rate"]["status"]), ("complete", "complete"))

    def test_a_claude_models_identity_is_read_once_before_its_cases_and_recorded(self) -> None:
        self.preregister()
        events: list[str] = []
        self.make_client = lambda: IdentifiedClient(self.clock, events)
        code, out, err = self.cli("run", "--candidate", CLAUDE[0], environ=BOTH_KEYS)
        self.assertEqual(code, 0, out + err)
        self.assertEqual((events.count("identity"), events[0]), (1, "identity"))
        identity = self.result(CLAUDE[0])["model_identity"]
        self.assertEqual(identity, {**IDENTITY, "read_at": "2026-11-20T12:00:00Z", "error": None})
        self.assertIn(f"[{CLAUDE[0]}] model identity read: claude-test-model, created at 2026-10-01T00:00:00Z", out)

    def test_a_lookup_that_meets_an_access_error_a_transport_error_or_a_timeout_refuses_its_candidate(self) -> None:
        """The API does not accept the key or the model, or cannot be reached: nothing is sent for the candidate, no
        marker or result is written, so that it can run into this directory once the cause is fixed, and the run goes
        on with the next candidate."""
        self.preregister()
        refusals: tuple[tuple[FailureKind, str], ...] = (
            ("access_error", "does not accept the key or the model"),
            ("transport_error", "could not be reached"),
            ("timeout", "could not be reached"),
        )
        for kind, cause in refusals:
            with self.subTest(kind):
                events: list[str] = []
                failure = ProviderError(kind, f"the lookup failed near {SENTINEL_ANTHROPIC}", 401)
                self.client_for[CLAUDE[0]] = lambda: IdentifiedClient(self.clock, events, failure)  # noqa: B023
                code, out, err = self.cli("run", "--candidate", CLAUDE[0], environ=BOTH_KEYS)
                self.assertEqual(code, 1, out + err)
                self.assertEqual(events, ["identity"])  # not one Messages request
                self.assertIn(
                    f"[{CLAUDE[0]}] refused: its Models API lookup failed with {kind}, so the API {cause}; no paid "
                    "request is sent, no marker or result is written",
                    out,
                )
                self.assertIn(f"[{CLAUDE[0]}] model identity not read: ProviderError: {kind}: ", out)
                self.assertNotIn(SENTINEL_ANTHROPIC, out + err)
                self.assertEqual(list(self.out_dir.glob(f"*{CLAUDE[0]}*")), [])  # no marker and no result
        self.client_for.pop(CLAUDE[0])
        code, out, err = self.cli("run", "--candidate", CLAUDE[0], environ=BOTH_KEYS)  # once the cause is fixed
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.result(CLAUDE[0])["status"], "complete")

    def test_a_failed_identity_lookup_is_recorded_and_the_cases_still_run(self) -> None:
        self.preregister()
        failure = ProviderError("client_error", f"no such model for {SENTINEL_ANTHROPIC}", 404)
        self.make_client = lambda: IdentifiedClient(self.clock, [], failure)
        code, out, err = self.cli("run", "--candidate", CLAUDE[0], environ=BOTH_KEYS)
        self.assertEqual(code, 0, out + err)
        document = self.result(CLAUDE[0])
        self.assertEqual(document["status"], "complete")
        expected = f"ProviderError: client_error: no such model for {REDACTED}"
        self.assertEqual(document["model_identity"], {"read_at": "2026-11-20T12:00:00Z", "error": expected})
        self.assertIn(f"[{CLAUDE[0]}] model identity not read: {expected}", out)

    def test_the_shipped_approvals_admit_every_candidate_within_each_route_and_the_cap(self) -> None:
        self.write_config(shipped=True)
        code, out, err = self.cli("preregister")
        self.assertEqual(code, 0, err)
        document = json.loads((self.out_dir / PREREGISTRATION_NAME).read_text(encoding="utf-8"))
        spend, rows = document["spend"], self.rows(document)
        self.assertEqual([row_id for row_id, row in rows.items() if not row["admitted"]], [])
        routes = {route["provider"]: route for route in spend["routes"]}
        self.assertEqual((routes["claude_api"]["approved_usd"], routes["gemini_api"]["approved_usd"]), (25.0, 3.0))
        sources = {approval["provider"]: approval["source"] for approval in spend["approved_spend"]}
        self.assertIn(CLAUDE_APPROVAL_RECORD, sources["claude_api"])
        self.assertIn(GEMINI_APPROVAL_RECORD, sources["gemini_api"])
        for provider, members in (("claude_api", CLAUDE), ("gemini_api", GEMINI)):
            total = sum(rows[candidate_id]["projected_cost_usd"] for candidate_id in members)
            self.assertAlmostEqual(routes[provider]["paid_worst_case_total_usd"], total, delta=5e-6)
            self.assertLessEqual(routes[provider]["paid_worst_case_total_usd"], routes[provider]["approved_usd"])
        self.assertLessEqual(spend["paid_worst_case_total_usd"], spend["cap_usd"])
        for candidate_id in CANDIDATES:
            row = rows[candidate_id]
            line = f"  {candidate_id}: route {row['route']}, per_token, worst case USD {row['projected_cost_usd']:.4f}"
            self.assertIn(f"{line}, admitted", out)
        self.assertRegex(
            out,
            r"route 4 \(claude_api\): worst case USD [0-9.]+ in total for its paid candidates, against its remaining "
            r"approved spend of USD 25\.0000 and the remaining cap of USD 45\.0000",
        )
        self.assertRegex(
            out, r"route 3 \(gemini_api\): worst case USD [0-9.]+ in total .* USD 3\.0000 and the remaining cap"
        )
        self.assertRegex(
            out, r"paid candidates: worst case USD [0-9.]+ in total, against the remaining cap of USD 45\.0000"
        )
        self.assertNotIn("the total exceeds", out)

    def test_a_route_whose_approval_is_too_small_refuses_its_larger_candidates_only(self) -> None:
        def shrink(document: dict[str, Any]) -> None:
            for approval in document["approved_spend"]:
                if approval["provider"] == "claude_api":
                    approval["usd"] = 1.0

        self.write_config(shrink, shipped=True)
        code, out, err = self.cli("preregister")
        self.assertEqual(code, 0, err)
        rows = self.rows(json.loads((self.out_dir / PREREGISTRATION_NAME).read_text(encoding="utf-8")))
        self.assertEqual(
            [rows[candidate_id]["admitted"] for candidate_id in CANDIDATES], [True, True, True, False, False]
        )
        left = 1.0 - rows[CLAUDE[0]]["projected_cost_usd"]
        self.assertIn(
            f"exceeds the remaining approved spend of route 4 (claude_api), USD {left:.4f}", rows[CLAUDE[1]]["refusal"]
        )
        self.assertIn("the total exceeds the remaining approved spend of route 4 (claude_api)", out)
        code, out, _ = self.cli("run", "--candidate", CLAUDE[1], environ=BOTH_KEYS)
        self.assertEqual(code, 1)
        self.assertIn(
            f"[{CLAUDE[1]}] refused: the preregistration did not admit it ({rows[CLAUDE[1]]['refusal']})", out
        )
        self.assertEqual(self.built, [])
        self.assertEqual(sorted(path.name for path in self.out_dir.iterdir()), [PREREGISTRATION_NAME])

    def test_a_paid_candidate_beyond_what_its_route_leaves_after_the_others_is_refused(self) -> None:
        extra = "claude-opus-5-5-again"

        def add_paid_candidate(document: dict[str, Any]) -> None:
            candidate = next(item for item in document["candidates"] if item["id"] == CLAUDE[2])
            document["candidates"].append({**candidate, "id": extra})

        self.write_config(add_paid_candidate, shipped=True)
        rows = self.rows(self.preregister())
        reserved = sum(rows[candidate_id]["projected_cost_usd"] for candidate_id in CLAUDE)
        left = f"USD {25.0 - reserved:.4f}"
        self.assertFalse(rows[extra]["admitted"])
        self.assertLess(rows[extra]["projected_cost_usd"], 25.0)  # on its own it would fit in the route's approval
        self.assertIn(f"exceeds the remaining approved spend of route 4 (claude_api), {left}", rows[extra]["refusal"])
        self.assertTrue(all(rows[candidate_id]["admitted"] for candidate_id in CANDIDATES))
        arguments = [argument for candidate_id in (*CLAUDE, extra) for argument in ("--candidate", candidate_id)]
        code, out, err = self.cli("run", *arguments, environ=BOTH_KEYS)
        self.assertEqual(code, 1, out + err)
        self.assertEqual([candidate_id for candidate_id, _ in self.built], list(CLAUDE))
        refusal = next(line for line in out.splitlines() if line.startswith(f"[{extra}] refused: "))
        self.assertIn(f"exceeds the remaining approved spend of route 4 (claude_api), {left}", refusal)
        self.assertFalse((self.out_dir / f"{extra}.json").exists())
        for candidate_id in CLAUDE:
            self.assertEqual(self.result(candidate_id)["status"], "complete")

    def test_paid_candidates_are_admitted_against_what_earlier_ones_of_their_route_reserved(self) -> None:
        rows = self.rows(self.preregister(out_dir=self.root / "projection"))
        first, second = (rows[candidate_id]["projected_cost_usd"] for candidate_id in GEMINI)
        approved = round(first + second / 2, 6)

        def tighten(document: dict[str, Any]) -> None:
            for approval in document["approved_spend"]:
                if approval["provider"] == "gemini_api":
                    approval["usd"] = approved

        self.write_config(tighten)
        rows = self.rows(self.preregister())
        self.assertEqual((rows[GEMINI[0]]["admitted"], rows[GEMINI[1]]["admitted"]), (True, False))
        self.assertTrue(all(rows[candidate_id]["admitted"] for candidate_id in CLAUDE))  # another route, unaffected
        code, out, _ = self.cli("run", "--candidate", GEMINI[0], "--candidate", GEMINI[1], environ=BOTH_KEYS)
        self.assertEqual(code, 1)
        self.assertEqual([candidate_id for candidate_id, _ in self.built], [GEMINI[0]])
        refusal = next(line for line in out.splitlines() if line.startswith(f"[{GEMINI[1]}] refused: "))
        self.assertIn("exceeds the remaining approved spend of route 3 (gemini_api), USD", refusal)
        spend = self.result(GEMINI[0])["spend"]
        self.assertEqual(
            (spend["remaining_approved_usd_at_start"], spend["reserved_worst_case_usd"]), (approved, first)
        )

    def test_prior_spend_counts_against_its_route_and_the_cap(self) -> None:
        rows = self.rows(self.preregister("--prior-spend-usd", "claude_api=10", out_dir=self.root / "after-claude"))
        self.assertEqual(
            [rows[candidate_id]["admitted"] for candidate_id in CANDIDATES], [True, True, True, True, False]
        )
        self.assertIn("exceeds the remaining approved spend of route 4 (claude_api)", rows[CLAUDE[2]]["refusal"])
        document = self.preregister("--prior-spend-usd", "other=44.9")
        self.assertEqual(document["spend"]["prior_spend_usd"], {"gemini_api": 0.0, "claude_api": 0.0, "other": 44.9})
        self.assertTrue(not any(row["admitted"] for row in document["candidates"]))
        code, out, _ = self.cli("run", "--candidate", CLAUDE[0], environ=BOTH_KEYS)
        self.assertEqual(code, 1)
        self.assertIn(f"[{CLAUDE[0]}] refused: the preregistration did not admit it (its worst-case cost of USD", out)
        self.assertIn("exceeds the remaining cap of USD 0.1000", out)
        self.assertEqual(self.built, [])

    def test_prior_spend_of_an_unknown_route_or_of_no_amount_is_a_usage_error(self) -> None:
        for value, message in (
            ("nvidia_nim=1", "prior spend is given for nvidia_nim"),
            ("claude_api=-1", "the prior spend of claude_api must be a finite amount"),
            ("claude_api=nan", "the prior spend of claude_api must be a finite amount"),
        ):
            with self.subTest(value=value):
                code, _, err = self.cli("preregister", "--prior-spend-usd", value, out_dir=self.root / "refused")
                self.assertEqual(code, 2)
                self.assertIn(message, err)
        code, _, err = self.cli("preregister", "--prior-spend-usd", "gemini_api=1", "--prior-spend-usd", "gemini_api=2")
        self.assertEqual(code, 2)
        self.assertIn("--prior-spend-usd gives gemini_api twice", err)
        for value in ("claude_api=many", "claude_api"):  # no amount, then no "=" at all
            with (
                self.subTest(value=value),
                contextlib.redirect_stderr(io.StringIO()),
                self.assertRaises(SystemExit) as caught,
            ):
                self.cli("preregister", "--prior-spend-usd", value)
            self.assertEqual(caught.exception.code, 2)
        self.assertFalse((self.root / "refused").exists())

    def test_a_candidate_whose_price_is_unconfirmed_is_refused(self) -> None:
        def unconfirm(document: dict[str, Any]) -> None:
            for price in document["prices"]:
                if price["model"] == "claude-opus-5-5":
                    price["status"] = "unconfirmed"

        self.write_config(unconfirm)
        self.preregister()
        code, out, _ = self.cli("run", "--candidate", CLAUDE[2], environ=BOTH_KEYS)
        self.assertEqual(code, 1)
        self.assertIn("refused: the preregistration did not admit it (its price is unconfirmed", out)
        self.assertEqual(self.built, [])

    def test_a_price_that_holds_up_to_a_prompt_size_refuses_a_candidate_with_larger_requests(self) -> None:
        def limit(document: dict[str, Any]) -> None:
            for price in document["prices"]:
                if price["model"] == "claude-haiku-5-5":
                    price["prompt_token_limit"] = 1000

        self.write_config(limit)
        rows = self.rows(self.preregister())
        self.assertFalse(rows[CLAUDE[0]]["admitted"])
        self.assertRegex(
            rows[CLAUDE[0]]["refusal"], r"its largest request may hold [0-9]+ prompt tokens, more than the 1000"
        )

    def test_an_existing_result_is_never_overwritten(self) -> None:
        self.preregister()
        code, _, _ = self.cli("run", "--candidate", CLAUDE[0], environ=BOTH_KEYS)
        self.assertEqual(code, 0)
        code, out, _ = self.cli("run", "--candidate", CLAUDE[0], environ=BOTH_KEYS)
        self.assertEqual(code, 1)
        self.assertIn("already exists", out)
        self.assertEqual(len(self.built), 1)

    def test_an_unknown_candidate_is_a_configuration_error(self) -> None:
        self.preregister()
        code, _, err = self.cli("run", "--candidate", "nim-nemotron-3-ultra", environ=BOTH_KEYS)
        self.assertEqual(code, 2)
        self.assertIn("unknown candidate nim-nemotron-3-ultra", err)

    def test_haiku_alone_first_then_the_others_against_what_its_result_records(self) -> None:
        """The live run order: one preregistration, claude-haiku-5-5 first, the other four in a later invocation."""
        rows = self.rows(self.preregister())
        code, out, err = self.cli("run", "--candidate", CLAUDE[0], environ=BOTH_KEYS)
        self.assertEqual(code, 0, out + err)
        haiku = self.result(CLAUDE[0])["summary"]["cost_usd"]
        self.assertGreater(haiku, 0.0)
        others = (*GEMINI, *CLAUDE[1:])
        code, out, err = self.cli(
            "run", *(part for name in others for part in ("--candidate", name)), environ=BOTH_KEYS
        )
        self.assertEqual(code, 0, out + err)
        self.assertEqual([candidate_id for candidate_id, _ in self.built], [CLAUDE[0], *others])
        self.assertIn(f"remaining approved spend of route 4 (claude_api) USD {25.0 - haiku:.4f}", out)
        self.assertIn("remaining approved spend of route 3 (gemini_api) USD 3.0000", out)
        self.assertIn(f"remaining cap USD {45.0 - haiku:.4f}", out)
        sonnet, opus, first = (self.result(name)["spend"] for name in (CLAUDE[1], CLAUDE[2], GEMINI[0]))
        self.assertAlmostEqual(sonnet["remaining_approved_usd_at_start"], 25.0 - haiku, delta=1e-6)
        sonnet_reserved = rows[CLAUDE[1]]["projected_cost_usd"]
        self.assertAlmostEqual(opus["remaining_approved_usd_at_start"], 25.0 - haiku - sonnet_reserved, delta=2e-6)
        self.assertAlmostEqual(first["remaining_cap_usd_at_start"], 45.0 - haiku, delta=1e-6)
        digest = hashlib.sha256((self.out_dir / PREREGISTRATION_NAME).read_bytes()).hexdigest()
        for candidate_id in CANDIDATES:
            document = self.result(candidate_id)
            self.assertEqual((document["status"], document["preregistration"]["sha256"]), ("complete", digest))

    def test_a_candidate_that_the_preregistration_does_not_list_is_refused_before_any_key_is_read(self) -> None:
        self.preregister()
        path = self.out_dir / PREREGISTRATION_NAME
        document = json.loads(path.read_text(encoding="utf-8"))
        document["candidates"] = [row for row in document["candidates"] if row["id"] != CLAUDE[1]]
        path.write_text(json.dumps(document), encoding="utf-8")
        for arguments in (("--candidate", CLAUDE[1]), ("--candidate", CLAUDE[0], "--candidate", CLAUDE[1]), ()):
            with self.subTest(arguments=arguments):
                code, _, err = self.cli("run", *arguments, environ=BOTH_KEYS)
                self.assertEqual(code, 2)
                self.assertIn(f"candidate {CLAUDE[1]} is not in the preregistration", err)
        self.assertEqual(self.built, [])
        self.assertEqual(sorted(item.name for item in self.out_dir.iterdir()), [PREREGISTRATION_NAME])
        code, out, err = self.cli("run", "--candidate", CLAUDE[0], environ=BOTH_KEYS)  # a listed candidate still runs
        self.assertEqual(code, 0, out + err)
        document["candidates"] = "not a list"
        path.write_text(json.dumps(document), encoding="utf-8")
        code, _, err = self.cli("run", "--candidate", CLAUDE[2], environ=BOTH_KEYS)
        self.assertEqual(code, 2)
        self.assertIn("the preregistration file is incomplete", err)

    def test_a_candidate_that_the_preregistration_did_not_admit_is_refused_even_when_it_would_fit_now(self) -> None:
        rows = self.rows(self.preregister(out_dir=self.root / "projection"))
        haiku, sonnet = rows[CLAUDE[0]]["projected_cost_usd"], rows[CLAUDE[1]]["projected_cost_usd"]
        approved = round(sonnet + haiku / 2, 6)

        def tighten(document: dict[str, Any]) -> None:
            for approval in document["approved_spend"]:
                if approval["provider"] == "claude_api":
                    approval["usd"] = approved

        self.write_config(tighten)
        rows = self.rows(self.preregister())
        self.assertEqual((rows[CLAUDE[0]]["admitted"], rows[CLAUDE[1]]["admitted"]), (True, False))
        self.assertLess(sonnet, approved)  # alone, with nothing reserved before it, it would fit the route now
        code, out, _ = self.cli("run", "--candidate", CLAUDE[1], environ=BOTH_KEYS)
        self.assertEqual(code, 1)
        self.assertIn(
            f"[{CLAUDE[1]}] refused: the preregistration did not admit it ({rows[CLAUDE[1]]['refusal']})", out
        )
        self.assertEqual(self.built, [])

    def test_runs_of_a_few_candidates_at_a_time_never_admit_one_that_the_preregistration_refused(self) -> None:
        """The preregistration fixes the admissions. Prior spend gets claude-opus-5-5 refused; claude-haiku-5-5 and then
        claude-sonnet-5-5 run on their own, each against the spend that the results before it record, and what they
        record leaves room for the worst case of claude-opus-5-5, which is refused all the same."""
        rows = self.rows(self.preregister(out_dir=self.root / "projection"))
        haiku, sonnet, opus = (rows[candidate_id]["projected_cost_usd"] for candidate_id in CLAUDE)
        prior = round(25.0 - opus - (haiku + sonnet) / 2, 6)  # Opus falls short by half the other two worst cases
        rows = self.rows(self.preregister("--prior-spend-usd", f"claude_api={prior}"))
        self.assertEqual([rows[candidate_id]["admitted"] for candidate_id in CLAUDE], [True, True, False])
        for candidate_id in CLAUDE[:2]:
            code, out, err = self.cli("run", "--candidate", candidate_id, environ=BOTH_KEYS)
            self.assertEqual(code, 0, out + err)
            self.assertEqual(self.result(candidate_id)["status"], "complete")
        recorded = sum(self.result(candidate_id)["summary"]["cost_usd"] for candidate_id in CLAUDE[:2])
        left = 25.0 - (prior + recorded)
        self.assertGreater(left, opus)  # what route 4 has left now would hold the worst case of claude-opus-5-5
        code, out, _ = self.cli("run", "--candidate", CLAUDE[2], environ=BOTH_KEYS)
        self.assertEqual(code, 1)
        self.assertIn(f"remaining approved spend of route 4 (claude_api) USD {left:.4f}", out)
        self.assertIn(
            f"[{CLAUDE[2]}] refused: the preregistration did not admit it ({rows[CLAUDE[2]]['refusal']})", out
        )
        self.assertEqual([candidate_id for candidate_id, _ in self.built], list(CLAUDE[:2]))
        self.assertFalse((self.out_dir / f"{CLAUDE[2]}.json").exists())

    def test_a_billing_stop_in_a_case_phase_stops_the_whole_run_at_once(self) -> None:
        self.preregister()
        self.client_for[CLAUDE[0]] = lambda: InterruptingClient(self.clock, answers=10, failure=billing_stop())
        code, out, err = self.cli("run", environ=BOTH_KEYS)
        self.assertEqual(code, 1, out + err)
        self.assertEqual([candidate_id for candidate_id, _ in self.built], [*GEMINI, CLAUDE[0]])  # no other candidate
        stopped = self.result(CLAUDE[0])
        summary = stopped["summary"]
        self.assertEqual(
            (stopped["status"], stopped["error"], stopped["phases"]["sustained_rate"]),
            ("stopped_by_billing", BILLING_REASON, None),
        )
        self.assertEqual(
            (stopped["phases"]["cases"]["status"], summary["billing_stop"]), ("stopped_by_billing", BILLING_REASON)
        )
        self.assertEqual(
            (summary["cases_run"], summary["passes"], summary["cases_not_measured_billing_stop"]), (11, 10, 1)
        )
        self.assertEqual((summary["pass_gate"], summary["a3_gate"]), ("incomplete", "incomplete"))
        # The billing stop costs nothing: the result records the cost of the ten attempts and nothing for the stopped
        # request, and that recorded cost is what a later run in this directory counts against route 4 and the cap.
        self.assertGreater(summary["cases_cost_usd"], 0.0)
        self.assertEqual(summary["cost_usd"], summary["cases_cost_usd"])
        reason = f"the run stopped at once at a billing stop of {CLAUDE[0]}, {CUT_SHORT}: {BILLING_REASON}"
        for candidate_id in GEMINI:  # their case phases ran; their measurements never start
            document = self.result(candidate_id)
            self.assertEqual((document["status"], document["error"]), ("stopped_by_billing", reason))
            self.assertEqual(
                (document["phases"]["sustained_rate"], document["summary"]["billing_stop"]), (None, reason)
            )
            self.assertEqual((document["summary"]["pass_gate"], document["summary"]["a3_gate"]), ("pass", "incomplete"))
            client = self.clients[candidate_id]
            assert isinstance(client, CannedClient)
            self.assertTrue(all(request.max_output_tokens is None for request in client.received))
        for candidate_id in CLAUDE[1:]:
            self.assertFalse((self.out_dir / f"{candidate_id}.json").exists())
        self.assertIn(f"error: the run stopped at once at a billing stop of {CLAUDE[0]}: {BILLING_REASON}", err)
        self.assertNotIn(SENTINEL_ANTHROPIC, out + err + json.dumps(stopped))

    def test_a_billing_stop_in_a_measurement_stops_every_later_measurement(self) -> None:
        self.preregister()
        self.client_for[GEMINI[0]] = lambda: InterruptingClient(self.clock, answers=50, failure=billing_stop())
        code, out, err = self.cli("run", environ=BOTH_KEYS)
        self.assertEqual(code, 1, out + err)
        self.assertEqual([candidate_id for candidate_id, _ in self.built], list(CANDIDATES))
        first = self.result(GEMINI[0])
        self.assertEqual((first["status"], first["error"]), ("stopped_by_billing", BILLING_REASON))
        self.assertEqual(first["phases"]["sustained_rate"]["status"], "stopped_by_billing")
        self.assertEqual(first["sustained_rate"]["billing_stop"], BILLING_REASON)
        self.assertEqual(first["summary"]["sustained_rate_gate"], "incomplete")
        reason = f"the run stopped at once at a billing stop of {GEMINI[0]}, {CUT_SHORT}: {BILLING_REASON}"
        for candidate_id in CANDIDATES[1:]:
            document = self.result(candidate_id)
            self.assertEqual((document["status"], document["error"]), ("stopped_by_billing", reason))
            self.assertEqual((document["summary"]["cases_measured"], document["phases"]["sustained_rate"]), (50, None))
            client = self.clients[candidate_id]
            assert isinstance(client, CannedClient)
            self.assertTrue(all(request.max_output_tokens is None for request in client.received))

    def test_a_measurement_that_a_billing_stop_ended_is_recorded_as_no_met_threshold(self) -> None:
        """Four usable probe replies in the 20-second window, 12 per minute, already pass the threshold of 10 when the
        billing stop ends the measurement: the result file records no met threshold beside its incomplete verdict."""
        self.preregister()
        self.client_for[CLAUDE[0]] = lambda: InterruptingClient(self.clock, answers=50 + 4, failure=billing_stop())
        code, out, err = self.cli("run", "--candidate", CLAUDE[0], environ=BOTH_KEYS)
        self.assertEqual(code, 1, out + err)
        document = self.result(CLAUDE[0])
        rate, summary = document["sustained_rate"], document["summary"]
        self.assertEqual(
            (document["status"], document["phases"]["sustained_rate"]["status"]), ("stopped_by_billing",) * 2
        )
        self.assertEqual((rate["completed"], rate["sustained_rpm"], rate["threshold_rpm"]), (4, 12.0, 10.0))
        self.assertEqual(rate["billing_stop"], BILLING_REASON)
        self.assertIs(rate["meets_threshold"], False)
        self.assertEqual(
            (summary["sustained_requests_per_minute"], summary["sustained_rate_gate"]), (12.0, "incomplete")
        )
        self.assertEqual((summary["sustained_rate_met"], summary["a3_gate"]), (False, "incomplete"))

    def test_a_billing_stop_in_the_identity_lookup_sends_no_request_and_stops_the_run(self) -> None:
        self.preregister()
        events: list[str] = []
        self.client_for[CLAUDE[0]] = lambda: IdentifiedClient(self.clock, events, billing_stop())
        code, out, err = self.cli("run", "--candidate", CLAUDE[0], "--candidate", CLAUDE[1], environ=BOTH_KEYS)
        self.assertEqual(code, 1, out + err)
        self.assertEqual(events, ["identity"])  # not one Messages request
        self.assertEqual([candidate_id for candidate_id, _ in self.built], [CLAUDE[0]])
        document = self.result(CLAUDE[0])
        summary = document["summary"]
        self.assertEqual((document["status"], document["error"]), ("stopped_by_billing", BILLING_REASON))
        self.assertEqual((summary["cases_run"], summary["cost_usd"], summary["billing_stop"]), (0, 0.0, BILLING_REASON))
        self.assertEqual(document["model_identity"]["error"], f"ProviderError: billing_stop: {BILLING_REASON}")
        self.assertEqual(document["spend"]["reserved_worst_case_usd"], 0)
        self.assertFalse((self.out_dir / f"{CLAUDE[1]}.json").exists())

    def test_custom_headers_refuse_the_claude_candidate_before_its_marker_and_the_run_goes_on(self) -> None:
        """The live builder of the run (build_client) refuses the Claude client before any SDK client exists: the
        candidate is refused with no marker and no result, so it can run into the same directory once the variable is
        unset, and the Gemini candidate still runs."""
        self.preregister()

        def live_claude(candidate: Candidate, key: Secret, timeout: float, redact: Redactor) -> ModelClient:
            self.built.append((candidate.id, key.reveal()))
            if isinstance(candidate, ClaudeCandidate):
                return build_client(candidate, key, timeout, redact)
            return CannedClient(self.clock)

        with anthropic_environment({"ANTHROPIC_CUSTOM_HEADERS": "anthropic-beta: sentinel-beta"}):
            code, out, err = self.cli(
                "run", "--candidate", CLAUDE[0], "--candidate", GEMINI[0], environ=BOTH_KEYS, factory=live_claude
            )
        self.assertEqual(code, 1, out + err)
        self.assertEqual([candidate_id for candidate_id, _ in self.built], [GEMINI[0], CLAUDE[0]])
        self.assertIn(
            f"[{CLAUDE[0]}] refused: its client could not be built (RefusedEnvironmentError: "
            "ANTHROPIC_CUSTOM_HEADERS is set",
            out,
        )
        self.assertIn(
            "no marker or result is written, and it can run into this directory once the variable is unset", out
        )
        self.assertEqual(list(self.out_dir.glob(f"*{CLAUDE[0]}*")), [])  # no marker and no result
        self.assertEqual(self.result(GEMINI[0])["status"], "complete")
        # The variable unset: the same candidate runs into the same directory (a canned client, so nothing goes out).
        code, out, err = self.cli("run", "--candidate", CLAUDE[0], environ=BOTH_KEYS)
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.result(CLAUDE[0])["status"], "complete")
        self.assertTrue((self.out_dir / f".{CLAUDE[0]}.started").exists(), out + err)

    def test_the_run_goes_on_with_the_candidates_after_one_that_its_environment_refused(self) -> None:
        """The candidate refused for an environment variable comes first in schedule order; every candidate after it
        still runs its case phase and its measurement."""
        self.preregister()

        def refuse_first(candidate: Candidate, key: Secret, timeout: float, redact: Redactor) -> ModelClient:
            if candidate.id == GEMINI[0]:
                raise RefusedEnvironmentError("HTTPS_PROXY is set; unset it to run the Gemini candidates")
            return self.factory(candidate, key, timeout, redact)

        code, out, err = self.cli(
            "run",
            "--candidate",
            GEMINI[0],
            "--candidate",
            GEMINI[1],
            "--candidate",
            CLAUDE[0],
            environ=BOTH_KEYS,
            factory=refuse_first,
        )
        self.assertEqual(code, 1, out + err)
        self.assertIn(f"[{GEMINI[0]}] refused: its client could not be built (RefusedEnvironmentError: ", out)
        self.assertEqual(list(self.out_dir.glob(f"*{GEMINI[0]}*")), [])
        self.assertEqual([candidate_id for candidate_id, _ in self.built], [GEMINI[1], CLAUDE[0]])
        for candidate_id in (GEMINI[1], CLAUDE[0]):
            document = self.result(candidate_id)
            self.assertEqual((document["status"], document["summary"]["cases_run"]), ("complete", 50))
            self.assertIsNotNone(document["summary"]["sustained_requests_per_minute"])

    def test_an_interrupt_keeps_the_partial_result_and_exits_130(self) -> None:
        self.preregister()
        self.make_client = lambda: FakeModelClient(KeyboardInterrupt(), clock=self.clock)
        code, _, _ = self.cli("run", environ=BOTH_KEYS)
        self.assertEqual(code, 130)
        document = self.result(CANDIDATES[0])
        self.assertEqual(
            (document["status"], document["error"]), ("interrupted", "the case phase was interrupted by SIGINT")
        )
        self.assertEqual(len(self.built), 1)

    def test_an_interrupt_in_a_measurement_writes_every_pending_result(self) -> None:
        self.preregister()
        self.make_client = lambda: InterruptingClient(self.clock, answers=50)
        code, out, err = self.cli("run", environ=BOTH_KEYS)
        self.assertEqual(code, 130, out + err)
        first = self.result(CANDIDATES[0])
        self.assertEqual((first["status"], first["phases"]["sustained_rate"]["status"]), ("interrupted", "interrupted"))
        self.assertEqual(first["error"], "the sustained-rate measurement was interrupted by SIGINT")
        reason = f"the run was interrupted by SIGINT while measuring the sustained rate of {CANDIDATES[0]}, {CUT_SHORT}"
        for candidate_id in CANDIDATES[1:]:
            document = self.result(candidate_id)
            summary = document["summary"]
            self.assertEqual((document["status"], document["phases"]["sustained_rate"]), ("interrupted", None))
            self.assertEqual(document["error"], reason)
            self.assertEqual((summary["cases_measured"], summary["pass_gate"]), (50, "pass"))
            self.assertEqual((summary["sustained_rate_gate"], summary["a3_gate"]), ("incomplete", "incomplete"))

    def fail_when_building(self, client_number: int, failure: BaseException) -> None:
        """Make the factory raise failure when it builds its client_number-th client (counted from 1)."""
        canned = self.make_client

        def make() -> ModelClient:
            if len(self.built) == client_number:
                raise failure
            return canned()

        self.make_client = make

    def test_a_candidate_whose_client_cannot_be_built_is_recorded_as_an_error_and_the_run_goes_on(self) -> None:
        self.preregister()
        self.fail_when_building(5, RuntimeError(f"no client for {SENTINEL_ANTHROPIC}"))  # the last one, claude-opus
        code, out, err = self.cli("run", environ=BOTH_KEYS)
        self.assertEqual(code, 1, out + err)
        self.assertEqual([candidate_id for candidate_id, _ in self.built], list(CANDIDATES))
        reason = f"its client could not be built: RuntimeError: no client for {REDACTED}"
        document = self.result(CLAUDE[2])
        summary = document["summary"]
        self.assertEqual((document["status"], document["error"]), ("error", reason))
        self.assertEqual((document["phases"]["cases"]["status"], document["phases"]["sustained_rate"]), ("error", None))
        self.assertEqual((summary["cases_run"], summary["cost_usd"], summary["a3_gate"]), (0, 0.0, "incomplete"))
        self.assertEqual(
            (document["spend"]["reserved_worst_case_usd"], document["spend"]["meter_limit_usd"]), (0, None)
        )
        self.assertIn(f"[{CLAUDE[2]}] error: {reason}", out)
        self.assertNotIn("the run stopped", err)
        for candidate_id in CANDIDATES[:4]:
            other = self.result(candidate_id)
            self.assertEqual((other["status"], other["error"], other["summary"]["a3_gate"]), ("complete", None, "pass"))
        # It sent nothing, so it took no pause: the second Gemini and second Claude candidates pause before each phase.
        pauses = [line.split("]")[0][1:] for line in out.splitlines() if "] pausing 60 s: the previous phase" in line]
        self.assertEqual(pauses, [GEMINI[1], CLAUDE[1]] * 2)
        text = (self.out_dir / f"{CLAUDE[2]}.json").read_text(encoding="utf-8")
        self.assertNotIn(SENTINEL_ANTHROPIC, out + err + text)

    def test_an_error_starting_a_later_candidate_still_writes_every_started_result_with_the_reason(self) -> None:
        self.preregister()
        stream = BrokenPipeStream(f"[{GEMINI[1]}]")  # the later candidate's first line meets a broken output stream
        code, _, err = self.cli(
            "run", "--candidate", GEMINI[0], "--candidate", GEMINI[1], environ=BOTH_KEYS, stdout=stream
        )
        self.assertEqual(code, 1, err)
        self.assertEqual([candidate_id for candidate_id, _ in self.built], [GEMINI[0]])
        cause = "BrokenPipeError: [Errno 32] Broken pipe"
        self.assertIn(f"error: the run stopped while starting {GEMINI[1]}: {cause}", err)
        self.assertFalse((self.out_dir / f"{GEMINI[1]}.json").exists())
        document = self.result(GEMINI[0])
        summary = document["summary"]
        self.assertEqual((document["status"], document["phases"]["sustained_rate"]), ("error", None))
        self.assertEqual(document["error"], f"the run stopped while starting {GEMINI[1]}, {CUT_SHORT}: {cause}")
        self.assertEqual((summary["cases_measured"], summary["passes"], summary["pass_gate"]), (50, 50, "pass"))
        self.assertEqual((summary["sustained_rate_gate"], summary["a3_gate"]), ("incomplete", "incomplete"))
        self.assertGreater(summary["cost_usd"], 0.0)
        digest = hashlib.sha256((self.out_dir / PREREGISTRATION_NAME).read_bytes()).hexdigest()
        self.assertEqual(recorded_spend(self.out_dir, digest), {"gemini_api": summary["cost_usd"]})
        code, out, err = self.cli("run", "--candidate", GEMINI[1], environ=BOTH_KEYS)  # a rerun in the same directory
        self.assertEqual(code, 0, out + err)
        self.assertIn(f"remaining approved spend of route 3 (gemini_api) USD {3.0 - summary['cost_usd']:.4f}", out)
        self.assertIn("remaining approved spend of route 4 (claude_api) USD 25.0000", out)
        self.assertIn(f"remaining cap USD {45.0 - summary['cost_usd']:.4f}", out)

    def raising_on_write(
        self, failing: Path, failure: BaseException, times: int | None = None
    ) -> contextlib.AbstractContextManager[Any]:
        """Patch the command line's writer so that writing failing raises failure, every time or the first times.

        Other writes go through; self.failing_writes counts the writes of failing.
        """
        self.failing_writes = 0

        def write_or_raise(path: Path, document: dict[str, Any]) -> str:
            if path == failing:
                self.failing_writes += 1
                if times is None or self.failing_writes <= times:
                    raise failure
            return write_json(path, document)

        return mock.patch.object(cli_module, "write_json", side_effect=write_or_raise)

    def no_space_for(self, failing: Path) -> contextlib.AbstractContextManager[Any]:
        """Patch the command line's writer so that writing failing fails as on a full disk; other writes go through."""
        return self.raising_on_write(failing, OSError(errno.ENOSPC, "No space left on device"))

    def directory_in_the_way_of(self, failing: Path) -> contextlib.AbstractContextManager[Any]:
        """Patch the writer so that a directory appears at failing just before it is written: a real OSError follows."""

        def write(path: Path, document: dict[str, Any]) -> str:
            if path == failing and not path.exists():
                path.mkdir()
            return write_json(path, document)

        return mock.patch.object(cli_module, "write_json", side_effect=write)

    def test_a_recorded_error_names_no_absolute_local_path(self) -> None:
        self.preregister()
        self.assertTrue(self.out_dir.is_absolute())
        failing_id = CANDIDATES[2]
        with self.directory_in_the_way_of(self.out_dir / f"{failing_id}.json"):
            code, out, err = self.cli("run", environ=BOTH_KEYS)
        self.assertEqual(code, 1, out + err)
        name = re.escape(failing_id)
        partial = rf"'\.{name}\.json\.[0-9a-f]{{12}}\.partial'"
        cause = rf"IsADirectoryError: \[Errno {errno.EISDIR}\] [^:']+: {partial} -> '{name}\.json'"
        document = self.result(CANDIDATES[3])
        self.assertEqual((document["status"], document["summary"]["cases_measured"]), ("error", 50))
        reason = rf"the run stopped while writing the result of {name}, {re.escape(CUT_SHORT)}: {cause}"
        self.assertRegex(document["error"], rf"\A{reason}\Z")
        self.assertRegex(err, rf"error: the run stopped while writing the result of {name}: {cause}; writing the")
        # The directory in the way is not this candidate's result: its write fails, and its cost is reported.
        lost = re.search(
            rf"error: \[{name}\] its result could not be written \(FileExistsError: \[Errno {errno.EEXIST}\] "
            rf"[^:']+: '{name}\.json'\); the list-price cost it committed, USD ([0-9.]+), is in no result file",
            err,
        )
        assert lost is not None, err
        self.assertGreater(float(lost.group(1)), 0.0)
        self.assertNotIn(f"[{failing_id}] result already written", out)
        records = [path.read_text(encoding="utf-8") for path in self.out_dir.glob("*.json") if path.is_file()]
        self.assertEqual(len(records), 5)  # the preregistration and four results
        places = {str(self.root), str(self.root.resolve()), str(Path.home())}
        for text in [*records, err]:
            for place in places - {"/"}:
                self.assertNotIn(place, text)

    def test_an_error_inside_a_phase_names_no_absolute_local_path(self) -> None:
        self.preregister()
        failure = OSError(errno.EXDEV, "Invalid cross-device link", str(self.config_path), None, str(self.out_dir))
        self.make_client = lambda: FakeModelClient(failure, clock=self.clock)
        code, out, err = self.cli("run", "--candidate", CANDIDATES[0], environ=BOTH_KEYS)
        self.assertEqual(code, 1, out + err)
        document = self.result(CANDIDATES[0])
        expected = f"OSError: [Errno {errno.EXDEV}] Invalid cross-device link: '{LOCAL_PATH}' -> '.'"
        self.assertEqual((document["status"], document["error"]), ("error", expected))
        self.assertEqual(document["phases"]["cases"]["error"], expected)
        self.assertNotIn(str(self.root), (self.out_dir / f"{CANDIDATES[0]}.json").read_text(encoding="utf-8"))

    def test_a_result_that_cannot_be_written_stops_the_run_and_never_keeps_the_others_from_disk(self) -> None:
        self.preregister()
        failing_id = CANDIDATES[2]
        failing = self.out_dir / f"{failing_id}.json"
        with self.no_space_for(failing):
            code, out, err = self.cli("run", environ=BOTH_KEYS)
        self.assertEqual(code, 1, out + err)
        cause = "OSError: [Errno 28] No space left on device"
        self.assertIn(f"error: the run stopped while writing the result of {failing_id}: {cause}", err)
        self.assertFalse(failing.exists())
        lost = re.search(
            rf"error: \[{failing_id}\] its result could not be written \({re.escape(cause)}\); the list-price cost it "
            rf"committed, USD ([0-9.]+), is in no result file: count it in --prior-spend-usd claude_api=USD",
            err,
        )
        assert lost is not None, err
        self.assertGreater(float(lost.group(1)), 0.0)
        for candidate_id in CANDIDATES[:2]:
            self.assertEqual(self.result(candidate_id)["status"], "complete")
        for candidate_id in CANDIDATES[3:]:
            document = self.result(candidate_id)
            self.assertEqual((document["status"], document["phases"]["sustained_rate"]), ("error", None))
            self.assertEqual(
                document["error"], f"the run stopped while writing the result of {failing_id}, {CUT_SHORT}: {cause}"
            )
            self.assertEqual(
                (document["summary"]["cases_measured"], document["summary"]["a3_gate"]), (50, "incomplete")
            )

    def test_an_error_stream_that_fails_too_never_keeps_a_result_from_disk(self) -> None:
        self.preregister()
        stream = BrokenPipeStream("")  # every write fails
        with self.no_space_for(self.out_dir / f"{CANDIDATES[2]}.json"):
            code, out, _ = self.cli("run", environ=BOTH_KEYS, stderr=stream)
        self.assertEqual(code, 1, out)
        self.assertTrue(stream.broken)
        self.assertFalse((self.out_dir / f"{CANDIDATES[2]}.json").exists())
        self.assertEqual(self.result(CANDIDATES[3])["status"], "error")
        self.assertEqual([self.result(candidate_id)["status"] for candidate_id in CANDIDATES[:2]], ["complete"] * 2)

    def test_an_output_stream_that_breaks_after_a_case_phase_still_lets_its_result_reach_disk(self) -> None:
        self.preregister()
        stream = BrokenPipeStream("case phase complete")
        code, _, err = self.cli("run", "--candidate", GEMINI[0], environ=BOTH_KEYS, stdout=stream)
        self.assertEqual(code, 1, err)
        self.assertTrue(stream.broken)
        cause = "BrokenPipeError: [Errno 32] Broken pipe"
        self.assertIn(f"error: the run stopped while starting {GEMINI[0]}: {cause}", err)
        document = self.result(GEMINI[0])
        self.assertEqual((document["status"], document["summary"]["cases_measured"]), ("error", 50))
        self.assertEqual(document["error"], f"the run stopped while starting {GEMINI[0]}, {CUT_SHORT}: {cause}")
        self.assertGreater(document["summary"]["cost_usd"], 0.0)

    def test_an_exit_requested_inside_the_run_goes_on_after_every_started_result_is_written(self) -> None:
        self.preregister()
        self.fail_when_building(2, SystemExit(3))
        with self.assertRaises(SystemExit) as caught:
            self.cli("run", "--candidate", GEMINI[0], "--candidate", GEMINI[1], environ=BOTH_KEYS)
        self.assertEqual(caught.exception.code, 3)
        document = self.result(GEMINI[0])
        self.assertEqual((document["status"], document["summary"]["cases_measured"]), ("error", 50))
        self.assertEqual(document["error"], f"the run stopped while starting {GEMINI[1]}, {CUT_SHORT}: SystemExit: 3")
        self.assertFalse((self.out_dir / f"{GEMINI[1]}.json").exists())

    def test_an_exit_requested_inside_a_case_phase_goes_on_after_every_started_result_is_written(self) -> None:
        self.preregister()
        canned = self.make_client
        self.make_client = lambda: (
            FakeModelClient(SystemExit(6), clock=self.clock) if len(self.built) == 2 else canned()
        )
        with self.assertRaises(SystemExit) as caught:
            self.cli("run", "--candidate", GEMINI[0], "--candidate", GEMINI[1], environ=BOTH_KEYS)
        self.assertEqual(caught.exception.code, 6)
        first, second = self.result(GEMINI[0]), self.result(GEMINI[1])
        self.assertEqual((first["status"], first["summary"]["cases_measured"]), ("error", 50))
        self.assertEqual(first["error"], f"the run stopped while starting {GEMINI[1]}, {CUT_SHORT}: SystemExit: 6")
        self.assertEqual(
            (second["status"], second["error"], second["summary"]["cases_run"]), ("error", "SystemExit: 6", 0)
        )
        self.assertGreater(second["summary"]["cost_usd"], 0.0)  # the request it cut short counts at its bound

    def test_an_exit_requested_inside_a_measurement_goes_on_after_every_started_result_is_written(self) -> None:
        self.preregister()
        self.make_client = lambda: InterruptingClient(self.clock, answers=50, failure=SystemExit(8))
        with self.assertRaises(SystemExit) as caught:
            self.cli("run", "--candidate", GEMINI[0], "--candidate", GEMINI[1], environ=BOTH_KEYS)
        self.assertEqual(caught.exception.code, 8)
        first, second = self.result(GEMINI[0]), self.result(GEMINI[1])
        self.assertEqual((first["status"], first["error"]), ("error", "SystemExit: 8"))
        self.assertEqual(first["phases"]["sustained_rate"]["status"], "error")
        reason = f"the run stopped while measuring the sustained rate of {GEMINI[0]}, {CUT_SHORT}: SystemExit: 8"
        self.assertEqual((second["status"], second["error"]), ("error", reason))

    def test_an_interrupt_during_the_final_writes_after_an_error_exits_130(self) -> None:
        self.preregister()
        failing, interrupted = (self.out_dir / f"{candidate_id}.json" for candidate_id in CANDIDATES[2:4])
        writes: list[Path] = []

        def write(path: Path, document: dict[str, Any]) -> str:
            writes.append(path)
            if path == failing:
                raise OSError(errno.ENOSPC, "No space left on device")
            if path == interrupted and writes.count(path) == 1:
                raise KeyboardInterrupt
            return write_json(path, document)

        with mock.patch.object(cli_module, "write_json", side_effect=write):
            code, out, err = self.cli_without_escape("run", environ=BOTH_KEYS)
        self.assertEqual(code, 130, out + err)
        self.assertEqual(writes.count(interrupted), 2)
        self.assertEqual(self.result(CANDIDATES[3])["status"], "error")

    def test_an_interrupt_in_every_final_write_of_one_result_never_keeps_the_others_from_disk(self) -> None:
        self.preregister()
        self.make_client = lambda: InterruptingClient(self.clock, answers=50)  # the first interrupt: a measurement
        failing = self.out_dir / f"{CANDIDATES[1]}.json"
        with self.raising_on_write(failing, KeyboardInterrupt()):
            code, out, err = self.cli_without_escape("run", environ=BOTH_KEYS)
        self.assertEqual(code, 130, out + err)
        self.assertEqual(self.failing_writes, 2)  # the write that the interrupt cut short was tried once more
        self.assertFalse(failing.exists())
        self.assertIn(
            f"error: [{CANDIDATES[1]}] its result could not be written (KeyboardInterrupt); the list-price cost it "
            "committed, USD ",
            err,
        )
        for candidate_id in (CANDIDATES[0], *CANDIDATES[2:]):
            self.assertEqual(self.result(candidate_id)["status"], "interrupted")

    def test_a_final_write_that_an_interrupt_cut_short_is_tried_once_more(self) -> None:
        self.preregister()
        self.make_client = lambda: InterruptingClient(self.clock, answers=50)
        with self.raising_on_write(self.out_dir / f"{CANDIDATES[1]}.json", KeyboardInterrupt(), times=1):
            code, out, err = self.cli_without_escape("run", environ=BOTH_KEYS)
        self.assertEqual(code, 130, out + err)
        self.assertEqual(self.failing_writes, 2)
        self.assertNotIn("could not be written", err)
        self.assertEqual([self.result(candidate_id)["status"] for candidate_id in CANDIDATES], ["interrupted"] * 5)

    def test_a_result_in_place_when_an_interrupt_cut_its_write_short_counts_as_written(self) -> None:
        """An interrupt arrives right after a final write put its result file in place, before the run noted it as
        written. The retry of that write finds the result that this entry wrote and counts it as written, instead of
        writing it again or reporting its cost as lost."""
        self.preregister()
        self.make_client = lambda: InterruptingClient(self.clock, answers=50)  # the first interrupt: a measurement
        target = self.out_dir / f"{CANDIDATES[1]}.json"
        writes: list[Path] = []

        def write_then_interrupt(path: Path, document: dict[str, Any]) -> str:
            digest = write_json(path, document)
            writes.append(path)
            if path == target and writes.count(path) == 1:
                raise KeyboardInterrupt  # once the file is in place
            return digest

        with mock.patch.object(cli_module, "write_json", side_effect=write_then_interrupt):
            code, out, err = self.cli_without_escape("run", environ=BOTH_KEYS)
        self.assertEqual(code, 130, out + err)
        self.assertEqual(writes.count(target), 1)  # never written twice
        self.assertIn(f"[{CANDIDATES[1]}] result already written: ", out)
        self.assertNotIn("could not be written", err)
        self.assertEqual([self.result(candidate_id)["status"] for candidate_id in CANDIDATES], ["interrupted"] * 5)

    def test_a_billing_stop_stays_the_stop_when_the_output_stream_breaks_on_its_line(self) -> None:
        """The stop is decided before its line is printed: an output stream that breaks on the line of a billing stop,
        that of a case phase or the refusal of a candidate whose lookup met one while another run holds its marker,
        leaves every cut-short result stopped_by_billing and the exit status 1."""
        for name, trigger in (
            ("case-phase", f"[{CLAUDE[0]}] case phase stopped_by_billing"),
            ("lookup", f"[{CLAUDE[0]}] refused: its Models API lookup met a billing stop"),
        ):
            with self.subTest(name=name):
                out_dir = self.root / name
                self.preregister(out_dir=out_dir)
                marker = marker_path(out_dir, CLAUDE[0])

                def taken_then_stopped(marker: Path = marker) -> ModelClient:
                    marker.write_text("another run\n", encoding="ascii")  # another run takes it meanwhile
                    return IdentifiedClient(self.clock, [], billing_stop())

                if name == "lookup":
                    self.client_for[CLAUDE[0]] = taken_then_stopped
                else:
                    self.client_for[CLAUDE[0]] = lambda: InterruptingClient(self.clock, 10, billing_stop())
                stream = BrokenPipeStream(trigger)
                code, _, err = self.cli(
                    "run",
                    "--candidate",
                    GEMINI[0],
                    "--candidate",
                    CLAUDE[0],
                    environ=BOTH_KEYS,
                    stdout=stream,
                    out_dir=out_dir,
                )
                self.assertTrue(stream.broken)
                self.assertEqual(code, 1, err)
                self.assertIn(f"error: the run stopped at once at a billing stop of {CLAUDE[0]}: {BILLING_REASON}", err)
                reason = f"the run stopped at once at a billing stop of {CLAUDE[0]}, {CUT_SHORT}: {BILLING_REASON}"
                first = self.result(GEMINI[0], out_dir)
                self.assertEqual((first["status"], first["error"]), ("stopped_by_billing", reason))
                haiku = out_dir / f"{CLAUDE[0]}.json"
                if name == "lookup":
                    self.assertFalse(haiku.exists())
                else:
                    self.assertEqual(self.result(CLAUDE[0], out_dir)["status"], "stopped_by_billing")

    def test_the_lines_that_report_a_billing_stop_keep_their_text_and_their_order(self) -> None:
        """The lines that report a billing stop are printed once the stop is decided, with the stop's lines, and read
        as before: in a case phase the stop's line, its case's line and the case phase's line; after a Models API lookup
        that met one, the lookup's line and the case phase's line, or, when another run took the candidate's marker
        meanwhile, the lookup's line and the candidate's refusal; then the reason on the error stream."""
        for where in ("case", "lookup", "lookup-taken"):
            with self.subTest(where=where):
                out_dir = self.root / where
                self.preregister(out_dir=out_dir)
                marker = marker_path(out_dir, CLAUDE[0])

                def taken_then_stopped(marker: Path = marker) -> ModelClient:
                    marker.write_text("another run\n", encoding="ascii")  # another run takes it meanwhile
                    return IdentifiedClient(self.clock, [], billing_stop())

                if where == "lookup-taken":
                    self.client_for[CLAUDE[0]] = taken_then_stopped
                    expected = [
                        f"[{CLAUDE[0]}] ANTHROPIC_API_KEY read from the environment",
                        f"[{CLAUDE[0]}] model identity not read: ProviderError: billing_stop: {BILLING_REASON}",
                        f"[{CLAUDE[0]}] refused: its Models API lookup met a billing stop, and its marker",
                    ]
                elif where == "case":
                    self.client_for[CLAUDE[0]] = functools.partial(BillingStopClient, self.clock, 5)
                    expected = [
                        f"[{CLAUDE[0]}] R05 pass after 1 attempt(s), last outcome valid, 2000 ms",
                        f"[{CLAUDE[0]}] R06: billing stop before attempt 1: {BILLING_REASON}; no further request",
                        f"[{CLAUDE[0]}] R06 NOT MEASURED (billing stop) after 0 attempt(s), last outcome none, 0 ms",
                        f"[{CLAUDE[0]}] case phase stopped_by_billing: 6 cases recorded, list-price cost committed",
                    ]
                else:
                    self.client_for[CLAUDE[0]] = functools.partial(IdentifiedClient, self.clock, [], billing_stop())
                    expected = [
                        f"[{CLAUDE[0]}] ANTHROPIC_API_KEY read from the environment",
                        f"[{CLAUDE[0]}] model identity not read: ProviderError: billing_stop: {BILLING_REASON}",
                        f"[{CLAUDE[0]}] case phase stopped_by_billing: 0 cases recorded, list-price cost committed",
                    ]
                code, out, err = self.cli(
                    "run", "--candidate", GEMINI[0], "--candidate", CLAUDE[0], environ=BOTH_KEYS, out_dir=out_dir
                )
                self.assertEqual(code, 1, out + err)
                lines = out.splitlines()
                start = lines.index(expected[0])
                self.assertEqual(len(lines[start : start + len(expected)]), len(expected), out)
                for line, beginning in zip(lines[start : start + len(expected)], expected, strict=True):
                    self.assertTrue(line.startswith(beginning), f"{line!r} does not start with {beginning!r}")
                self.assertIn(f"error: the run stopped at once at a billing stop of {CLAUDE[0]}: {BILLING_REASON}", err)

    def test_a_billing_stop_whose_request_outlives_the_reader_of_the_output_stays_the_stop_and_exits_1(self) -> None:
        """The review's scenario (a): the reader of the pipe that takes the run's output ends while the sixth request of
        claude-haiku-5-5 is in flight, with no signal, and the answer is a billing stop. The stop is decided before
        anything about it is printed, and every line that then cannot be printed (EPIPE) is dropped: every cut-short
        result reads stopped_by_billing with the reason, the reason reaches the error stream, and the run exits 1."""
        self.preregister()
        broken = threading.Event()
        self.client_for[CLAUDE[0]] = functools.partial(BillingStopClient, self.clock, 5, broken=broken)
        arguments = ("--candidate", GEMINI[0], "--candidate", CLAUDE[0], "--candidate", CLAUDE[1])
        code, printed, err = self.cli("run", *arguments, environ=BOTH_KEYS, stdout=DeadPipeStream(broken))
        self.assertTrue(broken.is_set())
        self.assertEqual(code, 1, printed + err)
        self.assertEqual([candidate_id for candidate_id, _ in self.built], [GEMINI[0], CLAUDE[0]])
        haiku = self.result(CLAUDE[0])
        summary = haiku["summary"]
        self.assertEqual(
            (haiku["status"], haiku["error"], haiku["phases"]["cases"]["status"], summary["billing_stop"]),
            ("stopped_by_billing", BILLING_REASON, "stopped_by_billing", BILLING_REASON),
        )
        self.assertEqual(
            (summary["cases_run"], summary["passes"], summary["cases_not_measured_billing_stop"]), (6, 5, 1)
        )
        self.assertTrue(marker_path(self.out_dir, CLAUDE[0]).exists())
        first = self.result(GEMINI[0])
        reason = f"the run stopped at once at a billing stop of {CLAUDE[0]}, {CUT_SHORT}: {BILLING_REASON}"
        self.assertEqual(
            (first["status"], first["error"], first["summary"]["billing_stop"]), ("stopped_by_billing", reason, reason)
        )
        self.assertIn(f"error: the run stopped at once at a billing stop of {CLAUDE[0]}: {BILLING_REASON}", err)
        self.assertNotIn("BrokenPipeError", err + json.dumps([haiku, first]))
        self.assertIn(f"[{CLAUDE[0]}] R05 pass", printed)
        self.assertNotIn(f"[{CLAUDE[0]}] R06", printed)  # the reader was gone: the lines were dropped
        self.assertFalse((self.out_dir / f"{CLAUDE[1]}.json").exists())
        self.assertFalse(marker_path(self.out_dir, CLAUDE[1]).exists())

    def test_a_billing_stop_then_a_hang_up_or_a_ctrl_c_right_after_its_answer_keeps_every_billing_status(self) -> None:
        """The review's scenario (b): the sixth request of claude-haiku-5-5 is answered with a billing stop, and at the
        clock reading right after that answer, outside any wait, the terminal closes and SIGHUP comes (every write then
        fails with EIO), or a Ctrl-C ends the reader of the output's pipe and SIGINT comes (EPIPE). The billing stop was
        decided first: every cut-short result reads stopped_by_billing with the reason, and the signal, which stays
        pending, only sets the exit status, 129 or 130."""
        if not hasattr(signal, "SIGHUP"):
            self.skipTest("this platform has no SIGHUP")
        noted = self.guard_signals()
        reason = f"the run stopped at once at a billing stop of {CLAUDE[0]}, {CUT_SHORT}: {BILLING_REASON}"
        notice = f"error: the run stopped at once at a billing stop of {CLAUDE[0]}: {BILLING_REASON}"
        for signum in (signal.SIGHUP, signal.SIGINT):
            with self.subTest(signal=signum.name):
                out_dir = self.root / signum.name
                self.preregister(out_dir=out_dir)
                self.built.clear()
                closed = threading.Event()
                reading = ClosingAtNextReading(self.clock, closed, signum)
                self.client_for[CLAUDE[0]] = functools.partial(BillingStopClient, self.clock, 5, then=reading)
                terminal = signum == signal.SIGHUP
                stdout = TerminalStream(closed) if terminal else DeadPipeStream(closed)
                stderr = TerminalStream(closed) if terminal else io.StringIO()  # only the output goes into the pipe
                code, printed, err = self.cli_without_escape(
                    "run",
                    "--candidate",
                    GEMINI[0],
                    "--candidate",
                    CLAUDE[0],
                    "--candidate",
                    CLAUDE[1],
                    environ=BOTH_KEYS,
                    stdout=stdout,
                    stderr=stderr,
                    out_dir=out_dir,
                    runtime=reading.runtime(),
                )
                self.assertEqual((reading.sent, code), (1, 128 + signum), printed + err)
                self.assertEqual([candidate_id for candidate_id, _ in self.built], [GEMINI[0], CLAUDE[0]])
                haiku, first = self.result(CLAUDE[0], out_dir), self.result(GEMINI[0], out_dir)
                self.assertEqual(
                    (haiku["status"], haiku["error"], haiku["phases"]["cases"]["status"]),
                    ("stopped_by_billing", BILLING_REASON, "stopped_by_billing"),
                )
                self.assertEqual((haiku["summary"]["cases_run"], haiku["summary"]["billing_stop"]), (6, BILLING_REASON))
                self.assertEqual(
                    (first["status"], first["error"], first["phases"]["cases"]["status"]),
                    ("stopped_by_billing", reason, "complete"),
                )
                self.assertNotIn(f"[{CLAUDE[0]}] R06", printed)  # printed after the decision, on a gone stream
                if not terminal:
                    self.assertIn(notice, err)
                self.assertFalse((out_dir / f"{CLAUDE[1]}.json").exists())
                self.assertEqual(noted, [])
                self.assert_handlers_restored()

    def test_a_line_that_reports_a_billing_stop_and_cannot_be_printed_changes_neither_status_nor_exit(self) -> None:
        """The output breaks as the first line that reports a billing stop is printed: the stop's line in a case phase,
        or the line of the Models API lookup that met it. Into a pipe whose reader went away (no signal) the run exits
        1 and the reason reaches the error stream; on a terminal that is closed as the line is printed (SIGHUP first,
        which stays pending, then EIO) it exits 129. Either way every cut-short result reads stopped_by_billing, and
        claude-haiku-5-5, whose marker this run holds, gets its result."""
        if not hasattr(signal, "SIGHUP"):
            self.skipTest("this platform has no SIGHUP")
        noted = self.guard_signals()
        reason = f"the run stopped at once at a billing stop of {CLAUDE[0]}, {CUT_SHORT}: {BILLING_REASON}"
        for where, trigger, cases in (
            ("case", f"[{CLAUDE[0]}] R06: billing stop before attempt 1: ", 6),
            ("lookup", f"[{CLAUDE[0]}] model identity not read: ProviderError: billing_stop: ", 0),
        ):
            for output in ("pipe", "terminal"):
                with self.subTest(where=where, output=output):
                    out_dir = self.root / f"{where}-{output}"
                    self.preregister(out_dir=out_dir)
                    self.built.clear()
                    self.client_for[CLAUDE[0]] = (
                        functools.partial(BillingStopClient, self.clock, 5)
                        if where == "case"
                        else functools.partial(IdentifiedClient, self.clock, [], billing_stop())
                    )
                    closed = threading.Event()
                    pipe = BrokenPipeStream(trigger)
                    stdout = pipe if output == "pipe" else ClosingStream(closed, trigger, signal.SIGHUP)
                    stderr = io.StringIO() if output == "pipe" else TerminalStream(closed)
                    code, _, err = self.cli_without_escape(
                        "run",
                        "--candidate",
                        GEMINI[0],
                        "--candidate",
                        CLAUDE[0],
                        "--candidate",
                        CLAUDE[1],
                        environ=BOTH_KEYS,
                        stdout=stdout,
                        stderr=stderr,
                        out_dir=out_dir,
                    )
                    self.assertTrue(pipe.broken if output == "pipe" else closed.is_set())
                    self.assertEqual(code, 1 if output == "pipe" else 129, err)
                    self.assertEqual([candidate_id for candidate_id, _ in self.built], [GEMINI[0], CLAUDE[0]])
                    haiku, first = self.result(CLAUDE[0], out_dir), self.result(GEMINI[0], out_dir)
                    self.assertEqual(
                        (haiku["status"], haiku["error"], haiku["summary"]["cases_run"]),
                        ("stopped_by_billing", BILLING_REASON, cases),
                    )
                    self.assertTrue(marker_path(out_dir, CLAUDE[0]).exists())
                    self.assertEqual((first["status"], first["error"]), ("stopped_by_billing", reason))
                    if output == "pipe":
                        self.assertIn(
                            f"error: the run stopped at once at a billing stop of {CLAUDE[0]}: {BILLING_REASON}", err
                        )
                    self.assertFalse((out_dir / f"{CLAUDE[1]}.json").exists())
                    self.assertEqual(noted, [])
                    self.assert_handlers_restored()

    def test_an_exit_request_or_an_interrupt_while_a_stop_line_is_printed_waits_for_every_result(self) -> None:
        """Before the final writes the run prints the stop's lines and its notice. An exit request (SystemExit) or an
        interrupt that no signal raised (KeyboardInterrupt) arrives while the line of a billing stop, or the stop's
        notice, is printed, with or without a SIGTERM that came first and stays pending. It is noted, as one that
        arrives during a write is: every cut-short result is written and reads stopped_by_billing; then an exit request
        is raised again, and otherwise the run exits 130, or 143 when the SIGTERM came first."""
        noted = self.guard_signals()
        line = f"[{CLAUDE[0]}] R06: billing stop before attempt 1: "
        notice = f"error: the run stopped at once at a billing stop of {CLAUDE[0]}: "
        reason = f"the run stopped at once at a billing stop of {CLAUDE[0]}, {CUT_SHORT}: {BILLING_REASON}"
        scenarios: tuple[tuple[str, str, BaseException, int | None, int | None], ...] = (
            ("exit-at-a-line", line, SystemExit(9), None, None),
            ("exit-at-the-notice", notice, SystemExit(10), None, None),
            ("interrupt-at-a-line", line, KeyboardInterrupt(), None, 130),
            ("exit-after-a-signal", line, SystemExit(11), signal.SIGTERM, None),
            ("interrupt-after-a-signal", notice, KeyboardInterrupt(), signal.SIGTERM, 143),
        )
        for name, trigger, failure, signum, expected in scenarios:
            with self.subTest(arrives=name):
                out_dir = self.root / name
                self.preregister(out_dir=out_dir)
                self.client_for[CLAUDE[0]] = functools.partial(BillingStopClient, self.clock, 5)
                stream: RaisingStream | RaisingAfterSignalStream = (
                    RaisingStream(trigger, failure)
                    if signum is None
                    else RaisingAfterSignalStream(trigger, signum, failure)
                )
                stdout = stream if trigger == line else io.StringIO()
                stderr = stream if trigger == notice else io.StringIO()
                arguments = ("run", "--candidate", GEMINI[0], "--candidate", CLAUDE[0])
                if isinstance(failure, SystemExit):
                    with self.no_escape(), self.assertRaises(SystemExit) as caught:
                        self.cli(*arguments, environ=BOTH_KEYS, stdout=stdout, stderr=stderr, out_dir=out_dir)
                    self.assertEqual(caught.exception.code, failure.code)
                else:
                    code, out, err = self.cli_without_escape(
                        *arguments, environ=BOTH_KEYS, stdout=stdout, stderr=stderr, out_dir=out_dir
                    )
                    self.assertEqual(code, expected, out + err)
                self.assertTrue(stream.raised)
                for candidate_id, error in ((CLAUDE[0], BILLING_REASON), (GEMINI[0], reason)):
                    document = self.result(candidate_id, out_dir)
                    self.assertEqual((document["status"], document["error"]), ("stopped_by_billing", error))
                self.assertEqual(noted, [])
                self.assert_handlers_restored()

    def test_an_exit_requested_during_the_final_writes_goes_on_after_every_one_is_tried(self) -> None:
        self.guard_signals()
        self.preregister()
        self.make_client = lambda: InterruptingClient(self.clock, answers=50)
        failing = self.out_dir / f"{CANDIDATES[1]}.json"
        with self.raising_on_write(failing, SystemExit(4), times=1), self.assertRaises(SystemExit) as caught:
            self.cli("run", environ=BOTH_KEYS)
        self.assertEqual(caught.exception.code, 4)
        self.assertEqual([self.result(candidate_id)["status"] for candidate_id in CANDIDATES], ["interrupted"] * 5)
        self.assert_handlers_restored()  # also when the run ends by raising the exit request again

    def test_a_second_signal_of_any_kind_during_the_final_writes_is_held_back_until_they_are_done(self) -> None:
        noted = self.guard_signals()
        for signum in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            with self.subTest(signal=signum.name):
                out_dir = self.root / signum.name
                self.preregister(out_dir=out_dir)
                stream = SignallingStream("could not be written", signum)  # while the lost write is reported
                with self.no_space_for(out_dir / f"{CANDIDATES[2]}.json"):
                    code, out, _ = self.cli_without_escape("run", environ=BOTH_KEYS, stderr=stream, out_dir=out_dir)
                self.assertTrue(stream.signalled)
                self.assertEqual(code, 128 + signum, out + stream.getvalue())
                self.assertEqual(self.result(CANDIDATES[3], out_dir)["status"], "error")  # written after the signal
                self.assertEqual(noted, [])
                self.assert_handlers_restored()

    def test_after_a_signal_stopped_the_run_another_one_during_the_final_writes_is_held_back(self) -> None:
        noted = self.guard_signals()
        self.preregister()
        self.client_for[CLAUDE[0]] = lambda: SignallingClient(self.clock, 9, signal.SIGTERM)
        stream = SignallingStream("could not be written", signal.SIGHUP)
        with self.no_space_for(self.out_dir / f"{GEMINI[0]}.json"):
            code, out, _ = self.cli_without_escape(
                "run",
                "--candidate",
                GEMINI[0],
                "--candidate",
                GEMINI[1],
                "--candidate",
                CLAUDE[0],
                environ=BOTH_KEYS,
                stderr=stream,
            )
        self.assertTrue(stream.signalled)
        self.assertEqual(code, 143, out + stream.getvalue())  # the signal that stopped the run decides
        self.assertFalse((self.out_dir / f"{GEMINI[0]}.json").exists())
        second, haiku = self.result(GEMINI[1]), self.result(CLAUDE[0])  # both written after the SIGHUP
        reason = f"the run was interrupted by SIGTERM while starting {CLAUDE[0]}, {CUT_SHORT}"
        self.assertEqual((second["status"], second["error"]), ("interrupted", reason))
        self.assertEqual(
            (haiku["status"], haiku["error"]), ("interrupted", "the case phase was interrupted by SIGTERM")
        )
        self.assertEqual(noted, [])
        self.assert_handlers_restored()

    def test_sigterm_and_sighup_stop_a_case_phase_like_ctrl_c_and_every_started_result_names_the_signal(self) -> None:
        noted = self.guard_signals()
        for signum in (signal.SIGTERM, signal.SIGHUP):
            with self.subTest(signal=signum.name):
                out_dir = self.root / signum.name
                self.preregister(out_dir=out_dir)
                self.built.clear()
                self.client_for[CLAUDE[0]] = functools.partial(SignallingClient, self.clock, 9, signum)
                code, out, err = self.cli_without_escape(
                    "run",
                    "--candidate",
                    GEMINI[0],
                    "--candidate",
                    CLAUDE[0],
                    "--candidate",
                    CLAUDE[1],
                    environ=BOTH_KEYS,
                    out_dir=out_dir,
                )
                self.assertEqual(code, 128 + signum, out + err)
                self.assertEqual([candidate_id for candidate_id, _ in self.built], [GEMINI[0], CLAUDE[0]])
                self.assertFalse((out_dir / f"{CLAUDE[1]}.json").exists())  # no further phase starts
                haiku = self.result(CLAUDE[0], out_dir)
                self.assertEqual(
                    (haiku["status"], haiku["error"], haiku["phases"]["cases"]["status"]),
                    ("interrupted", f"the case phase was interrupted by {signum.name}", "interrupted"),
                )
                self.assertEqual(haiku["summary"]["cases_run"], 9)
                self.assertGreater(haiku["summary"]["cost_usd"], 0.0)
                first = self.result(GEMINI[0], out_dir)
                reason = f"the run was interrupted by {signum.name} while starting {CLAUDE[0]}, {CUT_SHORT}"
                self.assertEqual(
                    (first["status"], first["error"], first["phases"]["sustained_rate"]), ("interrupted", reason, None)
                )
                self.assertEqual((first["summary"]["cases_measured"], first["summary"]["a3_gate"]), (50, "incomplete"))
                self.assertEqual(noted, [])  # the run took the signal, not the handler of this test
                self.assert_handlers_restored()

    def test_a_terminal_closed_during_a_case_phase_keeps_every_status_and_exits_129(self) -> None:
        """Closing the terminal hangs it up, so that every later write fails with EIO, and sends SIGHUP. The run decides
        its stop before it prints anything more, so every cut-short result reads interrupted by SIGHUP and it exits
        129 (written results, unprinted lines)."""
        if not hasattr(signal, "SIGHUP"):
            self.skipTest("this platform has no SIGHUP")
        noted = self.guard_signals()
        self.preregister()
        hung_up = threading.Event()
        self.client_for[CLAUDE[0]] = lambda: HangingUpClient(self.clock, 9, hung_up)
        out, err = TerminalStream(hung_up), TerminalStream(hung_up)
        arguments = ("--candidate", GEMINI[0], "--candidate", CLAUDE[0], "--candidate", CLAUDE[1])
        code, printed, _ = self.cli_without_escape("run", *arguments, environ=BOTH_KEYS, stdout=out, stderr=err)
        self.assertTrue(hung_up.is_set())
        self.assertEqual(code, 129, printed)
        self.assertEqual([candidate_id for candidate_id, _ in self.built], [GEMINI[0], CLAUDE[0]])
        self.assertFalse((self.out_dir / f"{CLAUDE[1]}.json").exists())  # no further phase starts
        haiku = self.result(CLAUDE[0])
        self.assertEqual((haiku["status"], haiku["error"]), ("interrupted", "the case phase was interrupted by SIGHUP"))
        self.assertEqual(haiku["summary"]["cases_run"], 9)
        first = self.result(GEMINI[0])
        reason = f"the run was interrupted by SIGHUP while starting {CLAUDE[0]}, {CUT_SHORT}"
        self.assertEqual(
            (first["status"], first["error"], first["phases"]["sustained_rate"]), ("interrupted", reason, None)
        )
        self.assertNotIn("case phase interrupted", printed)  # the terminal was gone; the line was dropped
        self.assertEqual(noted, [])
        self.assert_handlers_restored()

    def test_a_second_signal_while_the_case_phase_line_is_printed_is_held_back(self) -> None:
        """After a SIGHUP stopped a case phase, a SIGTERM that arrives while its case-phase line is printed is held
        back: the stop was decided before the line, so the SIGHUP decides the statuses and the exit status."""
        noted = self.guard_signals()
        self.preregister()
        self.client_for[CLAUDE[0]] = lambda: SignallingClient(self.clock, 9, signal.SIGHUP)
        stream = SignallingStream("case phase interrupted", signal.SIGTERM)
        code, _, err = self.cli_without_escape(
            "run", "--candidate", GEMINI[0], "--candidate", CLAUDE[0], environ=BOTH_KEYS, stdout=stream
        )
        self.assertTrue(stream.signalled)
        self.assertEqual(code, 129, stream.getvalue() + err)
        self.assertIn(f"[{CLAUDE[0]}] case phase interrupted: 9 cases recorded, list-price cost", stream.getvalue())
        reason = f"the run was interrupted by SIGHUP while starting {CLAUDE[0]}, {CUT_SHORT}"
        self.assertEqual((self.result(GEMINI[0])["status"], self.result(GEMINI[0])["error"]), ("interrupted", reason))
        self.assertEqual(self.result(CLAUDE[0])["error"], "the case phase was interrupted by SIGHUP")
        self.assertEqual(noted, [])
        self.assert_handlers_restored()

    def test_a_terminal_closed_right_after_a_request_reads_as_its_hang_up_everywhere_and_exits_129(self) -> None:
        """The review's scenario: the terminal closes, and SIGHUP comes, at the clock reading right after the tenth
        request of claude-haiku-5-5 returns, outside any wait. The SIGHUP is pending when the next print, the line of
        that case, fails with EIO; that failure is recorded as the SIGHUP's interrupt, so every cut-short result reads
        interrupted with SIGHUP named, and the run exits 129."""
        if not hasattr(signal, "SIGHUP"):
            self.skipTest("this platform has no SIGHUP")
        noted = self.guard_signals()
        self.preregister()
        closed = threading.Event()
        reading = ClosingAtNextReading(self.clock, closed, signal.SIGHUP)
        self.client_for[CLAUDE[0]] = lambda: ArmingClient(self.clock, 9, reading)
        out, err = TerminalStream(closed), TerminalStream(closed)
        arguments = ("--candidate", GEMINI[0], "--candidate", CLAUDE[0], "--candidate", CLAUDE[1])
        code, printed, _ = self.cli_without_escape(
            "run", *arguments, environ=BOTH_KEYS, stdout=out, stderr=err, runtime=reading.runtime()
        )
        self.assertEqual((reading.sent, code), (1, 129), printed)
        self.assertEqual([candidate_id for candidate_id, _ in self.built], [GEMINI[0], CLAUDE[0]])
        self.assertFalse((self.out_dir / f"{CLAUDE[1]}.json").exists())  # no further phase starts
        haiku = self.result(CLAUDE[0])
        self.assertEqual(
            (haiku["status"], haiku["error"], haiku["phases"]["cases"]["status"]),
            ("interrupted", "the case phase was interrupted by SIGHUP", "interrupted"),
        )
        self.assertEqual(haiku["summary"]["cases_run"], 10)  # the tenth case was recorded before its line failed
        self.assertGreater(haiku["summary"]["cost_usd"], 0.0)
        self.assertIn(f"[{CLAUDE[0]}] R09 pass", printed)
        self.assertNotIn(f"[{CLAUDE[0]}] R10", printed)
        first = self.result(GEMINI[0])
        reason = f"the run was interrupted by SIGHUP while starting {CLAUDE[0]}, {CUT_SHORT}"
        self.assertEqual(
            (first["status"], first["error"], first["phases"]["sustained_rate"]), ("interrupted", reason, None)
        )
        self.assertEqual(noted, [])
        self.assert_handlers_restored()

    def test_a_ctrl_c_that_ends_a_pipe_reader_right_after_a_request_reads_as_sigint_everywhere_and_exits_130(
        self,
    ) -> None:
        """The same with Ctrl-C reaching a job whose output is piped into another program: SIGINT comes at the clock
        reading right after the tenth request of claude-haiku-5-5, and the reader of the pipe ends with it, so the next
        print fails with EPIPE while the SIGINT is pending. Every cut-short result reads interrupted with SIGINT named,
        no failure is reported or recorded, and the run exits 130."""
        noted = self.guard_signals()
        self.preregister()
        closed = threading.Event()
        reading = ClosingAtNextReading(self.clock, closed, signal.SIGINT)
        self.client_for[CLAUDE[0]] = lambda: ArmingClient(self.clock, 9, reading)
        code, printed, err = self.cli_without_escape(
            "run",
            "--candidate",
            GEMINI[0],
            "--candidate",
            CLAUDE[0],
            environ=BOTH_KEYS,
            stdout=DeadPipeStream(closed),
            runtime=reading.runtime(),
        )
        self.assertEqual((reading.sent, code), (1, 130), printed + err)
        haiku, first = self.result(CLAUDE[0]), self.result(GEMINI[0])
        self.assertEqual(
            (haiku["status"], haiku["error"], haiku["summary"]["cases_run"]),
            ("interrupted", "the case phase was interrupted by SIGINT", 10),
        )
        reason = f"the run was interrupted by SIGINT while starting {CLAUDE[0]}, {CUT_SHORT}"
        self.assertEqual((first["status"], first["error"]), ("interrupted", reason))
        self.assertEqual(err, "")  # an interrupt: the error stream reports nothing
        self.assertNotIn("BrokenPipeError", json.dumps([haiku, first]))
        self.assertEqual(noted, [])
        self.assert_handlers_restored()

    def test_a_terminal_closed_while_a_marker_is_synced_gives_that_candidate_a_result_with_no_cost(self) -> None:
        """The terminal closes, and SIGHUP comes, while the marker of claude-haiku-5-5 is created and synced (outside
        any wait). Its "running 50 cases" line came before the marker, so nothing fails between the marker and its
        entry: the case phase stops at its first checkpoint, before anything is reserved or sent, and the candidate
        gets a result that ran no case and cost nothing. A later run skips it as an existing result instead of
        refusing it and counting its worst case."""
        if not hasattr(signal, "SIGHUP"):
            self.skipTest("this platform has no SIGHUP")
        noted = self.guard_signals()
        self.preregister()
        closed = threading.Event()
        target = marker_path(self.out_dir, CLAUDE[0])

        def create_then_close(path: Path, text: str) -> None:
            create_marker(path, text)
            if path == target:
                closed.set()
                signal.raise_signal(signal.SIGHUP)

        out, err = TerminalStream(closed), TerminalStream(closed)
        arguments = ("--candidate", GEMINI[0], "--candidate", CLAUDE[0], "--candidate", CLAUDE[1])
        with mock.patch.object(cli_module, "create_marker", side_effect=create_then_close):
            code, printed, _ = self.cli_without_escape("run", *arguments, environ=BOTH_KEYS, stdout=out, stderr=err)
        self.assertEqual(code, 129, printed)
        self.assertIn(f"[{CLAUDE[0]}] running 50 cases on ", printed)  # printed before the marker, so it got out
        self.assertTrue(target.exists())
        client = self.clients[CLAUDE[0]]
        assert isinstance(client, CannedClient)
        self.assertEqual(client.requests, 0)
        haiku = self.result(CLAUDE[0])
        summary = haiku["summary"]
        self.assertEqual((haiku["status"], haiku["error"]), ("interrupted", "the case phase was interrupted by SIGHUP"))
        self.assertEqual((summary["cases_run"], summary["requests"], summary["cost_usd"]), (0, 0, 0.0))
        first = self.result(GEMINI[0])
        reason = f"the run was interrupted by SIGHUP while starting {CLAUDE[0]}, {CUT_SHORT}"
        self.assertEqual((first["status"], first["error"]), ("interrupted", reason))
        self.assertFalse((self.out_dir / f"{CLAUDE[1]}.json").exists())
        self.assertEqual(noted, [])
        self.assert_handlers_restored()
        code, out_later, err_later = self.cli("run", "--candidate", CLAUDE[0], environ=BOTH_KEYS)
        self.assertEqual(code, 1, out_later + err_later)
        self.assertIn(f"[{CLAUDE[0]}] skipped: ", out_later)
        self.assertNotIn("has a marker", out_later)
        self.assertIn("remaining approved spend of route 4 (claude_api) USD 25.0000", out_later)
        self.assertEqual([candidate_id for candidate_id, _ in self.built], [GEMINI[0], CLAUDE[0]])

    def test_a_running_line_that_cannot_be_printed_leaves_no_marker_and_the_candidate_can_run_here_later(self) -> None:
        """A candidate's "running 50 cases" line is printed before its marker is created. When it cannot be printed,
        into a pipe whose reader went away (no signal) or on a terminal that is closed as it is printed (SIGHUP), the
        run stops before the marker exists: the candidate has neither a marker nor a result and sent nothing, so a
        later run into the same directory runs it instead of refusing it and counting its worst case."""
        if not hasattr(signal, "SIGHUP"):
            self.skipTest("this platform has no SIGHUP")
        noted = self.guard_signals()
        trigger = f"[{GEMINI[1]}] running 50 cases on "
        for name in ("pipe", "terminal"):
            with self.subTest(output=name):
                out_dir = self.root / name
                self.preregister(out_dir=out_dir)
                closed = threading.Event()
                stdout: io.StringIO = (
                    BrokenPipeStream(trigger) if name == "pipe" else ClosingStream(closed, trigger, signal.SIGHUP)
                )
                stderr = io.StringIO() if name == "pipe" else TerminalStream(closed)
                code, _, err = self.cli_without_escape(
                    "run",
                    "--candidate",
                    GEMINI[0],
                    "--candidate",
                    GEMINI[1],
                    environ=BOTH_KEYS,
                    stdout=stdout,
                    stderr=stderr,
                    out_dir=out_dir,
                )
                self.assertEqual(code, 1 if name == "pipe" else 129, err)
                self.assertFalse(marker_path(out_dir, GEMINI[1]).exists())
                self.assertFalse((out_dir / f"{GEMINI[1]}.json").exists())
                client = self.clients[GEMINI[1]]
                assert isinstance(client, CannedClient)
                self.assertEqual(client.requests, 0)
                first = self.result(GEMINI[0], out_dir)
                cause = f"BrokenPipeError: [Errno {errno.EPIPE}] Broken pipe"
                expected = (
                    ("error", f"the run stopped while starting {GEMINI[1]}, {CUT_SHORT}: {cause}")
                    if name == "pipe"
                    else ("interrupted", f"the run was interrupted by SIGHUP while starting {GEMINI[1]}, {CUT_SHORT}")
                )
                self.assertEqual((first["status"], first["error"]), expected)
                code, out, err = self.cli("run", "--candidate", GEMINI[1], environ=BOTH_KEYS, out_dir=out_dir)
                self.assertEqual(code, 0, out + err)
                self.assertNotIn("has a marker", out)
                self.assertEqual(self.result(GEMINI[1], out_dir)["status"], "complete")
                self.assertEqual(noted, [])
                self.assert_handlers_restored()

    def test_a_print_that_fails_while_a_signal_is_pending_between_two_phases_reads_as_its_interrupt(self) -> None:
        """The terminal is closed while the schedule prints the line that ends a case phase, outside both phases:
        SIGHUP comes first and stays pending, then the print fails with EIO. The schedule records that failure as the
        SIGHUP's interrupt: the candidate whose measurement it kept from running reads interrupted with SIGHUP named,
        nothing of the next candidate starts, and the run exits 129."""
        if not hasattr(signal, "SIGHUP"):
            self.skipTest("this platform has no SIGHUP")
        noted = self.guard_signals()
        self.preregister()
        closed = threading.Event()
        code, printed, _ = self.cli_without_escape(
            "run",
            "--candidate",
            GEMINI[0],
            "--candidate",
            CLAUDE[0],
            environ=BOTH_KEYS,
            stdout=ClosingStream(closed, f"[{GEMINI[0]}] case phase complete: ", signal.SIGHUP),
            stderr=TerminalStream(closed),
        )
        self.assertEqual(code, 129, printed)
        first = self.result(GEMINI[0])
        reason = f"the run was interrupted by SIGHUP while starting {GEMINI[0]}, {CUT_SHORT}"
        self.assertEqual(
            (first["status"], first["error"], first["phases"]["cases"]["status"], first["summary"]["cases_measured"]),
            ("interrupted", reason, "complete", 50),
        )
        self.assertEqual([candidate_id for candidate_id, _ in self.built], [GEMINI[0]])
        self.assertFalse(marker_path(self.out_dir, CLAUDE[0]).exists())
        self.assertEqual(noted, [])
        self.assert_handlers_restored()

    def test_a_print_that_fails_while_a_signal_is_pending_in_a_measurement_reads_as_its_interrupt(self) -> None:
        """The terminal is closed while a measurement prints its first line: SIGHUP comes first and stays pending, then
        the print fails with EIO inside the measurement. The measurement records that failure as the SIGHUP's
        interrupt and sends no probe request, every cut-short result names SIGHUP, and the run exits 129."""
        if not hasattr(signal, "SIGHUP"):
            self.skipTest("this platform has no SIGHUP")
        noted = self.guard_signals()
        self.preregister()
        closed = threading.Event()
        code, printed, _ = self.cli_without_escape(
            "run",
            "--candidate",
            GEMINI[0],
            "--candidate",
            CLAUDE[0],
            environ=BOTH_KEYS,
            stdout=ClosingStream(closed, f"[{GEMINI[0]}] sustained rate: ", signal.SIGHUP),
            stderr=TerminalStream(closed),
        )
        self.assertEqual(code, 129, printed)
        first, haiku = self.result(GEMINI[0]), self.result(CLAUDE[0])
        self.assertEqual(
            (first["status"], first["error"], first["phases"]["sustained_rate"]["status"]),
            ("interrupted", "the sustained-rate measurement was interrupted by SIGHUP", "interrupted"),
        )
        reason = f"the run was interrupted by SIGHUP while measuring the sustained rate of {GEMINI[0]}, {CUT_SHORT}"
        self.assertEqual(
            (haiku["status"], haiku["error"], haiku["phases"]["sustained_rate"]), ("interrupted", reason, None)
        )
        for candidate_id in (GEMINI[0], CLAUDE[0]):
            client = self.clients[candidate_id]
            assert isinstance(client, CannedClient)
            self.assertTrue(all(request.max_output_tokens is None for request in client.received))  # no probe sent
        self.assertEqual(noted, [])
        self.assert_handlers_restored()

    def test_an_exit_request_or_an_interrupt_while_a_signal_is_pending_reads_as_that_signals_interrupt(self) -> None:
        """Whatever arrives while a stop signal is pending counts as that signal's interrupt. A SIGTERM comes while a
        line is printed, and then, in place of that print, an exit request (SystemExit) or an interrupt that no signal
        raised (a bare KeyboardInterrupt): in claude-haiku-5-5's case phase (its first case line), in the schedule (the
        line that ends gemini-3-5-flash-lite's case phase) or in a measurement (its first line). Every cut-short result
        reads interrupted with SIGTERM named; an exit request is raised again once the results are written, and
        otherwise the run exits 143."""
        noted = self.guard_signals()
        haiku_cut = ("interrupted", "the case phase was interrupted by SIGTERM")
        haiku_after = (
            "interrupted",
            f"the run was interrupted by SIGTERM while measuring the sustained rate of {GEMINI[0]}, {CUT_SHORT}",
        )
        first_in_phase = f"the run was interrupted by SIGTERM while starting {CLAUDE[0]}, {CUT_SHORT}"
        first_in_schedule = f"the run was interrupted by SIGTERM while starting {GEMINI[0]}, {CUT_SHORT}"
        first_measured = "the sustained-rate measurement was interrupted by SIGTERM"
        phase, schedule, measurement = (
            f"[{CLAUDE[0]}] R01 pass",
            f"[{GEMINI[0]}] case phase complete: ",
            f"[{GEMINI[0]}] sustained rate: ",
        )
        scenarios: tuple[tuple[str, str, BaseException, str, tuple[str, str] | None], ...] = (
            ("exit-in-a-case-phase", phase, SystemExit(5), first_in_phase, haiku_cut),
            ("exit-in-the-schedule", schedule, SystemExit(6), first_in_schedule, None),
            ("exit-in-a-measurement", measurement, SystemExit(7), first_measured, haiku_after),
            ("interrupt-in-a-case-phase", phase, KeyboardInterrupt(), first_in_phase, haiku_cut),
            ("interrupt-in-the-schedule", schedule, KeyboardInterrupt(), first_in_schedule, None),
            ("interrupt-in-a-measurement", measurement, KeyboardInterrupt(), first_measured, haiku_after),
        )
        for name, trigger, failure, first_error, haiku_expected in scenarios:
            with self.subTest(arrives=name):
                out_dir = self.root / name
                self.preregister(out_dir=out_dir)
                stream = RaisingAfterSignalStream(trigger, signal.SIGTERM, failure)
                arguments = ("run", "--candidate", GEMINI[0], "--candidate", CLAUDE[0])
                if isinstance(failure, SystemExit):
                    with self.no_escape(), self.assertRaises(SystemExit) as caught:
                        self.cli(*arguments, environ=BOTH_KEYS, stdout=stream, out_dir=out_dir)
                    self.assertEqual(caught.exception.code, failure.code)
                else:
                    code, _, err = self.cli_without_escape(
                        *arguments, environ=BOTH_KEYS, stdout=stream, out_dir=out_dir
                    )
                    self.assertEqual(code, 143, err)
                self.assertTrue(stream.raised)
                first = self.result(GEMINI[0], out_dir)
                self.assertEqual((first["status"], first["error"]), ("interrupted", first_error))
                if haiku_expected is None:
                    self.assertFalse((out_dir / f"{CLAUDE[0]}.json").exists())  # it never started
                else:
                    haiku = self.result(CLAUDE[0], out_dir)
                    self.assertEqual((haiku["status"], haiku["error"]), haiku_expected)
                self.assertEqual(noted, [])
                self.assert_handlers_restored()

    def test_a_standard_stream_that_cannot_be_flushed_at_exit_is_pointed_at_the_null_device(self) -> None:
        """release_standard_streams, which process_main runs before the interpreter exits: a stream whose flush fails
        gets its descriptor pointed at the null device and is flushed again, so that the flush at shutdown succeeds;
        a stream that flushes is left alone. Descriptors of temporary files stand in for the terminal's."""

        class Stream(io.StringIO):
            """Test double of a standard stream on a descriptor; with failing set, its first flush fails with EIO."""

            def __init__(self, descriptor: int, failing: bool) -> None:
                super().__init__()
                self.descriptor = descriptor
                self.failing = failing
                self.flushes = 0

            def flush(self) -> None:
                self.flushes += 1
                if self.failing and self.flushes == 1:
                    raise OSError(errno.EIO, "Input/output error")

            def fileno(self) -> int:
                return self.descriptor

        null = Path(os.devnull).stat()
        with tempfile.TemporaryFile() as closed_terminal, tempfile.TemporaryFile() as working_terminal:
            broken, working = Stream(closed_terminal.fileno(), True), Stream(working_terminal.fileno(), False)
            release_standard_streams([broken, None, working])
            self.assertTrue(os.path.samestat(os.fstat(closed_terminal.fileno()), null))
            self.assertFalse(os.path.samestat(os.fstat(working_terminal.fileno()), null))
            self.assertEqual((broken.flushes, working.flushes), (2, 1))

    def test_a_process_whose_terminal_closes_during_a_case_phase_exits_129(self) -> None:
        """The whole process, as python -m spikes.a3_bakeoff runs it (process_main). A child process of this test runs
        the command line on a pseudo-terminal of this test (CLOSED_TERMINAL_CHILD). When its third candidate waits in
        a request, this test closes the terminal, so that every later write of the child fails with EIO, and sends
        that child SIGHUP, as closing a terminal window does. The first candidate's result cannot be written, so the
        final writes report it on the error stream, which fails too. The child exits 129: without the release of
        both standard streams, interpreter shutdown would fail to flush the one that holds unwritten output and turn
        129 into 120."""
        if os.name != "posix" or not hasattr(os, "openpty") or not hasattr(signal, "SIGHUP"):
            self.skipTest("needs a POSIX pseudo-terminal and SIGHUP")
        self.preregister()
        attempted = self.root / "lost-write-attempted"
        environment = {
            name: value for name, value in os.environ.items() if not name.startswith(("ANTHROPIC_", "GEMINI_"))
        }
        master, slave = os.openpty()
        try:
            child = subprocess.Popen(
                [sys.executable, "-c", CLOSED_TERMINAL_CHILD, str(self.config_path), str(self.out_dir), str(attempted)],
                cwd=PACKAGE_ROOT,
                stdin=slave,
                stdout=slave,
                stderr=slave,
                env=environment,
                start_new_session=True,
            )
        finally:
            os.close(slave)
        seen = b""
        try:
            while WAITING not in seen:
                ready, _, _ = select.select([master], [], [], 60)  # a failsafe: the child answers within seconds
                if not ready:
                    break
                try:
                    chunk = os.read(master, 65536)
                except OSError:  # the child has gone, and the terminal with it
                    break
                if not chunk:
                    break
                seen += chunk
        finally:
            os.close(master)  # the terminal goes away: every later write of the child fails
        if WAITING in seen:
            child.send_signal(signal.SIGHUP)  # to this test's own child only
        try:
            code = child.wait(timeout=120)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()
            self.fail("the child process never ended")
        printed = seen.decode("ascii", "replace")
        self.assertIn(WAITING, seen, printed)
        self.assertEqual(code, 129, printed)
        self.assertTrue(attempted.exists())  # the final writes met the lost write and reported it on the error stream
        self.assertFalse((self.out_dir / f"{GEMINI[0]}.json").exists())
        haiku, second = self.result(CLAUDE[0]), self.result(GEMINI[1])
        self.assertEqual((haiku["status"], haiku["error"]), ("interrupted", "the case phase was interrupted by SIGHUP"))
        reason = f"the run was interrupted by SIGHUP while starting {CLAUDE[0]}, {CUT_SHORT}"
        self.assertEqual((second["status"], second["error"]), ("interrupted", reason))

    def test_a_signal_during_a_measurement_stops_every_worker_and_is_named_in_every_result(self) -> None:
        if not hasattr(signal, "pthread_kill"):
            self.skipTest("a signal cannot be sent to the main thread from a worker here")
        noted = self.guard_signals()
        workers = 2
        self.write_config(lambda document: document["sustained_rate"].update({"concurrency": workers}))
        self.preregister()
        events = PoolEvents()
        client = HeldProbeClient(self.clock, events, held=workers, signum=signal.SIGTERM)
        self.client_for[GEMINI[0]] = lambda: client
        with mock.patch.object(
            harness_module, "ThreadPoolExecutor", lambda max_workers: WatchedPool(max_workers, events)
        ):
            code, out, err = self.cli_without_escape(
                "run", "--candidate", GEMINI[0], "--candidate", GEMINI[1], environ=BOTH_KEYS
            )
        self.assertEqual(code, 143, out + err)
        self.assertEqual(client.probes, workers)  # each worker's request was in flight at the signal; none followed
        first = self.result(GEMINI[0])
        self.assertEqual(
            (first["status"], first["error"], first["phases"]["sustained_rate"]["status"]),
            ("interrupted", "the sustained-rate measurement was interrupted by SIGTERM", "interrupted"),
        )
        second = self.result(GEMINI[1])
        reason = f"the run was interrupted by SIGTERM while measuring the sustained rate of {GEMINI[0]}, {CUT_SHORT}"
        self.assertEqual(
            (second["status"], second["error"], second["phases"]["sustained_rate"]), ("interrupted", reason, None)
        )
        self.assertEqual(noted, [])
        self.assert_handlers_restored()

    def test_a_signal_while_the_workers_are_submitted_stops_the_workers_already_started(self) -> None:
        noted = self.guard_signals()
        self.write_config(lambda document: document["sustained_rate"].update({"concurrency": 2}))
        self.preregister()
        events = PoolEvents()
        client = HeldProbeClient(self.clock, events, held=1)
        self.client_for[GEMINI[0]] = lambda: client
        with mock.patch.object(
            harness_module, "ThreadPoolExecutor", lambda max_workers: WatchedPool(max_workers, events, signal.SIGHUP)
        ):
            code, out, err = self.cli_without_escape("run", "--candidate", GEMINI[0], environ=BOTH_KEYS)
        self.assertEqual(code, 129, out + err)
        self.assertEqual(client.probes, 1)  # the first worker's request, in flight at the signal, and no other
        document = self.result(GEMINI[0])
        self.assertEqual(
            (document["status"], document["error"]),
            ("interrupted", "the sustained-rate measurement was interrupted by SIGHUP"),
        )
        self.assertEqual(noted, [])
        self.assert_handlers_restored()

    def test_a_run_takes_the_stop_signals_only_while_it_runs_and_an_ignored_one_stays_ignored(self) -> None:
        self.guard_signals()
        signal.signal(signal.SIGHUP, signal.SIG_IGN)  # as under nohup; the cleanup of guard_signals restores it
        self.guards[signal.SIGHUP] = signal.getsignal(signal.SIGHUP)
        self.preregister()
        client = HandlerWatchingClient(self.clock)
        self.client_for[GEMINI[0]] = lambda: client
        code, out, err = self.cli("run", "--candidate", GEMINI[0], environ=BOTH_KEYS)
        self.assertEqual(code, 0, out + err)
        self.assertEqual(client.handlers[signal.SIGHUP], signal.SIG_IGN)
        handler = client.handlers[signal.SIGINT]
        self.assertIsInstance(handler, StopSignals)  # the run's own handler, one for every stop signal
        self.assertIs(client.handlers[signal.SIGTERM], handler)
        self.assert_handlers_restored()

    def test_the_harness_takes_exactly_sigint_sigterm_and_sighup(self) -> None:
        self.assertEqual(STOP_SIGNALS, GUARDED_SIGNALS)

    def test_signal_handlers_change_only_where_python_runs_them_and_never_for_an_ignored_signal(self) -> None:
        before = {signum: signal.getsignal(signum) for signum in GUARDED_SIGNALS}
        seen: list[object] = []

        def elsewhere() -> None:
            signals = StopSignals()
            signals.pending = int(signal.SIGHUP)  # as if one had come: outside the main thread nothing raises it
            with signals_handled(signals), signals.waiting():
                signals.checkpoint()
                seen.append({signum: signal.getsignal(signum) for signum in GUARDED_SIGNALS})

        thread = threading.Thread(target=elsewhere)
        thread.start()
        thread.join()
        self.assertEqual(seen, [before])  # outside the main thread nothing is installed, and nothing is raised
        self.guard_signals()
        signal.signal(signal.SIGTERM, signal.SIG_IGN)  # the cleanup of guard_signals restores it
        signals = StopSignals()
        inside, release = threading.Event(), threading.Event()

        def wait_elsewhere() -> None:
            with signals.waiting():  # a wait outside the main thread lets no signal into the main thread
                inside.set()
                release.wait(timeout=10)

        with self.no_escape(), signals_handled(signals):
            self.assertEqual(signal.getsignal(signal.SIGTERM), signal.SIG_IGN)  # an ignored signal stays ignored
            self.assertIs(signal.getsignal(signal.SIGHUP), signals)
            self.assertIs(signal.getsignal(signal.SIGINT), signals)
            waiter = threading.Thread(target=wait_elsewhere)
            waiter.start()
            try:
                self.assertTrue(inside.wait(timeout=10))
                signal.raise_signal(signal.SIGHUP)  # the main thread does not wait, so it stays pending
            finally:
                release.set()
                waiter.join()
            self.assertEqual(signals.unraised(), [signal.SIGHUP])
        self.assertEqual(signal.getsignal(signal.SIGTERM), signal.SIG_IGN)
        self.assertIs(signal.getsignal(signal.SIGHUP), self.guards[signal.SIGHUP])

    def test_the_first_stop_signal_interrupts_only_a_wait_or_a_checkpoint_and_every_later_one_is_held_back(
        self,
    ) -> None:
        """StopSignals on its own, with real signals sent to this process. In a wait the first stop signal raises at
        once; elsewhere it is pending until the next checkpoint or wait. Once one was raised, every later one is held
        back, in a wait too, and no checkpoint raises it; unraised() gives them in the order they came."""
        self.guard_signals()
        with self.no_escape():
            waiting = StopSignals()
            with signals_handled(waiting):
                with self.assertRaises(SignalInterrupt) as caught, waiting.waiting():
                    signal.raise_signal(signal.SIGHUP)
                    self.fail("the wait went on after the signal")
                self.assertEqual((caught.exception.signum, str(caught.exception)), (signal.SIGHUP, "SIGHUP"))
                with waiting.waiting():  # once one was raised, a later one is held back, also in a wait
                    signal.raise_signal(signal.SIGTERM)
                    signal.raise_signal(signal.SIGINT)
                waiting.checkpoint()  # and no checkpoint raises it
            self.assertEqual(waiting.unraised(), [signal.SIGTERM, signal.SIGINT])

            pending = StopSignals()
            with signals_handled(pending):
                signal.raise_signal(signal.SIGTERM)  # outside a wait: pending, not raised
                signal.raise_signal(signal.SIGHUP)  # a second one before any checkpoint: held back
                self.assertEqual((pending.pending, pending.held), (signal.SIGTERM, [signal.SIGHUP]))
                with self.assertRaises(SignalInterrupt) as caught:
                    pending.checkpoint()
                self.assertEqual(caught.exception.signum, signal.SIGTERM)
                pending.checkpoint()  # nothing is left to raise
            self.assertEqual(pending.unraised(), [signal.SIGHUP])

            entering = StopSignals()
            entered = False
            with signals_handled(entering):
                signal.raise_signal(signal.SIGINT)
                with self.assertRaises(SignalInterrupt) as caught, entering.waiting():  # raised as the wait begins
                    entered = True
                self.assertEqual((caught.exception.signum, entered), (signal.SIGINT, False))
                with entering.waiting():  # the stop is under way: a later wait goes on, and a signal in it is held
                    entered = True
                    signal.raise_signal(signal.SIGHUP)
            self.assertTrue(entered)
            self.assertEqual(entering.unraised(), [signal.SIGHUP])

            class LateSignals(StopSignals):
                """StopSignals to which a signal comes right after the check for a pending one, as a wait begins."""

                def checkpoint(self) -> None:
                    super().checkpoint()
                    signal.raise_signal(signal.SIGTERM)

            late = LateSignals()
            entered = False
            with signals_handled(late):
                with self.assertRaises(SignalInterrupt) as caught, late.waiting():  # the wait was armed before it
                    entered = True
                self.assertEqual((caught.exception.signum, entered), (signal.SIGTERM, False))

            class EarlySignals(StopSignals):
                """StopSignals to which a second signal comes once a wait is armed, before the pending first one is
                raised."""

                def checkpoint(self) -> None:
                    if self.pending is not None and not self.held:
                        signal.raise_signal(signal.SIGINT)
                    super().checkpoint()

            early = EarlySignals()
            with signals_handled(early):
                signal.raise_signal(signal.SIGHUP)  # pending
                with self.assertRaises(SignalInterrupt) as caught, early.waiting():
                    entered = True
                self.assertEqual((caught.exception.signum, entered), (signal.SIGHUP, False))  # the first one stops it
            self.assertEqual(early.unraised(), [signal.SIGINT])

    def test_take_pending_takes_the_pending_stop_signal_once_in_the_main_thread_only(self) -> None:
        """StopSignals.take_pending on its own, with real signals sent to this process: it takes the pending stop
        signal as the run's stop and returns it, so that no checkpoint raises it and every later signal is held back.
        It takes nothing when none is pending, outside the main thread, or once a signal was raised or taken."""
        if not hasattr(signal, "SIGHUP"):
            self.skipTest("this platform has no SIGHUP")
        self.guard_signals()
        with self.no_escape():
            signals = StopSignals()
            self.assertIsNone(signals.take_pending())  # none is pending
            with signals_handled(signals):
                signal.raise_signal(signal.SIGHUP)  # outside a wait: pending
                seen: list[int | None] = []
                thread = threading.Thread(target=lambda: seen.append(signals.take_pending()))
                thread.start()
                thread.join()
                self.assertEqual((seen, signals.pending), ([None], signal.SIGHUP))  # not taken outside the main thread
                self.assertEqual(signals.take_pending(), signal.SIGHUP)
                self.assertEqual((signals.stopping, signals.pending), (True, None))
                self.assertIsNone(signals.take_pending())  # taken once
                signals.checkpoint()  # nothing is left to raise
                with signals.waiting():  # and a later signal is held back, also in a wait
                    signal.raise_signal(signal.SIGTERM)
            self.assertEqual(signals.unraised(), [signal.SIGTERM])
            raised = StopSignals()
            with signals_handled(raised):
                with self.assertRaises(SignalInterrupt), raised.waiting():
                    signal.raise_signal(signal.SIGINT)
                signal.raise_signal(signal.SIGHUP)  # after one was raised: held back, and never taken
                self.assertIsNone(raised.take_pending())
            self.assertEqual(raised.unraised(), [signal.SIGHUP])

    def test_a_second_signal_while_a_case_phase_hands_back_its_records_is_held_back(self) -> None:
        """A SIGHUP stops claude-haiku-5-5's case phase in a request, and a second SIGHUP comes while that phase builds
        the records it hands back (the first clock reading after the first signal), as the copy that uv run forwards
        can. The second one is held back: every started result is written, and the run exits 129."""
        noted = self.guard_signals()
        self.preregister()
        clock = SignallingClock(signal.SIGHUP)
        self.client_for[CLAUDE[0]] = lambda: SignallingClient(self.clock, 9, signal.SIGHUP, then=clock)
        code, out, err = self.cli_without_escape(
            "run",
            "--candidate",
            GEMINI[0],
            "--candidate",
            CLAUDE[0],
            environ=BOTH_KEYS,
            runtime=clock.runtime(self.clock),
        )
        self.assertEqual(clock.sent, 1)
        self.assertEqual(code, 129, out + err)
        haiku = self.result(CLAUDE[0])
        self.assertEqual(
            (haiku["status"], haiku["error"], haiku["summary"]["cases_run"]),
            ("interrupted", "the case phase was interrupted by SIGHUP", 9),
        )
        self.assertGreater(haiku["summary"]["cost_usd"], 0.0)
        first = self.result(GEMINI[0])
        reason = f"the run was interrupted by SIGHUP while starting {CLAUDE[0]}, {CUT_SHORT}"
        self.assertEqual((first["status"], first["error"]), ("interrupted", reason))
        self.assertEqual(noted, [])
        self.assert_handlers_restored()

    def test_a_second_signal_as_the_final_writes_begin_is_held_back(self) -> None:
        """A SIGTERM that comes as the run begins its final writes (at the first line of stop_run) is held back, after
        a SIGHUP or a billing stop stopped the run: every started result is written. After the SIGHUP the run exits
        129, as the signal that stopped it decides; after the billing stop the held-back SIGTERM decides: 143."""
        noted = self.guard_signals()
        original = cli_module.stop_run

        def stop_run(*arguments: Any) -> list[BaseException]:
            signal.raise_signal(signal.SIGTERM)
            result: list[BaseException] = original(*arguments)
            return result

        stops: tuple[tuple[str, Callable[[], ModelClient], int, str], ...] = (
            ("signal", lambda: SignallingClient(self.clock, 9, signal.SIGHUP), 129, "interrupted"),
            ("billing", lambda: InterruptingClient(self.clock, 9, billing_stop()), 143, "stopped_by_billing"),
        )
        for name, client, expected, status in stops:
            with self.subTest(stop=name):
                out_dir = self.root / name
                self.preregister(out_dir=out_dir)
                self.client_for[CLAUDE[0]] = client
                with mock.patch.object(cli_module, "stop_run", side_effect=stop_run):
                    code, out, err = self.cli_without_escape(
                        "run", "--candidate", GEMINI[0], "--candidate", CLAUDE[0], environ=BOTH_KEYS, out_dir=out_dir
                    )
                self.assertEqual(code, expected, out + err)
                for candidate_id in (GEMINI[0], CLAUDE[0]):
                    self.assertEqual(self.result(candidate_id, out_dir)["status"], status)
                self.assertEqual(noted, [])
                self.assert_handlers_restored()

    def test_a_first_signal_while_a_case_phase_hands_back_its_records_stops_the_run_at_the_next_phase(self) -> None:
        """A SIGHUP comes outside any wait: while gemini-3-5-flash-lite's case phase, whose 50 cases all ran, builds the
        records it hands back (the first clock reading after its last request). It stays pending until the next phase
        would start, so that case phase is registered and its result written, with the signal named, and nothing of
        the next candidate starts: it is not prepared, built or marked."""
        noted = self.guard_signals()
        self.preregister()
        clock = SignallingClock(signal.SIGHUP)
        self.client_for[GEMINI[0]] = lambda: ArmingClient(self.clock, 49, clock)
        code, out, err = self.cli_without_escape(
            "run",
            "--candidate",
            GEMINI[0],
            "--candidate",
            CLAUDE[0],
            environ=BOTH_KEYS,
            runtime=clock.runtime(self.clock),
        )
        self.assertEqual(clock.sent, 1)
        self.assertEqual(code, 129, out + err)
        first = self.result(GEMINI[0])
        reason = f"the run was interrupted by SIGHUP while starting {CLAUDE[0]}, {CUT_SHORT}"
        self.assertEqual(
            (first["status"], first["error"], first["phases"]["sustained_rate"]), ("interrupted", reason, None)
        )
        self.assertEqual((first["phases"]["cases"]["status"], first["summary"]["cases_measured"]), ("complete", 50))
        self.assertIn(f"[{GEMINI[0]}] case phase complete: 50 cases recorded", out)
        self.assertEqual([candidate_id for candidate_id, _ in self.built], [GEMINI[0]])
        self.assertNotIn(f"[{CLAUDE[0]}]", out)  # not even prepared
        self.assertFalse(marker_path(self.out_dir, CLAUDE[0]).exists())
        self.assertEqual(noted, [])
        self.assert_handlers_restored()

    def test_a_signal_pending_as_the_measurements_begin_stops_the_run_before_any_of_them(self) -> None:
        """A SIGTERM comes while the last case phase builds the records it hands back, outside any wait. It stays
        pending until the first measurement would start, so no measurement starts: every result is written as cut
        short before its measurement, with the signal named, and no probe request is sent."""
        noted = self.guard_signals()
        self.preregister()
        clock = SignallingClock(signal.SIGTERM)
        self.client_for[CLAUDE[0]] = lambda: ArmingClient(self.clock, 49, clock)
        code, out, err = self.cli_without_escape(
            "run",
            "--candidate",
            GEMINI[0],
            "--candidate",
            CLAUDE[0],
            environ=BOTH_KEYS,
            runtime=clock.runtime(self.clock),
        )
        self.assertEqual((clock.sent, code), (1, 143), out + err)
        reason = f"the run was interrupted by SIGTERM while measuring the sustained rate of {GEMINI[0]}, {CUT_SHORT}"
        for candidate_id in (GEMINI[0], CLAUDE[0]):
            document = self.result(candidate_id)
            self.assertEqual(
                (document["status"], document["error"], document["phases"]["sustained_rate"]),
                ("interrupted", reason, None),
            )
            self.assertEqual(document["summary"]["cases_measured"], 50)
            client = self.clients[candidate_id]
            assert isinstance(client, CannedClient)
            self.assertTrue(all(request.max_output_tokens is None for request in client.received))
        self.assertNotIn("] sustained rate: ", out)
        self.assertEqual(noted, [])
        self.assert_handlers_restored()

    def test_a_signal_while_a_case_line_is_printed_stops_the_phase_before_its_next_request_is_reserved(self) -> None:
        """A SIGTERM comes while the line of the first case is printed, outside any wait. The case phase stops at the
        checkpoint of its next attempt, before that attempt reserves or sends anything: the first case is recorded,
        and the result's cost is that case's own cost, with no bound of a request that was never sent."""
        noted = self.guard_signals()
        self.preregister()
        stream = SignallingStream(f"[{GEMINI[0]}] R01 pass", signal.SIGTERM)
        code, _, err = self.cli_without_escape("run", "--candidate", GEMINI[0], environ=BOTH_KEYS, stdout=stream)
        self.assertTrue(stream.signalled)
        self.assertEqual(code, 143, stream.getvalue() + err)
        document = self.result(GEMINI[0])
        summary = document["summary"]
        self.assertEqual(
            (document["status"], document["error"]), ("interrupted", "the case phase was interrupted by SIGTERM")
        )
        self.assertEqual((summary["cases_run"], summary["requests"]), (1, 1))
        self.assertGreater(summary["cost_usd"], 0.0)
        self.assertEqual(summary["cost_usd"], summary["cases_cost_usd"])
        client = self.clients[GEMINI[0]]
        assert isinstance(client, CannedClient)
        self.assertEqual(client.requests, 1)
        self.assertEqual(noted, [])
        self.assert_handlers_restored()

    def test_a_signal_while_the_run_waits_between_phases_stops_it_before_the_next_phase(self) -> None:
        """A stop signal interrupts at once the waits between phases: the pause before a phase on the same key, a
        Claude model's identity lookup and the building of a client. The candidate that would have come next gets no
        marker and no result, and the started one is written with the signal named."""
        noted = self.guard_signals()
        sent: list[float] = []

        def signalling_sleep(seconds: float) -> None:
            self.clock.sleep(seconds)
            if seconds == 60.0 and not sent:  # the pause before a phase on the same key
                sent.append(seconds)
                signal.raise_signal(signal.SIGHUP)

        def signalling_build() -> ModelClient:
            signal.raise_signal(signal.SIGHUP)
            return CannedClient(self.clock)

        runtime = Runtime(monotonic=self.clock.monotonic, sleep=signalling_sleep, now=lambda: FIXED_NOW)
        for wait, later in (("pause", GEMINI[1]), ("lookup", CLAUDE[0]), ("client", CLAUDE[0])):
            with self.subTest(wait=wait):
                out_dir = self.root / wait
                self.preregister(out_dir=out_dir)
                self.built.clear()
                self.client_for.clear()
                if wait == "lookup":
                    self.client_for[CLAUDE[0]] = lambda: SignallingIdentityClient(self.clock, signal.SIGHUP)
                elif wait == "client":
                    self.client_for[CLAUDE[0]] = signalling_build
                code, out, err = self.cli_without_escape(
                    "run",
                    "--candidate",
                    GEMINI[0],
                    "--candidate",
                    later,
                    environ=BOTH_KEYS,
                    out_dir=out_dir,
                    runtime=runtime,
                )
                self.assertEqual(code, 129, out + err)
                self.assertEqual([candidate_id for candidate_id, _ in self.built], [GEMINI[0], later])
                self.assertFalse(marker_path(out_dir, later).exists())
                self.assertFalse((out_dir / f"{later}.json").exists())
                first = self.result(GEMINI[0], out_dir)
                reason = f"the run was interrupted by SIGHUP while starting {later}, {CUT_SHORT}"
                self.assertEqual((first["status"], first["error"]), ("interrupted", reason))
                self.assertEqual(noted, [])
                self.assert_handlers_restored()
        self.assertEqual(sent, [60.0])

    def test_a_signal_that_comes_as_the_last_phase_ends_stops_nothing_and_sets_the_exit_status(self) -> None:
        """A SIGTERM that comes after the last phase, while its result is written, stops nothing: the result reads
        complete, and the run exits 143, so that the signal is not lost."""
        noted = self.guard_signals()
        self.preregister()
        target = self.out_dir / f"{GEMINI[0]}.json"

        def write_then_signal(path: Path, document: dict[str, Any]) -> str:
            digest = write_json(path, document)
            if path == target:
                signal.raise_signal(signal.SIGTERM)
            return digest

        with mock.patch.object(cli_module, "write_json", side_effect=write_then_signal):
            code, out, err = self.cli_without_escape("run", "--candidate", GEMINI[0], environ=BOTH_KEYS)
        self.assertEqual(code, 143, out + err)
        self.assertEqual(self.result(GEMINI[0])["status"], "complete")
        self.assertIn(f"[{GEMINI[0]}] result written: ", out)
        self.assertNotIn("result already written", out)
        self.assertEqual(noted, [])
        self.assert_handlers_restored()

    def test_a_candidates_marker_is_created_right_before_its_first_paid_request(self) -> None:
        self.preregister()
        digest = hashlib.sha256((self.out_dir / PREREGISTRATION_NAME).read_bytes()).hexdigest()
        marker = marker_path(self.out_dir, CLAUDE[0])
        client = MarkerWatchingClient(self.clock, marker)
        self.client_for[CLAUDE[0]] = lambda: client
        code, out, err = self.cli("run", "--candidate", CLAUDE[0], environ=BOTH_KEYS)
        self.assertEqual(code, 0, out + err)
        self.assertEqual((client.at_lookup, client.at_first_request), (False, True))  # after the free lookup
        text = client.text
        assert text is not None
        self.assertTrue(text.isascii())
        self.assertIn(f"a run took {CLAUDE[0]} into this directory, and its paid requests may have been sent", text)
        self.assertIn("started_at: 2026-11-20T12:00:00Z", text)
        self.assertIn(f"preregistration_sha256: {digest}", text)
        for value in (SENTINEL_ANTHROPIC, SENTINEL_GEMINI, str(self.root), str(self.root.resolve()), str(Path.home())):
            self.assertNotIn(value, text)
        self.assertEqual(marker.read_text(encoding="ascii"), text)  # the run never removes it
        self.assertEqual(self.result(CLAUDE[0])["status"], "complete")

    def test_a_marker_without_a_result_refuses_its_candidate_before_its_client_or_key_and_the_others_run(self) -> None:
        self.preregister()
        marker = marker_path(self.out_dir, CLAUDE[1])
        marker.write_text("left by a run that was killed\n", encoding="ascii")
        with mock.patch.object(cli_module, "load_keys", wraps=load_keys) as keys:
            code, out, err = self.cli("run", "--candidate", GEMINI[0], "--candidate", CLAUDE[1], environ=BOTH_KEYS)
        self.assertEqual(code, 1, out + err)
        self.assertEqual(keys.call_args.args[0], ["GEMINI_API_KEY"])  # the refused candidate's key is not read
        self.assertEqual([candidate_id for candidate_id, _ in self.built], [GEMINI[0]])  # its client is never built
        self.assertIn(
            f"[{CLAUDE[1]}] refused: it has a marker (.{CLAUDE[1]}.started) but no result, so an earlier run of it may "
            "have spent money that no result file records; to run it, preregister again into a new directory with all "
            "the spend so far given as --prior-spend-usd",
            out,
        )
        self.assertFalse((self.out_dir / f"{CLAUDE[1]}.json").exists())
        self.assertEqual(marker.read_text(encoding="ascii"), "left by a run that was killed\n")
        self.assertEqual(self.result(GEMINI[0])["status"], "complete")
        missing = self.root / "never-opened.env"  # no key is needed, so not even the env file is read
        with mock.patch.object(cli_module, "load_keys", wraps=load_keys) as keys:
            code, out, err = self.cli("run", "--candidate", CLAUDE[1], "--env-file", str(missing), environ=BOTH_KEYS)
        self.assertEqual(code, 1, out + err)
        keys.assert_not_called()
        self.assertEqual([candidate_id for candidate_id, _ in self.built], [GEMINI[0]])
        self.assertFalse((self.out_dir / f"{CLAUDE[1]}.json").exists())

    def failing_marker(
        self, candidate_id: str, target: str, failure: OSError
    ) -> contextlib.AbstractContextManager[Any]:
        """Patch the command line's create_marker so that, for the candidate's marker only, the real create_marker runs
        while os.<target> (open or write) fails with failure; every other marker is created as usual."""
        failing = marker_path(self.out_dir, candidate_id)
        real_target = getattr(os, target)

        def fail_for_the_marker(*arguments: Any, **options: Any) -> Any:
            if target == "write" or Path(arguments[0]) == failing:
                raise failure
            return real_target(*arguments, **options)

        def create(path: Path, text: str) -> None:
            if path != failing:
                create_marker(path, text)
                return
            with mock.patch.object(os, target, side_effect=fail_for_the_marker):
                create_marker(path, text)

        return mock.patch.object(cli_module, "create_marker", side_effect=create)

    def test_a_marker_that_is_created_but_not_written_whole_sends_nothing_costs_nothing_and_stays(self) -> None:
        self.preregister()
        failing = marker_path(self.out_dir, GEMINI[0])
        with self.failing_marker(GEMINI[0], "write", OSError(errno.ENOSPC, "No space left on device")):
            code, out, err = self.cli("run", "--candidate", GEMINI[0], "--candidate", GEMINI[1], environ=BOTH_KEYS)
        self.assertEqual(code, 1, out + err)
        client = self.clients[GEMINI[0]]
        assert isinstance(client, CannedClient)
        self.assertEqual(client.requests, 0)  # its client was built, and nothing was sent with it
        document = self.result(GEMINI[0])
        summary, spend = document["summary"], document["spend"]
        reason = (
            "its marker was created but could not be written whole, so no paid request was sent: OSError: "
            f"[Errno {errno.ENOSPC}] No space left on device"
        )
        self.assertEqual((document["status"], document["error"]), ("error", reason))
        self.assertEqual((summary["cases_run"], summary["cost_usd"], summary["a3_gate"]), (0, 0.0, "incomplete"))
        self.assertEqual((spend["reserved_worst_case_usd"], spend["meter_limit_usd"]), (0, None))
        self.assertIn(f"[{GEMINI[0]}] error: {reason}", out)
        self.assertTrue(failing.exists())  # the file that this run created still holds the candidate
        second = self.result(GEMINI[1])
        self.assertEqual((second["status"], second["spend"]["remaining_approved_usd_at_start"]), ("complete", 3.0))
        self.assertTrue(marker_path(self.out_dir, GEMINI[1]).exists())
        code, out, _ = self.cli("run", "--candidate", GEMINI[0], environ=BOTH_KEYS)  # a later run: an existing result
        self.assertEqual(code, 1)
        self.assertIn(f"[{GEMINI[0]}] skipped: ", out)
        self.assertEqual(len(self.built), 2)

    def test_a_marker_that_cannot_be_created_sends_nothing_writes_no_result_and_the_run_goes_on(self) -> None:
        self.preregister()
        failing = marker_path(self.out_dir, GEMINI[0])
        no_space = OSError(errno.ENOSPC, "No space left on device", str(failing))
        with self.failing_marker(GEMINI[0], "open", no_space):
            code, out, err = self.cli("run", "--candidate", GEMINI[0], "--candidate", GEMINI[1], environ=BOTH_KEYS)
        self.assertEqual(code, 1, out + err)
        client = self.clients[GEMINI[0]]
        assert isinstance(client, CannedClient)
        self.assertEqual(client.requests, 0)  # its client was built, and nothing was sent with it
        self.assertIn(
            f"[{GEMINI[0]}] refused: its marker could not be created (OSError: [Errno {errno.ENOSPC}] No space left on "
            f"device: '.{GEMINI[0]}.started'), and only the run that holds a candidate's marker writes its result; no "
            "paid request is sent and no result is written for it here",
            out,
        )
        self.assertFalse(failing.exists())
        self.assertFalse((self.out_dir / f"{GEMINI[0]}.json").exists())  # nothing recorded, nothing spent
        second = self.result(GEMINI[1])
        self.assertEqual((second["status"], second["spend"]["remaining_approved_usd_at_start"]), ("complete", 3.0))
        code, out, err = self.cli("run", "--candidate", GEMINI[0], environ=BOTH_KEYS)  # it can still run here later
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.result(GEMINI[0])["status"], "complete")

    def test_a_marker_that_another_run_created_meanwhile_refuses_the_candidate_and_writes_no_result(self) -> None:
        self.preregister()
        marker = marker_path(self.out_dir, CLAUDE[0])

        def claimed_elsewhere() -> ModelClient:
            marker.write_text("another run\n", encoding="ascii")  # another run starts it after this one checked
            return CannedClient(self.clock)

        self.client_for[CLAUDE[0]] = claimed_elsewhere
        code, out, err = self.cli("run", "--candidate", CLAUDE[0], "--candidate", CLAUDE[1], environ=BOTH_KEYS)
        self.assertEqual(code, 1, out + err)
        client = self.clients[CLAUDE[0]]
        assert isinstance(client, CannedClient)
        self.assertEqual(client.requests, 0)
        self.assertIn(
            f"[{CLAUDE[0]}] refused: its marker (.{CLAUDE[0]}.started) appeared after this run checked for it, so "
            "another run has taken it into this directory and writes its result; no paid request is sent and no result "
            "is written for it here",
            out,
        )
        self.assertFalse((self.out_dir / f"{CLAUDE[0]}.json").exists())
        self.assertEqual(marker.read_text(encoding="ascii"), "another run\n")
        sonnet = self.result(CLAUDE[1])
        self.assertEqual((sonnet["status"], sonnet["spend"]["remaining_approved_usd_at_start"]), ("complete", 25.0))

    def test_what_is_left_counts_a_marked_candidate_without_a_result_at_its_preregistered_worst_case(self) -> None:
        rows = self.rows(self.preregister())
        sonnet = rows[CLAUDE[1]]["projected_cost_usd"]
        code, out, err = self.cli("run", "--candidate", CLAUDE[0], environ=BOTH_KEYS)  # a marker and a result
        self.assertEqual(code, 0, out + err)
        haiku = self.result(CLAUDE[0])["summary"]["cost_usd"]
        marker_path(self.out_dir, CLAUDE[1]).write_text("left by a run that was killed\n", encoding="ascii")
        code, out, err = self.cli("run", "--candidate", CLAUDE[2], environ=BOTH_KEYS)
        self.assertEqual(code, 0, out + err)  # the worst cases of all admitted candidates fit together
        self.assertIn(
            f"{CLAUDE[1]} has a marker (.{CLAUDE[1]}.started) but no result: its spend is unknown, so what is left "
            f"below counts its preregistered worst case of USD {sonnet:.4f} against route 4 (claude_api) and the cap",
            out,
        )
        self.assertNotIn(f"{CLAUDE[0]} has a marker", out)  # counted by what its result records
        self.assertIn(f"remaining approved spend of route 4 (claude_api) USD {25.0 - haiku - sonnet:.4f}", out)
        self.assertIn("remaining approved spend of route 3 (gemini_api) USD 3.0000", out)
        self.assertIn(f"remaining cap USD {45.0 - haiku - sonnet:.4f}", out)
        opus = self.result(CLAUDE[2])
        self.assertEqual(opus["status"], "complete")
        self.assertAlmostEqual(opus["spend"]["remaining_approved_usd_at_start"], 25.0 - haiku - sonnet, delta=1e-6)

    def test_after_a_lost_result_write_a_later_run_refuses_that_candidate_and_counts_its_worst_case(self) -> None:
        """A first run whose claude-sonnet-5-5 result cannot be written, then a run of that candidate alone into the
        same directory: it is refused, not run a second time, and what is left counts its worst case."""
        rows = self.rows(self.preregister())
        with self.no_space_for(self.out_dir / f"{CLAUDE[1]}.json"):
            code, out, err = self.cli("run", "--candidate", CLAUDE[0], "--candidate", CLAUDE[1], environ=BOTH_KEYS)
        self.assertEqual(code, 1, out + err)
        self.assertIn(f"error: [{CLAUDE[1]}] its result could not be written", err)
        haiku = self.result(CLAUDE[0])["summary"]["cost_usd"]
        code, out, err = self.cli("run", "--candidate", CLAUDE[1], environ=BOTH_KEYS)
        self.assertEqual(code, 1, out + err)
        self.assertEqual([candidate_id for candidate_id, _ in self.built], [CLAUDE[0], CLAUDE[1]])  # not built again
        self.assertIn(f"[{CLAUDE[1]}] refused: it has a marker (.{CLAUDE[1]}.started) but no result", out)
        self.assertFalse((self.out_dir / f"{CLAUDE[1]}.json").exists())
        left = 25.0 - haiku - rows[CLAUDE[1]]["projected_cost_usd"]
        self.assertIn(f"remaining approved spend of route 4 (claude_api) USD {left:.4f}", out)

    def test_two_runs_at_once_never_both_record_one_candidate_and_never_lose_spend(self) -> None:
        """The interleaving of the review's demonstration: run A starts in the same directory while run B builds the
        client of gemini-3-5-flash-lite, after B checked it and before B took it, and A's client for it cannot be built.
        A takes the marker and records the error with no cost; B then finds the marker taken, sends nothing and
        writes no result, so no spend goes unrecorded and nothing takes A's record for B's."""
        self.preregister()
        runs: list[tuple[int, str, str]] = []

        def failing(candidate: Candidate, key: Secret, timeout: float, redact: Redactor) -> ModelClient:
            raise RuntimeError("this run cannot build the client")

        def run_b(candidate: Candidate, key: Secret, timeout: float, redact: Redactor) -> ModelClient:
            client = self.factory(candidate, key, timeout, redact)
            if candidate.id == GEMINI[0]:  # run A, from start to end, while run B builds this client
                runs.append(self.cli("run", "--candidate", GEMINI[0], environ=BOTH_KEYS, factory=failing))
            return client

        code, out, err = self.cli("run", "--candidate", GEMINI[0], environ=BOTH_KEYS, factory=run_b)
        ((code_a, out_a, err_a),) = runs
        self.assertEqual(code_a, 1, out_a + err_a)
        self.assertEqual(code, 1, out + err)
        client = self.clients[GEMINI[0]]
        assert isinstance(client, CannedClient)
        self.assertEqual(client.requests, 0)  # run B sent nothing
        self.assertIn(
            f"[{GEMINI[0]}] refused: its marker (.{GEMINI[0]}.started) appeared after this run checked for it, so "
            "another run has taken it into this directory and writes its result; no paid request is sent and no result "
            "is written for it here",
            out,
        )
        self.assertNotIn("result already written", out + out_a)
        document = self.result(GEMINI[0])  # run A's record
        self.assertEqual((document["status"], document["summary"]["cost_usd"]), ("error", 0.0))
        self.assertEqual(
            document["error"], "its client could not be built: RuntimeError: this run cannot build the client"
        )
        self.assertTrue(marker_path(self.out_dir, GEMINI[0]).exists())  # run A holds it
        digest = hashlib.sha256((self.out_dir / PREREGISTRATION_NAME).read_bytes()).hexdigest()
        self.assertEqual(recorded_spend(self.out_dir, digest), {"gemini_api": 0.0})  # true: nothing was sent

    def test_a_client_that_cannot_be_built_takes_the_marker_before_its_result_is_written(self) -> None:
        self.preregister()
        self.fail_when_building(1, RuntimeError(f"no client for {SENTINEL_ANTHROPIC}"))
        code, out, err = self.cli("run", "--candidate", CLAUDE[0], environ=BOTH_KEYS)
        self.assertEqual(code, 1, out + err)
        self.assertEqual(self.result(CLAUDE[0])["status"], "error")
        marker = marker_path(self.out_dir, CLAUDE[0])
        self.assertIn(f"a run took {CLAUDE[0]} into this directory", marker.read_text(encoding="ascii"))
        code, out, _ = self.cli("run", "--candidate", CLAUDE[0], environ=BOTH_KEYS)  # a later run: an existing result
        self.assertEqual(code, 1)
        self.assertIn(f"[{CLAUDE[0]}] skipped: ", out)
        self.assertEqual(len(self.built), 1)

    def test_a_client_that_cannot_be_built_records_nothing_while_another_run_holds_the_marker(self) -> None:
        self.preregister()
        marker = marker_path(self.out_dir, CLAUDE[0])

        def taken_then_failing() -> ModelClient:
            marker.write_text("another run\n", encoding="ascii")  # another run takes it after this one checked
            raise RuntimeError(f"no client for {SENTINEL_ANTHROPIC}")

        self.client_for[CLAUDE[0]] = taken_then_failing
        code, out, err = self.cli("run", "--candidate", CLAUDE[0], "--candidate", CLAUDE[1], environ=BOTH_KEYS)
        self.assertEqual(code, 1, out + err)
        self.assertIn(
            f"[{CLAUDE[0]}] refused: its client could not be built (RuntimeError: no client for {REDACTED}), and its "
            f"marker (.{CLAUDE[0]}.started) appeared after this run checked for it, so another run has taken it into "
            "this directory and writes its result; no result is written for it here",
            out,
        )
        self.assertFalse((self.out_dir / f"{CLAUDE[0]}.json").exists())
        self.assertEqual(marker.read_text(encoding="ascii"), "another run\n")
        self.assertEqual(self.result(CLAUDE[1])["status"], "complete")  # the run goes on
        self.assertNotIn(SENTINEL_ANTHROPIC, out + err)

    def test_a_client_that_cannot_be_built_records_nothing_when_its_marker_cannot_be_created(self) -> None:
        self.preregister()
        self.fail_when_building(1, RuntimeError("no client"))
        failing = marker_path(self.out_dir, CLAUDE[0])
        with self.failing_marker(CLAUDE[0], "open", OSError(errno.EACCES, "Permission denied", str(failing))):
            code, out, err = self.cli("run", "--candidate", CLAUDE[0], "--candidate", CLAUDE[1], environ=BOTH_KEYS)
        self.assertEqual(code, 1, out + err)
        self.assertIn(
            f"[{CLAUDE[0]}] refused: its client could not be built (RuntimeError: no client), and its marker could not "
            f"be created (PermissionError: [Errno {errno.EACCES}] Permission denied: '.{CLAUDE[0]}.started'), and only "
            "the run that holds a candidate's marker writes its result; no result is written for it here",
            out,
        )
        self.assertFalse((self.out_dir / f"{CLAUDE[0]}.json").exists())
        self.assertFalse(failing.exists())
        self.assertEqual(self.result(CLAUDE[1])["status"], "complete")

    def test_a_client_that_cannot_be_built_is_recorded_when_its_marker_is_created_but_not_written_whole(self) -> None:
        """Its client cannot be built, and its marker's file is created but cannot be written whole. That file still
        holds the candidate for this run, so this run records the error with no cost, the file stays, and a later run
        skips the candidate as an existing result."""
        self.preregister()
        self.fail_when_building(1, RuntimeError(f"no client for {SENTINEL_ANTHROPIC}"))
        marker = marker_path(self.out_dir, CLAUDE[0])
        with self.failing_marker(CLAUDE[0], "write", OSError(errno.ENOSPC, "No space left on device")):
            code, out, err = self.cli("run", "--candidate", CLAUDE[0], "--candidate", CLAUDE[1], environ=BOTH_KEYS)
        self.assertEqual(code, 1, out + err)
        document = self.result(CLAUDE[0])
        summary = document["summary"]
        reason = f"its client could not be built: RuntimeError: no client for {REDACTED}"
        self.assertEqual((document["status"], document["error"]), ("error", reason))
        self.assertEqual((summary["cases_run"], summary["cost_usd"]), (0, 0.0))
        self.assertEqual(document["spend"]["reserved_worst_case_usd"], 0)
        self.assertEqual(marker.read_bytes(), b"")  # created, never written, and kept
        self.assertNotIn("refused", out)
        self.assertEqual(self.result(CLAUDE[1])["status"], "complete")
        code, out, _ = self.cli("run", "--candidate", CLAUDE[0], environ=BOTH_KEYS)  # a later run: an existing result
        self.assertEqual(code, 1)
        self.assertIn(f"[{CLAUDE[0]}] skipped: ", out)
        self.assertEqual([candidate_id for candidate_id, _ in self.built], [CLAUDE[0], CLAUDE[1]])

    def test_a_client_that_cannot_be_built_gets_its_result_even_when_a_stop_cuts_its_write_short(self) -> None:
        """Once the run holds the marker of a candidate whose client cannot be built, it registers that candidate
        before writing its result. An interrupt that cuts that write short stops the run, and the final writes write
        the result, so the marker never stays without a result and a later run skips the candidate as an existing
        result."""
        self.preregister()
        self.fail_when_building(1, RuntimeError("no client"))
        failing = self.out_dir / f"{CLAUDE[0]}.json"
        with self.raising_on_write(failing, KeyboardInterrupt(), times=1):
            code, out, err = self.cli_without_escape(
                "run", "--candidate", CLAUDE[0], "--candidate", CLAUDE[1], environ=BOTH_KEYS
            )
        self.assertEqual(code, 130, out + err)
        self.assertEqual(self.failing_writes, 2)  # cut short once, then written by the final writes
        document = self.result(CLAUDE[0])
        self.assertEqual(
            (document["status"], document["error"]), ("error", "its client could not be built: RuntimeError: no client")
        )
        self.assertEqual((document["summary"]["cases_run"], document["summary"]["cost_usd"]), (0, 0.0))
        self.assertEqual([candidate_id for candidate_id, _ in self.built], [CLAUDE[0]])  # the run stopped there
        self.assertFalse((self.out_dir / f"{CLAUDE[1]}.json").exists())
        code, out, _ = self.cli("run", "--candidate", CLAUDE[0], environ=BOTH_KEYS)  # a later run: an existing result
        self.assertEqual(code, 1)
        self.assertIn(f"[{CLAUDE[0]}] skipped: ", out)
        self.assertNotIn("has a marker", out)

    def test_a_client_that_cannot_be_built_whose_result_cannot_be_written_is_reported_with_no_cost(self) -> None:
        """A result write that fails is the one stop with Python cleanup that leaves a marker without a result: for a
        candidate whose client cannot be built, as for every other entry, the write is tried once more after the stop,
        and the error stream reports it with the cost the candidate committed, none."""
        self.preregister()
        self.fail_when_building(1, RuntimeError("no client"))
        failing = self.out_dir / f"{CLAUDE[0]}.json"
        with self.no_space_for(failing):
            code, out, err = self.cli("run", "--candidate", CLAUDE[0], "--candidate", CLAUDE[1], environ=BOTH_KEYS)
        self.assertEqual(code, 1, out + err)
        self.assertEqual(self.failing_writes, 2)  # tried once more after the stop
        cause = f"OSError: [Errno {errno.ENOSPC}] No space left on device"
        self.assertIn(f"error: the run stopped while writing the result of {CLAUDE[0]}: {cause}", err)
        self.assertIn(
            f"error: [{CLAUDE[0]}] its result could not be written ({cause}); the list-price cost it committed, USD "
            "0.000000, is in no result file: count it in --prior-spend-usd claude_api=USD when you preregister again",
            err,
        )
        self.assertFalse(failing.exists())
        self.assertTrue(marker_path(self.out_dir, CLAUDE[0]).exists())
        self.assertFalse((self.out_dir / f"{CLAUDE[1]}.json").exists())  # the run stopped: no later candidate

    def test_a_billing_stop_in_the_lookup_is_recorded_when_its_marker_is_created_but_not_written_whole(self) -> None:
        """A billing stop answers the Models API lookup of claude-haiku-5-5, whose marker's file is then created but
        cannot be written whole. That file still holds the candidate, so this run records the billing stop for it,
        with no cost, and still stops the whole run; a later run skips it as an existing result."""
        self.preregister()
        events: list[str] = []
        self.client_for[CLAUDE[0]] = lambda: IdentifiedClient(self.clock, events, billing_stop())
        marker = marker_path(self.out_dir, CLAUDE[0])
        arguments = ("--candidate", GEMINI[0], "--candidate", CLAUDE[0], "--candidate", CLAUDE[1])
        with self.failing_marker(CLAUDE[0], "write", OSError(errno.EIO, "Input/output error")):
            code, out, err = self.cli("run", *arguments, environ=BOTH_KEYS)
        self.assertEqual(code, 1, out + err)
        self.assertEqual(events, ["identity"])  # not one Messages request
        document = self.result(CLAUDE[0])
        self.assertEqual((document["status"], document["error"]), ("stopped_by_billing", BILLING_REASON))
        self.assertEqual((document["summary"]["cases_run"], document["summary"]["cost_usd"]), (0, 0.0))
        self.assertEqual(marker.read_bytes(), b"")  # created, never written, and kept
        reason = f"the run stopped at once at a billing stop of {CLAUDE[0]}, {CUT_SHORT}: {BILLING_REASON}"
        first = self.result(GEMINI[0])
        self.assertEqual((first["status"], first["error"]), ("stopped_by_billing", reason))
        self.assertFalse((self.out_dir / f"{CLAUDE[1]}.json").exists())  # nothing after it
        self.assertIn(f"error: the run stopped at once at a billing stop of {CLAUDE[0]}: {BILLING_REASON}", err)
        self.client_for.clear()
        code, out, _ = self.cli("run", "--candidate", CLAUDE[0], environ=BOTH_KEYS)  # a later run: an existing result
        self.assertEqual(code, 1)
        self.assertIn(f"[{CLAUDE[0]}] skipped: ", out)
        self.assertEqual([candidate_id for candidate_id, _ in self.built], [GEMINI[0], CLAUDE[0]])

    def test_a_marker_of_a_candidate_without_a_usable_preregistered_worst_case_is_a_configuration_error(self) -> None:
        """A marker without a result counts at its candidate's preregistered worst case. A candidate refused for an
        unconfirmed price has none (null), and an edited preregistration may give one that is no amount: a marker of
        such a candidate leaves the spend so far unbounded, so the run refuses to start, before any key is read."""

        def unconfirm(document: dict[str, Any]) -> None:
            for price in document["prices"]:
                if price["model"] == "claude-opus-5-5":
                    price["status"] = "unconfirmed"

        self.write_config(unconfirm)
        for name, worst in (("null", None), ("true", True), ("negative", -0.5), ("text", "0.5")):
            with self.subTest(worst=name):
                out_dir = self.root / name
                document = self.preregister(out_dir=out_dir)
                self.assertIsNone(self.rows(document)[CLAUDE[2]]["projected_cost_usd"])
                if worst is not None:  # an edited preregistration
                    self.rows(document)[CLAUDE[2]]["projected_cost_usd"] = worst
                    (out_dir / PREREGISTRATION_NAME).write_text(json.dumps(document), encoding="utf-8")
                marker_path(out_dir, CLAUDE[2]).write_text("made by hand\n", encoding="ascii")
                with mock.patch.object(cli_module, "load_keys", wraps=load_keys) as keys:
                    code, _, err = self.cli("run", "--candidate", GEMINI[0], environ=BOTH_KEYS, out_dir=out_dir)
                self.assertEqual(code, 2, err)
                self.assertIn(
                    f"error: {CLAUDE[2]} has a marker, but the preregistration gives no worst case for it; preregister "
                    "again into a new directory",
                    err,
                )
                keys.assert_not_called()
                self.assertEqual(self.built, [])
                self.assertFalse((out_dir / f"{GEMINI[0]}.json").exists())

    def test_a_billing_stop_in_the_lookup_takes_the_marker_before_its_result_is_written(self) -> None:
        self.preregister()
        self.client_for[CLAUDE[0]] = lambda: IdentifiedClient(self.clock, [], billing_stop())
        code, out, err = self.cli("run", "--candidate", CLAUDE[0], environ=BOTH_KEYS)
        self.assertEqual(code, 1, out + err)
        self.assertEqual(self.result(CLAUDE[0])["status"], "stopped_by_billing")
        self.assertTrue(marker_path(self.out_dir, CLAUDE[0]).exists())
        self.assertIn(f"[{CLAUDE[0]}] case phase stopped_by_billing: 0 cases recorded", out)
        self.assertNotIn(f"[{CLAUDE[0]}] running ", out)  # no case runs, so no case phase is announced

    def test_a_billing_stop_in_the_lookup_records_nothing_while_another_run_holds_the_marker_and_still_stops(
        self,
    ) -> None:
        self.preregister()
        marker = marker_path(self.out_dir, CLAUDE[0])
        events: list[str] = []

        def taken_then_stopped() -> ModelClient:
            marker.write_text("another run\n", encoding="ascii")  # another run takes it after this one checked
            return IdentifiedClient(self.clock, events, billing_stop())

        self.client_for[CLAUDE[0]] = taken_then_stopped
        arguments = ("--candidate", GEMINI[0], "--candidate", CLAUDE[0], "--candidate", CLAUDE[1])
        code, out, err = self.cli("run", *arguments, environ=BOTH_KEYS)
        self.assertEqual(code, 1, out + err)
        self.assertEqual(events, ["identity"])  # not one Messages request
        self.assertEqual([candidate_id for candidate_id, _ in self.built], [GEMINI[0], CLAUDE[0]])  # nothing after it
        self.assertIn(
            f"[{CLAUDE[0]}] refused: its Models API lookup met a billing stop, and its marker (.{CLAUDE[0]}.started) "
            "appeared after this run checked for it, so another run has taken it into this directory and writes its "
            "result; no result is written for it here",
            out,
        )
        self.assertFalse((self.out_dir / f"{CLAUDE[0]}.json").exists())
        self.assertEqual(marker.read_text(encoding="ascii"), "another run\n")
        reason = f"the run stopped at once at a billing stop of {CLAUDE[0]}, {CUT_SHORT}: {BILLING_REASON}"
        first = self.result(GEMINI[0])
        self.assertEqual((first["status"], first["error"]), ("stopped_by_billing", reason))
        self.assertIn(f"error: the run stopped at once at a billing stop of {CLAUDE[0]}: {BILLING_REASON}", err)
        self.assertFalse((self.out_dir / f"{CLAUDE[1]}.json").exists())
        self.assertNotIn(SENTINEL_ANTHROPIC, out + err)

    def test_a_result_that_this_run_did_not_write_is_never_taken_for_its_own(self) -> None:
        """While this run holds the marker of gemini-3-5-flash-lite, a result of this harness for it under the same
        preregistration appears at its result's path, written by something other than this run. The run never takes
        that file for its own result: it leaves the file alone and reports its committed cost as in no result file."""
        self.preregister()
        digest = hashlib.sha256((self.out_dir / PREREGISTRATION_NAME).read_bytes()).hexdigest()
        path = self.out_dir / f"{GEMINI[0]}.json"
        foreign = {
            "schema": RESULT_SCHEMA,
            "candidate": {"id": GEMINI[0], "provider": "gemini_api"},
            "preregistration": {"sha256": digest},
            "summary": {"cost_usd": 0.0},
        }
        self.client_for[GEMINI[0]] = lambda: ForeignResultClient(self.clock, path, foreign)
        code, out, err = self.cli("run", "--candidate", GEMINI[0], environ=BOTH_KEYS)
        self.assertEqual(code, 1, out + err)
        self.assertNotIn("result already written", out)
        cause = f"FileExistsError: [Errno {errno.EEXIST}] File exists: '{GEMINI[0]}.json'"
        self.assertIn(f"error: the run stopped while writing the result of {GEMINI[0]}: {cause}", err)
        lost = re.search(
            rf"error: \[{GEMINI[0]}\] its result could not be written \({re.escape(cause)}\); the list-price cost it "
            r"committed, USD ([0-9.]+), is in no result file: count it in --prior-spend-usd gemini_api=USD",
            err,
        )
        assert lost is not None, err
        self.assertGreater(float(lost.group(1)), 0.0)
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), foreign)  # never overwritten

    def closing_clients(self, *candidate_ids: str, events: list[tuple[str, str]] | None = None) -> None:
        for candidate_id in candidate_ids:
            result = self.out_dir / f"{candidate_id}.json"
            self.client_for[candidate_id] = functools.partial(ClosingClient, self.clock, result, events=events)

    def assert_closed_before(self, events: list[tuple[str, str]], closed: str, first: str, kind: str) -> None:
        """closed's client was closed before first's client got its first request of the kind ("case" or "probe")."""
        self.assertLess(events.index(("close", closed)), events.index((kind, first)), events)

    def assert_closed_after_their_results(self, *candidate_ids: str) -> None:
        for candidate_id in candidate_ids:
            client = self.clients[candidate_id]
            assert isinstance(client, ClosingClient)
            self.assertTrue(client.closes, candidate_id)
            self.assertTrue(all(client.closes), candidate_id)  # never before its result was written

    def test_every_client_is_closed_once_its_candidate_is_done(self) -> None:
        """The Gemini candidate's client serves its case phase and, after the Claude case phases, its measurement: it
        is closed once its result is written, before the next candidate's measurement sends anything, and each
        Claude client likewise; not only when the run ends."""
        self.preregister()
        events: list[tuple[str, str]] = []
        self.closing_clients(GEMINI[0], CLAUDE[0], CLAUDE[1], events=events)
        arguments = ("--candidate", GEMINI[0], "--candidate", CLAUDE[0], "--candidate", CLAUDE[1])
        code, out, err = self.cli("run", *arguments, environ=BOTH_KEYS)
        self.assertEqual(code, 0, out + err)
        self.assert_closed_after_their_results(GEMINI[0], CLAUDE[0], CLAUDE[1])
        gemini = self.clients[GEMINI[0]]
        assert isinstance(gemini, ClosingClient)
        self.assertEqual(len([request for request in gemini.received if request.max_output_tokens]), 5)
        self.assertLess(events.index(("case", CLAUDE[1])), events.index(("probe", GEMINI[0])))  # the schedule
        self.assert_closed_before(events, GEMINI[0], CLAUDE[0], "probe")
        self.assert_closed_before(events, CLAUDE[0], CLAUDE[1], "probe")

    def test_a_candidate_that_could_not_start_has_its_client_closed_before_the_next_one_sends(self) -> None:
        """A candidate whose marker another run took, and one whose Models API lookup refused it, send nothing: each
        client is closed at once, before the next candidate's first request, with no result written for it."""
        self.preregister()
        events: list[tuple[str, str]] = []
        taken_result = self.out_dir / f"{GEMINI[0]}.json"

        def taken() -> ModelClient:
            marker_path(self.out_dir, GEMINI[0]).write_text("another run\n", encoding="ascii")  # after prepare checked
            return ClosingClient(self.clock, taken_result, events=events)

        self.client_for[GEMINI[0]] = taken
        refused = ProviderError("access_error", f"403 PERMISSION_DENIED for {SENTINEL_GEMINI}", 403)
        self.client_for[GEMINI[1]] = functools.partial(
            ClosingLookupClient, self.clock, self.out_dir / f"{GEMINI[1]}.json", refused, events
        )
        self.closing_clients(CLAUDE[0], events=events)
        arguments = ("--candidate", GEMINI[0], "--candidate", GEMINI[1], "--candidate", CLAUDE[0])
        code, out, err = self.cli("run", *arguments, environ=BOTH_KEYS)
        self.assertEqual(code, 1, out + err)
        for candidate_id in GEMINI:
            client = self.clients[candidate_id]
            assert isinstance(client, ClosingClient)
            self.assertEqual(client.closes[0], False)  # closed with no result written for it
            self.assertNotIn(("case", candidate_id), events)
            self.assertFalse((self.out_dir / f"{candidate_id}.json").exists())
        self.assert_closed_before(events, GEMINI[0], GEMINI[1], "identity")
        self.assert_closed_before(events, GEMINI[1], CLAUDE[0], "case")
        self.assertIn(f"[{GEMINI[1]}] refused: its Models API lookup failed with access_error", out)
        self.assertEqual(self.result(CLAUDE[0])["status"], "complete")

    def test_a_client_whose_candidate_never_became_an_entry_is_closed_when_the_run_stops(self) -> None:
        """An interrupt in the Models API lookup of the second candidate stops the run before that candidate has an
        entry or a result: its client is closed all the same, by the run's one close at the end."""
        self.preregister()
        events: list[tuple[str, str]] = []
        self.closing_clients(GEMINI[0], events=events)
        self.client_for[CLAUDE[0]] = functools.partial(
            ClosingLookupClient, self.clock, self.out_dir / f"{CLAUDE[0]}.json", KeyboardInterrupt(), events
        )
        code, out, err = self.cli_without_escape(
            "run", "--candidate", GEMINI[0], "--candidate", CLAUDE[0], environ=BOTH_KEYS
        )
        self.assertEqual(code, 130, out + err)
        self.assertEqual(self.result(GEMINI[0])["status"], "interrupted")
        claude = self.clients[CLAUDE[0]]
        assert isinstance(claude, ClosingClient)
        self.assertEqual((claude.closes, events[-1]), ([False], ("close", CLAUDE[0])))
        self.assertFalse((self.out_dir / f"{CLAUDE[0]}.json").exists())

    def test_every_client_is_closed_when_a_stop_ends_the_run(self) -> None:
        stops: tuple[tuple[str, BaseException, int], ...] = (
            ("billing stop", billing_stop(), 1),
            ("interrupt", KeyboardInterrupt(), 130),
            ("error", RuntimeError("a bug of the client"), 1),
        )
        for name, failure, expected in stops:
            with self.subTest(stop=name):
                self.out_dir = self.root / name.replace(" ", "-")
                self.preregister()
                self.closing_clients(GEMINI[0])
                result = self.out_dir / f"{CLAUDE[0]}.json"
                self.client_for[CLAUDE[0]] = functools.partial(ClosingClient, self.clock, result, failure, 3)
                code, out, err = self.cli_without_escape(
                    "run", "--candidate", GEMINI[0], "--candidate", CLAUDE[0], environ=BOTH_KEYS
                )
                self.assertEqual(code, expected, out + err)
                self.assert_closed_after_their_results(GEMINI[0], CLAUDE[0])

    def test_a_missing_required_option_is_a_usage_error(self) -> None:
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as caught:
            main(["run"], environ={}, client_factory=self.factory, runtime=self.clock.runtime())
        self.assertEqual(caught.exception.code, 2)


class RecordedSpendTest(OfflineTestCase):
    def setUp(self) -> None:
        super().setUp()
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        write_json(self.directory / PREREGISTRATION_NAME, {"schema": "preregistration"})

    def result(self, name: str, preregistration_sha256: str, cost: float, provider: str = "gemini_api") -> None:
        document = {
            "schema": RESULT_SCHEMA,
            "candidate": {"id": name.removesuffix(".json"), "provider": provider},
            "preregistration": {"sha256": preregistration_sha256},
            "summary": {"cost_usd": cost},
        }
        write_json(self.directory / name, document)

    def test_the_spend_of_every_result_of_the_preregistration_is_summed_by_route(self) -> None:
        self.result("a.json", "abc", 0.25)
        self.result("b.json", "abc", 0.5)
        self.result("c.json", "abc", 2.0, provider="claude_api")
        self.assertEqual(recorded_spend(self.directory, "abc"), {"gemini_api": 0.75, "claude_api": 2.0})

    def test_a_result_of_another_preregistration_a_foreign_file_or_one_without_a_route_is_refused(self) -> None:
        self.result("a.json", "other", 0.25)
        with self.assertRaisesRegex(ConfigError, "another preregistration"):
            recorded_spend(self.directory, "abc")
        (self.directory / "a.json").write_text('{"schema": "something-else"}', encoding="utf-8")
        with self.assertRaisesRegex(ConfigError, "not a result"):
            recorded_spend(self.directory, "abc")
        write_json(
            self.directory / "a.json",
            {"schema": RESULT_SCHEMA, "preregistration": {"sha256": "abc"}, "summary": {"cost_usd": 1.0}},
        )
        with self.assertRaisesRegex(ConfigError, "records no provider or no cost"):
            recorded_spend(self.directory, "abc")

    def test_written_documents_are_ascii_with_sorted_keys_and_refuse_nan(self) -> None:
        path = self.directory / "doc.json"
        digest = write_json(path, {"b": 1, "a": "text"})
        data = path.read_bytes()
        self.assertTrue(data.isascii())
        self.assertLess(data.index(b'"a"'), data.index(b'"b"'))
        self.assertEqual(digest, hashlib.sha256(data).hexdigest())
        with self.assertRaises(ValueError):
            write_json(path, {"cost": float("nan")})
