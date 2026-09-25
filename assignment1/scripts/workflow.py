"""Record factual development events without dependencies outside Assignment 1."""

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
from pathlib import Path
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
}
STATES = {"pending", "in_progress", "complete", "blocked"}
REQUIRED = [
    "AGENTS.md",
    "README.md",
    "PROCESS_LOG.md",
    "pyproject.toml",
    "main.py",
    "deploy.sh",
    ".gitignore",
    ".dockerignore",
    ".gcloudignore",
    ".env.example",
    "planning/milestones.json",
    "planning/MILESTONES.md",
    "planning/REQUIREMENTS.md",
    "planning/TEST_PLAN.md",
    "planning/README.md",
    "planning/STATUS.md",
]
SECRET_PATTERNS = [
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\btvly-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}"),
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
]


def safe_text(value: str) -> None:
    """Apply conservative submission character and known-secret checks."""
    if not value.isascii():
        raise ValueError("Use English ASCII text in submission records.")
    if any(pattern.search(value) for pattern in SECRET_PATTERNS):
        raise ValueError("Potential credential detected; nothing should be persisted.")


def safe_payload(value: object) -> None:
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
    result = []
    for name in names:
        safe_text(name)
        path = contained_path(root, name)
        if path == root / "planning/STATUS.md":
            raise ValueError("Generated milestone status is not immutable verification evidence.")
        if not path.is_file():
            raise ValueError(f"Evidence file does not exist: {name}")
        if path.name.startswith(".env") or path.suffix in {".pem", ".key"}:
            raise ValueError("Credential files cannot be evidence.")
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


def record(
    root: Path,
    kind: str,
    summary: str,
    evidence: list[str] | None = None,
    details: dict | None = None,
) -> Path:
    safe_text(kind)
    safe_text(summary)
    if not summary.strip():
        raise ValueError("An English factual summary is required.")
    event = {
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


def read_events(root: Path) -> list[dict]:
    directory = contained_path(root, "planning/events")
    events = []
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


def milestone_state(root: Path) -> tuple[list[dict], dict[str, str]]:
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
    issues = []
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
            if name not in IGNORED and not (Path(directory) / name).is_symlink()
        ]
        for filename in files:
            path = Path(directory) / filename
            if filename == ".DS_Store" or filename.endswith((".pyc", ".pyo")):
                continue
            if filename.startswith(".env") and filename != ".env.example":
                continue  # Local secrets are permitted but must be excluded from Git and exports.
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
        if (root / "planning/STATUS.md").read_text(encoding="utf-8") != status_markdown(root):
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


def check(root: Path) -> int:
    issues = inspect_scaffold(root)
    identifier = f"{time.time_ns()}-{uuid4().hex[:8]}"
    relative = f"planning/evidence/scaffold-check-{identifier}.json"
    report = {
        "scope": "Foundation structure, ASCII guard, known-secret patterns, ledger integrity",
        "passed": not issues,
        "issues": issues,
        "limitations": "Not a natural-language proof, exhaustive security scan, or agent test.",
    }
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


def run_command(root: Path, label: str, command: list[str]) -> int:
    if command and command[0] == "--":
        command = command[1:]
    if not command:
        raise ValueError("Provide a command after --.")
    safe_text(label)
    executable = Path(command[0]).name
    safe_text(executable)
    run_id = uuid4().hex
    details = {
        "run_id": run_id,
        "label": label,
        "executable": executable,
        "capture_policy": "Arguments, environment, stdout, and stderr are not persisted.",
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
    sub.add_parser("check", help="Check foundation files and persist a factual report.")
    sub.add_parser("status", help="Regenerate the milestone view from saved events.")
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
            return check(ROOT)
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
