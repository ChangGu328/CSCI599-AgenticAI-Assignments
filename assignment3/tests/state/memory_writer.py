# Adapted from https://github.com/NousResearch/hermes-agent/blob/v0.22.7/tools/memory_tool_store.py - test double of the memory tool's locked atomic write
# ruff: noqa: E501 - only the attribution line above is long; its wording is fixed.
"""A test double of the Hermes memory tool write protocol. Not Hermes code, not live evidence.

One write does what the memory store does for an ``add``:

1. take an exclusive ``flock`` on the sidecar ``<name>.lock`` (the memory file
   itself is never locked, so it can be replaced atomically);
2. read the file again under the lock;
3. append one entry (entries are joined by newline, section sign, newline);
4. write a temporary file ``.mem_*.tmp`` beside the target, fsync it;
5. ``os.replace`` it onto the target.

Run as a separate process so that several writers really compete::

    python tests/state/memory_writer.py <home> <label> <rounds>
        [--kill-after N] [--pause-ms M] [--start-file PATH]

Each round adds the entry ``"<label> round <n>"`` to ``memories/MEMORY.md``.
With ``--kill-after N`` the process kills itself with SIGKILL in the middle of
write number N+1: the lock is held and half of the temporary file is on disk.
With ``--start-file`` the writer waits until that path exists, so that several
writers start their rounds together.
"""

from __future__ import annotations

import argparse
import fcntl
import os
import signal
import sys
import tempfile
import time
from collections.abc import Sequence
from pathlib import Path

# The Hermes memory entry delimiter: newline, section sign, newline.
ENTRY_DELIMITER = "\n" + chr(0xA7) + "\n"
MEMORY_FILE = "memories/MEMORY.md"
TEMP_PREFIX = ".mem_"
TEMP_SUFFIX = ".tmp"
START_WAIT_SECONDS = 30.0


def parse_entries(text: str) -> list[str]:
    """Split a memory file into its entries, the way the memory store does."""
    return [entry for entry in (part.strip() for part in text.split(ENTRY_DELIMITER)) if entry]


def entry_text(label: str, round_number: int) -> str:
    return f"{label} round {round_number}"


def append_entry(path: Path, entry: str, *, die_mid_write: bool = False) -> None:
    """Add one entry with the locked read, temporary file and atomic replace.

    With ``die_mid_write`` the process is killed after half of the temporary
    file was written and before the replace.
    """
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    lock_path = path.with_suffix(path.suffix + ".lock")
    lock_fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        try:
            try:
                current = path.read_text(encoding="utf-8")
            except FileNotFoundError:
                current = ""
            entries = parse_entries(current)
            entries.append(entry)
            data = ENTRY_DELIMITER.join(entries).encode("utf-8")
            temp_fd, temp_name = tempfile.mkstemp(
                dir=str(path.parent), prefix=TEMP_PREFIX, suffix=TEMP_SUFFIX
            )
            try:
                if die_mid_write:
                    os.write(temp_fd, data[: len(data) // 2])
                    os.fsync(temp_fd)
                    os.kill(os.getpid(), signal.SIGKILL)
                    time.sleep(START_WAIT_SECONDS)  # never reached past the signal
                view = memoryview(data)
                while view:
                    written = os.write(temp_fd, view)
                    view = view[written:]
                os.fsync(temp_fd)
            finally:
                os.close(temp_fd)
            os.chmod(temp_name, 0o600)
            os.replace(temp_name, path)
        finally:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
    finally:
        os.close(lock_fd)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Test double of the Hermes memory write.")
    parser.add_argument("home")
    parser.add_argument("label")
    parser.add_argument("rounds", type=int)
    parser.add_argument("--kill-after", type=int, default=-1)
    parser.add_argument("--pause-ms", type=float, default=0.0)
    parser.add_argument("--start-file", default="")
    args = parser.parse_args(None if argv is None else list(argv))
    target = Path(args.home) / MEMORY_FILE
    sys.stdout.write("ready\n")
    sys.stdout.flush()
    if args.start_file:
        deadline = time.monotonic() + START_WAIT_SECONDS
        while not os.path.exists(args.start_file) and time.monotonic() < deadline:
            time.sleep(0.002)
    for round_number in range(args.rounds):
        append_entry(
            target,
            entry_text(args.label, round_number),
            die_mid_write=round_number == args.kill_after,
        )
        if args.pause_ms > 0:
            time.sleep(args.pause_ms / 1000.0)
    sys.stdout.write("done\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
