"""Settings for the state sync component, read from environment variables.

Every default lives in ``DEFAULTS`` below and nowhere else. Loading never
raises: a value that cannot be used is replaced by its default and the problem
is recorded in ``Settings.problems`` so the caller can report it and keep
running. The offending value is never echoed, because a variable may hold
anything.

An empty bucket name means "no bucket configured": every bucket operation then
degrades and reports, and no object path is ever built.
"""

from __future__ import annotations

import math
import os
import re
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

DEFAULT_GCS_ENDPOINT = "https://storage.googleapis.com"
DEFAULT_METADATA_ENDPOINT = "http://metadata.google.internal"

# The single place where defaults are documented. An empty A3_STATE_BUCKET falls
# back to GCS_BUCKET; an empty A3_STATE_RUNTIME_DIR means "<system temp>/a3-state";
# an empty HERMES_HOME means "~/.hermes".
DEFAULTS: dict[str, str] = {
    "A3_STATE_BUCKET": "",
    "GCS_BUCKET": "",
    "A3_STATE_PREFIX": "state",
    "HERMES_HOME": "",
    "A3_STATE_RUNTIME_DIR": "",
    "A3_STATE_POLL_SECONDS": "2",
    "A3_STATE_MIN_INTERVAL_SECONDS": "15",
    "A3_STATE_MAX_INTERVAL_SECONDS": "300",
    "A3_STATE_SHUTDOWN_TIMEOUT_SECONDS": "30",
    "A3_STATE_RESTORE_WAIT_SECONDS": "60",
    "A3_STATE_HTTP_TIMEOUT_SECONDS": "20",
    "A3_STATE_KEEP_SNAPSHOTS": "20",
    "A3_STATE_EXTRA_FILES": "",
    "A3_STATE_GCS_ENDPOINT": DEFAULT_GCS_ENDPOINT,
    "A3_STATE_METADATA_ENDPOINT": DEFAULT_METADATA_ENDPOINT,
}

RUNTIME_DIR_NAME = "a3-state"
SPOOL_DIR_NAME = "spool"
SOCKET_NAME = "a3-state.sock"
RESTORE_RECORD_NAME = "restore-result.json"
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
EXTRA_NAME = re.compile(r"[a-z0-9_-]{1,64}")
_BUCKET_NAME = re.compile(r"[a-z0-9][a-z0-9._-]{1,220}[a-z0-9]")
_PREFIX = re.compile(r"[A-Za-z0-9._/-]{1,200}")


@dataclass(frozen=True)
class Settings:
    """Validated configuration. Holds no credential."""

    bucket: str
    prefix: str
    home: Path
    runtime_dir: Path
    poll_seconds: float
    min_interval_seconds: float
    max_interval_seconds: float
    shutdown_timeout_seconds: float
    http_timeout_seconds: float
    keep_snapshots: int
    extra_files: tuple[tuple[str, Path], ...]
    gcs_endpoint: str
    metadata_endpoint: str
    problems: tuple[str, ...] = ()
    # How long ``restore`` keeps retrying a bucket that does not answer (0: no retry).
    restore_wait_seconds: float = 60.0

    @property
    def bucket_configured(self) -> bool:
        """True when a bucket name is set; False means every bucket call degrades."""
        return bool(self.bucket)

    @property
    def extra_map(self) -> dict[str, Path]:
        """The extra files as ``name -> absolute path``."""
        return dict(self.extra_files)

    @property
    def spool_dir(self) -> Path:
        """Where SQLite backup copies are written before upload (outside the home)."""
        return self.runtime_dir / SPOOL_DIR_NAME

    @property
    def socket_path(self) -> Path:
        """The Unix socket of the marker service."""
        return self.runtime_dir / SOCKET_NAME

    @property
    def restore_record_path(self) -> Path:
        """Where ``restore`` leaves its outcome for the sync daemon (outside the home)."""
        return self.runtime_dir / RESTORE_RECORD_NAME


def default_runtime_dir() -> Path:
    """``<system temp>/a3-state``."""
    return Path(tempfile.gettempdir()) / RUNTIME_DIR_NAME


def is_inside(path: Path, parent: Path) -> bool:
    """True when ``path`` is ``parent`` or lies below it, after resolving symlinks."""
    try:
        resolved = Path(os.path.realpath(path))
        base = Path(os.path.realpath(parent))
    except (OSError, ValueError):
        return True
    return resolved == base or base in resolved.parents


class _Reader:
    """Reads typed values from a mapping and collects problems instead of raising."""

    def __init__(self, env: Mapping[str, str]) -> None:
        self._env = env
        self.problems: list[str] = []

    def text(self, name: str) -> str:
        value = self._env.get(name, DEFAULTS[name])
        return value.strip() if isinstance(value, str) else DEFAULTS[name]

    def reject(self, name: str, why: str) -> None:
        self.problems.append(f"{name}: {why}; using default {DEFAULTS[name]!r}")

    def number(self, name: str, low: float, high: float) -> float:
        fallback = float(DEFAULTS[name])
        try:
            value = float(self.text(name))
        except ValueError:
            self.reject(name, "not a number")
            return fallback
        if not math.isfinite(value) or not low <= value <= high:
            self.reject(name, f"outside {low:g}..{high:g}")
            return fallback
        return value

    def integer(self, name: str, low: int, high: int) -> int:
        try:
            value = int(self.text(name))
        except ValueError:
            self.reject(name, "not an integer")
            return int(DEFAULTS[name])
        if not low <= value <= high:
            self.reject(name, f"outside {low}..{high}")
            return int(DEFAULTS[name])
        return value

    def endpoint(self, name: str) -> str:
        """The default, or an http URL on a loopback host (tests). Nothing else.

        The access token is sent to the storage endpoint and comes from the
        metadata endpoint, so an arbitrary override could leak or forge it.
        """
        default = DEFAULTS[name]
        raw = self.text(name).rstrip("/")
        if raw == default:
            return default
        try:
            parts = urlsplit(raw)
            usable = parts.scheme == "http" and parts.hostname in LOOPBACK_HOSTS
            usable = usable and parts.port != 0 and not parts.username and not parts.password
            usable = usable and not parts.query and not parts.fragment and parts.path in ("", "/")
        except ValueError:
            usable = False
        if not usable:
            self.reject(name, "only the default or an http loopback URL is accepted")
            return default
        return raw


