"""Install the synthetic Personalization Profile into the Hermes home.

``seed_profile`` copies ``SOUL.md``, ``memories/USER.md`` and
``memories/MEMORY.md`` from the profile directory into ``HERMES_HOME``, each
one only where the target is absent. A target that exists is left untouched and
reported as kept, so memory that the assistant has learned, or that a restore
brought back, is never overwritten. The function does not try to recognise a
default file written by Hermes: whatever is present stays.

Boot order: restore, then seed, then the Hermes gateway. The seed therefore
runs before Hermes can write its own default ``SOUL.md``.

Each copy is written to a temporary file beside the target, flushed to disk
and then published under the final name with a hard link, which fails when the
name already exists; a writer that appears between the absence check and the
publication therefore wins and its file is kept. On a filesystem without hard
links the publication falls back to ``os.replace`` after a second absence
check.

Nothing here raises to the caller and nothing here logs file content. Standard
library only; no other ``a3_state`` module is imported.
"""

from __future__ import annotations

import os
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

PROFILE_DIR_ENV = "A3_PROFILE_DIR"
PROFILE_FILES: tuple[str, ...] = ("SOUL.md", "memories/USER.md", "memories/MEMORY.md")
DIR_MODE = 0o700
FILE_MODE = 0o600
LOG_KIND = "seed"
# The snapshot policy never uploads a name that ends in ".tmp".
_TEMP_PREFIX = ".a3-seed-"
_TEMP_SUFFIX = ".tmp"


class SeedLogger(Protocol):
    """The part of the structured logger that the seed uses."""

    def emit(self, kind: str, **fields: object) -> None: ...


@dataclass(frozen=True)
class SeedReport:
    """What one seed run did. Paths are relative profile paths, never content."""

    installed: tuple[str, ...] = ()
    kept: tuple[str, ...] = ()
    missing_source: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        """True when every profile file is now present and nothing failed."""
        return not self.missing_source and not self.errors

    def as_dict(self) -> dict[str, object]:
        return {
            "ok": self.ok,
            "installed": list(self.installed),
            "kept": list(self.kept),
            "missing_source": list(self.missing_source),
            "errors": list(self.errors),
        }


def default_profile_dir(env: Mapping[str, str] | None = None) -> Path:
    """The profile directory: ``A3_PROFILE_DIR`` or ``<assignment root>/profile``."""
    source = os.environ if env is None else env
    override = source.get(PROFILE_DIR_ENV, "").strip()
    if override:
        return Path(override).expanduser()
    return Path(__file__).resolve().parents[2] / "profile"


def seed_profile(home: Path, profile_dir: Path, *, logger: SeedLogger | None = None) -> SeedReport:
    """Copy each profile file into ``home`` where it is absent. Never raises."""
    installed: list[str] = []
    kept: list[str] = []
    missing: list[str] = []
    errors: list[str] = []
    try:
        home_path = Path(home)
        source_dir = Path(profile_dir)
        for rel in PROFILE_FILES:
            try:
                outcome = _seed_one(home_path, source_dir, rel)
            except Exception as error:  # report, never fail the boot
                outcome = f"error:{type(error).__name__}"
            if outcome == "installed":
                installed.append(rel)
            elif outcome == "kept":
                kept.append(rel)
            elif outcome == "missing_source":
                missing.append(rel)
            else:
                errors.append(f"{rel}:{outcome.removeprefix('error:')}")
    except Exception as error:  # a bad argument type, for example
        errors.append(f"seed:{type(error).__name__}")
    report = SeedReport(tuple(installed), tuple(kept), tuple(missing), tuple(errors))
    _log(logger, report)
    return report


def _seed_one(home: Path, profile_dir: Path, rel: str) -> str:
    """Return ``installed``, ``kept``, ``missing_source`` or ``error:<code>``."""
    target = home.joinpath(*rel.split("/"))
    if os.path.lexists(target):
        return "kept"
    source = profile_dir.joinpath(*rel.split("/"))
    try:
        if not source.is_file():
            return "missing_source"
        data = source.read_bytes()
    except FileNotFoundError:
        return "missing_source"
    except OSError as error:
        return f"error:source_{type(error).__name__}"
    if not data.strip():
        # An empty persona or memory file is never installed.
        return "error:empty_source"
    _make_dirs(target.parent)
    return _publish(target, data)


def _make_dirs(directory: Path) -> None:
    """Create ``directory`` with mode 0700; directories that exist are not changed."""
    absent: list[Path] = []
    current = directory
    while not current.exists() and current.parent != current:
        absent.append(current)
        current = current.parent
    for path in reversed(absent):
        path.mkdir(mode=DIR_MODE, exist_ok=True)
        os.chmod(path, DIR_MODE)


def _publish(target: Path, data: bytes) -> str:
    """Write ``data`` to a temporary file and publish it as ``target`` if absent."""
    descriptor, temp_name = tempfile.mkstemp(
        prefix=_TEMP_PREFIX, suffix=_TEMP_SUFFIX, dir=str(target.parent)
    )
    try:
        try:
            os.fchmod(descriptor, FILE_MODE)
            view = memoryview(data)
            while view:
                written = os.write(descriptor, view)
                view = view[written:]
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
        try:
            os.link(temp_name, target)
        except FileExistsError:
            return "kept"
        except OSError:
            # No hard links on this filesystem: check again, then rename.
            if os.path.lexists(target):
                return "kept"
            os.replace(temp_name, target)
        _sync_directory(target.parent)
        return "installed"
    finally:
        try:
            os.unlink(temp_name)
        except OSError:
            pass


def _sync_directory(directory: Path) -> None:
    """Flush the directory entry; a platform that cannot do it is not an error."""
    try:
        descriptor = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(descriptor)
    except OSError:
        pass
    finally:
        os.close(descriptor)


def _log(logger: SeedLogger | None, report: SeedReport) -> None:
    if logger is None:
        return
    try:
        logger.emit(
            LOG_KIND,
            event="seed_profile",
            outcome="ok" if report.ok else "degraded",
            installed=len(report.installed),
            kept=len(report.kept),
            missing_source=len(report.missing_source),
            errors=len(report.errors),
            files=list(report.installed),
            problems=list(report.missing_source + report.errors),
        )
    except Exception:  # a broken log stream must not break the boot
        pass
