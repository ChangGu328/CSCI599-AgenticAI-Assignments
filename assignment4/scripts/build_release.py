#!/usr/bin/env python3
"""Build the source archive of Assignment 4 from one Git commit (ADR 0016, ADR 0034; check T-GATE-71).

Standard library only. This is the release-builder skeleton of M3; M12 extends it into the release script of ADR
0016 (checks T-SRC-01 to T-SRC-03).

What it reads. The files of one commit (--commit, default HEAD) under the assignment directory, from the Git object
database through "git ls-tree" and "git cat-file --batch", never from the working tree: uncommitted changes and
untracked files never reach the archive. The repository is the one that holds --repository (default: the
assignment directory that holds this script); Git location variables such as GIT_DIR are ignored. The assignment
directory inside the repository is --prefix, a path relative to the repository top, by default the place of
--repository in its work tree; an empty prefix or "." is the repository root itself.

What it leaves out. The paths of EXCLUDED_PATHS, relative to the assignment directory: AGENTS.md, planning/ and
scripts/workflow.py with its tests (ADR 0016 item 3), and spikes/ (ADR 0034). Decided here for the tests of
workflow.py: tests/test_workflow.py is its unit test; tests/test_repository.py and tests/test_secret_scan.py import
workflow.py and check the ledger's own files and patterns, so they are its tests too and could not even be imported
from an archive without it (check T-SRC-03 runs the tests in the extracted archive); tests/samples.py is a helper
that only test_workflow.py and test_secret_scan.py import, so it goes with them. scripts/check_map.py and
tests/test_check_map.py are an open item that is decided before M12; until then they stay in the archive.

What it writes. A ZIP file (--output) with one entry per file, named by its path relative to the assignment
directory and sorted by path, and MANIFEST.json at the archive root, which lists the path, size and SHA-256 of every
other entry in the same order with the commit it was built from. Every entry has the timestamp 1980-01-01 00:00:00,
the Unix permissions 0644 (0755 for a file that Git records with mode 100755), deflate compression at level 9 and
no extra field; the archive has no comment. Two builds from one commit by one Python and zlib build are
byte-identical. The archive goes to a temporary file next to the output and is renamed into place. The command
prints the commit, the number of files and the archive's SHA-256.

What it refuses. The README.md of the commit cites, through its Capability-to-Code Map table (read with the parser
of verify_map.py), a path that the archive lacks or that the exclusion list holds, or has a map that cannot be read
(a README without a map gets a note on standard error instead, since the map is written in M12); --include PATH
names a path on the exclusion list or one that the commit lacks under the assignment directory; the commit holds a
symbolic link, a submodule, a file name that is not UTF-8, a file named MANIFEST.json at the root, or no README.md.
The skeleton checks the map's citations only; the paths that the README prose and the report name join in M12 (ADR
0016 item 5). Every check runs before anything is written, so a refusal writes nothing and leaves an existing
output untouched.

Exit status: 0 when the archive is written, 1 when the build is refused (each reason on standard error), 2 when the
arguments are wrong, Git cannot read the commit or the output cannot be written.

Usage: python3 scripts/build_release.py --output PATH [--commit REV] [--include PATH]... [--repository DIR]
[--prefix PATH]
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import zipfile
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import verify_map

ASSIGNMENT = Path(__file__).resolve().parent.parent

# The paths that the archive leaves out, relative to the assignment directory. An entry that ends with "/" is a
# directory and leaves out everything below it; any other entry is one file. Matching ignores letter case, so that
# a copy that differs only in case cannot slip through.
EXCLUDED_PATHS: tuple[str, ...] = (
    # ADR 0016 item 3: the agent instruction file.
    "AGENTS.md",
    # ADR 0016 item 3: the planning package (plan, register, decisions, prompts, ledger events, evidence).
    "planning/",
    # ADR 0016 item 3: the development ledger tool.
    "scripts/workflow.py",
    # ADR 0016 item 3: the unit tests of the ledger tool.
    "tests/test_workflow.py",
    # ADR 0016 item 3, decided here: imports workflow.py and runs its checks on AGENTS.md and planning/.
    "tests/test_repository.py",
    # ADR 0016 item 3, decided here: imports workflow.py and compares its secret patterns with .gitleaks.toml.
    "tests/test_secret_scan.py",
    # ADR 0016 item 3, decided here: test helper that only test_workflow.py and test_secret_scan.py import.
    "tests/samples.py",
    # ADR 0034: the M1 risk spikes, with their tests and records.
    "spikes/",
)
# Open, decided before M12, and shipped until then: scripts/check_map.py and tests/test_check_map.py.

MANIFEST_NAME = "MANIFEST.json"
MANIFEST_SCHEMA = "a4-release-manifest/1"
README_NAME = "README.md"
ZIP_TIMESTAMP = (1980, 1, 1, 0, 0, 0)
ZIP_COMPRESSION = zipfile.ZIP_DEFLATED
ZIP_LEVEL = 9
ZIP_UNIX = 3
FILE_MODES = {"100644": 0o644, "100755": 0o755}
PARTIAL_SUFFIX = ".partial"
GIT_TIMEOUT_SECONDS = 300
# Variables that would point Git at another repository, index or object store than the one --repository holds.
GIT_LOCATION_VARIABLES = frozenset(
    {
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
        "GIT_COMMON_DIR",
        "GIT_DIR",
        "GIT_INDEX_FILE",
        "GIT_NAMESPACE",
        "GIT_OBJECT_DIRECTORY",
        "GIT_WORK_TREE",
    }
)


class GitReadError(Exception):
    """Git could not be run, or could not read the repository or the commit."""


class BuildRefusedError(Exception):
    """The archive must not be built; reasons lists every reason found."""

    def __init__(self, reasons: Sequence[str]) -> None:
        super().__init__("; ".join(reasons))
        self.reasons = tuple(reasons)


@dataclass(frozen=True)
class Entry:
    """One file of the archive: its path relative to the assignment directory, its permissions and its bytes."""

    path: str
    mode: int
    data: bytes


@dataclass(frozen=True)
class Snapshot:
    """The files of one commit under the assignment directory, and what in them cannot be archived."""

    commit: str
    prefix: str
    entries: tuple[Entry, ...]
    problems: tuple[str, ...]


@dataclass(frozen=True)
class Release:
    """A built archive: the commit, the archived files (the manifest aside), the manifest and the archive bytes."""

    commit: str
    prefix: str
    files: tuple[Entry, ...]
    manifest: bytes
    archive: bytes
    sha256: str
    notes: tuple[str, ...]


def git(repository: Path, *arguments: str, data: bytes | None = None) -> bytes:
    """The standard output of a read-only Git command run in the repository; raises GitReadError on failure."""
    environment = {name: value for name, value in os.environ.items() if name not in GIT_LOCATION_VARIABLES}
    command = ["git", "--no-optional-locks", "-C", str(repository), *arguments]
    try:
        completed = subprocess.run(
            command, input=data, capture_output=True, check=False, timeout=GIT_TIMEOUT_SECONDS, env=environment
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise GitReadError(f"git {arguments[0]} could not run: {error.__class__.__name__}") from error
    if completed.returncode != 0:
        lines = completed.stderr.decode("utf-8", errors="replace").strip().splitlines()
        reason = lines[-1] if lines else f"exit status {completed.returncode}"
        raise GitReadError(f"git {arguments[0]} failed: {reason}")
    return completed.stdout


def relative_path(text: str, what: str) -> str:
    """A normalized relative POSIX path without '.', '..' or empty parts; raises ValueError otherwise."""
    if text.startswith(("/", "\\")) or "\\" in text:
        raise ValueError(f"{what} {text!r} is not a relative POSIX path")
    parts = [part for part in text.split("/") if part not in ("", ".")]
    if ".." in parts:
        raise ValueError(f"{what} {text!r} leaves its directory through '..'")
    return "/".join(parts)


def resolve_prefix(repository: Path, prefix: str | None) -> str:
    """The assignment directory relative to the repository top: the given prefix or the place of the repository path."""
    if prefix is None:
        prefix = git(repository, "rev-parse", "--show-prefix").decode("utf-8").strip()
    try:
        return relative_path(prefix, "the prefix")
    except ValueError as error:
        raise GitReadError(str(error)) from error


def is_excluded(path: str) -> bool:
    """True when the path, relative to the assignment directory, is on the exclusion list or below an entry of it."""
    folded = path.casefold().rstrip("/")
    for entry in EXCLUDED_PATHS:
        item = entry.casefold()
        if item.endswith("/"):
            if folded == item[:-1] or folded.startswith(item):
                return True
        elif folded == item:
            return True
    return False


def read_blobs(repository: Path, objects: Sequence[str]) -> dict[str, bytes]:
    """The content of each blob, read in one "git cat-file --batch" call."""
    unique = sorted(set(objects))
    if not unique:
        return {}
    output = git(repository, "cat-file", "--batch", data="".join(f"{name}\n" for name in unique).encode("ascii"))
    contents: dict[str, bytes] = {}
    position = 0
    for name in unique:
        newline = output.find(b"\n", position)
        header = output[position:newline].decode("ascii", errors="replace").split(" ")
        if newline < 0 or len(header) != 3 or header[0] != name or header[1] != "blob":
            raise GitReadError(f"git cat-file did not return the blob {name}")
        start = newline + 1
        end = start + int(header[2])
        if output[end : end + 1] != b"\n":
            raise GitReadError(f"git cat-file returned a truncated blob {name}")
        contents[name] = output[start:end]
        position = end + 1
    return contents


def read_commit(repository: Path, commit: str = "HEAD", prefix: str | None = None) -> Snapshot:
    """The files of one commit under the assignment directory, read from Git objects and never from the work tree."""
    if not commit or commit.startswith("-"):
        raise GitReadError(f"{commit!r} is not a revision")
    directory = resolve_prefix(repository, prefix)
    try:
        output = git(repository, "rev-parse", "--verify", "--quiet", f"{commit}^{{commit}}")
    except GitReadError as error:
        raise GitReadError(f"no commit is named {commit!r}") from error
    commit_id = output.decode("ascii").strip()
    listing = git(repository, "ls-tree", "-r", "-z", "--full-tree", f"{commit_id}:{directory}")
    problems: list[str] = []
    found: list[tuple[str, int, str]] = []
    for record in listing.split(b"\0"):
        if not record:
            continue
        meta, _, raw_path = record.partition(b"\t")
        mode, kind, name = meta.decode("ascii").split(" ")
        try:
            path = raw_path.decode("utf-8")
        except UnicodeDecodeError:
            problems.append(f"a file name is not UTF-8: {raw_path.decode('utf-8', errors='backslashreplace')}")
            continue
        if mode == "120000":
            problems.append(f"{path} is a symbolic link, which the archive cannot hold")
        elif mode == "160000" or kind != "blob":
            problems.append(f"{path} is a submodule, which the archive cannot hold")
        elif mode not in FILE_MODES:
            problems.append(f"{path} has the unexpected Git mode {mode}")
        else:
            found.append((path, FILE_MODES[mode], name))
    contents = read_blobs(repository, [name for _, _, name in found])
    entries = tuple(Entry(path, mode, contents[name]) for path, mode, name in sorted(found, key=sort_key))
    if not entries and not problems:
        problems.append(f"the commit has no file under {directory or 'the repository root'}")
    return Snapshot(commit_id, directory, entries, tuple(problems))


def sort_key(item: tuple[str, int, str] | Entry) -> bytes:
    """The archive order: by path, as UTF-8 bytes."""
    path = item.path if isinstance(item, Entry) else item[0]
    return path.encode("utf-8")


def citation_checks(files: Mapping[str, bytes]) -> tuple[list[str], list[str]]:
    """The refusals and the notes for the paths that the README's map cites, against the archived files."""
    readme = files.get(README_NAME)
    if readme is None:
        return [f"the commit has no {README_NAME} at the root of the assignment directory"], []
    try:
        text = readme.decode("utf-8")
    except UnicodeDecodeError:
        return [f"{README_NAME} is not UTF-8"], []
    table = verify_map.read_map(text)
    refusals: list[str] = []
    notes: list[str] = []
    for problem in table.problems:
        if problem.code == verify_map.MAP_MISSING and not table.rows:
            notes.append(f"{README_NAME} has no {verify_map.MAP_HEADING} table; no cited path was checked")
        else:
            refusals.append(f"{README_NAME} {problem}")
    for row in table.rows:
        refusals.extend(f"{README_NAME} {problem}" for problem in row.problems)
        for citation in row.citations:
            where = f"{README_NAME} row {row.number}, line {row.line}"
            if is_excluded(citation.path):
                refusals.append(f"{where} cites {citation.path}, a path that the archive leaves out")
            elif citation.path not in files:
                refusals.append(f"{where} cites {citation.path}, which the archive lacks")
    return refusals, notes


