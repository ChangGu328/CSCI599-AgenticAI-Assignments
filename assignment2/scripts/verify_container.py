"""M7 container checks: T-CON-01, T-CON-02, and T-SEC-02 (image part).

Run from the assignment directory. Only the Python standard library is needed;
every command except `contract` also needs Docker, and some use `uv`, `gcloud`
(local only, `meta list-files-for-upload`), and `gitleaks`:

    python3 scripts/verify_container.py contract [--report PATH]
    python3 scripts/verify_container.py context  [--report PATH]
    python3 scripts/verify_container.py image    --image TAG [--report PATH]
    python3 scripts/verify_container.py run      --image TAG --scenario NAME [--report PATH]
    python3 scripts/verify_container.py suite    --image TAG [--report PATH]

- `contract` (T-CON-01, no Docker): the Dockerfile shape (multi-stage
  `python:3.13-slim`, non-root `USER`, uvicorn on `0.0.0.0:$PORT`, hashed
  `requirements.txt` install, the baked index owned by the runtime user), the two
  ignore files, and `requirements.txt` against `uv.lock`.
- `context`: what Docker's build context and the Cloud Build upload really hold,
  over a synthetic copy of this directory's file names plus planted probe files
  (`.env`, tests, caches). No file content is read.
- `image` (T-CON-02, T-SEC-02 image part): the image configuration and history;
  the exported filesystem (required and forbidden paths, ownership, the code and
  index byte-identical to this directory); Gitleaks over `/app` (no finding
  allowed) and over every image layer, each finding attributed to the base image
  or checked byte-for-byte against its wheel's RECORD.
- `run` (T-CON-02): one scenario from `SCENARIOS` (no keys, read-only root
  filesystem, Tavily unreachable, no network, an open stream at SIGTERM, named
  credentials). It measures the cold start to `/health` and memory, checks the
  page, a chunk, and one chat stream, scans the logs, and stops the container.
- `suite` (T-CON-02): `verify_index` inside the image, and the application test
  suite run inside a throwaway image built FROM the image under test.

Credentials: no command reads `.env`. Only the `keys` scenario passes an env file,
and only to `docker run --env-file`. Fake keys are random sentinels that are
proven never to appear in logs, `/health`, or SSE frames. Raw logs, frames, and
scanner matches are never written to a report; reports keep statuses, counts,
rule IDs, and paths. Paid calls: none, unless `run --scenario keys --paid-turns N`
is given after the owner approved the plan.
"""

from __future__ import annotations

import argparse
import base64
import bz2
import fnmatch
import gzip
import hashlib
import http.client
import io
import json
import lzma
import os
import re
import secrets
import shlex
import shutil
import sqlite3
import string
import subprocess
import tarfile
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
CLOUD_RUN_SIGTERM_GRACE_SECONDS = 10
# The Dockerfile's --timeout-graceful-shutdown (ADR 0055 decision 9; the contract
# check reads the Dockerfile itself).
GRACEFUL_SHUTDOWN_SECONDS = 4.0
CONTAINER_PORT = 8080
RUNTIME_UID = 10001
APP_DIR = "app"
VENV_SITE = "opt/venv/lib/python3.13/site-packages"

BASE_IMAGE = re.compile(
    r"^(?P<image>python:3\.13(?:\.\d+)?-slim)(?:@(?P<digest>sha256:[0-9a-f]{64}))?"
    r"(?:\s+AS\s+(?P<name>[A-Za-z0-9_.-]+))?$",
    re.IGNORECASE,
)
SECRET_NAME = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL)", re.IGNORECASE)
CANCEL_WAIT = re.compile(r"^CANCEL_WAIT_SECONDS: Final = ([0-9.]+)$", re.MULTILINE)
GRACEFUL = re.compile(r"--timeout-graceful-shutdown[ =]+(\d+(?:\.\d+)?)")
PORT_ARG = re.compile(r"--port[ =]+\"?\$\{PORT(?::-\d+)?\}\"?")
# Any pip install, however spelled (K22): pip, pip3, pip3.13, python -m pip, uv pip.
PIP_INSTALL = re.compile(
    r"(?:^|[\s/])(?:pip3?(?:\.\d+)?|python3?(?:\.\d+)?\s+-m\s+pip|uv\s+pip)\s+install\b"
)
# PID 1 is tini, which passes signals on (K1/K9); -e 143 maps uvicorn's re-raised
# SIGTERM after a graceful shutdown to exit code 0.
TINI_ENTRYPOINT = ["/usr/bin/tini", "-e", "143", "--"]
SINGLE_FLAGS = ("--port", "--host", "--timeout-graceful-shutdown")

# The build context and the Cloud Build upload are allowlists (ADR 0051).
DOCKER_ALLOW = (
    "main.py",
    "requirements.txt",
    "src",
    "static",
    "chroma_index",
    "data/corpus/manifest-v2.json",
    "data/generated/index_manifest.json",
    "data/generated/peps.sqlite",
)
# Never-lists: every rule after the allowlist, mirroring the .gitignore credential,
# local-environment, raw-output, and cache patterns at any depth; env, PEM, and key
# names case-insensitively (ADR 0055, K4/K15). The contract requires each one.
DOCKER_NEVER = (
    "**/__pycache__",
    "**/*.py[cod]",
    "**/.DS_Store",
    "**/._*",
    "**/.[eE][nN][vV]",
    "**/.[eE][nN][vV].*",
    "**/.[eE][nN][vV][rR][cC]",
    "**/.[eE][nN][vV][rR][cC].*",
    "**/.netrc",
    "**/.pypirc",
    "**/.git-credentials",
    "**/secrets",
    "**/.secrets",
    "**/credentials",
    "**/.credentials",
    "**/.ssh",
    "**/.aws",
    "**/.azure",
    "**/.gcloud",
    "**/.kube",
    "**/.config",
    "**/.git",
    "**/.venv",
    "**/.codex",
    "**/.claude",
    "**/node_modules",
    "**/*.[pP][eE][mM]",
    "**/*.[kK][eE][yY]",
    "**/*.[pP]12",
    "**/*.[pP][fF][xX]",
    "**/id_rsa",
    "**/id_dsa",
    "**/id_ecdsa",
    "**/id_ed25519",
    "**/*service-account*.json",
    "**/*service_account*.json",
    "**/credentials*.json",
    "**/application_default_credentials.json",
    "**/client_secret*.json",
    "**/*.log",
    "**/*.log.*",
    "**/*-journal",
    "**/*-wal",
    "**/*-shm",
)
# Anchored with "/": an unanchored rule such as "data/*" also matches src/data/.
GCLOUD_ALLOW = (
    "/Dockerfile",
    "/.dockerignore",
    "/main.py",
    "/requirements.txt",
    "/src/**",
    "/static/**",
    "/chroma_index/**",
    "/data/corpus/manifest-v2.json",
    "/data/generated/index_manifest.json",
    "/data/generated/peps.sqlite",
)
# The directories the .gcloudignore re-includes (or re-includes and empties again),
# so its allow rules can be checked exactly, like .dockerignore's (K24).
GCLOUD_ALLOW_DIRS = (
    "/src/",
    "/static/",
    "/chroma_index/",
    "/data/",
    "/data/corpus/",
    "/data/generated/",
)
GCLOUD_NEVER = (
    "**/__pycache__/",
    "**/*.py[cod]",
    "**/.DS_Store",
    "**/._*",
    "**/.[eE][nN][vV]",
    "**/.[eE][nN][vV].*",
    "**/.[eE][nN][vV][rR][cC]",
    "**/.[eE][nN][vV][rR][cC].*",
    "**/.netrc",
    "**/.pypirc",
    "**/.git-credentials",
    "**/secrets/",
    "**/.secrets/",
    "**/credentials/",
    "**/.credentials/",
    "**/.ssh/",
    "**/.aws/",
    "**/.azure/",
    "**/.gcloud/",
    "**/.kube/",
    "**/.config/",
    "**/.git/",
    "**/.venv/",
    "**/.codex/",
    "**/.claude/",
    "**/node_modules/",
    "**/*.[pP][eE][mM]",
    "**/*.[kK][eE][yY]",
    "**/*.[pP]12",
    "**/*.[pP][fF][xX]",
    "**/id_rsa",
    "**/id_dsa",
    "**/id_ecdsa",
    "**/id_ed25519",
    "**/*service-account*.json",
    "**/*service_account*.json",
    "**/credentials*.json",
    "**/application_default_credentials.json",
    "**/client_secret*.json",
    "**/*.log",
    "**/*.log.*",
    "**/*-journal",
    "**/*-wal",
    "**/*-shm",
)
# Directories whose files all belong in the image (minus caches).
CONTENT_DIRS = ("src", "static", "chroma_index")
CONTENT_FILES = (
    "main.py",
    "requirements.txt",
    "data/corpus/manifest-v2.json",
    "data/generated/index_manifest.json",
    "data/generated/peps.sqlite",
)
SKIP_NAMES = {"__pycache__", ".DS_Store", ".pytest_cache", ".mypy_cache", ".ruff_cache"}
# Synthetic files planted in the context copy; none may reach the image or upload.
PROBES = (
    ".env",
    ".env.local",
    "src/.env",
    "chroma_index/.env.production",
    "src/__pycache__/probe.cpython-313.pyc",
    "src/probe.pyc",
    "static/node_modules/probe/index.js",
    "tests/probe_test.py",
    "planning/probe.md",
    ".venv/pyvenv.cfg",
    "data/generated/cache/probe.tar.gz",
    "data/corpus/manifest.json",
    "chroma_index/chroma.sqlite3-journal",
    # Inside allowed directories, where only the never-lists can stop them (K5).
    "src/.ENV",
    "src/.Env.local",
    "src/.envrc",
    "static/.envrc.local",
    "src/.netrc",
    "src/.pypirc",
    "src/.git-credentials",
    "src/secrets/token.txt",
    "static/.secrets/token.txt",
    "src/credentials/token.txt",
    "src/.ssh/id_rsa",
    "src/.aws/credentials",
    "src/.config/gcloud/application_default_credentials.json",
    "src/.git/config",
    "src/.venv/pyvenv.cfg",
    "src/.codex/auth.json",
    "src/.claude/settings.local.json",
    "src/probe-key.pem",
    "src/priv.PEM",
    "static/probe.key",
    "src/tls.KEY",
    "chroma_index/probe.p12",
    "static/cert.pfx",
    "src/id_rsa",
    "src/id_dsa",
    "src/id_ecdsa",
    "src/id_ed25519",
    "src/state/project-service-account.json",
    "src/state/project_service_account.json",
    "chroma_index/credentials.json",
    "src/application_default_credentials.json",
    "static/client_secret_1.json",
    "src/rag/debug.log",
    "src/rag/debug.log.1",
    "src/._probe.py",
    "static/.DS_Store",
    "chroma_index/chroma.sqlite3-wal",
    "chroma_index/chroma.sqlite3-shm",
)
REQUIRED_IN_IMAGE = (
    "app/main.py",
    "app/src/api/app.py",
    "app/static/index.html",
    "app/static/app.js",
    "app/static/styles.css",
    "app/chroma_index/chroma.sqlite3",
    "app/data/generated/peps.sqlite",
    "app/data/generated/index_manifest.json",
    "app/data/corpus/manifest-v2.json",
    "opt/venv/bin/uvicorn",
    "opt/venv/bin/python",
)
FORBIDDEN_APP_PARTS = (
    "tests",
    "planning",
    "scripts",
    "evaluation",
    "security",
    "docs",
    ".venv",
    ".git",
    "node_modules",
    "uv.lock",
    "pyproject.toml",
    "AGENTS.md",
    ".gitleaks.toml",
    "data/generated/cache",
)
# Env files (.env, .env.*, .envrc, .envrc.*), any letter case.
ENV_FILE_NAME = re.compile(r"^\.env(rc)?(\..+)?$", re.IGNORECASE)
# Credential file names and directories of .gitignore, checked under /app (K4/K15).
CREDENTIAL_NAMES = {
    ".netrc",
    ".pypirc",
    ".git-credentials",
    "id_rsa",
    "id_dsa",
    "id_ecdsa",
    "id_ed25519",
    "application_default_credentials.json",
}
CREDENTIAL_SUFFIXES = (".pem", ".key", ".p12", ".pfx")
CREDENTIAL_GLOBS = (
    "*service-account*.json",
    "*service_account*.json",
    "credentials*.json",
    "client_secret*.json",
    "*.log",
    "*.log.*",
)
CREDENTIAL_DIRS = {
    "secrets",
    ".secrets",
    "credentials",
    ".credentials",
    ".ssh",
    ".aws",
    ".azure",
    ".gcloud",
    ".kube",
    ".config",
    ".git",
    ".venv",
    ".codex",
    ".claude",
}
INDEX_DB = "chroma_index/chroma.sqlite3"
CHUNK_ID = "pep-0008#s01-c01"
CHAT_QUERY = "What does PEP 8 recommend for indentation?"
MEMORY_LIMIT = "1g"
CPU_LIMIT = "1"


# --------------------------------------------------------------------------- utils


def now() -> str:
    return datetime.now(UTC).isoformat()


# The base of every M7 run before the M6 merge (ADR 0050).
PROVISIONAL_BASE = "d528e580a025375361fb88a87ec05608037ddb22"


def dirty_paths(porcelain: str, prefix: str = "") -> list[str]:
    """Changed paths from `git status --porcelain` (made relative to this directory
    by its prefix in the repository), without the ledger's own new files: the
    events and evidence the recorder writes around each check (K34)."""
    paths = [line[3:].strip().removeprefix(prefix) for line in porcelain.splitlines()]
    return [
        path
        for path in paths
        if path and not path.startswith(("planning/events/", "planning/evidence/"))
    ]


def git_facts() -> dict[str, Any]:
    """The checked revision and whether anything but ledger records was changed; a
    standalone copy without Git reports none."""

    def git(*arguments: str) -> str:
        return subprocess.run(
            ["git", *arguments], cwd=ROOT, capture_output=True, text=True, check=True
        ).stdout

    try:
        head = git("rev-parse", "HEAD").strip()
        prefix = git("rev-parse", "--show-prefix").strip()
        porcelain = git("status", "--porcelain", "--untracked-files=all", "--", ".")
    except (OSError, subprocess.CalledProcessError):
        return {"git_commit": None, "dirty": None}
    changed = dirty_paths(porcelain, prefix)
    return {"git_commit": head, "dirty": bool(changed), "dirty_paths": changed[:20]}


