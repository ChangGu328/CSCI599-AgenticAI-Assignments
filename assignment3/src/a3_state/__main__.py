"""Command line of the state sync component: ``python -m a3_state <command>``.

Commands, in the order a container uses them at boot:

- ``restore``: install the newest complete snapshot (before the gateway starts);
- ``seed [--profile-dir DIR]``: copy the profile files where they are absent;
- ``sync``: the long-running daemon, the only bucket writer;
- ``register [--timezone TZ] [--print-run-now-env]``: make the cron store hold one
  job per required name; with ``--print-run-now-env`` then print the line
  ``A3_RUN_NOW_JOBS=a3-briefing=<id>,a3-recap=<id>`` that the run-now operator
  needs, so a boot script can hand it the current job ids.

And for use while the daemon runs:

- ``snapshot``: ask the daemon for a snapshot now (never writes to the bucket itself);
- ``marker claim|confirm --job J --slot S [--on-unconfirmed skip|redeliver]``:
  one JSON line with the ``decision``, for a cron script gate;
- ``status``: settings problems, whether a bucket is configured, the paths,
  whether the daemon answers, and whether it is blocked from writing snapshots
  (``blocked`` with the ``reason``). No secrets.

Every command prints JSON log lines and returns 0, whatever is missing or
broken (bucket, files, settings, daemon). Only an invalid command line returns 2.
The one line that is not JSON is the ``A3_RUN_NOW_JOBS=`` line. It is printed
only when it is asked for, and then always as the last line, also when the
registration module is missing or failed; its value is then empty, which the
run-now operator reads as no job.
"""

from __future__ import annotations

import argparse
import importlib
import os
import signal
import sys
import threading
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import FrameType
from typing import Any, TextIO

from a3_state.bucket import Bucket, open_bucket
from a3_state.config import Settings, load_settings
from a3_state.logs import (
    KIND_CONFIG,
    KIND_MARKER,
    KIND_REGISTRATION,
    KIND_SEED,
    KIND_SYNC,
    JsonLogger,
)
from a3_state.markers import DECISION_DELIVER_DEGRADED, STATUS_DEGRADED
from a3_state.restore import restore_latest
from a3_state.service import DEFAULT_SNAPSHOT_WAIT, MarkerClient
from a3_state.sync import SyncDaemon

EXIT_OK = 0
EXIT_USAGE = 2
ERROR_NOT_AVAILABLE = "not_available"
ERROR_INVALID_MARKER = "invalid_marker_name"
STOP_SIGNALS = (signal.SIGTERM, signal.SIGINT)
# The run-now line when no job id is known: the operator then accepts no job name.
EMPTY_RUN_NOW_LINE = "A3_RUN_NOW_JOBS="


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m a3_state", description="State sync for the assistant."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("restore", help="install the newest complete snapshot")
    seed = commands.add_parser("seed", help="copy the profile files where they are absent")
    seed.add_argument("--profile-dir", default="", help="directory holding the profile files")
    commands.add_parser("sync", help="run the sync daemon until SIGTERM or SIGINT")
    register = commands.add_parser("register", help="register the cron jobs exactly once")
    register.add_argument(
        "--timezone", default="", help="IANA zone name for the schedules (default: A3_TIMEZONE)"
    )
    register.add_argument(
        "--print-run-now-env",
        action="store_true",
        help="then print the A3_RUN_NOW_JOBS line with the current briefing and recap ids",
    )
    snapshot = commands.add_parser("snapshot", help="ask the daemon for a snapshot now")
    snapshot.add_argument("--timeout", type=float, default=DEFAULT_SNAPSHOT_WAIT)
    marker = commands.add_parser("marker", help="claim or confirm an idempotency marker")
    marker.add_argument("action", choices=("claim", "confirm"))
    marker.add_argument("--job", required=True)
    marker.add_argument("--slot", required=True)
    marker.add_argument("--on-unconfirmed", choices=("skip", "redeliver"), default="skip")
    commands.add_parser("status", help="print the settings state; no secrets")
    return parser