def include_checks(includes: Iterable[str], files: Mapping[str, bytes]) -> list[str]:
    """The refusals for the --include paths: each must be archived, as a file or a directory, and not excluded."""
    refusals: list[str] = []
    for item in includes:
        try:
            path = relative_path(item, "--include")
        except ValueError as error:
            refusals.append(str(error))
            continue
        if not path:
            refusals.append(f"--include {item!r} names no path")
        elif is_excluded(path):
            refusals.append(f"--include {item}: the path is on the exclusion list of ADR 0016 item 3 and ADR 0034")
        elif path not in files and not any(name.startswith(f"{path}/") for name in files):
            refusals.append(f"--include {item}: the commit has no such path under the assignment directory")
    return refusals


def manifest_bytes(commit: str, prefix: str, files: Sequence[Entry]) -> bytes:
    """The manifest: the commit, the assignment directory, the exclusion list and every file's path, size and digest."""
    document = {
        "schema": MANIFEST_SCHEMA,
        "commit": commit,
        "directory": prefix or ".",
        "excluded": list(EXCLUDED_PATHS),
        "files": [
            {"path": entry.path, "sha256": hashlib.sha256(entry.data).hexdigest(), "size": len(entry.data)}
            for entry in sorted(files, key=sort_key)
        ],
    }
    return (json.dumps(document, indent=2, sort_keys=True, ensure_ascii=True) + "\n").encode("ascii")


