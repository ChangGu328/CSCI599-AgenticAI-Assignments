"""Check that the recorder and the Gitleaks configuration cover the same secret shapes.

Every sample is synthetic and assembled at run time, so this file holds no token
shape. The Gitleaks half runs only when the gitleaks executable is installed; it
reads standard input and never touches the network.
"""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "workflow.py"
CONFIG = ROOT / ".gitleaks.toml"
SPEC = importlib.util.spec_from_file_location("assignment_workflow_scan", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
workflow = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(workflow)

# Mixed characters, so a sample does not depend on any entropy floor, yet it is
# plainly not a real credential.
FILLER = "aB3dE6gH9jK2mN5pQ8sT1vW4yZ7cF0hJ3lM6oR9uX2bD5"
# Shape name -> (custom rule ID, synthetic sample).
SAMPLES = {
    "nvidia": ("a3-nvidia-api-key", "nv" + "api-" + FILLER),
    "tailscale": ("a3-tailscale-key", "ts" + "key-" + "auth-" + FILLER),
    "telegram": ("a3-telegram-bot-token", "1234567890" + ":" + FILLER[:35]),
    "discord": (
        "a3-discord-bot-token",
        "M" + FILLER[:24] + "." + FILLER[:6] + "." + FILLER[:30],
    ),
    "google-client-secret": ("a3-google-oauth-client-secret", "GOC" + "SPX-" + FILLER[:28]),
    "google-refresh-token": ("a3-google-oauth-refresh-token", "1" + "//" + "0" + FILLER),
    "url-credentials": (
        "a3-url-with-credentials",
        "https" + "://" + "user" + ":" + FILLER[:12] + "@" + "host.invalid/path",
    ),
    "private-key": ("a3-private-key-header", "-----BEGIN OPENSSH " + "PRIVATE KEY-----"),
    "openai-style": ("a3-openai-style-key", "s" + "k-" + FILLER),
    "tavily": ("a3-tavily-key", "tv" + "ly-" + FILLER),
}
ORDINARY = (
    "Placeholders: nvapi-..., tskey-auth-..., GOCSPX-..., 1//..., 123456:ABC.\n"
    "The proxy listens on http://127.0.0.1:8642/v1/responses and logs a requestId.\n"
    "A public key block starts with -----BEGIN PUBLIC KEY-----.\n"
    "Captured at 2026-11-11T09:55:27Z; see https://example.invalid/a//b?next=1//2.\n"
)


def gitleaks(text: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            "gitleaks",
            "stdin",
            "--config",
            str(CONFIG),
            "--no-banner",
            "--redact=100",
            "--report-format",
            "json",
            "--report-path",
            "-",
            "--log-level",
            "error",
        ],
        input=text,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )


class SecretScanTests(unittest.TestCase):
    def test_configuration_keeps_defaults_and_has_one_rule_per_shape(self) -> None:
        self.assertTrue(CONFIG.read_bytes().isascii())
        config = tomllib.loads(CONFIG.read_text(encoding="utf-8"))
        self.assertIs(config["extend"]["useDefault"], True)
        self.assertNotIn("allowlist", config)
        # Only exact, reviewed entries (ADR 0091): one anchored file path and one
        # whole-line pattern that must both match, and a scanner-review report that
        # exists under planning/evidence/. No directory, rule, commit or stopword.
        for entry in config.get("allowlists", []):
            self.assertEqual(entry.get("condition"), "AND", entry)
            self.assertEqual(entry.get("regexTarget"), "line", entry)
            self.assertEqual(len(entry.get("paths", [])), 1, entry)
            path = entry["paths"][0]
            self.assertTrue(path.startswith("^") and path.endswith("$"), path)
            self.assertNotIn("/.*", path)
            self.assertEqual(len(entry.get("regexes", [])), 1, entry)
            line = entry["regexes"][0]
            self.assertTrue(line.startswith("^") and line.endswith("$"), line)
            for broad in ("commits", "stopwords", "targetRules"):
                self.assertNotIn(broad, entry)
            report = entry.get("description", "").rsplit("(", 1)[-1].rstrip(")")
            self.assertRegex(report, r"^m[0-9]+-scanner-review-[0-9]{8}$")
            self.assertTrue((ROOT / "planning" / "evidence" / f"{report}.json").is_file())
        identifiers = [rule["id"] for rule in config["rules"]]
        self.assertEqual(len(identifiers), len(set(identifiers)))
        self.assertEqual(sorted(identifiers), sorted(rule for rule, _ in SAMPLES.values()))
        for rule in config["rules"]:
            self.assertNotIn("allowlists", rule)
            self.assertNotIn("allowlist", rule)

    def test_recorder_rejects_every_sample_and_accepts_ordinary_text(self) -> None:
        for shape, (_, sample) in SAMPLES.items():
            with self.subTest(shape=shape), self.assertRaises(ValueError):
                workflow.safe_text("Neutral sentence carrying " + sample + " in prose.")
        workflow.safe_text(ORDINARY)

    def test_gitleaks_reports_every_sample_with_its_custom_rule(self) -> None:
        if shutil.which("gitleaks") is None:
            self.skipTest("gitleaks is not installed; the recorder half still ran.")
        for shape, (rule, sample) in SAMPLES.items():
            with self.subTest(shape=shape):
                result = gitleaks("Neutral sentence carrying " + sample + " in prose.\n")
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn('"RuleID": "' + rule + '"', result.stdout)
                # Full redaction: the report never repeats the sample.
                self.assertNotIn(sample, result.stdout + result.stderr)

    def test_gitleaks_accepts_ordinary_project_text(self) -> None:
        if shutil.which("gitleaks") is None:
            self.skipTest("gitleaks is not installed; the recorder half still ran.")
        result = gitleaks(ORDINARY)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