def _open(settings: Settings, role: str, logger: JsonLogger) -> Bucket | None:
    try:
        return open_bucket(settings, role)
    except Exception as error:
        logger.emit(KIND_CONFIG, event="open_bucket", ok=False, error_type=type(error).__name__)
        return None


def _report_problems(settings: Settings, logger: JsonLogger) -> None:
    if settings.problems:
        logger.emit(KIND_CONFIG, event="settings", problems=list(settings.problems))


def _restore(settings: Settings, logger: JsonLogger) -> None:
    _report_problems(settings, logger)
    restore_latest(settings, _open(settings, "restore", logger), logger=logger)


def _seed(settings: Settings, logger: JsonLogger, profile_dir: str, env: Mapping[str, str]) -> None:
    try:
        module: Any = importlib.import_module("a3_state.seed")
    except ImportError:
        logger.emit(KIND_SEED, event="seed", ok=False, error=ERROR_NOT_AVAILABLE)
        return
    source = Path(profile_dir) if profile_dir else module.default_profile_dir(env)
    module.seed_profile(settings.home, source, logger=logger)


def _register(
    logger: JsonLogger,
    env: Mapping[str, str],
    timezone: str,
    print_run_now_env: bool,
    stdout: TextIO | None,
) -> None:
    """Register the proactive jobs; then, when asked, print the run-now allow-list line.

    The line carries the ids of the jobs just registered, so the operator's run-now
    starts the same job as the schedule (T-PRO-07, T-PRO-12); a name without a usable id
    is left out of it. When asked for, it is the last line in every case, so a boot
    script can take the last line: when the registration module cannot be loaded or
    the registration raises, the failure is logged first and the line is empty.
    """
    line = EMPTY_RUN_NOW_LINE
    try:
        module: Any = importlib.import_module("a3_state.registration")
    except Exception as error:  # missing or broken module: logged, the line stays empty
        logger.emit(
            KIND_REGISTRATION,
            event="register",
            ok=False,
            error=ERROR_NOT_AVAILABLE,
            error_type=type(error).__name__,
        )
    else:
        try:
            report = module.register_default_jobs(env=env, timezone=timezone, logger=logger)
            candidate = str(report.run_now_env_line())
            # Exactly one line of that variable, or the empty one: a boot script may export it.
            if candidate.startswith(EMPTY_RUN_NOW_LINE) and candidate.isprintable():
                line = candidate
        except Exception as error:  # degrade and report; the line below is still printed
            logger.emit(
                KIND_REGISTRATION, event="register", ok=False, error_type=type(error).__name__
            )
    if print_run_now_env:
        out = stdout if stdout is not None else sys.stdout
        out.write(f"{line}\n")
        out.flush()


def run_sync(settings: Settings, logger: JsonLogger, stop: threading.Event | None = None) -> int:
    """Run the daemon. SIGTERM and SIGINT set the stop event (main thread only)."""
    event = stop if stop is not None else threading.Event()
    daemon = SyncDaemon(settings, _open(settings, "sync", logger), logger)

    def on_signal(number: int, _frame: FrameType | None) -> None:
        # Only flags are set here; the log line is written by the daemon's run loop.
        try:
            daemon.stop_signal = signal.Signals(number).name
        except ValueError:
            daemon.stop_signal = str(number)
        event.set()

    previous: dict[int, Any] = {}
    for number in STOP_SIGNALS:
        try:
            previous[number] = signal.signal(number, on_signal)
        except (ValueError, OSError):
            pass  # not the main thread: the caller sets the stop event itself
    try:
        return daemon.run(event)
    finally:
        for saved, handler in previous.items():
            try:
                signal.signal(saved, handler)
            except (ValueError, OSError, TypeError):
                pass


