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
import fnmatch
import hashlib
import http.client
import json
import os
import re
import secrets
import shlex
import shutil
import string
import subprocess
import tarfile
import tempfile
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
CLOUD_RUN_SIGTERM_GRACE_SECONDS = 10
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


def git_facts() -> dict[str, Any]:
    """The checked revision; a standalone copy without Git reports none."""
    try:
        head = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True
        ).stdout.strip()
        dirty = subprocess.run(
            ["git", "status", "--porcelain", "--", "."],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return {"git_commit": None, "dirty": None}
    return {"git_commit": head, "dirty": bool(dirty)}


def run(
    command: Sequence[str], *, timeout: float = 600, input_text: str | None = None
) -> subprocess.CompletedProcess[str]:
    """Run a command and capture its output; never raises for a non-zero exit."""
    try:
        return subprocess.run(
            list(command),
            capture_output=True,
            text=True,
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


def base_report(check: str, **extra: Any) -> dict[str, Any]:
    return {"captured_at_utc": now(), "check": check, **git_facts(), **extra}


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


def contract(root: Path = ROOT) -> dict[str, Any]:
    """T-CON-01: the static Dockerfile contract (no Docker needed)."""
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
        ".gcloudignore", gcloudignore, GCLOUD_ALLOW, GCLOUD_NEVER, False, anchored=True
    )
    req_facts, req_issues = requirements_issues(requirements)
    facts["requirements"] = req_facts
    issues += req_issues
    drift = lock_drift(root)
    facts["lock_drift"] = drift
    if drift.get("checked") and not drift.get("matches_uv_lock"):
        issues.append("requirements: requirements.txt differs from a fresh uv export of uv.lock")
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


def context_check(root: Path = ROOT) -> dict[str, Any]:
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


def gitleaks_dir(target: Path, config: Path, scratch: Path) -> tuple[list[dict[str, Any]], str]:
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
            "--log-level",
            "error",
            "--report-format",
            "json",
            "--report-path",
            str(report),
            "--exit-code",
            "0",
        ],
        timeout=1800,
    )
    if result.returncode != 0 or not report.is_file():
        return [], f"gitleaks exit {result.returncode}"
    raw = json.loads(report.read_text(encoding="utf-8") or "[]")
    report.unlink()
    return summarize_findings(raw, target), "ok"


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
        "layers": len((info.get("RootFS") or {}).get("Layers") or []),
    }
    if str(config.get("User", "")).split(":")[0] in {"", "0", "root"}:
        issues.append("config: the image runs as root")
    # A variable set identically by the pinned base image (the official image sets
    # GPG_KEY, the public fingerprint that verified the Python source) is the
    # base's, not this build's; entries are compared, never printed or stored.
    base_env = set(base_config(root).get("Env") or [])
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
        app_findings, status = gitleaks_dir(rootfs / APP_DIR, config_path, holder)
        result["gitleaks_app"] = {"status": status, "findings": app_findings}
        if status != "ok":
            issues.append(f"gitleaks /app: {status}")
        if app_findings:
            issues.append(f"gitleaks /app: {len(app_findings)} findings")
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
    """Gitleaks over a directory, then again over every file it skipped by name,
    moved to neutral names, so no file escapes the rules."""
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
    findings, status = gitleaks_dir(target, config, holder)
    extra: list[dict[str, Any]] = []
    rescan_status = "ok"
    if names:
        extra, rescan_status = gitleaks_dir(rescan, config, holder)
        for finding in extra:
            finding["path"] = names.get(finding["path"], finding["path"])
            finding["found_on_rescan"] = True
        for neutral, path in names.items():  # Put the files back for the RECORD check.
            (target / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(rescan / neutral), target / path)
    shutil.rmtree(rescan, ignore_errors=True)
    by_top: dict[str, int] = {}
    for path in skipped:
        top = "/".join(path.split("/")[:3])
        by_top[top] = by_top.get(top, 0) + 1
    coverage = {
        "files": len(paths),
        "skipped_by_default_rules": len(skipped),
        "skipped_by_area": dict(sorted(by_top.items())),
        "rescanned": len(names),
        "status": status if status != "ok" else rescan_status,
    }
    return findings + extra, coverage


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
                safe_extract(archive, target)
        except (tarfile.TarError, OSError) as error:
            issues.append(f"layers: layer {index} could not be read ({type(error).__name__})")
            continue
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
            relative = finding["path"].removeprefix(VENV_SITE + "/")
            local = target / finding["path"]
            expected = records.get(relative)
            source = pyc_source(finding["path"])
            source_hash = records.get(source.removeprefix(VENV_SITE + "/")) if source else None
            if (
                finding["path"].startswith(VENV_SITE + "/")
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
        "unexplained_findings": unexplained,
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


def base_inspect(root: Path = ROOT) -> dict[str, Any]:
    """`docker image inspect` of the runtime stage's pinned base image."""
    dockerfile = (root / "Dockerfile").read_text(encoding="utf-8")
    bases = [s.value.split()[0] for s in parse_dockerfile(dockerfile) if s.keyword == "FROM"]
    base = docker_json(["docker", "image", "inspect", bases[-1]]) if bases else None
    return dict(base[0]) if base else {}


def base_config(root: Path = ROOT) -> dict[str, Any]:
    return dict(base_inspect(root).get("Config") or {})


def base_layer_count(image: str, diff_ids: list[str]) -> int:
    """How many leading layers come from the pinned base image."""
    base_ids = list((base_inspect().get("RootFS") or {}).get("Layers") or [])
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
        "stream-at-sigterm": Scenario(
            "stream-at-sigterm",
            "SIGTERM while a chat stream is open: a provider stand-in (a local socket that "
            "accepts and never answers) holds the turn; shutdown must finish, with the "
            "lifespan cleanup, before Cloud Run's SIGKILL.",
            env={"OPENAI_API_KEY": sentinel},
            open_stream_at_stop=True,
        ),
        "keys": Scenario(
            "keys",
            "Named credentials through --env-file (never read by this script). Startup "
            "runs Tavily tool discovery (tools/list) with the real key; chat turns run "
            "only with --paid-turns.",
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

    def __init__(self, base: str | None, container: str) -> None:
        self.base = base
        self.container = container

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
            f"r=urllib.request.Request('http://127.0.0.1:{CONTAINER_PORT}'+sys.argv[1],"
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
    host: str, port: int, session_id: str, on_frame: Callable[[str], None] | None = None
) -> dict[str, Any]:
    """POST /api/chat and read the SSE stream to its end (bounded)."""
    started = time.monotonic()
    body = json.dumps({"query": CHAT_QUERY, "session_id": session_id})
    connection = http.client.HTTPConnection(host, port, timeout=90)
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


def run_scenario(
    image: str,
    scenario: Scenario,
    sentinel: str,
    *,
    env_file: str | None = None,
    paid_turns: int = 0,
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
    result["image_id"] = image_id(image)
    result["image_env_names"] = image_env_names(image)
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
                image,
                "python",
                "-c",
                TARPIT,
            ]
        )
        if started_tarpit.returncode != 0:
            issues.append("stream-at-sigterm: the provider stand-in did not start")
        command += ["--network", network, "-e", f"OPENAI_BASE_URL=http://{tarpit}:8000/v1"]
    if scenario.network:
        command += ["-p", f"127.0.0.1::{CONTAINER_PORT}"]
    command.append(image)
    texts: list[str] = []
    try:
        launched = time.monotonic()
        started = run(command, timeout=120)
        if started.returncode != 0:
            return {**result, "passed": False, "issues": ["docker run failed"]}
        base: str | None = None
        host_port = 0
        if scenario.network:
            port = run(["docker", "port", name, f"{CONTAINER_PORT}/tcp"]).stdout.strip()
            host_port = int(port.splitlines()[0].rsplit(":", 1)[1]) if port else 0
            base = f"http://127.0.0.1:{host_port}"
        http = Http(base, name)
        # Measured from just before `docker run`, so it includes container creation.
        to_health, last = wait_health(http, 180)
        result["cold_start_to_health_seconds"] = (
            round(time.monotonic() - launched, 3) if to_health is not None else None
        )
        if to_health is None:
            issues.append(f"/health never answered 200 (last status {last})")
            return {**result, "passed": False, "issues": issues}
        warm_started = time.monotonic()
        payload: dict[str, Any] = {}
        while time.monotonic() - warm_started < 180:
            status, _, body = http.get("/health")
            payload = json.loads(body or b"{}") if status == 200 else {}
            if (payload.get("warmup") or {}).get("state") in {"finished", "disabled"}:
                break
            time.sleep(0.2)
        result["cold_start_to_warm_seconds"] = round(time.monotonic() - launched, 3)
        texts.append(json.dumps(payload))
        health = summarize_health(payload)
        result["health"] = health
        result["memory_idle_mib"] = memory_mib(name)
        if (payload.get("warmup") or {}).get("state") != "finished":
            issues.append("warm-up did not finish")

        checks: dict[str, Any] = {}
        status, headers, body = http.get("/")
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
        chunk_ok = chunk_status == 200 and CHUNK_ID.encode() in chunk_body
        checks["chunk"] = {"status": chunk_status, "matches": chunk_ok}
        if scenario.expect_index != "degraded" and not chunk_ok:
            issues.append(f"the chunk viewer did not return {CHUNK_ID}")
        if scenario.expect_index == "degraded" and chunk_status == 200:
            issues.append("the chunk viewer answered although the index should be degraded")
        result["checks"] = checks
        # Judged after the chunk request: without an OpenAI key the warm-up does
        # not open the index, and the chunk viewer is then its first user.
        after_status, _, after_body = http.get("/health")
        after = json.loads(after_body or b"{}") if after_status == 200 else {}
        texts.append(json.dumps(after))
        result["health_after_checks"] = summarize_health(after)
        issues += expectation_issues(scenario, health, result["health_after_checks"])

        if scenario.network and not scenario.open_stream_at_stop:
            turns = paid_turns if scenario.name == "keys" else 1
            if scenario.name != "keys" or paid_turns:
                streams = []
                peak: list[float] = []
                for _ in range(turns):
                    sampler = MemorySampler(name)
                    sampler.start()
                    chat = stream_chat("127.0.0.1", host_port, f"m7-{secrets.token_hex(6)}")
                    peak.append(sampler.stop())
                    texts.append(str(chat.get("raw", "")))
                    summary = summarize_stream(chat)
                    streams.append(summary)
                    issues += stream_issues(summary, expect_error=scenario.name != "keys")
                result["chat"] = streams
                result["memory_turn_peak_mib"] = max(peak) if peak else None
        if scenario.open_stream_at_stop:
            result["shutdown_with_open_stream"] = stop_during_stream(name, host_port, issues, texts)
        else:
            result["shutdown"] = stop_container(name, issues)
        logs = run(["docker", "logs", name], timeout=60)
        log_text = logs.stdout + logs.stderr
        texts.append(log_text)
        result["logs"] = {
            "lines": len(log_text.splitlines()),
            "tracebacks": log_text.count("Traceback (most recent call last)"),
            "shutdown_complete": "Application shutdown complete" in log_text,
            "graceful_timeout_cancelled": "timeout graceful shutdown exceeded" in log_text,
            "gitleaks_findings": scan_text(log_text, root / ".gitleaks.toml"),
        }
        if not result["logs"]["shutdown_complete"]:
            issues.append("the logs do not show the lifespan shutdown completing")
        if result["logs"]["tracebacks"]:
            issues.append("the logs contain a traceback")
        if result["logs"]["gitleaks_findings"]:
            issues.append("gitleaks found a secret pattern in the logs")
        leaked = any(sentinel in text for text in texts)
        result["sentinel_seen"] = leaked
        if leaked:
            issues.append("the sentinel key appeared in a log, /health, or a frame")
    finally:
        run(["docker", "rm", "-f", name])
        if scenario.open_stream_at_stop:
            run(["docker", "rm", "-f", tarpit])
            run(["docker", "network", "rm", network])
    # The container (and with it Docker's copy of its run-time environment) is gone,
    # and the image is unchanged by the run.
    left = run(["docker", "ps", "-a", "-q", "--filter", f"name=^{name}$"]).stdout.strip()
    result["container_removed"] = not left
    if left:
        issues.append("the container was not removed")
    result["image_id_unchanged"] = image_id(image) == result.get("image_id")
    if not result["image_id_unchanged"]:
        issues.append("the image changed during the run")
    report = {**result, "passed": not issues, "issues": issues}
    return guard_report(report, scan_text(json.dumps(report), root / ".gitleaks.toml"))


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


