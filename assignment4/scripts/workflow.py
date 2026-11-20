#!/usr/bin/env python3
"""Development ledger for CSCI 599 Assignment 4.

Standard library only. The tool works from a Git checkout and from a plain copy
of the assignment directory (for example an extracted submission archive).

Commands:
  status     regenerate planning/STATUS.md from milestones.json and the ledger
  check      repository hygiene and ledger integrity; read-only unless --record;
             --staged judges the Git index, which is what the next commit holds;
             --base REVISION also compares the ledger with the commit where HEAD
             and REVISION meet
  trace      requirement -> check -> milestone coverage; read-only
  record     append a prompt, decision, change, note or withdrawal event
  milestone  append a milestone status event
  run        run a command and append its label, exit status and duration

The ledger never stores command arguments, environment variables, standard
output or standard error. Summaries are refused when they are not ASCII or when
they look like a credential, and a file is refused as evidence when the check
would fail it: once pinned, it could be neither fixed nor removed. Every event
names the ledger tips it was written after and is stamped later than them, so a
deleted event leaves a missing predecessor behind and the order of the chain
never depends on the clock alone. A withdrawal event releases one pin of an
earlier event, or one citation of an acceptance report that only replaced
milestone completions pin, for a stated reason, so that a pinned file that
breaks a content rule or holds data that must not stay can be corrected or
removed; the earlier event stays, and the corrected file is recorded again.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import errno
import hashlib
import heapq
import json
import math
import os
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Collection, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePath, PurePosixPath
from typing import IO, Any, TypeGuard

LEDGER_SCHEMA = "a4-ledger/1"
MILESTONE_SCHEMA = "a4-milestones/1"
REPORT_SCHEMA = "a4-check-report/1"
ACCEPTANCE_SCHEMA = "a4-acceptance/1"
# Only records and reports can be evidence. A plan, a status page or a source file
# keeps changing and must never be pinned by a digest.
EVIDENCE_ROOTS = (("planning", "evidence"), ("planning", "decisions"), ("planning", "prompts"))
OUTSIDE_EVIDENCE_ROOTS = "evidence must lie under planning/evidence, planning/decisions or planning/prompts"
IGNORED_EVIDENCE = "evidence is ignored by Git, so a commit would not carry it"
COMPLETE_NEEDS_REPORT = (
    "a completed milestone needs exactly one acceptance report under planning/evidence/ "
    f"(a JSON file with schema {ACCEPTANCE_SCHEMA}) among its evidence"
)
ACCEPTANCE_SHAPE = f"the acceptance report is not a JSON object with schema {ACCEPTANCE_SCHEMA} and a list of checks"

COMMANDS = ("status", "check", "trace", "record", "milestone", "run")
# A withdrawal releases one pin of an earlier event, or one citation of an acceptance
# report; it pins no evidence of its own.
WITHDRAWAL = "withdrawal"
RECORD_KINDS = ("prompt", "decision", "change", "note", WITHDRAWAL)
EVENT_KINDS = (*RECORD_KINDS, "check", "milestone", "run")
MILESTONE_STATES = ("pending", "in_progress", "complete", "blocked")
WITHDRAWAL_SHAPE = (
    "a withdrawal event needs the event id, the path and the SHA-256 digest of the one pin it withdraws, "
    "or the report, the path and the SHA-256 digest of the one citation it withdraws, and no evidence of its own"
)
# A decision record is pinned only by a decision event and a prompt record only by a prompt event.
RECORD_DIRECTORIES = {"decisions": "decision", "prompts": "prompt"}

SUMMARY_LIMIT = 300
# The widest exit status a platform reports; a run label must leave room for it.
WIDEST_EXIT_STATUS = -(2**31)
STAMP_FORMAT = "%Y%m%dT%H%M%S%fZ"
READING_FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"
# The stamp at the start of an event id: fixed width, so text order is time order.
STAMP_LENGTH = len("20261119T070000000000Z")
# The id patterns are applied with fullmatch: "$" alone also matches before a final line feed.
EVENT_NAME = re.compile(r"^(\d{8}T\d{12}Z)-([a-z]+)-([0-9a-f]{10})\.json$", re.ASCII)
EVENT_ID = re.compile(r"\d{8}T\d{12}Z-[a-z]+-[0-9a-f]{10}", re.ASCII)
HEX_64 = re.compile(r"^[0-9a-f]{64}$")
# A full Git object id: SHA-1 or SHA-256.
HEX_COMMIT = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", re.ASCII)
# Files that may sit in the ledger directory without being events.
LEDGER_EXTRAS = frozenset({".gitkeep", ".DS_Store"})
# The ending of the temporary file that an event, the status page or a check report is
# written to before it gets its name. It does not end in .json, so the ledger never reads
# a half-written event, and the assignment's ignore rules keep it out of every commit.
PARTIAL_SUFFIX = ".partial"
LEFTOVER_EVENT = "a temporary file that an interrupted write left behind; it holds no event: delete it"
LEFTOVER_FILE = "a temporary file that an interrupted write left behind: delete it"
# Errors of a hard link that mean the file system has none; the write then renames.
NO_HARD_LINKS = frozenset({errno.EPERM, errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOSYS})
# Errors of an examination of a path that mean that nothing is there: no such entry, or a
# component on the way that is not a directory. Any other error, such as the PermissionError
# of a directory that cannot be searched, is reported, never skipped.
MISSING_PATH = frozenset({errno.ENOENT, errno.ENOTDIR})
UNREADABLE_EVENT = (
    "an interrupted write can leave such a file, and it never counts as a ledger tip: restore it from "
    "the last commit if the commit holds its event, otherwise delete it, as no event names it"
)

# A document that json.loads refuses: malformed, not decodable, or nested too deeply.
JSON_ERRORS = (ValueError, RecursionError)

# Git index modes: regular files, symbolic links and submodules.
FILE_MODES = frozenset({"100644", "100755"})
LINK_MODE = "120000"
SUBMODULE_MODE = "160000"

# Files with these suffixes are binary deliverables or assets. They are exempt
# from the ASCII rule for content and from the text scans.
BINARY_SUFFIXES = frozenset(
    {
        ".db",
        ".docx",
        ".gif",
        ".gz",
        ".ico",
        ".jpeg",
        ".jpg",
        ".mov",
        ".mp4",
        ".parquet",
        ".pdf",
        ".png",
        ".pptx",
        ".sqlite",
        ".ttf",
        ".webp",
        ".whl",
        ".woff",
        ".woff2",
        ".xlsx",
        ".zip",
    }
)

# Two kinds of line may hold a character outside ASCII, the long dash U+2014 and
# nothing else. The first, in any text file (ADR 0010): an attribution comment
# written as the handout prints it, "Adapted from <URL> <long dash> <rationale>".
# The dash is built at run time so that this file stays ASCII.
ATTRIBUTION_DASH = chr(0x2014)
ATTRIBUTION_LINE = re.compile(
    r"(?<![0-9A-Za-z])Adapted from https?://[!-~]+ " + ATTRIBUTION_DASH + r" [!-~][ -~]*$", re.ASCII
)
# The second, only in the deliverable PROCESS_LOG.md at the root of the assignment
# (ADR 0021): an attribution entry of the process-log template, "<path> <long
# dash> <description>", optionally a list item and the path in backticks. The
# path holds a slash or a dot, so that ordinary prose does not match.
PROCESS_LOG_NAME = "PROCESS_LOG.md"
LOG_ATTRIBUTION_LINE = re.compile(
    r"^(?:[-*] |\d+\. )?`?(?=[A-Za-z0-9_.-]*[./])[A-Za-z0-9_./-]+`? " + ATTRIBUTION_DASH + r" [!-~][ -~]*$", re.ASCII
)

# Directories that never hold reviewed content. They are skipped when the
# assignment is not inside a Git work tree; inside one, the ignore rules decide.
SKIP_DIRECTORIES = frozenset(
    {
        ".artifacts",
        ".git",
        ".idea",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".venv",
        ".vscode",
        "__pycache__",
        "build",
        "dist",
        "htmlcov",
        "node_modules",
        "venv",
    }
)

# File names that must never be tracked or shipped, in any letter case: a copy
# made outside Git keeps a name that an ignore rule would have matched only in
# its own case. A direnv file (.envrc) exports values like an environment file.
# Only the placeholder .env.example, spelled exactly so, is exempt: .env.Example
# or .ENV.example is an environment file, which Git with core.ignorecase would
# even let the "!.env.example" ignore line through.
FORBIDDEN_NAMES = (
    ("environment file", re.compile(r"^(?!(?-i:\.env\.example)\Z)\.env(?:rc)?(?:\..+)?$", re.IGNORECASE)),
    ("private key file", re.compile(r".*\.(pem|p12|pfx|key)$", re.IGNORECASE)),
    ("ssh private key", re.compile(r"^id_(rsa|dsa|ecdsa|ed25519)$", re.IGNORECASE)),
    ("oauth or sign-in state", re.compile(r"^(auth|token|tokens|credentials)\.json$", re.IGNORECASE)),
    ("oauth client file", re.compile(r"^client_secret.*\.json$", re.IGNORECASE)),
    ("service account file", re.compile(r"^service[-_]?account.*\.json$", re.IGNORECASE)),
    # A .gitleaksignore file would silence findings of the push gate's scans (ADR 0030).
    ("scanner ignore file", re.compile(r"^\.gitleaksignore$", re.IGNORECASE)),
)

# A guard, not a complete scanner. The history is scanned separately with a
# pinned secret scanner before every push.
SECRET_PATTERNS = (
    ("openai-or-anthropic-style key", re.compile(r"\bsk-(?:proj-|svcacct-|ant-)?[A-Za-z0-9_-]{20,}")),
    ("google api key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("nvidia api key", re.compile(r"\bnvapi-[A-Za-z0-9_-]{20,}")),
    ("tavily api key", re.compile(r"\btvly-[A-Za-z0-9_-]{16,}")),
    ("langsmith api key", re.compile(r"\blsv2_(?:pt|sk)_[A-Za-z0-9_]{20,}")),
    ("github token", re.compile(r"\b(?:gh[oprsu]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})")),
    ("hugging face token", re.compile(r"\bhf_[A-Za-z0-9]{30,}\b")),
    ("slack token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}")),
    ("telegram bot token", re.compile(r"\b\d{8,10}:[A-Za-z0-9_-]{35}\b")),
    ("google oauth client secret", re.compile(r"\bGOCSPX-[A-Za-z0-9_-]{20,}")),
    ("google refresh token", re.compile(r"\b1//[0-9A-Za-z_-]{30,}")),
    ("aws access key id", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("tailscale key", re.compile(r"\btskey-[A-Za-z0-9-]{20,}")),
    ("private key block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    # A template or a masked value is not a credential: the password part is
    # skipped when it starts with "{", "<", "*", "${" or a printf placeholder,
    # "%s" or "%(", when it is one printf verb ("%" and one letter, such as %v)
    # or a Windows variable (%NAME%, letters and underscores), or when it is the
    # word PASSWORD or REDACTED in any case. .gitleaks.toml writes each of these
    # exceptions as an allowlist entry of the scanner's rule, so both agree on
    # templates. A percent-encoded literal password is reported. The user name
    # may be empty.
    # The scheme has at most 32 characters: unbounded, it took time that grows
    # with the square of the length of a run of letters and dots before "://".
    (
        "url with embedded credentials",
        re.compile(
            r"\b[a-z][a-z0-9+.-]{0,31}://[^/\s:@]*:"
            r"(?![{<*]|%s|%\(|\$\{|%[A-Za-z]@|%[A-Za-z_]+%@|(?i:password|redacted)@)[^/\s:@]+@"
        ),
    ),
)
# Text that a pattern can only match when it holds this marker. Without the marker
# the search is skipped, which gives the same answer sooner.
PATTERN_MARKERS = {"url with embedded credentials": "://"}

# Code and configuration must not reach into earlier assignments. Prose in
# Markdown may mention them; executable and configuration files may not.
INDEPENDENCE_PATTERNS = (
    ("path into an earlier assignment", re.compile(r"assignment[123]\b", re.IGNORECASE)),
    ("module of an earlier assignment", re.compile(r"\b(?:import|from)\s+a[123]_[a-z_]+")),
)

REQUIREMENT_ID = re.compile(r"^[A-Z][A-Z0-9]{1,5}-\d{2,3}$", re.ASCII)
CHECK_ID = re.compile(r"^(?:T-[A-Z][A-Z0-9]{1,5}-\d{2,3}|GV-\d{2,3})$", re.ASCII)
MILESTONE_ID = re.compile(r"^M\d{1,2}$", re.ASCII)
EXEMPT_APPLIES = re.compile(r"^not (?:selected|applicable)\b")
ADR_CITATION = re.compile(r"\bADR (\d{4})\b", re.ASCII)
WAIVER_DECISION = re.compile(r"^ADR (\d{4})$", re.ASCII)

ADR_NAME = re.compile(r"^(\d{4})-[a-z0-9]+(?:-[a-z0-9]+)*\.md$", re.ASCII)
# The one records finding about a decision record that a change elsewhere fixes.
NOT_INDEXED = "not linked from the decision index in planning/README.md"
ADR_FIELDS = ("- Captured at (UTC):", "- Status:", "- Milestone:", "- Source:")
ADR_SECTIONS = ("## Context", "## Decision", "## Alternatives", "## Consequences")
ADR_RISKS = ("Grading risk", "Technical risk")
# The Status line of a decision record starts with one of these words. A later
# record changes the state of an earlier one with a header line of its own.
DECISION_STATES = ("proposed", "open", "accepted", "superseded", "rejected")
NO_STATUS = "without a valid status"
STATUS_LINE = re.compile(r"^- Status:[ \t]*([^\s;,.:]*)", re.MULTILINE)
STATUS_MESSAGE = f"the Status line must start with one of: {', '.join(DECISION_STATES)}"
LINK_EFFECT_MESSAGE = (
    "an Accepts or Supersedes line takes effect only in a record whose Status is accepted "
    "and that names earlier records that exist"
)
RECORD_LINK = re.compile(r"^- (Accepts|Supersedes):(.*)$", re.MULTILINE)
LINK_TARGETS = re.compile(r"ADR \d{4}(?:, (?:ADR )?\d{4})*\.?", re.ASCII)
PROMPT_NAME = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{6}Z-[a-z0-9]+(?:-[a-z0-9]+)*\.md$", re.ASCII)
CAPTURED_AT = re.compile(r"^- Captured at \(UTC\): (\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z)$", re.MULTILINE | re.ASCII)
CAPTURED_AT_MESSAGE = "the Captured at (UTC) line must hold one clock reading of the form YYYY-MM-DDTHH:MM:SSZ"
PROMPT_FIELDS = ("- Captured at (UTC):", "- Source:", "- Capture mode:", "- Milestone:")
PROMPT_SECTIONS = ("## Translated request", "## Agent interpretation")

REQUIRED_PATHS = (
    "AGENTS.md",
    "README.md",
    "planning/README.md",
    "planning/milestones.json",
    "scripts/workflow.py",
)


class LedgerError(Exception):
    """A request that the ledger refuses, reported to the user as one line."""


@dataclass(frozen=True)
class Finding:
    """One rule violation at one location."""

    rule: str
    path: str
    message: str

    def as_dict(self) -> dict[str, str]:
        """The finding as it is printed and stored; an unusual path is shown in its ascii() form."""
        return {"rule": self.rule, "path": shown(self.path), "message": self.message}


@dataclass(frozen=True)
class Milestone:
    """A milestone definition from planning/milestones.json."""

    id: str
    title: str
    depends_on: tuple[str, ...]


@dataclass(frozen=True)
class Tree:
    """The files that one check run judges.

    root is the directory that holds them and files lists the candidates below
    it. repository is the assignment directory when the files belong to a Git
    work tree, otherwise None. staged is True when root is an export of the
    index of that repository instead of its working tree. nested lists the
    directories that Git reports as one entry, a nested repository or a
    submodule, whose files no rule can read. unlisted names each directory that
    could not be listed (in a plain copy) or searched, with what went wrong,
    such as "cannot be listed: Permission denied"; no rule can read the files
    inside it either. base is the commit that `check --base` compares the
    ledger with, besides the last commit.
    """

    root: Path
    files: tuple[str, ...]
    repository: Path | None = None
    staged: bool = False
    nested: tuple[str, ...] = ()
    unlisted: tuple[tuple[str, str], ...] = ()
    base: str | None = None


@dataclass(frozen=True)
class IndexEntry:
    """One staged file: its Git mode, its object id and its path below the assignment directory."""

    mode: str
    object_id: str
    path: str


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------


def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 16), b""):
            digest.update(block)
    return digest.hexdigest()


def canonical_json(value: Any) -> bytes:
    """Stable byte form used for seals: sorted keys, no spaces, ASCII only."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def compute_seal(event: dict[str, Any]) -> str:
    body = {name: value for name, value in event.items() if name != "seal"}
    return sha256_bytes(canonical_json(body))


def secret_rule_names(text: str) -> list[str]:
    """Names of the secret patterns that match the text. Never returns the match."""
    return [name for name, pattern in SECRET_PATTERNS if PATTERN_MARKERS.get(name, "") in text and pattern.search(text)]


