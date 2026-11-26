"""Tests of scripts/process_log_checks.py: the four process-log counters and their dry run on a skeleton log.

Standard library only. The counters run on synthetic logs; the dry run reads a throwaway Git repository that the
tests create in a temporary directory, with a fake identity, fixed dates and no global or system Git configuration,
and a fixture planning directory (template record, AI-tool inventory, ledger events). Nothing reads or writes the
repository of the assignment, and no test writes a PROCESS_LOG.md. The Git tests are skipped when git is not on
PATH.

Every test serves the dry run T-LOG-12, whose evidence is its run at the M3 exit commit; the test classes of one
counter also name the check of that counter (T-LOG-01, T-LOG-08, T-LOG-10, T-LOG-11), whose evidence is its run on
the release archive in M12 (ADR 0040, item 5).

Checks: T-LOG-12
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT / "scripts"))

import process_log_checks as checks  # noqa: E402

DASH = chr(0x2014)
HEADINGS = [
    "1. AI tools used",
    "2. Development narrative",
    "3. AI-generated code attribution",
    "4. Verification narrative",
    "5. What you learned",
]
MODELS = ("Claude Opus 5.5",)
TREE = checks.Tree(frozenset({"src/app.py", "src/desk/graph.py", "tests/test_app.py", "README.md"}))
WRITTEN = {"src/app.py": ["Claude Opus 5.5"], "src/desk/graph.py": ["Claude Opus 5.5"]}
ENTRY = f"- src/ {DASH} services by Claude Opus 5.5, guards rewritten"


def narrative(tokens: int = 200, quote: bool = True) -> str:
    words = ['"Plan', "the", 'skeleton"'] if quote else ["Plan", "the", "skeleton"]
    return " ".join(words + ["word"] * (tokens - len(words)))


def log_text(
    *,
    headings: list[str] | None = None,
    story: str | None = None,
    entries: list[str] | None = None,
    learned: str = "First lesson. Second lesson.",
    tools: str = "- Claude Code: Claude Opus 5.5",
    verification: str = "Tests ran.",
) -> str:
    bodies = [tools, narrative() if story is None else story, "\n".join([ENTRY] if entries is None else entries)]
    bodies += [verification, learned]
    lines: list[str] = []
    for heading, body in zip(headings or HEADINGS, bodies, strict=False):
        lines += [f"## {heading}", "", body, ""]
    return "\n".join(lines)


class CounterLogOneTest(unittest.TestCase):
    """Rule A of the whole file at most 300, rule B of the body at least 200.

    Checks: T-LOG-01
    """

    def test_a_log_within_both_rules_passes_and_reports_every_count(self) -> None:
        result = checks.count_t_log_01(log_text())
        self.assertTrue(result["passed"], result["problems"])
        counts = result["counts"]
        self.assertGreaterEqual(counts["rule_a_whitespace_tokens_whole_file"], counts["whitespace_tokens_body"])
        self.assertGreaterEqual(counts["whitespace_tokens_body"], counts["rule_b_word_tokens_body"])
        self.assertEqual(len(result["sha256"]), 64)

    def test_more_than_300_whitespace_tokens_fail(self) -> None:
        text = log_text(verification="x " * 70)
        result = checks.count_t_log_01(text)
        self.assertFalse(result["passed"])
        self.assertIn("rule A", result["problems"][0])

    def test_fewer_than_200_body_words_fail_and_dashes_do_not_count(self) -> None:
        text = log_text(story=narrative(170), tools="- - - -", learned="- -")
        result = checks.count_t_log_01(text)
        self.assertFalse(result["passed"])
        self.assertIn("rule B", result["problems"][0])


class CounterLogTenTest(unittest.TestCase):
    """The five template headings in order and the narrative of 200 to 300 tokens under both rules.

    Checks: T-LOG-10
    """

    def test_the_template_sections_in_order_pass(self) -> None:
        result = checks.count_t_log_10(log_text(), HEADINGS)
        self.assertTrue(result["passed"], result["problems"])
        self.assertEqual(result["counts"]["narrative_rule_b_word_tokens"], 200)

    def test_a_missing_extra_or_reordered_section_fails(self) -> None:
        variants = {
            "missing": [*HEADINGS[:4], "5. What was learned"],
            "reordered": [HEADINGS[1], HEADINGS[0], *HEADINGS[2:]],
        }
        for name, headings in variants.items():
            with self.subTest(name=name):
                self.assertFalse(checks.count_t_log_10(log_text(headings=headings), HEADINGS)["passed"])
        extra = "# Process log\n\n" + log_text()
        result = checks.count_t_log_10(extra, HEADINGS)
        self.assertFalse(result["passed"])
        self.assertIn("extra section: 'Process log'", result["problems"])

    def test_a_narrative_short_under_either_rule_fails(self) -> None:
        self.assertFalse(checks.count_t_log_10(log_text(story=narrative(199)), HEADINGS)["passed"])
        with_dash = narrative(199) + " -"
        result = checks.count_t_log_10(log_text(story=with_dash), HEADINGS)
        self.assertEqual(result["counts"]["narrative_rule_a_whitespace_tokens"], 200)
        self.assertFalse(result["passed"])
        self.assertIn("narrative, rule B: 199 tokens, outside 200 to 300", result["problems"])

    def test_a_whole_file_over_300_fails(self) -> None:
        self.assertFalse(checks.count_t_log_10(log_text(verification="x " * 70), HEADINGS)["passed"])


class CounterLogElevenTest(unittest.TestCase):
    """A quoted prompt, entries in the template's form with existing paths, two or three learned sentences.

    Checks: T-LOG-11
    """

    def run_counter(self, **parts: Any) -> dict[str, Any]:
        return checks.count_t_log_11(log_text(**parts), HEADINGS, MODELS, TREE)

    def test_a_log_in_the_template_form_passes(self) -> None:
        result = self.run_counter()
        self.assertTrue(result["passed"], result["problems"])
        self.assertEqual(result["quoted_prompts"], 1)
        self.assertEqual(result["attribution_entries"][0]["entry"]["models"], "Claude Opus 5.5")

    def test_a_narrative_without_a_quoted_prompt_fails(self) -> None:
        self.assertFalse(self.run_counter(story=narrative(quote=False))["passed"])

    def test_a_malformed_entry_fails(self) -> None:
        bad = {
            "hyphen for the dash": "- src/ - services by Claude Opus 5.5, guards rewritten",
            "model outside the inventory": f"- src/ {DASH} services by Other Model 1.0, guards rewritten",
            "model without its version": f"- src/ {DASH} services by Claude Opus, guards rewritten",
            "no change named": f"- src/ {DASH} services by Claude Opus 5.5",
            "path not in the tree": f"- docs/ {DASH} pages by Claude Opus 5.5, rewritten",
            "path without a slash or dot": f"- src {DASH} services by Claude Opus 5.5, rewritten",
        }
        for name, line in bad.items():
            with self.subTest(name=name):
                self.assertFalse(self.run_counter(entries=[line])["passed"])

    def test_by_inside_the_description_still_parses(self) -> None:
        line = f"- src/desk/ {DASH} graph written by hand by Claude Opus 5.5, nodes renamed"
        result = self.run_counter(entries=[line])
        self.assertTrue(result["passed"], result["problems"])
        self.assertEqual(result["attribution_entries"][0]["entry"]["what"], "graph written by hand")

    def test_the_learned_section_needs_two_or_three_sentences(self) -> None:
        for learned, passed in (
            ("One.", False),
            ("One. Two.", True),
            ("One. Two. Three.", True),
            ("A. B. C. D.", False),
        ):
            with self.subTest(learned=learned):
                self.assertEqual(self.run_counter(learned=learned)["passed"], passed)


class CounterLogEightTest(unittest.TestCase):
    """The named directories equal the directories that hold model-written modules.

    Checks: T-LOG-08
    """

    def test_the_directory_of_every_model_written_module_is_named(self) -> None:
        result = checks.count_t_log_08(log_text(), HEADINGS, WRITTEN, TREE)
        self.assertTrue(result["passed"], result["problems"])
        self.assertEqual(result["named_found"], "1 of 1")
        self.assertEqual(result["modules_by_directory_and_subpackage"]["src"]["src/desk"], ["src/desk/graph.py"])

    def test_a_missing_an_extra_and_an_absent_directory_fail(self) -> None:
        missing = checks.count_t_log_08(log_text(entries=[]), HEADINGS, WRITTEN, TREE)
        self.assertIn("directory src/ holds model-written modules and is not named", missing["problems"])
        extra_line = f"- tests/ {DASH} tests by Claude Opus 5.5, rewritten"
        extra = checks.count_t_log_08(log_text(entries=[ENTRY, extra_line]), HEADINGS, WRITTEN, TREE)
        self.assertEqual(extra["problems"], ["directory tests/ is named but holds no model-written module"])
        absent_line = f"- docs/ {DASH} pages by Claude Opus 5.5, rewritten"
        absent = checks.count_t_log_08(log_text(entries=[ENTRY, absent_line]), HEADINGS, WRITTEN, TREE)
        self.assertIn("directory docs/ is named but is not in the tree", absent["problems"])


class TrailerAndInventoryTest(unittest.TestCase):
    """Model-written modules from co-author trailers, the inventory's tools and models, the placeholder narrative.

    Checks: T-LOG-08
    """

    def test_only_trailers_that_name_an_inventory_name_mark_a_module(self) -> None:
        log = (
            "\x1eaaa\x1fClaude Opus 5.5 <noreply@example.invalid>\n\nsrc/app.py\nREADME.md\n"
            "\x1ebbb\x1fOther Model 1.0 <noreply@example.invalid>\n\ntests/test_app.py\n"
            "\x1eccc\x1f\n\ntests/test_app.py\n"
            "\x1eddd\x1fCLAUDE OPUS 5.5 <x@example.invalid>\x1dClaude Opus 5.55 <y@example.invalid>\n\n"
            "src/desk/graph.py\n"
        )
        written = checks.model_written(
            log, ["src/app.py", "src/desk/graph.py", "tests/test_app.py"], ["Claude Opus 5.5"]
        )
        self.assertEqual(written, {"src/app.py": ["Claude Opus 5.5"], "src/desk/graph.py": ["Claude Opus 5.5"]})
        self.assertEqual(checks.names_in("Claude Opus 5.55", ["Claude Opus 5.5"]), [])
        self.assertEqual(checks.names_in("Claude Opus 5.5.1", ["Claude Opus 5.5"]), [])

    def test_tools_lines_and_models_come_from_the_entries(self) -> None:
        entries = [
            {"tool": "Claude Code, the coding agent", "model": "Claude Fable 5.2"},
            {"tool": "Claude Code, the coding agent", "model": "Claude Opus 5.5"},
            {"tool": "the web fetch tool built into Claude Code, a tool", "model": "not identified in any record; 5"},
        ]
        self.assertEqual(
            checks.tools_lines(entries),
            [
                "- Claude Code: Claude Fable 5.2, Claude Opus 5.5",
                "- web fetch tool built into Claude Code: unnamed model",
            ],
        )
        self.assertEqual(checks.inventory_models(entries), ["Claude Fable 5.2", "Claude Opus 5.5"])

    def test_the_placeholder_narrative_has_exactly_200_word_tokens_and_a_quote(self) -> None:
        text = checks.placeholder_narrative()
        self.assertEqual(len(text.split()), 200)
        self.assertEqual(len(checks.word_tokens(text)), 200)
        self.assertTrue(any(len(span.split()) >= checks.QUOTE_MIN_WORDS for span in checks.QUOTED.findall(text)))
        self.assertEqual(len(checks.placeholder_narrative(23).split()), 23)

    def test_the_skeleton_passes_the_counters_it_was_built_for(self) -> None:
        tools = checks.tools_lines([{"tool": "Claude Code, the agent", "model": "Claude Opus 5.5"}])
        entries = checks.attribution_lines({"src": ["Claude Opus 5.5"]})
        skeleton = checks.build_skeleton(HEADINGS, tools, entries)
        self.assertTrue(checks.count_t_log_10(skeleton, HEADINGS)["passed"])
        self.assertTrue(checks.count_t_log_11(skeleton, HEADINGS, MODELS, TREE)["passed"])
        self.assertTrue(checks.count_t_log_08(skeleton, HEADINGS, WRITTEN, TREE)["passed"])
        self.assertTrue(checks.count_t_log_01(skeleton)["passed"])
        self.assertTrue(all(line.isascii() or line == entries[0] for line in skeleton.splitlines()))


def git_environment() -> dict[str, str]:
    environment = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    environment.update(
        {
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_DATE": "2026-01-01T00:00:00Z",
            "GIT_COMMITTER_DATE": "2026-01-01T00:00:00Z",
            "LC_ALL": "C",
        }
    )
    return environment


def run_git(repository: Path, *arguments: str) -> str:
    identity = ["-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "-c", "commit.gpgsign=false"]
    completed = subprocess.run(
        ["git", *identity, "-C", str(repository), *arguments],
        capture_output=True,
        text=True,
        check=True,
        env=git_environment(),
    )
    return completed.stdout.strip()


def write(root: Path, relative: str, text: str) -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="ascii")


def sealed_event(identifier: str, relative: str, data: str) -> dict[str, Any]:
    event: dict[str, Any] = {
        "id": identifier,
        "kind": "note",
        "evidence": [{"path": relative, "sha256": hashlib.sha256(data.encode("ascii")).hexdigest()}],
    }
    seal = checks.seal_checker()
    if seal is not None:
        event["seal"] = seal(event)
    return event


@unittest.skipIf(shutil.which("git") is None, "git is not on PATH: the dry run reads a commit through Git")
class DryRunTest(unittest.TestCase):
    """The dry run on a throwaway repository: the skeleton, its counts and the code directories of the commit."""

    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.repository = Path(self.directory.name)
        self.app = self.repository / "capstone"
        run_git(self.repository, "init", "--quiet", "--initial-branch=main")
        write(self.app, str(checks.TEMPLATE_RECORD), json.dumps({"headings": HEADINGS}))
        inventory = json.dumps(
            {
                "schema": "a4-ai-tool-inventory/1",
                "entries": [{"tool": "Fixture Coder, an agent", "model": "Claude Opus 5.5"}],
            }
        )
        added = {"tool": "the fetch tool built into Fixture Coder, a tool", "model": "not identified in any record"}
        addendum = json.dumps(
            {"schema": "a4-ai-tool-inventory-addendum/1", "corrections": [{"corrected_value": {"added_entry": added}}]}
        )
        unpinned = json.dumps(
            {"schema": "a4-ai-tool-inventory/1", "entries": [{"tool": "Ghost, a tool", "model": "Ghost 9"}]}
        )
        files = {
            "planning/evidence/inventory.json": inventory,
            "planning/evidence/addendum.json": addendum,
            "planning/evidence/unpinned.json": unpinned,
        }
        for relative, text in files.items():
            write(self.app, relative, text)
        for number, relative in enumerate(("planning/evidence/inventory.json", "planning/evidence/addendum.json")):
            event = sealed_event(f"E{number}", relative, files[relative])
            write(self.app, f"planning/events/E{number}.json", json.dumps(event))
        for relative, text in {
            "README.md": "# Fixture\n",
            "AGENTS.md": "# Instructions\n",
            "src/app.py": "VALUE = 1\n",
            "src/desk/graph.py": "NODES = ()\n",
            "db/schema.sql": "CREATE TABLE t (id int);\n",
            "docs/guide.md": "A guide, not code.\n",
            "spikes/probe.py": "PROBE = 1\n",
        }.items():
            write(self.app, relative, text)
        run_git(self.repository, "add", "--all")
        message = "Add the fixture\n\nCo-Authored-By: Claude Opus 5.5 <noreply@example.invalid>"
        run_git(self.repository, "commit", "--quiet", "--message", message)
        write(self.app, "tests/test_app.py", "CASES = ()\n")
        run_git(self.repository, "add", "--all")
        run_git(self.repository, "commit", "--quiet", "--message", "Add tests without a trailer")
        write(self.app, "tests/test_app.py", "CASES = (1,)\n")
        run_git(self.repository, "add", "--all")
        other = "Change tests\n\nCo-Authored-By: Other Model 1.0 <noreply@example.invalid>"
        run_git(self.repository, "commit", "--quiet", "--message", other)

    def test_the_skeleton_names_the_model_written_directories_and_passes(self) -> None:
        report, skeleton = checks.dry_run(self.app, self.app, "HEAD")
        self.assertTrue(report["passed"], [entry["problems"] for entry in report["checks"]])
        self.assertEqual(report["tree"]["code_directories"], ["db", "src", "tests"])
        self.assertEqual(report["counters"]["T-LOG-08"]["directories_with_model_written_modules"], ["db", "src"])
        self.assertIn(f"- db/ {DASH} placeholder by Claude Opus 5.5, placeholder", skeleton)
        self.assertNotIn("tests/", skeleton)
        self.assertIn("- Fixture Coder: Claude Opus 5.5", skeleton)
        self.assertIn("- fetch tool built into Fixture Coder: unnamed model", skeleton)
        self.assertEqual(
            [item["path"] for item in report["inputs"]["inventory_files_not_pinned"]],
            ["planning/evidence/unpinned.json"],
        )
        whole = len(skeleton.split())
        self.assertEqual(report["budget"]["whitespace_tokens_left_under_300"], 300 - whole)
        self.assertEqual(report["budget"]["heading_tokens"], 23)
        self.assertEqual(report["skeleton"]["text"], skeleton)
        self.assertFalse(report["skeleton"]["is_process_log"])
        self.assertFalse((self.app / "PROCESS_LOG.md").exists())

    def test_a_log_that_leaves_out_a_directory_fails_the_count(self) -> None:
        log = self.repository / "log.md"
        log.write_text(log_text(tools="- Fixture Coder: Claude Opus 5.5", entries=[ENTRY]), encoding="utf-8")
        report = checks.count_log(log, self.app, self.app, "HEAD")
        self.assertFalse(report["passed"])
        self.assertEqual(
            report["counters"]["T-LOG-08"]["problems"], ["directory db/ holds model-written modules and is not named"]
        )

    def test_the_command_writes_a_new_report_and_refuses_an_existing_one(self) -> None:
        report = self.repository / "report.json"
        skeleton = self.repository / "skeleton.md"
        arguments = ["dry-run", "--root", str(self.app), "--report", str(report), "--skeleton-out", str(skeleton)]
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(checks.main(arguments), 0)
            self.assertEqual(checks.main(arguments), 2)
        data = json.loads(report.read_text(encoding="ascii"))
        self.assertEqual(data["check_id"], "T-LOG-12")
        self.assertEqual(skeleton.read_text(encoding="utf-8"), data["skeleton"]["text"])
        self.assertTrue(report.read_bytes().isascii())


if __name__ == "__main__":
    unittest.main()
