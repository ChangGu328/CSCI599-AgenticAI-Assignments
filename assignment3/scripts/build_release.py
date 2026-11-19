#!/usr/bin/env python3
"""Release ZIP of M10: build it from one commit and check it (T-SUB-01, T-SUB-02, T-SUB-04;
planning/SUBMISSION_CHECKLIST.md Section 5 step 7).

``build --commit SHA --name ZIP_NAME --out DIR [--video-sha256 HEX] [--repo DIR]``
    Exports the assignment directory at the commit with ``git archive``; no file of the
    working tree is read. Every exported file is compared with the blob that the commit
    records (``git ls-tree``): an export attribute or a filter that changed a file, a
    symbolic link, a submodule or a name that is not ASCII refuses the build. Then writes
    ``DIR/ZIP_NAME``, a deterministic ZIP with every entry at the ZIP root and no top-level
    folder: the assignment directory's files under their own paths (``README.md``,
    ``PROCESS_LOG.md`` when committed, and the tree), the entries in sorted order, files
    only, every time stamp 1980-01-01 00:00:00, mode 0644 for every file and 0755 for a
    file that Git records as executable, deflate at level 9, no comment and no extra
    field. The root also holds ``RELEASE_MANIFEST.json``: the commit, the tree of the
    assignment directory, the SHA-256 of ``uv.lock`` and ``pyproject.toml``, the freeze
    record (freeze commit, image source commit, image digest, build id, instance name and
    region, recorded lockfiles), the public skill commit, the window start and end, the
    video SHA-256 when one is given, and every file with its SHA-256. The three records
    are read from the commit. A ZIP cannot hold its own checksum, so the build prints it
    in a JSON report. ZIP_NAME must match ``^[a-z]+_[a-z]+_a3\\.zip$``. It is a
    command-line argument only: it names the output file, is written nowhere else, and
    the printed report leaves it out. ``--repo`` is the assignment directory inside a Git
    work tree (default: the directory that holds this script's folder). An existing
    output file is never replaced.

``verify --zip PATH``
    Extracts the ZIP into a new temporary directory and prints a JSON report of: a ZIP
    name that does not match the pattern above; ``README.md`` or ``RELEASE_MANIFEST.json``
    missing at the ZIP root; entry names that start with ``/`` or ``..``, hold a ``..``
    part, a backslash or a control character, or are not ASCII; symbolic links and
    duplicate names; files that are not UTF-8 text or not ASCII; mail addresses outside
    the reserved documentation domains (the rule of ``tests/test_synthetic_data.py``);
    hosts under the Cloud Run app domain; private key headers; the credential shapes of
    ``SECRET_PATTERNS`` in ``scripts/workflow.py``; and files that disagree with the
    release manifest. File names are scanned with the same patterns, and the report says
    whether ``PROCESS_LOG.md`` is at the root. When ``gitleaks`` is on the path,
    ``gitleaks dir`` runs over the extracted files with the extracted ``.gitleaks.toml``
    and ``--redact=100``; the files are extracted into a directory named ``assignment3``
    so that the path rules of that configuration, written for repository paths, apply as
    they do in the repository scans. ``ALLOWANCES`` lists the exact reviewed values that
    are reported as allowed instead of as findings. A matched value is never printed in
    full, and the report holds no path of the ZIP file.

Exit status: 0 done (``verify``: no finding); 1 failed after the start (``verify``: at
least one finding); 2 usage, including a ZIP name that does not match; 3 refused before
anything was written (``build``).

Safety: the only programs started are ``git`` (rev-parse, ls-tree and archive, read only)
and ``gitleaks`` (dir and version). Nothing is sent anywhere and this tool waits for
nothing. Standard library only. Runs under the system ``python3`` (3.13 or newer).
"""

from __future__ import annotations

import argparse
import hashlib
import importlib
import io
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import zipfile
import zlib
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]


def _load_workflow() -> Any:
    """``scripts/workflow.py`` as a module, for its credential shapes (``SECRET_PATTERNS``)
    and its ASCII and credential check (``safe_text``), so that the release manifest
    passes the check that ``workflow.py check`` applies to the repository. Loaded by its
    fixed name from this directory (appended to the import path, so that no module of the
    caller is shadowed), without writing bytecode. Importing it only defines names."""
    here = str(Path(__file__).resolve().parent)
    if here not in sys.path:
        sys.path.append(here)
    saved = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        return importlib.import_module("workflow")
    finally:
        sys.dont_write_bytecode = saved


