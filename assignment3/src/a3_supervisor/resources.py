"""Memory and CPU of the container, read from inside (T-DEP-01 on an instance).

Cloud Run exports no memory or CPU metric for instances, so the supervisor reads them
itself: the cgroup v2 files ``memory.current``, ``memory.peak``, ``memory.max`` and
``cpu.stat`` under ``/sys/fs/cgroup``, and, where those are missing, the total resident
memory of all processes from ``/proc``. Every value is a number; nothing else is read.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

CGROUP = Path("/sys/fs/cgroup")
PROC = Path("/proc")


def _read_int(path: Path) -> int | None:
    try:
        text = path.read_text(encoding="ascii").strip()
    except (OSError, UnicodeDecodeError):
        return None
    return int(text) if text.isdigit() else None


def _cpu_seconds(root: Path) -> float | None:
    try:
        for line in (root / "cpu.stat").read_text(encoding="ascii").splitlines():
            key, _, value = line.partition(" ")
            if key == "usage_usec" and value.strip().isdigit():
                return int(value) / 1_000_000
    except (OSError, UnicodeDecodeError):
        return None
    return None


def _rss_total(proc: Path) -> int | None:
    total = 0
    seen = False
    try:
        entries = list(proc.iterdir())
    except OSError:
        return None
    for entry in entries:
        if not entry.name.isdigit():
            continue
        try:
            for line in (
                (entry / "status").read_text(encoding="ascii", errors="replace").splitlines()
            ):
                if line.startswith("VmRSS:"):
                    total += int(line.split()[1]) * 1024
                    seen = True
                    break
        except (OSError, ValueError, IndexError):
            continue
    return total if seen else None


def snapshot(root: Path = CGROUP, proc: Path = PROC) -> dict[str, Any]:
    """Numbers only. ``memoryMax`` is None when the cgroup has no limit file or says max."""
    facts: dict[str, Any] = {
        "memoryCurrentBytes": _read_int(root / "memory.current"),
        "memoryPeakBytes": _read_int(root / "memory.peak"),
        "memoryMaxBytes": _read_int(root / "memory.max"),
        "cpuUsageSeconds": _cpu_seconds(root),
        "rssTotalBytes": _rss_total(proc),
        "cpuCount": os.cpu_count(),
    }
    return facts