def forbidden_labels(name: str) -> list[str]:
    """Why a file name must never be tracked or shipped; empty for an ordinary name."""
    return [label for label, pattern in FORBIDDEN_NAMES if pattern.match(name)]


def name_suffix(relative: str) -> str:
    """The suffix of a path's last name: from its last dot, unless that dot starts or ends the name.

    This is how Python 3.12 and 3.13 read PurePath.suffix; Python 3.14 reads a
    name such as "..png" differently, so the tool spells the rule out (ADR 0030).
    """
    name = PurePosixPath(relative).name
    index = name.rfind(".")
    return name[index:] if 0 < index < len(name) - 1 else ""


def is_binary(relative: str) -> bool:
    return name_suffix(relative).lower() in BINARY_SUFFIXES


def plain(text: str) -> str:
    """The text with every non-ASCII character written as a backslash escape."""
    return text.encode("ascii", "backslashreplace").decode("ascii")


def shown(text: str) -> str:
    """The text itself when it is printable ASCII, otherwise its ascii() form."""
    return text if text.isascii() and text.isprintable() else ascii(text)


def storable(text: str) -> str:
    """The text with each byte that is not UTF-8 written as a backslash escape, such as \\xff.

    A Git name that is not valid UTF-8, such as a branch name, reaches the tool
    with each such byte as an unpaired surrogate (see _git), which strict JSON
    refuses. Git refuses a backslash in a reference name, so the escape cannot
    be read as part of the name. Any other unpaired surrogate is written as its
    own escape, such as \\ud800.
    """
    try:
        return text.encode("utf-8", "surrogateescape").decode("utf-8", "backslashreplace")
    except UnicodeEncodeError:
        return text.encode("utf-8", "backslashreplace").decode("utf-8")


def emit(text: str, error: bool = False, end: str = "\n") -> None:
    """Print to standard output, or to standard error, in plain ASCII."""
    print(plain(text), end=end, file=sys.stderr if error else sys.stdout)


def reason_of(error: OSError) -> str:
    """The operating system's reason without the path, which can hold a home directory."""
    return error.strerror or type(error).__name__


def path_of(root: Path, error: OSError) -> str | None:
    """The path an operating system error names, relative to root when it lies inside."""
    if not isinstance(error.filename, str | bytes | os.PathLike):
        return None
    path = Path(os.fsdecode(error.filename)).absolute()
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def read_json_object(path: Path) -> dict[str, Any] | None:
    """The JSON object in an ASCII file; None when it is missing, unreadable, not ASCII or not an object."""
    try:
        value = json.loads(path.read_bytes().decode("ascii"))
    except (OSError, *JSON_ERRORS):
        return None
    return value if isinstance(value, dict) else None


class StrictJsonError(ValueError):
    """A document that json.loads accepts but a strict JSON reader refuses or reads differently:
    NaN or Infinity, a repeated key, a number that overflows to infinity, or an unpaired surrogate."""


def _refuse_constant(_name: str) -> Any:
    raise StrictJsonError("NaN and Infinity are not JSON numbers")


