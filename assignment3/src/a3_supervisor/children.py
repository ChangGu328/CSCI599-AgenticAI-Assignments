"""Helper processes: start, watch, restart with a growing wait, stop in order.

A helper that exits while the supervisor is not stopping is restarted after a wait that
doubles from ``first_backoff`` (capped at 60 s). At most ``limit`` restarts are made in any
``window``; after that the helper stays down and is reported as ``failed`` until the oldest
restart leaves the window, so there is never a restart loop and the supervisor itself
never exits because of a helper (ADR 0070 point 2). Every output line of a helper is
forwarded through the supervisor log, masked. Each helper runs in its own session so a
stop reaches the processes it started.
"""

from __future__ import annotations

import os
import signal
import subprocess
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import IO, Any

from a3_supervisor.logs import Log

MAX_BACKOFF_SECONDS = 60.0


@dataclass
class ChildSpec:
    name: str
    argv: list[str]
    env: dict[str, str] = field(default_factory=dict)
    cwd: str | None = None
    stop_seconds: float = 3.0

    def __repr__(self) -> str:
        # The environment can hold secrets; it is never shown.
        return f"ChildSpec(name={self.name!r}, argv0={self.argv[0]!r})"


def _pump(stream: IO[str], log: Log, child: str, name: str) -> None:
    try:
        for line in iter(stream.readline, ""):
            log.forward(child, name, line)
    except (OSError, ValueError):
        return
    finally:
        try:
            stream.close()
        except OSError:
            pass


def spawn(spec: ChildSpec, log: Log) -> subprocess.Popen[str]:
    """Start one process with its output forwarded. Raises OSError when it cannot start."""
    process = subprocess.Popen(
        spec.argv,
        env=spec.env,
        cwd=spec.cwd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        start_new_session=True,
    )
    for stream, name in ((process.stdout, "stdout"), (process.stderr, "stderr")):
        if stream is not None:
            threading.Thread(target=_pump, args=(stream, log, spec.name, name), daemon=True).start()
    return process


def signal_group(process: subprocess.Popen[str], signum: int) -> None:
    try:
        os.killpg(process.pid, signum)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            process.send_signal(signum)
        except (ProcessLookupError, OSError):
            return


def stop_process(process: subprocess.Popen[str], seconds: float) -> int | None:
    """SIGTERM, wait up to ``seconds``, then SIGKILL. Returns the exit status if known."""
    if process.poll() is not None:
        return process.returncode
    signal_group(process, signal.SIGTERM)
    try:
        return process.wait(timeout=seconds)
    except subprocess.TimeoutExpired:
        signal_group(process, signal.SIGKILL)
        try:
            return process.wait(timeout=5.0)
        except subprocess.TimeoutExpired:
            return None


def run_once(
    spec: ChildSpec, log: Log, timeout: float, *, keep_lines: bool = False
) -> tuple[int | None, list[str]]:
    """Run a one-shot command to its end (bounded). Returns (status, stdout lines)."""
    started = time.monotonic()
    try:
        process = subprocess.Popen(
            spec.argv,
            env=spec.env,
            cwd=spec.cwd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            start_new_session=True,
        )
    except OSError as error:
        log.emit("command_failed", "ERROR", command=spec.name, error=type(error).__name__)
        return None, []
    try:
        out, err = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        signal_group(process, signal.SIGKILL)
        out, err = process.communicate()
        log.emit("command_timeout", "ERROR", command=spec.name, timeoutSeconds=timeout)
    lines = out.splitlines()
    for line in lines:
        log.forward(spec.name, "stdout", line)
    for line in err.splitlines():
        log.forward(spec.name, "stderr", line)
    log.emit(
        "command_done",
        command=spec.name,
        exitStatus=process.returncode,
        seconds=round(time.monotonic() - started, 3),
    )
    return process.returncode, lines if keep_lines else []


