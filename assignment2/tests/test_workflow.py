"""Exercise the foundation workflow using temporary, standalone assignments."""

from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "workflow.py"
SPEC = importlib.util.spec_from_file_location("assignment_workflow", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
workflow = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(workflow)


class WorkflowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="a2-workflow-test-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        for name in workflow.REQUIRED:
            if name in {"planning/milestones.json", "planning/STATUS.md"}:
                continue
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            # Required JSON files must stay valid JSON for the scaffold check.
            fixture = "{}\n" if name.endswith(".json") else "Standalone fixture.\n"
            path.write_text(fixture, encoding="utf-8")
        # Assignment 2 adds main.py in a later milestone; source-hash tests need one.
        (self.root / "main.py").write_text("# Entry point fixture.\n", encoding="utf-8")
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

    def events(self) -> list[dict]:
        return workflow.read_events(self.root)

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
        for payload in ([], None):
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

    def git(self, *arguments: str) -> subprocess.CompletedProcess:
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

    def test_generated_index_directories_are_skipped_only_at_exact_root_paths(self) -> None:
        binary = bytes(range(256))
        for name in ("chroma_index/chroma.sqlite3", "data/generated/peps.sqlite"):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(binary)
        self.assertEqual(workflow.inspect_scaffold(self.root), [])
        for name in ("docs/chroma_index/stray.bin", "data/generated_extra/stray.bin"):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(binary)
            self.assertIn(
                f"English/credential/text validation failed: {name}",
                workflow.inspect_scaffold(self.root),
            )
            path.unlink()
        self.git("init", "--quiet")
        (self.root / ".gitignore").write_text("chroma_index/\n**/data/generated/\n")
        self.git("add", "--force", "chroma_index/chroma.sqlite3")
        issues = workflow.inspect_scaffold(self.root)
        self.assertIn("Git tracks an ignored path: chroma_index/chroma.sqlite3", issues)
        self.assertIn(
            "Git index English/credential/text validation failed: chroma_index/chroma.sqlite3",
            issues,
        )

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
        inner = outer / "assignment2"
        inner.mkdir()
        (outer / "outside.txt").write_text("sk-" + "D" * 24)
        (inner / "safe.txt").write_text("Assignment fixture.\n")
        self.git("add", "outside.txt", "assignment2/safe.txt")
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
        kept = ["main.py", ".codex/skills/helper.py", "app/sessions/session.py"]
        for name in kept[1:]:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("# Shared source fixture.\n")
        self.assertEqual(set(workflow.source_hashes(self.root)), set(kept))

    def test_command_records_starting_source_hashes_and_optional_dirty_state(self) -> None:
        source = self.root / "main.py"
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
            [{"path": "main.py", "sha256": hashlib.sha256(original).hexdigest()}],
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
        self.assertEqual([item["path"] for item in latest["source_files"]], ["main.py"])
        self.assertNotEqual(first["source_files"][0]["sha256"], latest["source_files"][0]["sha256"])

    def test_source_digests_never_pair_a_path_key_with_a_digest(self) -> None:
        # ADR 0037: Gitleaks' generic-api-key rule matches 'test_api_x.py": "<hex>"'.
        (self.root / "test_api_app.py").write_text("# A source whose name contains api.\n")
        digests = workflow.source_digests(self.root)
        self.assertTrue(all(set(item) == {"path", "sha256"} for item in digests))
        text = json.dumps({"source_files": digests}, indent=2, sort_keys=True)
        self.assertNotRegex(text, r'\.py":\s*"[0-9a-f]{64}"')


if __name__ == "__main__":
    unittest.main()
