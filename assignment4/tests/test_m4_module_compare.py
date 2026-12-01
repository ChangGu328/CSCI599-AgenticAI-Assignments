"""Fixtures for the scope and authorship of the M4 originality report (no sample code)."""

from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import module_compare
import sample_scan


class ComparedModulesTest(unittest.TestCase):
    """Checks: T-OBJ-05"""

    def test_clean_preview_does_not_claim_an_exit_commit_or_pending_authorship(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sample = b"public_sample_marker = 1\n"
            (root / "sample.py").write_bytes(sample)
            manifest = root / "manifest.json"
            manifest.write_text(
                json.dumps(
                    {
                        "schema": "a4-template-corpus/1",
                        "templates": [
                            {
                                "path": "sample.py",
                                "sha256": hashlib.sha256(sample).hexdigest(),
                                "source": "https://example.org/sample.py",
                            }
                        ],
                    }
                ),
                encoding="ascii",
            )
            common = ["--base", "base", "--worktree-preview", "--corpus", str(manifest), "--corpus-root", str(root)]
            with (
                mock.patch.object(module_compare, "git", return_value="head"),
                mock.patch.object(module_compare, "changed_modules", return_value={}),
                mock.patch.object(module_compare, "pending_modules", return_value={"src/new.py"}),
                mock.patch.object(module_compare, "working_file", return_value=b"local_marker = 2\n"),
            ):
                report = root / "preview.json"
                self.assertEqual(module_compare.main([*common, "--check", "T-OBJ-07", "--report", str(report)]), 0)
                preview = json.loads(report.read_bytes())
                self.assertTrue(preview["comparison_clean"])
                self.assertFalse(preview["passed"])
                self.assertEqual(preview["schema"], "a4-originality-preview/1")
                self.assertIsNone(preview["modules"][0]["model_written"])
                self.assertEqual(len(preview["modules"][0]["comparisons"]), 1)
                partial = root / "incomplete.json"
                self.assertEqual(module_compare.main([*common, "--check", "T-OBJ-05", "--report", str(partial)]), 1)
                self.assertFalse(json.loads(partial.read_bytes())["comparison_clean"])

    def test_shared_runs_require_the_actual_source_url_not_a_url_prefix(self) -> None:
        source = "https://example.org/author/sample.py"
        joined = [f"v{i} = {i}" for i in range(15)]
        template = sample_scan.Template("sample.py", "fixture", source, "code", tuple(joined[:6]))
        for url, good in ((source, True), ("https://example.org/author", False)):
            body = (f"# Adapted from {url} {chr(0x2014)} Fixture test only.\n" + "\n".join(joined)).encode()
            _, findings = module_compare.compare("demo.py", body, [template])
            self.assertEqual(not findings, good)

    def test_lists_tests_and_schemas_and_preserves_paths_with_spaces(self) -> None:
        def recorded_git(*args: str) -> str:
            if args[0] == "merge-base":
                return "base\n"
            if args[0] == "rev-list":
                return "commit-a\n"
            if "--format=%(trailers:only,unfold)" in args:
                return "AI-Tool: Example coding agent (example model)\n"
            self.assertIn("-z", args)
            return (
                "assignment4/tests/test_fixture.py\0assignment4/src/a space.py\0"
                "assignment4/src/desk/schemas/fixed.json\0assignment4/planning/notes.md\0"
            )

        with mock.patch.object(module_compare, "git", side_effect=recorded_git):
            modules = module_compare.changed_modules("base", "head", module_compare.DEFAULT_PREFIXES)
        self.assertEqual(set(modules), {"tests/test_fixture.py", "src/a space.py", "src/desk/schemas/fixed.json"})
        self.assertTrue(modules["tests/test_fixture.py"][0]["model_written"])
        self.assertFalse(modules["src/desk/schemas/fixed.json"][0]["model_written"])
        self.assertIsNotNone(module_compare.MODEL_TRAILER.search("Co-Authored-By: Claude Opus 5"))
        self.assertIsNone(module_compare.MODEL_TRAILER.search("Reviewed-by: a human reviewer"))
