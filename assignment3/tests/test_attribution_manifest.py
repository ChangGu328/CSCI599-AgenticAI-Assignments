"""T-INT-01: the attribution manifest, ``ATTRIBUTION_MANIFEST.json``.

- every listed file starts with ``# Adapted from <source> - <rationale>`` (the separator is
  space, ASCII hyphen, space; ADR 0025), and the source named there is the manifest's;
- every file of the assignment that starts with that comment is listed;
- when ``PROCESS_LOG.md`` exists, every listed path appears in it (the Process Log is the
  owner's and is owed at M10; until it exists this part is skipped, and the skip says so);
- no tracked text file carries the example identifiers of the instructor scripts (project,
  service account, tailnet and invite examples, and the example secret names used alone).

Standard library only.
"""

from __future__ import annotations

import json
import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "ATTRIBUTION_MANIFEST.json"
PROCESS_LOG = ROOT / "PROCESS_LOG.md"
HEADER = re.compile(r"^# Adapted from (?P<source>.+?) - (?P<rationale>\S.*)$")
# Example identifiers of the instructor scripts (Assignment3_local_Gemma_scripts.zip). The
# two secret names count only as whole names, not inside a longer name of ours, and not as
# the label of a synthetic test sentinel (``_sentinel("api-server-key", ...)`` in the M4
# security harness builds a fake value, it names no secret).
FOREIGN = re.compile(
    r"my-a3-project|a3-agent@|a3-cloud-agent|tail1a2b3c|AbCdEf123"
    r'|(?<![A-Za-z0-9"-])(?:api-server-key|tailscale-authkey)(?![A-Za-z0-9-])'
    r'|(?<!_sentinel\()"(?:api-server-key|tailscale-authkey)"'
)
SKIP_PARTS = {".git", ".venv", "__pycache__", ".artifacts", ".pytest_cache", ".ruff_cache"}
# These files name the identifiers in order to look for them.
SEARCHERS = {
    Path(__file__).resolve(),
    (ROOT / "tests" / "deploy" / "test_deploy_script.py").resolve(),
}


def text_files() -> list[Path]:
    try:
        listed = subprocess.run(
            ["git", "ls-files", "-co", "--exclude-standard"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.splitlines()
        paths = [ROOT / line for line in listed]
    except (OSError, subprocess.CalledProcessError):
        paths = [path for path in ROOT.rglob("*") if path.is_file()]
    found = []
    for path in paths:
        if not path.is_file() or SKIP_PARTS & set(path.relative_to(ROOT).parts):
            continue
        try:
            path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        found.append(path)
    return found


def header_of(path: Path) -> str | None:
    """The attribution comment at the top of ``path``, joined into one line, or None."""
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines or not lines[0].startswith("# Adapted from "):
        return None
    joined = lines[0]
    index = 1
    while index < len(lines) and (" - " not in joined or joined.endswith(" -")):
        follow = lines[index]
        if not follow.startswith("# "):
            break
        joined += " " + follow[2:]
        index += 1
    return joined


class AttributionManifestTests(unittest.TestCase):
    def setUp(self) -> None:
        data = json.loads(MANIFEST.read_text(encoding="utf-8"))
        self.entries = {entry["path"]: entry for entry in data["entries"]}

    def test_every_listed_file_has_the_exact_header(self) -> None:
        for path, entry in self.entries.items():
            with self.subTest(path=path):
                header = header_of(ROOT / path)
                self.assertIsNotNone(header)
                assert header is not None
                self.assertTrue(header.isascii())
                match = HEADER.match(header)
                self.assertIsNotNone(match, header)
                assert match is not None
                for part in entry["source"].split("; "):
                    self.assertIn(part, match.group("source"))

    def test_every_file_with_the_header_is_listed(self) -> None:
        headed = {
            path.relative_to(ROOT).as_posix()
            for path in text_files()
            if header_of(path) is not None
        }
        self.assertEqual(headed - set(self.entries), set())
        self.assertEqual(set(self.entries) - headed, set())

    def test_every_listed_file_is_in_the_process_log(self) -> None:
        if not PROCESS_LOG.exists():
            self.skipTest("PROCESS_LOG.md does not exist yet (owner's, owed at M10)")
        text = PROCESS_LOG.read_text(encoding="utf-8")
        missing = [path for path in self.entries if path not in text]
        self.assertEqual(missing, [])

    def test_no_example_identifier_of_the_instructor_scripts(self) -> None:
        findings = []
        for path in text_files():
            if path.resolve() in SEARCHERS:
                continue
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if FOREIGN.search(line):
                    findings.append(f"{path.relative_to(ROOT).as_posix()}:{number}")
        self.assertEqual(findings, [])


if __name__ == "__main__":
    unittest.main()
