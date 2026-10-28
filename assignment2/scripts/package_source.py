"""Build, verify, and reproduce the Assignment 2 source ZIP (SUB-02, SUB-03, SUB-12).

Run from the `assignment2` directory with the standard library only:

    python3 scripts/package_source.py build --commit HEAD --output .artifacts/release
    python3 scripts/package_source.py verify --zip <zip> --manifest <zip>.manifest.json
    python3 scripts/package_source.py reproduce --zip <zip> --report <fresh path>
    python3 scripts/package_source.py compare --accepted git:<C> --release <zip>
    python3 scripts/package_source.py release --zip <zip> --manifest <zip>.manifest.json \
        --accepted <C> --image-digest <sha256:...> --revision <name> --label <value> \
        --link <name>=<commit>:<set> ... --served-link <name>=<evidence> ... \
        --deploy-record <record> ... --report <fresh path>

`build` packages the assignment as it is in one Git commit (or, with `--source-dir`, a
directory without Git). Paths are classified by fixed rules:

- forbidden: `.env` and its variants (but not `.env.example`), keys, certificates,
  credential and service-account files, and personal cloud or agent state. A forbidden
  path in a commit stops the build, because it means a secret was committed; in a
  directory it is left out and listed.
- excluded: the generated index (`chroma_index/`, `data/generated/`), virtualenvs,
  caches, editor state, logs, and build output. They are left out and listed.
- included: everything else, plus `--omit` prefixes the owner chooses to leave out.

Every rule ignores case. Every file to package is also searched for known key shapes
(the recorder's patterns: `sk-`, `tvly-`, `AIza`, private-key headers, and others); a
match stops the build in both modes, and `verify` reports it, without the matched text.

The ZIP is deterministic: sorted entries, a fixed timestamp, and fixed permissions, so
the same commit always gives the same ZIP digest. It contains `SOURCE_MANIFEST.json`
(the commit, every file's SHA-256, the exclusions, and the required-file check), and
`build` writes the same manifest plus the ZIP's own digest next to the ZIP.

`build` also scans the extracted ZIP with Gitleaks, once with the shipped
`.gitleaks.toml` and once with the default rules only, and records both results in the
release manifest (ADR 0072).

`verify` re-reads a ZIP and checks it against its manifest (T-PKG-02); with the release
manifest and `--gitleaks both` it rescans and checks the README's "Secret scanning"
section against the recorded results (T-PKG-05). `reproduce`
extracts a ZIP into an empty temporary directory outside any repository, installs it,
rebuilds what it can of the index without paid calls, runs the tests, and starts the
app (T-PKG-03). `compare` checks that two sources (a manifest, a ZIP, or `git:<rev>`)
have identical production files (ADR 0071), or with `--set application` identical
application files (ADR 0073): the release-linkage rule of T-PKG-04.
Reports record steps, exit codes, and counts, never command output, credentials, or
local absolute paths.
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import importlib.util
import io
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any, Final

ASSIGNMENT_ROOT: Final = Path(__file__).resolve().parents[1]
SCHEMA_VERSION: Final = 1
MANIFEST_NAME: Final = "SOURCE_MANIFEST.json"
DEFAULT_ROOT_NAME: Final = "assignment2"
FIXED_TIME: Final = (1980, 1, 1, 0, 0, 0)

# Handout Section 5 deliverables plus the files a clean reproduction needs. `build`
# reports which are missing; `--final` turns any missing one into an error.
REQUIRED_FILES: Final = (
    "README.md",
    "PROCESS_LOG.md",
    "requirements.txt",
    ".env.example",
    "main.py",
    "Dockerfile",
    "deploy.sh",
    # Needed by the README's deploy commands; presence only, not in the production set
    # (ADR 0074: the deployed settings are read back live).
    "deploy/service.env",
    "deploy/create_secrets.sh",
    "deploy/cloudbuild.yaml",
    "deploy/compact_sqlite.py",
    "docs/architecture.md",
    "docs/evaluation.md",
    "docs/cost_analysis.md",
    "src/eval/ragas_eval.py",
    "static/index.html",
    "static/app.js",
    "static/styles.css",
    "pyproject.toml",
    "uv.lock",
    ".python-version",
    "data/corpus/manifest-v2.json",
)

# Forbidden: a secret or private state. Patterns follow `.gitignore` and
# `tests/test_ignore_policy.py`.
FORBIDDEN_DIRECTORIES: Final = frozenset(
    {"secrets", ".secrets", "credentials", ".credentials", ".ssh", ".aws", ".azure"}
    | {".gcloud", ".kube"}
)
FORBIDDEN_DIRECTORY_PATHS: Final = (".config/gcloud", ".config/gh", ".claude/projects")
FORBIDDEN_DIRECTORY_PATHS_CODEX: Final = (
    ".codex/sessions",
    ".codex/archived_sessions",
    ".codex/log",
    ".codex/logs",
)
FORBIDDEN_NAMES: Final = frozenset(
    {".env", ".envrc", ".netrc", ".pypirc", ".git-credentials"}
    | {"id_rsa", "id_dsa", "id_ecdsa", "id_ed25519", "application_default_credentials.json"}
)
FORBIDDEN_GLOBS: Final = (
    ".env.*",
    ".envrc.*",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "*service-account*.json",
    "*service_account*.json",
    "credentials*.json",
    "client_secret*.json",
)
FORBIDDEN_FILE_PATHS: Final = (
    ".codex/auth.json",
    ".codex/history.jsonl",
    ".claude/.credentials.json",
    ".claude/settings.local.json",
    ".claude/history.jsonl",
)
ALLOWED_NAMES: Final = frozenset({".env.example"})

# Excluded: generated, reproducible, or local-only.
GENERATED_PREFIXES: Final = ("chroma_index/", "data/generated/")

# Application files (ADR 0073): the code and data that produce an answer. This is the one
# definition; the M9 evaluation runner links its records with the same set. Evaluation
# evidence run before the container and deployment files exist (M9a RAGAS) is linked to
# the accepted commit on this set. The evaluation runner in src/eval/ is not part of it,
# and no application module imports it.
APPLICATION_PREFIXES: Final = ("src/", "static/", "data/corpus/")
NOT_APPLICATION_PREFIXES: Final = ("src/eval/",)
APPLICATION_FILES: Final = frozenset({"main.py", "uv.lock", "requirements.txt"})
# Production files (ADR 0071): the application set plus what builds and deploys it. The
# ZIP and every piece of evidence produced on the deployed build use this set.
BUILD_AND_DEPLOY_FILES: Final = frozenset(
    {"pyproject.toml", ".env.example", "Dockerfile", ".dockerignore", ".gcloudignore"}
    | {"deploy.sh"}
)
EXCLUDED_DIRECTORIES: Final = frozenset(
    {".git", ".venv", "venv", "env", "__pycache__", ".pytest_cache", ".ruff_cache"}
    | {".mypy_cache", ".tox", ".nox", ".hypothesis", "node_modules", "dist", "build"}
    | {".artifacts", ".local", ".private", ".idea", ".vscode", "logs", "traces"}
    | {"raw_logs", "raw_traces", "htmlcov"}
)
EXCLUDED_GLOBS: Final = (
    "*.py[cod]",
    ".DS_Store",
    "._*",
    "*.swp",
    "*.swo",
    "*~",
    "*.log",
    "*.log.*",
    ".coverage",
    ".coverage.*",
    "coverage.xml",
    "*.sqlite-wal",
    "*.sqlite-shm",
    "*.sqlite-journal",
    "*.sqlite3-wal",
    "*.sqlite3-shm",
    "*.sqlite3-journal",
    "*.db-wal",
    "*.db-shm",
    "*.db-journal",
)

# T-PKG-05 (ADR 0072): what the README's secret-scanning section must name.
README_SCAN_HEADING: Final = "## Secret scanning"
README_SCAN_NAMES: Final = (
    "planning/evidence/m5-scanner-review-20261027.json",
    "ADR 0037",
    "ADR 0038",
    "gitleaks dir . --config .gitleaks.toml",
)
# E37: what `--final` refuses in the graded documents (handout 5.5; SUBMISSION_CHECKLIST).
PROCESS_LOG_SECTIONS: Final = (
    "## AI tools used",
    "## Development narrative",
    "## Verification narrative",
    "## What I learned",
)
PROCESS_LOG_WORDS: Final = (200, 300)
PROCESS_LOG_SKELETON_MARKERS: Final = ("[OWNER:", "SKELETON ONLY", "Facts for the owner")
UNFINISHED_MARKERS: Final = ("Pending (", "Draft; verified in M8")
README_SCAN_COUNT: Final = re.compile(r"reports (\d[\d,]*) `generic-api-key` findings")
REQUIREMENT: Final = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)(\[[^\]]*\])?==([^\s;\\]+)")
CREDENTIAL_ENV: Final = (
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "GOOGLE_API_KEY",
    "GEMINI_API_KEY",
    "TAVILY_API_KEY",
    "TAVILY_MCP_URL",
    "GOOGLE_APPLICATION_CREDENTIALS",
)
SUMMARY_LINE: Final = re.compile(r"^=*\s*(\d+ (?:passed|failed|skipped|error|errors)\b.*?)\s*=*$")
UNITTEST_LINE: Final = re.compile(r"^Ran (\d+) tests? in ")


class PackagingError(Exception):
    """The source cannot be packaged, or a package fails verification."""


@dataclass(frozen=True)
class SourceFile:
    path: str
    data: bytes
    executable: bool = False


@dataclass
class Selection:
    files: list[SourceFile] = field(default_factory=list)
    excluded: dict[str, list[str]] = field(default_factory=dict)
    forbidden: list[str] = field(default_factory=list)
    omitted: list[str] = field(default_factory=list)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def classify(path: str) -> tuple[str, str]:
    """Return ("forbidden" | "excluded" | "included", reason) for an assignment path.

    Every rule compares lower-cased names, so `.ENV`, `ID_RSA`, or `Secrets/` match as
    `.env`, `id_rsa`, and `secrets/` do (E34): a case-sensitive checkout does not ignore
    them, and a case-insensitive file system opens `.ENV` as `.env`. Only the exact
    name `.env.example` is allowed.
    """
    posix = PurePosixPath(path.lower())
    parts = posix.parts
    name = posix.name
    directories = parts[:-1]
    if PurePosixPath(path).name not in ALLOWED_NAMES:
        if any(part in FORBIDDEN_DIRECTORIES for part in directories):
            return "forbidden", "credential directory"
        joined = "/".join(parts)
        for prefix in FORBIDDEN_DIRECTORY_PATHS + FORBIDDEN_DIRECTORY_PATHS_CODEX:
            if joined.startswith(prefix + "/") or f"/{prefix}/" in f"/{joined}":
                return "forbidden", "private agent or cloud state"
        if any(joined == p or joined.endswith("/" + p) for p in FORBIDDEN_FILE_PATHS):
            return "forbidden", "private agent state"
        if ".codex" in directories and fnmatch.fnmatchcase(name, "state_*.sqlite*"):
            return "forbidden", "private agent state"
        if name in FORBIDDEN_NAMES or any(fnmatch.fnmatchcase(name, g) for g in FORBIDDEN_GLOBS):
            return "forbidden", "environment, key, or credential file"
    if any(f"/{prefix}" in f"/{posix.as_posix()}" for prefix in GENERATED_PREFIXES):
        return "excluded", "generated index or data"
    for part in directories:
        if part in EXCLUDED_DIRECTORIES or part.endswith(".egg-info"):
            return "excluded", f"local or generated directory {part}/"
    if any(fnmatch.fnmatchcase(name, g.lower()) for g in EXCLUDED_GLOBS):
        return "excluded", "cache, editor, or log file"
    return "included", ""


_KEY_PATTERNS: list[re.Pattern[str]] = []


def key_patterns() -> list[re.Pattern[str]]:
    """The recorder's known-key patterns (`scripts/workflow.py` SECRET_PATTERNS): OpenAI and
    Anthropic `sk-`, Tavily `tvly-` (including `tvly-dev-`), Google `AIza`, GitHub tokens,
    URLs with a password, and private-key headers. One definition for both tools (E34)."""
    if not _KEY_PATTERNS:
        spec = importlib.util.spec_from_file_location(
            "a2_workflow_patterns", Path(__file__).with_name("workflow.py")
        )
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _KEY_PATTERNS.extend(module.SECRET_PATTERNS)
    return _KEY_PATTERNS


def key_content(files: Iterable[SourceFile]) -> list[str]:
    """Paths whose bytes match a known-key pattern; Gitleaks misses some Tavily forms (E34).

    Bytes are read as Latin-1, so binary files are searched too. Only paths are returned,
    never the matched text.
    """
    patterns = key_patterns()
    return sorted(
        f.path for f in files if any(p.search(f.data.decode("latin-1")) for p in patterns)
    )


Skipped = list[tuple[str, str, str]]  # (path, "forbidden" or "excluded", reason), unread


def _select(
    entries: Iterable[SourceFile],
    *,
    mode: str,
    omit: Sequence[str],
    skipped: Sequence[tuple[str, str, str]] = (),
) -> Selection:
    selection = Selection()
    for path, kind, reason in skipped:
        if kind == "forbidden":
            selection.forbidden.append(path)
        else:
            selection.excluded.setdefault(reason, []).append(path)
    prefixes = tuple(p.rstrip("/") + "/" for p in omit)
    for entry in sorted(entries, key=lambda e: e.path):
        kind, reason = classify(entry.path)
        if kind == "forbidden":
            selection.forbidden.append(entry.path)
            continue
        if kind == "excluded":
            selection.excluded.setdefault(reason, []).append(entry.path)
            continue
        if prefixes and (entry.path + "/").startswith(prefixes):
            selection.omitted.append(entry.path)
            continue
        selection.files.append(entry)
    if selection.forbidden and mode == "git":
        raise PackagingError(
            "The commit contains forbidden paths (a committed secret or private state): "
            + ", ".join(selection.forbidden)
        )
    return selection


def _git(root: Path, *args: str, stdin: bytes | None = None) -> bytes:
    try:
        result = subprocess.run(
            ["git", *args], cwd=root, input=stdin, capture_output=True, check=True
        )
    except FileNotFoundError as error:
        raise PackagingError("Git is not installed; use --source-dir instead.") from error
    except subprocess.CalledProcessError as error:
        raise PackagingError(f"git {args[0]} failed (exit {error.returncode}).") from error
    return result.stdout


def _read_blobs(top: Path, objects: Sequence[str]) -> list[bytes]:
    """Raw blob contents from the object store, in order (`git cat-file --batch`)."""
    output = _git(top, "cat-file", "--batch", stdin="".join(f"{o}\n" for o in objects).encode())
    blobs: list[bytes] = []
    position = 0
    for expected in objects:
        header_end = output.index(b"\n", position)
        oid, kind, size = output[position:header_end].decode().split()
        if oid != expected or kind != "blob":
            raise PackagingError(f"Unexpected object from git cat-file: {oid} {kind}")
        start = header_end + 1
        blobs.append(output[start : start + int(size)])
        position = start + int(size) + 1
    return blobs


def git_source(root: Path, commit: str) -> tuple[list[SourceFile], dict[str, Any]]:
    """The assignment's files exactly as committed: raw blobs from the object store.

    `git archive` would apply the builder's `core.autocrlf`, `core.eol`, and attributes
    (`export-ignore`, `eol`), so the same commit could give other bytes or fewer files
    (E35). `git ls-tree` and `git cat-file --batch` apply no conversion.
    """
    full = _git(root, "rev-parse", "--verify", f"{commit}^{{commit}}").decode().strip()
    prefix = _git(root, "rev-parse", "--show-prefix").decode().strip()
    treeish = f"{full}:{prefix.rstrip('/')}" if prefix else f"{full}^{{tree}}"
    tree = _git(root, "rev-parse", "--verify", treeish).decode().strip()
    # From a subdirectory, ls-tree would scope the listing to that subdirectory again.
    top = Path(_git(root, "rev-parse", "--show-toplevel").decode().strip())
    entries: list[tuple[str, str, str]] = []
    for record in _git(top, "ls-tree", "-r", "-z", tree).split(b"\0"):
        if not record:
            continue
        meta, path = record.decode("utf-8").split("\t", 1)
        mode, kind, oid = meta.split()
        if kind != "blob" or mode not in ("100644", "100755"):
            raise PackagingError(f"Not a regular file in the commit: {path} ({mode} {kind})")
        entries.append((mode, oid, path))
    if not entries:
        raise PackagingError("The commit has no files under the assignment directory.")
    blobs = _read_blobs(top, [oid for _, oid, _ in entries])
    files = [
        SourceFile(path, data, mode == "100755")
        for (mode, _, path), data in zip(entries, blobs, strict=True)
    ]
    committed = _git(root, "show", "-s", "--format=%cI", full).decode().strip()
    source = {
        "mode": "git",
        "commit": full,
        "commit_time": committed,
        "tree": tree,
        "path_in_repository": prefix.rstrip("/") or ".",
    }
    return files, source


def directory_source(directory: Path) -> tuple[list[SourceFile], dict[str, Any], Skipped]:
    """Files under a directory without Git (a standalone copy).

    Each path is classified before it is touched (E38): an excluded or forbidden
    directory, such as a virtualenv with its `bin/python` link or the generated index, is
    pruned and listed once, and only files that will be packaged are read. A symbolic
    link stops the build only where it would be packaged.
    """
    files: list[SourceFile] = []
    skipped: Skipped = []
    for current, folders, names in os.walk(directory, followlinks=False):
        here = Path(current)
        kept = []
        for folder in sorted(folders):
            relative = (here / folder).relative_to(directory).as_posix()
            kind, reason = classify(relative + "/-")
            if kind != "included":
                skipped.append((relative + "/", kind, reason))
            elif (here / folder).is_symlink():
                raise PackagingError(f"Symbolic links are not packaged: {relative}")
            else:
                kept.append(folder)
        folders[:] = kept
        for name in sorted(names):
            path = here / name
            relative = path.relative_to(directory).as_posix()
            kind, reason = classify(relative)
            if kind != "included":
                skipped.append((relative, kind, reason))
                continue
            if path.is_symlink():
                raise PackagingError(f"Symbolic links are not packaged: {relative}")
            executable = bool(path.stat().st_mode & 0o111)
            files.append(SourceFile(relative, path.read_bytes(), executable))
    return files, {"mode": "directory", "commit": None}, skipped


def requirements_check(files: Sequence[SourceFile]) -> dict[str, Any]:
    """T-PKG-01 subset: every requirement line in requirements.txt is pinned with ==."""
    entry = next((f for f in files if f.path == "requirements.txt"), None)
    if entry is None:
        return {"present": False, "pinned": False, "packages": 0, "unpinned": []}
    unpinned: list[str] = []
    count = 0
    for line in entry.data.decode("utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith(("#", "--hash")):
            continue
        count += 1
        if not REQUIREMENT.match(stripped):
            unpinned.append(stripped.split()[0])
    return {"present": True, "pinned": not unpinned, "packages": count, "unpinned": unpinned}


def source_manifest(selection: Selection, source: dict[str, Any]) -> dict[str, Any]:
    paths = {f.path for f in selection.files}
    present = [name for name in REQUIRED_FILES if name in paths]
    missing = [name for name in REQUIRED_FILES if name not in paths]
    return {
        "schema_version": SCHEMA_VERSION,
        "kind": "csci599-assignment2-source-manifest",
        "source": source,
        "file_count": len(selection.files),
        "total_bytes": sum(len(f.data) for f in selection.files),
        "required_files": {"present": present, "missing": missing, "complete": not missing},
        "requirements": requirements_check(selection.files),
        "generated_index_included": any(p.startswith(GENERATED_PREFIXES) for p in paths),
        "excluded": {reason: len(items) for reason, items in sorted(selection.excluded.items())},
        "forbidden_left_out": sorted(selection.forbidden),
        "omitted_prefixes": sorted({p for p in selection.omitted}),
        "files": [
            {"path": f.path, "sha256": sha256_bytes(f.data), "bytes": len(f.data)}
            for f in selection.files
        ],
    }


def _manifest_bytes(manifest: dict[str, Any]) -> bytes:
    # One field per line, so no file name sits next to a digest (ADR 0037).
    return (json.dumps(manifest, indent=2, ensure_ascii=True) + "\n").encode("ascii")


def write_zip(target: Path, root_name: str, files: Sequence[SourceFile], manifest: bytes) -> None:
    with zipfile.ZipFile(target, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        entries = [*files, SourceFile(MANIFEST_NAME, manifest)]
        for entry in sorted(entries, key=lambda e: e.path):
            info = zipfile.ZipInfo(f"{root_name}/{entry.path}", date_time=FIXED_TIME)
            info.create_system = 3
            info.external_attr = (0o100755 if entry.executable else 0o100644) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, entry.data, compresslevel=9)


def build_package(
    output: Path,
    *,
    root: Path = ASSIGNMENT_ROOT,
    commit: str | None = None,
    source_dir: Path | None = None,
    omit: Sequence[str] = (),
    final: bool = False,
    root_name: str = DEFAULT_ROOT_NAME,
) -> dict[str, Any]:
    """Build the ZIP and its external manifest; return the external manifest."""
    if (commit is None) == (source_dir is None):
        raise PackagingError("Give exactly one of --commit or --source-dir.")
    skipped: Skipped = []
    if commit is not None:
        entries, source = git_source(root, commit)
        mode = "git"
    else:
        assert source_dir is not None
        entries, source, skipped = directory_source(source_dir)
        mode = "directory"
    if any(e.path == MANIFEST_NAME for e in entries):
        raise PackagingError(f"The source already contains {MANIFEST_NAME}.")
    selection = _select(entries, mode=mode, omit=omit, skipped=skipped)
    keyed = key_content(selection.files)
    if keyed:
        raise PackagingError("Key-like content in files to package: " + ", ".join(keyed))
    manifest = source_manifest(selection, source)
    if not manifest["requirements"]["pinned"]:
        raise PackagingError(
            "requirements.txt is missing or has unpinned lines: "
            + ", ".join(manifest["requirements"]["unpinned"] or ["(file missing)"])
        )
    if manifest["generated_index_included"]:
        raise PackagingError("Generated index files were selected; refusing to package them.")
    if final and manifest["required_files"]["missing"]:
        raise PackagingError(
            "Required files are missing: " + ", ".join(manifest["required_files"]["missing"])
        )
    if final:
        unfinished = final_document_problems(selection.files)
        if unfinished:
            raise PackagingError("Documents are not final: " + "; ".join(unfinished))
    if final and shutil.which("gitleaks") is None:
        raise PackagingError("--final needs Gitleaks to record the secret scans (ADR 0072).")
    output.mkdir(parents=True, exist_ok=True)
    stem = f"csci599-assignment2-source-{(source.get('commit') or 'directory')[:12]}"
    zip_path = output / f"{stem}.zip"
    manifest_path = output / f"{stem}.manifest.json"
    if zip_path.exists() or manifest_path.exists():
        raise PackagingError(f"Refusing to overwrite {zip_path.name}; choose a fresh output.")
    internal = _manifest_bytes(manifest)
    write_zip(zip_path, root_name, selection.files, internal)
    data = zip_path.read_bytes()
    secret_scan = scan_zip(zip_path)
    if final:
        readme = next((f.data for f in selection.files if f.path == "README.md"), None)
        problems = scan_problems(secret_scan, readme)
        if problems:
            zip_path.unlink()
            raise PackagingError("Secret-scan check failed: " + "; ".join(problems))
    external = {
        **manifest,
        "zip": {
            "name": zip_path.name,
            "root": root_name,
            "sha256": sha256_bytes(data),
            "bytes": len(data),
            "internal_manifest_sha256": sha256_bytes(internal),
        },
        "secret_scan": secret_scan,
        "created_at_utc": datetime.now(UTC).isoformat(),
        "tool": {
            "script": "scripts/package_source.py",
            "sha256": sha256_bytes(Path(__file__).read_bytes()),
            "python": sys.version.split()[0],
        },
    }
    manifest_path.write_bytes(_manifest_bytes(external))
    return external


def verify_package(zip_path: Path, manifest_path: Path | None = None) -> dict[str, Any]:
    """T-PKG-02: the ZIP holds exactly its manifest's files, and nothing forbidden."""
    problems: list[str] = []
    data = zip_path.read_bytes()
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = [i.filename for i in zf.infolist() if not i.is_dir()]
        roots = {PurePosixPath(n).parts[0] for n in names}
        if len(roots) != 1:
            raise PackagingError("The ZIP must have exactly one top-level directory.")
        root_name = roots.pop()
        contents = {n[len(root_name) + 1 :]: zf.read(n) for n in names}
    internal_bytes = contents.pop(MANIFEST_NAME, None)
    if internal_bytes is None:
        raise PackagingError(f"The ZIP has no {MANIFEST_NAME}.")
    manifest = json.loads(internal_bytes)
    listed = {f["path"]: f for f in manifest["files"]}
    for path in sorted(set(contents) - set(listed)):
        problems.append(f"not in the manifest: {path}")
    for path in sorted(set(listed) - set(contents)):
        problems.append(f"missing from the ZIP: {path}")
    for path, body in contents.items():
        entry = listed.get(path)
        if entry is not None and entry["sha256"] != sha256_bytes(body):
            problems.append(f"digest differs: {path}")
        kind, reason = classify(path)
        if kind != "included":
            problems.append(f"{kind} path in the ZIP ({reason}): {path}")
    files = [SourceFile(p, b) for p, b in contents.items()]
    problems.extend(f"key-like content in the ZIP: {path}" for path in key_content(files))
    pins = requirements_check(files)
    if not pins["pinned"]:
        problems.append("requirements.txt is missing or has unpinned lines")
    missing = [name for name in REQUIRED_FILES if name not in contents]
    external: dict[str, Any] | None = None
    if manifest_path is not None:
        external = json.loads(manifest_path.read_text(encoding="utf-8"))
        if external["zip"]["sha256"] != sha256_bytes(data):
            problems.append("the ZIP digest differs from the release manifest")
        if external["zip"]["internal_manifest_sha256"] != sha256_bytes(internal_bytes):
            problems.append("the internal manifest differs from the release manifest")
        if external["source"] != manifest["source"] or external["files"] != manifest["files"]:
            problems.append("the release manifest lists other files or another source")
    return {
        "zip_sha256": sha256_bytes(data),
        "source": manifest["source"],
        "file_count": len(contents),
        "required_missing": missing,
        "requirements": pins,
        "release_manifest_checked": external is not None,
        "problems": problems,
        "passed": not problems,
    }


