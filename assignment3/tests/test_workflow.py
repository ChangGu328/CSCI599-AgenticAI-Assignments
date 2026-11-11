"""Exercise the foundation workflow using temporary, standalone assignments."""

from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import io
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "workflow.py"
SPEC = importlib.util.spec_from_file_location("assignment_workflow", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
workflow = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(workflow)

# The only Python source in the fixture assignment built by setUp.
SOURCE = "scripts/workflow.py"


class WorkflowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="a3-workflow-test-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        for name in workflow.REQUIRED:
            if name == "planning/milestones.json":
                continue
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            # scripts/workflow.py is the one Python source of the fixture assignment.
            fixture = "# Source fixture.\n" if name.endswith(".py") else "Standalone fixture.\n"
            path.write_text(fixture, encoding="utf-8")
        definitions = [
            {"id": "M0", "title": "Foundation", "depends_on": []},
            {"id": "M1", "title": "Compatibility", "depends_on": ["M0"]},
        ]
        (self.root / "planning/milestones.json").write_text(
            json.dumps(definitions), encoding="utf-8"
        )
        workflow.refresh_status(self.root)

    def write_evidence(self, name: str = "evidence.txt", text: str = "Observed result.\n") -> str:
        path = self.root / "planning/evidence" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path.relative_to(self.root).as_posix()

    def events(self) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = workflow.read_events(self.root)
        return events

    def test_records_have_unique_ids_and_work_without_git_metadata(self) -> None:
        first = workflow.record(self.root, "note", "Created a standalone fixture.")
        second = workflow.record(self.root, "note", "Inspected the standalone fixture.")
        events = self.events()
        self.assertNotEqual(first.name, second.name)
        self.assertEqual(len(events), 2)
        self.assertFalse((self.root / ".git").exists())
        for event, path in zip(events, (first, second), strict=True):
            self.assertEqual(event["id"], path.stem)
            self.assertEqual(event["schema_version"], 1)
            self.assertIsNone(event["git_commit"])
            self.assertTrue(event["timestamp_utc"].endswith("+00:00"))
        self.assertEqual(workflow.inspect_scaffold(self.root), [])

    def test_evidence_hash_detects_changes_after_recording(self) -> None:
        evidence = self.write_evidence()
        workflow.record(self.root, "verification", "Observed a result.", [evidence])
        item = self.events()[0]["evidence"][0]
        original = (self.root / evidence).read_bytes()
        self.assertEqual(item["sha256"], hashlib.sha256(original).hexdigest())
        self.assertEqual(workflow.inspect_scaffold(self.root), [])
        (self.root / evidence).write_text("Changed result.\n", encoding="utf-8")
        self.assertIn(
            f"Evidence changed after recording: {evidence}",
            workflow.inspect_scaffold(self.root),
        )

    def test_evidence_rejects_absolute_traversal_symlink_and_credential_paths(self) -> None:
        evidence = self.write_evidence()
        target = self.root / evidence
        (self.root / "linked.txt").symlink_to(target)
        (self.root / "linked-directory").symlink_to(target.parent, target_is_directory=True)
        (self.root / ".env").write_text("LOCAL_ONLY=value\n", encoding="utf-8")
        (self.root / "identity.pem").write_text("Fixture text.\n", encoding="utf-8")
        names = [
            str(target),
            "../outside.txt",
            "planning/../README.md",
            "linked.txt",
            "linked-directory/evidence.txt",
            ".env",
            "identity.pem",
        ]
        for name in names:
            with self.subTest(path=name), self.assertRaises(ValueError):
                workflow.record(self.root, "verification", "Attempted invalid evidence.", [name])
        self.assertEqual(self.events(), [])

    def test_record_rejects_non_ascii_before_persistence(self) -> None:
        non_english = chr(0x4E2D) + chr(0x6587)
        with self.assertRaises(ValueError):
            workflow.record(self.root, "note", non_english)
        with self.assertRaises((ValueError, TypeError)):
            workflow.record(
                self.root, "note", "Rejected nested content.", details={"values": (non_english,)}
            )
        self.assertEqual(self.events(), [])

    def test_escaped_json_non_english_evidence_is_rejected(self) -> None:
        payload = json.dumps({"note": chr(0x4E2D)}, ensure_ascii=True)
        self.assertTrue(payload.isascii())
        evidence = self.write_evidence("escaped.json", payload)
        with self.assertRaises(ValueError):
            workflow.record(self.root, "verification", "Attempted escaped content.", [evidence])
        self.assertEqual(self.events(), [])

    def test_known_tokens_are_not_persisted_in_events(self) -> None:
        tokens = ["sk-" + "A" * 24, "tvly-" + "B" * 24, "ghp" + "_" + "C" * 24]
        for token in tokens:
            with self.subTest(prefix=token[:4]), self.assertRaises(ValueError):
                workflow.record(self.root, "note", "Rejected credential: " + token)
            with self.assertRaises(ValueError):
                workflow.record(self.root, "note", "Rejected detail.", details={"value": token})
            with self.assertRaises((ValueError, TypeError)):
                workflow.record(
                    self.root, "note", "Rejected nested detail.", details={"values": (token,)}
                )
            evidence = self.write_evidence("unsafe.txt", token)
            with self.assertRaises(ValueError):
                workflow.record(self.root, "verification", "Rejected evidence.", [evidence])
            (self.root / evidence).unlink()
        self.assertEqual(self.events(), [])
        for path in self.root.rglob("*"):
            if path.is_file():
                self.assertTrue(all(token not in path.read_text() for token in tokens))

    def test_scaffold_check_detects_raw_and_escaped_non_english_content(self) -> None:
        non_english = chr(0x4E2D)
        self.write_evidence("raw.txt", non_english)
        self.write_evidence("encoded.json", json.dumps({"text": non_english}))
        issues = workflow.inspect_scaffold(self.root)
        self.assertIn(
            "English/credential/text validation failed: planning/evidence/raw.txt", issues
        )
        self.assertIn(
            "English/credential/text validation failed: planning/evidence/encoded.json", issues
        )

    def test_successful_command_records_only_safe_metadata(self) -> None:
        argument = "sk-" + "D" * 24
        program = (
            "import sys; print('unrecorded_stdout_marker'); "
            "print('unrecorded_stderr_marker', file=sys.stderr)"
        )
        code = workflow.run_command(
            self.root, "Standalone success", ["--", sys.executable, "-c", program, argument]
        )
        self.assertEqual(code, 0)
        events = self.events()
        self.assertEqual(
            [event["kind"] for event in events], ["command_started", "command_finished"]
        )
        self.assertEqual(events[0]["details"]["run_id"], events[1]["details"]["run_id"])
        self.assertEqual(events[1]["details"]["exit_code"], 0)
        self.assertGreaterEqual(events[1]["details"]["duration_seconds"], 0)
        saved = json.dumps(events)
        for private_value in (
            argument,
            program,
            "unrecorded_stdout_marker",
            "unrecorded_stderr_marker",
        ):
            self.assertNotIn(private_value, saved)

    def test_failed_command_retains_its_exit_code(self) -> None:
        code = workflow.run_command(
            self.root, "Expected failure", [sys.executable, "-c", "raise SystemExit(7)"]
        )
        self.assertEqual(code, 7)
        self.assertEqual(self.events()[-1]["details"]["exit_code"], 7)
        self.assertEqual(len(self.events()), 2)

    def test_missing_executable_is_recorded_as_failure(self) -> None:
        missing = self.root / "missing-executable"
        self.assertEqual(workflow.run_command(self.root, "Missing executable", [str(missing)]), 127)
        events = self.events()
        self.assertEqual(len(events), 2)
        self.assertEqual(events[-1]["details"]["exit_code"], 127)
        self.assertNotIn(str(self.root), json.dumps(events))

    def test_empty_command_is_rejected_without_recording_a_run(self) -> None:
        for command in ([], ["--"]):
            with self.subTest(command=command), self.assertRaises(ValueError):
                workflow.run_command(self.root, "No command", command)
        self.assertEqual(self.events(), [])

    def test_completing_milestone_requires_evidence(self) -> None:
        with self.assertRaises(ValueError):
            workflow.update_milestone(self.root, "M0", "complete", "Unproven completion.", [])
        with self.assertRaises(ValueError):
            workflow.update_milestone(
                self.root, "M0", "complete", "Missing evidence.", ["missing.txt"]
            )
        self.assertEqual(workflow.milestone_state(self.root)[1]["M0"], "pending")
        self.assertEqual(self.events(), [])

    def test_completing_milestone_requires_completed_dependencies(self) -> None:
        evidence = self.write_evidence()
        with self.assertRaises(ValueError):
            workflow.update_milestone(
                self.root, "M1", "complete", "Premature completion.", [evidence]
            )
        workflow.update_milestone(self.root, "M0", "in_progress", "Started foundation.", [])
        with self.assertRaises(ValueError):
            workflow.update_milestone(self.root, "M1", "complete", "Still premature.", [evidence])
        self.assertEqual(workflow.milestone_state(self.root)[1]["M1"], "pending")

    def test_status_derives_from_ledger_and_can_be_regenerated(self) -> None:
        evidence = self.write_evidence()
        workflow.update_milestone(self.root, "M0", "complete", "Verified foundation.", [evidence])
        workflow.update_milestone(self.root, "M1", "in_progress", "Started compatibility.", [])
        expected = {"M0": "complete", "M1": "in_progress"}
        self.assertEqual(workflow.milestone_state(self.root)[1], expected)
        status = self.root / "planning/STATUS.md"
        status.write_text("Manual inaccurate status.\n", encoding="utf-8")
        self.assertEqual(workflow.milestone_state(self.root)[1], expected)
        self.assertIn(
            "Milestone status view is stale; run the status command.",
            workflow.inspect_scaffold(self.root),
        )
        workflow.refresh_status(self.root)
        self.assertEqual(status.read_text(), workflow.status_markdown(self.root))
        self.assertEqual(workflow.inspect_scaffold(self.root), [])

    def test_completed_dependency_cannot_reopen_until_dependents_reopen(self) -> None:
        evidence = self.write_evidence()
        for identifier in ("M0", "M1"):
            workflow.update_milestone(
                self.root, identifier, "complete", "Verified milestone.", [evidence]
            )
        with self.assertRaises(ValueError):
            workflow.update_milestone(self.root, "M0", "in_progress", "Revisit foundation.", [])
        workflow.update_milestone(self.root, "M1", "in_progress", "Revisit compatibility.", [])
        workflow.update_milestone(self.root, "M0", "in_progress", "Revisit foundation.", [])
        self.assertEqual(
            workflow.milestone_state(self.root)[1], {"M0": "in_progress", "M1": "in_progress"}
        )

    def test_check_persists_failure_for_non_english_filename(self) -> None:
        filename = chr(0x4E2D) + ".txt"
        (self.root / filename).write_text("ASCII file content.\n", encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(workflow.check(self.root), 1)
        events = self.events()
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["kind"], "verification")
        self.assertIn("failed", events[0]["summary"])
        report = json.loads((self.root / events[0]["evidence"][0]["path"]).read_text())
        self.assertFalse(report["passed"])
        self.assertTrue(all(issue.isascii() for issue in report["issues"]))

    def test_check_records_failure_for_non_object_event_json(self) -> None:
        directory = self.root / "planning/events"
        directory.mkdir(parents=True, exist_ok=True)
        corrupt = directory / "corrupt.json"
        payloads: tuple[Any, ...] = ([], None)
        for payload in payloads:
            with self.subTest(payload=payload):
                corrupt.write_text(json.dumps(payload), encoding="utf-8")
                with self.assertRaises(ValueError):
                    workflow.read_events(self.root)
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(workflow.check(self.root), 1)
                corrupt.unlink()
                event = self.events()[-1]
                self.assertEqual(event["kind"], "verification")
                self.assertIn("failed", event["summary"])
                report = json.loads((self.root / event["evidence"][0]["path"]).read_text())
                self.assertFalse(report["passed"])
                self.assertIn("Planning state or evidence ledger is invalid.", report["issues"])

    def test_check_records_failure_for_object_milestone_definitions(self) -> None:
        definitions = self.root / "planning/milestones.json"
        definitions.write_text(json.dumps({"M0": "Invalid definition shape"}), encoding="utf-8")
        with self.assertRaises(ValueError):
            workflow.milestone_state(self.root)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(workflow.check(self.root), 1)
        event = self.events()[-1]
        self.assertEqual(event["kind"], "verification")
        self.assertIn("failed", event["summary"])
        report = json.loads((self.root / event["evidence"][0]["path"]).read_text())
        self.assertFalse(report["passed"])
        self.assertIn("Planning state or evidence ledger is invalid.", report["issues"])

    def git(self, *arguments: str) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(["git", *arguments], cwd=self.root, capture_output=True, check=True)

    def test_additional_credentials_are_rejected_without_persistence(self) -> None:
        candidates = [
            "github_pat" + "_" + "A" * 40,
            "AI" + "za" + "B" * 35,
            "AI" + "za" + "B" * 34 + "-",
            "https://fixture-user:" + "fixture-password@example.invalid/path",
        ]
        for candidate in candidates:
            with self.subTest(kind=candidate[:4]), self.assertRaises(ValueError):
                workflow.record(self.root, "note", "Unsafe input: " + candidate)
        self.assertEqual(self.events(), [])

    def test_standalone_private_files_are_excluded_but_env_example_is_checked(self) -> None:
        private_paths = [
            ".env",
            ".env.local",
            ".envrc",
            ".netrc",
            "identity.pem",
            "identity.key",
            "identity.p12",
            "identity.pfx",
            "credentials.json",
            "service_account_test.json",
            "application_default_credentials.json",
            "client_secret_test.json",
            "runtime.log",
            "runtime.log.1",
            ".codex/auth.json",
            ".codex/history.jsonl",
            ".codex/state_test.sqlite",
            ".claude/.credentials.json",
            ".claude/settings.local.json",
            ".claude/history.jsonl",
            "cache.db-wal",
        ]
        private_content = b"\xff" + ("sk-" + "F" * 24).encode("ascii")
        for name in private_paths:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(private_content)
        self.assertEqual(workflow.inspect_scaffold(self.root), [])
        (self.root / ".env.example").write_text("TOKEN=" + "sk-" + "G" * 24)
        self.assertIn(
            "English/credential/text validation failed: .env.example",
            workflow.inspect_scaffold(self.root),
        )

    def test_local_private_files_cannot_become_evidence(self) -> None:
        names = [".codex/auth.json", "credentials.json", ".private/summary.json", "runtime.log"]
        for name in names:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('{"private": "placeholder"}\n')
            with self.subTest(path=name), self.assertRaises(ValueError):
                workflow.record(self.root, "verification", "Rejected private reference.", [name])
        self.assertEqual(self.events(), [])

    def test_standalone_inspection_does_not_require_git_executable(self) -> None:
        with patch.object(workflow.subprocess, "run", side_effect=FileNotFoundError):
            self.assertEqual(workflow.inspect_scaffold(self.root), [])

    def test_git_index_checks_ignored_and_staged_only_credentials(self) -> None:
        self.git("init", "--quiet")
        (self.root / ".gitignore").write_text(".env\n.artifacts/\n**/.codex/auth.json\n")
        secret = "github_pat" + "_" + "C" * 40
        (self.root / ".env").write_text("TOKEN=" + secret)
        artifact = self.root / ".artifacts" / "cached.py"
        artifact.parent.mkdir()
        artifact.write_text("# Local cache fixture.\n")
        staged = self.root / "staged.json"
        staged.write_text(json.dumps({"token": secret}))
        auth = self.root / ".codex/auth.json"
        auth.parent.mkdir()
        auth.write_text(json.dumps({"token": secret}))
        self.git(
            "add", "--force", ".env", ".artifacts/cached.py", ".codex/auth.json", "staged.json"
        )
        staged.write_text('{"token": "removed from working tree"}\n')
        issues = workflow.inspect_scaffold(self.root)
        for path in (".env", ".artifacts/cached.py", ".codex/auth.json"):
            self.assertIn(f"Git tracks an ignored path: {path}", issues)
        self.assertIn("Git index English/credential/text validation failed: staged.json", issues)
        self.assertNotIn(secret, json.dumps(issues))

    def test_git_index_checks_json_decoded_content(self) -> None:
        self.git("init", "--quiet")
        encoded = self.root / "encoded.json"
        encoded.write_text(json.dumps({"note": chr(0x4E2D)}, ensure_ascii=True))
        self.git("add", "encoded.json")
        encoded.write_text('{"note": "Safe working copy"}\n')
        self.assertIn(
            "Git index English/credential/text validation failed: encoded.json",
            workflow.inspect_scaffold(self.root),
        )

    def test_git_index_is_scoped_to_assignment_directory(self) -> None:
        self.git("init", "--quiet")
        outer = self.root
        inner = outer / "assignment3"
        inner.mkdir()
        (outer / "outside.txt").write_text("sk-" + "D" * 24)
        (inner / "safe.txt").write_text("Assignment fixture.\n")
        self.git("add", "outside.txt", "assignment3/safe.txt")
        self.assertEqual(workflow.inspect_git_index(inner), [])

    def test_export_copies_only_validated_json_snapshots(self) -> None:
        evidence = self.write_evidence("result.json", '{"passed": true}\n')
        event = workflow.record(self.root, "verification", "Verified fixture.", [evidence])
        count = workflow.export_evidence(self.root, ".artifacts/safe-export")
        output = self.root / ".artifacts/safe-export"
        self.assertEqual(count, 2)
        self.assertEqual((output / "events" / event.name).read_bytes(), event.read_bytes())
        self.assertEqual(
            (output / "evidence/result.json").read_bytes(), (self.root / evidence).read_bytes()
        )
        self.assertEqual(len(list(output.rglob("*.json"))), 2)

    def test_export_rejects_unsafe_unreferenced_json_before_any_write(self) -> None:
        self.write_evidence("first-safe.json", '{"passed": true}\n')
        self.write_evidence("last-unsafe.json", json.dumps({"key": "sk-" + "E" * 24}))
        with self.assertRaises(ValueError):
            workflow.export_evidence(self.root, ".artifacts/blocked-export")
        self.assertFalse((self.root / ".artifacts").exists())

    def test_export_rejects_changed_ledger_evidence_before_any_write(self) -> None:
        evidence = self.write_evidence("result.json", '{"passed": true}\n')
        workflow.record(self.root, "verification", "Verified fixture.", [evidence])
        (self.root / evidence).write_text('{"passed": false}\n')
        with self.assertRaises(ValueError):
            workflow.export_evidence(self.root, ".artifacts/changed-export")
        self.assertFalse((self.root / ".artifacts").exists())

    def test_export_rejects_invalid_existing_and_symlink_destinations(self) -> None:
        self.write_evidence("result.json", '{"passed": true}\n')
        existing = self.root / ".artifacts/existing"
        existing.mkdir(parents=True)
        marker = existing / "preserve.txt"
        marker.write_text("Preserved fixture.\n")
        (self.root / ".artifacts/link").symlink_to(existing, target_is_directory=True)
        destinations = [
            "outside",
            ".artifacts",
            "../outside",
            str(self.root / ".artifacts/absolute"),
            ".artifacts/existing",
            ".artifacts/link/nested",
            ".artifacts/../outside",
        ]
        for destination in destinations:
            with self.subTest(path=destination), self.assertRaises(ValueError):
                workflow.export_evidence(self.root, destination)
        self.assertEqual(marker.read_text(), "Preserved fixture.\n")
        self.assertEqual(list(existing.iterdir()), [marker])

    def test_standalone_source_hashes_exclude_private_directories(self) -> None:
        private_folders = [
            ".private",
            ".local",
            "secrets",
            "credentials",
            "logs",
            "raw_logs",
            "traces",
            "raw_traces",
            "env",
            ".aws",
            ".azure",
            ".ssh",
            ".gcloud",
            ".kube",
            ".tox",
            ".nox",
            ".hypothesis",
            ".config/gcloud",
            ".config/gh",
            ".codex/sessions",
            ".codex/archived_sessions",
            ".codex/log",
            ".claude/projects",
            "sample.egg-info",
        ]
        for folder in private_folders:
            path = self.root / folder / "private.py"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("# Private source fixture.\n")
        kept = [SOURCE, ".codex/skills/helper.py", "app/sessions/session.py"]
        for name in kept[1:]:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("# Shared source fixture.\n")
        self.assertEqual(set(workflow.source_hashes(self.root)), set(kept))

    def test_command_records_starting_source_hashes_and_optional_dirty_state(self) -> None:
        source = self.root / SOURCE
        original = source.read_bytes()
        for folder in (".artifacts", ".venv", "__pycache__"):
            ignored = self.root / folder / "local.py"
            ignored.parent.mkdir()
            ignored.write_text("# Excluded local file.\n")
        (self.root / "linked.py").symlink_to(source)
        self.assertEqual(
            workflow.run_command(self.root, "Source snapshot", [sys.executable, "-c", "pass"]), 0
        )
        first = self.events()[0]["details"]
        self.assertIsNone(first["git_dirty"])
        self.assertNotIn("source_sha256", first)
        self.assertEqual(
            first["source_files"],
            [{"path": SOURCE, "sha256": hashlib.sha256(original).hexdigest()}],
        )
        source.write_text("# A changed source file.\n")
        self.git("init", "--quiet")
        custom = self.root / "scratch.py"
        custom.write_text("# Custom ignored source.\n")
        (self.root / ".gitignore").write_text("scratch.py\n")
        self.assertEqual(
            workflow.run_command(
                self.root, "Changed source snapshot", [sys.executable, "-c", "pass"]
            ),
            0,
        )
        latest = self.events()[-1]["details"]
        self.assertTrue(latest["git_dirty"])
        self.assertEqual([item["path"] for item in latest["source_files"]], [SOURCE])
        self.assertNotEqual(first["source_files"][0]["sha256"], latest["source_files"][0]["sha256"])

    def test_digests_never_pair_a_file_name_key_with_a_digest(self) -> None:
        # The Gitleaks generic-api-key rule matches 'test_api_x.py": "<64 hex>"', so
        # no event may store a digest as the value of a key that is a file name.
        for name in ("test_api_app.py", "auth_token_key.py", "client_secret_access.py"):
            (self.root / name).write_text("# A source with a keyword in its name.\n")
        digests = workflow.source_digests(self.root)
        self.assertEqual(len(digests), 4)
        self.assertTrue(all(set(item) == {"path", "sha256"} for item in digests))
        evidence = self.write_evidence("api-key-token-secret-report.json", '{"passed": true}\n')
        workflow.record(self.root, "verification", "Linked keyword evidence.", [evidence])
        self.assertEqual(
            workflow.run_command(self.root, "Keyword names", [sys.executable, "-c", "pass"]), 0
        )
        digest_values = 0
        for path in sorted((self.root / "planning/events").glob("*.json")):
            text = path.read_text(encoding="utf-8")
            self.assertNotRegex(text, r'"[^"\n]*[./][^"\n]*":\s*"[0-9a-f]{64}"')
            for match in re.finditer(r'"([^"\n]+)":\s*"[0-9a-f]{64}"', text):
                self.assertEqual(match.group(1), "sha256")
                digest_values += 1
        self.assertEqual(digest_values, 1 + 2 * 4)

    def test_assignment_three_credentials_are_rejected_without_persistence(self) -> None:
        # Every value is assembled at run time so that this file holds no token shape.
        candidates = {
            "nvidia": "nv" + "api-" + "A" * 48,
            "tailscale": "ts" + "key-" + "auth-" + "k" + "B" * 20 + "-" + "C" * 32,
            "telegram": "1234567890" + ":" + "AA" + "D" * 33,
            "telegram-short-id": "123456789" + ":" + "E" * 30 + "_-abc",
            "discord": "M" + "F" * 23 + "." + "G" * 6 + "." + "H" * 38,
            "google-client-secret": "GOC" + "SPX-" + "J" * 28,
            "google-refresh-token": "1" + "//" + "0" + "K" * 60,
            "private-key": "-----BEGIN " + "PRIVATE KEY-----",
            "rsa-private-key": "-----BEGIN RSA " + "PRIVATE KEY-----",
            "openssh-private-key": "-----BEGIN OPENSSH " + "PRIVATE KEY-----",
            "encrypted-private-key": "-----BEGIN ENCRYPTED " + "PRIVATE KEY-----",
            "pgp-private-key": "-----BEGIN PGP " + "PRIVATE KEY BLOCK-----",
        }
        for kind, candidate in candidates.items():
            with self.subTest(kind=kind):
                with self.assertRaises(ValueError):
                    workflow.record(self.root, "note", "Unsafe input: " + candidate)
                with self.assertRaises(ValueError):
                    workflow.record(self.root, "note", "Unsafe.", details={"value": candidate})
                evidence = self.write_evidence("unsafe.txt", "value=" + candidate + "\n")
                with self.assertRaises(ValueError):
                    workflow.record(self.root, "verification", "Unsafe evidence.", [evidence])
                self.assertIn(
                    "English/credential/text validation failed: " + evidence,
                    workflow.inspect_scaffold(self.root),
                )
                (self.root / evidence).unlink()
        self.assertEqual(self.events(), [])
        self.assertFalse((self.root / "planning/events").exists())

    def test_ordinary_project_text_is_not_mistaken_for_a_credential(self) -> None:
        digest = hashlib.sha256(b"fixture").hexdigest()
        ordinary = [
            "sha256:" + digest,
            "1762854927123456789-" + digest[:8],
            "2026-11-11T09:55:27.123456+00:00",
            "http://127.0.0.1:8642/v1/chat/completions",
            "https://example.invalid/a//b?next=1//2",
            "python3 -m unittest tests.test_workflow tests.test_ignore_policy",
            "NVIDIA_API_KEY=",
            "TELEGRAM_ALLOWED_USERS=",
            "A public key block starts with -----BEGIN PUBLIC KEY-----.",
            "Placeholders: nvapi-..., tskey-auth-..., GOCSPX-..., 1//..., 123456:ABC.",
            "mypy_extensions-1.1.0-py3-none-any.whl",
        ]
        for value in ordinary:
            with self.subTest(value=value):
                workflow.safe_text(value)

    def test_agent_credential_files_are_local_only(self) -> None:
        private_content = b"\xff" + ("nv" + "api-" + "L" * 48).encode("ascii")
        for name in ("auth.json", "google_token.json", "tailscaled.state", "deep/dir/auth.json"):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(private_content)
        self.assertEqual(workflow.inspect_scaffold(self.root), [])
        for name in ("auth.json", "google_token.json", "tailscaled.state"):
            with self.subTest(path=name), self.assertRaises(ValueError):
                workflow.record(self.root, "verification", "Rejected private reference.", [name])
        self.assertEqual(self.events(), [])

    def test_every_required_file_is_reported_when_missing(self) -> None:
        self.assertEqual(len(workflow.REQUIRED), len(set(workflow.REQUIRED)))
        for name in workflow.REQUIRED:
            if name == "planning/milestones.json":
                continue  # Its absence is reported as an invalid planning state.
            path = self.root / name
            content = path.read_bytes()
            path.unlink()
            with self.subTest(path=name):
                self.assertIn(
                    f"Missing required foundation file: {name}",
                    workflow.inspect_scaffold(self.root),
                )
            path.write_bytes(content)
        self.assertEqual(workflow.inspect_scaffold(self.root), [])

    def test_missing_status_view_is_reported_with_the_command_to_run(self) -> None:
        (self.root / "planning/STATUS.md").unlink()
        issues = workflow.inspect_scaffold(self.root)
        self.assertIn("Milestone status view is missing; run the status command.", issues)
        self.assertNotIn("Planning state or evidence ledger is invalid.", issues)
        workflow.refresh_status(self.root)
        self.assertEqual(workflow.inspect_scaffold(self.root), [])

    def test_check_without_record_writes_nothing_and_keeps_the_exit_code(self) -> None:
        def snapshot() -> list[str]:
            return sorted(path.relative_to(self.root).as_posix() for path in self.root.rglob("*"))

        before = snapshot()
        output = io.StringIO()
        with patch.object(workflow, "ROOT", self.root), contextlib.redirect_stdout(output):
            self.assertEqual(workflow.main(["check", "--no-record"]), 0)
        self.assertTrue(json.loads(output.getvalue())["passed"])
        self.assertEqual(snapshot(), before)
        (self.root / "planning/STATUS.md").write_text("Stale view.\n", encoding="utf-8")
        output = io.StringIO()
        with patch.object(workflow, "ROOT", self.root), contextlib.redirect_stdout(output):
            self.assertEqual(workflow.main(["check", "--no-record"]), 1)
        report = json.loads(output.getvalue())
        self.assertFalse(report["passed"])
        self.assertIn("Milestone status view is stale; run the status command.", report["issues"])
        self.assertEqual(snapshot(), before)
        self.assertFalse((self.root / "planning/events").exists())

    def test_command_line_reports_failure_without_echoing_the_input(self) -> None:
        candidate = "nv" + "api-" + "N" * 48
        errors = io.StringIO()
        with (
            patch.object(workflow, "ROOT", self.root),
            contextlib.redirect_stderr(errors),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            code = workflow.main(["record", "--kind", "note", "--summary", candidate])
            self.assertEqual(code, 2)
            self.assertEqual(workflow.main(["status"]), 0)
            self.assertEqual(workflow.main(["export-evidence", "--destination", "outside"]), 2)
        self.assertNotIn(candidate, errors.getvalue())
        self.assertEqual(self.events(), [])


if __name__ == "__main__":
    unittest.main()
