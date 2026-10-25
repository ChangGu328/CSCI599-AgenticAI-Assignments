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
    "chroma_index/chroma.sqlite3",
    "data/generated/peps.sqlite",
    "data/generated/manifest.json",
)
INCLUDED = (
    ".env.example",
    "AGENTS.md",
    "README.md",
    "PROCESS_LOG.md",
    "pyproject.toml",
    "uv.lock",
    "requirements.txt",
    "Dockerfile",
    "main.py",
    "deploy.sh",
    "src/config.py",
    "src/rag/ingest.py",
    "src/eval/ragas_eval.py",
    "static/index.html",
    "static/app.js",
    "docs/architecture.md",
    "docs/evaluation.md",
    "evaluation/ragas_testset.jsonl",
    "data/corpus/manifest.json",
    "scripts/workflow.py",
    "tests/test_ignore_policy.py",
    "planning/events/reviewed-event.json",
    "planning/evidence/reviewed-report.json",
    "planning/prompts/reviewed-translation.md",
    ".codex/config.toml",
    ".codex/AGENTS.md",
    ".claude/settings.json",
    ".claude/CLAUDE.md",
)


class IgnorePolicyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.assertIsNotNone(shutil.which("git"), "Git is required to verify ignore behavior.")
        self.temporary = tempfile.TemporaryDirectory(prefix="a2-ignore-policy-")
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
        mirror = ROOT.parent / ".gitignore"
        if ROOT.name != "assignment2" or not mirror.is_file():
            self.skipTest("Standalone assignment has no semester ignore-policy mirror.")
        # Assignment 2 keeps every semester rule and adds generated retrieval paths.
        local = (ROOT / ".gitignore").read_text(encoding="utf-8")
        self.assertTrue(local.startswith(mirror.read_text(encoding="utf-8")))


if __name__ == "__main__":
    unittest.main()