def run(
    command: Sequence[str], *, timeout: float = 600, input_text: str | None = None
) -> subprocess.CompletedProcess[str]:
    """Run a command and capture its output; never raises for a non-zero exit. Output
    that is not UTF-8 (for example `pmset -g log`) is decoded with replacements."""
    try:
        return subprocess.run(
            list(command),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            input=input_text,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(list(command), 124, "", "timed out")
    except OSError as error:
        return subprocess.CompletedProcess(list(command), 127, "", type(error).__name__)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def write_report(report: dict[str, Any], target: str | None) -> None:
    text = json.dumps(report, indent=2, sort_keys=True) + "\n"
    if target:
        path = Path(target)
        if path.exists():
            raise SystemExit("Refusing to overwrite existing evidence; choose a fresh path.")
        path.write_text(text, encoding="utf-8")
    print(text, end="")


def base_report(
    check: str, *, label: str, base: str, started: dict[str, Any], **extra: Any
) -> dict[str, Any]:
    """Every report names its label (for example "provisional") and base revision.
    The commit and dirty flag are taken when the check starts (the state its code
    ran from); the dirty flag at the end is recorded too."""
    ended = git_facts()
    return {
        "captured_at_utc": now(),
        "check": check,
        "label": label,
        "base_revision": base,
        **started,
        "dirty_at_end": ended.get("dirty"),
        **extra,
    }


# ---------------------------------------------------------------- T-CON-01 contract


@dataclass(frozen=True)
class Instruction:
    line: int
    keyword: str
    value: str
    stage: int


def parse_dockerfile(text: str) -> list[Instruction]:
    """Logical Dockerfile instructions with their stage index (0-based)."""
    instructions: list[Instruction] = []
    stage = -1
    buffer: list[str] = []
    start = 0
    for number, raw in enumerate(text.splitlines(), start=1):
        stripped = raw.strip()
        if not buffer and (not stripped or stripped.startswith("#")):
            continue
        if buffer and stripped.startswith("#"):
            continue  # Docker drops comment lines inside a continuation.
        if not buffer:
            start = number
        if stripped.endswith("\\"):
            buffer.append(stripped[:-1].strip())
            continue
        buffer.append(stripped)
        logical = " ".join(part for part in buffer if part)
        buffer = []
        keyword, _, value = logical.partition(" ")
        keyword = keyword.upper()
        if keyword == "FROM":
            stage += 1
        instructions.append(Instruction(start, keyword, value.strip(), stage))
    return instructions


def _command_text(value: str) -> str:
    """The shell text a CMD runs: exec-form arrays are joined."""
    try:
        parts = json.loads(value)
    except json.JSONDecodeError:
        return value
    if isinstance(parts, list) and all(isinstance(part, str) for part in parts):
        if parts[:2] == ["sh", "-c"] and len(parts) == 3:
            return str(parts[2])
        return " ".join(parts)
    return value


def _exec_form(value: str) -> list[str] | None:
    try:
        parts = json.loads(value)
    except json.JSONDecodeError:
        return None
    if isinstance(parts, list) and all(isinstance(part, str) for part in parts):
        return parts
    return None


def _flag(value: str, name: str) -> str | None:
    match = re.search(rf"--{name}=(\S+)", value)
    return match.group(1) if match else None


def shell_segments(body: str) -> list[str]:
    """A RUN body split into the commands joined by &&, ||, ;, |, or newlines."""
    return [part.strip() for part in re.split(r"&&|\|\||;|\||\n", body) if part.strip()]


def cancel_wait_seconds(chat_source: str) -> float | None:
    match = CANCEL_WAIT.search(chat_source)
    return float(match.group(1)) if match else None


def dockerfile_issues(text: str, cancel_wait: float | None) -> tuple[dict[str, Any], list[str]]:
    """Check the Dockerfile against the handout shape and ADR 0051."""
    issues: list[str] = []
    steps = parse_dockerfile(text)
    froms = [step for step in steps if step.keyword == "FROM"]
    facts: dict[str, Any] = {"stages": len(froms)}
    if len(froms) < 2:
        issues.append("multi-stage: fewer than two FROM stages")
    names: list[str | None] = []
    refs: set[str] = set()
    for step in froms:
        match = BASE_IMAGE.match(step.value)
        if not match:
            issues.append(f"base: line {step.line} is not python:3.13-slim ({step.value})")
            names.append(None)
            continue
        names.append(match.group("name"))
        refs.add(f"{match.group('image')}@{match.group('digest')}")
        if not match.group("digest"):
            issues.append(f"base: line {step.line} is not pinned by digest")
    facts["base_images"] = sorted(refs)
    if len(refs) > 1:
        issues.append("base: the stages use different base images")
    if not froms:
        return facts, issues
    final = froms[-1].stage
    runtime = [step for step in steps if step.stage == final]
    build = [step for step in steps if step.stage != final]

    # Dependencies: only from the hashed requirements.txt, in a build stage.
    copies_requirements = any(
        step.keyword == "COPY" and "requirements.txt" in step.value.split() for step in build
    )
    # Every pip install segment of every RUN (split at &&, ||, ;, and |) is checked
    # on its own, so a second install chained after the hashed one is caught (K22).
    installs = [
        (step, segment)
        for step in build
        if step.keyword == "RUN"
        for segment in shell_segments(step.value)
        if PIP_INSTALL.search(segment)
    ]
    facts["pip_install_lines"] = sorted({step.line for step, _ in installs})
    if not copies_requirements:
        issues.append("deps: the build stage does not copy requirements.txt")
    if not installs:
        issues.append("deps: no pip install in a build stage")
    for step, segment in installs:
        if "--require-hashes" not in segment:
            issues.append(f"deps: line {step.line} installs without --require-hashes")
        if "--only-binary=:all:" not in segment:
            issues.append(f"deps: line {step.line} may build from source (no --only-binary=:all:)")
        if not re.search(r"-r\s+\S*requirements\.txt", segment):
            issues.append(f"deps: line {step.line} does not install -r requirements.txt")
    if any(
        PIP_INSTALL.search(segment)
        for step in runtime
        if step.keyword == "RUN"
        for segment in shell_segments(step.value)
    ):
        issues.append("deps: the runtime stage installs packages itself")
    stage_names = {name for name in names[:-1] if name}
    if not any(
        step.keyword == "COPY" and (_flag(step.value, "from") or "") in stage_names
        for step in runtime
    ):
        issues.append("multi-stage: the runtime stage copies nothing from a build stage")

    # Non-root user.
    users = [step for step in runtime if step.keyword == "USER"]
    user = users[-1].value if users else ""
    facts["user"] = user
    uid = user.split(":")[0]
    if not users:
        issues.append("user: the runtime stage sets no USER")
    elif uid in {"root", "0"}:
        issues.append("user: the runtime stage runs as root")

    # Content: the code, the page, the metadata database, and the index.
    copies = [step for step in runtime if step.keyword in {"COPY", "ADD"}]
    sources = " ".join(step.value for step in copies)
    for needed in ("main.py", "src", "static", "chroma_index", "data/generated/peps.sqlite"):
        if not re.search(rf"(^|\s){re.escape(needed)}(\s|$)", sources):
            issues.append(f"content: the runtime stage does not copy {needed}")
    for step in copies:
        if step.keyword == "ADD":
            issues.append(f"content: line {step.line} uses ADD; use COPY")
        tokens = [token for token in step.value.split() if not token.startswith("--")]
        if tokens and tokens[0] == ".":
            issues.append(f"content: line {step.line} copies the whole context")
        if any(ENV_FILE_NAME.match(PurePosixPath(token).name) for token in tokens):
            issues.append(f"content: line {step.line} copies an env file")
    index_copy = [step for step in copies if re.search(r"(^|\s)chroma_index(\s|$)", step.value)]
    owner = _flag(index_copy[0].value, "chown") if index_copy else None
    facts["index_owner"] = owner
    if index_copy and (owner is None or owner.split(":")[0] != uid):
        issues.append("content: chroma_index is not copied --chown to the runtime user")

    # PID 1: the pinned tini init, installed at a pinned version (K1/K9, K21).
    entrypoints = [step for step in runtime if step.keyword == "ENTRYPOINT"]
    entry = _exec_form(entrypoints[-1].value) if entrypoints else None
    facts["entrypoint"] = entry
    if entry != TINI_ENTRYPOINT:
        issues.append(
            "init: the runtime ENTRYPOINT is not "
            + json.dumps(TINI_ENTRYPOINT)
            + "; a SIGTERM during startup would be dropped"
        )
    if not any(
        step.keyword == "RUN" and re.search(r"apt-get install\b.*\btini=\S+", step.value)
        for step in runtime
    ):
        issues.append("init: tini is not installed at a pinned version")

    # Command: uvicorn main:app on 0.0.0.0 at $PORT, bounded shutdown.
    commands = [step for step in runtime if step.keyword == "CMD"]
    command = commands[-1] if commands else None
    if command is None:
        issues.append("cmd: the runtime stage has no CMD")
    else:
        parts = _exec_form(command.value)
        text_form = _command_text(command.value)
        facts["cmd"] = parts or command.value
        if parts is None:
            issues.append("cmd: CMD is not in exec (JSON array) form")
        elif parts[:2] == ["sh", "-c"]:
            if not text_form.lstrip().startswith("exec "):
                issues.append("cmd: sh -c without exec; the shell, not uvicorn, gets SIGTERM")
        elif any("$" in part for part in parts):
            issues.append("cmd: a plain exec-form CMD does not expand ${PORT}; use sh -c")
        try:
            tokens = shlex.split(text_form)
        except ValueError:
            tokens = text_form.split()
        for flag in SINGLE_FLAGS:
            count = sum(1 for token in tokens if token == flag or token.startswith(flag + "="))
            if count > 1:
                issues.append(f"cmd: {flag} is given {count} times; the last one wins")
        if "uvicorn main:app" not in text_form:
            issues.append("cmd: does not run uvicorn main:app")
        if "--host 0.0.0.0" not in text_form:
            issues.append("cmd: does not bind 0.0.0.0")
        if not PORT_ARG.search(text_form):
            issues.append("cmd: --port does not read the PORT variable")
        graceful = GRACEFUL.search(text_form)
        facts["graceful_shutdown_seconds"] = float(graceful.group(1)) if graceful else None
        facts["stream_cancel_wait_seconds"] = cancel_wait
        if not graceful:
            issues.append("cmd: no --timeout-graceful-shutdown")
        elif cancel_wait is None:
            issues.append("cmd: CANCEL_WAIT_SECONDS not found in src/api/chat.py")
        elif float(graceful.group(1)) + cancel_wait >= CLOUD_RUN_SIGTERM_GRACE_SECONDS:
            issues.append(
                "cmd: graceful shutdown plus the stream cancel wait does not end before "
                "Cloud Run's SIGKILL"
            )
    if not any(step.keyword == "EXPOSE" and "8080" in step.value.split() for step in runtime):
        issues.append("expose: the runtime stage does not EXPOSE 8080")

    # No credential names in ENV, ARG, or LABEL, and no Node toolchain.
    for step in steps:
        if step.keyword in {"ENV", "ARG", "LABEL"}:
            # Names only: the legacy `ENV NAME value` form has no "=", and its value
            # must never reach a report (K25); LABEL keys too (K17).
            declared: list[str] = re.findall(r"([A-Za-z_][A-Za-z0-9_.-]*)=", step.value)
            if not declared and step.value.split():
                declared = [step.value.split()[0]]
            for variable in declared:
                if SECRET_NAME.search(variable):
                    issues.append(f"secrets: line {step.line} sets {variable} in the image")
        if step.keyword == "RUN" and re.search(r"\b(npm|node|yarn|pnpm)\b", step.value):
            issues.append(f"frontend: line {step.line} runs a Node tool")
    return facts, issues


def ignore_lines(text: str) -> list[str]:
    return [
        line.strip()
        for line in text.splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]


def allowlist_issues(
    name: str,
    text: str,
    allow: Sequence[str],
    never: Sequence[str],
    exact: bool,
    anchored: bool = False,
) -> list[str]:
    """An ignore file that excludes everything, lets the allowlist back in, then
    excludes the never-list again (later lines win). With `anchored` (gitignore
    syntax), each allow rule starts at the top level ("!/"), and each exclusion
    either does too ("/") or says explicitly that it matches at any depth ("**/")."""
    issues: list[str] = []
    lines = ignore_lines(text)
    if not lines or lines[0] != "*":
        issues.append(f"{name}: the first rule is not '*' (exclude everything)")
    if anchored:
        loose = [
            line
            for line in lines[1:]
            if not line.startswith(("!/", "/", "**/")) or line.startswith("!**/")
        ]
        if loose:
            issues.append(f"{name}: rules not anchored with '/': {', '.join(loose)}")
    if any(line.startswith("#!include") for line in text.splitlines()):
        issues.append(f"{name}: includes another ignore file")
    allowed = [line[1:] for line in lines if line.startswith("!")]
    missing = [entry for entry in allow if entry not in allowed]
    if missing:
        issues.append(f"{name}: not allowed back in: {', '.join(missing)}")
    if exact:
        extra = [entry for entry in allowed if entry not in allow]
        if extra:
            issues.append(f"{name}: allows more than the image needs: {', '.join(extra)}")
    last_allow = max((i for i, line in enumerate(lines) if line.startswith("!")), default=-1)
    for rule in never:
        if rule not in lines:
            issues.append(f"{name}: missing the rule {rule}")
        elif lines.index(rule) < last_allow:
            issues.append(f"{name}: {rule} comes before an allow rule and may be undone")
    return issues


def requirements_issues(text: str) -> tuple[dict[str, Any], list[str]]:
    issues: list[str] = []
    pins = [
        line
        for line in text.splitlines()
        if line and not line.startswith((" ", "#")) and not line.startswith("--")
    ]
    unpinned = [line for line in pins if "==" not in line]
    hashes = text.count("--hash=sha256:")
    if unpinned:
        issues.append(f"requirements: {len(unpinned)} lines are not pinned with ==")
    if hashes < len(pins):
        issues.append("requirements: fewer hashes than pinned packages")
    return {"pinned_packages": len(pins), "hashes": hashes}, issues


def strip_header(text: str) -> str:
    lines = text.splitlines()
    while lines and lines[0].startswith("#"):
        lines.pop(0)
    return "\n".join(lines).strip() + "\n"


def lock_drift(root: Path) -> dict[str, Any]:
    """requirements.txt against a fresh `uv export` of uv.lock (header ignored)."""
    if shutil.which("uv") is None:
        return {"checked": False, "reason": "uv is not installed"}
    result = run(
        [
            "uv",
            "export",
            "--frozen",
            "--no-dev",
            "--format",
            "requirements.txt",
            "--no-header",
            "--project",
            str(root),
        ],
        timeout=120,
    )
    if result.returncode != 0:
        return {"checked": False, "reason": f"uv export exit {result.returncode}"}
    current = (root / "requirements.txt").read_text(encoding="utf-8")
    same = strip_header(current) == strip_header(result.stdout)
    return {"checked": True, "matches_uv_lock": same}


def contract(root: Path = ROOT, *, allow_skip: bool = False) -> dict[str, Any]:
    """T-CON-01: the static Dockerfile contract (no Docker needed). A part that
    cannot run (no uv) fails the contract unless allow_skip says so (K24)."""
    issues: list[str] = []
    facts: dict[str, Any] = {}
    try:
        dockerfile = (root / "Dockerfile").read_text(encoding="utf-8")
        chat = (root / "src/api/chat.py").read_text(encoding="utf-8")
        dockerignore = (root / ".dockerignore").read_text(encoding="utf-8")
        gcloudignore = (root / ".gcloudignore").read_text(encoding="utf-8")
        requirements = (root / "requirements.txt").read_text(encoding="utf-8")
    except OSError as error:
        return {"passed": False, "issues": [f"missing file: {error.filename}"], "facts": {}}
    docker_facts, docker_issues = dockerfile_issues(dockerfile, cancel_wait_seconds(chat))
    facts["dockerfile"] = docker_facts
    issues += docker_issues
    issues += allowlist_issues(".dockerignore", dockerignore, DOCKER_ALLOW, DOCKER_NEVER, True)
    issues += allowlist_issues(
        ".gcloudignore",
        gcloudignore,
        (*GCLOUD_ALLOW, *GCLOUD_ALLOW_DIRS),
        GCLOUD_NEVER,
        True,
        anchored=True,
    )
    req_facts, req_issues = requirements_issues(requirements)
    facts["requirements"] = req_facts
    issues += req_issues
    drift = lock_drift(root)
    facts["lock_drift"] = drift
    if drift.get("checked") and not drift.get("matches_uv_lock"):
        issues.append("requirements: requirements.txt differs from a fresh uv export of uv.lock")
    if not drift.get("checked"):
        if allow_skip:
            facts["skipped"] = ["lock_drift"]
        else:
            issues.append(
                f"requirements: the uv.lock comparison did not run ({drift.get('reason')})"
            )
    return {"passed": not issues, "issues": issues, "facts": facts}


# ------------------------------------------------------- build context and upload


def content_files(root: Path) -> list[str]:
    """Relative paths of the files the image is built from (caches skipped)."""
    found: list[str] = [name for name in CONTENT_FILES if (root / name).is_file()]
    for directory in CONTENT_DIRS:
        for current, dirs, files in os.walk(root / directory):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_NAMES)
            for name in sorted(files):
                if name in SKIP_NAMES or name.endswith((".pyc", ".pyo")):
                    continue
                if name.startswith("._") or ENV_FILE_NAME.match(name):
                    continue
                found.append((Path(current) / name).relative_to(root).as_posix())
    return sorted(found)


def synthetic_tree(root: Path, target: Path) -> list[str]:
    """Copy this directory's file names (empty files, no content read) plus the
    probes, with the real ignore files. Returns the expected context files."""
    for current, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in {".git", ".venv"}]
        for name in files:
            if ENV_FILE_NAME.match(name):
                continue  # Never touch a real env file; probes stand in for it.
            relative = (Path(current) / name).relative_to(root)
            destination = target / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.touch()
    for probe in PROBES:
        path = target / probe
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("probe\n", encoding="utf-8")
    for name in ("Dockerfile", ".dockerignore", ".gcloudignore"):
        shutil.copyfile(root / name, target / name)
    return content_files(root)


def docker_context_files(context: Path, base: str, tag: str) -> tuple[list[str] | None, str]:
    """Build `COPY . /ctx` with the real .dockerignore and list what arrived."""
    with tempfile.TemporaryDirectory(prefix="a2-m7-ctx-dockerfile-") as holder:
        probe = Path(holder) / "Dockerfile"
        probe.write_text(f"FROM {base}\nCOPY . /ctx\n", encoding="utf-8")
        built = run(["docker", "build", "-q", "-f", str(probe), "-t", tag, str(context)])
        if built.returncode != 0:
            return None, f"docker build exit {built.returncode}"
    listed = run(["docker", "run", "--rm", tag, "find", "/ctx", "-type", "f"], timeout=120)
    run(["docker", "image", "rm", "-f", tag])
    if listed.returncode != 0:
        return None, f"docker run exit {listed.returncode}"
    files = sorted(
        line.removeprefix("/ctx/")
        for line in listed.stdout.splitlines()
        if line.startswith("/ctx/")
    )
    return files, "ok"


def compare_sets(found: Iterable[str], expected: Iterable[str]) -> dict[str, Any]:
    found_set, expected_set = set(found), set(expected)
    planted = [p for p in PROBES if p in found_set]
    return {
        "files": len(found_set),
        "expected": len(expected_set),
        "missing": sorted(expected_set - found_set),
        "unexpected": sorted(found_set - expected_set),
        "probes_present": planted,
        "matches": found_set == expected_set,
    }


def context_check(root: Path = ROOT, *, allow_skip: bool = False) -> dict[str, Any]:
    """What Docker's context and the Cloud Build upload hold. A missing gcloud fails
    the check unless allow_skip says so (K24)."""
    issues: list[str] = []
    result: dict[str, Any] = {}
    dockerfile = (root / "Dockerfile").read_text(encoding="utf-8")
    bases = [s.value.split()[0] for s in parse_dockerfile(dockerfile) if s.keyword == "FROM"]
    with tempfile.TemporaryDirectory(prefix="a2-m7-context-") as holder:
        tree = Path(holder) / "assignment2"
        expected = synthetic_tree(root, tree)
        result["probes"] = list(PROBES)
        files, status = docker_context_files(tree, bases[0], "a2-m7-context-probe:local")
        if files is None:
            issues.append(f"docker context: {status}")
        else:
            docker = compare_sets(files, expected)
            result["docker_context"] = docker
            if not docker["matches"]:
                issues.append("docker context: differs from the allowlist")
        if shutil.which("gcloud") is None:
            result["gcloud_upload"] = {"checked": False, "reason": "gcloud is not installed"}
            if allow_skip:
                result["skipped"] = ["gcloud_upload"]
            else:
                issues.append(
                    "gcloud upload: gcloud is not installed, so the upload was not checked"
                )
        else:
            listed = run(["gcloud", "meta", "list-files-for-upload", str(tree), "--quiet"])
            if listed.returncode != 0:
                issues.append(f"gcloud upload: list-files-for-upload exit {listed.returncode}")
            else:
                uploaded = sorted(
                    line.strip() for line in listed.stdout.splitlines() if line.strip()
                )
                expected_upload = [*expected, "Dockerfile", ".dockerignore"]
                gcloud = compare_sets(uploaded, expected_upload)
                result["gcloud_upload"] = gcloud
                if not gcloud["matches"]:
                    issues.append("gcloud upload: differs from the allowlist")
    return {"passed": not issues, "issues": issues, **result}