def gitleaks_scan(directory: Path, config: Path | None) -> dict[str, Any]:
    """Run Gitleaks on an extracted tree; record only the finding count and rule IDs."""
    binary = shutil.which("gitleaks")
    if binary is None:
        return {"ran": False, "reason": "gitleaks is not installed"}
    with tempfile.TemporaryDirectory(prefix="a2-gitleaks-") as scratch:
        report = Path(scratch) / "report.json"
        if config is None:
            # Without --config, Gitleaks loads <target>/.gitleaks.toml; force stock rules.
            config_used = Path(scratch) / "default-rules.toml"
            config_used.write_text("[extend]\nuseDefault = true\n", encoding="ascii")
        else:
            config_used = config
        command = [binary, "dir", str(directory), "--redact=100", "--no-banner"]
        command += ["--report-format", "json", "--report-path", str(report), "--exit-code", "0"]
        command += ["--config", str(config_used)]
        result = subprocess.run(command, capture_output=True)
        if not report.is_file():
            return {"ran": False, "reason": f"gitleaks exited {result.returncode} with no report"}
        findings = json.loads(report.read_text(encoding="utf-8") or "[]")
    rules: dict[str, int] = {}
    folders: dict[str, int] = {}
    for item in findings:
        rules[item.get("RuleID", "?")] = rules.get(item.get("RuleID", "?"), 0) + 1
        name = str(item.get("File", ""))
        for base in (str(directory), str(directory.resolve())):
            name = name.removeprefix(base + "/")
        top = "/".join(PurePosixPath(name).parts[:2])
        folders[top] = folders.get(top, 0) + 1
    return {
        "ran": True,
        "exit_code": result.returncode,
        "config": "assignment .gitleaks.toml" if config is not None else "default rules only",
        "findings": len(findings),
        "rules": rules,
        "folders": folders,
    }