def _object_without_repeats(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    if len({key for key, _value in pairs}) != len(pairs):
        raise StrictJsonError("an object repeats a key")
    return dict(pairs)


def _overflows(text: str) -> bool:
    """True for a number that a reader of double-precision numbers reads as infinity."""
    return math.isinf(float(text))


def _finite_float(text: str) -> float:
    if _overflows(text):
        raise StrictJsonError("a number overflows to infinity")
    return float(text)


def _finite_integer(text: str) -> int:
    if _overflows(text):
        raise StrictJsonError("a number overflows to infinity")
    return int(text)


def _holds_unpaired_surrogate(value: Any) -> bool:
    """True when a string or a key anywhere in a parsed document holds half of a surrogate pair."""
    waiting = [value]
    while waiting:
        item = waiting.pop()
        if isinstance(item, str):
            try:
                item.encode("utf-8")
            except UnicodeEncodeError:
                return True
        elif isinstance(item, dict):
            waiting.extend(item)
            waiting.extend(item.values())
        elif isinstance(item, list):
            waiting.extend(item)
    return False


def strict_json(text: str) -> Any:
    """The value of a JSON document that every conforming reader reads the same way.

    json.loads also accepts NaN, Infinity and -Infinity, which are not JSON; keeps
    the last of two equal keys, where other readers keep the first or refuse;
    reads a number too large for a double, such as 1e400, as infinity, where
    other readers keep it or refuse; and accepts an escaped half of a surrogate
    pair, such as a lone \\ud800, which other readers refuse or replace.
    """
    value = json.loads(
        text,
        parse_constant=_refuse_constant,
        parse_float=_finite_float,
        parse_int=_finite_integer,
        object_pairs_hook=_object_without_repeats,
    )
    if _holds_unpaired_surrogate(value):
        raise StrictJsonError("a string or a key holds an unpaired surrogate")
    return value


def json_document(value: dict[str, Any], what: str) -> bytes:
    """The bytes the tool writes for an event or a check report: indented JSON with sorted keys, in ASCII.

    Refused before anything is written when the check's strict JSON rule would
    refuse the document, so the tool never writes a file that its own check fails.
    """
    text = json.dumps(value, indent=2, sort_keys=True, ensure_ascii=True) + "\n"
    try:
        strict_json(text)
    except StrictJsonError as error:
        raise LedgerError(f"the {what} would not be valid JSON ({error}), so it was not written") from error
    return text.encode("ascii")


def _temporary_for(target: Path) -> Path:
    """A fresh name next to target for the temporary file of a write; it never ends in .json."""
    return target.with_name(f".{target.name}.{secrets.token_hex(6)}{PARTIAL_SUFFIX}")


def _write_synced(path: Path, data: bytes) -> None:
    """Create path, which must not exist yet, holding data flushed and synced to the disk."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(path, flags, 0o666), "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())


def _sync_directory(directory: Path) -> None:
    """Make a name that was just created or replaced in directory durable, where the file system allows it."""
    with contextlib.suppress(OSError):
        descriptor = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def write_new_file(target: Path, data: bytes) -> None:
    """Create target with data; FileExistsError when the name exists, which is never overwritten.

    The data is written to a temporary file in the same directory, flushed and
    synced, and then linked to its name, so the name never holds partial content:
    an interrupted write leaves at most the temporary file, whose name ends in
    PARTIAL_SUFFIX. Where the file system has no hard links, the temporary file
    is renamed instead, after a check that the name is free.
    """
    temporary = _temporary_for(target)
    try:
        _write_synced(temporary, data)
        try:
            os.link(temporary, target)
        except FileExistsError:
            raise
        except OSError as error:
            if error.errno not in NO_HARD_LINKS:
                raise
            if target.exists(follow_symlinks=False):
                raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), str(target)) from error
            temporary.rename(target)
    finally:
        # Once the name exists, nothing may fail the write; a leftover is reported by the check.
        with contextlib.suppress(OSError):
            temporary.unlink()
    _sync_directory(target.parent)


def replace_file(target: Path, data: bytes) -> None:
    """Give target the content data in one step, so that a reader finds the old content or the new, never a part.

    The data is written to a temporary file in the same directory, synced and
    renamed over target. A failure leaves target as it was and no temporary file
    behind, and its error names target, not the temporary file.
    """
    temporary = _temporary_for(target)
    try:
        _write_synced(temporary, data)
        temporary.replace(target)
    except OSError as error:
        if error.errno is None:
            raise
        raise OSError(error.errno, error.strerror, str(target)) from error
    finally:
        with contextlib.suppress(OSError):
            temporary.unlink()
    _sync_directory(target.parent)


def is_digest_entry(entry: object) -> TypeGuard[dict[str, str]]:
    """True for an object that holds exactly a relative path that stays inside and a SHA-256 digest."""
    if not isinstance(entry, dict) or set(entry) != {"path", "sha256"}:
        return False
    path, digest = entry["path"], entry["sha256"]
    if not isinstance(path, str) or not isinstance(digest, str) or not HEX_64.fullmatch(digest):
        return False
    return not PurePosixPath(path).is_absolute() and ".." not in PurePosixPath(path).parts


def digest_problem(root: Path, relative: str, digest: object) -> str | None:
    """How a file differs from its recorded digest: a phrase that follows "file", or None when it matches."""
    target = root / relative
    if not target.is_file():
        return "is missing"
    try:
        actual = sha256_file(target)
    except OSError:
        return "cannot be read"
    return None if actual == digest else "changed after it was recorded"


def _row_cells(line: str) -> list[str] | None:
    """Cells of one Markdown table row, or None when the line is not a table row."""
    stripped = line.strip()
    if not stripped.startswith("|") or not stripped.endswith("|"):
        return None
    return [cell.strip() for cell in re.split(r"(?<!\\)\|", stripped[1:-1])]


def tables(text: str) -> list[list[list[str]]]:
    """Every Markdown table as its rows of cells, header row first, without the separator rows."""
    found: list[list[list[str]]] = []
    current: list[list[str]] = []
    for line in [*text.splitlines(), ""]:
        cells = _row_cells(line)
        if cells is None:
            if current:
                found.append(current)
            current = []
        elif not all(re.fullmatch(r":?-{3,}:?", cell) for cell in cells):
            current.append(cells)
    return found


def table_rows(text: str) -> list[list[str]]:
    """Cells of every Markdown table row, without the separator rows."""
    return [cells for table in tables(text) for cells in table]


def split_ids(cell: str) -> list[str]:
    return [part.strip() for part in cell.split(",") if part.strip()]


# --------------------------------------------------------------------------
# Git, optional
# --------------------------------------------------------------------------


def _run_git(
    root: Path,
    *arguments: str,
    index: Path | None = None,
    data: bytes | None = None,
    untranslated: bool = False,
) -> subprocess.CompletedProcess[bytes] | None:
    """A finished Git query, or None when Git cannot be run.

    Every query is read-only for the repository. --no-optional-locks keeps a
    status query from refreshing the index file as a side effect; a query that
    refreshes it regardless is pointed at a private copy through index. data is
    the query's standard input. untranslated runs Git in the C locale, for a
    query whose warnings are read (ADR 0030).
    """
    environment: dict[str, str] | None = None
    if index or untranslated:
        environment = dict(os.environ)
        if index:
            environment["GIT_INDEX_FILE"] = str(index)
        if untranslated:
            environment.update({"LC_ALL": "C", "LANGUAGE": ""})
    try:
        return subprocess.run(
            ["git", "--no-optional-locks", "-C", str(root), *arguments],
            input=data,
            capture_output=True,
            check=False,
            timeout=60,
            env=environment,
        )
    except (OSError, subprocess.SubprocessError):
        return None


def _git(root: Path, *arguments: str, index: Path | None = None) -> str | None:
    """Output of a Git query, or None when Git, the work tree or the queried object is missing.

    File names that are not UTF-8 survive as surrogate escapes, so they can
    still be opened and are still reported.
    """
    completed = _run_git(root, *arguments, index=index)
    if completed is None or completed.returncode != 0:
        return None
    return completed.stdout.decode("utf-8", errors="surrogateescape")


def in_git_work_tree(root: Path) -> bool:
    answer = _git(root, "rev-parse", "--is-inside-work-tree")
    return answer is not None and answer.strip() == "true"


def git_ignores(root: Path, relative: str) -> bool:
    """True when an ignore rule of the work tree matches the path, tracked or not."""
    completed = _run_git(root, "check-ignore", "-q", "--no-index", "--", relative)
    return completed is not None and completed.returncode == 0


def git_ignored(root: Path, paths: Collection[str]) -> set[str]:
    """The paths that an ignore rule of the work tree matches, tracked or not, asked in one query.

    Empty outside a Git work tree, where no ignore rule applies.
    """
    if not paths or not in_git_work_tree(root):
        return set()
    query = "".join(f"{path}\0" for path in sorted(paths)).encode("utf-8", errors="surrogateescape")
    completed = _run_git(root, "check-ignore", "--no-index", "-z", "--stdin", data=query)
    if completed is None or completed.returncode not in (0, 1):
        return {path for path in paths if git_ignores(root, path)}  # a Git that cannot read a list
    return {name for name in completed.stdout.decode("utf-8", errors="surrogateescape").split("\0") if name}


def git_state(root: Path) -> dict[str, Any]:
    """Branch, revision and dirty flag of the assignment directory; nulls outside Git.

    A branch name that is not valid UTF-8 is stored with each such byte written
    as a backslash escape (see storable), so that the event or the check report
    that holds it passes the check's strict JSON rule.
    """
    if not in_git_work_tree(root):
        return {"branch": None, "revision": None, "dirty": None}
    branch = _git(root, "rev-parse", "--abbrev-ref", "HEAD")
    revision = _git(root, "rev-parse", "HEAD")
    status = _git(root, "status", "--porcelain", "--", ".")
    return {
        "branch": storable(branch.strip()) if branch else None,
        "revision": revision.strip() if revision else None,
        "dirty": bool(status.strip()) if status is not None else None,
    }


def _entry_mode(path: Path) -> int | None:
    """The mode of the entry at path itself, a symbolic link not followed; None when nothing is there.

    Only a missing path (ENOENT or ENOTDIR) gives None. Every other error is
    raised, such as the PermissionError of a directory on the way that cannot
    be searched: its names can be listed, but the entries behind them cannot be
    examined. os.lstat raises that error on every supported Python, whereas
    Path.is_file() and Path.is_symlink() answer False for it from 3.14 on.
    """
    try:
        return os.lstat(path).st_mode
    except OSError as error:
        if error.errno in MISSING_PATH:
            return None
        raise


def _is_candidate(path: Path) -> bool:
    """True for a regular file and for a symbolic link, whatever the link points at; False when nothing is there.

    An OSError means that the entry cannot be examined, as _entry_mode says.
    """
    mode = _entry_mode(path)
    return mode is not None and (stat.S_ISLNK(mode) or stat.S_ISREG(mode))


def _unsearchable(root: Path, relative: str) -> str:
    """The first directory on the way to a path whose entries cannot be examined, relative to root."""
    parts = PurePosixPath(relative).parts
    for depth in range(len(parts)):
        try:
            os.lstat(root.joinpath(*parts[: depth + 1]))
        except OSError:
            return "/".join(parts[:depth]) or "."
    return "/".join(parts[:-1]) or "."


def _gitlinks(root: Path, names: Collection[str]) -> set[str]:
    """The names that the index holds as a gitlink, the entry of a submodule; all of them when Git cannot tell."""
    if not names:
        return set()
    listing = _git(root, "--literal-pathspecs", "ls-files", "-s", "-z", "--", *sorted(names))
    if listing is None:
        return set(names)
    links: set[str] = set()
    for record in filter(None, listing.split("\0")):
        details, _tab, path = record.partition("\t")
        if details.split(" ")[0] == SUBMODULE_MODE:
            links.add(path)
    return links & set(names)


def _git_candidates(root: Path, listing: str) -> tuple[list[str], list[str], list[tuple[str, str]]]:
    """The candidates, the nested directories and the unsearchable directories of a `git ls-files` listing.

    Git lists a nested repository that it does not track as its directory with
    a final slash, and a submodule as its gitlink. A tracked file whose working
    copy became a directory is listed by its tracked name. When that directory
    is a plain one, Git lists the files inside it one by one, so they are judged
    like any other file; when it holds a .git entry, a directory or a file at
    its top, it is a nested repository, and Git lists none of its files. An
    entry that cannot be examined names the directory that cannot be searched;
    only a missing path, such as a tracked file deleted from the working tree,
    is skipped.
    """
    files: set[str] = set()
    directories: set[str] = set()
    unsearchable: dict[str, str] = {}
    entries = [name for name in listing.split("\0") if name]
    whole = {name.rstrip("/") for name in entries if name.endswith("/")}
    for name in sorted({name.rstrip("/") for name in entries}):
        try:
            mode = _entry_mode(root / name)
        except OSError as error:
            unsearchable.setdefault(_unsearchable(root, name), f"cannot be searched: {reason_of(error)}")
            continue
        if mode is not None and (stat.S_ISLNK(mode) or stat.S_ISREG(mode)):
            files.add(name)
        elif mode is not None and stat.S_ISDIR(mode):
            directories.add(name)
    replaced = directories - whole
    links = _gitlinks(root, replaced)
    nested = (directories & whole) | links
    for name in sorted(replaced - links):
        try:
            if _entry_mode(root / name / ".git") is not None:
                nested.add(name)
        except OSError as error:
            unsearchable.setdefault(name, f"cannot be searched: {reason_of(error)}")
    return sorted(files), sorted(nested), sorted(unsearchable.items())


# git ls-files only warns about an untracked directory that it cannot open and lists nothing inside it.
GIT_UNOPENED_DIRECTORY = re.compile(r"warning: could not open directory '(?P<path>.+?)/?': (?P<reason>.+)")


def _unopened_directories(root: Path, stderr: bytes) -> list[tuple[str, str]]:
    """The directories that a `git ls-files` query warned it could not open, each with what went wrong.

    Git names each directory relative to the top of the work tree, so the path
    of the assignment inside the repository is removed. A directory whose own
    entry cannot be examined is named by its parent, which cannot be searched;
    otherwise the directory itself cannot be listed. When Git warned about more
    directories than the lines show, for example because a name holds a line
    feed, the assignment itself is named, so the check still fails (ADR 0030).
    """
    text = stderr.decode("utf-8", errors="surrogateescape")
    prefix = (_git(root, "rev-parse", "--show-prefix") or "").strip()
    found: list[tuple[str, str]] = []
    parsed = 0
    for line in text.split("\n"):
        match = GIT_UNOPENED_DIRECTORY.fullmatch(line.strip())
        if not match:
            continue
        parsed += 1
        path = match.group("path").rstrip("/")
        if prefix and path.startswith(prefix):
            path = path[len(prefix) :]
        relative = path.strip("/") or "."
        try:
            os.lstat(root / relative)
        except OSError as error:
            if error.errno in MISSING_PATH:
                continue
            parent = PurePosixPath(relative).parent.as_posix()
            found.append((parent if parent not in ("", ".") else ".", f"cannot be searched: {reason_of(error)}"))
            continue
        found.append((relative, f"cannot be listed: {match.group('reason')}"))
    if text.count("could not open directory '") > parsed:
        found.append((".", "cannot be listed: Git could not open a directory whose name the check cannot read"))
    return found


def candidate_files(root: Path, in_git: bool) -> tuple[list[str], list[str], list[tuple[str, str]]]:
    """Reviewed files as POSIX paths relative to the assignment directory, the directories Git lists
    whole, and the directories that cannot be listed or searched, each with what went wrong.

    Inside Git: tracked files plus untracked files that are not ignored. Git
    lists a nested repository or a submodule as one entry for its directory;
    those directories come second, because no rule can read the files inside.
    Outside Git: every file except those under SKIP_DIRECTORIES. A directory
    that cannot be listed, or whose entries cannot be examined because it
    cannot be searched, comes third instead of being skipped in silence or
    ending the check; only an entry that is gone by the time it is examined
    is skipped. Symbolic links are listed too, dangling ones and links to
    directories included, so that the rule against links sees every one of them.
    """
    if in_git:
        completed = _run_git(
            root, "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", ".", untranslated=True
        )
        if completed is not None and completed.returncode == 0:
            found_in_git, nested, unsearchable = _git_candidates(
                root, completed.stdout.decode("utf-8", errors="surrogateescape")
            )
            # An untracked directory that Git cannot open is only a warning, and nothing inside it is listed.
            # A directory already named, or one inside it, is named once.
            known = {path for path, _why in unsearchable}
            for unopened, why in _unopened_directories(root, completed.stderr):
                if any(unopened == path or unopened.startswith(path.rstrip("/") + "/") for path in known):
                    continue
                known.add(unopened)
                unsearchable.append((unopened, why))
            return found_in_git, nested, unsearchable
    found: list[str] = []
    unlisted: dict[str, str] = {}

    def cannot_list(error: OSError) -> None:
        unlisted.setdefault(path_of(root, error) or ".", f"cannot be listed: {reason_of(error)}")

    for directory, subdirectories, names in root.walk(on_error=cannot_list):
        subdirectories[:] = [name for name in subdirectories if name not in SKIP_DIRECTORIES]
        problem: str | None = None
        # The subdirectories are examined too, so that a directory that holds nothing else is also found.
        for name in subdirectories:
            try:
                _entry_mode(directory / name)
            except OSError as error:
                problem = problem or f"cannot be searched: {reason_of(error)}"
        for name in names:
            path = directory / name
            if name == ".DS_Store" or path.suffix == ".pyc":
                continue
            try:
                candidate = _is_candidate(path)
            except OSError as error:
                problem = problem or f"cannot be searched: {reason_of(error)}"
                continue
            if candidate:
                found.append(path.relative_to(root).as_posix())
        if problem is not None:
            # Its names were listed, but its entries cannot be examined; nor can its subdirectories.
            unlisted.setdefault(directory.relative_to(root).as_posix(), problem)
            subdirectories.clear()
    return sorted(found), [], sorted(unlisted.items())


def working_tree(root: Path, base: str | None = None) -> Tree:
    """The assignment directory as it is on disk; base is the commit that `check --base` names, if any."""
    in_git = in_git_work_tree(root)
    files, nested, unlisted = candidate_files(root, in_git)
    repository = root if in_git else None
    return Tree(root, tuple(files), repository, nested=tuple(nested), unlisted=tuple(unlisted), base=base)


def index_entries(root: Path) -> list[IndexEntry]:
    """Every entry of the Git index below the assignment directory, with paths relative to it."""
    listing = _git(root, "ls-files", "-s", "-z", "--cached", "--", ".")
    if listing is None:
        raise LedgerError("the index cannot be listed; --staged needs a Git work tree")
    entries: list[IndexEntry] = []
    for record in filter(None, listing.split("\0")):
        details, _tab, path = record.partition("\t")
        fields = details.split(" ")
        if len(fields) != 3 or not path:
            raise LedgerError("the index listing cannot be read")
        mode, object_id, stage = fields
        if stage != "0":
            raise LedgerError(f"the index holds an unmerged entry; finish the merge first: {path}")
        if mode == SUBMODULE_MODE:
            raise LedgerError(f"the index holds a submodule entry, which --staged cannot check: {path}")
        if mode not in FILE_MODES and mode != LINK_MODE:
            raise LedgerError(f"the index holds an entry with the unsupported mode {mode}: {path}")
        entries.append(IndexEntry(mode, object_id, path))
    return entries


class BlobReader:
    """Contents of Git blobs, served by one `git cat-file --batch` process."""

    def __init__(self, root: Path) -> None:
        self._process = subprocess.Popen(
            ["git", "--no-optional-locks", "-C", str(root), "cat-file", "--batch"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )

    def __enter__(self) -> BlobReader:
        return self

    def __exit__(self, *_details: object) -> None:
        self._process.__exit__(None, None, None)  # closes the pipes and waits for Git

    def _request(self, object_id: str) -> tuple[IO[bytes], int]:
        """Ask for one blob; return the stream, positioned at its content, and the content size."""
        stdin, stdout = self._process.stdin, self._process.stdout
        if stdin is None or stdout is None:
            raise LedgerError("git cat-file could not be started")
        stdin.write(object_id.encode("ascii") + b"\n")
        stdin.flush()
        header = stdout.readline().split()
        if len(header) != 3 or header[1] != b"blob" or not header[2].isdigit():
            raise LedgerError(f"the staged content cannot be read: object {object_id}")
        return stdout, int(header[2])

    def read(self, object_id: str) -> bytes:
        """The whole content of a small blob, such as the target of a symbolic link."""
        stdout, size = self._request(object_id)
        return stdout.read(size + 1)[:size]  # one line feed follows every object

    def copy(self, object_id: str, destination: Path) -> None:
        """Write a blob into a new file block by block, so that a large deliverable is never held in memory."""
        stdout, remaining = self._request(object_id)
        with destination.open("xb") as handle:
            while remaining:
                block = stdout.read(min(remaining, 1 << 20))
                if not block:
                    raise LedgerError(f"the staged content ended early: object {object_id}")
                handle.write(block)
                remaining -= len(block)
        stdout.read(1)  # one line feed follows every object


def export_conflict(entries: Sequence[IndexEntry]) -> str | None:
    """Why the staged paths cannot all be written apart on every file system, or None.

    The export goes to the local file system, which may ignore letter case:
    there, two paths that differ only in case would overwrite each other, and a
    staged link whose path matches a staged directory would lead the files of
    that directory out of the export. Either is refused on every system, so the
    verdict does not depend on where the check runs.
    """
    spelled: dict[str, str] = {}
    for entry in entries:
        parts = PurePosixPath(entry.path).parts
        for depth in range(1, len(parts) + 1):
            prefix = "/".join(parts[:depth])
            earlier = spelled.setdefault(prefix.casefold(), prefix)
            if earlier != prefix:
                return f"the index holds paths that differ only in letter case: {shown(earlier)} and {shown(prefix)}"
    files = {entry.path.casefold(): entry.path for entry in entries}
    for entry in entries:
        parts = PurePosixPath(entry.path).parts
        for depth in range(1, len(parts)):
            above = files.get("/".join(parts[:depth]).casefold())
            if above is not None:
                return f"the index holds {shown(above)} both as a file and as a directory"
    return None


def export_index(root: Path, target: Path) -> list[str]:
    """Write the index of the assignment directory into target and return the exported paths.

    The export is what the next commit will hold for this directory: every
    staged file with its staged bytes and every staged symbolic link as a link.
    Files are written before links and never over an existing file, so nothing
    is written outside target. Nothing is written into the repository.
    """
    entries = index_entries(root)
    conflict = export_conflict(entries)
    if conflict:
        raise LedgerError(f"{conflict}, which --staged cannot export faithfully")
    with BlobReader(root) as blobs:
        for entry in sorted(entries, key=lambda item: item.mode == LINK_MODE):
            destination = target / entry.path
            destination.parent.mkdir(parents=True, exist_ok=True)
            if entry.mode == LINK_MODE:
                destination.symlink_to(os.fsdecode(blobs.read(entry.object_id)))
            else:
                blobs.copy(entry.object_id, destination)
    return sorted(entry.path for entry in entries)


def staged_tree(root: Path, target: Path, base: str | None = None) -> Tree:
    """The index of the assignment directory, exported into target, as the tree a check judges."""
    return Tree(target, tuple(export_index(root, target)), repository=root, staged=True, base=base)


# --------------------------------------------------------------------------
# Ledger
# --------------------------------------------------------------------------


def events_directory(root: Path) -> Path:
    return root / "planning" / "events"


def validate_summary(summary: str) -> str:
    cleaned = " ".join(summary.split())
    if not cleaned:
        raise LedgerError("the summary is empty")
    if not cleaned.isascii():
        raise LedgerError("the summary is not ASCII; translate or transliterate it first")
    if len(cleaned) > SUMMARY_LIMIT:
        raise LedgerError(f"the summary is longer than {SUMMARY_LIMIT} characters")
    matched = secret_rule_names(cleaned)
    if matched:
        raise LedgerError(f"the summary looks like a credential ({', '.join(matched)})")
    return cleaned


def _spelled_as_listed(root: Path, relative: PurePath) -> bool:
    """True when every component of the path is spelled exactly as its directory lists it.

    A file system that ignores case would otherwise let an event pin a spelling
    that does not exist in a clean export on a case-sensitive volume.
    """
    current = root
    for part in relative.parts:
        try:
            if part not in {child.name for child in current.iterdir()}:
                return False
        except OSError:
            return False
        current = current / part
    return True


def _root_refusal(relative: PurePath) -> str | None:
    """Why a path cannot be evidence by where it lies, judged from the path alone."""
    if relative.parts[:2] == ("planning", "events"):
        return "an event cannot be evidence for another event"
    if relative.parts[:2] not in EVIDENCE_ROOTS or len(relative.parts) < 3:
        return OUTSIDE_EVIDENCE_ROOTS
    return None


def _link_refusal(root: Path, relative: PurePath) -> str | None:
    """A refusal when the path, or a directory on the way to it, is a symbolic link."""
    for depth in range(1, len(relative.parts) + 1):
        if root.joinpath(*relative.parts[:depth]).is_symlink():
            return "evidence is a symbolic link or lies under one"
    return None


def _name_refusal(root: Path, relative: PurePath) -> str | None:
    """Why an existing file cannot be evidence by how its path is spelled or named."""
    if not _spelled_as_listed(root, relative):
        return "evidence path is not spelled as the directory lists it"
    skipped = [part for part in relative.parts[:-1] if part in SKIP_DIRECTORIES]
    if skipped:
        return f"evidence lies under {skipped[0]}/, a directory that is never reviewed or shipped"
    labels = forbidden_labels(relative.name)
    if labels:
        return f"evidence has a forbidden file name ({labels[0]})"
    return None


def _evidence_refusal(root: Path, relative: PurePath) -> str | None:
    """Why an existing file inside the assignment directory cannot be evidence, or None when it can.

    Evidence is pinned by its digest for good, so a file that a commit would not
    carry, or that must never be committed, is refused before it is recorded.
    """
    refusal = _root_refusal(relative) or _link_refusal(root, relative) or _name_refusal(root, relative)
    if refusal is None and in_git_work_tree(root) and git_ignores(root, relative.as_posix()):
        return IGNORED_EVIDENCE
    return refusal


def record_kind(relative: PurePath) -> str | None:
    """The kind of event that may pin a decision or a prompt record, or None for any other file."""
    if len(relative.parts) == 3 and relative.parts[0] == "planning" and relative.suffix == ".md":
        return RECORD_DIRECTORIES.get(relative.parts[1])
    return None


def _number_used_twice(number: str, other: str) -> str:
    return f"decision number {number} is also used by {other}"


def _number_clash(root: Path, path: PurePosixPath) -> str | None:
    """The records finding of a decision record whose number another decision record uses, whichever sorts first."""
    match = ADR_NAME.fullmatch(path.name) if path.parts[:2] == ("planning", "decisions") else None
    if match is None:
        return None
    others = [
        other.name
        for other in _markdown_files(root / "planning" / "decisions")
        if other.name != path.name and (found := ADR_NAME.fullmatch(other.name)) and found.group(1) == match.group(1)
    ]
    return _number_used_twice(match.group(1), others[0]) if others else None


def content_problems(root: Path, relative: str) -> list[tuple[str, str]]:
    """What the content rules of the check report about one file, as (rule, message) pairs.

    The rules are the check's own: ascii (with its two exempt kinds of line),
    secrets, json and, for a decision or prompt record, records. A record's link
    from the decision index is left out: a change to planning/README.md fixes it.
    A decision number that another record uses is reported whichever of the two
    names sorts first, although the check names only the later one: either way
    the check fails once both are there.
    """
    tree = Tree(root, (relative,))
    findings = [*rule_ascii(tree), *rule_secrets(tree), *rule_json(tree)]
    path = PurePosixPath(relative)
    if record_kind(path) is not None:
        clash = _number_clash(root, path)
        findings += [Finding("records", relative, clash)] if clash else []
        findings += [
            item
            for item in rule_records(tree)
            if item.path == relative and item.message != NOT_INDEXED and not item.message.startswith("decision number ")
        ]
    return [(item.rule, item.message) for item in findings]


def citation_problems(root: Path, relative: str) -> list[str]:
    """Why the files that an acceptance report cites break the rules a completion applies to them.

    Empty for a file that is not an acceptance report. Each file that a passed
    check cites must lie under planning/evidence/ apart from the report, meet
    every rule that `record --evidence` applies, pass the content rules and
    match its digest, as acceptance_problems requires of a completion.
    """
    if not is_acceptance_report(root, relative):
        return []
    checks = (read_json_object(root / relative) or {}).get("checks")
    passed = [
        entry
        for entry in (checks if isinstance(checks, list) else [])
        if isinstance(entry, dict) and entry.get("status") == "pass" and isinstance(entry.get("evidence"), list)
    ]
    cited = {item["path"] for item in _report_citations(root, relative)}
    citations = _Citations(git_ignored(root, cited), {})
    problems: list[str] = []
    for entry in passed:
        for item in entry["evidence"]:
            problem = _pass_evidence_problem(root, relative, item, citations)
            if problem:
                problems.append(f"check {shown(str(entry.get('id')))} {problem}")
    return problems


def _content_phrase(problems: Sequence[tuple[str, str]]) -> str:
    return "; ".join(f"{rule}: {message}" for rule, message in problems)


def _kind_refusal(relative: PurePath, kind: str) -> str | None:
    """A refusal when the path is a decision or a prompt record and the event is of another kind."""
    owner = record_kind(relative)
    if owner is None or owner == kind:
        return None
    return f"a {owner} record is pinned only by a {owner} event, not by a {kind} event"


def evidence_entry(root: Path, raw: str, kind: str, citations: bool = True) -> dict[str, str]:
    """A path and SHA-256 pair for a file inside the assignment directory that an event of this kind may pin.

    A file is refused when the check would fail it: fixed after it is pinned, it
    no longer matches its digest, and removed, it is missing. A decision record
    is pinned only by a decision event and a prompt record only by a prompt
    event. An acceptance report is refused while a file it cites breaks the
    rules that a completion applies; citations is False only where the
    completion itself judges them next and names every gap.
    """
    candidate = Path(raw)
    resolved = (candidate if candidate.is_absolute() else root / candidate).resolve()
    try:
        relative = resolved.relative_to(root.resolve())
    except ValueError as error:
        raise LedgerError(f"evidence is outside the assignment directory: {raw}") from error
    if not resolved.is_file():
        raise LedgerError(f"evidence file does not exist: {raw}")
    refusal = _evidence_refusal(root, relative) or _kind_refusal(PurePosixPath(relative.as_posix()), kind)
    if refusal:
        raise LedgerError(f"{refusal}: {raw}")
    problems = content_problems(root, relative.as_posix())
    if problems:
        raise LedgerError(f"evidence would fail the check ({_content_phrase(problems)}); fix it first: {raw}")
    cited = citation_problems(root, relative.as_posix()) if citations else []
    if cited:
        joined = "; ".join(cited)
        raise LedgerError(
            f"evidence is an acceptance report whose citations would fail ({joined}); fix it first: {raw}"
        )
    return {"path": relative.as_posix(), "sha256": sha256_file(resolved)}


def _unique_entries(entries: Iterable[dict[str, str]]) -> list[dict[str, str]]:
    """Evidence entries with each path once, in the order first given."""
    unique: dict[str, dict[str, str]] = {}
    for entry in entries:
        unique.setdefault(entry["path"], entry)
    return list(unique.values())


def load_events(root: Path) -> list[tuple[str, dict[str, Any] | None]]:
    """Every event file in name order with its parsed object, or None when unreadable."""
    directory = events_directory(root)
    if not directory.is_dir():
        return []
    return [(path.name, read_json_object(path)) for path in sorted(directory.glob("*.json"))]


def _predecessors(event: dict[str, Any] | None) -> list[str]:
    """The well-formed event ids that an event names in its previous field."""
    previous = event.get("previous") if event else None
    if not isinstance(previous, list):
        return []
    return [item for item in previous if isinstance(item, str) and EVENT_ID.fullmatch(item)]


def ledger_tips(root: Path) -> list[str]:
    """Sorted ids of the events that no other event names as a predecessor.

    A new event names all of them, so two branches that grew apart are joined
    by the first event written after their merge. A file that holds no readable
    event, such as one an interrupted write left empty, is never a tip: an event
    that named it would keep the damage in the chain for good.
    """
    return _tips(load_events(root))


def _tips(events: Sequence[tuple[str, dict[str, Any] | None]]) -> list[str]:
    """Sorted ids of the readable events that no event names as a predecessor."""
    named = {identifier for _name, event in events for identifier in _predecessors(event)}
    present = {name.removesuffix(".json") for name, event in events if event is not None and EVENT_NAME.fullmatch(name)}
    return sorted(present - named)


def _readable(events: Sequence[tuple[str, dict[str, Any] | None]]) -> dict[str, dict[str, Any]]:
    """Every event that could be read, by the id that its file name carries."""
    return {name.removesuffix(".json"): event for name, event in events if event is not None}


def _ancestors(events: dict[str, dict[str, Any]], start: Iterable[str]) -> set[str]:
    """The ids in start and every id that they reach through the previous fields of the events."""
    reached: set[str] = set()
    waiting = list(start)
    while waiting:
        identifier = waiting.pop()
        if identifier not in reached:
            reached.add(identifier)
            waiting.extend(_predecessors(events.get(identifier)))
    return reached


def _pins_of(event: dict[str, Any]) -> list[dict[str, str]]:
    """The evidence entries of an event that are a relative path with a digest."""
    evidence = event.get("evidence")
    return [entry for entry in evidence if is_digest_entry(entry)] if isinstance(evidence, list) else []


def _completes_milestone(event: dict[str, Any]) -> bool:
    detail = event.get("milestone")
    return event.get("kind") == "milestone" and isinstance(detail, dict) and detail.get("status") == "complete"


def _milestone_of(event: dict[str, Any]) -> str | None:
    """The milestone id that a milestone event names, or None."""
    detail = event.get("milestone")
    identifier = detail.get("id") if isinstance(detail, dict) else None
    return identifier if isinstance(identifier, str) else None


def _replacement(events: dict[str, dict[str, Any]], identifier: str, within: set[str]) -> str | None:
    """A milestone event among within that replaces a completion, or None when none does.

    A completion is replaced by a later milestone event of the same milestone
    along the chain, a reopen or a newer completion: one that names it,
    directly or through other events, as earlier in its chain.
    """
    target = events.get(identifier)
    milestone = _milestone_of(target) if target else None
    if milestone is None:
        return None
    for candidate in sorted(within - {identifier}):
        event = events.get(candidate)
        detail = event.get("milestone") if event is not None and event.get("kind") == "milestone" else None
        if (
            not isinstance(detail, dict)
            or detail.get("id") != milestone
            or detail.get("status") not in MILESTONE_STATES
        ):
            continue
        if identifier in _ancestors(events, _predecessors(event)):
            return candidate
    return None


def _is_withdrawal_detail(detail: object) -> TypeGuard[dict[str, str]]:
    """True for the withdraws field of a withdrawal event.

    It names one pin, exactly an event id, a relative path and the digest that
    event pinned, or one citation, exactly the relative path of an acceptance
    report, a relative path that the report cites and the digest it cites.
    """
    if not isinstance(detail, dict):
        return False
    if set(detail) == {"event", "path", "sha256"}:
        identifier = detail["event"]
        if not isinstance(identifier, str) or not EVENT_ID.fullmatch(identifier):
            return False
    elif set(detail) != {"report", "path", "sha256"} or not is_digest_entry(
        {"path": detail["report"], "sha256": detail["sha256"]}
    ):
        return False
    return is_digest_entry({"path": detail["path"], "sha256": detail["sha256"]})


@dataclass
class _Releases:
    """What the withdrawal events release, and a finding for each withdrawal that releases nothing.

    pins maps (event id, path, digest) to the withdrawals that release that pin,
    in chain order. citations maps (report, cited path, cited digest) to the
    events whose pins of the report no longer pin that citation, each with the
    first withdrawal that let it go.
    """

    pins: dict[tuple[str, str, str], list[str]] = field(default_factory=dict)
    citations: dict[tuple[str, str, str], dict[str, str]] = field(default_factory=dict)
    findings: list[Finding] = field(default_factory=list)


def _pin_withdrawal_problem(events: dict[str, dict[str, Any]], within: set[str], detail: dict[str, str]) -> str | None:
    """Why a withdrawal of a pin releases nothing, as a phrase that follows its location, or None.

    within holds the events earlier in the withdrawal's chain.
    """
    identifier, path, digest = detail["event"], detail["path"], detail["sha256"]
    target = events.get(identifier)
    if target is None:
        return f"withdraws a pin of {identifier}, which is not an event in the ledger"
    if identifier not in within:
        return f"withdraws a pin of {identifier}, which is not earlier in its chain"
    pinned = [entry["sha256"] for entry in _pins_of(target) if entry["path"] == path]
    if not pinned:
        return f"withdraws {shown(path)} from {identifier}, which does not pin it"
    if digest not in pinned:
        return f"withdraws {shown(path)} from {identifier} with a digest other than the one {identifier} pinned"
    if _completes_milestone(target) and _replacement(events, identifier, within) is None:
        return (
            f"withdraws a pin of {identifier}, which completes a milestone that no later event of that milestone "
            "in its chain replaces; such a pin is never withdrawn"
        )
    return None


def _report_holders(events: dict[str, dict[str, Any]], within: set[str], report: str) -> list[str]:
    """The events among within that pin the report, in name order."""
    return [
        identifier
        for identifier in sorted(within)
        if identifier in events and any(entry["path"] == report for entry in _pins_of(events[identifier]))
    ]


def _citation_holder(
    events: dict[str, dict[str, Any]], within: set[str], report: str, holders: Sequence[str], releases: _Releases
) -> str | None:
    """The first event that still holds the citations of the report for a withdrawal among within, or None.

    A pin of the report lets its citations go when it belongs to a completion
    that a later event of its milestone replaced, or when a withdrawal earlier
    in the chain released it. Any other pin holds them.
    """
    for identifier in holders:
        event = events[identifier]
        if _completes_milestone(event) and _replacement(events, identifier, within) is not None:
            continue
        digests = [entry["sha256"] for entry in _pins_of(event) if entry["path"] == report]
        if all(set(releases.pins.get((identifier, report, digest), [])) & within for digest in digests):
            continue
        return identifier
    return None


def _citation_withdrawal_problem(
    events: dict[str, dict[str, Any]], within: set[str], detail: dict[str, str], releases: _Releases
) -> tuple[str | None, list[str]]:
    """Why a withdrawal of a citation releases nothing, as a phrase that follows its location, or None.

    The list holds the events whose pins of the report the withdrawal covers:
    through them, the citation is no longer pinned.
    """
    report, path = detail["report"], detail["path"]
    holders = _report_holders(events, within, report)
    if not holders:
        return f"withdraws {shown(path)} cited by {shown(report)}, which no earlier event in its chain pins", []
    holder = _citation_holder(events, within, report, holders, releases)
    if holder is not None:
        return (
            f"withdraws {shown(path)} cited by {shown(report)}, which {holder} pins; only a completion that a later "
            "event of its milestone replaced, or a withdrawn pin, lets a citation go",
            [],
        )
    return None, holders


def _withdrawals(events: Sequence[tuple[str, dict[str, Any] | None]]) -> _Releases:
    """The pins and the citations that withdrawal events release, and a finding for each that releases nothing.

    A withdrawal is judged by the events earlier in its own chain only, so its
    effect never changes after it is written. It releases a pin when the event
    it names lies earlier in its chain and pinned exactly that path with exactly
    that digest, and, for a milestone completion, when a later event of that
    milestone earlier in the chain replaced the completion. It releases a
    citation when every pin of the report earlier in its chain belongs to such
    a replaced completion or was released by an earlier withdrawal. A
    withdrawal whose withdraws field is malformed is left to the ledger rule.
    """
    readable = _readable(events)
    releases = _Releases()
    for name, event in chain_order(events):
        detail = event.get("withdraws") if event is not None and event.get("kind") == WITHDRAWAL else None
        if event is None or not _is_withdrawal_detail(detail):
            continue
        identifier = name.removesuffix(".json")
        within = _ancestors(readable, _predecessors(event))
        if "event" in detail:
            problem = _pin_withdrawal_problem(readable, within, detail)
            if problem is None:
                releases.pins.setdefault((detail["event"], detail["path"], detail["sha256"]), []).append(identifier)
        else:
            problem, holders = _citation_withdrawal_problem(readable, within, detail, releases)
            if problem is None:
                covered = releases.citations.setdefault((detail["report"], detail["path"], detail["sha256"]), {})
                for holder in holders:
                    covered.setdefault(holder, identifier)
        if problem is not None:
            releases.findings.append(Finding("evidence", f"planning/events/{name}", problem))
    return releases


def withdrawn_pins(root: Path) -> set[tuple[str, str, str]]:
    """The pins that withdrawal events release, each as (event id, path, SHA-256 digest)."""
    return set(_withdrawals(load_events(root)).pins)


def _relative_option(option: str, meaning: str, raw: str) -> str:
    """The value of an option that names a path inside the assignment, as POSIX text; refused otherwise."""
    path = PurePosixPath(raw)
    if not raw.strip() or path.is_absolute() or ".." in path.parts:
        raise LedgerError(f"{option} needs {meaning}: {shown(raw)}")
    return path.as_posix()


def _replace_first(milestone: str) -> str:
    """The remedy for a completion that still holds the state of its milestone."""
    return (
        f"record a later event of {milestone} first, such as a reopen (milestone --status in_progress), and "
        "withdraw then"
    )


def withdrawal_detail(root: Path, identifier: str, raw: str) -> dict[str, str]:
    """The withdraws field of a new withdrawal of a pin: one pin of an earlier event and the digest it pinned.

    Refused when the ledger holds no such event earlier in the chain, when the
    event does not pin the path, when it completes a milestone and no later
    event of that milestone replaces it (record a reopen first), or when a
    withdrawal has released that pin already.
    """
    if not EVENT_ID.fullmatch(identifier):
        raise LedgerError(f"--withdraws needs an event id, <stamp>-<kind>-<seal prefix>: {shown(identifier)}")
    relative = _relative_option("--path", "the path that the event pins, as the event stores it", raw)
    events = load_events(root)
    readable = _readable(events)
    target = readable.get(identifier)
    if target is None:
        raise LedgerError(f"the ledger holds no event {identifier}")
    within = _ancestors(readable, _tips(events))
    if identifier not in within:
        raise LedgerError(f"the event {identifier} is not earlier in the chain than a new event would be")
    pinned = [entry for entry in _pins_of(target) if entry["path"] == relative]
    if not pinned:
        listed = ", ".join(shown(entry["path"]) for entry in _pins_of(target)) or "no file"
        raise LedgerError(f"the event {identifier} does not pin {shown(relative)}; it pins {listed}")
    if _completes_milestone(target) and _replacement(readable, identifier, within) is None:
        milestone = shown(_milestone_of(target) or "its milestone")
        raise LedgerError(
            f"the event {identifier} completes {milestone}, and no later event of {milestone} replaces it, so its "
            f"pins are never withdrawn: {_replace_first(milestone)}"
        )
    earlier = _withdrawals(events).pins.get((identifier, relative, pinned[0]["sha256"]))
    if earlier:
        raise LedgerError(f"the pin of {shown(relative)} in {identifier} was already withdrawn by {earlier[0]}")
    return {"event": identifier, "path": relative, "sha256": pinned[0]["sha256"]}


def citation_withdrawal_detail(root: Path, report_raw: str, raw: str) -> dict[str, str]:
    """The withdraws field of a new withdrawal of a citation: a file an acceptance report cites and its digest.

    Refused unless the report is an acceptance report that still matches a
    digest an event pinned for it and cites the path in a passed check; unless
    every event that pins it is a completion that a later event of its
    milestone replaced, or had its pin of the report withdrawn; and when that
    citation is withdrawn already. The path is matched in normalized form, so
    a report may spell it with "./", "//", "/./" or a final slash, and the
    withdrawal stores the report's own spelling, which is the citation that
    the check compares. When the report cites the file in several spellings,
    each is a citation of its own, and the first that is not yet withdrawn is
    taken.
    """
    report = _relative_option("--cited-by", "the path of the acceptance report, as the events store it", report_raw)
    relative = _relative_option("--path", "a relative path inside the assignment that the report cites", raw)
    if not is_acceptance_report(root, report):
        raise LedgerError(
            f"{shown(report)} is not an acceptance report: a JSON file under planning/evidence/ with schema "
            f"{ACCEPTANCE_SCHEMA}"
        )
    events = load_events(root)
    readable = _readable(events)
    within = _ancestors(readable, _tips(events))
    holders = _report_holders(readable, within, report)
    if not holders:
        raise LedgerError(f"no event pins {shown(report)}, so no citation is pinned through it")
    digest = sha256_file(root / report)
    if not any(
        entry == {"path": report, "sha256": digest} for holder in holders for entry in _pins_of(readable[holder])
    ):
        raise LedgerError(f"{shown(report)} matches no digest that an event pinned for it, so no citation is pinned")
    citations = _report_citations(root, report)
    cited = [item for item in citations if PurePosixPath(item["path"]).as_posix() == relative]
    if not cited:
        listed = ", ".join(shown(item["path"]) for item in citations) or "no file"
        raise LedgerError(f"{shown(report)} does not cite {shown(relative)} in a passed check; it cites {listed}")
    releases = _withdrawals(events)
    holder = _citation_holder(readable, within, report, holders, releases)
    if holder is not None and _completes_milestone(readable[holder]):
        milestone = shown(_milestone_of(readable[holder]) or "its milestone")
        raise LedgerError(
            f"{shown(report)} is pinned by {holder}, which completes {milestone}, and no later event of {milestone} "
            f"replaces it, so its citations stay pinned: {_replace_first(milestone)}"
        )
    if holder is not None:
        raise LedgerError(
            f"{shown(report)} is also pinned by {holder}, which is not a milestone completion, so its citations stay "
            f"pinned: withdraw that pin first (--withdraws {holder} --path {shown(report)})"
        )
    for item in cited:
        covered = releases.citations.get((report, item["path"], item["sha256"]), {})
        if not all(identifier in covered for identifier in holders):
            return {"report": report, "path": item["path"], "sha256": item["sha256"]}
    earlier = releases.citations[(report, cited[0]["path"], cited[0]["sha256"])][holders[0]]
    raise LedgerError(f"the citation of {shown(relative)} in {shown(report)} was already withdrawn by {earlier}")


def chain_order(
    events: Sequence[tuple[str, dict[str, Any] | None]],
) -> list[tuple[str, dict[str, Any] | None]]:
    """The events with each one after every present predecessor it names, otherwise in name order.

    Name order is clock order, which a clock that ran behind breaks; the order in
    which the events name each other cannot change without breaking a seal. In
    a ledger whose stamps grow along the chain, both orders are the same. Events
    that only damaged files can join into a cycle keep their name order, last.
    """
    position = {name.removesuffix(".json"): index for index, (name, _event) in enumerate(events)}
    waiting = [0] * len(events)
    followers: dict[int, list[int]] = {}
    for index, (_name, event) in enumerate(events):
        for before in {position.get(identifier) for identifier in _predecessors(event)} - {None, index}:
            if before is not None:
                waiting[index] += 1
                followers.setdefault(before, []).append(index)
    ready = [index for index, count in enumerate(waiting) if count == 0]
    heapq.heapify(ready)
    order: list[int] = []
    while ready:
        index = heapq.heappop(ready)
        order.append(index)
        for after in followers.get(index, []):
            waiting[after] -= 1
            if waiting[after] == 0:
                heapq.heappush(ready, after)
    placed = set(order)
    order.extend(index for index in range(len(events)) if index not in placed)
    return [events[index] for index in order]


def _stamp_reading(stamp: str) -> str:
    """The stamp at the start of an event id written as a clock reading; the stamp itself when it is no time."""
    try:
        return dt.datetime.strptime(stamp, STAMP_FORMAT).strftime(READING_FORMAT)
    except ValueError:
        return stamp


def require_clock_after(tips: Sequence[str], moment: dt.datetime) -> None:
    """Refuse a moment that is not later than the stamp of every ledger tip it would follow.

    The refusal names the latest such tip and says that the tip is ahead: this
    clock may run behind, or the clock that wrote the tip ran ahead, which no
    command can tell apart. The check warns about every event stamped later
    than its own clock.
    """
    stamp = moment.strftime(STAMP_FORMAT)
    later = [tip for tip in tips if tip[:STAMP_LENGTH] >= stamp]
    if later:
        tip = later[-1]
        reading = _stamp_reading(tip[:STAMP_LENGTH])
        raise LedgerError(
            f"the clock reads {moment.strftime(READING_FORMAT)}, which is not later than the ledger tip {tip}; the "
            f"tip, stamped {reading}, is ahead of this clock or level with it, which does not by itself mean that "
            "this clock is wrong, as the clock that wrote the tip may have run ahead: an event must be stamped after "
            f"the events it follows, so correct this clock if it runs behind, otherwise wait until it passes "
            f"{reading}, and record again"
        )


def future_events(root: Path, moment: dt.datetime) -> list[str]:
    """The names of the event files stamped later than the moment, in name order.

    Until the clock passes such a stamp, no event can follow it. A ledger
    directory that cannot be read gives none; the ledger rule reports it.
    """
    directory = events_directory(root)
    stamp = moment.strftime(STAMP_FORMAT)
    try:
        names = sorted(path.name for path in directory.glob("*.json")) if directory.is_dir() else []
    except OSError:
        return []
    return [name for name in names if (match := EVENT_NAME.fullmatch(name)) and match.group(1) > stamp]


def clock_warnings(root: Path, moment: dt.datetime) -> list[str]:
    """One warning for each event stamped later than the clock of the check; a warning never fails the check."""
    now = moment.strftime(READING_FORMAT)
    return [
        f"planning/events/{name}: stamped {_stamp_reading(name[:STAMP_LENGTH])}, later than the clock of this "
        f"check ({now}); no event can be recorded until the clock passes that time: if the clock that wrote it ran "
        "ahead, wait; if this clock runs behind, correct it"
        for name in future_events(root, moment)
    ]


def append_event(
    root: Path,
    kind: str,
    summary: str,
    evidence: Sequence[str] = (),
    extra: dict[str, Any] | None = None,
    now: dt.datetime | None = None,
    git: dict[str, Any] | None = None,
) -> Path:
    """Write one sealed event file and return its path. Existing files are never touched.

    The event is stamped later than every event it names; a clock that reads an
    earlier time is refused, because the event would contradict the chain. git
    is the Git state to store when the caller has already taken it, so that a
    report and the event that pins it agree.
    """
    if kind not in EVENT_KINDS:
        raise LedgerError(f"unknown event kind: {kind}")
    if kind == WITHDRAWAL and (evidence or not _is_withdrawal_detail((extra or {}).get("withdraws"))):
        raise ValueError("a withdrawal event carries a withdraws field and no evidence")
    moment = now or utc_now()
    stamp = moment.strftime(STAMP_FORMAT)
    event: dict[str, Any] = {
        "schema": LEDGER_SCHEMA,
        "kind": kind,
        "recorded_at_utc": moment.strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
        "summary": validate_summary(summary),
        "git": git if git is not None else git_state(root),
        "evidence": _unique_entries(evidence_entry(root, item, kind) for item in evidence),
        "previous": ledger_tips(root),
    }
    require_clock_after(event["previous"], moment)
    if extra:
        clash = sorted(set(extra) & {*event, "id", "seal"})
        if clash:
            raise ValueError(f"extra fields may not replace the fields every event carries: {clash}")
        event.update(extra)
    seal = compute_seal({**event, "id": ""})
    event["id"] = f"{stamp}-{kind}-{seal[:10]}"
    event["seal"] = compute_seal(event)
    data = json_document(event, "event")
    directory = events_directory(root)
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"{stamp}-{kind}-{seal[:10]}.json"
    try:
        write_new_file(target, data)
    except FileExistsError as error:
        raise LedgerError(f"an identical event already exists: {target.name}") from error
    except OSError as error:
        raise LedgerError(
            f"the event could not be written ({reason_of(error)}); the ledger is unchanged, so record it again"
        ) from error
    return target


def load_milestones(root: Path) -> list[Milestone]:
    """Milestone definitions in file order; a LedgerError names the first thing that is wrong."""
    path = root / "planning" / "milestones.json"
    try:
        document = json.loads(path.read_bytes().decode("ascii"))
    except OSError as error:
        raise LedgerError(f"planning/milestones.json cannot be read: {reason_of(error)}") from error
    except JSON_ERRORS as error:
        raise LedgerError("planning/milestones.json is not valid JSON in ASCII") from error
    if not isinstance(document, dict) or document.get("schema") != MILESTONE_SCHEMA:
        raise LedgerError(f"planning/milestones.json must declare schema {MILESTONE_SCHEMA}")
    entries = document.get("milestones")
    if not isinstance(entries, list) or not entries:
        raise LedgerError("planning/milestones.json holds no milestones")
    milestones: list[Milestone] = []
    for entry in entries:
        if not isinstance(entry, dict):
            raise LedgerError("a milestone entry is not an object")
        identifier, title, depends = entry.get("id"), entry.get("title"), entry.get("depends_on", [])
        if not isinstance(identifier, str) or not MILESTONE_ID.fullmatch(identifier):
            raise LedgerError(f"invalid milestone id: {identifier!r}")
        if not isinstance(title, str) or not title.strip():
            raise LedgerError(f"milestone {identifier} has no title")
        if not title.isascii():
            raise LedgerError(f"milestone {identifier} has a title that is not ASCII")
        if not isinstance(depends, list) or not all(isinstance(item, str) for item in depends):
            raise LedgerError(f"milestone {identifier} has an invalid depends_on list")
        exit_criteria = entry.get("exit")
        if not isinstance(exit_criteria, list) or not exit_criteria:
            raise LedgerError(f"milestone {identifier} has no exit criteria")
        milestones.append(Milestone(identifier, title.strip(), tuple(depends)))
    known = [item.id for item in milestones]
    if len(set(known)) != len(known):
        raise LedgerError("milestone ids are not unique")
    for item in milestones:
        for dependency in item.depends_on:
            if dependency not in known:
                raise LedgerError(f"milestone {item.id} depends on unknown milestone {dependency}")
            if known.index(dependency) >= known.index(item.id):
                raise LedgerError(f"milestone {item.id} must be listed after its dependency {dependency}")
    return milestones


def milestone_status(root: Path) -> dict[str, tuple[str, str]]:
    """Latest recorded state and its event id for every milestone that has one, latest along the chain."""
    latest: dict[str, tuple[str, str]] = {}
    for _name, event in chain_order(load_events(root)):
        if not event or event.get("kind") != "milestone":
            continue
        detail = event.get("milestone")
        if isinstance(detail, dict) and isinstance(detail.get("id"), str) and isinstance(detail.get("status"), str):
            latest[detail["id"]] = (detail["status"], str(event.get("id", "")))
    return latest


def render_status(root: Path) -> str:
    """The text of planning/STATUS.md. It is ASCII whatever a damaged event holds."""
    recorded = milestone_status(root)
    lines = [
        "# Milestone status",
        "",
        "Generated by `python3 scripts/workflow.py status` from `planning/milestones.json`",
        "and the event ledger. Do not edit this file by hand. A status line is a summary,",
        "not evidence: the evidence is linked from the status event.",
        "",
        "| ID | Milestone | Status | Status event |",
        "| --- | --- | --- | --- |",
    ]
    for item in load_milestones(root):
        state, event_id = recorded.get(item.id, ("pending", "none"))
        lines.append(f"| {item.id} | {item.title} | {state} | {event_id} |")
    lines.append("")
    return plain("\n".join(lines))


# --------------------------------------------------------------------------
# Decision records
# --------------------------------------------------------------------------


def _markdown_files(directory: Path) -> list[Path]:
    return sorted(directory.glob("*.md")) if directory.is_dir() else []


def decision_header(text: str) -> str:
    """The header of a decision record: the lines before its first section, wrapped lines joined."""
    return re.sub(r"\n[ \t]+", " ", text.split("\n## ", 1)[0])


def status_word(header: str) -> str | None:
    """The first word of the Status line when it is one of DECISION_STATES, otherwise None."""
    match = STATUS_LINE.search(header)
    return match.group(1) if match and match.group(1) in DECISION_STATES else None


def record_links(header: str) -> tuple[dict[str, set[str]], list[str]]:
    """Decision numbers a record accepts and supersedes, and the verb of every line that cannot be read.

    A link line reads "- Accepts: ADR NNNN" or "- Supersedes: ADR NNNN"; further
    numbers follow after commas.
    """
    links: dict[str, set[str]] = {"Accepts": set(), "Supersedes": set()}
    malformed: list[str] = []
    for verb, rest in RECORD_LINK.findall(header):
        if LINK_TARGETS.fullmatch(rest.strip()):
            links[verb].update(re.findall(r"\d{4}", rest))
        else:
            malformed.append(verb)
    return links, malformed


def _decision_records(root: Path) -> dict[str, tuple[str, dict[str, set[str]], str]]:
    """Every decision record by number: its own Status word, its link lines and its file name."""
    records: dict[str, tuple[str, dict[str, set[str]], str]] = {}
    for path in _markdown_files(root / "planning" / "decisions"):
        match = ADR_NAME.fullmatch(path.name)
        if not match:
            continue
        try:
            header = decision_header(path.read_bytes().decode("utf-8", errors="replace"))
        except OSError:
            continue  # the records rule reports a record that cannot be read
        links, _malformed = record_links(header)
        records[match.group(1)] = (status_word(header) or NO_STATUS, links, path.name)
    return records


def _effective_links(records: dict[str, tuple[str, dict[str, set[str]], str]], verb: str) -> dict[str, set[str]]:
    """Targets of a link verb, each with the records whose link takes effect.

    A link takes effect only when the record that carries it has the Status
    word accepted and a higher number than the record it names. A drafted
    proposal therefore accepts nothing.
    """
    effective: dict[str, set[str]] = {}
    for carrier, (state, links, _name) in records.items():
        if state != "accepted":
            continue
        for target in links[verb]:
            if target in records and int(carrier) > int(target):
                effective.setdefault(target, set()).add(carrier)
    return effective


def decision_states(root: Path) -> dict[str, str]:
    """Effective state of every decision record, by its four-digit number.

    The state starts as the first word of the record's own Status line. A later
    accepted record with "- Supersedes: ADR NNNN" makes the named record
    superseded; a later accepted record with "- Accepts: ADR NNNN" that is not
    itself superseded makes it accepted. A supersession wins.
    """
    records = _decision_records(root)
    superseded = set(_effective_links(records, "Supersedes"))
    accepters = _effective_links(records, "Accepts")
    states = {number: state for number, (state, _links, _name) in records.items()}
    for number in states:
        if number in superseded:
            states[number] = "superseded"
        elif any(carrier not in superseded for carrier in accepters.get(number, ())):
            states[number] = "accepted"
    return states


def _link_findings(root: Path) -> list[Finding]:
    """Link lines that cannot take effect: the carrier is not accepted, or a target is missing or not earlier."""
    records = _decision_records(root)
    findings: list[Finding] = []
    for number, (state, links, name) in sorted(records.items()):
        targets = links["Accepts"] | links["Supersedes"]
        if not targets:
            continue
        if state != "accepted" or any(target not in records or int(target) >= int(number) for target in targets):
            findings.append(Finding("records", f"planning/decisions/{name}", LINK_EFFECT_MESSAGE))
    return findings


# --------------------------------------------------------------------------
# Check rules
# --------------------------------------------------------------------------


def _contents(tree: Tree, rule: str, files: Iterable[str], findings: list[Finding]) -> Iterator[tuple[str, bytes]]:
    """Each named file with its bytes, for a rule that judges content.

    A symbolic link is skipped: the rule against links reports it. A file that
    cannot be read becomes a finding of the calling rule instead of an error.
    """
    for relative in files:
        path = tree.root / relative
        if path.is_symlink():
            continue
        try:
            yield relative, path.read_bytes()
        except OSError as error:
            findings.append(Finding(rule, relative, f"cannot be read: {reason_of(error)}"))


def rule_layout(tree: Tree) -> list[Finding]:
    """Every required file exists, and every directory could be listed and searched."""
    missing = [
        Finding("layout", relative, "required file is missing")
        for relative in REQUIRED_PATHS
        if not (tree.root / relative).is_file()
    ]
    unlisted = [
        Finding("layout", relative, f"{problem}; no rule can read the files inside it")
        for relative, problem in tree.unlisted
    ]
    return [*missing, *unlisted]


def _scanner_ignore_findings(tree: Tree) -> list[Finding]:
    """A .gitleaksignore file that the scans would read, found on disk whatever the ignore rules say.

    The push gate runs the scanner from the assignment directory on the
    repository, so a file at either root silences what it lists; one that Git
    lists is already a forbidden name (ADR 0030).
    """
    findings: list[Finding] = []
    listed = {PurePosixPath(relative).as_posix().lower() for relative in tree.files}
    places: list[tuple[Path, str]] = [(tree.root, "")]
    if tree.repository is not None:
        top = (_git(tree.root, "rev-parse", "--show-toplevel") or "").strip()
        if top and Path(top).resolve() != tree.root.resolve():
            places.append((Path(top), "../" * len(tree.root.resolve().relative_to(Path(top).resolve()).parts)))
    for directory, prefix in places:
        try:
            names = sorted(entry.name for entry in directory.iterdir())
        except OSError:
            continue
        for name in names:
            if name.lower() == ".gitleaksignore" and (prefix or name.lower() not in listed):
                message = "a scanner ignore file must not exist: it silences findings of the push gate's scans"
                findings.append(Finding("forbidden-files", prefix + name, message))
    return findings


def rule_forbidden_files(tree: Tree) -> list[Finding]:
    findings: list[Finding] = []
    for relative in tree.files:
        for label in forbidden_labels(PurePosixPath(relative).name):
            findings.append(Finding("forbidden-files", relative, f"{label} must not be tracked or shipped"))
        if (tree.root / relative).is_symlink():
            findings.append(Finding("forbidden-files", relative, "symbolic links are not allowed"))
    for relative in tree.nested:
        message = "a nested repository or a submodule is not allowed: no rule can read the files inside it"
        findings.append(Finding("forbidden-files", relative, message))
    findings.extend(_scanner_ignore_findings(tree))
    if tree.repository is not None:
        listing = _git(tree.repository, "ls-files", "-z", "--cached", "--ignored", "--exclude-standard", "--", ".")
        for relative in sorted(name for name in (listing or "").split("\0") if name):
            findings.append(Finding("forbidden-files", relative, "tracked although an ignore rule excludes it"))
    return findings


def rule_json(tree: Tree) -> list[Finding]:
    """Every .json file is a document that each conforming reader reads the same way."""
    findings: list[Finding] = []
    documents = [relative for relative in tree.files if name_suffix(relative).lower() == ".json"]
    for relative, data in _contents(tree, "json", documents, findings):
        try:
            strict_json(data.decode("utf-8"))
        except StrictJsonError as error:
            findings.append(Finding("json", relative, f"not valid JSON: {error}"))
        except JSON_ERRORS as error:
            findings.append(Finding("json", relative, f"not valid JSON: {type(error).__name__}"))
    return findings


def is_attribution_line(raw: bytes, process_log: bool = False) -> bool:
    """True for a line whose only character outside ASCII is the long dash of an attribution comment.

    The line must read "Adapted from <http or https URL> <long dash> <rationale>"
    from the word Adapted to its end, whatever comment marker stands before it. In
    the process log it may also be an entry "<path> <long dash> <description>".
    """
    try:
        line = raw.decode("utf-8").removesuffix("\r")
    except UnicodeDecodeError:
        return False
    outside = [character for character in line if not character.isascii()]
    if outside != [ATTRIBUTION_DASH]:
        return False
    return ATTRIBUTION_LINE.search(line) is not None or (process_log and LOG_ATTRIBUTION_LINE.match(line) is not None)


def first_non_ascii_line(data: bytes, process_log: bool = False) -> int | None:
    """The number of the first line that holds a byte outside ASCII and is not an attribution line."""
    if data.isascii():
        return None
    for number, raw in enumerate(data.split(b"\n"), start=1):
        if not raw.isascii() and not is_attribution_line(raw, process_log):
            return number
    return None


def rule_ascii(tree: Tree) -> list[Finding]:
    """Paths are ASCII for every file; content is ASCII for every file that is not binary.

    Two kinds of line are exempt, and in both the long dash U+2014 is the only
    character outside ASCII: in any text file, an attribution comment in the
    format the handout prints (ADR 0010), and, in the deliverable PROCESS_LOG.md
    at the root of the assignment only, an attribution entry of the process-log
    template, "<path> <long dash> <description>" (ADR 0021).
    """
    findings = [
        Finding("ascii", relative, "the path is not ASCII") for relative in tree.files if not relative.isascii()
    ]
    texts = [relative for relative in tree.files if not is_binary(relative)]
    for relative, data in _contents(tree, "ascii", texts, findings):
        line = first_non_ascii_line(data, relative == PROCESS_LOG_NAME)
        if line is not None:
            findings.append(Finding("ascii", relative, f"non-ASCII byte on line {line}"))
    return findings


def rule_secrets(tree: Tree) -> list[Finding]:
    findings: list[Finding] = []
    texts = [relative for relative in tree.files if not is_binary(relative)]
    for relative, data in _contents(tree, "secrets", texts, findings):
        text = data.decode("utf-8", errors="replace")
        for number, line in enumerate(text.splitlines(), start=1):
            for name in secret_rule_names(line):
                findings.append(Finding("secrets", relative, f"line {number} matches the pattern: {name}"))
    return findings


def _is_code_or_configuration(relative: str) -> bool:
    """True for every text file outside planning/ that is not Markdown prose."""
    path = PurePosixPath(relative)
    if path.parts[:1] == ("planning",):
        return False
    return path.suffix.lower() != ".md" and not is_binary(relative)


def rule_independence(tree: Tree) -> list[Finding]:
    findings: list[Finding] = []
    sources = [relative for relative in tree.files if _is_code_or_configuration(relative)]
    for relative, data in _contents(tree, "independence", sources, findings):
        text = data.decode("utf-8", errors="replace")
        for number, line in enumerate(text.splitlines(), start=1):
            for label, pattern in INDEPENDENCE_PATTERNS:
                if pattern.search(line):
                    findings.append(Finding("independence", relative, f"line {number}: {label}"))
    return findings


def _identity_problems(event: dict[str, Any], name: str, stamp: str, kind: str, prefix: str) -> list[str]:
    """Where an event disagrees with its own file name or seal."""
    problems: list[str] = []
    if event.get("schema") != LEDGER_SCHEMA:
        problems.append("unknown schema")
    if event.get("kind") != kind or kind not in EVENT_KINDS:
        problems.append("the kind does not match the file name or is unknown")
    if event.get("id") != name.removesuffix(".json"):
        problems.append("the id does not match the file name")
    seal = event.get("seal")
    if not isinstance(seal, str) or seal != compute_seal(event):
        problems.append("the seal does not match the content; the event was edited")
    if compute_seal({**event, "id": ""})[:10] != prefix:
        problems.append("the seal prefix in the file name does not match the content")
    try:
        moment = dt.datetime.strptime(str(event.get("recorded_at_utc")), "%Y-%m-%dT%H:%M:%S.%fZ")
    except ValueError:
        problems.append("recorded_at_utc is not a UTC timestamp")
    else:
        if moment.strftime(STAMP_FORMAT) != stamp:
            problems.append("recorded_at_utc does not match the file name")
    return problems


def _is_predecessor_list(previous: object) -> bool:
    """True for a sorted list of well-formed event ids without repeats."""
    if not isinstance(previous, list):
        return False
    if not all(isinstance(item, str) and EVENT_ID.fullmatch(item) for item in previous):
        return False
    return previous == sorted(set(previous))


def _order_problems(event: dict[str, Any], stamp: str) -> list[str]:
    """Predecessors whose stamp is not earlier than the event's own: a clock ran behind when it was written."""
    return [
        f"the event is not stamped later than its predecessor {identifier}; a clock ran behind when it was written"
        for identifier in _predecessors(event)
        if identifier[:STAMP_LENGTH] >= stamp
    ]


def _body_problems(event: dict[str, Any]) -> list[str]:
    """Problems of the fields that every event carries: summary, evidence and previous."""
    problems: list[str] = []
    summary = event.get("summary")
    if not isinstance(summary, str) or not summary or not summary.isascii() or len(summary) > SUMMARY_LIMIT:
        problems.append("the summary is missing, not ASCII or too long")
    elif secret_rule_names(summary):
        problems.append("the summary looks like a credential")
    evidence = event.get("evidence")
    if not isinstance(evidence, list):
        problems.append("evidence is not a list")
    else:
        problems.extend(
            "an evidence entry is not a relative path with a SHA-256 digest"
            for entry in evidence
            if not is_digest_entry(entry)
        )
    if not _is_predecessor_list(event.get("previous")):
        problems.append("previous is not a sorted list of event ids")
    return problems


def _detail_problems(event: dict[str, Any], kind: str) -> list[str]:
    """Problems of the fields that only a milestone, run or withdrawal event carries."""
    if kind == WITHDRAWAL:
        valid = _is_withdrawal_detail(event.get("withdraws")) and event.get("evidence") == []
        return [] if valid else [WITHDRAWAL_SHAPE]
    if kind == "milestone":
        detail = event.get("milestone")
        valid = (
            isinstance(detail, dict) and isinstance(detail.get("id"), str) and detail.get("status") in MILESTONE_STATES
        )
        return [] if valid else ["a milestone event needs a milestone id and a valid status"]
    if kind == "run":
        detail = event.get("run")
        valid = (
            isinstance(detail, dict)
            and isinstance(detail.get("label"), str)
            and isinstance(detail.get("exit_code"), int)
            and isinstance(detail.get("duration_seconds"), int | float)
        )
        return [] if valid else ["a run event needs a label, an exit code and a duration"]
    return []


def _event_findings(name: str, event: dict[str, Any] | None) -> list[str]:
    """Problems of one event file, without looking at the evidence or whether its predecessors exist."""
    match = EVENT_NAME.fullmatch(name)
    if not match:
        return ["the file name does not follow <stamp>-<kind>-<seal prefix>.json"]
    if event is None:
        return ["the file is not a JSON object in ASCII"]
    stamp, kind, prefix = match.groups()
    return [
        *_identity_problems(event, name, stamp, kind, prefix),
        *_body_problems(event),
        *_order_problems(event, stamp),
        *_detail_problems(event, kind),
    ]


def _unreadable_event_problem(path: Path, followers: Sequence[str]) -> str:
    """Why an event file holds no event, with what to do about it."""
    try:
        data = path.read_bytes()
    except OSError as error:
        state = f"the file cannot be read ({reason_of(error)})"
    else:
        state = "the file is empty" if not data.strip() else "the file is not a JSON object in ASCII"
    if followers:
        return f"{state}, and {followers[0]} names it as a predecessor: restore it from the last commit or a backup"
    return f"{state}; {UNREADABLE_EVENT}"


def _ledger_changes(repository: Path, staged: bool, revision: str) -> str | None:
    """Status and path of every ledger file that differs from a commit, separated by NUL.

    The index is compared when staged, otherwise the working tree. For the
    working tree Git refreshes its index file when a file was merely touched,
    and with that switched off it reports the touched file as modified. So Git
    is given a private copy of the index, and the repository stays as it was.
    """
    query = ("--name-status", "-z", "--relative", "-M", "--diff-filter=DMRT", revision, "--", "planning/events")
    if staged:
        return _git(repository, "diff", "--cached", *query)
    located = _git(repository, "rev-parse", "--path-format=absolute", "--git-path", "index")
    if located is None or not Path(located.rstrip("\n")).is_file():
        return _git(repository, "diff", *query)  # no index file, or a Git too old to name it
    with tempfile.TemporaryDirectory() as scratch:
        private = Path(shutil.copy2(located.rstrip("\n"), Path(scratch) / "index"))
        return _git(repository, "diff", *query, index=private)


def _ledger_change_list(listing: str) -> list[tuple[str, str, str]]:
    """(status, path, new path) of every change in a name-status listing.

    Placeholder files are left out, and so is the temporary file of an
    interrupted write, which never holds an event: its removal is no deletion.
    """
    changes: list[tuple[str, str, str]] = []
    fields = iter(listing.split("\0"))
    for status in fields:
        path = next(fields, "")
        renamed = next(fields, "") if status.startswith("R") else ""
        name = PurePosixPath(path).name
        if path and name not in LEDGER_EXTRAS and not name.endswith(PARTIAL_SUFFIX):
            changes.append((status, path, renamed))
    return changes


def _committed_event(repository: Path, revision: str, path: str) -> bool:
    """False when the file at path in the revision holds no readable event: no JSON object in ASCII.

    A blob that Git cannot give counts as an event, so that its deletion or
    rename is still reported.
    """
    completed = _run_git(repository, "cat-file", "blob", f"{revision}:./{path}")
    if completed is None or completed.returncode != 0:
        return True
    try:
        value = json.loads(completed.stdout.decode("ascii"))
    except JSON_ERRORS:
        return False
    return isinstance(value, dict)


def _committed_event_findings(tree: Tree) -> list[Finding]:
    """Committed ledger files that were deleted, modified or renamed since the last commit, or since the base.

    The chain of predecessors cannot show that a tip was removed, and a seal
    does not cover the bytes around the JSON object. Git can show both: the
    working tree, or the index when staged, is compared with HEAD, and with the
    base commit when `check --base` names one, so that a commit that itself
    deletes the newest event is found too. A file is named once, by the first
    comparison that finds it. The removal of a committed file that holds no
    readable event, such as one that an interrupted write left empty, is no
    deletion of an event and is not reported, also when Git pairs it with a
    file added in the same change and reports a rename. Outside Git, and before
    the first commit, there is nothing to compare with.
    """
    repository = tree.repository
    if repository is None or _git(repository, "rev-parse", "--verify", "--quiet", "HEAD^{commit}") is None:
        return []
    comparisons = [("HEAD", "the committed event", "the last commit")]
    if tree.base is not None:
        short = tree.base[:12]
        comparisons.append((tree.base, f"the event committed at the base {short}", f"the base {short}"))
    findings: list[Finding] = []
    named: set[str] = set()
    for revision, subject, commit in comparisons:
        listing = _ledger_changes(repository, tree.staged, revision)
        if listing is None:
            findings.append(Finding("ledger", "planning/events", f"the ledger cannot be compared with {commit}"))
            continue
        for status, path, renamed in _ledger_change_list(listing):
            # A rename is a removal of path paired with an added file, so its source is judged like a deletion.
            removed = status == "D" or status.startswith("R")
            if path in named or (removed and not _committed_event(repository, revision, path)):
                continue
            named.add(path)
            if status.startswith("R"):
                message = f"{subject} was renamed to {shown(renamed)}"
            else:
                message = f"{subject} was deleted" if status == "D" else f"{subject} was modified"
            findings.append(Finding("ledger", path, message))
    return findings


def _chain_findings(events: Sequence[tuple[str, dict[str, Any] | None]]) -> list[Finding]:
    """Events that name a predecessor that is not in the ledger: an event was deleted or renamed."""
    present = {name.removesuffix(".json") for name, _event in events}
    findings: list[Finding] = []
    for name, event in events:
        for identifier in _predecessors(event):
            if identifier not in present:
                message = f"the predecessor {identifier} is missing; an event was deleted or renamed"
                findings.append(Finding("ledger", f"planning/events/{name}", message))
    return findings


def _stray_findings(root: Path) -> list[Finding]:
    """Anything in the ledger directory that is not an event file, such as a folder of moved events."""
    directory = events_directory(root)
    findings: list[Finding] = []
    for path in sorted(directory.iterdir()) if directory.is_dir() else []:
        if not path.name.endswith(".json") and path.name not in LEDGER_EXTRAS:
            if path.name.endswith(PARTIAL_SUFFIX) and path.is_file():
                message = LEFTOVER_EVENT
            else:
                message = f"unexpected {'directory' if path.is_dir() else 'file'} in the ledger"
            findings.append(Finding("ledger", f"planning/events/{path.name}", message))
    return findings


def _leftover_findings(root: Path) -> list[Finding]:
    """Every temporary file of an interrupted write in the directories of the assignment that the walk searches.

    The status page and the check reports are written the way events are, so an
    interruption can leave such a file next to them too. The walk reads the
    directories themselves, so a leftover that the ignore rules hide from Git
    is still named. It does not search the skipped directories, those in
    SKIP_DIRECTORIES that never hold reviewed content, so a file there is not
    named. The leftovers of the ledger directory are left to _stray_findings,
    which names them with their own remedy.
    """
    events = events_directory(root)
    found: list[str] = []
    for directory, subdirectories, names in root.walk(on_error=lambda _error: None):
        subdirectories[:] = [name for name in subdirectories if name not in SKIP_DIRECTORIES]
        if directory != events:
            found.extend(
                (directory / name).relative_to(root).as_posix() for name in names if name.endswith(PARTIAL_SUFFIX)
            )
    return [Finding("ledger", relative, LEFTOVER_FILE) for relative in sorted(found)]


def rule_ledger(tree: Tree) -> list[Finding]:
    events = load_events(tree.root)
    followers: dict[str, list[str]] = {}
    for name, event in events:
        for identifier in _predecessors(event):
            followers.setdefault(identifier, []).append(name.removesuffix(".json"))
    sealed: list[Finding] = []
    for name, event in events:
        location = f"planning/events/{name}"
        if event is None and EVENT_NAME.fullmatch(name):
            path = events_directory(tree.root) / name
            problem = _unreadable_event_problem(path, followers.get(name.removesuffix(".json"), []))
            sealed.append(Finding("ledger", location, problem))
        else:
            sealed.extend(Finding("ledger", location, problem) for problem in _event_findings(name, event))
    return [
        *sealed,
        *_chain_findings(events),
        *_stray_findings(tree.root),
        *_leftover_findings(tree.root),
        *_committed_event_findings(tree),
    ]


def _pinned_problem(root: Path, relative: str, digest: str, ignored: Collection[str]) -> tuple[bool, str] | None:
    """Why a file that an event or an acceptance report pins is not valid evidence now, or None.

    The answer is (True, refusal) when the path breaks a rule on where evidence
    lies, the rules that refuse a file before it is recorded, and (False,
    phrase) when the file is missing or differs from its digest; the phrase
    follows the word "file". A missing file is reported as missing, not as
    misspelled. ignored holds the paths that Git ignores.
    """
    path = PurePosixPath(relative)
    refusal = _root_refusal(path) or _link_refusal(root, path)
    if refusal:
        return True, refusal
    if not (root / relative).is_file():
        return False, "is missing"
    refusal = _name_refusal(root, path) or (IGNORED_EVIDENCE if relative in ignored else None)
    if refusal:
        return True, refusal
    problem = digest_problem(root, relative, digest)
    return (False, problem) if problem else None


def _git_ignored_in(tree: Tree, paths: Collection[str]) -> set[str]:
    """The paths that Git ignores in the working tree; none in an export of the index."""
    return git_ignored(tree.root, paths) if tree.repository is not None and not tree.staged else set()


def _report_citations(root: Path, report: str) -> list[dict[str, str]]:
    """The evidence entries that the passed checks of an acceptance report cite, each path once."""
    document = read_json_object(root / report) or {}
    checks = document.get("checks")
    cited = [
        item
        for entry in (checks if isinstance(checks, list) else [])
        if isinstance(entry, dict) and entry.get("status") == "pass" and isinstance(entry.get("evidence"), list)
        for item in entry["evidence"]
        if is_digest_entry(item)
    ]
    return _unique_entries(cited)


def rule_evidence(tree: Tree) -> list[Finding]:
    """Every pinned file is still valid evidence, as are the files that a pinned acceptance report cites.

    An entry that is not a relative path inside the assignment is left to the
    ledger rule and never read. A report's citations are pinned through every
    pin of the report that it still matches, whether or not it settles the
    latest state of its milestone. A pin that a withdrawal event releases is no
    longer compared with its digest, so its file may be corrected or removed;
    the rules on where evidence lies still apply to it. A citation is no longer
    compared once a withdrawal of that citation lets it go for every pin that
    holds the report: the withdrawal covers the pins earlier in its chain, all
    of which belong to replaced milestone completions or were withdrawn, so a
    pin of the report written after it holds the citation again.
    """
    root = tree.root
    events = load_events(root)
    pinned = [(name, entry) for name, event in events if event for entry in _pins_of(event)]
    releases = _withdrawals(events)
    ignored = _git_ignored_in(tree, {entry["path"] for _name, entry in pinned})
    findings: list[Finding] = []
    reports: dict[str, list[str]] = {}
    for name, entry in pinned:
        relative, location, identifier = entry["path"], f"planning/events/{name}", name.removesuffix(".json")
        problem = _pinned_problem(root, relative, entry["sha256"], ignored)
        if problem is None:
            if is_acceptance_report(root, relative) and identifier not in reports.get(relative, []):
                reports.setdefault(relative, []).append(identifier)
            continue
        refused, phrase = problem
        if not refused and (identifier, relative, entry["sha256"]) in releases.pins:
            continue
        message = f"{phrase}: {relative}" if refused else f"referenced file {phrase}: {relative}"
        findings.append(Finding("evidence", location, message))
    for report, holders in reports.items():
        for item in _report_citations(root, report):
            covered = releases.citations.get((report, item["path"], item["sha256"]), {})
            holding = [holder for holder in holders if holder not in covered]
            changed = digest_problem(root, item["path"], item["sha256"]) if holding else None
            if changed:
                message = f"the acceptance report {report} cites a file that {changed}: {item['path']}"
                findings.append(Finding("evidence", f"planning/events/{holding[0]}.json", message))
    return [*findings, *releases.findings]


def _id_rows(
    text: str, pattern: re.Pattern[str], columns: Sequence[str]
) -> Iterator[tuple[list[str], list[str], bool]]:
    """Data rows of the Markdown tables in a document, as (header, cells, recognized).

    A row whose first cell matches the id pattern is recognized wherever it
    stands; its header is empty when its table does not start with an ID column.
    Any other row is yielded, as not recognized, only inside a table whose header
    starts with ID and has every named column: there it can only be a mistyped id.
    """
    for table in tables(text):
        header: list[str] = []
        for cells in table:
            if cells[0].lower() == "id":
                header = cells
            elif pattern.fullmatch(cells[0]):
                yield header, cells, True
            elif header and all(_column(header, name) is not None for name in columns):
                yield header, cells, False


def plan_checks(root: Path) -> dict[str, set[str]]:
    """Check ids of the test plan, grouped by each milestone that owns them."""
    path = root / "planning" / "TEST_PLAN.md"
    owned: dict[str, set[str]] = {}
    if not path.is_file():
        return owned
    text = path.read_bytes().decode("utf-8", errors="replace")
    for header, cells, recognized in _id_rows(text, CHECK_ID, ("milestone", "requirements")):
        milestone_at = _column(header, "milestone")
        if not recognized or milestone_at is None or milestone_at >= len(cells):
            continue
        for milestone in split_ids(cells[milestone_at]):
            owned.setdefault(milestone, set()).add(cells[0])
    return owned


def is_acceptance_report(root: Path, relative: str) -> bool:
    if not relative.startswith("planning/evidence/") or not relative.endswith(".json"):
        return False
    report = read_json_object(root / relative)
    return report is not None and report.get("schema") == ACCEPTANCE_SCHEMA


@dataclass
class _Citations:
    """What an acceptance check needs to judge the files a report cites: Git's ignore answers and earlier verdicts."""

    ignored: set[str]
    verdicts: dict[tuple[str, str], str | None]


def _cited_problem(root: Path, relative: str, digest: str, citations: _Citations) -> str | None:
    """Why a cited file is not valid evidence, as a phrase that follows "cites", or None."""
    key = (relative, digest)
    if key not in citations.verdicts:
        problem = _pinned_problem(root, relative, digest, citations.ignored)
        if problem:
            refused, phrase = problem
            verdict: str | None = f"a file that cannot be evidence ({phrase})" if refused else f"evidence that {phrase}"
        else:
            found = content_problems(root, relative)
            verdict = f"evidence that would fail the check ({_content_phrase(found)})" if found else None
        citations.verdicts[key] = verdict
    return citations.verdicts[key]


def _pass_evidence_problem(root: Path, report: str, item: object, citations: _Citations) -> str | None:
    """Why one evidence entry of a passed check does not hold, as a phrase that follows the check id.

    A cited file meets every rule that `record --evidence` applies, where it
    lies, how it is named and what it holds, and still matches its digest.
    """
    if not is_digest_entry(item):
        return "has an evidence entry that is not an object with path and sha256"
    path = PurePosixPath(item["path"])
    if path.parts[:2] != ("planning", "evidence") or len(path.parts) < 3 or path == PurePosixPath(report):
        return f"cites evidence that is not a file under planning/evidence/ other than the report: {item['path']}"
    problem = _cited_problem(root, item["path"], item["sha256"], citations)
    return f"cites {problem}: {item['path']}" if problem else None


def _settlement_problems(root: Path, report: str, entry: dict[str, Any], citations: _Citations) -> list[str]:
    """Why one check entry of an acceptance report is neither a pass with evidence nor a waiver by decision."""
    identifier, status = entry["id"], entry.get("status")
    if status == "pass":
        evidence = entry.get("evidence")
        if not isinstance(evidence, list) or not evidence:
            return [f"check {identifier} passes without evidence"]
        problems = [_pass_evidence_problem(root, report, item, citations) for item in evidence]
        return [f"check {identifier} {problem}" for problem in problems if problem]
    if status == "waived":
        match = WAIVER_DECISION.fullmatch(str(entry.get("decision", "")))
        if not match or decision_states(root).get(match.group(1)) != "accepted":
            return [f"check {identifier} is waived without an accepted decision record (decision: ADR NNNN)"]
        return []
    return [f"check {identifier} has status {status!r}; use pass or waived"]


def acceptance_problems(root: Path, milestone: str, relative: str, ask_git: bool = True) -> list[str]:
    """Why an acceptance report does not settle every exit check of the milestone.

    A report names its schema and milestone and lists one entry per exit check:
    {"id", "status": "pass", "evidence": [{"path", "sha256"}, ...]} with files
    under planning/evidence/ other than the report itself, or
    {"id", "status": "waived", "decision": "ADR NNNN"}. The evidence of a passed
    check is judged again on each call by the rules that refuse evidence when
    it is recorded and hashed again, so a file that changed after the report
    was written reopens the milestone. ask_git is False for an export of the
    index, which no ignore rule of the work tree describes.
    """
    report = read_json_object(root / relative)
    if report is None or report.get("schema") != ACCEPTANCE_SCHEMA or not isinstance(report.get("checks"), list):
        return [ACCEPTANCE_SHAPE]
    problems: list[str] = []
    if report.get("milestone") != milestone:
        problems.append(f"the acceptance report is for {report.get('milestone')!r}, not for {milestone}")
    expected = plan_checks(root).get(milestone, set())
    if not expected:
        problems.append(f"the test plan defines no check for {milestone}")
    cited = {item["path"] for item in _report_citations(root, relative)}
    citations = _Citations(git_ignored(root, cited) if ask_git else set(), {})
    seen: set[str] = set()
    for entry in report["checks"]:
        if not isinstance(entry, dict) or not isinstance(entry.get("id"), str):
            problems.append("a check entry has no id")
            continue
        if entry["id"] in seen:
            problems.append(f"check {entry['id']} is listed more than once")
        seen.add(entry["id"])
        problems.extend(_settlement_problems(root, relative, entry, citations))
    problems.extend(f"exit check {item} is missing from the acceptance report" for item in sorted(expected - seen))
    problems.extend(f"check {item} is not an exit check of {milestone}" for item in sorted(seen - expected))
    return problems


def rule_milestones(tree: Tree) -> list[Finding]:
    root = tree.root
    try:
        definitions = {item.id: item for item in load_milestones(root)}
    except LedgerError as error:
        return [Finding("milestones", "planning/milestones.json", str(error))]
    known = set(definitions)
    findings: list[Finding] = []
    latest: dict[str, tuple[str, dict[str, Any]]] = {}
    for name, event in chain_order(load_events(root)):
        if not event or event.get("kind") != "milestone" or not isinstance(event.get("milestone"), dict):
            continue
        identifier = event["milestone"].get("id")
        if not isinstance(identifier, str) or identifier not in known:
            findings.append(Finding("milestones", f"planning/events/{name}", f"unknown milestone: {identifier}"))
        else:
            latest[identifier] = (name, event)
    # Only the latest state of a milestone is judged: a later event along the chain supersedes an earlier one.
    for identifier, (name, event) in sorted(latest.items()):
        if event["milestone"].get("status") != "complete":
            continue
        location = f"planning/events/{name}"
        for dependency in definitions[identifier].depends_on:
            state = latest.get(dependency)
            if state is None or state[1]["milestone"].get("status") != "complete":
                message = f"{identifier} is marked complete but its dependency {dependency} is not complete"
                findings.append(Finding("milestones", location, message))
        evidence = event.get("evidence")
        entries = evidence if isinstance(evidence, list) else []
        paths = sorted({entry["path"] for entry in entries if is_digest_entry(entry)})
        reports = [path for path in paths if is_acceptance_report(root, path)]
        if len(reports) != 1:
            findings.append(Finding("milestones", location, COMPLETE_NEEDS_REPORT))
            continue
        ask_git = tree.repository is not None and not tree.staged
        for problem in acceptance_problems(root, identifier, reports[0], ask_git=ask_git):
            findings.append(Finding("milestones", location, f"{identifier} is marked complete but {problem}"))
    return findings


def rule_status(tree: Tree) -> list[Finding]:
    path = tree.root / "planning" / "STATUS.md"
    try:
        expected = render_status(tree.root)
    except LedgerError:
        return []  # reported by the milestones rule
    if not path.is_file():
        return [Finding("status", "planning/STATUS.md", "missing; run the status command")]
    if path.read_bytes() != expected.encode("ascii"):
        return [Finding("status", "planning/STATUS.md", "stale; run the status command")]
    return []


def _record_text(root: Path, relative: str, findings: list[Finding]) -> str | None:
    """Text of a planning record; a record that cannot be read becomes a finding instead of an error."""
    try:
        return (root / relative).read_bytes().decode("utf-8", errors="replace")
    except OSError as error:
        findings.append(Finding("records", relative, f"cannot be read: {reason_of(error)}"))
        return None


def _decision_problems(number: str, text: str) -> list[str]:
    """Format problems of one decision record."""
    problems: list[str] = []
    if not text.startswith(f"# ADR {number}: "):
        problems.append(f"the first line must start with '# ADR {number}: '")
    problems.extend(f"missing: {marker}" for marker in (*ADR_FIELDS, *ADR_SECTIONS, *ADR_RISKS) if marker not in text)
    if "- Captured at (UTC):" in text and not CAPTURED_AT.search(text):
        problems.append(CAPTURED_AT_MESSAGE)
    header = decision_header(text)
    if "- Status:" in text and status_word(header) is None:
        problems.append(STATUS_MESSAGE)
    for verb in record_links(header)[1]:
        problems.append(f"the {verb} line must read '- {verb}: ADR NNNN'; further numbers follow after commas")
    return problems


def _decision_findings(root: Path) -> list[Finding]:
    findings: list[Finding] = []
    index = ""
    if (root / "planning" / "README.md").is_file():
        index = _record_text(root, "planning/README.md", findings) or ""
    seen_numbers: dict[str, str] = {}
    for path in _markdown_files(root / "planning" / "decisions"):
        location = f"planning/decisions/{path.name}"
        match = ADR_NAME.fullmatch(path.name)
        if not match:
            findings.append(Finding("records", location, "decision files are named NNNN-kebab-case.md"))
            continue
        number = match.group(1)
        if number in seen_numbers:
            message = f"decision number {number} is also used by {seen_numbers[number]}"
            findings.append(Finding("records", location, message))
        seen_numbers[number] = path.name
        text = _record_text(root, location, findings)
        if text is None:
            continue
        findings.extend(Finding("records", location, problem) for problem in _decision_problems(number, text))
        if f"decisions/{path.name}" not in index:
            findings.append(Finding("records", location, NOT_INDEXED))
    return findings


def _prompt_findings(root: Path) -> list[Finding]:
    findings: list[Finding] = []
    for path in _markdown_files(root / "planning" / "prompts"):
        location = f"planning/prompts/{path.name}"
        if not PROMPT_NAME.fullmatch(path.name):
            findings.append(Finding("records", location, "prompt records are named <UTC date>T<HHMMSS>Z-kebab-case.md"))
            continue
        text = _record_text(root, location, findings)
        if text is None:
            continue
        for marker in (*PROMPT_FIELDS, *PROMPT_SECTIONS):
            if marker not in text:
                findings.append(Finding("records", location, f"missing: {marker}"))
        captured = CAPTURED_AT.search(text)
        if "- Captured at (UTC):" in text and not captured:
            findings.append(Finding("records", location, CAPTURED_AT_MESSAGE))
        elif captured and captured.group(1).replace(":", "") != path.name[:18]:
            findings.append(Finding("records", location, "the file name does not carry the Captured at (UTC) time"))
    return findings


def rule_records(tree: Tree) -> list[Finding]:
    return [*_decision_findings(tree.root), *_link_findings(tree.root), *_prompt_findings(tree.root)]


RULES: tuple[tuple[str, Callable[[Tree], list[Finding]]], ...] = (
    ("layout", rule_layout),
    ("forbidden-files", rule_forbidden_files),
    ("ascii", rule_ascii),
    ("secrets", rule_secrets),
    ("independence", rule_independence),
    ("json", rule_json),
    ("ledger", rule_ledger),
    ("evidence", rule_evidence),
    ("milestones", rule_milestones),
    ("status", rule_status),
    ("records", rule_records),
)


def run_rules(tree: Tree) -> list[dict[str, Any]]:
    """The result of every rule on one tree.

    A rule that stops on a file it cannot read reports that file as its finding,
    so the remaining rules still run and the check never ends in a traceback.
    """
    results: list[dict[str, Any]] = []
    for name, rule in RULES:
        try:
            findings = rule(tree)
        except OSError as error:
            location = path_of(tree.root, error) or "."
            findings = [Finding(name, location, f"cannot be read: {reason_of(error)}")]
        results.append({"rule": name, "passed": not findings, "findings": [item.as_dict() for item in findings]})
    return results


def check_working_tree(root: Path, base: str | None = None) -> tuple[list[dict[str, Any]], int, list[str]]:
    """Every rule on the working tree: the results, the number of files scanned and the clock warnings."""
    tree = working_tree(root, base)
    return run_rules(tree), len(tree.files), clock_warnings(tree.root, utc_now())


def check_index(root: Path, base: str | None = None) -> tuple[list[dict[str, Any]], int, list[str]]:
    """Every rule on an export of the Git index, which is what the next commit will contain, and its clock warnings."""
    with tempfile.TemporaryDirectory() as scratch:
        tree = staged_tree(root, Path(scratch), base)
        return run_rules(tree), len(tree.files), clock_warnings(tree.root, utc_now())


def resolve_base(root: Path, revision: str) -> str:
    """The commit that `check --base` compares the ledger with: the merge base of HEAD and the revision.

    Events that reached the revision after the checked work forked from it are
    not in the checked tree, and their absence is not a deletion; every event of
    the commit where the two meet must still be there, unchanged. A revision
    that is not valid UTF-8 is refused: a check report could not store it in
    strict JSON, and the commit itself can always be named by its id.
    """
    if not in_git_work_tree(root):
        raise LedgerError("--base needs a Git work tree")
    if not revision or revision.startswith("-"):
        raise LedgerError(f"--base names no commit: {shown(revision)}")
    if _holds_unpaired_surrogate(revision):
        raise LedgerError(
            f"--base is not valid UTF-8, so a check report could not store it: {shown(revision)}; name the commit "
            "by its id instead"
        )
    commit = _git(root, "rev-parse", "--verify", "--quiet", f"{revision}^{{commit}}")
    if commit is None:
        raise LedgerError(f"--base names no commit of this repository: {shown(revision)}")
    head = _git(root, "rev-parse", "--verify", "--quiet", "HEAD^{commit}")
    if head is None:
        raise LedgerError("--base needs a commit at HEAD to compare with")
    meeting = _git(root, "merge-base", commit.strip(), head.strip())
    if meeting is None or not HEX_COMMIT.fullmatch(meeting.strip()):
        raise LedgerError(f"HEAD and {shown(revision)} have no commit in common, so --base has nothing to compare")
    return meeting.strip()


# --------------------------------------------------------------------------
# Traceability
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class TraceReport:
    """Coverage counts. Exempt rows were not chosen; informational rows state no obligation.

    retired names each check whose every cited requirement is out of scope by an
    accepted decision record, with those decisions. A retired check stays in
    the plan; the acceptance report of its milestone settles it as waived.
    """

    requirements: int
    exempt: int
    informational: int
    checks: int
    problems: tuple[str, ...]
    retired: tuple[tuple[str, tuple[str, ...]], ...] = ()

    @property
    def passed(self) -> bool:
        return not self.problems


def _column(header: Sequence[str], name: str) -> int | None:
    lowered = [cell.lower() for cell in header]
    return lowered.index(name) if name in lowered else None


def _unrecognized(document: str, cell: str) -> str:
    return f"unrecognized id in planning/{document}: {cell[:60]!a}"


def _exemption_decisions(applies: str) -> list[str]:
    """Decision numbers that an exemption cites; empty when the cell is not a well-formed exemption."""
    if not EXEMPT_APPLIES.match(applies):
        return []
    return sorted(set(ADR_CITATION.findall(applies)))


def _requirement_rows(
    text: str, problems: list[str]
) -> tuple[dict[str, str], dict[str, list[str]], dict[str, list[str]]]:
    """State of every requirement row, the exempt rows that cite each decision, and each row's out-of-scope decisions.

    A state is "required", "exempt" (taken out of scope by a decision) or "info"
    (the row states no obligation). The third map holds every row whose Applies
    cell starts with "not ", informational rows included, with the decision
    numbers it cites. Gaps found on the way are added to problems.
    """
    states: dict[str, str] = {}
    cited: dict[str, list[str]] = {}
    out_of_scope: dict[str, list[str]] = {}
    for header, cells, recognized in _id_rows(text, REQUIREMENT_ID, ("applies",)):
        identifier = cells[0]
        if not recognized:
            problems.append(_unrecognized("REQUIREMENTS.md", identifier))
            continue
        if identifier in states:
            problems.append(f"requirement {identifier} is defined more than once")
        applies_at, kind_at = _column(header, "applies"), _column(header, "kind")
        if applies_at is not None and applies_at < len(cells) and cells[applies_at].lower().startswith("not "):
            out_of_scope[identifier] = _exemption_decisions(cells[applies_at])
        if applies_at is None or applies_at >= len(cells):
            problems.append(f"requirement {identifier} has no Applies cell")
            states[identifier] = "required"
        elif kind_at is not None and kind_at < len(cells) and cells[kind_at].lower() == "info":
            states[identifier] = "info"
        elif cells[applies_at].lower().startswith("not "):
            states[identifier] = "exempt"
            numbers = _exemption_decisions(cells[applies_at])
            if not numbers:
                problems.append(f"requirement {identifier} is exempt without naming the decision (ADR NNNN)")
            for number in numbers:
                cited.setdefault(number, []).append(identifier)
        else:
            states[identifier] = "required"
    return states, cited, out_of_scope


def _exemption_gaps(root: Path, cited: dict[str, list[str]]) -> list[str]:
    """One gap for every cited decision record that is missing or not accepted, however many rows cite it."""
    states = decision_states(root)
    gaps: list[str] = []
    for number, rows in sorted(cited.items()):
        state = states.get(number)
        count = f"{len(rows)} requirement row{'' if len(rows) == 1 else 's'}"
        if state is None:
            gaps.append(f"ADR {number} does not exist under planning/decisions; it exempts {count} (first: {rows[0]})")
        elif state != "accepted":
            gaps.append(f"ADR {number} is {state}, not accepted; it exempts {count}")
    return gaps


def _retiring_decisions(cited: Sequence[str], out_of_scope: dict[str, list[str]], accepted: set[str]) -> list[str]:
    """The decisions that retire a check citing these requirements; empty when the check is not retired.

    A check is retired when every requirement it cites is out of scope by a
    decision record, and every such record is accepted.
    """
    groups = [out_of_scope.get(requirement, []) for requirement in cited]
    numbers = sorted({number for group in groups for number in group})
    if not cited or not all(groups) or not set(numbers) <= accepted:
        return []
    return numbers


def _plan_rows(
    text: str,
    required: dict[str, str],
    milestones: set[str],
    problems: list[str],
    out_of_scope: dict[str, list[str]],
    accepted: set[str],
) -> tuple[set[str], set[str], list[tuple[str, tuple[str, ...]]]]:
    """Check ids of the test plan, the requirement ids they cover and the retired checks; gaps go to problems."""
    checks: set[str] = set()
    covered: set[str] = set()
    retired: list[tuple[str, tuple[str, ...]]] = []
    for header, cells, recognized in _id_rows(text, CHECK_ID, ("milestone", "requirements")):
        identifier = cells[0]
        if not recognized:
            problems.append(_unrecognized("TEST_PLAN.md", identifier))
            continue
        if identifier in checks:
            problems.append(f"check {identifier} is defined more than once")
        checks.add(identifier)
        milestone_at, requirements_at = _column(header, "milestone"), _column(header, "requirements")
        if milestone_at is None or requirements_at is None or max(milestone_at, requirements_at) >= len(cells):
            problems.append(f"check {identifier} needs Milestone and Requirements cells")
            continue
        for milestone in split_ids(cells[milestone_at]):
            if milestone not in milestones:
                problems.append(f"check {identifier} names unknown milestone {milestone}")
        if not split_ids(cells[milestone_at]):
            problems.append(f"check {identifier} has no milestone")
        cited = split_ids(cells[requirements_at])
        if not cited:
            problems.append(f"check {identifier} covers no requirement")
        for requirement in cited:
            if requirement not in required:
                problems.append(f"check {identifier} cites unknown requirement {requirement}")
            covered.add(requirement)
        decisions = _retiring_decisions(cited, out_of_scope, accepted)
        if decisions:
            retired.append((identifier, tuple(decisions)))
    return checks, covered, sorted(retired)


def trace(root: Path) -> TraceReport:
    """Coverage of requirements by checks and of checks by milestones, and the checks a decision retired."""
    requirements_path = root / "planning" / "REQUIREMENTS.md"
    plan_path = root / "planning" / "TEST_PLAN.md"
    if not requirements_path.is_file():
        return TraceReport(0, 0, 0, 0, ("planning/REQUIREMENTS.md is missing",))
    problems: list[str] = []
    register = requirements_path.read_bytes().decode("utf-8", errors="replace")
    required, cited, out_of_scope = _requirement_rows(register, problems)
    if not required:
        problems.append("planning/REQUIREMENTS.md defines no requirement rows")
    problems.extend(_exemption_gaps(root, cited))

    try:
        milestones = {item.id for item in load_milestones(root)}
    except LedgerError as error:
        milestones = set()
        problems.append(str(error))

    checks: set[str] = set()
    retired: list[tuple[str, tuple[str, ...]]] = []
    if not plan_path.is_file():
        problems.append("planning/TEST_PLAN.md is missing; no requirement has a check yet")
    else:
        plan_text = plan_path.read_bytes().decode("utf-8", errors="replace")
        accepted = {number for number, state in decision_states(root).items() if state == "accepted"}
        checks, covered, retired = _plan_rows(plan_text, required, milestones, problems, out_of_scope, accepted)
        for identifier, state in sorted(required.items()):
            if state == "required" and identifier not in covered:
                problems.append(f"requirement {identifier} has no check")

    states = list(required.values())
    counts = (len(required), states.count("exempt"), states.count("info"), len(checks))
    return TraceReport(*counts, tuple(problems), tuple(retired))


# --------------------------------------------------------------------------
# Commands
# --------------------------------------------------------------------------


def command_status(root: Path, _arguments: argparse.Namespace) -> int:
    content = render_status(root)
    replace_file(root / "planning" / "STATUS.md", content.encode("ascii"))
    emit(content, end="")
    return 0


def command_check(root: Path, arguments: argparse.Namespace) -> int:
    base = resolve_base(root, arguments.base) if arguments.base is not None else None
    if base is not None:
        emit(f"base: the ledger is also compared with {base}, where HEAD and {shown(arguments.base)} meet")
    results, scanned, warnings = check_index(root, base) if arguments.staged else check_working_tree(root, base)
    failed = [item for item in results if not item["passed"]]
    for item in results:
        emit(f"{'PASS' if item['passed'] else 'FAIL'}  {item['rule']}")
        for finding in item["findings"]:
            emit(f"      {finding['path']}: {finding['message']}")
    for warning in warnings:  # a warning never fails the check
        emit(f"WARN  {warning}")
    scope = "files in the index" if arguments.staged else "files"
    emit(f"{len(results) - len(failed)} of {len(results)} rules passed; {scanned} {scope} scanned")
    if arguments.record:
        moment = utc_now()
        state = git_state(root)  # taken once, so that the report and its event agree
        report: dict[str, Any] = {
            "schema": REPORT_SCHEMA,
            "generated_at_utc": moment.strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
            "git": state,
            "files_scanned": scanned,
            "passed": not failed,
            "rules": results,
        }
        if base is not None:
            report["base"] = {"revision": arguments.base, "commit": base}
        data = json_document(report, "check report")
        directory = root / "planning" / "evidence"
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / f"check-{moment.strftime(STAMP_FORMAT)}.json"
        relative = target.relative_to(root).as_posix()
        try:
            write_new_file(target, data)
        except FileExistsError as error:
            raise LedgerError(f"a check report named {relative} exists already and is never overwritten") from error
        except OSError as error:
            reason = reason_of(error)
            raise LedgerError(f"the check report could not be written ({reason}); nothing was recorded") from error
        outcome = "passed" if not failed else f"failed {len(failed)} of {len(results)} rules"
        summary = f"Repository check {outcome}; {scanned} files scanned"
        if base is not None:
            summary += f"; ledger also compared with {base[:12]}"
        try:
            event = append_event(root, "check", summary, [relative], now=moment, git=state)
        except (LedgerError, OSError) as error:
            # A report that no event pins is not evidence; it is not left behind to be committed.
            with contextlib.suppress(OSError):
                target.unlink()
            reason = str(error) if isinstance(error, LedgerError) else reason_of(error)
            raise LedgerError(f"{reason}; the check report was not kept") from error
        emit(f"recorded {event.relative_to(root).as_posix()}")
    return 1 if failed else 0


def command_trace(root: Path, _arguments: argparse.Namespace) -> int:
    report = trace(root)
    emit(
        f"requirements: {report.requirements} "
        f"({report.exempt} exempt by decision, {report.informational} informational)"
    )
    emit(f"checks: {report.checks}" + (f" ({len(report.retired)} retired by decision)" if report.retired else ""))
    for identifier, decisions in report.retired:
        named = ", ".join(f"ADR {number}" for number in decisions)
        emit(f"RETIRED {identifier}: every requirement it cites is out of scope by {named}; settle it as waived")
    for problem in report.problems:
        emit(f"GAP   {problem}")
    emit("traceability: complete" if report.passed else f"traceability: {len(report.problems)} gaps")
    return 0 if report.passed else 1


def command_record(root: Path, arguments: argparse.Namespace) -> int:
    if arguments.kind == WITHDRAWAL:
        if arguments.path is None or (arguments.withdraws is None) == (arguments.cited_by is None):
            raise LedgerError(
                "--kind withdrawal needs --path <path> and either --withdraws <event id>, for a pin, or "
                "--cited-by <acceptance report>, for a citation"
            )
        if arguments.evidence:
            raise LedgerError("a withdrawal pins no evidence; record the corrected file in a new event after it")
        summary = validate_summary(arguments.summary)  # refused before the ledger is read
        if arguments.withdraws is not None:
            detail = withdrawal_detail(root, arguments.withdraws, arguments.path)
        else:
            detail = citation_withdrawal_detail(root, arguments.cited_by, arguments.path)
        event = append_event(root, WITHDRAWAL, summary, extra={"withdraws": detail})
    else:
        if arguments.withdraws is not None or arguments.cited_by is not None or arguments.path is not None:
            raise LedgerError("--withdraws, --cited-by and --path belong to --kind withdrawal only")
        event = append_event(root, arguments.kind, arguments.summary, arguments.evidence)
    emit(f"recorded {event.relative_to(root).as_posix()}")
    return 0


def _require_settled(root: Path, milestone: Milestone, evidence: Sequence[dict[str, str]]) -> str:
    """Refuse to complete a milestone unless its dependencies and its acceptance report allow it.

    Returns the line that states what was settled, to be printed once the event is written.
    """
    reports = sorted({item["path"] for item in evidence if is_acceptance_report(root, item["path"])})
    if len(reports) != 1:
        raise LedgerError(COMPLETE_NEEDS_REPORT)
    states = milestone_status(root)
    for dependency in milestone.depends_on:
        if states.get(dependency, ("pending", ""))[0] != "complete":
            raise LedgerError(f"{milestone.id} depends on {dependency}, which is not complete")
    problems = acceptance_problems(root, milestone.id, reports[0])
    for problem in problems:
        emit(f"GAP   {problem}", error=True)
    if problems:
        raise LedgerError(f"the acceptance report does not settle every exit check of {milestone.id}")
    gaps = trace(root).problems
    if gaps:
        raise LedgerError(
            f"{milestone.id} cannot be completed while the trace command reports {len(gaps)} gap(s) in the plan"
        )
    settled = (read_json_object(root / reports[0]) or {}).get("checks", [])
    waived = sum(1 for item in settled if item.get("status") == "waived")
    return f"{milestone.id}: {len(settled)} exit checks settled; {waived} waived by decision"


def command_milestone(root: Path, arguments: argparse.Namespace) -> int:
    definitions = {item.id: item for item in load_milestones(root)}
    if arguments.id not in definitions:
        raise LedgerError(f"unknown milestone: {arguments.id}")
    summary = validate_summary(arguments.summary)  # refused before anything is judged or printed
    completes = arguments.status == "complete"
    # A completion judges the citations of its report itself and names every gap, so they are judged here otherwise.
    entries = _unique_entries(
        evidence_entry(root, item, "milestone", citations=not completes) for item in arguments.evidence
    )
    settled = _require_settled(root, definitions[arguments.id], entries) if completes else None
    event = append_event(
        root,
        "milestone",
        summary,
        [entry["path"] for entry in entries],
        extra={"milestone": {"id": arguments.id, "status": arguments.status}},
    )
    if settled:
        emit(settled)
    emit(f"recorded {event.relative_to(root).as_posix()}")
    return 0


def _run_summary(label: str, exit_code: int) -> str:
    return f"Run '{label}' exited with status {exit_code}"


def command_run(root: Path, arguments: argparse.Namespace) -> int:
    command = list(arguments.command)
    if command[:1] == ["--"]:
        command = command[1:]
    if not command:
        raise LedgerError("no command given after --")
    label = validate_summary(arguments.label)
    try:
        # Refused now, not after the command has run and its exit status would be lost.
        validate_summary(_run_summary(label, WIDEST_EXIT_STATUS))
    except LedgerError as error:
        raise LedgerError(f"the label does not fit the recorded summary: {error}") from error
    require_clock_after(ledger_tips(root), utc_now())  # for the same reason
    started = time.monotonic()
    try:
        exit_code = subprocess.run(command, cwd=root, check=False).returncode
    except (OSError, ValueError) as error:
        detail = error.strerror if isinstance(error, OSError) and error.strerror else str(error)
        emit(f"the command could not be started: {detail}", error=True)
        exit_code = 127
    duration = round(time.monotonic() - started, 3)
    event = append_event(
        root,
        "run",
        _run_summary(label, exit_code),
        extra={"run": {"label": label, "exit_code": exit_code, "duration_seconds": duration}},
    )
    emit(f"recorded {event.relative_to(root).as_posix()}")
    return exit_code


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="workflow.py", description="Development ledger for Assignment 4.")
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(__file__).resolve().parent.parent,
        help="assignment directory (default: the parent of scripts/)",
    )
    commands = parser.add_subparsers(dest="command_name", required=True)

    commands.add_parser("status", help="regenerate planning/STATUS.md").set_defaults(handler=command_status)

    check = commands.add_parser("check", help="repository hygiene and ledger integrity")
    check.add_argument("--record", action="store_true", help="store the report and append a check event")
    check.add_argument("--no-record", action="store_true", help="read-only is the default; this flag changes nothing")
    check.add_argument(
        "--staged",
        action="store_true",
        help="run every rule on the Git index instead of the working tree: what the next commit will contain",
    )
    check.add_argument(
        "--base",
        metavar="REVISION",
        help="also report every event of the commit where HEAD and REVISION meet that the checked tree lacks, "
        "changed or renamed",
    )
    check.set_defaults(handler=command_check)

    commands.add_parser("trace", help="requirement, check and milestone coverage").set_defaults(handler=command_trace)

    record = commands.add_parser("record", help="append a prompt, decision, change, note or withdrawal event")
    record.add_argument("--kind", required=True, choices=RECORD_KINDS)
    record.add_argument("--summary", required=True)
    record.add_argument("--evidence", action="append", default=[], help="file to hash and link; repeatable")
    record.add_argument(
        "--withdraws", metavar="EVENT", help="with --kind withdrawal: the id of the event whose pin is released"
    )
    record.add_argument(
        "--cited-by",
        metavar="REPORT",
        help="with --kind withdrawal, instead of --withdraws: the acceptance report whose citation is released",
    )
    record.add_argument(
        "--path",
        metavar="PATH",
        help="with --kind withdrawal: the path that the event pins, or that the report cites, in any spelling of it",
    )
    record.set_defaults(handler=command_record)

    milestone = commands.add_parser("milestone", help="append a milestone status event")
    milestone.add_argument("--id", required=True)
    milestone.add_argument("--status", required=True, choices=MILESTONE_STATES)
    milestone.add_argument("--summary", required=True)
    milestone.add_argument("--evidence", action="append", default=[], help="file to hash and link; repeatable")
    milestone.set_defaults(handler=command_milestone)

    run = commands.add_parser("run", help="run a command and record its label, exit status and duration")
    run.add_argument("--label", required=True)
    run.add_argument("command", nargs=argparse.REMAINDER, help="the command, after --")
    run.set_defaults(handler=command_run)
    return parser


def _appends_events(arguments: argparse.Namespace) -> bool:
    """True for a command that appends to the ledger without reading planning/milestones.json first."""
    name = arguments.command_name
    return name in ("record", "run") or (name == "check" and bool(arguments.record))


def main(argv: Sequence[str] | None = None) -> int:
    arguments = build_parser().parse_args(argv)
    root = arguments.root.resolve()
    if arguments.command_name == "check" and arguments.record and (arguments.no_record or arguments.staged):
        emit("error: --record cannot be combined with --no-record or --staged", error=True)
        return 2
    try:
        if not root.is_dir():
            raise LedgerError(f"no such assignment directory: {arguments.root}")
        if _appends_events(arguments) and not (root / "planning" / "milestones.json").is_file():
            # A mistyped --root would otherwise start a second ledger outside the assignment.
            raise LedgerError(f"not an assignment directory, as it has no planning/milestones.json: {arguments.root}")
        return int(arguments.handler(root, arguments))
    except LedgerError as error:
        emit(f"error: {error}", error=True)
    except OSError as error:
        path = path_of(root, error)
        emit(f"error: {reason_of(error)}" + (f": {path}" if path else ""), error=True)
    return 2


if __name__ == "__main__":
    sys.exit(main())