def archive_bytes(entries: Sequence[Entry]) -> bytes:
    """A deterministic ZIP of the entries: sorted, fixed timestamp and permissions, one compression, no extras."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for entry in sorted(entries, key=sort_key):
            info = zipfile.ZipInfo(entry.path, date_time=ZIP_TIMESTAMP)
            info.create_system = ZIP_UNIX
            info.compress_type = ZIP_COMPRESSION
            info.external_attr = (stat.S_IFREG | entry.mode) << 16
            archive.writestr(info, entry.data, compress_type=ZIP_COMPRESSION, compresslevel=ZIP_LEVEL)
    return buffer.getvalue()


def build(
    repository: Path = ASSIGNMENT, *, commit: str = "HEAD", prefix: str | None = None, includes: Sequence[str] = ()
) -> Release:
    """The release of one commit; raises BuildRefusedError with every reason when it must not be built."""
    snapshot = read_commit(repository, commit, prefix)
    archived = tuple(entry for entry in snapshot.entries if not is_excluded(entry.path))
    files = {entry.path: entry.data for entry in archived}
    refusals = list(snapshot.problems)
    if any(path.casefold() == MANIFEST_NAME.casefold() for path in files):
        refusals.append(f"the commit holds a file named {MANIFEST_NAME} at the root, which the manifest would replace")
    cited, notes = citation_checks(files)
    refusals.extend(cited)
    refusals.extend(include_checks(includes, files))
    if refusals:
        raise BuildRefusedError(refusals)
    manifest = manifest_bytes(snapshot.commit, snapshot.prefix, archived)
    archive = archive_bytes([*archived, Entry(MANIFEST_NAME, 0o644, manifest)])
    digest = hashlib.sha256(archive).hexdigest()
    return Release(snapshot.commit, snapshot.prefix, archived, manifest, archive, digest, tuple(notes))


def write_release(release: Release, output: Path) -> None:
    """Write the archive to a temporary file next to the output and rename it into place."""
    with tempfile.NamedTemporaryFile(
        dir=output.parent, prefix=f".{output.name}.", suffix=PARTIAL_SUFFIX, delete=False
    ) as handle:
        temporary = Path(handle.name)
        try:
            handle.write(release.archive)
        except BaseException:
            handle.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        temporary.chmod(0o644)
        temporary.replace(output)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Build the source archive of one commit with a SHA-256 manifest.")
    parser.add_argument("--output", required=True, type=Path, help="the ZIP file to write")
    parser.add_argument("--commit", default="HEAD", help="the commit to archive (default: HEAD)")
    parser.add_argument(
        "--include",
        action="append",
        default=[],
        metavar="PATH",
        help="a path, relative to the assignment directory, that the archive must hold; repeatable",
    )
    parser.add_argument(
        "--repository",
        type=Path,
        default=ASSIGNMENT,
        help="a directory in the Git work tree (default: the assignment directory of this script)",
    )
    parser.add_argument(
        "--prefix",
        default=None,
        help="the assignment directory relative to the repository top (default: the place of --repository)",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    arguments = build_parser().parse_args(argv)
    output: Path = arguments.output
    try:
        release = build(
            arguments.repository, commit=arguments.commit, prefix=arguments.prefix, includes=arguments.include
        )
    except BuildRefusedError as error:
        print(f"refused: the archive was not written, {len(error.reasons)} reason(s)", file=sys.stderr)
        for reason in error.reasons:
            print(f"refused: {reason}", file=sys.stderr)
        return 1
    except GitReadError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    for note in release.notes:
        print(f"note: {note}", file=sys.stderr)
    try:
        write_release(release, output)
    except OSError as error:
        print(f"error: the archive cannot be written: {error.strerror or error.__class__.__name__}", file=sys.stderr)
        return 2
    print(f"commit {release.commit}")
    print(f"files {len(release.files)} and {MANIFEST_NAME}")
    print(f"sha256 {release.sha256}  {output.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