def process_log_words(text: str) -> dict[str, int]:
    """Words under each of the four required headings, without HTML comments."""
    text = re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL)
    lines = text.splitlines()
    counts: dict[str, int] = {}
    for heading in PROCESS_LOG_SECTIONS:
        if heading not in lines:
            continue
        start = lines.index(heading) + 1
        end = next((i for i in range(start, len(lines)) if lines[i].startswith("#")), len(lines))
        counts[heading] = len(" ".join(lines[start:end]).split())
    return counts


def final_document_problems(files: Sequence[SourceFile]) -> list[str]:
    """E37: the owner's process log is written and no document is still marked unfinished."""
    texts = {f.path: f.data.decode("utf-8", "replace") for f in files}
    problems: list[str] = []
    log = texts.get("PROCESS_LOG.md", "")
    problems += [
        f"PROCESS_LOG.md still has {m!r}" for m in PROCESS_LOG_SKELETON_MARKERS if m in log
    ]
    counts = process_log_words(log)
    missing = [h for h in PROCESS_LOG_SECTIONS if h not in counts]
    if missing:
        problems.append("PROCESS_LOG.md lacks " + ", ".join(repr(h) for h in missing))
    low, high = PROCESS_LOG_WORDS
    total = sum(counts.values())
    if not low <= total <= high:
        problems.append(f"PROCESS_LOG.md has {total} words in its four sections, not {low}-{high}")
    for path in ("docs/architecture.md", "README.md"):
        for marker in UNFINISHED_MARKERS:
            if marker in texts.get(path, ""):
                problems.append(f"{path} still has {marker!r}")
    return problems