def stop_during_stream(name: str, port: int, issues: list[str], texts: list[str]) -> dict[str, Any]:
    """Open a chat stream that a never-answering provider holds, then stop."""
    seen: list[str] = []
    holder: dict[str, Any] = {}

    def client() -> None:
        holder["chat"] = stream_chat("127.0.0.1", port, f"m7-{secrets.token_hex(6)}", seen.append)

    thread = threading.Thread(target=client, daemon=True)
    thread.start()
    waited = time.monotonic()
    while not seen and time.monotonic() - waited < 30:
        time.sleep(0.1)
    time.sleep(2.0)  # Let the turn reach the provider call.
    open_before_stop = thread.is_alive()
    outcome = stop_container(name, issues)
    thread.join(timeout=30)
    chat = holder.get("chat") or {}
    texts.append(str(chat.get("raw", "")))
    outcome["stream_open_at_sigterm"] = open_before_stop
    outcome["frames_before_stop"] = len(seen)
    outcome["client_saw_end"] = not thread.is_alive()
    if not open_before_stop:
        issues.append("the stream had already ended before SIGTERM; the case was not exercised")
    return outcome


# ------------------------------------------------------------- suite (T-CON-02)

VERIFY_DOCKERFILE = """FROM {image}
USER 0
COPY requirements-dev.txt /tmp/requirements-dev.txt
RUN pip install --no-cache-dir --require-hashes --only-binary=:all: -r /tmp/requirements-dev.txt
COPY repo/ /app/
USER {uid}:{uid}
"""
# Non-runtime files the tests read; the runtime files under test stay the image's.
SUITE_SKIP = {
    ".git",
    ".venv",
    "chroma_index",
    "main.py",
    "src",
    "static",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".DS_Store",
}