class Child:
    """One supervised helper. ``describe`` is safe to show in ``/health``."""

    def __init__(
        self,
        spec: ChildSpec,
        log: Log,
        *,
        limit: int,
        window: float,
        first_backoff: float,
        stop: threading.Event,
        on_change: Callable[[str, str], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.spec = spec
        self._log = log
        self._limit = limit
        self._window = window
        self._first_backoff = first_backoff
        self._stop = stop
        self._on_change = on_change
        self._clock = clock
        self._lock = threading.Lock()
        self._process: subprocess.Popen[str] | None = None
        self._state = "not_started"
        self._restarts: deque[float] = deque()
        self._last_exit: int | None = None
        self._stopping = threading.Event()
        self._thread: threading.Thread | None = None
        self._started_at = 0.0

    @property
    def state(self) -> str:
        with self._lock:
            return self._state

    def _set_state(self, state: str) -> None:
        with self._lock:
            previous = self._state
            self._state = state
        if previous != state and self._on_change is not None:
            self._on_change(self.spec.name, state)

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._watch, name=f"child-{self.spec.name}")
        self._thread.daemon = True
        self._thread.start()

    def restart_now(self, reason: str) -> None:
        """Ask the running process to stop; the watcher starts it again at once."""
        with self._lock:
            process = self._process
        if process is None:
            return
        self._log.emit("child_restart_requested", child=self.spec.name, reason=reason)
        signal_group(process, signal.SIGTERM)

    def _restarts_in_window(self) -> int:
        now = self._clock()
        while self._restarts and now - self._restarts[0] > self._window:
            self._restarts.popleft()
        return len(self._restarts)

    def _watch(self) -> None:
        backoff = self._first_backoff
        while not self._stopping.is_set() and not self._stop.is_set():
            try:
                process = spawn(self.spec, self._log)
            except OSError as error:
                self._log.emit(
                    "child_start_failed", "ERROR", child=self.spec.name, error=type(error).__name__
                )
                process = None
            if process is not None:
                with self._lock:
                    self._process = process
                    self._started_at = self._clock()
                self._set_state("running")
                self._log.emit("child_started", child=self.spec.name, pid=process.pid)
                status = process.wait()
                with self._lock:
                    self._last_exit = status
                    ran = self._clock() - self._started_at
                if self._stopping.is_set() or self._stop.is_set():
                    break
                self._log.emit(
                    "child_exited",
                    "WARNING",
                    child=self.spec.name,
                    exitStatus=status,
                    ranSeconds=round(ran, 3),
                )
                if ran > self._window:
                    backoff = self._first_backoff
            if self._restarts_in_window() >= self._limit:
                self._set_state("failed")
                self._log.emit(
                    "child_given_up",
                    "ERROR",
                    child=self.spec.name,
                    restartsInWindow=len(self._restarts),
                    windowSeconds=self._window,
                )
                wait = self._window - (self._clock() - self._restarts[0]) + 0.01
                self._stop.wait(max(wait, 0.01))
                continue
            self._set_state("restarting")
            self._stop.wait(min(backoff, MAX_BACKOFF_SECONDS))
            backoff = min(backoff * 2.0, MAX_BACKOFF_SECONDS)
            self._restarts.append(self._clock())
        self._set_state("stopped")

    def stop(self) -> int | None:
        self._stopping.set()
        with self._lock:
            process = self._process
        if process is None:
            self._set_state("stopped")
            return None
        status = stop_process(process, self.spec.stop_seconds)
        self._log.emit("child_stopped", child=self.spec.name, exitStatus=status)
        self._set_state("stopped")
        return status

    def describe(self) -> dict[str, Any]:
        with self._lock:
            process = self._process
            alive = process is not None and process.poll() is None
            return {
                "state": self._state,
                "alive": alive,
                "pid": process.pid if alive and process is not None else None,
                "restartsInWindow": len(self._restarts),
                "lastExit": self._last_exit,
                "uptimeSeconds": round(self._clock() - self._started_at, 1) if alive else None,
            }


def child_env(base: Mapping[str, str], extra: Mapping[str, str]) -> dict[str, str]:
    env = dict(base)
    env.update({key: value for key, value in extra.items() if value is not None})
    env.setdefault("PYTHONUNBUFFERED", "1")
    env.setdefault("PYTHONDONTWRITEBYTECODE", "1")
    return env


def command(overrides: Mapping[str, Sequence[str]], name: str, default: Sequence[str]) -> list[str]:
    return list(overrides.get(name, default))