def _scan_summary(scan: dict[str, Any]) -> dict[str, Any]:
    if not scan.get("ran"):
        return {"ran": False, "reason": scan.get("reason")}
    return {key: scan[key] for key in ("ran", "config", "findings", "rules", "folders")}


def scan_zip(zip_path: Path) -> dict[str, Any]:
    """Both Gitleaks scans of the extracted ZIP (ADR 0072): counts, rule IDs, folders."""
    binary = shutil.which("gitleaks")
    if binary is None:
        return {"ran": False, "reason": "gitleaks is not installed"}
    version = subprocess.run([binary, "version"], capture_output=True, text=True).stdout
    with tempfile.TemporaryDirectory(prefix="a2-scan-") as scratch:
        with zipfile.ZipFile(zip_path) as zf:
            zf.extractall(scratch)
            (top,) = {PurePosixPath(n).parts[0] for n in zf.namelist()}
        tree = Path(scratch) / top
        config = tree / ".gitleaks.toml"
        shipped = (
            gitleaks_scan(tree, config)
            if config.is_file()
            else {"ran": False, "reason": "the ZIP has no .gitleaks.toml"}
        )
        default = gitleaks_scan(tree, None)
    return {
        "ran": True,
        "gitleaks_version": version.strip(),
        "assignment": _scan_summary(shipped),
        "default": _scan_summary(default),
    }


