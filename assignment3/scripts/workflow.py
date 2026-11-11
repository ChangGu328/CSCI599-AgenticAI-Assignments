"""Record factual development events for Assignment 3 with the standard library only.

Subcommands: check, status, record, milestone, run, export-evidence. `check
--no-record` prints the same report without writing anything. Nothing here
imports from or reads a path outside the assignment directory, so a standalone copy
without Git metadata works the same way.

Event format (schema_version 1). Every file digest is stored as an object with a
"path" field and a "sha256" field, in a list: the "evidence" list of an event and
the "source_files" list of a command event. A digest is never the value of a key
that is a file name. A mapping such as {"test_api_app.py": "<64 hex>"} matches the
default Gitleaks generic-api-key rule; the list-of-objects shape does not.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from datetime import UTC, datetime
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
IGNORED = {
    ".git",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    ".artifacts",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
    ".idea",
    ".vscode",
    "dist",
    "build",
    "htmlcov",
    ".env",
    "env",
    ".tox",
    ".nox",
    ".hypothesis",
    "secrets",
    ".secrets",
    "credentials",
    ".credentials",
    ".ssh",
    ".aws",
    ".azure",
    ".gcloud",
    ".kube",
    ".local",
    ".private",
    "logs",
    "traces",
    "raw_logs",
    "raw_traces",
}
IGNORED_CHILDREN = {
    ".codex": {"sessions", "archived_sessions", "log", "logs"},
    ".claude": {"projects"},
    ".config": {"gcloud", "gh"},
}
IGNORED_FILES = (
    ".DS_Store",
    "._*",
    "*.swp",
    "*.swo",
    "*~",
    ".env",
    ".env.*",
    ".envrc",
    ".envrc.*",
    ".netrc",
    ".pypirc",
    ".git-credentials",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "id_rsa",
    "id_dsa",
    "id_ecdsa",
    "id_ed25519",
    "*service-account*.json",
    "*service_account*.json",
    "credentials*.json",
    "application_default_credentials.json",
    "client_secret*.json",
    "auth.json",
    "google_token.json",
    "tailscaled.state",
    "*.py[cod]",
    ".coverage",
    ".coverage.*",
    "coverage.xml",
    "*.log",
    "*.log.*",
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
IGNORED_CHILD_FILES = {
    ".codex": ("auth.json", "history.jsonl", "state_*.sqlite*"),
    ".claude": (".credentials.json", "settings.local.json", "history.jsonl"),
}
STATES = {"pending", "in_progress", "complete", "blocked"}
# Files required at the current stage. Later milestones extend this list when the
# files they introduce exist (see planning/MILESTONES.md).
REQUIRED = [
    "AGENTS.md",
    "README.md",
    ".gitignore",
    ".gitleaks.toml",
    "pyproject.toml",
    "uv.lock",
    ".python-version",
    "planning/README.md",
    "planning/REQUIREMENTS.md",
    "planning/TEST_PLAN.md",
    "planning/MILESTONES.md",
    "planning/milestones.json",
    "planning/STATUS.md",
    "planning/IMPLEMENTATION_PLAN.md",
    "planning/SUBMISSION_CHECKLIST.md",
    "scripts/workflow.py",
]
# Known credential shapes. No pattern matches its own source text, so this file
# passes its own scan. The check is a first guard, not an exhaustive scanner.
SECRET_PATTERNS = [
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\btvly-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"\bAIza[A-Za-z0-9_-]{35}(?![A-Za-z0-9_-])"),
    re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://[^/\s:@]+:[^/\s@]+@[^/\s]+"),
    # NVIDIA API key.
    re.compile(r"\bnvapi-[A-Za-z0-9_-]{16,}"),
    # Tailscale auth, API, or client key.
    re.compile(r"\btskey-[A-Za-z0-9_-]{16,}"),
    # Telegram bot token: numeric bot ID, a colon, and 35 token characters.
    re.compile(r"(?<![A-Za-z0-9_-])[0-9]{6,12}:[A-Za-z0-9_-]{35}(?![A-Za-z0-9_-])"),
    # Discord bot token: three dot-separated base64url segments.
    re.compile(
        r"(?<![A-Za-z0-9_.-])[MNO][A-Za-z0-9_-]{23,27}\.[A-Za-z0-9_-]{6}\.[A-Za-z0-9_-]{27,}"
    ),
    # Google OAuth client secret.
    re.compile(r"\bGOCSPX-[A-Za-z0-9_-]{20,}"),
    # Google OAuth refresh token.
    re.compile(r"(?<![A-Za-z0-9_/.:-])1//[A-Za-z0-9_-]{30,}"),
    # Private key blocks: PKCS#8, RSA, EC, DSA, OpenSSH, encrypted, and PGP.
    re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----"),
]


def ignored_directory(path: Path) -> bool:
    """Exclude local-only directories even when a standalone copy has no Git metadata."""
    return (
        path.name in IGNORED
        or path.name.endswith(".egg-info")
        or path.name in IGNORED_CHILDREN.get(path.parent.name, set())
    )


def ignored_local_file(path: Path) -> bool:
    """Skip local-only files in working copies, never in the independent index scan."""
    if path.name == ".env.example":
        return False
    patterns = IGNORED_FILES + IGNORED_CHILD_FILES.get(path.parent.name, ())
    return any(fnmatchcase(path.name, pattern) for pattern in patterns)


def safe_text(value: str) -> None:
    """Apply conservative submission character and known-secret checks."""
    if not value.isascii():
        raise ValueError("Use English ASCII text in submission records.")
    if any(pattern.search(value) for pattern in SECRET_PATTERNS):
        raise ValueError("Potential credential detected; nothing should be persisted.")


def safe_payload(value: Any) -> None:
    if isinstance(value, str):
        safe_text(value)
    elif isinstance(value, dict):
        for key, item in value.items():
            safe_text(str(key))
            safe_payload(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            safe_payload(item)


def contained_path(root: Path, name: str) -> Path:
    """Reject absolute paths, traversal, and symlinks in evidence references."""
    relative = Path(name)
    if relative.is_absolute() or ".." in relative.parts or not relative.parts:
        raise ValueError("Use an assignment-relative path without parent traversal.")
    path = root
    for part in relative.parts:
        path = path / part
        if path.is_symlink():
            raise ValueError("Symbolic links are not allowed in evidence paths.")
    path.resolve().relative_to(root.resolve())
    return path


def evidence_items(root: Path, names: list[str]) -> list[dict[str, str]]:
    result: list[dict[str, str]] = []
    for name in names:
        safe_text(name)
        path = contained_path(root, name)
        if path == root / "planning/STATUS.md":
            raise ValueError("Generated milestone status is not immutable verification evidence.")
        if not path.is_file():
            raise ValueError(f"Evidence file does not exist: {name}")
        if ignored_local_file(path) or any(
            ignored_directory(root / parent)
            for parent in path.relative_to(root).parents
            if parent != Path(".")
        ):
            raise ValueError("Local-only files cannot be evidence.")
        content = path.read_bytes()
        safe_text(content.decode("utf-8"))
        if path.suffix == ".json":
            safe_payload(json.loads(content))
        result.append(
            {
                "path": path.relative_to(root).as_posix(),
                "sha256": hashlib.sha256(content).hexdigest(),
            }
        )
    return result


def git_revision(root: Path) -> str | None:
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--verify", "HEAD"],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout.strip() if result.returncode == 0 else None


def git_dirty(root: Path) -> bool | None:
    """Report assignment-local changes without saving their content or names."""
    try:
        result = subprocess.run(
            ["git", "status", "--porcelain", "--untracked-files=normal", "--", "."],
            cwd=root,
            capture_output=True,
            check=False,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return bool(result.stdout) if result.returncode == 0 else None


def source_hashes(root: Path) -> dict[str, str]:
    """Hash current Python sources; never follow links or inspect local caches."""
    candidates: dict[str, Path] = {}
    for directory, folders, files in os.walk(root, followlinks=False):
        folders[:] = [
            name
            for name in folders
            if not ignored_directory(Path(directory) / name)
            and not (Path(directory) / name).is_symlink()
        ]
        for filename in files:
            path = Path(directory) / filename
            if path.suffix != ".py" or path.is_symlink() or ignored_local_file(path):
                continue
            name = path.relative_to(root).as_posix()
            candidates[name] = path
    ignored: set[str] = set()
    if candidates:
        try:
            result = subprocess.run(
                ["git", "check-ignore", "--no-index", "--stdin", "-z"],
                cwd=root,
                input=b"\0".join(name.encode("utf-8") for name in candidates) + b"\0",
                capture_output=True,
                check=False,
                timeout=5,
            )
            if result.returncode == 0:
                ignored = {name.decode("utf-8") for name in result.stdout.split(b"\0") if name}
        except (OSError, subprocess.TimeoutExpired):
            pass  # Standalone copies need no Git executable or metadata.
    hashes: dict[str, str] = {}
    for name, path in sorted(candidates.items()):
        if name not in ignored:
            safe_text(name)
            hashes[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return hashes


def source_digests(root: Path) -> list[dict[str, str]]:
    """Source hashes as a list of {"path", "sha256"} objects, one field per line.

    A map of file name to digest puts a key such as `test_api_app.py` next to a
    64-hex value, which matches the Gitleaks generic-api-key rule. Events therefore
    never put a path and a digest in one key-value pair; evidence uses this shape too.
    """
    return [{"path": name, "sha256": digest} for name, digest in source_hashes(root).items()]


def inspect_git_index(root: Path) -> list[str]:
    """Inspect staged assignment files, including force-added ignored paths."""
    try:
        try:
            probe = subprocess.run(
                ["git", "rev-parse", "--is-inside-work-tree"],
                cwd=root,
                capture_output=True,
                check=False,
                timeout=5,
            )
        except FileNotFoundError:
            return []  # Git is optional for assignment-only copies.
        if probe.returncode != 0 or probe.stdout.strip() != b"true":
            return []  # Assignment-only copies intentionally have no Git metadata.
        ignored = subprocess.run(
            ["git", "ls-files", "--cached", "--ignored", "--exclude-standard", "-z", "--", "."],
            cwd=root,
            capture_output=True,
            check=True,
            timeout=5,
        )
        staged = subprocess.run(
            ["git", "ls-files", "--stage", "-z", "--", "."],
            cwd=root,
            capture_output=True,
            check=True,
            timeout=5,
        )
        issues = [
            f"Git tracks an ignored path: {name.decode('utf-8', errors='backslashreplace')}"
            for name in ignored.stdout.split(b"\0")
            if name
        ]
        for entry in staged.stdout.split(b"\0"):
            if not entry:
                continue
            metadata, raw_name = entry.split(b"\t", 1)
            mode, object_id, stage = metadata.split()
            name = raw_name.decode("utf-8", errors="backslashreplace")
            if mode not in {b"100644", b"100755"} or stage != b"0":
                issues.append(f"Git index entry is not a regular merged file: {name}")
                continue
            blob = subprocess.run(
                ["git", "cat-file", "blob", object_id.decode("ascii")],
                cwd=root,
                capture_output=True,
                check=True,
                timeout=5,
            )
            try:
                safe_text(name)
                content = blob.stdout.decode("utf-8")
                safe_text(content)
                if Path(name).suffix == ".json":
                    safe_payload(json.loads(content))
            except (ValueError, UnicodeError):
                issues.append(f"Git index English/credential/text validation failed: {name}")
        return issues
    except (OSError, ValueError, subprocess.SubprocessError):
        return ["Git index inspection failed; staged files were not verified."]


def record(
    root: Path,
    kind: str,
    summary: str,
    evidence: list[str] | None = None,
    details: dict[str, Any] | None = None,
) -> Path:
    safe_text(kind)
    safe_text(summary)
    if not summary.strip():
        raise ValueError("An English factual summary is required.")
    event: dict[str, Any] = {
        "schema_version": 1,
        "id": f"{time.time_ns():020d}-{uuid4().hex[:12]}",
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "kind": kind,
        "summary": summary,
        "git_commit": git_revision(root),
        "evidence": evidence_items(root, evidence or []),
        "details": details or {},
    }
    safe_payload(event)
    directory = contained_path(root, "planning/events")
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{event['id']}.json"
    temporary = directory / f".{event['id']}.tmp"
    try:
        with temporary.open("x", encoding="utf-8") as stream:
            json.dump(event, stream, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        # Publish a complete file without replacing any existing event.
        os.link(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return path


def read_events(root: Path) -> list[dict[str, Any]]:
    directory = contained_path(root, "planning/events")
    events: list[dict[str, Any]] = []
    for path in sorted(directory.glob("*.json")):
        if path.is_symlink():
            raise ValueError("Event files must not be symbolic links.")
        event = json.loads(path.read_text(encoding="utf-8"))
        safe_payload(event)
        if not isinstance(event, dict):
            raise ValueError("An event must be a JSON object.")
        if event.get("schema_version") != 1 or event.get("id") != path.stem:
            raise ValueError(f"Invalid event identity: {path.name}")
        if not isinstance(event.get("kind"), str) or not isinstance(event.get("details"), dict):
            raise ValueError("Invalid event kind or details.")
        if not isinstance(event.get("evidence"), list):
            raise ValueError("Event evidence must be a list.")
        events.append(event)
    return events


def milestone_state(root: Path) -> tuple[list[dict[str, Any]], dict[str, str]]:
    definitions = json.loads((root / "planning/milestones.json").read_text(encoding="utf-8"))
    if not isinstance(definitions, list) or not definitions:
        raise ValueError("Milestone definitions must be a nonempty list.")
    for item in definitions:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            raise ValueError("Invalid milestone definition.")
        if not isinstance(item.get("title"), str) or not isinstance(item.get("depends_on"), list):
            raise ValueError("Invalid milestone title or dependency list.")
        if not all(isinstance(value, str) for value in item["depends_on"]):
            raise ValueError("Milestone dependency IDs must be strings.")
    safe_payload(definitions)
    states = {item["id"]: "pending" for item in definitions}
    if len(states) != len(definitions):
        raise ValueError("Milestone IDs must be unique.")
    if any(dependency not in states for item in definitions for dependency in item["depends_on"]):
        raise ValueError("Unknown milestone dependency.")
    for event in read_events(root):
        if event["kind"] == "milestone":
            details = event["details"]
            identifier, status = details["milestone_id"], details["status"]
            if identifier not in states or status not in STATES:
                raise ValueError("Unknown milestone or invalid status in event ledger.")
            states[identifier] = status
    return definitions, states


def status_markdown(root: Path) -> str:
    definitions, states = milestone_state(root)
    lines = [
        "# Milestone status",
        "",
        "Generated from milestones.json and the event ledger.",
        "Run `python3 scripts/workflow.py status` to refresh. Do not edit this view by hand.",
        "",
        "| ID | Milestone | Status |",
        "| --- | --- | --- |",
    ]
    lines.extend(
        f"| {item['id']} | {item['title']} | {states[item['id']]} |" for item in definitions
    )
    lines.extend(
        ["", "Foundation completion does not establish agent or deployment readiness.", ""]
    )
    return "\n".join(lines)


def refresh_status(root: Path) -> None:
    path = contained_path(root, "planning/STATUS.md")
    temp = path.with_name(f".status-{uuid4().hex}.tmp")
    temp.write_text(status_markdown(root), encoding="utf-8")
    temp.replace(path)


def update_milestone(
    root: Path, identifier: str, status: str, summary: str, evidence: list[str]
) -> Path:
    definitions, states = milestone_state(root)
    definition = next((item for item in definitions if item["id"] == identifier), None)
    if definition is None or status not in STATES:
        raise ValueError("Unknown milestone or invalid status.")
    if status == "complete":
        if not evidence:
            raise ValueError("Completing a milestone requires existing evidence.")
        if any(states[dependency] != "complete" for dependency in definition["depends_on"]):
            raise ValueError("Complete prerequisite milestones first.")
    if states[identifier] == "complete" and status != "complete":
        if any(
            identifier in item["depends_on"] and states[item["id"]] == "complete"
            for item in definitions
        ):
            raise ValueError("Reopen completed dependents before reopening this milestone.")
    path = record(
        root,
        "milestone",
        summary,
        evidence,
        {"milestone_id": identifier, "previous_status": states[identifier], "status": status},
    )
    refresh_status(root)
    return path


def inspect_scaffold(root: Path) -> list[str]:
    issues = inspect_git_index(root)
    for name in REQUIRED:
        if not (root / name).is_file():
            issues.append(f"Missing required foundation file: {name}")
    for directory, folders, files in os.walk(root, followlinks=False):
        for folder in folders:
            candidate = Path(directory) / folder
            if candidate.is_symlink():
                issues.append(f"Symbolic link is not self-contained: {candidate.relative_to(root)}")
        folders[:] = [
            name
            for name in folders
            if not ignored_directory(Path(directory) / name)
            and not (Path(directory) / name).is_symlink()
        ]
        for filename in files:
            path = Path(directory) / filename
            if ignored_local_file(path):
                continue  # The independent index scan still checks force-added private files.
            relative = path.relative_to(root).as_posix()
            if path.is_symlink():
                issues.append(f"Symbolic link is not self-contained: {relative}")
                continue
            try:
                safe_text(relative)
                content = path.read_text(encoding="utf-8")
                safe_text(content)
                if path.suffix == ".json":
                    safe_payload(json.loads(content))
            except (ValueError, UnicodeError):
                issues.append(f"English/credential/text validation failed: {relative}")
    try:
        for event in read_events(root):
            for evidence in event["evidence"]:
                current = evidence_items(root, [evidence["path"]])[0]
                if current["sha256"] != evidence["sha256"]:
                    issues.append(f"Evidence changed after recording: {evidence['path']}")
        expected_status = status_markdown(root)
        status_path = root / "planning/STATUS.md"
        if not status_path.is_file():
            issues.append("Milestone status view is missing; run the status command.")
        elif status_path.read_text(encoding="utf-8") != expected_status:
            issues.append("Milestone status view is stale; run the status command.")
    except (ValueError, KeyError, OSError, TypeError):
        issues.append("Planning state or evidence ledger is invalid.")
    safe_issues = []
    for issue in issues:
        diagnostic = issue.encode("ascii", errors="backslashreplace").decode("ascii")
        for pattern in SECRET_PATTERNS:
            diagnostic = pattern.sub("[REDACTED]", diagnostic)
        safe_issues.append(diagnostic)
    return sorted(set(safe_issues))


def scaffold_report(issues: list[str]) -> dict[str, Any]:
    return {
        "scope": "Foundation structure, ASCII guard, known-secret patterns, ledger integrity",
        "passed": not issues,
        "issues": issues,
        "limitations": "Not a natural-language proof, exhaustive security scan, or agent test.",
    }


def check(root: Path, persist: bool = True) -> int:
    """Inspect the foundation. With persist False, nothing is written (CI-safe form)."""
    issues = inspect_scaffold(root)
    report = scaffold_report(issues)
    if not persist:
        print(json.dumps(report, indent=2))
        return int(bool(issues))
    identifier = f"{time.time_ns()}-{uuid4().hex[:8]}"
    relative = f"planning/evidence/scaffold-check-{identifier}.json"
    path = contained_path(root, relative)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    record(
        root,
        "verification",
        "Foundation check passed."
        if not issues
        else "Foundation check failed; inspect the linked report.",
        [relative],
    )
    print(json.dumps(report, indent=2))
    return int(bool(issues))


def export_evidence(root: Path, destination: str) -> int:
    """Validate all inputs before exporting safe snapshots to a new local directory."""
    safe_text(destination)
    relative = Path(destination)
    if len(relative.parts) < 2 or relative.parts[0] != ".artifacts":
        raise ValueError("Evidence exports must use a new directory inside .artifacts.")
    output = contained_path(root, destination)
    if output.exists():
        raise ValueError("Evidence export destination already exists.")
    if inspect_scaffold(root):
        raise ValueError("Evidence export refused because foundation validation failed.")
    snapshots: dict[Path, bytes] = {}
    for category in ("events", "evidence"):
        directory = contained_path(root, f"planning/{category}")
        for candidate in sorted(directory.glob("*.json")):
            source = contained_path(root, candidate.relative_to(root).as_posix())
            safe_text(candidate.name)
            content = source.read_bytes()
            safe_text(content.decode("utf-8"))
            safe_payload(json.loads(content))
            snapshots[Path(category) / candidate.name] = content
    if not snapshots:
        raise ValueError("No verified JSON evidence is available to export.")
    # All payloads are validated and buffered before any destination file is created.
    output.mkdir(parents=True, exist_ok=False)
    for name, content in snapshots.items():
        path = output / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    return len(snapshots)


def run_command(root: Path, label: str, command: list[str]) -> int:
    if command and command[0] == "--":
        command = command[1:]
    if not command:
        raise ValueError("Provide a command after --.")
    safe_text(label)
    executable = Path(command[0]).name
    safe_text(executable)
    run_id = uuid4().hex
    details: dict[str, Any] = {
        "run_id": run_id,
        "label": label,
        "executable": executable,
        "capture_policy": "Arguments, environment, stdout, and stderr are not persisted.",
        "git_dirty": git_dirty(root),
        "source_files": source_digests(root),
    }
    record(root, "command_started", f"Started command: {label}.", details=details)
    started = time.monotonic()
    try:
        result = subprocess.run(command, cwd=root, check=False)
        code = result.returncode
    except OSError:
        code = 127
    except KeyboardInterrupt:
        code = 130
    details = dict(details, exit_code=code, duration_seconds=round(time.monotonic() - started, 3))
    record(
        root, "command_finished", f"Finished command: {label}; exit code {code}.", details=details
    )
    return code if code >= 0 else 128 - code


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    checker = sub.add_parser("check", help="Check foundation files and persist a factual report.")
    checker.add_argument(
        "--no-record",
        action="store_true",
        help="Print the report and return its exit code without writing an event or evidence.",
    )
    sub.add_parser("status", help="Regenerate the milestone view from saved events.")
    export = sub.add_parser("export-evidence", help="Export only fully validated JSON evidence.")
    export.add_argument("--destination", required=True)
    entry = sub.add_parser("record", help="Record an English factual development event.")
    entry.add_argument(
        "--kind", choices=["change", "decision", "verification", "prompt", "note"], required=True
    )
    entry.add_argument("--summary", required=True)
    entry.add_argument("--evidence", action="append", default=[])
    milestone = sub.add_parser("milestone", help="Record an evidenced milestone transition.")
    milestone.add_argument("--id", required=True)
    milestone.add_argument("--status", choices=sorted(STATES), required=True)
    milestone.add_argument("--summary", required=True)
    milestone.add_argument("--evidence", action="append", default=[])
    run = sub.add_parser("run", help="Execute a command and save safe start/finish metadata.")
    run.add_argument("--label", required=True)
    run.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    try:
        if args.action == "check":
            return check(ROOT, persist=not args.no_record)
        if args.action == "status":
            refresh_status(ROOT)
            print(status_markdown(ROOT), end="")
        elif args.action == "record":
            print(record(ROOT, args.kind, args.summary, args.evidence).relative_to(ROOT))
        elif args.action == "milestone":
            print(
                update_milestone(
                    ROOT, args.id, args.status, args.summary, args.evidence
                ).relative_to(ROOT)
            )
        elif args.action == "export-evidence":
            count = export_evidence(ROOT, args.destination)
            print(f"Exported {count} verified JSON evidence files.")
        elif args.action == "run":
            return run_command(ROOT, args.label, args.command)
    except (ValueError, OSError, KeyError, TypeError):
        print(
            "Workflow failed. Check English text, relative paths, evidence, and planning state.",
            file=sys.stderr,
        )
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
