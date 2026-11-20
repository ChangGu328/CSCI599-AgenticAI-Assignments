#!/usr/bin/env python3
"""Development ledger for CSCI 599 Assignment 4.

Standard library only. The tool works from a Git checkout and from a plain copy
of the assignment directory (for example an extracted submission archive).

Commands:
  status     regenerate planning/STATUS.md from milestones.json and the ledger
  check      repository hygiene and ledger integrity; read-only unless --record;
             --staged judges the Git index, which is what the next commit holds
  trace      requirement -> check -> milestone coverage; read-only
  record     append a prompt, decision, change or note event
  milestone  append a milestone status event
  run        run a command and append its label, exit status and duration

The ledger never stores command arguments, environment variables, standard
output or standard error. Summaries are refused when they are not ASCII or when
they look like a credential. Every event names the ledger tips it was written
after, so a deleted event leaves a missing predecessor behind.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePath, PurePosixPath
from typing import IO, Any, TypeGuard

LEDGER_SCHEMA = "a4-ledger/1"
MILESTONE_SCHEMA = "a4-milestones/1"
REPORT_SCHEMA = "a4-check-report/1"
ACCEPTANCE_SCHEMA = "a4-acceptance/1"
# Only records and reports can be evidence. A plan, a status page or a source file
# keeps changing and must never be pinned by a digest.
EVIDENCE_ROOTS = (("planning", "evidence"), ("planning", "decisions"), ("planning", "prompts"))
COMPLETE_NEEDS_REPORT = (
    "a completed milestone needs exactly one acceptance report under planning/evidence/ "
    f"(a JSON file with schema {ACCEPTANCE_SCHEMA}) among its evidence"
)
ACCEPTANCE_SHAPE = f"the acceptance report is not a JSON object with schema {ACCEPTANCE_SCHEMA} and a list of checks"

COMMANDS = ("status", "check", "trace", "record", "milestone", "run")
RECORD_KINDS = ("prompt", "decision", "change", "note")
EVENT_KINDS = (*RECORD_KINDS, "check", "milestone", "run")
MILESTONE_STATES = ("pending", "in_progress", "complete", "blocked")

SUMMARY_LIMIT = 300
# The widest exit status a platform reports; a run label must leave room for it.
WIDEST_EXIT_STATUS = -(2**31)
STAMP_FORMAT = "%Y%m%dT%H%M%S%fZ"
EVENT_NAME = re.compile(r"^(\d{8}T\d{12}Z)-([a-z]+)-([0-9a-f]{10})\.json$", re.ASCII)
EVENT_ID = re.compile(r"\d{8}T\d{12}Z-[a-z]+-[0-9a-f]{10}", re.ASCII)
HEX_64 = re.compile(r"^[0-9a-f]{64}$")
# Files that may sit in the ledger directory without being events.
LEDGER_EXTRAS = frozenset({".gitkeep", ".DS_Store"})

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

# The one line that may hold a character outside ASCII (ADR 0010): an attribution
# comment written as the handout prints it, "Adapted from <URL> <long dash>
# <rationale>", with U+2014 between the source URL and the rationale. The dash
# is built at run time so that this file stays ASCII.
ATTRIBUTION_DASH = chr(0x2014)
ATTRIBUTION_LINE = re.compile(
    r"(?<![0-9A-Za-z])Adapted from https?://[!-~]+ " + ATTRIBUTION_DASH + r" [!-~][ -~]*$", re.ASCII
)
# In PROCESS_LOG.md only (ADR 0021): an attribution entry of the process-log template,
# "<path> <long dash> <description>", optionally a list item and the path in backticks.
# The path holds a slash or a dot, so that ordinary prose does not match.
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

# File names that must never be tracked or shipped.
FORBIDDEN_NAMES = (
    ("environment file", re.compile(r"^\.env(?!\.example$)(\..+)?$")),
    ("private key file", re.compile(r".*\.(pem|p12|pfx|key)$")),
    ("ssh private key", re.compile(r"^id_(rsa|dsa|ecdsa|ed25519)$")),
    ("oauth or sign-in state", re.compile(r"^(auth|token|tokens|credentials)\.json$")),
    ("oauth client file", re.compile(r"^client_secret.*\.json$")),
    ("service account file", re.compile(r"^service[-_]?account.*\.json$")),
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
    # skipped when it starts with "{", "${", "<", "%" or "*", or when it is the
    # word PASSWORD or REDACTED in any case.
    (
        "url with embedded credentials",
        re.compile(r"\b[a-z][a-z0-9+.-]*://[^/\s:@]+:(?![{<%*]|\$\{|(?i:password|redacted)@)[^/\s:@]+@"),
    ),
)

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
    index of that repository instead of its working tree.
    """

    root: Path
    files: tuple[str, ...]
    repository: Path | None = None
    staged: bool = False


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
    return [name for name, pattern in SECRET_PATTERNS if pattern.search(text)]