def readme_scan_problems(readme: str | None, default_findings: Any) -> list[str]:
    """T-PKG-05: the README's secret-scanning section names the review and the count."""
    if readme is None:
        return ["README.md is missing"]
    lines = readme.splitlines()
    if README_SCAN_HEADING not in lines:
        return [f"README.md has no '{README_SCAN_HEADING}' section"]
    start = lines.index(README_SCAN_HEADING) + 1
    end = next((i for i in range(start, len(lines)) if lines[i].startswith("## ")), len(lines))
    section = " ".join(" ".join(lines[start:end]).split())
    problems = [f"the section does not name {n}" for n in README_SCAN_NAMES if n not in section]
    if isinstance(default_findings, int):
        # E36: only the fixed phrase counts, so "46 event files" or "--redact=100" cannot.
        stated = [int(n.replace(",", "")) for n in README_SCAN_COUNT.findall(section)]
        if not stated or any(n != default_findings for n in stated):
            problems.append(
                f"the section does not state the default-rule count {default_findings}"
                " as 'reports <count> `generic-api-key` findings'"
            )
    return problems


def scan_problems(scan: dict[str, Any], readme: bytes | str | None) -> list[str]:
    """Problems with one scan record: it ran, the shipped config is clean, README agrees."""
    if not scan.get("ran"):
        return [f"the secret scans did not run ({scan.get('reason')})"]
    problems: list[str] = []
    shipped, default = scan["assignment"], scan["default"]
    if not shipped.get("ran") or shipped.get("findings") != 0:
        problems.append("the scan with the shipped .gitleaks.toml did not run clean")
    if not default.get("ran"):
        problems.append("the default-rule scan did not run")
    text = readme.decode("utf-8") if isinstance(readme, bytes) else readme
    problems.extend(readme_scan_problems(text, default.get("findings")))
    return problems


def scan_check(
    zip_path: Path, recorded: dict[str, Any] | None, fresh: dict[str, Any] | None = None
) -> dict[str, Any]:
    """T-PKG-05: a fresh scan equals the release manifest's record, and the README agrees."""
    fresh = fresh if fresh is not None else scan_zip(zip_path)
    with zipfile.ZipFile(zip_path) as zf:
        readmes = [n for n in zf.namelist() if n.count("/") == 1 and n.endswith("/README.md")]
        readme = zf.read(readmes[0]) if readmes else None
    problems = scan_problems(fresh, readme)
    if recorded is None:
        problems.append("the release manifest records no secret_scan")
    elif fresh.get("ran"):
        for key in ("assignment", "default"):
            if recorded.get(key) != fresh[key]:
                problems.append(f"the {key} scan differs from the release manifest")
    return {
        "check": "T-PKG-05 secret-scan disclosure (ADR 0072)",
        "fresh": fresh,
        "recorded_gitleaks_version": (recorded or {}).get("gitleaks_version"),
        "problems": problems,
        "passed": not problems,
    }


# ------------------------------------------------------------- release linkage


def is_application(path: str) -> bool:
    """ADR 0073: a file that produces answers (src/ without src/eval/, static/, ...)."""
    if path.startswith(NOT_APPLICATION_PREFIXES):
        return False
    return path in APPLICATION_FILES or path.startswith(APPLICATION_PREFIXES)


def is_production(path: str) -> bool:
    """ADR 0071: an application file, or a file that builds or deploys the service."""
    return is_application(path) or path in BUILD_AND_DEPLOY_FILES


FILE_SETS: Final = {"production": is_production, "application": is_application}


def source_digests(spec: str, root: Path = ASSIGNMENT_ROOT) -> tuple[dict[str, str], Any]:
    """File digests and source facts from `git:<rev>`, a ZIP, or a manifest file."""
    if spec.startswith("git:"):
        entries, source = git_source(root, spec[len("git:") :])
        selection = _select(entries, mode="git", omit=())
        return {f.path: sha256_bytes(f.data) for f in selection.files}, source
    path = Path(spec)
    if path.suffix == ".zip":
        report = verify_package(path)
        if not report["passed"]:
            raise PackagingError(f"{path.name} fails verification: {report['problems']}")
        with zipfile.ZipFile(path) as zf:
            (name,) = [n for n in zf.namelist() if n.endswith("/" + MANIFEST_NAME)]
            manifest = json.loads(zf.read(name))
    else:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    return {f["path"]: f["sha256"] for f in manifest["files"]}, manifest["source"]


def compare_sources(
    accepted: str, release: str, root: Path = ASSIGNMENT_ROOT, *, file_set: str = "production"
) -> dict[str, Any]:
    """T-PKG-04: the release has exactly the accepted build's files of one set.

    `production` (ADR 0071) is for the ZIP and for evidence produced on the deployed
    build; `application` (ADR 0073) is for evaluation evidence run before deployment.
    """
    member = FILE_SETS[file_set]
    base, base_source = source_digests(accepted, root)
    other, other_source = source_digests(release, root)
    old = {p: d for p, d in base.items() if member(p)}
    new = {p: d for p, d in other.items() if member(p)}
    added = sorted(new.keys() - old.keys())
    removed = sorted(old.keys() - new.keys())
    changed = sorted(p for p in old.keys() & new.keys() if old[p] != new[p])
    others = [
        p for p in base.keys() | other.keys() if not member(p) and base.get(p) != other.get(p)
    ]
    return {
        "check": f"T-PKG-04 {file_set}-file equality (ADR 0071, ADR 0073)",
        "file_set": file_set,
        "accepted": base_source,
        "release": other_source,
        f"{file_set}_files": {"accepted": len(old), "release": len(new)},
        "added": added,
        "removed": removed,
        "changed": changed,
        "other_files_differing": len(others),
        "passed": bool(old) and not (added or removed or changed),
    }


