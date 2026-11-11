"""Check real Git ignore behavior without depending on the semester repository."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# These are synthetic path probes, not real credentials or private content.
EXCLUDED = (
    ".env",
    ".env.local",
    ".env.production",
    ".envrc",
    ".envrc.local",
    "secrets/token.txt",
    ".secrets/token.txt",
    "credentials/oauth.json",
    ".credentials/oauth.json",
    ".ssh/id_ed25519",
    ".aws/credentials",
    ".azure/token-cache.json",
    ".gcloud/application_default_credentials.json",
    ".kube/config",
    ".config/gcloud/application_default_credentials.json",
    ".config/gh/hosts.yml",
    ".netrc",
    ".pypirc",
    ".git-credentials",
    "identity.pem",
    "identity.key",
    "identity.p12",
    "identity.pfx",
    "id_rsa",
    "id_dsa",
    "id_ecdsa",
    "id_ed25519",
    "project-service-account-prod.json",
    "project_service_account_prod.json",
    "credentials-prod.json",
    "application_default_credentials.json",
    "client_secret_123.json",
    ".codex/auth.json",
    ".codex/history.jsonl",
    ".codex/sessions/session.jsonl",
    ".codex/archived_sessions/session.jsonl",
    ".codex/log/codex.log",
    ".codex/logs/codex.txt",
    ".codex/state_5.sqlite",
    ".claude/.credentials.json",
    ".claude/settings.local.json",
    ".claude/history.jsonl",
    ".claude/projects/private-session.jsonl",
    ".idea/workspace.xml",
    ".vscode/settings.json",
    ".DS_Store",
    "._README.md",
    "draft.swp",
    "draft.swo",
    "README.md~",
    ".venv/pyvenv.cfg",
    "venv/pyvenv.cfg",
    "env/pyvenv.cfg",
    "__pycache__/module.pyc",
    "module.pyc",
    "module.pyo",
    ".pytest_cache/state.json",
    ".ruff_cache/state.json",
    ".mypy_cache/state.json",
    ".tox/py/bin/python",
    ".nox/checks/bin/python",
    ".hypothesis/state.json",
    "node_modules/package/index.js",
    "dist/submission.zip",
    "build/output.txt",
    "package.egg-info/PKG-INFO",
    ".coverage",
    ".coverage.worker",
    "coverage.xml",
    "htmlcov/index.html",
    ".artifacts/raw.txt",
    ".local/raw-session.jsonl",
    ".private/raw-session.jsonl",
    "logs/server.txt",
    "traces/run.jsonl",
    "raw_logs/run.txt",
    "raw_traces/run.jsonl",
    "server.log",
    "server.log.1",
    "data/resources.sqlite-wal",
    "data/resources.sqlite-shm",
    "data/resources.sqlite-journal",
    "data/resources.sqlite3-wal",
    "data/resources.sqlite3-shm",
    "data/resources.sqlite3-journal",
    "data/resources.db-wal",
    "data/resources.db-shm",
    "data/resources.db-journal",
    "auth.json",
    "google_token.json",
    "tailscaled.state",
)
INCLUDED = (
    ".env.example",
    ".gitignore",
    ".gitleaks.toml",
    ".python-version",
    "AGENTS.md",
    "README.md",
    "pyproject.toml",
    "uv.lock",
    "scripts/workflow.py",
    "tests/test_workflow.py",
    "tests/test_traceability.py",
    "tests/test_ignore_policy.py",
    "planning/README.md",
    "planning/REQUIREMENTS.md",
    "planning/TEST_PLAN.md",
    "planning/MILESTONES.md",
    "planning/milestones.json",
    "planning/IMPLEMENTATION_PLAN.md",
    "planning/SUBMISSION_CHECKLIST.md",
    "planning/STATUS.md",
    "planning/events/reviewed-event.json",
    "planning/evidence/reviewed-report.json",
    "planning/prompts/reviewed-translation.md",
    "planning/decisions/0001-reviewed-decision.md",
    "docs/architecture.md",
    "data/resources.sqlite",
    "token_usage.json",
    "authorization.json",
    ".codex/config.toml",
    ".codex/AGENTS.md",
    ".claude/settings.json",
    ".claude/CLAUDE.md",
)


class IgnorePolicyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.assertIsNotNone(shutil.which("git"), "Git is required to verify ignore behavior.")
        self.temporary = tempfile.TemporaryDirectory(prefix="a3-ignore-policy-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.environment = os.environ.copy()
        for key in tuple(self.environment):
            if key.startswith("GIT_"):
                del self.environment[key]
        # Do not let personal or machine-wide Git exclusions change the result.
        self.environment["GIT_CONFIG_NOSYSTEM"] = "1"
        self.environment["GIT_CONFIG_GLOBAL"] = os.devnull
        subprocess.run(
            ["git", "init", "--quiet", str(self.root)],
            env=self.environment,
            capture_output=True,
            check=True,
        )
        shutil.copyfile(ROOT / ".gitignore", self.root / ".gitignore")

    def ignored(self, paths: tuple[str, ...]) -> set[str]:
        result = subprocess.run(
            [
                "git",
                "-c",
                "core.excludesFile=" + os.devnull,
                "check-ignore",
                "--no-index",
                "-z",
                "--stdin",
            ],
            cwd=self.root,
            env=self.environment,
            input="\0".join(paths) + "\0",
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertIn(result.returncode, (0, 1), result.stderr)
        return set(filter(None, result.stdout.split("\0")))

    def test_the_local_template_and_this_policy_are_not_ignored_in_place(self) -> None:
        self.assertTrue((ROOT / ".gitignore").read_bytes().isascii())
        self.assertEqual(set(), self.ignored((".env.example", ".gitignore", ".gitleaks.toml")))
        self.assertEqual({".env", ".env.local"}, self.ignored((".env", ".env.local")))

    def test_sensitive_and_generated_paths_are_excluded_at_every_depth(self) -> None:
        for prefix in ("", "nested/", "nested/deeper/"):
            paths = tuple(prefix + name for name in EXCLUDED)
            with self.subTest(prefix=prefix):
                self.assertEqual(set(paths), self.ignored(paths))

    def test_submission_source_data_and_reviewed_evidence_remain_trackable(self) -> None:
        for prefix in ("", "nested/", "nested/deeper/"):
            paths = tuple(prefix + name for name in INCLUDED)
            with self.subTest(prefix=prefix):
                self.assertEqual(set(), self.ignored(paths))

    def test_semester_policy_is_contained_when_mirror_is_present(self) -> None:
        parent = ROOT.parent
        mirror = parent / ".gitignore"
        # Only the semester repository counts as the parent: a standalone copy or an
        # unpacked ZIP may sit under any directory that has an unrelated .gitignore.
        in_semester_repository = (
            ROOT.name == "assignment3"
            and mirror.is_file()
            and (parent / "AGENTS.md").is_file()
            and (parent / ".git").exists()
        )
        if not in_semester_repository:
            self.skipTest("Standalone assignment has no semester ignore-policy mirror.")
        # Assignment 3 keeps every semester rule and adds its agent credential files.
        local = (ROOT / ".gitignore").read_text(encoding="utf-8")
        self.assertTrue(local.startswith(mirror.read_text(encoding="utf-8")))


if __name__ == "__main__":
    unittest.main()