workflow: Any = _load_workflow()

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2
EXIT_REFUSED = 3

NAME = re.compile(r"[a-z]+_[a-z]+_a3\.zip")
COMMIT = re.compile(r"[0-9a-f]{7,40}")
SHA256_HEX = re.compile(r"[0-9a-fA-F]{64}")
ZIP_TIME = (1980, 1, 1, 0, 0, 0)
FILE_MODE = 0o644
EXECUTABLE_MODE = 0o755
COMPRESS_LEVEL = 9
UNIX_SYSTEM = 3
GIT_REGULAR = "100644"
GIT_EXECUTABLE = "100755"
GIT_MODES = {GIT_REGULAR: FILE_MODE, GIT_EXECUTABLE: EXECUTABLE_MODE}
# Settings that would change the exported bytes, fixed for every git call.
GIT_FIXED = ("-c", "core.autocrlf=false", "-c", "core.eol=lf")
GIT_TIMEOUT_SECONDS = 300
GITLEAKS_TIMEOUT_SECONDS = 900

MANIFEST = "RELEASE_MANIFEST.json"
README = "README.md"
PROCESS_LOG = "PROCESS_LOG.md"
# Files that verify requires at the ZIP root.
REQUIRED_AT_ROOT = (README, MANIFEST)
MANIFEST_SCHEMA = "a3-release-manifest-v1"
BUILD_SCHEMA = "a3-release-build-v1"
REPORT_SCHEMA = "a3-release-verify-v1"
LOCKFILES = ("uv.lock", "pyproject.toml")
FREEZE_RECORD = "planning/evidence/m7-freeze-and-window-start-20261115.json"
SKILL_RECORD = "planning/evidence/m3-skill-publication-20261111.json"
WINDOW_END_RECORD = "planning/evidence/m9-window-end-20261117T092505Z.json"
GITLEAKS_CONFIG = ".gitleaks.toml"
# The directory name that the path rules of .gitleaks.toml are written for.
SCAN_DIR = "assignment3"
GITLEAKS_REPORT = "gitleaks-report.json"

RULE_ZIP = "zip-unreadable"
RULE_ZIP_NAME = "zip-name"
RULE_ENTRY_NAME = "entry-name"
RULE_ROOT = "root-file"
RULE_LINK = "symbolic-link"
RULE_DUPLICATE = "duplicate-entry"
RULE_NOT_TEXT = "not-text"
RULE_NOT_ASCII = "not-ascii"
RULE_ADDRESS = "mail-address-outside-reserved-domains"
RULE_CLOUD_RUN = "cloud-run-host"
RULE_PRIVATE_KEY = "private-key-header"
RULE_CREDENTIAL = "credential-shape"
RULE_MANIFEST = "release-manifest"
RULE_GITLEAKS = "gitleaks"
CHECKS = (
    RULE_ZIP_NAME,
    RULE_ROOT,
    RULE_ENTRY_NAME,
    RULE_LINK,
    RULE_DUPLICATE,
    RULE_NOT_TEXT,
    RULE_NOT_ASCII,
    RULE_ADDRESS,
    RULE_CLOUD_RUN,
    RULE_PRIVATE_KEY,
    RULE_CREDENTIAL,
    RULE_MANIFEST,
    RULE_GITLEAKS,
)

# Mail addresses as tests/test_synthetic_data.py finds them (T-SEC-14), and the domains
# that may appear: the reserved documentation domains of RFC 2606 and RFC 6761, and the
# placeholder of the mail tool's help text.
ADDRESS = re.compile(
    r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@((?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,})(?![A-Za-z0-9-])"
)
RESERVED_DOMAINS = ("example.com", "example.org", "example.net")
RESERVED_SUFFIXES = (".invalid", ".test", ".example", ".localhost")
PLACEHOLDER_DOMAINS = ("host.tld",)
# A host under the Cloud Run app domain with all its labels. A real instance address
# always has labels before the domain (the project number sits in them); the bare domain
# name alone, as written in a pattern list or in prose, is no host. A word that only
# starts with the domain's letters, such as a method name, is no match either.
CLOUD_RUN_HOST = re.compile(
    r"(?<![A-Za-z0-9.-])((?:[A-Za-z0-9-]+\.)+run\.app)(?![A-Za-z0-9-])", re.IGNORECASE
)
PRIVATE_KEY = re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----")
SECRET_PATTERNS: tuple[re.Pattern[str], ...] = tuple(workflow.SECRET_PATTERNS)
# Assembled, so that this file holds no host of that domain.
CLOUD_RUN_DOMAIN = "run" + "." + "app"