def release_manifest(
    zip_path: Path,
    manifest_path: Path,
    *,
    accepted: str,
    image_digest: str,
    revision: str,
    label: str | None,
    links: Sequence[tuple[str, str, str]],
    served: Sequence[tuple[str, Path]] = (),
    deploy_records: Sequence[Path] = (),
    root: Path = ASSIGNMENT_ROOT,
) -> dict[str, Any]:
    """T-PKG-04 (ADR 0071, ADR 0073): tie the ZIP and the revision to the accepted commit.

    Every comparison is recorded exactly as computed; `passed` is true only when all of
    them pass. `links` are (name, commit, file set) for each evidence file: the ZIP's
    commit and evidence produced on the deployed build use `production`, evaluation
    evidence run before deployment uses `application`. `label` is the revision's
    `source_commit` label as read with a value-free format, or None when not read.
    `served` are (name, evidence path) for live-run evidence, linked a second time
    through the image that served it (ADR 0074); they are recorded separately, with
    their own result, and do not change `passed`.
    """
    if served and not deploy_records:
        raise PackagingError("Served-image links need the deploy records (--deploy-record).")
    verification = verify_package(zip_path, manifest_path)
    release = json.loads(manifest_path.read_text(encoding="utf-8"))
    full_accepted = _git(root, "rev-parse", "--verify", f"{accepted}^{{commit}}").decode().strip()
    zip_commit = release["source"].get("commit")
    comparisons = [
        {"name": "ZIP commit", **compare_sources(f"git:{full_accepted}", str(zip_path), root)}
    ]
    for name, commit, file_set in links:
        result = compare_sources(f"git:{full_accepted}", f"git:{commit}", root, file_set=file_set)
        comparisons.append({"name": name, **result})
    label_check: dict[str, Any] = {
        "expected_form_adr_0071": "commit-sha=<40-hex accepted commit>",
        "read": label,
        "names_accepted_commit": bool(label)
        and re.fullmatch(r"[0-9a-f]{7,40}", label or "") is not None
        and full_accepted.startswith(label or "-"),
    }
    summary = [
        {
            "name": c["name"],
            "file_set": c["file_set"],
            "release_commit": (c["release"] or {}).get("commit"),
            "added": c["added"],
            "removed": c["removed"],
            "changed": c["changed"],
            "passed": c["passed"],
        }
        for c in comparisons
    ]
    served_links = [
        served_image_link(name, path, deploy_records, image_digest, root) for name, path in served
    ]
    return {
        "check": "T-PKG-04 release linkage (ADR 0071, ADR 0073)",
        "accepted_commit": full_accepted,
        "zip": release["zip"],
        "zip_commit": zip_commit,
        "zip_verified": verification["passed"],
        "zip_problems": verification["problems"],
        "image_digest": image_digest,
        "revision": revision,
        "revision_label": label_check,
        "comparisons": summary,
        "served_image_links": served_links,
        "served_image_links_passed": all(s["passed"] for s in served_links),
        "passed": verification["passed"]
        and bool(label_check["names_accepted_commit"])
        and all(c["passed"] for c in comparisons),
    }


def _link(value: str) -> tuple[str, str, str]:
    """`name=commit:set` for `release --link`."""
    name, _, rest = value.partition("=")
    commit, _, file_set = rest.rpartition(":")
    if not name or not commit or file_set not in FILE_SETS:
        raise argparse.ArgumentTypeError("use NAME=COMMIT:production or NAME=COMMIT:application")
    return name, commit, file_set


def _served_link(value: str) -> tuple[str, Path]:
    """`name=evidence path` for `release --served-link`."""
    name, _, path = value.partition("=")
    if not name or not path:
        raise argparse.ArgumentTypeError("use NAME=EVIDENCE_PATH")
    return name, Path(path)


def _instant(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def run_windows(evidence: dict[str, Any]) -> list[dict[str, Any]]:
    """The live run windows an evidence file records: `run.started.at_utc` to
    `run.ended.at_utc` (a live run), or each of `sources[]` `started_at` to
    `finished_at` (a summary of live runs)."""
    run = evidence.get("run")
    if isinstance(run, dict) and isinstance(run.get("started"), dict):
        ended = run.get("ended") or {}
        return [
            {"start": run["started"]["at_utc"], "end": ended.get("at_utc"), "url": run.get("url")}
        ]
    sources = evidence.get("sources")
    if isinstance(sources, list) and sources:
        return [
            {
                "source": s.get("path"),
                "start": s.get("started_at"),
                "end": s.get("finished_at"),
                "url": s.get("url"),
            }
            for s in sources
        ]
    raise PackagingError("No live run window in the evidence (run.started, or sources[]).")


@dataclass(frozen=True)
class _Deploy:
    path: str
    started: datetime
    finished: datetime
    revision: str | None
    image_digest: str
    url: str | None


def _deploy(record_path: Path, root: Path) -> _Deploy:
    """One deploy record (`a2-m8-deploy-record`): its window, revision, image, and URL."""
    record_file = record_path if record_path.is_absolute() else root / record_path
    record = json.loads(record_file.read_text(encoding="utf-8"))
    deploy = record.get("deploy") or {}
    return _Deploy(
        path=record_path.as_posix(),
        started=_instant(record["started_at"]),
        finished=_instant(record["finished_at"]),
        revision=deploy.get("revision"),
        image_digest=str(deploy.get("image", "")).rpartition("@")[2],
        url=deploy.get("url"),
    )


def served_image_link(
    name: str,
    evidence_path: Path,
    deploy_records: Sequence[Path],
    image_digest: str,
    root: Path = ASSIGNMENT_ROOT,
) -> dict[str, Any]:
    """Live-run evidence linked through the image that served it (ADR 0074).

    A window is served by the revision of the latest deploy record that finished before
    the window started, and also by any deploy that ran during the window. The link
    passes when every window has a serving revision, every serving image digest is the
    accepted commit's image digest, and every window's URL is the deployed URL. This is
    a second link, recorded beside the commit comparison, never in place of it.
    """
    path = evidence_path if evidence_path.is_absolute() else root / evidence_path
    data = path.read_bytes()
    records = sorted((_deploy(p, root) for p in deploy_records), key=lambda r: r.finished)
    windows = run_windows(json.loads(data))
    for window in windows:
        start = _instant(window["start"])
        end = _instant(window["end"]) if window.get("end") else start
        before = [r for r in records if r.finished <= start]
        serving = before[-1:] + [r for r in records if r.started < end and r.finished > start]
        window["revisions"] = [r.revision for r in serving]
        window["image_digests"] = sorted({r.image_digest for r in serving})
        window["deploy_records"] = [r.path for r in serving]
        window["url_matches"] = bool(serving) and all(r.url == window["url"] for r in serving)
        window["passed"] = (
            bool(serving) and window["image_digests"] == [image_digest] and window["url_matches"]
        )
    return {
        "name": name,
        "kind": "served image (ADR 0074)",
        "evidence": evidence_path.as_posix(),
        "evidence_sha256": sha256_bytes(data),
        "accepted_image_digest": image_digest,
        "windows": windows,
        "passed": all(w["passed"] for w in windows),
    }


# ---------------------------------------------------------------- reproduction


def _clean_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in CREDENTIAL_ENV}
    for name in ("VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT", "PYTHONPATH", "PYTHONHOME"):
        env.pop(name, None)
    env.update(extra or {})
    return env