# ------------------------------------------------------------ image (T-SEC-02)


def docker_json(command: Sequence[str]) -> Any:
    result = run(command, timeout=120)
    if result.returncode != 0:
        return None
    return json.loads(result.stdout)


@dataclass
class Member:
    path: str
    kind: str
    uid: int
    gid: int
    mode: int
    size: int


def member_kind(info: tarfile.TarInfo) -> str:
    if info.isdir():
        return "dir"
    if info.issym():
        return "symlink"
    if info.islnk():
        return "hardlink"
    if info.isfile():
        return "file"
    return "other"


def is_credential_name(path: PurePosixPath) -> bool:
    """A .gitignore credential or raw-output name (case-insensitive)."""
    name = path.name.lower()
    if ENV_FILE_NAME.match(path.name) or name in CREDENTIAL_NAMES:
        return True
    if name.endswith(CREDENTIAL_SUFFIXES):
        return True
    if any(fnmatch.fnmatchcase(name, pattern) for pattern in CREDENTIAL_GLOBS):
        return True
    return any(part.lower() in CREDENTIAL_DIRS for part in path.parts[:-1])


def forbidden_paths(members: Iterable[Member]) -> list[str]:
    """Env files anywhere (files and links), Node modules anywhere, and under /app the
    non-runtime parts and every .gitignore credential or raw-output name."""
    hits: list[str] = []
    for member in members:
        path = PurePosixPath(member.path)
        if member.kind != "dir" and ENV_FILE_NAME.match(path.name):
            hits.append(member.path)
        if "node_modules" in path.parts:
            hits.append(member.path)
        if path.parts[:1] == (APP_DIR,):
            relative = "/".join(path.parts[1:])
            for part in FORBIDDEN_APP_PARTS:
                if relative == part or relative.startswith(part + "/"):
                    hits.append(member.path)
                    break
            if member.kind != "dir" and is_credential_name(path):
                hits.append(member.path)
    return sorted(set(hits))


def ownership_issues(members: Iterable[Member]) -> list[str]:
    """The index belongs to the runtime user; the code and data do not."""
    issues: list[str] = []
    for member in members:
        path = PurePosixPath(member.path)
        if path.parts[:1] != (APP_DIR,) or member.kind == "symlink":
            continue
        relative = "/".join(path.parts[1:])
        in_index = relative == "chroma_index" or relative.startswith("chroma_index/")
        if in_index and member.uid != RUNTIME_UID:
            issues.append(f"{member.path} is not owned by uid {RUNTIME_UID}")
        if not in_index and member.uid == RUNTIME_UID:
            issues.append(f"{member.path} is owned by the runtime user")
        if not in_index and member.mode & 0o002:
            issues.append(f"{member.path} is world-writable")
    return issues


def record_hash(path: Path) -> str:
    digest = hashlib.sha256(path.read_bytes()).digest()
    return "sha256=" + base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def read_records(site: Path) -> dict[str, str]:
    """Installed file (relative to site-packages) -> its RECORD hash."""
    hashes: dict[str, str] = {}
    for record in site.glob("*.dist-info/RECORD"):
        for line in record.read_text(encoding="utf-8", errors="replace").splitlines():
            parts = line.rsplit(",", 2)
            if len(parts) == 3 and parts[1].startswith("sha256="):
                hashes[parts[0]] = parts[1]
    return hashes


def summarize_findings(raw: Sequence[dict[str, Any]], prefix: Path) -> list[dict[str, Any]]:
    """Keep the rule, the path, and the line of each finding; drop every match."""
    kept: list[dict[str, Any]] = []
    for item in raw:
        file_name = str(item.get("File", ""))
        try:
            relative = Path(file_name).resolve().relative_to(prefix.resolve()).as_posix()
        except ValueError:
            relative = PurePosixPath(file_name).name
        kept.append(
            {"rule": str(item.get("RuleID", "")), "path": relative, "line": item.get("StartLine")}
        )
    return kept


# Gitleaks skips a file by content type (SQLite, ELF, and other application/*
# types) without saying so unless it logs at debug level (K13/K18).
SKIP_LINE = re.compile(r"skipping binary file\s+mime_type=(\S+)\s+path=(.+?)\s*$")
SQLITE_MAGIC = b"SQLite format 3\x00"
PRINTABLE_RUN = re.compile(rb"[\x20-\x7e\t]{6,}")
ARCHIVE_DEPTH = "3"


def gitleaks_scan(
    target: Path, config: Path, scratch: Path
) -> tuple[list[dict[str, Any]], str, list[tuple[str, str]]]:
    """Gitleaks over a directory, archives included; returns the findings (rule,
    path, line), a status, and the files it skipped by content type (path, type)."""
    report = scratch / f"gitleaks-{secrets.token_hex(4)}.json"
    result = run(
        [
            "gitleaks",
            "dir",
            str(target),
            "--config",
            str(config),
            "--redact=100",
            "--no-banner",
            "--no-color",
            "--log-level",
            "debug",
            "--max-archive-depth",
            ARCHIVE_DEPTH,
            "--report-format",
            "json",
            "--report-path",
            str(report),
            "--exit-code",
            "0",
        ],
        timeout=3600,
    )
    if result.returncode != 0 or not report.is_file():
        return [], f"gitleaks exit {result.returncode}", []
    raw = json.loads(report.read_text(encoding="utf-8") or "[]")
    report.unlink()
    skipped: list[tuple[str, str]] = []
    for line in (result.stdout + result.stderr).splitlines():
        match = SKIP_LINE.search(line)
        if match:
            try:
                relative = Path(match.group(2)).resolve().relative_to(target.resolve())
            except ValueError:
                continue
            skipped.append((relative.as_posix(), match.group(1)))
    return summarize_findings(raw, target), "ok", skipped


def gitleaks_dir(target: Path, config: Path, scratch: Path) -> tuple[list[dict[str, Any]], str]:
    findings, status, _ = gitleaks_scan(target, config, scratch)
    return findings, status


def printable_runs(data: bytes) -> bytes:
    return b"\n".join(PRINTABLE_RUN.findall(data)) + b"\n"


UNPACK_LIMIT = 512 * 1024 * 1024


# Every text form starts with this line, so a form whose first printable bytes
# happen to be a magic number (bzip2 "BZh", ar "!<arch>") is not skipped again.
TEXT_FORM_HEADER = b"# text form for secret scanning\n"


def binary_text_form(data: bytes, depth: int = 0) -> bytes:
    """The printable text of a binary file, unpacking gzip, bzip2, xz, zip, and tar
    first (to a bounded size and depth), so text inside a compressed file is scanned."""
    if depth < 3 and data[:3] == b"BZh":
        try:
            unpacked = bz2.BZ2Decompressor().decompress(data, UNPACK_LIMIT)
            return binary_text_form(unpacked, depth + 1)
        except (OSError, ValueError, EOFError):
            pass
    if depth < 3 and data[:6] == b"\xfd7zXZ\x00":
        try:
            unpacked = lzma.LZMADecompressor().decompress(data, UNPACK_LIMIT)
            return binary_text_form(unpacked, depth + 1)
        except (lzma.LZMAError, EOFError):
            pass
    if depth < 3 and data[:2] == b"\x1f\x8b":
        try:
            with gzip.GzipFile(fileobj=io.BytesIO(data)) as handle:
                return binary_text_form(handle.read(UNPACK_LIMIT), depth + 1)
        except (OSError, EOFError):
            pass
    if depth < 3 and data[:4] == b"PK\x03\x04":
        try:
            parts: list[bytes] = []
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                for info in archive.infolist()[:10000]:
                    if not info.is_dir() and info.file_size <= UNPACK_LIMIT:
                        parts.append(binary_text_form(archive.read(info), depth + 1))
            return b"".join(parts)
        except (zipfile.BadZipFile, OSError):
            pass
    if depth < 3 and len(data) > 262 and data[257:262] == b"ustar":
        try:
            parts = []
            with tarfile.open(fileobj=io.BytesIO(data)) as archive:
                for member in archive:
                    stream = archive.extractfile(member) if member.isreg() else None
                    if stream is not None:
                        parts.append(binary_text_form(stream.read(UNPACK_LIMIT), depth + 1))
            return b"".join(parts)
        except (tarfile.TarError, OSError):
            pass
    return printable_runs(data)


def sqlite_value_dump(database: Path, out: Path) -> list[tuple[int, int, str]] | None:
    """Write every stored text value of a SQLite file on its own lines (BLOBs as
    their printable runs), so a match cannot span columns; return the line span and
    location (table, column, row) of each value. None if the file does not open."""
    uri = "file:" + urllib.parse.quote(str(database.resolve())) + "?mode=ro&immutable=1"
    try:
        connection = sqlite3.connect(uri, uri=True)
    except sqlite3.Error:
        return None
    index: list[tuple[int, int, str]] = []
    line = 2  # Line 1 is the text-form header.
    try:
        tables = [
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type IN ('table', 'view')"
            )
        ]
        with out.open("w", encoding="utf-8", errors="replace") as handle:
            handle.write(TEXT_FORM_HEADER.decode("ascii"))
            for table in ["sqlite_master", *tables]:
                quoted = '"' + table.replace('"', '""') + '"'
                try:
                    cursor = connection.execute(f"SELECT rowid, * FROM {quoted}")
                    offset = 1
                except sqlite3.Error:
                    cursor = connection.execute(f"SELECT * FROM {quoted}")
                    offset = 0
                columns = [description[0] for description in cursor.description][offset:]
                for row in cursor:
                    rowid = row[0] if offset else None
                    for column, value in zip(columns, row[offset:], strict=False):
                        if isinstance(value, bytes):
                            value = b"\n".join(PRINTABLE_RUN.findall(value)).decode("ascii")
                        if not isinstance(value, str) or not value.strip():
                            continue
                        count = value.count("\n") + 1
                        handle.write(value + "\n")
                        index.append((line, line + count - 1, f"{table}.{column} row {rowid}"))
                        line += count
    except sqlite3.Error:
        return None
    finally:
        connection.close()
    return index


def member_name(raw: str) -> str:
    """A tar member's path relative to the root. Only a leading "./" and leading
    slashes go: `lstrip("./")` would also eat the dot of `.env` (K23)."""
    return raw.removeprefix("./").lstrip("/")


def safe_extract(archive: tarfile.TarFile, target: Path) -> list[Member]:
    """Extract regular files and directories (no links, devices, or whiteouts)."""
    members: list[Member] = []
    for info in archive:
        name = member_name(info.name)
        if not name:
            continue
        kind = member_kind(info)
        members.append(Member(name, kind, info.uid, info.gid, info.mode, info.size))
        if kind not in {"file", "dir"} or PurePosixPath(name).name.startswith(".wh."):
            continue
        if ".." in PurePosixPath(name).parts:
            continue
        destination = target / name
        if kind == "dir":
            destination.mkdir(parents=True, exist_ok=True)
            continue
        destination.parent.mkdir(parents=True, exist_ok=True)
        source = archive.extractfile(info)
        if source is None:
            continue
        with destination.open("wb") as handle:
            shutil.copyfileobj(source, handle)
        destination.chmod(0o600)
    return members


def export_filesystem(image: str, target: Path) -> list[Member] | None:
    created = run(["docker", "create", image], timeout=120)
    if created.returncode != 0:
        return None
    container = created.stdout.strip()
    try:
        with subprocess.Popen(["docker", "export", container], stdout=subprocess.PIPE) as process:
            assert process.stdout is not None
            with tarfile.open(fileobj=process.stdout, mode="r|") as archive:
                members = safe_extract(archive, target)
            process.wait()
            return members if process.returncode == 0 else None
    finally:
        run(["docker", "rm", "-f", container])


def identity(root: Path, extracted: Path) -> dict[str, Any]:
    """The image's code, page, data, and index files equal this directory's.

    Chroma 1.5.9 rewrites `chroma.sqlite3` whenever it opens the index (also when
    it only reads), so that one file is compared by content instead:
    `suite` runs `verify_index` inside the image (chunk count, ID digest, and
    metadata against the tracked manifest)."""
    expected = [name for name in content_files(root) if name != "requirements.txt"]
    differ: list[str] = []
    missing: list[str] = []
    combined = hashlib.sha256()
    for name in expected:
        inside = extracted / APP_DIR / name
        if not inside.is_file():
            missing.append(name)
            continue
        if name == INDEX_DB:
            continue
        local = sha256_file(root / name)
        combined.update(f"{name}\0{local}\n".encode())
        if sha256_file(inside) != local:
            differ.append(name)
    return {
        "files_compared": len(expected) - 1,
        "compared_by_content_instead": [INDEX_DB],
        "combined_sha256": combined.hexdigest(),
        "missing": missing,
        "different": differ,
        "identical": not missing and not differ,
    }


# Run inside the image: the requirements pins whose markers hold on its platform,
# against every installed distribution (K22).
DEPS_CHECK = """
import importlib.metadata as metadata, json, sys
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
expected, unparsed = {}, []
for raw in sys.stdin.read().splitlines():
    line = raw.strip().rstrip("\\\\").strip()
    if not line or line.startswith(("#", "--")):
        continue
    try:
        requirement = Requirement(line)
    except Exception:
        unparsed.append(line[:60])
        continue
    if requirement.marker is not None and not requirement.marker.evaluate():
        continue
    expected[canonicalize_name(requirement.name)] = str(requirement.specifier).removeprefix("==")
installed = {canonicalize_name(d.metadata["Name"]): d.version for d in metadata.distributions()}
print(json.dumps({"expected": expected, "installed": installed, "unparsed": unparsed}))
"""
# Installed by `python -m venv` itself, not by requirements.txt.
VENV_TOOLS = {"pip"}


def installed_against_requirements(image: str, root: Path = ROOT) -> dict[str, Any]:
    result = run(
        [
            "docker",
            "run",
            "--rm",
            "-i",
            "--network",
            "none",
            "--entrypoint",
            "python",
            image,
            "-c",
            DEPS_CHECK,
        ],
        input_text=(root / "requirements.txt").read_text(encoding="utf-8"),
        timeout=600,
    )
    try:
        data = json.loads(result.stdout.strip().splitlines()[-1])
    except (IndexError, json.JSONDecodeError):
        return {"matches": False, "error": f"exit {result.returncode}"}
    return compare_installed(data)


def compare_installed(data: dict[str, Any]) -> dict[str, Any]:
    expected: dict[str, str] = data["expected"]
    installed: dict[str, str] = data["installed"]
    missing = sorted(name for name in expected if name not in installed)
    different = sorted(
        name for name in expected if name in installed and installed[name] != expected[name]
    )
    extra = sorted(name for name in installed if name not in expected and name not in VENV_TOOLS)
    return {
        "expected": len(expected),
        "installed": len(installed),
        "missing": missing,
        "different_version": different,
        "not_in_requirements": extra,
        "unparsed_lines": data.get("unparsed") or [],
        "matches": not (missing or different or extra or data.get("unparsed")),
    }


def whiteout_targets(members: Iterable[Member]) -> list[Member]:
    """The paths that a layer's whiteout files (".wh.NAME") delete."""
    hidden: list[Member] = []
    for member in members:
        path = PurePosixPath(member.path)
        if path.name.startswith(".wh.") and path.name != ".wh..wh..opq":
            hidden.append(Member(str(path.parent / path.name[4:]), "file", 0, 0, 0, 0))
    return hidden


def save_layers(image: str, scratch: Path) -> tuple[list[Path], list[int]] | None:
    """`docker save` the image; return each layer archive and its stored size."""
    archive = scratch / "image.tar"
    saved = run(["docker", "save", "-o", str(archive), image], timeout=1800)
    if saved.returncode != 0:
        return None
    unpacked = scratch / "saved"
    with tarfile.open(archive) as handle:
        safe_extract(handle, unpacked)
    archive.unlink()
    manifest = json.loads((unpacked / "manifest.json").read_text(encoding="utf-8"))
    layers = [unpacked / name for name in manifest[0]["Layers"]]
    return layers, [layer.stat().st_size for layer in layers]