def _bucket(reader: _Reader) -> str:
    for name in ("A3_STATE_BUCKET", "GCS_BUCKET"):
        raw = reader.text(name)
        if not raw:
            continue
        if raw.startswith("gs://"):
            raw = raw[len("gs://") :].rstrip("/")
        if _BUCKET_NAME.fullmatch(raw) and ".." not in raw:
            return raw
        reader.problems.append(f"{name}: not a bucket name; no bucket is configured")
        return ""
    return ""


def _prefix(reader: _Reader) -> str:
    raw = reader.text("A3_STATE_PREFIX")
    segments = raw.split("/")
    usable = bool(_PREFIX.fullmatch(raw)) and ".." not in raw
    usable = usable and all(segment and segment != "." for segment in segments)
    if not usable:
        reader.reject("A3_STATE_PREFIX", "not a plain object prefix")
        return DEFAULTS["A3_STATE_PREFIX"]
    return raw


def _home(reader: _Reader) -> Path:
    raw = reader.text("HERMES_HOME")
    try:
        home = Path(raw).expanduser() if raw else Path.home() / ".hermes"
        return Path(os.path.abspath(home))
    except (RuntimeError, OSError, ValueError):
        reader.problems.append("HERMES_HOME: cannot be resolved; using a temporary directory")
        return Path(tempfile.gettempdir()) / "a3-state-home"


def _runtime_dir(reader: _Reader, home: Path) -> Path:
    fallback = default_runtime_dir()
    raw = reader.text("A3_STATE_RUNTIME_DIR")
    if not raw:
        candidate = fallback
    else:
        try:
            candidate = Path(os.path.abspath(Path(raw).expanduser()))
        except (RuntimeError, OSError, ValueError):
            reader.problems.append("A3_STATE_RUNTIME_DIR: cannot be resolved; using the default")
            candidate = fallback
    if is_inside(candidate, home):
        if candidate != fallback and not is_inside(fallback, home):
            reader.problems.append(
                "A3_STATE_RUNTIME_DIR: inside HERMES_HOME; using the default outside it"
            )
            return fallback
        reader.problems.append(
            "A3_STATE_RUNTIME_DIR: the default is inside HERMES_HOME; SQLite files are not copied"
        )
    return candidate


def _extra_files(reader: _Reader, home: Path) -> tuple[tuple[str, Path], ...]:
    raw = reader.text("A3_STATE_EXTRA_FILES")
    found: dict[str, Path] = {}
    for position, item in enumerate(part.strip() for part in raw.split(",")):
        if not item:
            continue
        name, separator, location = item.partition("=")
        name, location = name.strip(), location.strip()
        label = f"A3_STATE_EXTRA_FILES: entry {position + 1}"
        if not separator or not EXTRA_NAME.fullmatch(name):
            reader.problems.append(f"{label} is not name=/absolute/path; ignored")
        elif not location.startswith("/") or "\x00" in location:
            reader.problems.append(f"{label} has no absolute path; ignored")
        elif name in found:
            reader.problems.append(f"{label} repeats a name; ignored")
        elif is_inside(Path(location), home):
            reader.problems.append(f"{label} is inside HERMES_HOME; ignored")
        else:
            found[name] = Path(os.path.abspath(location))
    return tuple(sorted(found.items()))


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    """Build settings from ``env`` (default: the process environment). Never raises."""
    reader = _Reader(os.environ if env is None else env)
    home = _home(reader)
    min_interval = reader.number("A3_STATE_MIN_INTERVAL_SECONDS", 0.0, 86400.0)
    max_interval = reader.number("A3_STATE_MAX_INTERVAL_SECONDS", 0.01, 86400.0)
    if max_interval < min_interval:
        reader.problems.append(
            "A3_STATE_MAX_INTERVAL_SECONDS: below A3_STATE_MIN_INTERVAL_SECONDS; raised to it"
        )
        max_interval = min_interval
    return Settings(
        bucket=_bucket(reader),
        prefix=_prefix(reader),
        home=home,
        runtime_dir=_runtime_dir(reader, home),
        poll_seconds=reader.number("A3_STATE_POLL_SECONDS", 0.01, 3600.0),
        min_interval_seconds=min_interval,
        max_interval_seconds=max_interval,
        shutdown_timeout_seconds=reader.number("A3_STATE_SHUTDOWN_TIMEOUT_SECONDS", 0.1, 600.0),
        http_timeout_seconds=reader.number("A3_STATE_HTTP_TIMEOUT_SECONDS", 0.1, 600.0),
        keep_snapshots=reader.integer("A3_STATE_KEEP_SNAPSHOTS", 1, 10_000),
        extra_files=_extra_files(reader, home),
        gcs_endpoint=reader.endpoint("A3_STATE_GCS_ENDPOINT"),
        metadata_endpoint=reader.endpoint("A3_STATE_METADATA_ENDPOINT"),
        restore_wait_seconds=reader.number("A3_STATE_RESTORE_WAIT_SECONDS", 0.0, 3600.0),
        problems=tuple(reader.problems),
    )