def _step(name: str, command: Sequence[str], cwd: Path, *, timeout: float = 3600) -> dict[str, Any]:
    started = time.monotonic()
    try:
        result = subprocess.run(
            list(command), cwd=cwd, env=_clean_env(), capture_output=True, timeout=timeout
        )
    except subprocess.TimeoutExpired:
        return {"step": name, "ran": True, "passed": False, "detail": "timed out"}
    output = (result.stdout + result.stderr).decode("utf-8", "replace")
    step: dict[str, Any] = {
        "step": name,
        "ran": True,
        "exit_code": result.returncode,
        "passed": result.returncode == 0,
        "seconds": round(time.monotonic() - started, 1),
    }
    summaries = [m.group(1) for line in output.splitlines() if (m := SUMMARY_LINE.match(line))]
    ran = [m.group(1) for line in output.splitlines() if (m := UNITTEST_LINE.match(line))]
    if summaries:
        step["pytest_summary"] = summaries[-1]
    if ran:
        step["unittest_tests_run"] = int(ran[-1])
    step["_output"] = output
    return step


def _skip(name: str, reason: str) -> dict[str, Any]:
    return {"step": name, "ran": False, "passed": None, "reason": reason}


def _json_tail(output: str) -> dict[str, Any]:
    start = output.find("{")
    try:
        value = json.loads(output[start:]) if start >= 0 else {}
    except json.JSONDecodeError:
        return {}
    return value if isinstance(value, dict) else {}


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _get(url: str) -> tuple[int, bytes]:
    try:
        with urllib.request.urlopen(url, timeout=5) as response:  # noqa: S310 - loopback only
            return int(response.status), response.read()
    except OSError:
        return 0, b""


def _interpreter(python: Sequence[str], cwd: Path) -> str | None:
    """The Python version an installer's environment runs (not the driver's; E39)."""
    command = [*python, "-c", "import sys; print(sys.version.split()[0])"]
    result = subprocess.run(command, cwd=cwd, env=_clean_env(), capture_output=True, text=True)
    if result.returncode != 0 or not result.stdout.strip():
        return None
    return result.stdout.strip()