def image_check(image: str, root: Path = ROOT, scratch_root: Path | None = None) -> dict[str, Any]:
    issues: list[str] = []
    result: dict[str, Any] = {"image": image}
    inspect = docker_json(["docker", "image", "inspect", image])
    if not inspect:
        return {"passed": False, "issues": [f"image {image} not found"], "image": image}
    info = inspect[0]
    config = info.get("Config") or {}
    env_names = sorted(str(item).split("=", 1)[0] for item in config.get("Env") or [])
    result["config"] = {
        "id": info.get("Id"),
        "architecture": info.get("Architecture"),
        "os": info.get("Os"),
        "size_bytes": info.get("Size"),
        "user": config.get("User"),
        "cmd": config.get("Cmd"),
        "entrypoint": config.get("Entrypoint"),
        "exposed_ports": sorted((config.get("ExposedPorts") or {}).keys()),
        "working_dir": config.get("WorkingDir"),
        "env_names": env_names,
        "label_names": sorted((config.get("Labels") or {}).keys()),
        "platform": f"{info.get('Os')}/{info.get('Architecture')}",
        "layers": len((info.get("RootFS") or {}).get("Layers") or []),
    }
    if str(config.get("User", "")).split(":")[0] in {"", "0", "root"}:
        issues.append("config: the image runs as root")
    # K17: label names are checked like variable names, and label values are scanned.
    labels = config.get("Labels") or {}
    secret_labels = [name for name in labels if SECRET_NAME.search(str(name))]
    if secret_labels:
        issues.append(f"config: credential-like labels: {', '.join(sorted(secret_labels))}")
    if labels:
        label_findings = scan_text(json.dumps(labels), root / ".gitleaks.toml")
        if label_findings is None or label_findings:
            issues.append("config: the label values could not be scanned or hold a secret")
    # A variable set identically by the pinned base image (the official image sets
    # GPG_KEY, the public fingerprint that verified the Python source) is the
    # base's, not this build's; entries are compared, never printed or stored.
    base_env = set(base_config(root, image_platform(image)).get("Env") or [])
    if not base_env:
        issues.append("config: the pinned base image could not be inspected")
    inherited = sorted(
        str(item).split("=", 1)[0] for item in config.get("Env") or [] if item in base_env
    )
    result["config"]["env_inherited_from_base"] = inherited
    secret_env = [name for name in env_names if SECRET_NAME.search(name) and name not in inherited]
    if secret_env:
        issues.append(f"config: credential-like variables in the image: {', '.join(secret_env)}")
    history = run(["docker", "history", "--no-trunc", "--format", "{{.CreatedBy}}", image])
    steps = history.stdout.splitlines() if history.returncode == 0 else []
    flagged = [
        index
        for index, step in enumerate(steps)
        if re.search(r"(?i)(env-file|\.env\b|API_KEY=|TOKEN=|SECRET=|PASSWORD=)", step)
    ]
    result["history"] = {"steps": len(steps), "flagged_step_indexes": flagged}
    if history.returncode != 0:
        issues.append("history: docker history failed")
    if flagged:
        issues.append("history: a build step mentions an env file or a credential variable")

    holder = Path(tempfile.mkdtemp(prefix="a2-m7-image-", dir=scratch_root))
    try:
        rootfs = holder / "rootfs"
        members = export_filesystem(image, rootfs)
        if members is None:
            issues.append("export: docker export failed")
            return {"passed": False, "issues": issues, **result}
        paths = {member.path for member in members}
        missing = [name for name in REQUIRED_IN_IMAGE if name not in paths]
        forbidden = forbidden_paths(members)
        owners = ownership_issues(members)
        app_bytes = sum(m.size for m in members if m.path.startswith("app/") and m.kind == "file")
        index_bytes = sum(
            m.size for m in members if m.path.startswith("app/chroma_index/") and m.kind == "file"
        )
        venv_bytes = sum(
            m.size for m in members if m.path.startswith("opt/venv/") and m.kind == "file"
        )
        result["filesystem"] = {
            "entries": len(members),
            "app_bytes": app_bytes,
            "index_bytes": index_bytes,
            "venv_bytes": venv_bytes,
            "missing_required": missing,
            "forbidden_present": forbidden,
            "ownership_issues": owners[:20],
            "ownership_issue_count": len(owners),
        }
        issues += [f"filesystem: missing {name}" for name in missing]
        issues += [f"filesystem: forbidden path {name}" for name in forbidden]
        issues += [f"ownership: {issue}" for issue in owners[:20]]
        result["identity"] = identity(root, rootfs)
        if not result["identity"]["identical"]:
            issues.append("identity: the image's files differ from this directory")

        config_path = root / ".gitleaks.toml"
        if shutil.which("gitleaks") is None:
            issues.append("gitleaks: not installed")
            return {"passed": False, "issues": issues, **result}
        # The scan itself is proven first: a fake token inside a SQLite, an ELF, and
        # a gzip file must be found (K13/K18).
        self_test = content_coverage_self_test(config_path, holder)
        result["scanner_self_test"] = self_test
        if not all(self_test.values()):
            issues.append("gitleaks self-test: a planted token in a binary file was missed")
        app_findings, app_coverage = scan_with_full_coverage(rootfs / APP_DIR, config_path, holder)
        corpus = public_corpus_text(root)
        app_reviewed: list[dict[str, Any]] = []
        app_unexplained: list[dict[str, Any]] = []
        for finding in app_findings:
            if finding.get("text_form") == "sqlite values" and review_public_value(finding, corpus):
                finding["review"] = (
                    "a stored value that is verbatim text of the pinned PEP corpus "
                    "(every corpus file matches the tracked manifest's SHA-256)"
                )
                app_reviewed.append(finding)
            else:
                app_unexplained.append(finding)
        result["gitleaks_app"] = {
            "status": app_coverage["status"],
            "coverage": app_coverage,
            "public_corpus_verified": corpus is not None,
            "reviewed": strip_private(app_reviewed),
            "findings": strip_private(app_unexplained),
        }
        if app_coverage["status"] != "ok":
            issues.append(f"gitleaks /app: {app_coverage['status']}")
        if app_unexplained:
            issues.append(f"gitleaks /app: {len(app_unexplained)} unreviewed findings")
        result["installed_packages"] = installed_against_requirements(image, root)
        if not result["installed_packages"].get("matches"):
            issues.append("venv: the installed packages differ from requirements.txt")
        records = read_records(rootfs / VENV_SITE)
        result["venv_integrity"] = venv_integrity(rootfs / VENV_SITE)
        if not result["venv_integrity"]["intact"]:
            issues.append("venv: installed files differ from their wheel RECORD hashes")
        shutil.rmtree(rootfs, ignore_errors=True)
        result["layers"] = layer_scan(image, info, records, config_path, holder, issues)
    finally:
        shutil.rmtree(holder, ignore_errors=True)
    return {"passed": not issues, "issues": issues, **result}


def regular_files(root: Path) -> list[str]:
    return sorted(
        path.relative_to(root).as_posix()
        for path in root.rglob("*")
        if path.is_file() and not path.is_symlink()
    )


def skipped_by_scanner(paths: Sequence[str], config: Path, holder: Path) -> set[str]:
    """Paths Gitleaks does not scan. Its default configuration skips some paths
    (for example anything under site-packages) and file types (for example .bin)
    by name; content is always scanned. Each path gets a probe file at the same
    relative path holding one random fake token (never stored or printed); a path
    whose probe is not reported is a path Gitleaks skips."""
    root = holder / f"probe-{secrets.token_hex(4)}"
    alphabet = string.ascii_letters + string.digits
    token = "ghp_" + "".join(secrets.choice(alphabet) for _ in range(36))
    for path in paths:
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(f'token = "{token}"\n', encoding="utf-8")
    del token
    findings, status = gitleaks_dir(root, config, holder)
    shutil.rmtree(root, ignore_errors=True)
    if status != "ok":
        raise RuntimeError(f"coverage probe: {status}")
    return set(paths) - {finding["path"] for finding in findings}


