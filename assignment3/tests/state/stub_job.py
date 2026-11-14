"""A stub job runner for the kill-and-restore tests. A labelled stub, not delivery code.

It stands in for the delivery code of a later milestone and does what such a
job must do around a delivery:

1. read its job state (which slot is due) from
   ``plugin-data/a3_stub/job_state.json`` inside the home, a file of the
   snapshot set;
2. claim the marker of (job, slot) through ``MarkerClient`` (the sync daemon
   writes the marker; this process never touches the bucket);
3. when the decision is ``deliver`` or ``deliver_degraded``: append one line to
   a sink file outside the home (the stand-in for a sent message);
4. confirm the marker;
5. advance its job state.

It prints one JSON line with what it did. Run as a separate process::

    python tests/state/stub_job.py <home> <runtime dir> <sink file>
        [--job NAME] [--die-at after_claim|after_delivery] [--linger]

``--die-at`` makes the process kill itself with SIGKILL at that point;
``--linger`` keeps it alive after its work so that a test can kill it.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import tempfile
import time
from collections.abc import Sequence
from pathlib import Path

_SRC = str(Path(__file__).resolve().parents[2] / "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from a3_state.service import MarkerClient  # noqa: E402

JOB_STATE_FILE = "plugin-data/a3_stub/job_state.json"
DEFAULT_JOB = "a3-stub"
DIE_AFTER_CLAIM = "after_claim"
DIE_AFTER_DELIVERY = "after_delivery"
LINGER_SECONDS = 60.0
DELIVERING = ("deliver", "deliver_degraded")


def write_job_state(home: Path, next_slot: str, last_slot: str = "") -> None:
    """Write the job state atomically (temporary file beside the target, then replace)."""
    target = home / JOB_STATE_FILE
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    data = json.dumps({"next_slot": next_slot, "last_slot": last_slot}, sort_keys=True)
    temp_fd, temp_name = tempfile.mkstemp(dir=str(target.parent), prefix=".job_", suffix=".tmp")
    try:
        os.write(temp_fd, data.encode("ascii"))
        os.fsync(temp_fd)
    finally:
        os.close(temp_fd)
    os.replace(temp_name, target)


def read_next_slot(home: Path) -> str:
    """The slot that is due according to the job state, or "" when none is."""
    try:
        state = json.loads((home / JOB_STATE_FILE).read_text(encoding="ascii"))
    except (OSError, ValueError):
        return ""
    slot = state.get("next_slot") if isinstance(state, dict) else ""
    return slot if isinstance(slot, str) else ""


def deliver(sink: Path, job: str, slot: str) -> None:
    """The stand-in for sending a message: one appended line, flushed to disk."""
    descriptor = os.open(sink, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        os.write(descriptor, f"{job} {slot}\n".encode("ascii"))
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _die() -> None:
    os.kill(os.getpid(), signal.SIGKILL)
    time.sleep(LINGER_SECONDS)  # never reached past the signal


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Stub job runner (test double).")
    parser.add_argument("home")
    parser.add_argument("runtime_dir")
    parser.add_argument("sink")
    parser.add_argument("--job", default=DEFAULT_JOB)
    parser.add_argument("--die-at", choices=(DIE_AFTER_CLAIM, DIE_AFTER_DELIVERY), default="")
    parser.add_argument("--linger", action="store_true")
    args = parser.parse_args(None if argv is None else list(argv))
    home = Path(args.home)
    slot = read_next_slot(home)
    report: dict[str, object] = {"job": args.job, "slot": slot, "delivered": False}
    if not slot:
        report["decision"] = "nothing_due"
    else:
        client = MarkerClient(Path(args.runtime_dir))
        claim = client.claim(args.job, slot)
        report.update(
            status=claim.status,
            decision=claim.decision,
            degraded=claim.degraded,
            local_marker=claim.local_marker,
        )
        if claim.decision in DELIVERING:
            if args.die_at == DIE_AFTER_CLAIM:
                _die()
            deliver(Path(args.sink), args.job, slot)
            report["delivered"] = True
            if args.die_at == DIE_AFTER_DELIVERY:
                _die()
            report["confirmed"] = client.confirm(args.job, slot).ok
        write_job_state(home, "", slot)
    sys.stdout.write(json.dumps(report, sort_keys=True) + "\n")
    sys.stdout.flush()
    if args.linger:
        time.sleep(LINGER_SECONDS)
    return 0


if __name__ == "__main__":
    sys.exit(main())