def run_app_check(name: str, python: Sequence[str], cwd: Path) -> dict[str, Any]:
    """Start `uvicorn main:app` on loopback with no credentials; check `/health` and `/`."""
    port = _free_port()
    command = [*python, "-m", "uvicorn", "main:app", "--host", "127.0.0.1", "--port", str(port)]
    process = subprocess.Popen(
        command, cwd=cwd, env=_clean_env(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )
    base = f"http://127.0.0.1:{port}"
    started = time.monotonic()
    status, body = 0, b""
    try:
        while time.monotonic() - started < 90:
            status, body = _get(f"{base}/health")
            if status == 200 or process.poll() is not None:
                break
            time.sleep(0.5)
        page_status, page = _get(f"{base}/")
    finally:
        process.terminate()
        try:
            process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            process.kill()
    health: dict[str, Any] = {}
    if status == 200:
        payload = json.loads(body)
        health = {
            "status": payload.get("status"),
            "components": {
                key: value.get("status")
                for key, value in (payload.get("components") or {}).items()
                if isinstance(value, dict)
            },
        }
    passed = status == 200 and page_status == 200 and b"<html" in page.lower()
    return {
        "step": name,
        "ran": True,
        "passed": passed,
        "health_http_status": status,
        "page_http_status": page_status,
        "health": health,
        "seconds_to_health": round(time.monotonic() - started, 1),
        "credentials": "none (credential variables removed; no .env in the extracted tree)",
    }


def reproduce(
    zip_path: Path,
    *,
    installers: Sequence[str] = ("uv",),
    offline: bool = False,
    corpus_archive: Path | None = None,
    index_from: Path | None = None,
    keep: bool = False,
) -> dict[str, Any]:
    """T-PKG-03: extract into an empty directory, install, rebuild, test, and run."""
    verification = verify_package(zip_path)
    workdir = Path(tempfile.mkdtemp(prefix="a2-reproduce-"))
    steps: list[dict[str, Any]] = []
    try:
        with zipfile.ZipFile(zip_path) as zf:
            zf.extractall(workdir)
            (root_name,) = {PurePosixPath(n).parts[0] for n in zf.namelist()}
        root = workdir / root_name
        inside_git = subprocess.run(
            ["git", "rev-parse", "--is-inside-work-tree"], cwd=root, capture_output=True
        )
        steps.append(
            {
                "step": "extract",
                "ran": True,
                "passed": verification["passed"] and inside_git.returncode != 0,
                "outside_any_git_repository": inside_git.returncode != 0,
                "env_file_present": (root / ".env").exists(),
                "generated_index_present": (root / "chroma_index").exists(),
            }
        )
        steps.append(
            _step(
                "foundation tests (stdlib unittest)",
                [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-p", "test_*.py"],
                root,
            )
        )
        uv = shutil.which("uv")
        uv_ready = False
        if "uv" in installers:
            if uv is None:
                steps.append(_skip("install with uv", "uv is not installed"))
            else:
                command = [uv, "sync", "--locked", "--dev"] + (["--offline"] if offline else [])
                step = _step("install with uv (uv sync --locked --dev)", command, root)
                step["network"] = "none (--offline)" if offline else "allowed"
                steps.append(step)
                uv_ready = bool(step["passed"])
                if uv_ready:
                    step["python"] = _interpreter([uv, "run", "--frozen", "python"], root)
        if corpus_archive is not None:
            cache = root / "data" / "generated" / "cache"
            cache.mkdir(parents=True, exist_ok=True)
            shutil.copy2(corpus_archive, cache / corpus_archive.name)
        can_fetch = corpus_archive is not None or not offline
        if not uv_ready:
            steps.append(_skip("index rebuild", "the uv environment is not installed"))
        elif not can_fetch:
            steps.append(_skip("corpus verify and estimate", "offline without --corpus-archive"))
        else:
            assert uv is not None
            run = [uv, "run", "--frozen", "python", "-m"]
            step = _step(
                "corpus verify and chunk plan (ingest estimate, free)",
                [*run, "src.rag.ingest", "estimate"],
                root,
            )
            facts = _json_tail(step["_output"])
            step["facts"] = {
                key: facts.get(key)
                for key in (
                    "files_verified",
                    "documents_admitted",
                    "chunk_count",
                    "chunk_plan_matches_tracked_manifest",
                    "chunk_ids_sha256",
                    "estimated_cost_usd",
                )
            }
            steps.append(step)
            steps.append(_skip("embeddings (ingest build)", "paid OpenAI call; not run here"))
            if index_from is not None:
                # The paid `ingest build` writes the vector index and its manifest; copy
                # both from an earlier build. build-db then rebuilds the database for free.
                shutil.copytree(index_from / "chroma_index", root / "chroma_index")
                built = root / "data" / "generated" / "index_manifest.json"
                built.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(index_from / "data" / "generated" / "index_manifest.json", built)
                for name, module in (
                    ("metadata database rebuild (ingest build-db, free)", "src.rag.ingest"),
                    ("index check (verify_index, free)", "src.rag.verify_index"),
                ):
                    args = [*run, module] + (["build-db"] if module == "src.rag.ingest" else [])
                    step = _step(name, args, root)
                    step["index"] = (
                        "index and its manifest copied from an earlier build (the paid step)"
                    )
                    steps.append(step)
            else:
                steps.append(_skip("metadata database rebuild", "needs a vector index"))
        if uv_ready:
            assert uv is not None
            steps.append(
                _step("application tests (pytest)", [uv, "run", "--frozen", "pytest", "-q"], root)
            )
            steps.append(
                run_app_check(
                    "run with uv (uvicorn main:app)", [uv, "run", "--frozen", "python"], root
                )
            )
        if "pip" in installers:
            venv = root / ".venv-pip"
            python = shutil.which("python3.13") or sys.executable
            create = _step("create venv for pip", [python, "-m", "venv", str(venv)], root)
            steps.append(create)
            pip_python = venv / "bin" / "python"
            if create["passed"]:
                install = _step(
                    "install with pip (pip install --require-hashes -r requirements.txt)",
                    [
                        str(pip_python),
                        "-m",
                        "pip",
                        "install",
                        "--require-hashes",
                        "-r",
                        "requirements.txt",
                    ],
                    root,
                )
                # pip has no offline source here: --offline applies to uv only (E39).
                install["network"] = "PyPI (pip downloads; --offline does not apply)"
                install["python"] = _interpreter([str(pip_python)], root)
                steps.append(install)
                if install["passed"]:
                    steps.append(
                        run_app_check("run with pip (uvicorn main:app)", [str(pip_python)], root)
                    )
    finally:
        for step in steps:
            step.pop("_output", None)
        if not keep:
            shutil.rmtree(workdir, ignore_errors=True)
    ran = [s for s in steps if s.get("ran")]
    return {
        "check": "T-PKG-03 clean reproduction from the source ZIP",
        "zip_sha256": verification["zip_sha256"],
        "source": verification["source"],
        "verification_problems": verification["problems"],
        "workdir": "a fresh temporary directory outside any repository (removed afterwards)"
        if not keep
        else "a fresh temporary directory outside any repository (kept)",
        "installers": list(installers),
        "uv_offline": offline,
        "corpus_archive_supplied": corpus_archive is not None,
        "index_supplied": index_from is not None,
        "tools": {
            "driver_python": sys.version.split()[0],
            "uv": subprocess.run([uv, "--version"], capture_output=True, text=True).stdout.strip()
            if uv
            else None,
        },
        "steps": steps,
        "passed": bool(ran) and all(s["passed"] for s in ran),
    }


def _write_report(path: Path, report: dict[str, Any]) -> None:
    if path.exists():
        raise PackagingError("Refusing to overwrite an existing report; choose a fresh path.")
    path.write_text(json.dumps(report, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    sub = parser.add_subparsers(dest="command", required=True)
    build = sub.add_parser("build", help="Build the source ZIP and its manifest.")
    source = build.add_mutually_exclusive_group(required=True)
    source.add_argument("--commit", help="Package the assignment as it is in this commit.")
    source.add_argument("--source-dir", type=Path, help="Package a directory without Git.")
    build.add_argument("--output", type=Path, default=ASSIGNMENT_ROOT / ".artifacts" / "release")
    build.add_argument("--omit", action="append", default=[], help="Leave out a path prefix.")
    build.add_argument("--final", action="store_true", help="Require every required file.")
    verify = sub.add_parser("verify", help="Check a ZIP against its manifest (T-PKG-02).")
    verify.add_argument("--zip", type=Path, required=True)
    verify.add_argument("--manifest", type=Path)
    verify.add_argument(
        "--gitleaks",
        choices=("none", "assignment", "default", "both"),
        default="none",
        help="Also scan the extracted ZIP with Gitleaks.",
    )
    verify.add_argument("--report", type=Path)
    repro = sub.add_parser("reproduce", help="Clean reproduction from the ZIP (T-PKG-03).")
    repro.add_argument("--zip", type=Path, required=True)
    repro.add_argument("--report", type=Path, required=True)
    repro.add_argument("--installer", choices=("uv", "pip", "both"), default="uv")
    repro.add_argument(
        "--offline",
        action="store_true",
        help="uv sync --offline (no download for uv); the pip installer still uses PyPI.",
    )
    repro.add_argument("--corpus-archive", type=Path, help="The pinned GitHub archive to reuse.")
    repro.add_argument(
        "--index-from",
        type=Path,
        help="An assignment directory whose chroma_index/ and data/generated/"
        "index_manifest.json (the paid build's outputs) are copied in.",
    )
    repro.add_argument("--keep", action="store_true", help="Keep the temporary directory.")
    compare = sub.add_parser("compare", help="Production-file equality (T-PKG-04).")
    compare.add_argument("--accepted", required=True, help="git:<rev>, a ZIP, or a manifest.")
    compare.add_argument("--release", required=True, help="git:<rev>, a ZIP, or a manifest.")
    compare.add_argument(
        "--set",
        dest="file_set",
        choices=tuple(FILE_SETS),
        default="production",
        help="production (the ZIP, deployed-build evidence) or application (evaluation "
        "evidence run before deployment; ADR 0073).",
    )
    compare.add_argument("--report", type=Path)
    rel = sub.add_parser("release", help="Release manifest: T-PKG-04 linkage.")
    rel.add_argument("--zip", type=Path, required=True)
    rel.add_argument("--manifest", type=Path, required=True)
    rel.add_argument("--accepted", required=True, help="The accepted commit C.")
    rel.add_argument(
        "--image-digest", required=True, help="The accepted commit's image digest (sha256:...)."
    )
    rel.add_argument("--revision", required=True)
    rel.add_argument("--label", help="The revision's source_commit label, as read.")
    rel.add_argument("--link", type=_link, action="append", default=[])
    rel.add_argument(
        "--served-link",
        type=_served_link,
        action="append",
        default=[],
        help="NAME=EVIDENCE_PATH: live-run evidence linked through its serving image (ADR 0074).",
    )
    rel.add_argument("--deploy-record", type=Path, action="append", default=[])
    rel.add_argument("--report", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "build":
            report = build_package(
                args.output,
                commit=args.commit,
                source_dir=args.source_dir,
                omit=args.omit,
                final=args.final,
            )
            report = {k: v for k, v in report.items() if k != "files"}
        elif args.command == "release":
            report = release_manifest(
                args.zip,
                args.manifest,
                accepted=args.accepted,
                image_digest=args.image_digest,
                revision=args.revision,
                label=args.label,
                links=args.link,
                served=args.served_link,
                deploy_records=args.deploy_record,
            )
            _write_report(args.report, report)
        elif args.command == "compare":
            report = compare_sources(args.accepted, args.release, file_set=args.file_set)
            if args.report:
                _write_report(args.report, report)
        elif args.command == "verify":
            report = verify_package(args.zip, args.manifest)
            if args.gitleaks != "none":
                fresh = scan_zip(args.zip)
                report["gitleaks"] = fresh
                problems: list[str] = report["problems"]
                if not fresh["ran"]:
                    problems.append("gitleaks is not installed")
                elif args.gitleaks in ("assignment", "both") and (
                    fresh["assignment"].get("findings") != 0
                ):
                    problems.append("the scan with the shipped .gitleaks.toml has findings")
                if args.gitleaks == "both" and args.manifest is not None:
                    release = json.loads(args.manifest.read_text(encoding="utf-8"))
                    check = scan_check(args.zip, release.get("secret_scan"), fresh)
                    report["secret_scan_check"] = check
                    problems.extend(check["problems"])
                report["passed"] = not problems
            if args.report:
                _write_report(args.report, report)
        else:
            installers = ("uv", "pip") if args.installer == "both" else (args.installer,)
            report = reproduce(
                args.zip,
                installers=installers,
                offline=args.offline,
                corpus_archive=args.corpus_archive,
                index_from=args.index_from,
                keep=args.keep,
            )
            _write_report(args.report, report)
    except PackagingError as error:
        print(f"package_source: {error}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, ensure_ascii=True))
    return 0 if report.get("passed", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