def forbidden_labels(name: str) -> list[str]:
    """Why a file name must never be tracked or shipped; empty for an ordinary name."""
    return [label for label, pattern in FORBIDDEN_NAMES if pattern.match(name)]


def is_binary(relative: str) -> bool:
    return PurePosixPath(relative).suffix.lower() in BINARY_SUFFIXES


def plain(text: str) -> str:
    """The text with every non-ASCII character written as a backslash escape."""
    return text.encode("ascii", "backslashreplace").decode("ascii")


def shown(text: str) -> str:
    """The text itself when it is printable ASCII, otherwise its ascii() form."""
    return text if text.isascii() and text.isprintable() else ascii(text)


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


def is_digest_entry(entry: object) -> TypeGuard[dict[str, str]]:
    """True for an object that holds exactly a relative path that stays inside and a SHA-256 digest."""
    if not isinstance(entry, dict) or set(entry) != {"path", "sha256"}:
        return False
    path, digest = entry["path"], entry["sha256"]
    if not isinstance(path, str) or not isinstance(digest, str) or not HEX_64.match(digest):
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


def _run_git(root: Path, *arguments: str, index: Path | None = None) -> subprocess.CompletedProcess[bytes] | None:
    """A finished Git query, or None when Git cannot be run.

    Every query is read-only for the repository. --no-optional-locks keeps a
    status query from refreshing the index file as a side effect; a query that
    refreshes it regardless is pointed at a private copy through index.
    """
    environment = {**os.environ, "GIT_INDEX_FILE": str(index)} if index else None
    try:
        return subprocess.run(
            ["git", "--no-optional-locks", "-C", str(root), *arguments],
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


def git_state(root: Path) -> dict[str, Any]:
    """Branch, revision and dirty flag of the assignment directory; nulls outside Git."""
    if not in_git_work_tree(root):
        return {"branch": None, "revision": None, "dirty": None}
    branch = _git(root, "rev-parse", "--abbrev-ref", "HEAD")
    revision = _git(root, "rev-parse", "HEAD")
    status = _git(root, "status", "--porcelain", "--", ".")
    return {
        "branch": branch.strip() if branch else None,
        "revision": revision.strip() if revision else None,
        "dirty": bool(status.strip()) if status is not None else None,
    }


def _is_candidate(path: Path) -> bool:
    """True for a regular file and for a symbolic link, whatever the link points at."""
    return path.is_symlink() or path.is_file()


def candidate_files(root: Path, in_git: bool) -> list[str]:
    """Reviewed files as POSIX paths relative to the assignment directory.

    Inside Git: tracked files plus untracked files that are not ignored.
    Outside Git: every file except those under SKIP_DIRECTORIES.
    Symbolic links are listed too, dangling ones and links to directories
    included, so that the rule against links sees every one of them.
    """
    if in_git:
        listing = _git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", ".")
        if listing is not None:
            listed = {name for name in listing.split("\0") if name}
            return sorted(name for name in listed if _is_candidate(root / name))
    found: list[str] = []
    for directory, subdirectories, names in root.walk():
        subdirectories[:] = [name for name in subdirectories if name not in SKIP_DIRECTORIES]
        for name in names:
            path = directory / name
            if name != ".DS_Store" and path.suffix != ".pyc" and _is_candidate(path):
                found.append(path.relative_to(root).as_posix())
    return sorted(found)


def working_tree(root: Path) -> Tree:
    """The assignment directory as it is on disk."""
    in_git = in_git_work_tree(root)
    return Tree(root, tuple(candidate_files(root, in_git)), repository=root if in_git else None)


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
        """Write a blob into a file block by block, so that a large deliverable is never held in memory."""
        stdout, remaining = self._request(object_id)
        with destination.open("wb") as handle:
            while remaining:
                block = stdout.read(min(remaining, 1 << 20))
                if not block:
                    raise LedgerError(f"the staged content ended early: object {object_id}")
                handle.write(block)
                remaining -= len(block)
        stdout.read(1)  # one line feed follows every object


def export_index(root: Path, target: Path) -> list[str]:
    """Write the index of the assignment directory into target and return the exported paths.

    The export is what the next commit will hold for this directory: every
    staged file with its staged bytes and every staged symbolic link as a link.
    Nothing is written into the repository.
    """
    entries = index_entries(root)
    with BlobReader(root) as blobs:
        for entry in entries:
            destination = target / entry.path
            destination.parent.mkdir(parents=True, exist_ok=True)
            if entry.mode == LINK_MODE:
                destination.symlink_to(os.fsdecode(blobs.read(entry.object_id)))
            else:
                blobs.copy(entry.object_id, destination)
    return sorted(entry.path for entry in entries)


def staged_tree(root: Path, target: Path) -> Tree:
    """The index of the assignment directory, exported into target, as the tree a check judges."""
    return Tree(target, tuple(export_index(root, target)), repository=root, staged=True)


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


def _evidence_refusal(root: Path, relative: PurePath) -> str | None:
    """Why a file inside the assignment directory cannot be evidence, or None when it can.

    Evidence is pinned by its digest for good, so a file that a commit would not
    carry, or that must never be committed, is refused before it is recorded.
    """
    if relative.parts[:2] == ("planning", "events"):
        return "an event cannot be evidence for another event"
    if relative.parts[:2] not in EVIDENCE_ROOTS or len(relative.parts) < 3:
        return "evidence must lie under planning/evidence, planning/decisions or planning/prompts"
    if not _spelled_as_listed(root, relative):
        return "evidence path is not spelled as the directory lists it"
    skipped = [part for part in relative.parts[:-1] if part in SKIP_DIRECTORIES]
    if skipped:
        return f"evidence lies under {skipped[0]}/, a directory that is never reviewed or shipped"
    labels = forbidden_labels(relative.name)
    if labels:
        return f"evidence has a forbidden file name ({labels[0]})"
    if in_git_work_tree(root) and git_ignores(root, relative.as_posix()):
        return "evidence is ignored by Git, so a commit would not carry it"
    return None


def evidence_entry(root: Path, raw: str) -> dict[str, str]:
    """A path and SHA-256 pair for a file inside the assignment directory that may be evidence."""
    candidate = Path(raw)
    resolved = (candidate if candidate.is_absolute() else root / candidate).resolve()
    try:
        relative = resolved.relative_to(root.resolve())
    except ValueError as error:
        raise LedgerError(f"evidence is outside the assignment directory: {raw}") from error
    if not resolved.is_file():
        raise LedgerError(f"evidence file does not exist: {raw}")
    refusal = _evidence_refusal(root, relative)
    if refusal:
        raise LedgerError(f"{refusal}: {raw}")
    return {"path": relative.as_posix(), "sha256": sha256_file(resolved)}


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
    by the first event written after their merge.
    """
    events = load_events(root)
    named = {identifier for _name, event in events for identifier in _predecessors(event)}
    present = {name.removesuffix(".json") for name, _event in events if EVENT_NAME.match(name)}
    return sorted(present - named)


def append_event(
    root: Path,
    kind: str,
    summary: str,
    evidence: Sequence[str] = (),
    extra: dict[str, Any] | None = None,
    now: dt.datetime | None = None,
) -> Path:
    """Write one sealed event file and return its path. Existing files are never touched."""
    if kind not in EVENT_KINDS:
        raise LedgerError(f"unknown event kind: {kind}")
    moment = now or utc_now()
    event: dict[str, Any] = {
        "schema": LEDGER_SCHEMA,
        "kind": kind,
        "recorded_at_utc": moment.strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
        "summary": validate_summary(summary),
        "git": git_state(root),
        "evidence": [evidence_entry(root, item) for item in evidence],
        "previous": ledger_tips(root),
    }
    if extra:
        event.update(extra)
    stamp = moment.strftime(STAMP_FORMAT)
    seal = compute_seal({**event, "id": ""})
    event["id"] = f"{stamp}-{kind}-{seal[:10]}"
    event["seal"] = compute_seal(event)
    directory = events_directory(root)
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"{stamp}-{kind}-{seal[:10]}.json"
    try:
        with target.open("x", encoding="ascii") as handle:
            handle.write(json.dumps(event, indent=2, sort_keys=True, ensure_ascii=True) + "\n")
    except FileExistsError as error:
        raise LedgerError(f"an identical event already exists: {target.name}") from error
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
        if not isinstance(identifier, str) or not MILESTONE_ID.match(identifier):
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
    """Latest recorded state and its event id for every milestone that has one."""
    latest: dict[str, tuple[str, str]] = {}
    for _name, event in load_events(root):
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
        match = ADR_NAME.match(path.name)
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
    return [
        Finding("layout", relative, "required file is missing")
        for relative in REQUIRED_PATHS
        if not (tree.root / relative).is_file()
    ]


def rule_forbidden_files(tree: Tree) -> list[Finding]:
    findings: list[Finding] = []
    for relative in tree.files:
        for label in forbidden_labels(PurePosixPath(relative).name):
            findings.append(Finding("forbidden-files", relative, f"{label} must not be tracked or shipped"))
        if (tree.root / relative).is_symlink():
            findings.append(Finding("forbidden-files", relative, "symbolic links are not allowed"))
    if tree.repository is not None:
        listing = _git(tree.repository, "ls-files", "-z", "--cached", "--ignored", "--exclude-standard", "--", ".")
        for relative in sorted(name for name in (listing or "").split("\0") if name):
            findings.append(Finding("forbidden-files", relative, "tracked although an ignore rule excludes it"))
    return findings


def rule_json(tree: Tree) -> list[Finding]:
    findings: list[Finding] = []
    documents = [relative for relative in tree.files if PurePosixPath(relative).suffix.lower() == ".json"]
    for relative, data in _contents(tree, "json", documents, findings):
        try:
            json.loads(data.decode("utf-8"))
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

    One kind of line is exempt (ADR 0010): an attribution comment in the format
    the handout prints, whose long dash is the only character outside ASCII.
    """
    findings = [
        Finding("ascii", relative, "the path is not ASCII") for relative in tree.files if not relative.isascii()
    ]
    texts = [relative for relative in tree.files if not is_binary(relative)]
    for relative, data in _contents(tree, "ascii", texts, findings):
        line = first_non_ascii_line(data, PurePosixPath(relative).name == PROCESS_LOG_NAME)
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
    """Problems of the fields that only a milestone event or a run event carries."""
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
    """Problems of one event file, without looking at the evidence or the predecessors it names."""
    match = EVENT_NAME.match(name)
    if not match:
        return ["the file name does not follow <stamp>-<kind>-<seal prefix>.json"]
    if event is None:
        return ["the file is not a JSON object in ASCII"]
    stamp, kind, prefix = match.groups()
    return [
        *_identity_problems(event, name, stamp, kind, prefix),
        *_body_problems(event),
        *_detail_problems(event, kind),
    ]


def _changes_since_head(repository: Path, staged: bool) -> str | None:
    """Status and path of every ledger file that differs from the last commit, separated by NUL.

    The index is compared when staged, otherwise the working tree. For the
    working tree Git refreshes its index file when a file was merely touched,
    and with that switched off it reports the touched file as modified. So Git
    is given a private copy of the index, and the repository stays as it was.
    """
    query = ("--name-status", "-z", "--relative", "-M", "--diff-filter=DMRT", "HEAD", "--", "planning/events")
    if staged:
        return _git(repository, "diff", "--cached", *query)
    located = _git(repository, "rev-parse", "--path-format=absolute", "--git-path", "index")
    if located is None or not Path(located.rstrip("\n")).is_file():
        return _git(repository, "diff", *query)  # no index file, or a Git too old to name it
    with tempfile.TemporaryDirectory() as scratch:
        private = Path(shutil.copy2(located.rstrip("\n"), Path(scratch) / "index"))
        return _git(repository, "diff", *query, index=private)


def _committed_event_findings(tree: Tree) -> list[Finding]:
    """Committed ledger files that were deleted, modified or renamed since the last commit.

    The chain of predecessors cannot show that a tip was removed, and a seal
    does not cover the bytes around the JSON object. Git can show both: the
    working tree, or the index when staged, is compared with HEAD. Outside Git,
    and before the first commit, there is nothing to compare with.
    """
    repository = tree.repository
    if repository is None or _git(repository, "rev-parse", "--verify", "--quiet", "HEAD^{commit}") is None:
        return []
    listing = _changes_since_head(repository, tree.staged)
    if listing is None:
        return [Finding("ledger", "planning/events", "the ledger cannot be compared with the last commit")]
    findings: list[Finding] = []
    fields = iter(listing.split("\0"))
    for status in fields:
        path = next(fields, "")
        if status.startswith("R"):
            message = f"the committed event was renamed to {shown(next(fields, ''))}"
        else:
            message = "the committed event was deleted" if status == "D" else "the committed event was modified"
        if path and PurePosixPath(path).name not in LEDGER_EXTRAS:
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
            kind = "directory" if path.is_dir() else "file"
            findings.append(Finding("ledger", f"planning/events/{path.name}", f"unexpected {kind} in the ledger"))
    return findings


def rule_ledger(tree: Tree) -> list[Finding]:
    events = load_events(tree.root)
    sealed = [
        Finding("ledger", f"planning/events/{name}", problem)
        for name, event in events
        for problem in _event_findings(name, event)
    ]
    return [*sealed, *_chain_findings(events), *_stray_findings(tree.root), *_committed_event_findings(tree)]


def rule_evidence(tree: Tree) -> list[Finding]:
    findings: list[Finding] = []
    for name, event in load_events(tree.root):
        if not event or not isinstance(event.get("evidence"), list):
            continue
        for entry in event["evidence"]:
            if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
                continue
            problem = digest_problem(tree.root, entry["path"], entry.get("sha256"))
            if problem:
                message = f"referenced file {problem}: {entry['path']}"
                findings.append(Finding("evidence", f"planning/events/{name}", message))
    return findings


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
            elif pattern.match(cells[0]):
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


def _pass_evidence_problem(root: Path, report: str, item: object) -> str | None:
    """Why one evidence entry of a passed check does not hold, as a phrase that follows the check id."""
    if not is_digest_entry(item):
        return "has an evidence entry that is not an object with path and sha256"
    path = PurePosixPath(item["path"])
    if path.parts[:2] != ("planning", "evidence") or len(path.parts) < 3 or path == PurePosixPath(report):
        return f"cites evidence that is not a file under planning/evidence/ other than the report: {item['path']}"
    problem = digest_problem(root, item["path"], item["sha256"])
    return f"cites evidence that {problem}: {item['path']}" if problem else None


def _settlement_problems(root: Path, report: str, entry: dict[str, Any]) -> list[str]:
    """Why one check entry of an acceptance report is neither a pass with evidence nor a waiver by decision."""
    identifier, status = entry["id"], entry.get("status")
    if status == "pass":
        evidence = entry.get("evidence")
        if not isinstance(evidence, list) or not evidence:
            return [f"check {identifier} passes without evidence"]
        problems = [_pass_evidence_problem(root, report, item) for item in evidence]
        return [f"check {identifier} {problem}" for problem in problems if problem]
    if status == "waived":
        match = WAIVER_DECISION.match(str(entry.get("decision", "")))
        if not match or decision_states(root).get(match.group(1)) != "accepted":
            return [f"check {identifier} is waived without an accepted decision record (decision: ADR NNNN)"]
        return []
    return [f"check {identifier} has status {status!r}; use pass or waived"]


def acceptance_problems(root: Path, milestone: str, relative: str) -> list[str]:
    """Why an acceptance report does not settle every exit check of the milestone.

    A report names its schema and milestone and lists one entry per exit check:
    {"id", "status": "pass", "evidence": [{"path", "sha256"}, ...]} with files
    under planning/evidence/ other than the report itself, or
    {"id", "status": "waived", "decision": "ADR NNNN"}. The evidence of a passed
    check is hashed again on each call, so a file that changed after the report
    was written reopens the milestone.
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
    seen: set[str] = set()
    for entry in report["checks"]:
        if not isinstance(entry, dict) or not isinstance(entry.get("id"), str):
            problems.append("a check entry has no id")
            continue
        if entry["id"] in seen:
            problems.append(f"check {entry['id']} is listed more than once")
        seen.add(entry["id"])
        problems.extend(_settlement_problems(root, relative, entry))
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
    for name, event in load_events(root):
        if not event or event.get("kind") != "milestone" or not isinstance(event.get("milestone"), dict):
            continue
        identifier = event["milestone"].get("id")
        if not isinstance(identifier, str) or identifier not in known:
            findings.append(Finding("milestones", f"planning/events/{name}", f"unknown milestone: {identifier}"))
        else:
            latest[identifier] = (name, event)
    # Only the latest state of a milestone is judged: a later event supersedes an earlier one.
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
        paths = [str(entry.get("path", "")) for entry in entries if isinstance(entry, dict)]
        reports = [path for path in paths if is_acceptance_report(root, path)]
        if len(reports) != 1:
            findings.append(Finding("milestones", location, COMPLETE_NEEDS_REPORT))
            continue
        for problem in acceptance_problems(root, identifier, reports[0]):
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
        match = ADR_NAME.match(path.name)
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
            findings.append(Finding("records", location, "not linked from the decision index in planning/README.md"))
    return findings


def _prompt_findings(root: Path) -> list[Finding]:
    findings: list[Finding] = []
    for path in _markdown_files(root / "planning" / "prompts"):
        location = f"planning/prompts/{path.name}"
        if not PROMPT_NAME.match(path.name):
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


def check_working_tree(root: Path) -> tuple[list[dict[str, Any]], int]:
    """Every rule on the working tree: the results and the number of files scanned."""
    tree = working_tree(root)
    return run_rules(tree), len(tree.files)


def check_index(root: Path) -> tuple[list[dict[str, Any]], int]:
    """Every rule on an export of the Git index, which is what the next commit will contain."""
    with tempfile.TemporaryDirectory() as scratch:
        tree = staged_tree(root, Path(scratch))
        return run_rules(tree), len(tree.files)


# --------------------------------------------------------------------------
# Traceability
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class TraceReport:
    """Coverage counts. Exempt rows were not chosen; informational rows state no obligation."""

    requirements: int
    exempt: int
    informational: int
    checks: int
    problems: tuple[str, ...]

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


def _requirement_rows(text: str, problems: list[str]) -> tuple[dict[str, str], dict[str, list[str]]]:
    """State of every requirement row, and the exempt rows that cite each decision number.

    A state is "required", "exempt" (taken out of scope by a decision) or "info"
    (the row states no obligation). Gaps found on the way are added to problems.
    """
    states: dict[str, str] = {}
    cited: dict[str, list[str]] = {}
    for header, cells, recognized in _id_rows(text, REQUIREMENT_ID, ("applies",)):
        identifier = cells[0]
        if not recognized:
            problems.append(_unrecognized("REQUIREMENTS.md", identifier))
            continue
        if identifier in states:
            problems.append(f"requirement {identifier} is defined more than once")
        applies_at, kind_at = _column(header, "applies"), _column(header, "kind")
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
    return states, cited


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


def _plan_rows(
    text: str, required: dict[str, str], milestones: set[str], problems: list[str]
) -> tuple[set[str], set[str]]:
    """Check ids of the test plan and the requirement ids they cover; gaps are added to problems."""
    checks: set[str] = set()
    covered: set[str] = set()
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
    return checks, covered


def trace(root: Path) -> TraceReport:
    """Coverage of requirements by checks and of checks by milestones."""
    requirements_path = root / "planning" / "REQUIREMENTS.md"
    plan_path = root / "planning" / "TEST_PLAN.md"
    if not requirements_path.is_file():
        return TraceReport(0, 0, 0, 0, ("planning/REQUIREMENTS.md is missing",))
    problems: list[str] = []
    required, cited = _requirement_rows(requirements_path.read_bytes().decode("utf-8", errors="replace"), problems)
    if not required:
        problems.append("planning/REQUIREMENTS.md defines no requirement rows")
    problems.extend(_exemption_gaps(root, cited))

    try:
        milestones = {item.id for item in load_milestones(root)}
    except LedgerError as error:
        milestones = set()
        problems.append(str(error))

    checks: set[str] = set()
    if not plan_path.is_file():
        problems.append("planning/TEST_PLAN.md is missing; no requirement has a check yet")
    else:
        plan_text = plan_path.read_bytes().decode("utf-8", errors="replace")
        checks, covered = _plan_rows(plan_text, required, milestones, problems)
        for identifier, state in sorted(required.items()):
            if state == "required" and identifier not in covered:
                problems.append(f"requirement {identifier} has no check")

    states = list(required.values())
    return TraceReport(len(required), states.count("exempt"), states.count("info"), len(checks), tuple(problems))


# --------------------------------------------------------------------------
# Commands
# --------------------------------------------------------------------------


def command_status(root: Path, _arguments: argparse.Namespace) -> int:
    content = render_status(root)
    (root / "planning" / "STATUS.md").write_bytes(content.encode("ascii"))
    emit(content, end="")
    return 0


def command_check(root: Path, arguments: argparse.Namespace) -> int:
    results, scanned = check_index(root) if arguments.staged else check_working_tree(root)
    failed = [item for item in results if not item["passed"]]
    for item in results:
        emit(f"{'PASS' if item['passed'] else 'FAIL'}  {item['rule']}")
        for finding in item["findings"]:
            emit(f"      {finding['path']}: {finding['message']}")
    scope = "files in the index" if arguments.staged else "files"
    emit(f"{len(results) - len(failed)} of {len(results)} rules passed; {scanned} {scope} scanned")
    if arguments.record:
        moment = utc_now()
        report = {
            "schema": REPORT_SCHEMA,
            "generated_at_utc": moment.strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
            "git": git_state(root),
            "files_scanned": scanned,
            "passed": not failed,
            "rules": results,
        }
        directory = root / "planning" / "evidence"
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / f"check-{moment.strftime(STAMP_FORMAT)}.json"
        with target.open("x", encoding="ascii") as handle:
            handle.write(json.dumps(report, indent=2, sort_keys=True, ensure_ascii=True) + "\n")
        outcome = "passed" if not failed else f"failed {len(failed)} of {len(results)} rules"
        event = append_event(
            root, "check", f"Repository check {outcome}; {scanned} files scanned", [str(target)], now=moment
        )
        emit(f"recorded {event.relative_to(root).as_posix()}")
    return 1 if failed else 0


def command_trace(root: Path, _arguments: argparse.Namespace) -> int:
    report = trace(root)
    emit(
        f"requirements: {report.requirements} "
        f"({report.exempt} exempt by decision, {report.informational} informational)"
    )
    emit(f"checks: {report.checks}")
    for problem in report.problems:
        emit(f"GAP   {problem}")
    emit("traceability: complete" if report.passed else f"traceability: {len(report.problems)} gaps")
    return 0 if report.passed else 1


def command_record(root: Path, arguments: argparse.Namespace) -> int:
    event = append_event(root, arguments.kind, arguments.summary, arguments.evidence)
    emit(f"recorded {event.relative_to(root).as_posix()}")
    return 0


def _require_settled(root: Path, milestone: Milestone, evidence: Sequence[dict[str, str]]) -> None:
    """Refuse to complete a milestone unless its dependencies and its acceptance report allow it."""
    reports = [item["path"] for item in evidence if is_acceptance_report(root, item["path"])]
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
    emit(f"{milestone.id}: {len(settled)} exit checks settled; {waived} waived by decision")


def command_milestone(root: Path, arguments: argparse.Namespace) -> int:
    definitions = {item.id: item for item in load_milestones(root)}
    if arguments.id not in definitions:
        raise LedgerError(f"unknown milestone: {arguments.id}")
    entries = [evidence_entry(root, item) for item in arguments.evidence]
    if arguments.status == "complete":
        _require_settled(root, definitions[arguments.id], entries)
    event = append_event(
        root,
        "milestone",
        arguments.summary,
        arguments.evidence,
        extra={"milestone": {"id": arguments.id, "status": arguments.status}},
    )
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
    check.set_defaults(handler=command_check)

    commands.add_parser("trace", help="requirement, check and milestone coverage").set_defaults(handler=command_trace)

    record = commands.add_parser("record", help="append a prompt, decision, change or note event")
    record.add_argument("--kind", required=True, choices=RECORD_KINDS)
    record.add_argument("--summary", required=True)
    record.add_argument("--evidence", action="append", default=[], help="file to hash and link; repeatable")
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


def main(argv: Sequence[str] | None = None) -> int:
    arguments = build_parser().parse_args(argv)
    root = arguments.root.resolve()
    if arguments.command_name == "check" and arguments.record and (arguments.no_record or arguments.staged):
        emit("error: --record cannot be combined with --no-record or --staged", error=True)
        return 2
    try:
        if not root.is_dir():
            raise LedgerError(f"no such assignment directory: {arguments.root}")
        return int(arguments.handler(root, arguments))
    except LedgerError as error:
        emit(f"error: {error}", error=True)
    except OSError as error:
        path = path_of(root, error)
        emit(f"error: {reason_of(error)}" + (f": {path}" if path else ""), error=True)
    return 2


if __name__ == "__main__":
    sys.exit(main())