def _snapshot(settings: Settings, logger: JsonLogger, timeout: float) -> None:
    wait = timeout if 0 < timeout <= 600 else DEFAULT_SNAPSHOT_WAIT
    reply = MarkerClient(settings.runtime_dir).snapshot_now(wait)
    status = str(reply.get("status") or STATUS_DEGRADED)
    logger.emit(
        KIND_SYNC,
        event="snapshot_request",
        status=status,
        degraded=status == STATUS_DEGRADED,
        snapshot_id=str(reply.get("snapshot_id") or ""),
        reason=str(reply.get("reason") or ""),
        error=str(reply.get("error") or ""),
    )


def _marker(settings: Settings, logger: JsonLogger, args: argparse.Namespace) -> None:
    client = MarkerClient(settings.runtime_dir)
    job, slot = str(args.job), str(args.slot)
    try:
        if args.action == "claim":
            claim = client.claim(job, slot, on_unconfirmed=args.on_unconfirmed)
            logger.emit(
                KIND_MARKER,
                op="claim",
                job=job,
                slot=slot,
                status=claim.status,
                decision=claim.decision,
                degraded=claim.degraded,
                reason=claim.reason,
                mode=claim.local_marker,
            )
        else:
            confirm = client.confirm(job, slot)
            logger.emit(
                KIND_MARKER,
                op="confirm",
                job=job,
                slot=slot,
                ok=confirm.ok,
                status=confirm.status,
                decision="confirmed" if confirm.ok else "unconfirmed",
                degraded=confirm.degraded,
                reason=confirm.reason,
            )
    except ValueError:
        # A name that cannot be a marker: nothing is written anywhere. The job is
        # not blocked; the missing duplicate protection is reported.
        logger.emit(
            KIND_MARKER,
            op=str(args.action),
            status=STATUS_DEGRADED,
            decision=DECISION_DELIVER_DEGRADED if args.action == "claim" else "unconfirmed",
            degraded=True,
            error=ERROR_INVALID_MARKER,
        )


def _status(settings: Settings, logger: JsonLogger) -> None:
    reply = MarkerClient(settings.runtime_dir, timeout=2.0).status()
    daemon: dict[str, object] = reply if reply is not None else {}
    uncaptured = daemon.get("uncaptured")
    logger.emit(
        KIND_CONFIG,
        event="status",
        problems=list(settings.problems),
        bucket_configured=settings.bucket_configured,
        prefix=settings.prefix,
        home=str(settings.home),
        runtime_dir=str(settings.runtime_dir),
        status="daemon_running" if reply is not None else "daemon_not_running",
        pending=daemon.get("pending") is True,
        snapshot_id=str(daemon.get("snapshot_id") or ""),
        # Blocked: the daemon writes no snapshot (see a3_state.sync); the reason says why.
        blocked=daemon.get("blocked") is True,
        reason=str(daemon.get("blocked_reason") or ""),
        uncaptured=int(uncaptured) if isinstance(uncaptured, int) else 0,
    )


def main(
    argv: Sequence[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    stdout: TextIO | None = None,
) -> int:
    """Run one command. Returns 0, or 2 for an invalid command line.

    ``env`` (default: the process environment) and ``stdout`` exist for tests.
    """
    try:
        args = build_parser().parse_args(None if argv is None else list(argv))
    except SystemExit as exit_request:
        code = exit_request.code
        return code if isinstance(code, int) else EXIT_USAGE
    logger = JsonLogger(stdout)
    try:
        values: Mapping[str, str] = os.environ if env is None else env
        settings = load_settings(values)
        if args.command == "restore":
            _restore(settings, logger)
        elif args.command == "seed":
            _seed(settings, logger, str(args.profile_dir), values)
        elif args.command == "sync":
            run_sync(settings, logger)
        elif args.command == "register":
            _register(logger, values, str(args.timezone), bool(args.print_run_now_env), stdout)
        elif args.command == "snapshot":
            _snapshot(settings, logger, float(args.timeout))
        elif args.command == "marker":
            _marker(settings, logger, args)
        elif args.command == "status":
            _status(settings, logger)
    except Exception as error:  # degrade and report: a command never fails the boot
        logger.emit(
            KIND_CONFIG,
            event="command",
            ok=False,
            name=str(args.command),
            error_type=type(error).__name__,
        )
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