# Tracked files the tests read that the runtime image does not hold: the
# placeholder template (no values) and requirements.txt (used by the build stage).
SUITE_KEEP = {".env.example"}


def copy_repo_extras(root: Path, target: Path) -> int:
    """Copy the tracked non-runtime files (tests, docs, planning, lockfiles) that
    the test suite reads; never an env file other than the placeholder template."""
    count = 0
    for current, dirs, files in os.walk(root):
        relative_dir = Path(current).relative_to(root)
        dirs[:] = [
            d
            for d in dirs
            if d not in SUITE_SKIP and (relative_dir / d).as_posix() != "data/generated"
        ]
        for name in files:
            relative = relative_dir / name
            if name in SUITE_SKIP or name.endswith(".pyc"):
                continue
            if ENV_FILE_NAME.match(name) and name not in SUITE_KEEP:
                continue
            if relative.as_posix() == "data/corpus/manifest-v2.json":
                continue  # In the image already; the copy under test stays the image's.
            destination = target / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(root / relative, destination)
            count += 1
    return count


def suite_check(image: str, root: Path = ROOT) -> dict[str, Any]:
    issues: list[str] = []
    result: dict[str, Any] = {"image": image}
    verify = run(
        ["docker", "run", "--rm", "--memory", "2g", image, "python", "-m", "src.rag.verify_index"],
        timeout=600,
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
        result["repo_files_added"] = copy_repo_extras(root, context / "repo")
        (context / "Dockerfile").write_text(
            VERIFY_DOCKERFILE.format(image=image, uid=RUNTIME_UID), encoding="utf-8"
        )
        built = run(["docker", "build", "-q", "-t", tag, str(context)], timeout=1800)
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
                "--memory",
                "4g",
                "--network",
                "none",
                tag,
                "python",
                "-m",
                "pytest",
                "-q",
                "-rfs",
                "-p",
                "no:cacheprovider",
                "tests/app",
            ],
            timeout=1800,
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("contract", "context"):
        sub.add_parser(name).add_argument("--report")
    image = sub.add_parser("image")
    image.add_argument("--image", required=True)
    image.add_argument("--scratch", help="Directory for the exported filesystem and layers.")
    image.add_argument("--report")
    scenario = sub.add_parser("run")
    scenario.add_argument("--image", required=True)
    scenario.add_argument("--scenario", required=True, choices=sorted(scenarios("x")))
    scenario.add_argument("--env-file", help="Passed to docker run only; never read here.")
    scenario.add_argument("--paid-turns", type=int, default=0)
    scenario.add_argument("--report")
    suite = sub.add_parser("suite")
    suite.add_argument("--image", required=True)
    suite.add_argument("--report")
    for parsed in (image, scenario, suite):
        parsed.add_argument("--label", default="provisional", help="Recorded in the report.")
    args = parser.parse_args(argv)

    if args.command == "contract":
        report = base_report("T-CON-01 Dockerfile contract (no Docker)", **contract())
    elif args.command == "context":
        report = base_report("T-SEC-02 build context and Cloud Build upload", **context_check())
    elif args.command == "image":
        scratch = Path(args.scratch) if args.scratch else None
        report = base_report(
            "T-CON-02 image contents and T-SEC-02 image scan",
            label=args.label,
            **image_check(args.image, scratch_root=scratch),
        )
    elif args.command == "run":
        sentinel = "sentinel" + secrets.token_hex(16)
        chosen = scenarios(sentinel)[args.scenario]
        report = base_report(
            "T-CON-02 container run",
            label=args.label,
            **run_scenario(
                args.image, chosen, sentinel, env_file=args.env_file, paid_turns=args.paid_turns
            ),
        )
    else:
        report = base_report(
            "T-CON-02 native suites inside the image", label=args.label, **suite_check(args.image)
        )
    write_report(report, args.report)
    return 0 if report.get("passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
