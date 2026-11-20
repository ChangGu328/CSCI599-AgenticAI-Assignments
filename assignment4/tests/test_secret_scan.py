"""The pinned secret scanner and the ledger's guard must find the same shapes.

Standard library only. The first class needs no scanner: it reads
.gitleaks.toml and compares its rules with SECRET_PATTERNS in
scripts/workflow.py. The second class runs the scanner on synthetic samples in
a temporary directory. It is skipped when the scanner is missing or is not the
pinned version, unless A4_REQUIRE_SECRET_SCANNER is 1: then either case fails.
Nothing here scans the repository itself or uses the network.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from typing import Any, ClassVar, NoReturn

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import workflow  # noqa: E402
from samples import (  # noqa: E402
    credential_samples,
    literal_credential_urls,
    scanner_gap_paths,
    scanner_gap_urls,
    template_urls,
)

CONFIGURATION = ASSIGNMENT_ROOT / ".gitleaks.toml"
SCANNER = "gitleaks"
REQUIRE_VARIABLE = "A4_REQUIRE_SECRET_SCANNER"
PIN = re.compile(r"^# gitleaks-version: (\d+\.\d+\.\d+)$", re.MULTILINE)

# The one ledger pattern that the scanner cannot take as it is: it uses a
# lookahead. Each alternative of the lookahead is written as an allowlist
# expression on the captured password part.
URL_PATTERN = "url with embedded credentials"
PASSWORD_PART = r"[^/\s:@]+@"
LOOKAHEAD_AS_ALLOWLIST = {
    r"[{<*]": r"^[{<*]",
    r"%s": r"^%s",
    r"%\(": r"^%\(",
    r"\$\{": r"^\$\{",
    r"%[A-Za-z]@": r"^%[A-Za-z]$",
    r"%[A-Za-z_]+%@": r"^%[A-Za-z_]+%$",
    r"(?i:password|redacted)@": r"(?i)^(?:password|redacted)$",
}

HARMLESS_LINES = (
    "sha256: " + "0" * 64,
    "see https://example.com:8443/path?x=1 and http://localhost:8080/health",
    "git@example.com:owner/project.git",
    "ask-me-anything is a task-name, not a key",
    "model id 12345:latest",
)


def rule_id(name: str) -> str:
    return "a4-" + name.replace(" ", "-")


def as_written(findings: list[dict[str, Any]], name: str) -> list[dict[str, Any]]:
    """The findings of the rule for one ledger pattern on the text as written.

    The scanner also decodes percent, base64 and hex text and scans the result;
    a finding on such a decoded form repeats a line that is already found.
    """
    return [
        item
        for item in findings
        if item["RuleID"] == rule_id(name)
        and not any(str(tag).startswith("decoded:") for tag in item.get("Tags") or [])
    ]


def pinned_version() -> str:
    match = PIN.search(CONFIGURATION.read_text(encoding="ascii"))
    if match is None:
        raise AssertionError(".gitleaks.toml does not name the pinned scanner version")
    return match.group(1)


class ConfigurationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.document: dict[str, Any] = tomllib.loads(CONFIGURATION.read_text(encoding="ascii"))
        self.rules: dict[str, dict[str, Any]] = {rule["id"]: rule for rule in self.document["rules"]}
        self.patterns = dict(workflow.SECRET_PATTERNS)

    def test_the_configuration_names_one_pinned_version(self) -> None:
        self.assertEqual(len(PIN.findall(CONFIGURATION.read_text(encoding="ascii"))), 1)
        self.assertRegex(pinned_version(), r"^\d+\.\d+\.\d+$")

    def test_the_instructions_name_the_same_version_in_the_push_gate(self) -> None:
        text = (ASSIGNMENT_ROOT / "AGENTS.md").read_text(encoding="ascii")
        self.assertIn(f'test "$(gitleaks version)" = "{pinned_version()}"', text)

    def test_the_built_in_rules_stay_enabled(self) -> None:
        self.assertEqual(self.document["extend"], {"useDefault": True})
        self.assertNotIn("allowlists", self.document)
        self.assertNotIn("allowlist", self.document)

    def test_there_is_one_rule_per_ledger_pattern_under_the_same_name(self) -> None:
        self.assertEqual(len(self.document["rules"]), len(self.rules), "a rule id is used twice")
        self.assertEqual(
            {identifier: rule["description"] for identifier, rule in self.rules.items()},
            {rule_id(name): name for name in self.patterns},
        )

    def test_every_expression_is_the_ledger_expression(self) -> None:
        for name, pattern in self.patterns.items():
            if name == URL_PATTERN:
                continue
            with self.subTest(name):
                self.assertEqual(
                    self.rules[rule_id(name)], {"id": rule_id(name), "description": name, "regex": pattern.pattern}
                )

    def test_the_pattern_with_a_lookahead_becomes_an_expression_and_an_allowlist(self) -> None:
        pattern = self.patterns[URL_PATTERN].pattern
        lookahead = "(?!" + "|".join(LOOKAHEAD_AS_ALLOWLIST) + ")"
        self.assertEqual(pattern.count(lookahead), 1, "the ledger pattern changed; update the scanner rule with it")
        self.assertEqual(pattern.count(PASSWORD_PART), 1)
        expected = pattern.replace(lookahead, "").replace(PASSWORD_PART, "(" + PASSWORD_PART[:-1] + ")@")
        rule = self.rules[rule_id(URL_PATTERN)]
        self.assertEqual(rule["regex"], expected)
        self.assertEqual(rule["secretGroup"], 1)
        self.assertEqual(len(rule["allowlists"]), 1)
        allowlist = rule["allowlists"][0]
        self.assertEqual(allowlist["regexTarget"], "secret")
        self.assertEqual(allowlist["regexes"], list(LOOKAHEAD_AS_ALLOWLIST.values()))
        self.assertEqual(set(allowlist), {"description", "regexTarget", "regexes"})
        self.assertEqual(set(rule), {"id", "description", "regex", "secretGroup", "allowlists"})

    def test_the_ledger_reports_every_shape_and_path_that_the_scanner_may_drop(self) -> None:
        # The scanner's built-in allowlist drops these (a known limitation, ADR 0030); the ledger must not.
        for line in scanner_gap_urls():
            with self.subTest(line):
                self.assertNotIn(line, template_urls())
                self.assertEqual(workflow.secret_rule_names(f"- {line}"), [URL_PATTERN])
        sample = credential_samples()["tavily api key"]
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch)
            for relative in scanner_gap_paths():
                with self.subTest(relative):
                    path = root / relative
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(f"value = {sample}\n", encoding="ascii")
                    findings = workflow.rule_secrets(workflow.Tree(root, (relative,)))
                    self.assertEqual(
                        [(item.path, item.message) for item in findings],
                        [(relative, "line 1 matches the pattern: tavily api key")],
                    )

    def test_the_known_limitation_is_written_down_where_the_push_gate_is(self) -> None:
        self.assertIn("# Known limitation (ADR 0030).", CONFIGURATION.read_text(encoding="ascii"))
        instructions = " ".join((ASSIGNMENT_ROOT / "AGENTS.md").read_text(encoding="ascii").split())
        self.assertIn("built-in allowlist drops some findings that the ledger reports", instructions)


class ScannerTests(unittest.TestCase):
    """One scan of a directory of samples and one scan of a directory that must be clean."""

    binary: ClassVar[str]
    workspace: ClassVar[tempfile.TemporaryDirectory[str]]
    sample_files: ClassVar[dict[str, str]]
    findings: ClassVar[dict[str, list[dict[str, Any]]]]
    report_text: ClassVar[str]
    exit_with_samples: ClassVar[int]
    exit_when_clean: ClassVar[int]
    clean_findings: ClassVar[list[dict[str, Any]]]

    @classmethod
    def unavailable(cls, reason: str) -> NoReturn:
        if os.environ.get(REQUIRE_VARIABLE) == "1":
            raise AssertionError(f"{reason}; {REQUIRE_VARIABLE} is 1, so the scan may not be skipped")
        raise unittest.SkipTest(reason)

    @classmethod
    def scan(cls, base: Path, directory: str) -> tuple[int, str]:
        report = base / f"{directory}-report.json"
        command = [cls.binary, "dir", "--config", str(CONFIGURATION), "--no-banner", "--redact=100"]
        command += ["--ignore-gitleaks-allow", "--report-format", "json", "--report-path", str(report)]
        command += ["--exit-code", "1", str(base / directory)]
        environment = {name: value for name, value in os.environ.items() if not name.startswith("GITLEAKS_")}
        completed = subprocess.run(command, cwd=base, env=environment, capture_output=True, timeout=120, check=False)
        return completed.returncode, report.read_text(encoding="utf-8")

    @classmethod
    def setUpClass(cls) -> None:
        located = shutil.which(SCANNER)
        if located is None:
            cls.unavailable(f"{SCANNER} is not installed")
        cls.binary = located
        version = subprocess.run([located, "version"], capture_output=True, text=True, timeout=60, check=False)
        installed = version.stdout.strip().removeprefix("v")
        if installed != pinned_version():
            cls.unavailable(f"{SCANNER} {installed or 'of an unknown version'} is installed, not {pinned_version()}")
        cls.workspace = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.workspace.cleanup)
        base = Path(cls.workspace.name).resolve()
        (base / "samples").mkdir()
        (base / "clean").mkdir()
        cls.sample_files = {}
        for number, (name, sample) in enumerate(credential_samples().items()):
            cls.sample_files[name] = f"sample-{number:02d}.txt"
            (base / "samples" / cls.sample_files[name]).write_text(f"first\nvalue = {sample}\n", encoding="ascii")
        literals = "".join(f"- {line}\n" for line in literal_credential_urls())
        (base / "samples" / "literal-urls.txt").write_text(literals, encoding="ascii")
        templates = "".join(f"- {line}\n" for line in template_urls())
        (base / "clean" / "compose.yaml").write_text(templates, encoding="ascii")
        (base / "clean" / "notes.md").write_text("\n".join(HARMLESS_LINES) + "\n", encoding="ascii")
        cls.exit_with_samples, cls.report_text = cls.scan(base, "samples")
        cls.findings = {}
        for finding in json.loads(cls.report_text):
            cls.findings.setdefault(Path(finding["File"]).name, []).append(finding)
        cls.exit_when_clean, clean_report = cls.scan(base, "clean")
        cls.clean_findings = json.loads(clean_report)

    def test_the_samples_cover_every_ledger_pattern(self) -> None:
        self.assertEqual(set(self.sample_files), {name for name, _pattern in workflow.SECRET_PATTERNS})

    def test_both_scanners_find_every_sample_under_the_same_name(self) -> None:
        for name, sample in credential_samples().items():
            with self.subTest(name):
                self.assertIn(name, workflow.secret_rule_names(f"value = {sample}"))
                found = as_written(self.findings.get(self.sample_files[name], []), name)
                self.assertEqual([item["StartLine"] for item in found], [2])

    def test_both_scanners_find_every_url_with_a_literal_password(self) -> None:
        lines = literal_credential_urls()
        for line in lines:
            with self.subTest(line):
                self.assertEqual(workflow.secret_rule_names(f"- {line}"), [URL_PATTERN])
        found = as_written(self.findings.get("literal-urls.txt", []), URL_PATTERN)
        self.assertEqual(sorted(item["StartLine"] for item in found), list(range(1, len(lines) + 1)))

    def test_neither_scanner_flags_a_template_a_masked_value_or_ordinary_text(self) -> None:
        for line in (*template_urls(), *HARMLESS_LINES):
            with self.subTest(line):
                self.assertEqual(workflow.secret_rule_names(line), [])
        self.assertEqual(
            [(item["RuleID"], Path(item["File"]).name, item["StartLine"]) for item in self.clean_findings], []
        )

    def test_the_exit_status_separates_a_finding_from_a_clean_scan(self) -> None:
        self.assertEqual(self.exit_with_samples, 1)
        self.assertEqual(self.exit_when_clean, 0)

    def test_the_report_never_holds_a_matched_value(self) -> None:
        for name, sample in credential_samples().items():
            with self.subTest(name):
                secret = sample.rsplit(":", 1)[-1].split("@", 1)[0] if name == URL_PATTERN else sample
                self.assertNotIn(secret, self.report_text)


if __name__ == "__main__":
    unittest.main()