@dataclass(frozen=True)
class Allowance:
    """Exact values that one file may hold for one rule, with the reason. Any other value
    of that rule in that file, and the same value in any other file, is a finding."""

    rule: str
    path: str
    values: frozenset[str]
    reason: str


ALLOWANCES: tuple[Allowance, ...] = (
    Allowance(
        RULE_CLOUD_RUN,
        "tests/test_m9_window_script.py",
        frozenset({"a3-demo-xyz.us-west2." + CLOUD_RUN_DOMAIN, CLOUD_RUN_DOMAIN}),
        "synthetic host and domain of the sanitizer and export fixtures of the M9 window "
        "tool tests, which check that the sanitizer replaces them; no real instance",
    ),
)


class Refused(Exception):
    """The build stopped before it wrote anything."""


@dataclass(frozen=True)
class Source:
    """The work tree that holds the assignment directory, and that directory's path
    relative to the work tree root: with a trailing slash, or empty at the root."""

    top: Path
    prefix: str


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def mask(value: str) -> str:
    """A label that shows at most two characters of ``value``."""
    return f"{value[:2]}***({len(value)} chars)"


# --- build --------------------------------------------------------------------------------


def git(repo: Path, *arguments: str) -> bytes:
    """Standard output of one read-only git command run in ``repo``."""
    command = ["git", "-C", str(repo), *GIT_FIXED, *arguments]
    try:
        done = subprocess.run(
            command,
            capture_output=True,
            check=False,
            stdin=subprocess.DEVNULL,
            timeout=GIT_TIMEOUT_SECONDS,
            env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"},
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise Refused(f"git {arguments[0]} could not run ({type(error).__name__})") from error
    if done.returncode != 0:
        raise Refused(f"git {arguments[0]} failed with exit status {done.returncode}")
    return done.stdout


def locate(assignment: Path) -> Source:
    top = git(assignment, "rev-parse", "--show-toplevel").decode("utf-8").strip()
    prefix = git(assignment, "rev-parse", "--show-prefix").decode("utf-8").strip()
    return Source(Path(top), prefix)


def resolve(source: Source, commit: str) -> str:
    full = git(source.top, "rev-parse", "--verify", f"{commit}^{{commit}}").decode().strip()
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", full):
        raise Refused("the commit did not resolve to one object id")
    return full


def object_format(source: Source) -> str:
    """The hash of the repository's object ids: ``sha1`` unless Git says ``sha256``."""
    try:
        answer = git(source.top, "rev-parse", "--show-object-format").decode().strip()
    except Refused:
        return "sha1"
    return "sha256" if answer == "sha256" else "sha1"


def pathspec(source: Source) -> list[str]:
    return ["--", source.prefix.rstrip("/")] if source.prefix else []


def tree_of(source: Source, commit: str) -> str:
    spec = f"{commit}:{source.prefix.rstrip('/')}" if source.prefix else f"{commit}^{{tree}}"
    return git(source.top, "rev-parse", "--verify", spec).decode().strip()


def relative_name(source: Source, name: str) -> str:
    if not name.startswith(source.prefix):
        raise Refused("git listed a path outside the assignment directory")
    return name[len(source.prefix) :]


def committed_files(source: Source, commit: str) -> dict[str, tuple[int, str]]:
    """Every file of the assignment directory at ``commit``: path -> (mode, object id)."""
    listing = git(source.top, "ls-tree", "-r", "-z", "--full-tree", commit, *pathspec(source))
    files: dict[str, tuple[int, str]] = {}
    for entry in listing.split(b"\0"):
        if not entry:
            continue
        meta, _, raw_name = entry.partition(b"\t")
        mode, kind, object_id = meta.decode("ascii").split(" ")
        name = raw_name.decode("utf-8", "replace")
        if not name.isascii():
            raise Refused("a committed file name is not ASCII")
        relative = relative_name(source, name)
        if kind != "blob" or mode not in GIT_MODES:
            raise Refused(f"{relative}: Git mode {mode} ({kind}) is not a regular file")
        files[relative] = (GIT_MODES[mode], object_id)
    if not files:
        raise Refused("the commit holds no file in the assignment directory")
    return files


def exported_files(source: Source, commit: str) -> dict[str, bytes]:
    """The files of ``git archive`` for the assignment directory: path -> bytes."""
    data = git(source.top, "archive", "--format=tar", commit, *pathspec(source))
    files: dict[str, bytes] = {}
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as archive:
        for member in archive.getmembers():
            if member.isdir():
                continue
            if not member.isfile():
                raise Refused("the archive holds an entry that is not a regular file")
            handle = archive.extractfile(member)
            if handle is None:
                raise Refused("the archive holds a file that cannot be read")
            files[relative_name(source, member.name)] = handle.read()
    return files


def blob_id(data: bytes, algorithm: str) -> str:
    digest = hashlib.new(algorithm, usedforsecurity=False)
    digest.update(b"blob %d\0" % len(data))
    digest.update(data)
    return digest.hexdigest()


def check_export(
    listed: Mapping[str, tuple[int, str]], files: Mapping[str, bytes], algorithm: str
) -> None:
    """The archive holds exactly the committed files, byte for byte."""
    if set(listed) != set(files):
        raise Refused(
            f"the archive and the commit list different files ({len(set(listed) ^ set(files))})"
        )
    changed = sorted(path for path in files if blob_id(files[path], algorithm) != listed[path][1])
    if changed:
        raise Refused(
            f"{len(changed)} exported file(s) differ from the committed blob, first {changed[0]} "
            "(an export attribute or a filter changed it)"
        )


def record(files: Mapping[str, bytes], path: str) -> dict[str, Any]:
    if path not in files:
        raise Refused(f"{path} is missing at the commit")
    try:
        data = json.loads(files[path].decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise Refused(f"{path} is not JSON") from error
    if not isinstance(data, dict):
        raise Refused(f"{path} is not a JSON object")
    return data


def value_at(data: Mapping[str, Any], path: str, *keys: str) -> Any:
    value: Any = data
    for key in keys:
        if not isinstance(value, Mapping) or key not in value:
            raise Refused(f"{path}: {'.'.join(keys)} is missing")
        value = value[key]
    return value


def text_at(data: Mapping[str, Any], path: str, *keys: str) -> str:
    value = value_at(data, path, *keys)
    if not isinstance(value, str) or not value:
        raise Refused(f"{path}: {'.'.join(keys)} is not a text value")
    return value


def digest_list(data: Mapping[str, Any], path: str, *keys: str) -> list[dict[str, str]]:
    value = value_at(data, path, *keys)
    if not isinstance(value, list) or not all(
        isinstance(item, Mapping)
        and isinstance(item.get("path"), str)
        and isinstance(item.get("sha256"), str)
        for item in value
    ):
        raise Refused(f"{path}: {'.'.join(keys)} is not a list of path and sha256 objects")
    return [{"path": item["path"], "sha256": item["sha256"]} for item in value]


def release_manifest(
    commit: str, tree: str, files: Mapping[str, bytes], video: str | None
) -> dict[str, Any]:
    """The manifest of the release, read from the files of the commit."""
    for name in LOCKFILES:
        if name not in files:
            raise Refused(f"{name} is missing at the commit")
    freeze = record(files, FREEZE_RECORD)
    skill = record(files, SKILL_RECORD)
    window = record(files, WINDOW_END_RECORD)
    instance = ("freeze", "instance_description")
    return {
        "schema": MANIFEST_SCHEMA,
        "title": "Release manifest of the Assignment 3 submission ZIP",
        "tool": "scripts/build_release.py build",
        "commit": commit,
        "assignment_tree": tree,
        "lockfiles": [{"path": name, "sha256": sha256(files[name])} for name in LOCKFILES],
        "freeze": {
            "record": FREEZE_RECORD,
            "freeze_commit": text_at(freeze, FREEZE_RECORD, "freeze", "freeze_commit"),
            "image_source_commit": text_at(freeze, FREEZE_RECORD, "freeze", "image_source_commit"),
            "image_digest": text_at(freeze, FREEZE_RECORD, "freeze", "image_digest"),
            "build_id": text_at(freeze, FREEZE_RECORD, "freeze", "build_id_on_instance"),
            "instance": {
                "name": text_at(freeze, FREEZE_RECORD, *instance, "name"),
                "region": text_at(freeze, FREEZE_RECORD, *instance, "region"),
            },
            "lockfiles": digest_list(freeze, FREEZE_RECORD, "freeze", "lockfiles"),
        },
        "public_skill": {
            "record": SKILL_RECORD,
            "commit": text_at(skill, SKILL_RECORD, "public_repository", "commit"),
        },
        "window": {
            "record": WINDOW_END_RECORD,
            "start_utc": text_at(window, WINDOW_END_RECORD, "window", "start_utc"),
            "end_utc": text_at(window, WINDOW_END_RECORD, "window", "end_utc"),
        },
        "video": None if video is None else {"sha256": video},
        "zip_checksum": "not held here: a ZIP cannot hold its own checksum; the build prints it",
        "file_count": len(files),
        "files": [{"path": name, "sha256": sha256(files[name])} for name in sorted(files)],
    }


def zip_info(name: str, mode: int) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(name, date_time=ZIP_TIME)
    info.create_system = UNIX_SYSTEM
    info.external_attr = (stat.S_IFREG | mode) << 16
    info.compress_type = zipfile.ZIP_DEFLATED
    return info


def write_zip(target: Path, entries: Mapping[str, tuple[bytes, int]]) -> None:
    """Write the ZIP next to ``target`` and move it into place; never replace a file. Every
    entry is named by its path below the assignment directory: no top-level folder."""
    handle, temporary = tempfile.mkstemp(prefix=".release-", suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(handle, "wb") as raw:
            with zipfile.ZipFile(
                raw, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=COMPRESS_LEVEL
            ) as archive:
                for path in sorted(entries):
                    content, mode = entries[path]
                    archive.writestr(
                        zip_info(path, mode),
                        content,
                        compress_type=zipfile.ZIP_DEFLATED,
                        compresslevel=COMPRESS_LEVEL,
                    )
            raw.flush()
            os.fsync(raw.fileno())
        os.chmod(temporary, FILE_MODE)
        if target.exists():
            raise Refused("the output file exists already; nothing was replaced")
        os.replace(temporary, target)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def build(repo: Path, commit: str, name: str, out: Path, video: str | None) -> dict[str, Any]:
    """Build the release ZIP and return the report to print (without the name)."""
    target = out / name
    if target.exists():
        raise Refused("the output file exists already; nothing was written")
    source = locate(repo)
    full = resolve(source, commit)
    algorithm = object_format(source)
    tree = tree_of(source, full)
    listed = committed_files(source, full)
    files = exported_files(source, full)
    check_export(listed, files, algorithm)
    if MANIFEST in files:
        raise Refused(f"the commit already holds {MANIFEST} at the assignment root")
    document = release_manifest(full, tree, files, video)
    text = json.dumps(document, indent=1, ensure_ascii=True) + "\n"
    try:
        workflow.safe_text(text)
    except ValueError as error:
        raise Refused("the manifest fails the ASCII and credential check of workflow.py") from error
    manifest_bytes = text.encode("ascii")
    entries = {path: (files[path], listed[path][0]) for path in files}
    entries[MANIFEST] = (manifest_bytes, FILE_MODE)
    out.mkdir(parents=True, exist_ok=True)
    write_zip(target, entries)
    data = target.read_bytes()
    return {
        "schema": BUILD_SCHEMA,
        "zip_sha256": sha256(data),
        "zip_bytes": len(data),
        "entries": len(entries),
        "commit": full,
        "assignment_tree": tree,
        "manifest_sha256": sha256(manifest_bytes),
        "python": platform.python_version(),
        "zlib": zlib.ZLIB_RUNTIME_VERSION,
        "note": "the ZIP name and path are left out of this report on purpose",
    }


# --- verify -------------------------------------------------------------------------------


def finding(rule: str, path: str, line: int, value: str) -> dict[str, Any]:
    return {"rule": rule, "path": path, "line": line, "value": value}


def domain_is_reserved(domain: str) -> bool:
    name = domain.lower().rstrip(".")
    if name in PLACEHOLDER_DOMAINS or name.endswith(RESERVED_SUFFIXES):
        return True
    return any(name == item or name.endswith("." + item) for item in RESERVED_DOMAINS)


def allowance_for(rule: str, path: str, value: str) -> Allowance | None:
    for allowance in ALLOWANCES:
        if allowance.rule == rule and allowance.path == path and value in allowance.values:
            return allowance
    return None


def line_hits(line: str) -> list[tuple[str, str]]:
    """``(rule, matched value)`` for every pattern match in one line; a span that two
    patterns match is reported once, under the first."""
    hits: list[tuple[str, str]] = []
    spans: set[tuple[int, int]] = set()

    def add(rule: str, match: re.Match[str], group: int = 0) -> None:
        span = match.span(group)
        if span not in spans:
            spans.add(span)
            hits.append((rule, match.group(group)))

    for match in ADDRESS.finditer(line):
        if not domain_is_reserved(match.group(1)):
            add(RULE_ADDRESS, match)
    for match in CLOUD_RUN_HOST.finditer(line):
        add(RULE_CLOUD_RUN, match, 1)
    for match in PRIVATE_KEY.finditer(line):
        add(RULE_PRIVATE_KEY, match)
    for pattern in SECRET_PATTERNS:
        for match in pattern.finditer(line):
            add(RULE_CREDENTIAL, match)
    return hits


def scan_text(
    path: str, text: str, first_line: int = 1
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Findings and allowed matches of ``text``, line by line, values masked."""
    found: list[dict[str, Any]] = []
    allowed: list[dict[str, Any]] = []
    for number, line in enumerate(text.splitlines(), first_line):
        for rule, value in line_hits(line):
            entry = finding(rule, path, number, mask(value))
            allowance = allowance_for(rule, path, value)
            if allowance is None:
                found.append(entry)
            else:
                allowed.append({**entry, "reason": allowance.reason})
    return found, allowed


def name_problems(name: str) -> list[str]:
    problems: list[str] = []
    if not name.isascii():
        problems.append("not ASCII")
    if any(ord(character) < 32 or ord(character) == 127 for character in name):
        problems.append("holds a control character")
    if "\\" in name:
        problems.append("holds a backslash")
    if name.startswith(("/", "..")):
        problems.append("starts with / or ..")
    if re.match(r"[A-Za-z]:", name):
        problems.append("starts with a drive letter")
    if any(part in ("", ".", "..") for part in name.removesuffix("/").split("/")):
        problems.append("has an empty, . or .. part")
    return problems


def manifest_check(files: Mapping[str, bytes]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Compare the release manifest with the extracted files. A missing manifest is
    reported by the root-file rule, not here."""
    if MANIFEST not in files:
        return {"present": False}, []
    try:
        data = json.loads(files[MANIFEST].decode("utf-8"))
        expected = {item["path"]: item["sha256"] for item in data["files"]}
    except (UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError) as error:
        detail = f"not a manifest with a files list ({type(error).__name__})"
        return {"present": True}, [finding(RULE_MANIFEST, MANIFEST, 0, detail)]
    actual = {path: sha256(content) for path, content in files.items() if path != MANIFEST}
    problems = [finding(RULE_MANIFEST, path, 0, "listed but absent") for path in expected]
    problems = [item for item in problems if item["path"] not in actual]
    problems += [
        finding(RULE_MANIFEST, path, 0, "present but not listed")
        for path in actual
        if path not in expected
    ]
    problems += [
        finding(RULE_MANIFEST, path, 0, "SHA-256 differs from the manifest")
        for path in actual
        if path in expected and expected[path] != actual[path]
    ]
    commit = data.get("commit")
    summary = {
        "present": True,
        "commit": commit if isinstance(commit, str) else None,
        "files_listed": len(expected),
        "files_matched": sum(1 for path in actual if expected.get(path) == actual[path]),
    }
    return summary, sorted(problems, key=lambda item: (item["path"], item["value"]))


def gitleaks_command(binary: str, target: str, config: str, report: str) -> list[str]:
    return [
        binary,
        "dir",
        target,
        "--config",
        config,
        "--redact=100",
        "--no-banner",
        "--report-format",
        "json",
        "--report-path",
        report,
    ]


def run_gitleaks(binary: str | None, base: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """``gitleaks dir`` over ``base/assignment3``; rule ids, files and lines only."""
    if binary is None:
        return {"ran": False, "reason": "gitleaks is not on the path"}, []
    config = f"{SCAN_DIR}/{GITLEAKS_CONFIG}"
    if not (base / config).is_file():
        missing = {"ran": False, "reason": f"{GITLEAKS_CONFIG} is missing at the ZIP root"}
        return missing, [finding(RULE_GITLEAKS, GITLEAKS_CONFIG, 0, "configuration missing")]
    report_path = base / GITLEAKS_REPORT
    summary: dict[str, Any] = {"ran": True}
    try:
        version = subprocess.run(
            [binary, "version"],
            capture_output=True,
            check=False,
            stdin=subprocess.DEVNULL,
            timeout=GIT_TIMEOUT_SECONDS,
        )
        summary["version"] = version.stdout.decode("ascii", "replace").strip()
        done = subprocess.run(
            gitleaks_command(binary, SCAN_DIR, config, str(report_path)),
            capture_output=True,
            check=False,
            cwd=base,
            stdin=subprocess.DEVNULL,
            timeout=GITLEAKS_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.SubprocessError) as error:
        summary.update(ran=False, reason=f"gitleaks could not run ({type(error).__name__})")
        return summary, [finding(RULE_GITLEAKS, GITLEAKS_CONFIG, 0, "gitleaks could not run")]
    summary["exit_status"] = done.returncode
    if done.returncode not in (0, 1):
        detail = f"exit status {done.returncode}"
        return summary, [finding(RULE_GITLEAKS, GITLEAKS_CONFIG, 0, detail)]
    try:
        leaks = json.loads(report_path.read_text(encoding="utf-8"))
        found = [
            finding(
                RULE_GITLEAKS,
                str(leak["File"]).removeprefix(f"{SCAN_DIR}/"),
                int(leak["StartLine"]),
                str(leak["RuleID"]),
            )
            for leak in leaks
        ]
    except (OSError, ValueError, KeyError, TypeError) as error:
        detail = f"report not readable ({type(error).__name__})"
        return summary, [finding(RULE_GITLEAKS, GITLEAKS_REPORT, 0, detail)]
    if done.returncode == 1 and not found:
        found = [finding(RULE_GITLEAKS, GITLEAKS_REPORT, 0, "exit status 1 and no leak listed")]
    summary["leaks"] = len(found)
    return summary, found


def extract(archive: zipfile.ZipFile, base: Path, found: list[dict[str, Any]]) -> dict[str, bytes]:
    """Check the entry names and write every file entry under ``base/assignment3`` at its
    own path. Returns entry name -> bytes; problems are appended to ``found``. A name that
    fails a name rule is reported masked and not extracted."""
    infos = archive.infolist()
    for name, count in sorted(Counter(info.filename for info in infos).items()):
        if count > 1:
            found.append(finding(RULE_DUPLICATE, mask(name), 0, f"{count} entries"))
    scan_root = (base / SCAN_DIR).resolve()
    files: dict[str, bytes] = {}
    for info in infos:
        name = info.filename
        problems = name_problems(name)
        if problems:
            found.append(finding(RULE_ENTRY_NAME, mask(name), 0, "; ".join(problems)))
            continue
        if info.is_dir() or name in files:
            continue
        if stat.S_ISLNK(info.external_attr >> 16):
            found.append(finding(RULE_LINK, name, 0, "symbolic link entry"))
            continue
        destination = scan_root / name
        if not destination.resolve().is_relative_to(scan_root):
            found.append(finding(RULE_ENTRY_NAME, mask(name), 0, "leaves the ZIP root"))
            continue
        content = archive.read(info)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(content)
        files[name] = content
    return files


def verify(zip_path: Path, gitleaks: str | None) -> dict[str, Any]:
    """Check one release ZIP; the report never holds the ZIP's path."""
    found: list[dict[str, Any]] = []
    allowed: list[dict[str, Any]] = []
    data = zip_path.read_bytes()
    report: dict[str, Any] = {
        "schema": REPORT_SCHEMA,
        "tool": "scripts/build_release.py verify",
        "zip_sha256": sha256(data),
        "zip_bytes": len(data),
        "checks": list(CHECKS),
    }
    if not NAME.fullmatch(zip_path.name):
        found.append(finding(RULE_ZIP_NAME, "", 0, "does not match firstname_lastname_a3.zip"))
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        found.append(finding(RULE_ZIP, "", 0, "not a ZIP file"))
        return {**report, "allowed": allowed, "findings": found, "passed": False}
    with archive, tempfile.TemporaryDirectory(prefix="a3-release-verify-") as raw_base:
        base = Path(raw_base)
        report["entries"] = len(archive.infolist())
        files = extract(archive, base, found)
        report["root_files"] = {name: name in files for name in (README, PROCESS_LOG, MANIFEST)}
        for name in REQUIRED_AT_ROOT:
            if name not in files:
                found.append(finding(RULE_ROOT, name, 0, "missing at the ZIP root"))
        scanned = 0
        for relative in sorted(files):
            name_found, name_allowed = scan_text(relative, relative, first_line=0)
            found.extend(name_found)
            allowed.extend(name_allowed)
            try:
                text = files[relative].decode("utf-8")
            except UnicodeDecodeError:
                found.append(finding(RULE_NOT_TEXT, relative, 0, "not UTF-8"))
                continue
            if "\0" in text:
                found.append(finding(RULE_NOT_TEXT, relative, 0, "holds a zero byte"))
                continue
            scanned += 1
            if not text.isascii():
                found.append(finding(RULE_NOT_ASCII, relative, 0, "holds non-ASCII characters"))
            text_found, text_allowed = scan_text(relative, text)
            found.extend(text_found)
            allowed.extend(text_allowed)
        report["files_scanned"] = scanned
        report["manifest"], manifest_found = manifest_check(files)
        found.extend(manifest_found)
        report["gitleaks"], gitleaks_found = run_gitleaks(gitleaks, base)
        found.extend(gitleaks_found)
    report["allowed"] = allowed
    report["findings"] = found
    report["passed"] = not found
    return report


# --- command line -------------------------------------------------------------------------


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(
        prog="build_release.py", description="Build or check the Assignment 3 release ZIP."
    )
    commands = top.add_subparsers(dest="command", required=True)
    build_command = commands.add_parser("build", help="build the ZIP from one commit")
    build_command.add_argument("--commit", required=True, help="commit id (7 to 40 hex digits)")
    build_command.add_argument("--name", required=True, help="firstname_lastname_a3.zip")
    build_command.add_argument("--out", required=True, type=Path, help="output directory")
    build_command.add_argument("--video-sha256", dest="video_sha256", help="SHA-256 of the MP4")
    build_command.add_argument(
        "--repo", type=Path, default=ROOT, help="assignment directory inside a Git work tree"
    )
    verify_command = commands.add_parser("verify", help="check a release ZIP")
    verify_command.add_argument("--zip", required=True, type=Path, dest="zip_path")
    return top


def usage_problems(arguments: argparse.Namespace) -> list[str]:
    problems: list[str] = []
    if not NAME.fullmatch(arguments.name):
        problems.append(r"--name must match ^[a-z]+_[a-z]+_a3\.zip$")
    if not COMMIT.fullmatch(arguments.commit):
        problems.append("--commit must be 7 to 40 lower-case hex digits")
    if arguments.video_sha256 is not None and not SHA256_HEX.fullmatch(arguments.video_sha256):
        problems.append("--video-sha256 must be 64 hex digits")
    return problems


def main(argv: Sequence[str] | None = None) -> int:
    try:
        arguments = parser().parse_args(argv)
    except SystemExit as stop:
        return stop.code if isinstance(stop.code, int) else EXIT_USAGE
    if arguments.command == "verify":
        if not arguments.zip_path.is_file():
            print("verify: the ZIP file does not exist", file=sys.stderr)
            return EXIT_USAGE
        report = verify(arguments.zip_path, shutil.which("gitleaks"))
        print(json.dumps(report, indent=1))
        return EXIT_OK if report["passed"] else EXIT_FAILED
    problems = usage_problems(arguments)
    if problems:
        for problem in problems:
            print(f"build: {problem}", file=sys.stderr)
        return EXIT_USAGE
    video = None if arguments.video_sha256 is None else arguments.video_sha256.lower()
    try:
        result = build(arguments.repo, arguments.commit, arguments.name, arguments.out, video)
    except Refused as error:
        print(f"build refused: {error}", file=sys.stderr)
        return EXIT_REFUSED
    except OSError as error:
        print(f"build failed: {type(error).__name__}", file=sys.stderr)
        return EXIT_FAILED
    print(json.dumps(result, indent=1))
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
