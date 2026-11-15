"""T-DEP-03: static checks of the deploy scripts and two DRY_RUN executions.

Only ``gcloud beta run instances`` commands touch Cloud Run (0 ``gcloud run deploy``, 0
services commands); no placeholder is left; CPU, memory, port, storage, secrets and network
are set; the volume is re-declared so that a second deploy adds 0 entries; and DRY_RUN
prints the same plan twice. Bash only; no gcloud call is made under DRY_RUN.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEPLOY = ROOT / "deploy" / "deploy.sh"
SCRIPTS = [
    DEPLOY,
    ROOT / "deploy" / "owner-secrets.sh",
    ROOT / "deploy" / "install-skill.sh",
    ROOT / "deploy" / "smoke-test.sh",
]
# Template text that a script must not keep: the instructor examples and fill-in markers.
PLACEHOLDER = re.compile(r"my-a3-project|<your|YOUR_|PASTE_|CHANGE_ME|TODO|xxxxxx|_here\b")


def dry_run(*args: str) -> str:
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "DRY_RUN": "1", "HOME": "/nonexistent"}
    result = subprocess.run(
        ["bash", str(DEPLOY), *args], cwd=ROOT, env=env, capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


@unittest.skipIf(shutil.which("bash") is None, "bash is not available")
class DeployScriptTests(unittest.TestCase):
    def setUp(self) -> None:
        self.text = DEPLOY.read_text(encoding="utf-8")
        self.plan = dry_run("setup") + dry_run("deploy") + dry_run("teardown")

    def test_only_cloud_run_instance_commands(self) -> None:
        for source in (self.text, self.plan):
            self.assertNotRegex(source, r"gcloud\s+run\s+deploy")
            self.assertNotRegex(source, r"run\s+services")
            for match in re.finditer(r"gcloud\s+(beta\s+)?run\s+(\w+)", source):
                self.assertEqual(match.group(1), "beta ", match.group(0))
                self.assertEqual(match.group(2), "instances", match.group(0))

    def test_no_placeholder_is_left(self) -> None:
        for path in SCRIPTS:
            with self.subTest(path=path.name):
                self.assertIsNone(PLACEHOLDER.search(path.read_text(encoding="utf-8")))

    def test_every_setting_is_in_the_deploy_command(self) -> None:
        deploy = [line for line in self.plan.splitlines() if "run instances deploy" in line]
        self.assertEqual(len(deploy), 1)
        line = deploy[0]
        for flag in (
            "--cpu 1",
            "--memory 1Gi",
            "--port 8080",
            "--restart-policy always",
            "--public",
            "--ingress all",
            "--service-account csci599-a3-runtime@",
            "--startup-probe httpGet.path=/health",
            "type=cloud-storage",
            "readonly=true",
            "mount-path=/mnt/a3-evidence",
            "--labels app=csci599-a3",
            "@sha256:",
        ):
            with self.subTest(flag=flag):
                self.assertIn(flag, line)
        # Secrets: never instance configuration; the runtime identity gets access to each.
        self.assertNotIn("--set-secrets", line)
        self.assertEqual(self.plan.count("roles/secretmanager.secretAccessor"), 9)

    def test_the_volume_is_declared_again_on_every_deploy(self) -> None:
        line = next(line for line in self.plan.splitlines() if "run instances deploy" in line)
        self.assertLess(line.index("--clear-volumes"), line.index("--add-volume"))
        self.assertLess(line.index("--clear-volume-mounts"), line.index("--add-volume-mount"))
        self.assertEqual(line.count("--add-volume "), 1)

    def test_dry_run_prints_the_same_plan_twice(self) -> None:
        again = dry_run("setup") + dry_run("deploy") + dry_run("teardown")
        self.assertEqual(self.plan, again)

    def test_teardown_needs_an_explicit_yes(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            stub = Path(name) / "gcloud"
            stub.write_text("#!/bin/sh\necho 123\n", encoding="utf-8")
            stub.chmod(0o755)
            env = {
                "PATH": f"{name}:{os.environ.get('PATH', '/usr/bin:/bin')}",
                "GCP_PROJECT_ID": "test-project",
            }
            result = subprocess.run(
                ["bash", str(DEPLOY), "teardown"],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
            )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("pass --yes", result.stderr)


if __name__ == "__main__":
    unittest.main()