def scan_with_full_coverage(
    target: Path, config: Path, holder: Path
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Gitleaks over a directory with no file left unscanned:
    - files skipped by name are scanned again under neutral names;
    - files skipped by content type are scanned as text: a SQLite file as its stored
      values (each finding located by table, column, and row), anything else as its
      printable strings; zip and gzip archives are scanned inside by Gitleaks.
    A SQLite finding carries the value it sits in under "_value", for review in
    memory only; callers drop it before anything is reported."""
    paths = regular_files(target)
    skipped = sorted(skipped_by_scanner(paths, config, holder))
    rescan = holder / f"rescan-{secrets.token_hex(4)}"
    names: dict[str, str] = {}
    for number, path in enumerate(skipped):
        neutral = f"f{number:06d}.txt"
        destination = rescan / neutral
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(target / path), destination)
        names[neutral] = path
    findings, status, content_skipped = gitleaks_scan(target, config, holder)
    extra: list[dict[str, Any]] = []
    rescan_status = "ok"
    by_content: list[tuple[Path, str, str]] = [
        (target / path, path, kind) for path, kind in content_skipped
    ]
    if names:
        extra, rescan_status, skipped_again = gitleaks_scan(rescan, config, holder)
        for finding in extra:
            finding["path"] = names.get(finding["path"], finding["path"])
            finding["found_on_rescan"] = True
        by_content += [(rescan / path, names.get(path, path), kind) for path, kind in skipped_again]
    texts = holder / f"text-{secrets.token_hex(4)}"
    texts.mkdir(parents=True)
    forms: dict[str, tuple[str, str, list[tuple[int, int, str]] | None]] = {}
    for number, (source, original, _kind) in enumerate(by_content):
        out = texts / f"t{number:06d}.txt"
        index = None
        if source.read_bytes()[:16] == SQLITE_MAGIC:
            index = sqlite_value_dump(source, out)
        if index is None:
            out.write_bytes(TEXT_FORM_HEADER + binary_text_form(source.read_bytes()))
        forms[out.name] = (original, "sqlite values" if index is not None else "strings", index)
    text_findings, text_status, uncovered = gitleaks_scan(texts, config, holder)
    for finding in text_findings:
        original, form, index = forms.get(finding["path"], (finding["path"], "?", None))
        if index is not None:
            spans = [entry for entry in index if entry[0] <= int(finding["line"] or 0) <= entry[1]]
            if spans:
                first, last, location = spans[0]
                lines = (texts / finding["path"]).read_text(encoding="utf-8").splitlines()
                finding["location"] = location
                finding["_value"] = "\n".join(lines[first - 1 : last])
        finding["path"] = original
        finding["text_form"] = form
        finding["line"] = None
    shutil.rmtree(texts, ignore_errors=True)
    for neutral, path in names.items():  # Put the files back for the RECORD check.
        (target / path).parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(rescan / neutral), target / path)
    shutil.rmtree(rescan, ignore_errors=True)
    by_top: dict[str, int] = {}
    for path in skipped:
        top = "/".join(path.split("/")[:3])
        by_top[top] = by_top.get(top, 0) + 1
    types: dict[str, int] = {}
    for _, _, kind in by_content:
        types[kind] = types.get(kind, 0) + 1
    statuses = [status, rescan_status, text_status]
    coverage = {
        "files": len(paths),
        "skipped_by_default_rules": len(skipped),
        "skipped_by_area": dict(sorted(by_top.items())),
        "rescanned": len(names),
        "skipped_by_content_type": len(by_content),
        "content_types": dict(sorted(types.items())),
        "scanned_as_text": len(forms),
        "uncovered": sorted(path for path, _ in uncovered),
        "status": next((s for s in statuses if s != "ok"), "ok"),
    }
    if uncovered and coverage["status"] == "ok":
        coverage["status"] = "text forms were skipped too"
    return findings + extra + text_findings, coverage


def content_coverage_self_test(config: Path, holder: Path) -> dict[str, bool]:
    """Plant one random fake token in a SQLite file, an ELF file, and a gzip file
    (types Gitleaks skips or unpacks) and require the scan to find each one."""
    root = holder / f"selftest-{secrets.token_hex(4)}"
    alphabet = string.ascii_letters + string.digits
    line = 'token = "ghp_' + "".join(secrets.choice(alphabet) for _ in range(36)) + '"\n'
    (root / "app/x").mkdir(parents=True)
    connection = sqlite3.connect(root / "app/x/data.sqlite")
    connection.execute("CREATE TABLE notes (body TEXT)")
    connection.execute("INSERT INTO notes VALUES (?)", (line,))
    connection.commit()
    connection.close()
    (root / "app/x/lib.so").write_bytes(
        b"\x7fELF\x02\x01\x01" + bytes(57) + line.encode() + bytes(64)
    )
    (root / "app/x/notes.gz").write_bytes(gzip.compress(line.encode()))
    del line
    findings, coverage = scan_with_full_coverage(root, config, holder)
    shutil.rmtree(root, ignore_errors=True)
    found = {str(finding["path"]).split("!")[0] for finding in findings}
    return {
        "sqlite": "app/x/data.sqlite" in found,
        "elf": "app/x/lib.so" in found,
        "gzip": "app/x/notes.gz" in found,
        "status_ok": coverage["status"] == "ok",
    }


_CORPUS: dict[Path, str | None] = {}


def public_corpus_text(root: Path = ROOT) -> str | None:
    """The pinned PEP corpus, from the generated cache archive, keeping only files
    whose bytes match the tracked manifest's per-file SHA-256. None if unavailable."""
    if root in _CORPUS:
        return _CORPUS[root]
    texts: list[str] = []
    try:
        manifest = json.loads((root / "data/corpus/manifest-v2.json").read_text(encoding="utf-8"))
        archive = root / "data/generated/cache" / f"peps-{manifest['commit']}.tar.gz"
        with tarfile.open(archive, "r:gz") as handle:
            for member in handle:
                match = re.match(r"^[^/]+/(peps/pep-\d{4}\.rst)$", member.name)
                entry = manifest["files"].get(match.group(1)) if match else None
                if not entry or not member.isreg():
                    continue
                data = handle.extractfile(member)
                content = data.read() if data else b""
                if hashlib.sha256(content).hexdigest() == entry["sha256"]:
                    texts.append(content.decode("utf-8"))
        verified = len(texts) == len(manifest["files"])
    except (OSError, KeyError, ValueError, tarfile.TarError):
        verified = False
    _CORPUS[root] = "\n".join(texts) if verified else None
    return _CORPUS[root]


def review_public_value(finding: dict[str, Any], corpus: str | None) -> bool:
    """A SQLite finding whose whole value is verbatim text of the verified corpus."""
    value = finding.get("_value")
    return bool(corpus and isinstance(value, str) and value.strip() and value in corpus)


def strip_private(findings: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{k: v for k, v in finding.items() if not k.startswith("_")} for finding in findings]


def venv_integrity(site: Path) -> dict[str, Any]:
    """Every installed file listed with a hash in a wheel RECORD has those bytes,
    and every other site-packages file is a compiled .pyc."""
    venv = site.parents[2]
    hashes: dict[Path, str] = {}
    for record in site.glob("*.dist-info/RECORD"):
        for line in record.read_text(encoding="utf-8", errors="replace").splitlines():
            parts = line.rsplit(",", 2)
            if len(parts) == 3 and parts[1].startswith("sha256="):
                hashes[(site / parts[0]).resolve()] = parts[1]
    missing: list[str] = []
    different: list[str] = []
    for path, expected in hashes.items():
        if not path.is_relative_to(venv.resolve()):
            different.append(str(path.name))
        elif not path.is_file():
            missing.append(path.relative_to(venv.resolve()).as_posix())
        elif record_hash(path) != expected:
            different.append(path.relative_to(venv.resolve()).as_posix())
    unlisted = [
        path.relative_to(site).as_posix()
        for path in site.rglob("*")
        if path.is_file()
        and path.resolve() not in hashes
        and not path.name.endswith(".pyc")
        and path.name != "RECORD"
    ]
    return {
        "files_with_record_hash": len(hashes),
        "missing": missing[:20],
        "different": different[:20],
        "unlisted_not_pyc": sorted(unlisted)[:50],
        "unlisted_not_pyc_count": len(unlisted),
        "intact": not missing and not different and not unlisted,
    }


def layer_scan(
    image: str,
    info: dict[str, Any],
    records: dict[str, str],
    config: Path,
    holder: Path,
    issues: list[str],
) -> dict[str, Any]:
    """Gitleaks over every layer, so a file hidden by a later layer is scanned too,
    with every file the default rules skip by name scanned again. Each finding must
    be in a base-image layer, or in an installed file whose bytes equal its wheel's
    RECORD hash (unmodified upstream package content)."""
    saved = save_layers(image, holder)
    if saved is None:
        issues.append("layers: docker save failed")
        return {}
    layer_files, stored_sizes = saved
    diff_ids = list((info.get("RootFS") or {}).get("Layers") or [])
    base_layers = base_layer_count(image, diff_ids)
    per_layer: list[dict[str, Any]] = []
    reviewed: list[dict[str, Any]] = []
    unexplained: list[dict[str, Any]] = []
    pending: list[dict[str, Any]] = []
    for index, layer in enumerate(layer_files):
        target = holder / f"layer-{index:02d}"
        try:
            with tarfile.open(layer) as archive:
                members = safe_extract(archive, target)
        except (tarfile.TarError, OSError) as error:
            issues.append(f"layers: layer {index} could not be read ({type(error).__name__})")
            continue
        # K17: a file a later layer deletes still ships in this layer, so the path
        # rules run on every layer, and a whiteout may not hide a forbidden path.
        layer_forbidden = forbidden_paths(members)
        hidden_forbidden = forbidden_paths(whiteout_targets(members))
        if layer_forbidden:
            issues.append(f"layers: layer {index} holds forbidden paths: {layer_forbidden[:5]}")
        if hidden_forbidden:
            issues.append(f"layers: layer {index} hides forbidden paths: {hidden_forbidden[:5]}")
        try:
            findings, coverage = scan_with_full_coverage(target, config, holder)
        except RuntimeError as error:
            issues.append(f"layers: layer {index}: {error}")
            continue
        if coverage["status"] != "ok":
            issues.append(f"layers: gitleaks on layer {index}: {coverage['status']}")
        origin = "base image" if index < base_layers else "this build"
        per_layer.append({"index": index, "origin": origin, "findings": len(findings), **coverage})
        for finding in findings:
            entry = {**finding, "layer": index, "origin": origin}
            if origin == "base image":
                entry["review"] = "official python:3.13-slim base layer"
                reviewed.append(entry)
                continue
            if finding.get("text_form") == "sqlite values" and review_public_value(
                finding, public_corpus_text()
            ):
                entry["review"] = "a stored value that is verbatim text of the pinned PEP corpus"
                reviewed.append(entry)
                continue
            # A finding inside an archive is named "file!member"; the file is reviewed.
            file_path = str(finding["path"]).split("!")[0]
            relative = file_path.removeprefix(VENV_SITE + "/")
            local = target / file_path
            expected = records.get(relative)
            source = pyc_source(file_path)
            source_hash = records.get(source.removeprefix(VENV_SITE + "/")) if source else None
            if (
                file_path.startswith(VENV_SITE + "/")
                and expected
                and local.is_file()
                and record_hash(local) == expected
            ):
                entry["review"] = "installed wheel file, identical to its RECORD hash"
                reviewed.append(entry)
            elif (
                source
                and source_hash
                and (target / source).is_file()
                and record_hash(target / source) == source_hash
            ):
                entry["source"] = source
                pending.append(entry)  # Recompiled inside the image below.
            else:
                unexplained.append(entry)
        shutil.rmtree(target, ignore_errors=True)
        layer.unlink(missing_ok=True)
    same = recompiled_in_image(image, sorted({entry["path"] for entry in pending}))
    for entry in pending:
        if same.get(entry["path"]):
            entry["review"] = (
                "compiled bytecode, byte-identical to compiling its RECORD-verified source "
                "in this image"
            )
            reviewed.append(entry)
        else:
            unexplained.append(entry)
    if unexplained:
        issues.append(f"layers: {len(unexplained)} findings outside reviewed upstream content")
    by_rule: dict[str, int] = {}
    for entry in reviewed:
        by_rule[entry["rule"]] = by_rule.get(entry["rule"], 0) + 1
    return {
        "count": len(layer_files),
        "base_layers": base_layers,
        "stored_bytes": sum(stored_sizes),
        "per_layer": per_layer,
        "reviewed_upstream_findings": len(reviewed),
        "reviewed_by_rule": by_rule,
        "reviewed_paths": sorted({entry["path"] for entry in reviewed}),
        "unexplained_findings": strip_private(unexplained),
    }


def pyc_source(path: str) -> str | None:
    """`pkg/__pycache__/name.cpython-313.pyc` -> `pkg/name.py`."""
    pure = PurePosixPath(path)
    if pure.suffix != ".pyc" or pure.parent.name != "__pycache__":
        return None
    return str(pure.parent.parent / (pure.name.split(".", 1)[0] + ".py"))


RECOMPILE = """
import json, marshal, pathlib, sys
same = {}
for name in sys.argv[1:]:
    pyc = pathlib.Path("/" + name)
    source = pyc.parent.parent / (pyc.name.split(".", 1)[0] + ".py")
    try:
        code = compile(source.read_bytes(), str(source), "exec", dont_inherit=True)
        same[name] = pyc.read_bytes()[16:] == marshal.dumps(code)
    except Exception:
        same[name] = False
print(json.dumps(same))
"""


def recompiled_in_image(image: str, paths: Sequence[str]) -> dict[str, bool]:
    """For each .pyc, whether its code (after the 16-byte header) equals compiling
    its source with the image's own interpreter, at the same path."""
    if not paths:
        return {}
    result = run(
        ["docker", "run", "--rm", "--network", "none", image, "python", "-c", RECOMPILE, *paths],
        timeout=300,
    )
    if result.returncode != 0:
        return {}
    data = json.loads(result.stdout.strip().splitlines()[-1])
    return {str(key): bool(value) for key, value in data.items()}


def base_inspect(root: Path = ROOT, platform: str | None = None) -> dict[str, Any]:
    """`docker image inspect` of the runtime stage's pinned base image, for the given
    platform: the tag names a multi-platform index, and without --platform Docker
    picks this machine's platform, so an amd64 image's base layers would not match
    (found by the first amd64 image check). Retried, as a busy daemon can fail."""
    dockerfile = (root / "Dockerfile").read_text(encoding="utf-8")
    bases = [s.value.split()[0] for s in parse_dockerfile(dockerfile) if s.keyword == "FROM"]
    if not bases:
        return {}
    # "name:tag@digest" stops resolving while another pull moves the tag locally;
    # "name@digest" names the same pinned content.
    references = [bases[-1]]
    if "@" in bases[-1] and ":" in bases[-1].split("@")[0]:
        references.append(bases[-1].split(":")[0] + "@" + bases[-1].split("@")[1])
    platform_args = ["--platform", platform] if platform else []
    for _ in range(3):
        for reference in references:
            base = docker_json(["docker", "image", "inspect", *platform_args, reference])
            # When the requested platform's content is not in the local store, Docker
            # can return another platform's image instead of failing: never use it.
            if base and (not platform or platform.split("/")[1] == base[0].get("Architecture")):
                return dict(base[0])
        time.sleep(2)
    return {}


def base_config(root: Path = ROOT, platform: str | None = None) -> dict[str, Any]:
    return dict(base_inspect(root, platform).get("Config") or {})


def base_layer_count(image: str, diff_ids: list[str]) -> int:
    """How many leading layers come from the pinned base image of the image's
    own platform."""
    platform = image_platform(image)
    base_ids = list((base_inspect(ROOT, platform).get("RootFS") or {}).get("Layers") or [])
    count = 0
    for mine, theirs in zip(diff_ids, base_ids, strict=False):
        if mine != theirs:
            break
        count += 1
    return count


# ------------------------------------------------------------- run (T-CON-02)


@dataclass
class Scenario:
    name: str
    purpose: str
    docker_args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    expect_index: str = "writable"  # writable | copy | degraded
    expect_tavily: str | None = None  # failed | not_configured | None (not checked)
    network: bool = True
    open_stream_at_stop: bool = False
    needs_env_file: bool = False
    port: int = CONTAINER_PORT  # the PORT the container is given (K21)
    sigterm_at_start: float | None = None  # seconds after `docker run` (K1)

    @property
    def expect_probe(self) -> bool:
        """With an OpenAI key the warm-up builds the retriever, opens the index, and
        runs one nearest-neighbour query with a stored vector (no network call)."""
        return "OPENAI_API_KEY" in self.env or self.needs_env_file


def scenarios(sentinel: str) -> dict[str, Scenario]:
    """The A1-lesson cases (ADR 0051): each must start and answer /health 200."""
    tmpfs = "/tmp:rw,size=1g,mode=1777"
    # A sentinel OpenAI key aimed at a closed local port: the warm-up opens the
    # index and runs its probe query, and no request reaches a real provider.
    offline_openai = {"OPENAI_API_KEY": sentinel, "OPENAI_BASE_URL": "http://127.0.0.1:9/v1"}
    return {
        "no-keys": Scenario(
            "no-keys",
            "No credentials at all: starts, /health 200 degraded, index used in place.",
            expect_tavily="not_configured",
        ),
        "read-only": Scenario(
            "read-only",
            "Read-only root filesystem (index read-only too) with a tmpfs /tmp: the index "
            "is opened, and its probe query runs, through a temporary copy. The OpenAI key "
            "is a sentinel aimed at a closed local port.",
            docker_args=["--read-only", "--tmpfs", tmpfs],
            env=dict(offline_openai),
            expect_index="copy",
        ),
        "read-only-no-tmp": Scenario(
            "read-only-no-tmp",
            "Read-only root filesystem and no writable /tmp: the index degrades; the app "
            "still starts and answers. The OpenAI key is a sentinel aimed at a closed "
            "local port, so the warm-up tries to open the index.",
            docker_args=["--read-only"],
            env=dict(offline_openai),
            expect_index="degraded",
        ),
        "tavily-unreachable": Scenario(
            "tavily-unreachable",
            "A Tavily key (sentinel) with an unreachable MCP endpoint (closed local port).",
            env={"TAVILY_API_KEY": sentinel, "TAVILY_MCP_URL": "http://127.0.0.1:9/mcp/"},
            expect_tavily="failed",
        ),
        "no-network": Scenario(
            "no-network",
            "No network at all (--network none), sentinel keys for every provider and "
            "Tavily: startup makes no network call that can stop the app.",
            docker_args=["--network", "none"],
            env={
                "OPENAI_API_KEY": sentinel,
                "ANTHROPIC_API_KEY": sentinel,
                "GOOGLE_API_KEY": sentinel,
                "TAVILY_API_KEY": sentinel,
            },
            expect_tavily="failed",
            network=False,
        ),
        "port-9090": Scenario(
            "port-9090",
            "Cloud Run's PORT set to 9090: the app must answer on 9090 and not listen on "
            "8080 (K21).",
            env={"PORT": "9090"},
            port=9090,
        ),
        "sigterm-during-startup": Scenario(
            "sigterm-during-startup",
            "SIGTERM 0.3 s after start, while uvicorn still imports the app and has no "
            "handler yet: tini passes it on, so the container must stop at once (K1).",
            sigterm_at_start=0.3,
        ),
        "stream-at-sigterm": Scenario(
            "stream-at-sigterm",
            "SIGTERM while a chat stream is open: a provider stand-in (a local socket that "
            "accepts and never answers) holds the turn; shutdown must finish, with the "
            "lifespan cleanup, before Cloud Run's SIGKILL, and the client must get an error "
            "frame and done (strict: fails until M6's fix for K8 lands).",
            env={"OPENAI_API_KEY": sentinel},
            open_stream_at_stop=True,
        ),
        "keys": Scenario(
            "keys",
            "Named credentials through --env-file (never read by this script). Startup "
            "runs Tavily tool discovery (tools/list) with the real key, and every provider, "
            "Tavily, and credential must be ok (K27); chat turns run only with "
            "--paid-turns, from the turn set, compared with the native results (K29).",
            needs_env_file=True,
        ),
    }


def parse_memory(text: str) -> float | None:
    """`docker stats` MemUsage ("512.3MiB / 1GiB") -> MiB used."""
    match = re.match(r"\s*([0-9.]+)\s*([KMGT]?i?B)", text)
    if not match:
        return None
    value, unit = float(match.group(1)), match.group(2)
    scale = {
        "B": 1 / 1048576,
        "KiB": 1 / 1024,
        "kB": 1 / 1024,
        "MiB": 1,
        "MB": 1,
        "GiB": 1024,
        "GB": 1024,
        "TiB": 1048576,
    }
    return round(value * scale.get(unit, 1), 1)


def memory_mib(name: str) -> float | None:
    stats = run(["docker", "stats", "--no-stream", "--format", "{{.MemUsage}}", name], timeout=60)
    return parse_memory(stats.stdout) if stats.returncode == 0 else None


def parse_sse(lines: Iterable[str]) -> list[tuple[str, str]]:
    """SSE lines -> (event, data) frames; comment lines (keep-alives) are skipped."""
    frames: list[tuple[str, str]] = []
    event, data = "message", list[str]()
    for line in lines:
        if line == "":
            if data:
                frames.append((event, "\n".join(data)))
            event, data = "message", []
        elif line.startswith(":"):
            continue
        elif line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            data.append(line[5:].removeprefix(" "))
    if data:
        frames.append((event, "\n".join(data)))
    return frames


def summarize_health(payload: dict[str, Any]) -> dict[str, Any]:
    """Statuses and the warm-up checks only (no details that could carry values)."""
    components = payload.get("components") or {}
    summary: dict[str, Any] = {
        "status": payload.get("status"),
        "warmup": {
            key: value
            for key, value in (payload.get("warmup") or {}).items()
            if isinstance(value, str)
        },
        "components": {
            name: part.get("status") for name, part in components.items() if isinstance(part, dict)
        },
    }
    index = components.get("vector_index") or {}
    summary["vector_index"] = {
        "status": index.get("status"),
        "read_only_copy": bool(index.get("read_only_copy")),
        "warmup_check": index.get("warmup_check"),
    }
    tavily = components.get("tavily_mcp") or {}
    summary["tavily_mcp"] = {"status": tavily.get("status"), "state": tavily.get("state")}
    credentials = (components.get("configuration") or {}).get("credentials")
    if isinstance(credentials, dict):
        summary["credentials_configured"] = credentials
    return summary


class Http:
    """Requests to the container, from the host or through `docker exec`."""

    def __init__(self, base: str | None, container: str, port: int = CONTAINER_PORT) -> None:
        self.base = base
        self.container = container
        self.port = port

    def get(self, path: str, method: str = "GET") -> tuple[int, dict[str, str], bytes]:
        if self.base is None:
            return self._exec(path, method)
        request = urllib.request.Request(self.base + path, method=method)
        try:
            with urllib.request.urlopen(request, timeout=10) as response:  # noqa: S310
                return response.status, dict(response.headers), response.read()
        except urllib.error.HTTPError as error:
            return error.code, dict(error.headers), error.read()
        except (urllib.error.URLError, OSError):
            return 0, {}, b""

    def _exec(self, path: str, method: str) -> tuple[int, dict[str, str], bytes]:
        code = (
            "import json,sys,urllib.request\n"
            f"r=urllib.request.Request('http://127.0.0.1:{self.port}'+sys.argv[1],"
            "method=sys.argv[2])\n"
            "try:\n"
            " x=urllib.request.urlopen(r,timeout=10); s=x.status; b=x.read(); h=dict(x.headers)\n"
            "except urllib.error.HTTPError as e:\n"
            " s=e.code; b=e.read(); h=dict(e.headers)\n"
            "print(json.dumps({'s':s,'h':h,'b':b.decode('utf-8','replace')}))\n"
        )
        result = run(
            ["docker", "exec", self.container, "python", "-c", code, path, method], timeout=30
        )
        if result.returncode != 0:
            return 0, {}, b""
        data = json.loads(result.stdout)
        return int(data["s"]), dict(data["h"]), str(data["b"]).encode()


def stream_chat(
    host: str,
    port: int,
    session_id: str,
    on_frame: Callable[[str], None] | None = None,
    *,
    query: str = CHAT_QUERY,
    timeout: float = 90,
) -> dict[str, Any]:
    """POST /api/chat and read the SSE stream to its end (bounded)."""
    started = time.monotonic()
    body = json.dumps({"query": query, "session_id": session_id})
    connection = http.client.HTTPConnection(host, port, timeout=timeout)
    lines: list[str] = []
    first_frame: float | None = None
    try:
        connection.request("POST", "/api/chat", body, {"Content-Type": "application/json"})
        response = connection.getresponse()
        headers = {key.lower(): value for key, value in response.getheaders()}
        while True:
            raw = response.readline()
            if not raw:
                break
            line = raw.decode("utf-8", "replace").rstrip("\r\n")
            lines.append(line)
            if line.startswith("event:"):
                if first_frame is None:
                    first_frame = time.monotonic() - started
                if on_frame is not None:
                    on_frame(line[6:].strip())
        status = response.status
    except (OSError, http.client.HTTPException) as error:
        return {"status": 0, "error": type(error).__name__, "raw": "\n".join(lines)}
    finally:
        connection.close()
    return {
        "status": status,
        "headers": headers,
        "raw": "\n".join(lines),
        "frames": parse_sse(lines),
        "first_frame_seconds": round(first_frame, 3) if first_frame is not None else None,
        "seconds": round(time.monotonic() - started, 3),
    }


EXEC_CHAT = """
import http.client, json, sys, time
request = json.load(sys.stdin)
started = time.monotonic()
lines, first, status, headers = [], None, 0, {}
try:
    connection = http.client.HTTPConnection(
        "127.0.0.1", request["port"], timeout=request["timeout"])
    connection.request("POST", "/api/chat", json.dumps({"query": request["query"],
        "session_id": request["session_id"]}), {"Content-Type": "application/json"})
    response = connection.getresponse()
    status, headers = response.status, {k.lower(): v for k, v in response.getheaders()}
    while True:
        raw = response.readline()
        if not raw:
            break
        line = raw.decode("utf-8", "replace").rstrip("\\r\\n")
        lines.append(line)
        if line.startswith("event:") and first is None:
            first = time.monotonic() - started
except Exception as error:
    headers["x-client-error"] = type(error).__name__
print(json.dumps({"status": status, "headers": headers, "lines": lines, "first": first,
    "seconds": time.monotonic() - started}))
"""


def stream_chat_exec(
    container: str, port: int, session_id: str, *, query: str = CHAT_QUERY, timeout: float = 90
) -> dict[str, Any]:
    """The same turn sent from inside the container (for --network none, K10)."""
    request = {"port": port, "session_id": session_id, "query": query, "timeout": timeout}
    result = run(
        ["docker", "exec", "-i", container, "python", "-c", EXEC_CHAT],
        input_text=json.dumps(request),
        timeout=timeout + 30,
    )
    try:
        data = json.loads(result.stdout.strip().splitlines()[-1])
    except (IndexError, json.JSONDecodeError):
        return {"status": 0, "error": "exec failed", "raw": ""}
    lines = [str(line) for line in data.get("lines") or []]
    first = data.get("first")
    return {
        "status": int(data.get("status") or 0),
        "headers": dict(data.get("headers") or {}),
        "raw": "\n".join(lines),
        "frames": parse_sse(lines),
        "first_frame_seconds": round(first, 3) if isinstance(first, float) else None,
        "seconds": round(float(data.get("seconds") or 0.0), 3),
    }


def turn_facts(frames: Sequence[tuple[str, str]]) -> dict[str, Any]:
    """What a turn did, read from its frames: agents, companies, tools, citation
    kinds, memory read, answer status, and LLM cost from the llm_call events."""
    tools: list[str] = []
    citation_kinds: set[str] = set()
    state_load: int | None = None
    cost = 0.0
    summary: dict[str, Any] = {}
    done: dict[str, Any] = {}
    tokens = 0
    for event, data in frames:
        try:
            payload = json.loads(data)
        except json.JSONDecodeError:
            continue
        if not isinstance(payload, dict):
            continue
        if event == "token":
            tokens += 1
        elif event == "citation":
            marker = str(payload.get("marker") or "")
            if marker[:1] in {"S", "W"}:
                citation_kinds.add("chunk" if marker.startswith("S") else "web")
            else:
                citation_kinds.add("chunk" if payload.get("chunk_id") else "web")
        elif event == "trace":
            kind = payload.get("type")
            if kind in {"tool_call", "rag_retrieval", "mcp_tool_call"} and payload.get("tool"):
                tools.append(str(payload["tool"]))
            elif kind == "llm_call":
                cost += float(payload.get("total_cost_usd") or 0.0)
            elif kind == "state_load":
                count = payload.get("message_count", payload.get("messages"))
                state_load = int(count) if isinstance(count, int) else state_load
        elif event == "done":
            done = payload
            summary = payload.get("summary") or {}
    return {
        "agents": [str(a) for a in summary.get("agents") or []],
        "companies": sorted(str(c) for c in summary.get("companies") or []),
        "tools": sorted(set(tools)),
        "citation_kinds": sorted(citation_kinds),
        "state_load_messages": state_load,
        "done_status": done.get("status"),
        "answer_status": done.get("answer_status"),
        "token_frames": tokens,
        "llm_cost_usd": round(cost, 6),
    }


def summarize_stream(result: dict[str, Any]) -> dict[str, Any]:
    frames: list[tuple[str, str]] = result.get("frames") or []
    events = [event for event, _ in frames]
    errors: list[str] = []
    trace_types: list[str] = []
    done_status = None
    for event, data in frames:
        try:
            payload = json.loads(data)
        except json.JSONDecodeError:
            continue
        if event == "error" and isinstance(payload, dict):
            errors.append(str(payload.get("code") or payload.get("error") or "error"))
        if event == "trace" and isinstance(payload, dict):
            trace_types.append(str(payload.get("type")))
        if event == "done" and isinstance(payload, dict):
            done_status = payload.get("status")
    headers = result.get("headers") or {}
    counts: dict[str, int] = {}
    for event in events:
        counts[event] = counts.get(event, 0) + 1
    return {
        "http_status": result.get("status"),
        "content_type": headers.get("content-type"),
        "cache_control": headers.get("cache-control"),
        "x_accel_buffering": headers.get("x-accel-buffering"),
        "frame_counts": counts,
        "last_frame": events[-1] if events else None,
        "done_status": done_status,
        "error_codes": errors,
        "trace_types": sorted(set(trace_types)),
        "first_frame_seconds": result.get("first_frame_seconds"),
        "seconds": result.get("seconds"),
    }


def scan_text(text: str, config: Path) -> int | None:
    """Gitleaks findings in a text (count only), read from stdin."""
    if shutil.which("gitleaks") is None:
        return None
    with tempfile.TemporaryDirectory(prefix="a2-m7-logscan-") as holder:
        report = Path(holder) / "report.json"
        result = run(
            [
                "gitleaks",
                "stdin",
                "--config",
                str(config),
                "--redact=100",
                "--no-banner",
                "--log-level",
                "error",
                "--report-format",
                "json",
                "--report-path",
                str(report),
                "--exit-code",
                "0",
            ],
            input_text=text,
            timeout=120,
        )
        if result.returncode != 0 or not report.is_file():
            return None
        return len(json.loads(report.read_text(encoding="utf-8") or "[]"))


TARPIT = (
    "import socket\n"
    "s=socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)\n"
    "s.bind(('0.0.0.0', 8000)); s.listen(16); held=[]\n"
    "while True:\n"
    "    c,_=s.accept(); held.append(c)\n"
)


def wait_health(http: Http, deadline: float) -> tuple[float | None, int]:
    started = time.monotonic()
    last = 0
    while time.monotonic() - started < deadline:
        status, _, _ = http.get("/health")
        last = status
        if status == 200:
            return time.monotonic() - started, status
        time.sleep(0.1)
    return None, last


def image_id(image: str) -> str | None:
    result = run(["docker", "image", "inspect", "--format", "{{.Id}}", image], timeout=60)
    if result.returncode != 0:
        return None
    return result.stdout.strip() or None


def guard_report(report: dict[str, Any], findings: int | None) -> dict[str, Any]:
    """Attach the report's own Gitleaks count; a report with a finding keeps only
    the fields that say why, so a value it may hold is never written."""
    report = {**report, "report_gitleaks_findings": findings}
    if findings is None:
        report["issues"] = [*report["issues"], "the report could not be scanned"]
        report["passed"] = False
    elif findings:
        report["issues"] = [*report["issues"], "gitleaks found a secret pattern in this report"]
        report["passed"] = False
        report = {key: report[key] for key in ("scenario", "image", "passed", "issues")}
    return report


def image_env_names(image: str) -> list[str]:
    """Names (never values) of the variables baked into the image."""
    env = docker_json(["docker", "image", "inspect", "--format", "{{json .Config.Env}}", image])
    return sorted(str(item).split("=", 1)[0] for item in env or [])


TAVILY_LEAK = re.compile(
    r"tvly-[A-Za-z0-9_-]{16,}|tavilyApiKey=(?![*<%]|REDACTED|redacted)[^&\s\"'<>]{8,}"
)
# Runs inside a throwaway container started with the same --env-file, so the key
# values never enter this script: it reads the captured texts on stdin and prints
# one boolean per credential-like variable name (K14/K20).
VALUE_CHECK = """
import json, os, sys, urllib.parse
texts = json.load(sys.stdin)
skip = set(sys.argv[1:])
words = ("KEY", "TOKEN", "SECRET", "PASSWORD", "CREDENTIAL")
found = {}
for name in sorted(os.environ):
    if name in skip or not any(word in name.upper() for word in words):
        continue
    value = os.environ.get(name) or ""
    if len(value) < 8:
        found[name] = None
        continue
    forms = {value, urllib.parse.quote(value, safe=""), urllib.parse.quote_plus(value)}
    found[name] = any(form in text for form in forms for text in texts)
print(json.dumps(found))
"""


def value_check(
    image: str, env_file: str, texts: Sequence[str], skip: Sequence[str]
) -> dict[str, bool | None] | None:
    """Per credential variable of the env file: does its real value (raw or URL
    encoded) occur in any captured text? Values stay inside the helper container."""
    result = run(
        [
            "docker",
            "run",
            "--rm",
            "-i",
            "--network",
            "none",
            "--env-file",
            env_file,
            "--entrypoint",
            "python",
            image,
            "-c",
            VALUE_CHECK,
            *skip,
        ],
        input_text=json.dumps(list(texts)),
        timeout=300,
    )
    if result.returncode != 0:
        return None
    try:
        data = json.loads(result.stdout.strip().splitlines()[-1])
    except (IndexError, json.JSONDecodeError):
        return None
    return {str(key): (None if value is None else bool(value)) for key, value in data.items()}


def leak_checks(
    texts: Sequence[str],
    *,
    image: str,
    env_file: str | None,
    sentinel: str | None,
    skip_names: Sequence[str],
    root: Path,
) -> tuple[dict[str, Any], list[str]]:
    """Every captured text (logs, /health, SSE frames, page and chunk bodies, image
    and container metadata) is checked four ways; a check that cannot run fails."""
    issues: list[str] = []
    joined = "\n".join(texts)
    findings = scan_text(joined, root / ".gitleaks.toml")
    tavily = sum(len(TAVILY_LEAK.findall(text)) for text in texts)
    report: dict[str, Any] = {
        "texts": len(texts),
        "characters": len(joined),
        "gitleaks_findings": findings,
        "tavily_pattern_matches": tavily,
        "sentinel_seen": (sentinel in joined) if sentinel else None,
    }
    if findings is None:
        issues.append("leak check: the Gitleaks scan could not run")
    elif findings:
        issues.append("leak check: Gitleaks found a secret pattern in the captured output")
    if tavily:
        issues.append("leak check: a Tavily key pattern appears in the captured output")
    if report["sentinel_seen"]:
        issues.append("leak check: the sentinel key appeared in a log, /health, or a frame")
    if env_file:
        values = value_check(image, env_file, texts, skip_names)
        report["real_values_found"] = values
        if values is None:
            issues.append("leak check: the real-value check could not run")
        elif any(values.values()):
            names = ", ".join(name for name, hit in values.items() if hit)
            issues.append(f"leak check: a real credential value appears in the output ({names})")
        elif not any(value is False for value in values.values()):
            issues.append("leak check: the env file set no credential to check")
    return report, issues


def keyed_health_issues(health: dict[str, Any]) -> list[str]:
    """With named credentials the app must be fully up (K27): every provider and
    credential configured, providers ok, Tavily discovered, the index probed."""
    issues: list[str] = []
    credentials = health.get("credentials_configured") or {}
    missing = sorted(name for name, configured in credentials.items() if not configured)
    if not credentials or missing:
        issues.append(f"keys: credentials not configured: {', '.join(missing) or 'none read'}")
    components = health.get("components") or {}
    for name in ("providers", "tavily_mcp", "vector_index", "metadata_db"):
        if components.get(name) != "ok":
            issues.append(f"keys: {name} is {components.get(name)}, not ok")
    if not str((health.get("warmup") or {}).get("tavily_mcp", "")).startswith("ok"):
        issues.append("keys: Tavily tool discovery did not succeed")
    if health.get("status") != "ok":
        issues.append(f"keys: /health status is {health.get('status')}, not ok")
    return issues


def load_turn_set(path: Path, root: Path = ROOT) -> dict[str, Any]:
    """The turn set for keyed run B, checked against the native evidence it cites."""
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    native = data["native_evidence"]
    evidence = root / native["path"]
    if not evidence.is_file() or sha256_file(evidence) != native["sha256"]:
        raise ValueError("the turn set's native evidence is missing or changed")
    if not data.get("turns"):
        raise ValueError("the turn set has no turns")
    return data


def turn_estimate(spec: dict[str, Any]) -> float:
    """A turn's spend estimate: twice its native cost, at least USD 0.05."""
    return max(2 * float((spec.get("native") or {}).get("llm_cost_usd") or 0.0), 0.05)


def answer_text(frames: Sequence[tuple[str, str]]) -> str:
    parts: list[str] = []
    for event, data in frames:
        if event == "token":
            try:
                payload = json.loads(data)
            except json.JSONDecodeError:
                continue
            if isinstance(payload, dict):
                if payload.get("reset"):
                    parts = []  # A fallback restarted the answer.
                parts.append(str(payload.get("text", "")))
    return "".join(parts)


def turn_issues(
    spec: dict[str, Any], summary: dict[str, Any], facts: dict[str, Any], answer: str
) -> list[str]:
    """A keyed turn must answer for real, and do what the native run's criteria
    required of it (K27, K29)."""
    issues = stream_issues(summary, expect_error=False)
    expect = spec.get("expect") or {}
    if summary.get("error_codes"):
        issues.append(f"error frames: {', '.join(summary['error_codes'])}")
    if facts.get("done_status") != "completed":
        issues.append(f"done status is {facts.get('done_status')}, not completed")
    if int(facts.get("token_frames") or 0) < 1:
        issues.append("no token frame")
    allowed = expect.get("answer_status_any") or ["answered", "partial"]
    if facts.get("answer_status") not in allowed:
        issues.append(f"answer status is {facts.get('answer_status')}")
    tools = set(facts.get("tools") or [])
    if expect.get("tools_any") and not tools & set(expect["tools_any"]):
        issues.append(f"none of the tools {expect['tools_any']} was used")
    for tool in expect.get("tools_all") or []:
        if tool not in tools:
            issues.append(f"the tool {tool} was not used")
    if expect.get("agents_any") and not set(facts.get("agents") or []) & set(expect["agents_any"]):
        issues.append(f"none of the agents {expect['agents_any']} answered")
    for kind in expect.get("citation_kinds") or []:
        if kind not in (facts.get("citation_kinds") or []):
            issues.append(f"no {kind} citation")
    loaded = facts.get("state_load_messages")
    if "state_load_min" in expect and (loaded is None or loaded < expect["state_load_min"]):
        issues.append(
            f"memory held {loaded} messages, expected at least {expect['state_load_min']}"
        )
    if "state_load_max" in expect and (loaded is None or loaded > expect["state_load_max"]):
        issues.append(f"memory held {loaded} messages, expected at most {expect['state_load_max']}")
    lowered = answer.lower()
    for text in expect.get("answer_excludes") or []:
        if text.lower() in lowered:
            issues.append("the answer repeats text it must not know")
    return issues


def last_sleep_entry() -> str | None:
    out = run(["pmset", "-g", "log"], timeout=120).stdout
    entries = [line for line in out.splitlines() if "Entering Sleep" in line]
    return entries[-1][:25] if entries else None


# Owner decision 2026-10-28T03:00:29Z: run B may run on battery; below this no new
# turn starts, and before the run the battery must be estimated to last it.
BATTERY_FLOOR_PERCENT = 20
MINUTES_PER_TURN = 2  # A conservative run length: the native turns took under 1 min.


def parse_battery(text: str) -> dict[str, Any]:
    """`pmset -g batt`: the power source, the charge, and macOS's estimate of the
    minutes left on battery (None when it has no estimate)."""
    percent = re.search(r"(\d+)%", text)
    remaining = re.search(r"(\d+):(\d{2}) remaining", text)
    return {
        "ac_power": "'AC Power'" in text,
        "percent": int(percent.group(1)) if percent else None,
        "minutes_left": int(remaining.group(1)) * 60 + int(remaining.group(2))
        if remaining
        else None,
    }


def battery_plan(battery: dict[str, Any], turns: int) -> tuple[bool, str]:
    """Whether the battery is estimated to last the whole run (with a factor of 2)."""
    if battery["ac_power"]:
        return True, "on AC power"
    needed = turns * MINUTES_PER_TURN
    percent, left = battery.get("percent"), battery.get("minutes_left")
    if percent is None or left is None:
        return False, "on battery with no estimate of the time left: ask the owner"
    if percent < BATTERY_FLOOR_PERCENT:
        return False, f"battery at {percent}%, below the {BATTERY_FLOOR_PERCENT}% floor"
    if left < 2 * needed:
        return False, f"about {left} min left, the run needs up to {needed} min: ask the owner"
    return True, f"battery at {percent}%, about {left} min left, run needs up to {needed} min"


def sleep_guard(baseline: str | None, root: Path) -> dict[str, Any]:
    """The owner's per-turn conditions for paid runs: AC power or at least 20 percent
    battery, displays online, a 'caffeinate -dimsu' process, lid closing not sleeping
    (or the lid open), no new sleep entry since the baseline, and no uncommitted
    change to a tracked file."""
    clamshell = run(["ioreg", "-r", "-k", "AppleClamshellCausesSleep"]).stdout
    battery = parse_battery(run(["pmset", "-g", "batt"]).stdout)
    guard = {
        "power_ok": battery["ac_power"]
        or (battery["percent"] is not None and battery["percent"] >= BATTERY_FLOOR_PERCENT),
        "caffeinate": run(["pgrep", "-fx", "caffeinate -dimsu"]).returncode == 0,
        "displays_online": run(["system_profiler", "SPDisplaysDataType"], timeout=120).stdout.count(
            "Online: Yes"
        ),
        "clamshell_ok": '"AppleClamshellCausesSleep" = No' in clamshell
        or '"AppleClamshellState" = No' in clamshell,
        "no_new_sleep": last_sleep_entry() == baseline,
        "tracked_tree_clean": not run(
            ["git", "-C", str(root), "status", "--porcelain", "--untracked-files=no"]
        ).stdout.strip(),
    }
    guard["ok"] = all(bool(value) for value in guard.values())
    guard["battery"] = battery
    return guard


def run_turn_set(
    name: str,
    port: int,
    turn_set: dict[str, Any],
    paid_turns: int,
    cap_usd: float,
    use_guard: bool,
    root: Path,
    issues: list[str],
    texts: list[str],
) -> dict[str, Any]:
    """Keyed run B: the turns in order (sessions as the set defines them), each one
    only if spend so far plus its estimate stays within the cap and the guard holds;
    stop at the first failure (owner decision 2026-10-27T23:33:27Z, question 4)."""
    sessions: dict[str, str] = {}
    spent = 0.0
    baseline = last_sleep_entry() if use_guard else None
    records: list[dict[str, Any]] = []
    peaks: list[float] = []
    stopped = None
    plan: tuple[bool, str] | None = None
    if use_guard:
        plan = battery_plan(parse_battery(run(["pmset", "-g", "batt"]).stdout), paid_turns)
        if not plan[0]:
            stopped = f"before turn 1: {plan[1]}"
    for spec in turn_set["turns"][:paid_turns] if not stopped else []:
        estimate = turn_estimate(spec)
        if spent + estimate > cap_usd:
            stopped = f"turn {spec['turn']}: spend {spent:.4f} + estimate {estimate:.4f} > cap"
            break
        guard = sleep_guard(baseline, root) if use_guard else None
        if guard is not None and not guard["ok"]:
            stopped = f"turn {spec['turn']}: the per-turn guard failed"
            records.append({"turn": spec["turn"], "guard": guard})
            break
        session = sessions.setdefault(str(spec["session"]), f"m7-b-{secrets.token_hex(6)}")
        sampler = MemorySampler(name)
        sampler.start()
        chat = stream_chat("127.0.0.1", port, session, query=spec["query"], timeout=330)
        peaks.append(sampler.stop())
        texts.append(str(chat.get("raw", "")))
        summary = summarize_stream(chat)
        facts = turn_facts(chat.get("frames") or [])
        spent += float(facts["llm_cost_usd"])
        problems = turn_issues(spec, summary, facts, answer_text(chat.get("frames") or []))
        records.append(
            {
                "turn": spec["turn"],
                "query": spec["query"],
                "guard": guard,
                "estimate_usd": round(estimate, 4),
                "container": {
                    **facts,
                    "first_frame_seconds": summary.get("first_frame_seconds"),
                    "seconds": summary.get("seconds"),
                },
                "native": spec.get("native"),
                "issues": problems,
            }
        )
        if problems:
            stopped = f"turn {spec['turn']} failed"
            issues.extend(f"turn {spec['turn']}: {problem}" for problem in problems)
            break
    if stopped:
        issues.append(f"run B stopped: {stopped}")
    native_companies = set(turn_set.get("native_companies") or [])
    companies = {
        company
        for record in records
        for company in (record.get("container") or {}).get("companies") or []
    }
    if len(records) == len(turn_set["turns"]) and not native_companies <= companies:
        issues.append(
            f"companies answered {sorted(companies)}; the native run had {sorted(native_companies)}"
        )
    return {
        "battery_plan": plan[1] if plan else None,
        "turns_planned": paid_turns,
        "turns_run": len([r for r in records if "container" in r]),
        "spent_usd": round(spent, 6),
        "cap_usd": cap_usd,
        "stopped": stopped,
        "companies": sorted(companies),
        "memory_turn_peak_mib": max(peaks) if peaks else None,
        "turns": records,
    }


def run_startup_sigterm(
    image: str, scenario: Scenario, name: str
) -> tuple[dict[str, Any], list[str]]:
    """SIGTERM shortly after start (K1): the container must stop at once, cleanly."""
    issues: list[str] = []
    started = run(
        [
            "docker",
            "run",
            "-d",
            "--name",
            name,
            "--memory",
            MEMORY_LIMIT,
            "--memory-swap",
            MEMORY_LIMIT,
            "--cpus",
            CPU_LIMIT,
            *scenario.docker_args,
            image,
        ],
        timeout=120,
    )
    if started.returncode != 0:
        return {}, ["docker run failed"]
    time.sleep(float(scenario.sigterm_at_start or 0.0))
    sent = time.monotonic()
    run(["docker", "kill", "--signal", "TERM", name], timeout=60)
    run(["docker", "wait", name], timeout=30)
    seconds = round(time.monotonic() - sent, 3)
    state = docker_json(["docker", "inspect", "--format", "{{json .State}}", name])
    detail = state if isinstance(state, dict) else {}
    outcome = {
        "sigterm_after_seconds": scenario.sigterm_at_start,
        "stopped_after_seconds": seconds,
        "exit_code": detail.get("ExitCode"),
        "oom_killed": detail.get("OOMKilled"),
        "running": detail.get("Running"),
    }
    if detail.get("Running") or seconds >= 3:
        issues.append("the container did not stop promptly after a SIGTERM during startup")
    if outcome["exit_code"] != 0:
        issues.append(f"the container exited with {outcome['exit_code']}")
    return outcome, issues


def container_metadata(name: str) -> str:
    """The container's state, command, labels, ports, and mounts. Its Config.Env
    is left out: it is the run-time input itself (the env file's values)."""
    fmt = (
        "{{json .State}}{{json .Config.Cmd}}{{json .Config.Entrypoint}}"
        "{{json .Config.Labels}}{{json .HostConfig.PortBindings}}{{json .Mounts}}"
    )
    return run(["docker", "inspect", "--format", fmt, name], timeout=60).stdout


def writable_layer_mib(name: str) -> float | None:
    result = run(["docker", "inspect", "--size", "--format", "{{.SizeRw}}", name], timeout=120)
    try:
        return round(int(result.stdout.strip()) / 1048576, 1)
    except ValueError:
        return None


def run_scenario(
    image: str,
    scenario: Scenario,
    sentinel: str,
    *,
    env_file: str | None = None,
    paid_turns: int = 0,
    turn_set: dict[str, Any] | None = None,
    cap_usd: float = 0.60,
    use_guard: bool = True,
    root: Path = ROOT,
) -> dict[str, Any]:
    issues: list[str] = []
    suffix = secrets.token_hex(3)
    name = f"a2-m7-{scenario.name}-{suffix}"
    network = f"a2-m7-net-{suffix}"
    tarpit = f"a2-m7-tarpit-{suffix}"
    result: dict[str, Any] = {
        "scenario": scenario.name,
        "purpose": scenario.purpose,
        "image": image,
        "limits": {"memory": MEMORY_LIMIT, "cpus": CPU_LIMIT},
        "docker_args": scenario.docker_args,
        "env_names": sorted(scenario.env),
        "env_file_passed": bool(env_file),
    }
    if scenario.needs_env_file and not env_file:
        return {**result, "passed": False, "issues": ["this scenario needs --env-file"]}
    if paid_turns and scenario.name != "keys":
        return {**result, "passed": False, "issues": ["--paid-turns applies only to keys"]}
    if paid_turns and not turn_set:
        return {**result, "passed": False, "issues": ["--paid-turns needs a turn set"]}
    result["image_id"] = image_id(image)
    result["platform"] = image_platform(image)
    result["image_env_names"] = image_env_names(image)
    sentinel_used = any(value == sentinel for value in scenario.env.values())
    texts: list[str] = []
    try:
        if scenario.sigterm_at_start is not None:
            outcome, startup_issues = run_startup_sigterm(image, scenario, name)
            result["startup_sigterm"] = outcome
            issues += startup_issues
            logs = run(["docker", "logs", name], timeout=60)
            log_text = logs.stdout + logs.stderr
            texts.append(log_text)
            issues += log_issues(log_text, result, require_shutdown=False)
            return finish_report(
                result, issues, texts, image, name, None, sentinel_used, sentinel, root
            )
        command = [
            "docker",
            "run",
            "-d",
            "--name",
            name,
            "--memory",
            MEMORY_LIMIT,
            "--memory-swap",
            MEMORY_LIMIT,
            "--cpus",
            CPU_LIMIT,
            *scenario.docker_args,
        ]
        for key, value in scenario.env.items():
            command += ["-e", f"{key}={value}"]
        if env_file:
            command += ["--env-file", env_file]
        if scenario.open_stream_at_stop:
            run(["docker", "network", "create", network])
            started_tarpit = run(
                [
                    "docker",
                    "run",
                    "-d",
                    "--name",
                    tarpit,
                    "--network",
                    network,
                    "--entrypoint",
                    "python",
                    image,
                    "-c",
                    TARPIT,
                ]
            )
            if started_tarpit.returncode != 0:
                issues.append("stream-at-sigterm: the provider stand-in did not start")
            command += ["--network", network, "-e", f"OPENAI_BASE_URL=http://{tarpit}:8000/v1"]
        if scenario.network:
            command += ["-p", f"127.0.0.1::{scenario.port}"]
        command.append(image)
        launched = time.monotonic()
        started = run(command, timeout=120)
        if started.returncode != 0:
            return {**result, "passed": False, "issues": ["docker run failed"]}
        base: str | None = None
        host_port = 0
        if scenario.network:
            port = run(["docker", "port", name, f"{scenario.port}/tcp"]).stdout.strip()
            host_port = int(port.splitlines()[0].rsplit(":", 1)[1]) if port else 0
            base = f"http://127.0.0.1:{host_port}"
        http = Http(base, name, scenario.port)
        # Measured from just before `docker run`, so it includes container creation.
        to_health, last = wait_health(http, 180)
        result["cold_start_to_health_seconds"] = (
            round(time.monotonic() - launched, 3) if to_health is not None else None
        )
        if to_health is None:
            issues.append(f"/health never answered 200 (last status {last})")
            return finish_report(
                result, issues, texts, image, name, env_file, sentinel_used, sentinel, root
            )
        # Read once the app answers: right after `docker run`, an emulated container
        # can show an empty /proc/1/cmdline (seen once on linux/amd64).
        result["pid1"], result["pid1_read_by"] = pid1_command(name)
        if not result["pid1"].startswith("/usr/bin/tini"):
            issues.append("PID 1 is not tini")
        warm_started = time.monotonic()
        payload: dict[str, Any] = {}
        raw_health = b""
        while time.monotonic() - warm_started < 180:
            status, _, raw_health = http.get("/health")
            payload = json.loads(raw_health or b"{}") if status == 200 else {}
            if (payload.get("warmup") or {}).get("state") in {"finished", "disabled"}:
                break
            time.sleep(0.2)
        result["cold_start_to_warm_seconds"] = round(time.monotonic() - launched, 3)
        texts.append(raw_health.decode("utf-8", "replace"))
        health = summarize_health(payload)
        result["health"] = health
        result["memory_idle_mib"] = memory_mib(name)
        if (payload.get("warmup") or {}).get("state") != "finished":
            issues.append("warm-up did not finish")

        checks: dict[str, Any] = {}
        status, headers, body = http.get("/")
        texts.append(body.decode("utf-8", "replace"))
        lowered = {k.lower(): v for k, v in headers.items()}
        checks["page"] = {
            "status": status,
            "content_type": lowered.get("content-type"),
            "csp": "content-security-policy" in lowered,
        }
        if status != 200 or "text/html" not in str(lowered.get("content-type")):
            issues.append("GET / did not serve the page")
        for asset in ("/static/app.js", "/static/styles.css"):
            asset_status = http.get(asset)[0]
            checks[asset] = asset_status
            if asset_status != 200:
                issues.append(f"GET {asset} answered {asset_status}")
        head_status = http.get("/health", "HEAD")[0]
        checks["head_health"] = head_status
        if head_status != 200:
            issues.append(f"HEAD /health answered {head_status}")
        chunk_status, _, chunk_body = http.get("/api/chunks/" + CHUNK_ID.replace("#", "%23"))
        texts.append(chunk_body.decode("utf-8", "replace"))
        chunk_ok = chunk_status == 200 and CHUNK_ID.encode() in chunk_body
        checks["chunk"] = {"status": chunk_status, "matches": chunk_ok}
        if scenario.expect_index != "degraded" and not chunk_ok:
            issues.append(f"the chunk viewer did not return {CHUNK_ID}")
        if scenario.expect_index == "degraded" and chunk_status == 200:
            issues.append("the chunk viewer answered although the index should be degraded")
        if scenario.port != CONTAINER_PORT:
            # K21: the app listens on PORT, and nothing listens on the default port.
            closed = port_closed_inside(name, CONTAINER_PORT)
            checks["default_port_closed"] = closed
            if not closed:
                issues.append(f"something listens on {CONTAINER_PORT} although PORT is set")
        result["checks"] = checks
        # Judged after the chunk request: without an OpenAI key the warm-up does
        # not open the index, and the chunk viewer is then its first user.
        after_status, _, after_body = http.get("/health")
        after = json.loads(after_body or b"{}") if after_status == 200 else {}
        texts.append(after_body.decode("utf-8", "replace"))
        result["health_after_checks"] = summarize_health(after)
        issues += expectation_issues(scenario, health, result["health_after_checks"])
        keyed_issues: list[str] = []
        if scenario.needs_env_file:
            keyed_issues = keyed_health_issues(result["health_after_checks"])
            issues += keyed_issues

        peak: float | None = None
        if scenario.needs_env_file:
            if paid_turns and turn_set and keyed_issues:
                # No paid turn on a container that is not fully up.
                result["run_b"] = {"started": False, "reason": "the keyed health check failed"}
                issues.append("run B not started: the keyed health check failed")
            elif paid_turns and turn_set:
                result["run_b"] = run_turn_set(
                    name, host_port, turn_set, paid_turns, cap_usd, use_guard, root, issues, texts
                )
                peak = result["run_b"]["memory_turn_peak_mib"]
        elif not scenario.open_stream_at_stop:
            sampler = MemorySampler(name)
            sampler.start()
            session = f"m7-{secrets.token_hex(6)}"
            if scenario.network:
                chat = stream_chat("127.0.0.1", host_port, session)
            else:
                chat = stream_chat_exec(name, scenario.port, session)
            peak = sampler.stop()
            texts.append(str(chat.get("raw", "")))
            summary = summarize_stream(chat)
            summary["sent_from"] = "host" if scenario.network else "inside the container"
            result["chat"] = [summary]
            issues += stream_issues(summary, expect_error=True)
            result["memory_after_turn_mib"] = memory_mib(name)
        result["memory_turn_peak_mib"] = peak
        # K11/K38: Cloud Run counts the writable layer (the index copy-up) as memory.
        layer = writable_layer_mib(name)
        result["writable_layer_mib"] = layer
        observed = [
            v
            for v in (result.get("memory_idle_mib"), peak, result.get("memory_after_turn_mib"))
            if v is not None
        ]
        if observed and layer is not None:
            charged = round(max(observed) + layer, 1)
            result["charged_memory_mib"] = charged
            if charged >= 1024:
                issues.append(f"memory plus the writable layer is {charged} MiB, over 1 GiB")
        texts.append(container_metadata(name))
        if scenario.open_stream_at_stop:
            result["shutdown_with_open_stream"] = stop_during_stream(name, host_port, issues, texts)
        else:
            result["shutdown"] = stop_container(name, issues)
        logs = run(["docker", "logs", name], timeout=60)
        log_text = logs.stdout + logs.stderr
        texts.append(log_text)
        issues += log_issues(log_text, result, require_shutdown=True)
    finally:
        if scenario.open_stream_at_stop:
            run(["docker", "rm", "-f", tarpit])
            run(["docker", "network", "rm", network])
    return finish_report(
        result, issues, texts, image, name, env_file, sentinel_used, sentinel, root
    )


def log_issues(log_text: str, result: dict[str, Any], *, require_shutdown: bool) -> list[str]:
    """Tracebacks (the app's log filter rewrites them to "traceback omitted") and
    ASGI exceptions are failures (K8)."""
    issues: list[str] = []
    result["logs"] = {
        "lines": len(log_text.splitlines()),
        "tracebacks": log_text.count("Traceback (most recent call last)")
        + log_text.count("traceback omitted"),
        "asgi_exceptions": log_text.count("Exception in ASGI application"),
        "shutdown_complete": "Application shutdown complete" in log_text,
        "graceful_timeout_cancelled": "timeout graceful shutdown exceeded" in log_text,
    }
    if require_shutdown and not result["logs"]["shutdown_complete"]:
        issues.append("the logs do not show the lifespan shutdown completing")
    if result["logs"]["tracebacks"]:
        issues.append("the logs contain a traceback")
    if result["logs"]["asgi_exceptions"]:
        issues.append("the logs contain an exception in the ASGI application")
    return issues


def finish_report(
    result: dict[str, Any],
    issues: list[str],
    texts: list[str],
    image: str,
    name: str,
    env_file: str | None,
    sentinel_used: bool,
    sentinel: str,
    root: Path,
) -> dict[str, Any]:
    """Leak checks over everything captured, then remove the container and prove
    it gone and the image unchanged; the report itself is scanned last."""
    # Image metadata, with each environment entry that the pinned base image sets
    # identically (GPG_KEY, the public fingerprint that verified the Python source)
    # replaced, so it is not reported as a leak; anything else is scanned as is.
    inherited = [str(entry) for entry in base_config(root, image_platform(image)).get("Env") or []]
    for command in (
        ["docker", "image", "inspect", image],
        ["docker", "history", "--no-trunc", image],
    ):
        texts.append(scrub_inherited(run(command, timeout=60).stdout, inherited))
    report, leak = leak_checks(
        texts,
        image=image,
        env_file=env_file,
        sentinel=sentinel if sentinel_used else None,
        skip_names=result.get("image_env_names") or [],
        root=root,
    )
    result["leak_checks"] = report
    issues = [*issues, *leak]
    run(["docker", "rm", "-f", name])
    left = run(["docker", "ps", "-a", "-q", "--filter", f"name=^{name}$"]).stdout.strip()
    result["container_removed"] = not left
    if left:
        issues.append("the container was not removed")
    result["image_id_unchanged"] = image_id(image) == result.get("image_id")
    if not result["image_id_unchanged"]:
        issues.append("the image changed during the run")
    final = {**result, "passed": not issues, "issues": issues}
    return guard_report(final, scan_text(json.dumps(final), root / ".gitleaks.toml"))


def scrub_inherited(text: str, entries: Sequence[str]) -> str:
    """Replace each NAME=value entry inherited unchanged from the base image."""
    for entry in entries:
        name = entry.split("=", 1)[0]
        text = text.replace(entry, f"{name}=<set by the pinned base image>")
    return text


def top_pid1(top_output: str) -> str:
    """PID 1's command line from `docker top NAME -o pid,args` (the lowest PID), with
    the Rosetta wrapper of an emulated amd64 process removed."""
    rows = []
    for line in top_output.splitlines()[1:]:
        parts = line.split(None, 1)
        if len(parts) == 2 and parts[0].isdigit():
            rows.append((int(parts[0]), parts[1].strip()))
    if not rows:
        return ""
    args = min(rows)[1]
    if args.startswith("/run/rosetta/rosetta "):
        # Rosetta runs "/run/rosetta/rosetta PATH ARGV0 ARGS...": drop the wrapper and
        # the duplicated path.
        args = args.removeprefix("/run/rosetta/rosetta ").split(" ", 1)[1]
    return args


def pid1_command(name: str, attempts: int = 5) -> tuple[str, str]:
    """PID 1's command line and where it was read. `docker exec` first; when it cannot
    start a process (Rosetta needs a writable /tmp under --read-only), the host's
    `docker top`."""
    for _ in range(attempts):
        text = run(["docker", "exec", name, "cat", "/proc/1/cmdline"]).stdout
        if text.strip("\x00").strip():
            return text.replace("\x00", " ").strip(), "docker exec"
        top = top_pid1(run(["docker", "top", name, "-o", "pid,args"]).stdout)
        if top:
            return top, "docker top"
        time.sleep(1)
    return "", "unavailable"


def port_closed_inside(name: str, port: int) -> bool:
    code = (
        "import socket,sys\n"
        "s=socket.socket(); s.settimeout(2)\n"
        "sys.exit(0 if s.connect_ex(('127.0.0.1', int(sys.argv[1]))) else 1)\n"
    )
    return run(["docker", "exec", name, "python", "-c", code, str(port)]).returncode == 0


def image_platform(image: str) -> str | None:
    result = run(
        ["docker", "image", "inspect", "--format", "{{.Os}}/{{.Architecture}}", image], timeout=60
    )
    if result.returncode != 0:
        return None
    return result.stdout.strip() or None


def expectation_issues(
    scenario: Scenario, health: dict[str, Any], after: dict[str, Any] | None = None
) -> list[str]:
    """`health` is read when the warm-up finished; `after`, after the chunk request."""
    issues: list[str] = []
    later = after if after is not None else health
    index = later.get("vector_index") or {}
    check = str((health.get("vector_index") or {}).get("warmup_check") or "")
    if scenario.expect_probe and scenario.expect_index != "degraded" and not check.startswith("ok"):
        issues.append("the warm-up's index probe query did not pass")
    if scenario.expect_index == "writable" and index.get("read_only_copy"):
        issues.append("the index was not opened in place")
    elif scenario.expect_index == "copy" and not index.get("read_only_copy"):
        issues.append("the read-only index was not opened through a copy")
    elif scenario.expect_index == "degraded" and index.get("status") != "degraded":
        issues.append("the index should be degraded")
    if not str((health.get("warmup") or {}).get("metadata_db", "")).startswith("ok"):
        issues.append("the metadata database check did not pass")
    tavily = health.get("tavily_mcp") or {}
    warm = str((health.get("warmup") or {}).get("tavily_mcp", ""))
    if scenario.expect_tavily == "failed" and not warm.startswith("failed"):
        issues.append("Tavily should be reported unreachable")
    if scenario.expect_tavily == "not_configured" and tavily.get("status") == "ok":
        issues.append("Tavily should not be available without a key")
    return issues


def stream_issues(summary: dict[str, Any], *, expect_error: bool) -> list[str]:
    issues: list[str] = []
    if summary.get("http_status") != 200:
        issues.append(f"chat answered HTTP {summary.get('http_status')}")
    if "text/event-stream" not in str(summary.get("content_type")):
        issues.append("chat is not text/event-stream")
    if summary.get("x_accel_buffering") != "no":
        issues.append("chat lacks X-Accel-Buffering: no")
    if summary.get("last_frame") != "done":
        issues.append("the last frame is not done")
    if expect_error and not summary.get("error_codes"):
        issues.append("a turn without providers should send an error frame")
    return issues


class MemorySampler:
    """Peak `docker stats` memory while a turn runs."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.peak = 0.0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def _loop(self) -> None:
        while not self._stop.is_set():
            value = memory_mib(self.name)
            if value is not None:
                self.peak = max(self.peak, value)

    def stop(self) -> float:
        self._stop.set()
        self._thread.join(timeout=30)
        return self.peak


def stop_container(name: str, issues: list[str]) -> dict[str, Any]:
    started = time.monotonic()
    run(["docker", "stop", "-t", str(CLOUD_RUN_SIGTERM_GRACE_SECONDS), name], timeout=60)
    seconds = round(time.monotonic() - started, 3)
    # Only .State: the container's configuration holds the run-time environment,
    # which for the keys scenario includes real keys; it is never read here.
    state = docker_json(["docker", "inspect", "--format", "{{json .State}}", name])
    detail = state if isinstance(state, dict) else {}
    outcome = {
        "seconds": seconds,
        "exit_code": detail.get("ExitCode"),
        "oom_killed": detail.get("OOMKilled"),
    }
    if outcome["exit_code"] != 0:
        issues.append(f"the container exited with {outcome['exit_code']} after SIGTERM")
    if seconds >= CLOUD_RUN_SIGTERM_GRACE_SECONDS:
        issues.append("shutdown took the whole SIGTERM grace period")
    if outcome["oom_killed"]:
        issues.append("the container was killed for memory")
    return outcome


# M6's shutdown contract for a stream open at SIGTERM (ADR 0046 there, K8 here):
# the turn is cancelled within SHUTDOWN_CANCEL_SECONDS, then the client gets an
# error frame with this code and done with status "error".
SHUTDOWN_ERROR_CODE = "server_shutting_down"
SHUTDOWN_CANCEL_SECONDS = 3.0


def sigterm_stream_issues(
    frames: Sequence[tuple[str, str]], ended_after: float | None, graceful: float
) -> list[str]:
    """The stream open at SIGTERM must end with error (server_shutting_down) then
    done (status error), inside uvicorn's graceful window (strict; fails until M6's
    fix for K8 is merged)."""
    events = [event for event, _ in frames]
    issues: list[str] = []
    if events[-2:] != ["error", "done"]:
        return ["the stream open at SIGTERM ended without an error frame and done (K8)"]
    try:
        error = json.loads(frames[-2][1])
        done = json.loads(frames[-1][1])
    except json.JSONDecodeError:
        return ["the final frames at SIGTERM are not JSON"]
    if error.get("code") != SHUTDOWN_ERROR_CODE:
        issues.append(f"the error frame at SIGTERM has code {error.get('code')}")
    if done.get("status") != "error":
        issues.append(f"done at SIGTERM has status {done.get('status')}")
    if ended_after is None or ended_after >= graceful:
        issues.append("the stream did not end inside uvicorn's graceful-shutdown window")
    return issues


def stop_during_stream(name: str, port: int, issues: list[str], texts: list[str]) -> dict[str, Any]:
    """Open a chat stream that a never-answering provider holds, then stop."""
    seen: list[str] = []
    holder: dict[str, Any] = {}

    def client() -> None:
        holder["chat"] = stream_chat("127.0.0.1", port, f"m7-{secrets.token_hex(6)}", seen.append)
        holder["ended"] = time.monotonic()

    thread = threading.Thread(target=client, daemon=True)
    thread.start()
    waited = time.monotonic()
    while not seen and time.monotonic() - waited < 30:
        time.sleep(0.1)
    time.sleep(2.0)  # Let the turn reach the provider call.
    open_before_stop = thread.is_alive()
    sent = time.monotonic()
    outcome = stop_container(name, issues)
    thread.join(timeout=30)
    chat = holder.get("chat") or {}
    texts.append(str(chat.get("raw", "")))
    frames: list[tuple[str, str]] = chat.get("frames") or []
    ended = holder.get("ended")
    ended_after = round(float(ended) - sent, 3) if isinstance(ended, float) else None
    outcome["stream_open_at_sigterm"] = open_before_stop
    outcome["frames_before_stop"] = len(seen)
    outcome["client_saw_end"] = not thread.is_alive()
    outcome["stream_ended_after_sigterm_seconds"] = ended_after
    outcome["last_frames"] = [event for event, _ in frames][-2:]
    if not open_before_stop:
        issues.append("the stream had already ended before SIGTERM; the case was not exercised")
    issues += sigterm_stream_issues(frames, ended_after, GRACEFUL_SHUTDOWN_SECONDS)
    return outcome


# ------------------------------------------------------------- suite (T-CON-02)

VERIFY_DOCKERFILE = """FROM {image}
USER 0
COPY requirements-dev.txt /tmp/requirements-dev.txt
RUN pip install --no-cache-dir --require-hashes --only-binary=:all: -r /tmp/requirements-dev.txt
COPY repo/ /app/
USER {uid}:{uid}
"""
# The verification image gets only tracked files the tests read (K16/K19): `git
# ls-files` when Git is there, else this allowlist (a standalone copy). The runtime
# files under test stay the image's, and no credential-like name is ever copied.
SUITE_DIRS = ("tests", "docs", "planning", "evaluation", "security", "scripts", "data/corpus")
SUITE_FILES = (
    ".dockerignore",
    ".env.example",
    ".gcloudignore",
    ".gitignore",
    ".gitleaks.toml",
    ".python-version",
    "AGENTS.md",
    "Dockerfile",
    "README.md",
    "pyproject.toml",
    "requirements.txt",
    "uv.lock",
)
SUITE_RUNTIME = (
    "main.py",
    "src/",
    "static/",
    "chroma_index/",
    "data/generated/",
    "data/corpus/manifest-v2.json",
)


def suite_files(root: Path) -> tuple[list[str], str]:
    """The files to copy and where the list came from."""
    listed = (
        subprocess.run(
            ["git", "ls-files", "-z", "--", "."], cwd=root, capture_output=True, check=False
        )
        if shutil.which("git")
        else None
    )
    if listed is not None and listed.returncode == 0 and listed.stdout:
        names = [name for name in listed.stdout.decode("utf-8").split("\0") if name]
        source = "git ls-files"
    else:
        names = [name for name in SUITE_FILES if (root / name).is_file()]
        for directory in SUITE_DIRS:
            for path in sorted((root / directory).rglob("*")):
                if path.is_file():
                    names.append(path.relative_to(root).as_posix())
        source = "allowlist"
    kept = []
    for name in names:
        pure = PurePosixPath(name)
        if name in SUITE_RUNTIME or name.startswith(
            tuple(path for path in SUITE_RUNTIME if path.endswith("/"))
        ):
            continue
        if any(part in SKIP_NAMES for part in pure.parts) or pure.suffix in {".pyc", ".pyo"}:
            continue
        if pure.name != ".env.example" and is_credential_name(pure):
            continue
        if (root / name).is_file():
            kept.append(name)
    return sorted(set(kept)), source


def copy_repo_extras(root: Path, target: Path) -> tuple[int, str]:
    """Copy the tracked non-runtime files the test suite reads (K16/K19)."""
    names, source = suite_files(root)
    for name in names:
        destination = target / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / name, destination)
    return len(names), source


def suite_check(image: str, root: Path = ROOT) -> dict[str, Any]:
    issues: list[str] = []
    platform = image_platform(image)
    result: dict[str, Any] = {"image": image, "platform": platform}
    # The image's own platform for every build and run (K37): an amd64 image is
    # verified as amd64 (emulated on this Mac).
    platform_args = ["--platform", platform] if platform else []
    verify = run(
        [
            "docker",
            "run",
            "--rm",
            *platform_args,
            "--memory",
            "2g",
            "--entrypoint",
            "python",
            image,
            "-m",
            "src.rag.verify_index",
        ],
        timeout=1800,
    )
    try:
        verified = json.loads(verify.stdout)
    except json.JSONDecodeError:
        verified = {}
    result["verify_index"] = {
        "exit_code": verify.returncode,
        "passed": verified.get("passed"),
        "checks": verified.get("checks"),
        "issues": verified.get("issues"),
    }
    if verify.returncode != 0 or not verified.get("passed"):
        issues.append("verify_index failed inside the image")
    if shutil.which("uv") is None:
        issues.append("uv is needed to export the hashed dev requirements")
        return {"passed": False, "issues": issues, **result}
    tag = f"a2-m7-verify-{secrets.token_hex(3)}:local"
    with tempfile.TemporaryDirectory(prefix="a2-m7-suite-") as holder:
        context = Path(holder)
        exported = run(
            [
                "uv",
                "export",
                "--frozen",
                "--only-group",
                "dev",
                "--format",
                "requirements.txt",
                "--no-header",
                "--project",
                str(root),
            ],
            timeout=120,
        )
        if exported.returncode != 0:
            return {"passed": False, "issues": [*issues, "uv export (dev) failed"], **result}
        (context / "requirements-dev.txt").write_text(exported.stdout, encoding="utf-8")
        added, source = copy_repo_extras(root, context / "repo")
        result["repo_files_added"] = added
        result["repo_files_source"] = source
        (context / "Dockerfile").write_text(
            VERIFY_DOCKERFILE.format(image=image, uid=RUNTIME_UID), encoding="utf-8"
        )
        built = run(
            ["docker", "build", "-q", *platform_args, "-t", tag, str(context)], timeout=3600
        )
    if built.returncode != 0:
        return {
            "passed": False,
            "issues": [*issues, "the verification image did not build"],
            **result,
        }
    try:
        tests = run(
            [
                "docker",
                "run",
                "--rm",
                *platform_args,
                "--memory",
                "4g",
                "--network",
                "none",
                "--entrypoint",
                "python",
                tag,
                "-m",
                "pytest",
                "-q",
                "-rfs",
                "-p",
                "no:cacheprovider",
                "tests/app",
            ],
            timeout=7200,
        )
    finally:
        run(["docker", "image", "rm", "-f", tag])
    tail = [line for line in tests.stdout.splitlines() if line.strip()][-1:] or [""]
    result["pytest"] = {
        "exit_code": tests.returncode,
        "summary": tail[0],
        "failed_tests": re.findall(r"^FAILED (\S+)", tests.stdout, re.MULTILINE),
        # Short summary lines: test IDs and reasons (no keys exist in the image).
        "short_summary": [
            line[:300]
            for line in tests.stdout.splitlines()
            if line.startswith(("FAILED ", "SKIPPED ", "ERROR "))
        ],
        "network": "none",
        "user": f"{RUNTIME_UID}:{RUNTIME_UID}",
    }
    if tests.returncode != 0:
        issues.append("the application tests failed inside the image")
    return {"passed": not issues, "issues": issues, **result}


# ------------------------------------------------------------------------ main


def platform_issue(image: str, expected: str | None) -> list[str]:
    """K26: when a platform is expected (Cloud Run needs linux/amd64), assert it."""
    if not expected:
        return []
    actual = image_platform(image)
    return [] if actual == expected else [f"platform is {actual}, expected {expected}"]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="command", required=True)
    contract_cmd = sub.add_parser("contract")
    context_cmd = sub.add_parser("context")
    image = sub.add_parser("image")
    image.add_argument("--image", required=True)
    image.add_argument("--scratch", help="Directory for the exported filesystem and layers.")
    scenario = sub.add_parser("run")
    scenario.add_argument("--image", required=True)
    scenario.add_argument("--scenario", required=True, choices=sorted(scenarios("x")))
    scenario.add_argument("--env-file", help="Passed to docker run only; never read here.")
    scenario.add_argument("--paid-turns", type=int, default=0)
    scenario.add_argument("--turn-set", default="evaluation/m7/m5-live-set-v1.json")
    scenario.add_argument("--cap-usd", type=float, default=0.60)
    scenario.add_argument(
        "--no-turn-guard", action="store_true", help="Skip the per-turn power and sleep guard."
    )
    suite = sub.add_parser("suite")
    suite.add_argument("--image", required=True)
    for parsed in (contract_cmd, context_cmd, image, scenario, suite):
        parsed.add_argument("--report")
        parsed.add_argument("--label", default="provisional", help="Recorded in the report.")
        parsed.add_argument("--base", default=PROVISIONAL_BASE, help="Recorded base revision.")
    for parsed in (contract_cmd, context_cmd):
        parsed.add_argument(
            "--allow-skip",
            action="store_true",
            help="Let a missing uv or gcloud skip its part (recorded) instead of failing.",
        )
    for parsed in (image, scenario, suite):
        parsed.add_argument("--expect-platform", help="For example linux/amd64 (Cloud Run).")
    args = parser.parse_args(argv)
    common = {"label": args.label, "base": args.base, "started": git_facts()}

    if args.command == "contract":
        report = base_report(
            "T-CON-01 Dockerfile contract (no Docker)",
            **common,
            **contract(allow_skip=args.allow_skip),
        )
    elif args.command == "context":
        report = base_report(
            "T-SEC-02 build context and Cloud Build upload",
            **common,
            **context_check(allow_skip=args.allow_skip),
        )
    elif args.command == "image":
        scratch = Path(args.scratch) if args.scratch else None
        body = image_check(args.image, scratch_root=scratch)
        extra = platform_issue(args.image, args.expect_platform)
        body["issues"] = [*body["issues"], *extra]
        body["passed"] = body["passed"] and not extra
        report = base_report("T-CON-02 image contents and T-SEC-02 image scan", **common, **body)
    elif args.command == "run":
        sentinel = "sentinel" + secrets.token_hex(16)
        chosen = scenarios(sentinel)[args.scenario]
        turn_set = load_turn_set(ROOT / args.turn_set) if args.paid_turns else None
        body = run_scenario(
            args.image,
            chosen,
            sentinel,
            env_file=args.env_file,
            paid_turns=args.paid_turns,
            turn_set=turn_set,
            cap_usd=args.cap_usd,
            use_guard=not args.no_turn_guard,
        )
        extra = platform_issue(args.image, args.expect_platform)
        body["issues"] = [*body["issues"], *extra]
        body["passed"] = body["passed"] and not extra
        report = base_report("T-CON-02 container run", **common, **body)
    else:
        body = suite_check(args.image)
        extra = platform_issue(args.image, args.expect_platform)
        body["issues"] = [*body["issues"], *extra]
        body["passed"] = body["passed"] and not extra
        report = base_report(
            "T-CON-02 application pytest and verify_index inside the image", **common, **body
        )
    write_report(report, args.report)
    return 0 if report.get("passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
