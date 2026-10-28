"""T-CON-01 and the container verifier's own logic (standard library, no Docker).

The contract test reads the real Dockerfile and ignore files. The other tests feed
the verifier's pure functions small synthetic inputs, including mutated
Dockerfiles that each break one rule of the handout shape or ADR 0051.
"""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import secrets
import shutil
import string
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "verify_container.py"
SPEC = importlib.util.spec_from_file_location("verify_container", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
vc = importlib.util.module_from_spec(SPEC)
# Dataclasses resolve their annotations through sys.modules.
sys.modules[SPEC.name] = vc
SPEC.loader.exec_module(vc)

DOCKERFILE = (ROOT / "Dockerfile").read_text(encoding="utf-8")
CANCEL_WAIT = vc.cancel_wait_seconds((ROOT / "src/api/chat.py").read_text(encoding="utf-8"))


def issues_for(text: str) -> list[str]:
    return list(vc.dockerfile_issues(text, CANCEL_WAIT)[1])


class ContractTests(unittest.TestCase):
    """T-CON-01: the static Dockerfile contract on the committed files."""

    def test_the_committed_files_meet_the_contract(self) -> None:
        result = vc.contract(ROOT)
        self.assertEqual([], result["issues"])
        facts = result["facts"]["dockerfile"]
        self.assertGreaterEqual(facts["stages"], 2)
        self.assertNotIn(facts["user"].split(":")[0], {"", "0", "root"})
        self.assertEqual(facts["index_owner"].split(":")[0], facts["user"].split(":")[0])
        self.assertLess(
            facts["graceful_shutdown_seconds"] + facts["stream_cancel_wait_seconds"],
            vc.CLOUD_RUN_SIGTERM_GRACE_SECONDS,
        )

    def test_the_cancel_wait_constant_is_found(self) -> None:
        self.assertIsNotNone(CANCEL_WAIT)

    def test_each_rule_catches_its_mutation(self) -> None:
        build_from = DOCKERFILE.split("FROM ")[1].split()[0]
        cases = {
            "multi-stage": DOCKERFILE.split("\nFROM ", 2)[0]
            + "\n"
            + DOCKERFILE.split("\nFROM ", 2)[2].split("\n", 1)[1],
            "is not python:3.13-slim": DOCKERFILE.replace(build_from, "python:3.12-slim", 1),
            "not pinned by digest": DOCKERFILE.replace("@" + build_from.split("@")[1], "", 1),
            "runs as root": DOCKERFILE.replace("USER 10001:10001", "USER root"),
            "sets no USER": DOCKERFILE.replace("USER 10001:10001\n", ""),
            "does not read the PORT": DOCKERFILE.replace('\\"${PORT:-8080}\\"', "8080"),
            "does not bind 0.0.0.0": DOCKERFILE.replace("--host 0.0.0.0", "--host 127.0.0.1"),
            "without --require-hashes": DOCKERFILE.replace("--require-hashes ", ""),
            "build from source": DOCKERFILE.replace("--only-binary=:all: ", ""),
            "copies the whole context": DOCKERFILE.replace("COPY main.py ./", "COPY . ."),
            "copies an env file": DOCKERFILE.replace("COPY main.py ./", "COPY main.py .env ./"),
            "before Cloud Run's SIGKILL": DOCKERFILE.replace(
                "--timeout-graceful-shutdown 4", "--timeout-graceful-shutdown 6"
            ),
            "no --timeout-graceful-shutdown": DOCKERFILE.replace(
                " --timeout-graceful-shutdown 4", ""
            ),
            "not in exec": DOCKERFILE.replace(
                'CMD ["sh", "-c", "exec uvicorn main:app --host 0.0.0.0 --port '
                '\\"${PORT:-8080}\\" --timeout-graceful-shutdown 4"]',
                "CMD exec uvicorn main:app --host 0.0.0.0 --port ${PORT:-8080} "
                "--timeout-graceful-shutdown 4",
            ),
            "the shell, not uvicorn, gets SIGTERM": DOCKERFILE.replace('"exec uvicorn', '"uvicorn'),
            "not copied --chown": DOCKERFILE.replace(
                "--chown=10001:10001 chroma_index", "chroma_index"
            ),
            "sets OPENAI_API_KEY": DOCKERFILE.replace(
                "PYTHONUNBUFFERED=1 \\", "PYTHONUNBUFFERED=1 OPENAI_API_KEY=x \\"
            ),
            "runs a Node tool": DOCKERFILE.replace(
                "RUN python -m compileall", "RUN npm install && python -m compileall"
            ),
            "does not copy chroma_index": DOCKERFILE.replace(
                "COPY --chown=10001:10001 chroma_index ./chroma_index\n", ""
            ),
            "does not EXPOSE 8080": DOCKERFILE.replace("EXPOSE 8080\n", ""),
            "copies nothing from a build stage": DOCKERFILE.replace(
                "COPY --from=build /opt/venv /opt/venv\n", ""
            ),
            # K1/K9: tini must be PID 1, installed at a pinned version.
            "a SIGTERM during startup would be dropped": DOCKERFILE.replace(
                'ENTRYPOINT ["/usr/bin/tini", "-e", "143", "--"]\n', ""
            ),
            "tini is not installed at a pinned version": DOCKERFILE.replace(
                "tini=0.19.0-3+b8", "tini"
            ),
            # K21: Docker does not expand variables in a plain exec form, a second
            # --port overrides the first, and another ENTRYPOINT replaces tini.
            "does not expand ${PORT}": DOCKERFILE.replace(
                'CMD ["sh", "-c", "exec uvicorn main:app --host 0.0.0.0 --port '
                '\\"${PORT:-8080}\\" --timeout-graceful-shutdown 4"]',
                'CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "${PORT:-8080}", '
                '"--timeout-graceful-shutdown", "4"]',
            ),
            "--port is given 2 times": DOCKERFILE.replace(
                '--timeout-graceful-shutdown 4"]', '--timeout-graceful-shutdown 4 --port 8080"]'
            ),
            "is not [": DOCKERFILE.replace(
                'ENTRYPOINT ["/usr/bin/tini", "-e", "143", "--"]',
                'ENTRYPOINT ["sh", "-c", "exec uvicorn main:app --port 8080", "--"]',
            ),
            # K22: a chained, a runtime, and an oddly spaced install are all checked.
            "installs without --require-hashes": DOCKERFILE.replace(
                " && /opt/venv/bin/pip check",
                " && /opt/venv/bin/pip install requests && /opt/venv/bin/pip check",
            ),
            "the runtime stage installs packages itself": DOCKERFILE.replace(
                "RUN python -m compileall", "RUN pip3 install requests\nRUN python -m compileall"
            ),
            "does not install -r requirements.txt": DOCKERFILE.replace(
                "RUN python -m venv /opt/venv\n",
                "RUN python -m venv /opt/venv\nRUN /opt/venv/bin/python -m pip  install "
                "--require-hashes --only-binary=:all: requests\n",
            ),
            # K17: a credential-like LABEL key.
            "sets tavily_api_key": DOCKERFILE.replace(
                "EXPOSE 8080\n", 'EXPOSE 8080\nLABEL tavily_api_key="x"\n'
            ),
        }
        for expected, mutated in cases.items():
            with self.subTest(rule=expected):
                self.assertNotEqual(DOCKERFILE, mutated, "the mutation did not apply")
                found = issues_for(mutated)
                self.assertTrue(
                    any(expected in issue for issue in found), f"{expected!r} not in {found}"
                )

    def test_a_legacy_env_line_reports_the_name_never_the_value(self) -> None:
        # K25: `ENV NAME value` has no "=", and its value must not reach a report.
        value = "sk-proj-" + "".join(secrets.choice(string.ascii_letters) for _ in range(24))
        mutated = DOCKERFILE.replace("EXPOSE 8080\n", f"EXPOSE 8080\nENV OPENAI_API_KEY {value}\n")
        found = issues_for(mutated)
        self.assertTrue(any("OPENAI_API_KEY" in issue for issue in found), found)
        self.assertFalse(any(value in issue for issue in found))

    def test_shell_segments(self) -> None:
        self.assertEqual(["a", "b", "c", "d", "e"], vc.shell_segments("a && b || c; d | e"))

    def test_parser_joins_continuations_and_skips_comments(self) -> None:
        text = "# c\nFROM a AS b\nRUN one \\\n  # inside\n  two\n\nFROM c\nUSER 5\n"
        steps = vc.parse_dockerfile(text)
        self.assertEqual(["FROM", "RUN", "FROM", "USER"], [s.keyword for s in steps])
        self.assertEqual("one two", steps[1].value)
        self.assertEqual([0, 0, 1, 1], [s.stage for s in steps])
        self.assertEqual(3, steps[1].line)


class IgnoreFileTests(unittest.TestCase):
    def setUp(self) -> None:
        self.docker = (ROOT / ".dockerignore").read_text(encoding="utf-8")
        self.gcloud = (ROOT / ".gcloudignore").read_text(encoding="utf-8")

    def check_docker(self, text: str) -> list[str]:
        return list(vc.allowlist_issues("d", text, vc.DOCKER_ALLOW, vc.DOCKER_NEVER, True))

    def test_committed_ignore_files_are_allowlists(self) -> None:
        self.assertEqual([], self.check_docker(self.docker))
        self.assertEqual([], self.check_gcloud(self.gcloud))

    def check_gcloud(self, text: str) -> list[str]:
        return list(
            vc.allowlist_issues("g", text, vc.GCLOUD_ALLOW, vc.GCLOUD_NEVER, False, anchored=True)
        )

    def test_an_unanchored_gcloud_rule_is_caught(self) -> None:
        # "data/*" without "/" also matched src/data/ and dropped the SQL tool from
        # the upload (found by the context check on the first build).
        mutated = self.gcloud.replace("\n/data/*\n", "\ndata/*\n")
        self.assertNotEqual(self.gcloud, mutated)
        found = self.check_gcloud(mutated)
        self.assertTrue(any("not anchored" in issue and "data/*" in issue for issue in found))

    def test_mutations_are_caught(self) -> None:
        cases = {
            "first rule is not": self.docker.replace("\n*\n", "\n", 1),
            "allows more": self.docker.replace("!main.py", "!main.py\n!tests"),
            "not allowed back in": self.docker.replace("!chroma_index\n", ""),
            "missing the rule **/.[eE][nN][vV]": self.docker.replace("**/.[eE][nN][vV]\n", ""),
            "includes another": self.docker + "#!include:.gitignore\n",
            "may be undone": self.docker.replace("**/.[eE][nN][vV]\n", "").replace(
                "!main.py", "**/.[eE][nN][vV]\n!main.py"
            ),
        }
        for expected, mutated in cases.items():
            with self.subTest(rule=expected):
                found = self.check_docker(mutated)
                self.assertTrue(any(expected in issue for issue in found), found)

    def test_removing_any_never_rule_fails_the_contract(self) -> None:
        # K5: every rule in a file's never section (after its last allow rule) is
        # required, so dropping any one of them cannot pass unnoticed.
        for name, text, check in (
            (".dockerignore", self.docker, self.check_docker),
            (".gcloudignore", self.gcloud, self.check_gcloud),
        ):
            lines = vc.ignore_lines(text)
            last_allow = max(i for i, line in enumerate(lines) if line.startswith("!"))
            never = lines[last_allow + 1 :]
            self.assertGreaterEqual(len(never), 40)
            for rule in never:
                with self.subTest(file=name, rule=rule):
                    mutated = text.replace("\n" + rule + "\n", "\n", 1)
                    self.assertNotEqual(text, mutated)
                    self.assertTrue(any(rule in issue for issue in check(mutated)))

    def test_never_lists_mirror_the_gitignore_credential_patterns(self) -> None:
        # K4/K15: every credential, local-environment, and raw-output name that
        # .gitignore hides is matched by a never rule (env, PEM, key in any case).
        import fnmatch

        bodies = [rule.removeprefix("**/").rstrip("/") for rule in vc.DOCKER_NEVER]
        names = (
            ".env",
            ".ENV",
            ".Env.local",
            ".envrc",
            ".envrc.x",
            ".netrc",
            ".pypirc",
            ".git-credentials",
            "a.p12",
            "a.P12",
            "a.pfx",
            "a.PEM",
            "a.Key",
            "id_rsa",
            "id_dsa",
            "id_ecdsa",
            "id_ed25519",
            "x-service-account-1.json",
            "x_service_account.json",
            "credentials-prod.json",
            "client_secret_9.json",
            "application_default_credentials.json",
            "debug.log",
            "debug.log.1",
            "secrets",
            ".secrets",
            "credentials",
            ".ssh",
            ".aws",
            ".azure",
            ".gcloud",
            ".kube",
            ".config",
            ".git",
            ".venv",
            ".codex",
            ".claude",
        )
        for name in names:
            with self.subTest(name=name):
                self.assertTrue(any(fnmatch.fnmatchcase(name, body) for body in bodies))
        self.assertEqual([rule.rstrip("/") for rule in vc.GCLOUD_NEVER], list(vc.DOCKER_NEVER))

    def test_every_probe_but_the_top_level_ones_sits_in_an_allowed_directory(self) -> None:
        # K5: a probe only tests a never rule when the allowlist would let it in.
        inside = [p for p in vc.PROBES if p.split("/")[0] in {"src", "static", "chroma_index"}]
        self.assertGreaterEqual(len(inside), 40)
        for suffix in (".pem", ".PEM", ".key", ".KEY", ".p12", ".pfx", "-wal", "-shm", ".log"):
            self.assertTrue(any(p.endswith(suffix) for p in inside), suffix)

    def test_gcloud_upload_keeps_the_generated_index(self) -> None:
        lines = vc.ignore_lines(self.gcloud)
        for needed in ("!/chroma_index/**", "!/data/generated/peps.sqlite", "!/Dockerfile"):
            self.assertIn(needed, lines)
        self.assertNotIn("#!include:.gitignore", self.gcloud)


class RequirementsTests(unittest.TestCase):
    def test_unpinned_or_unhashed_lines_are_reported(self) -> None:
        text = "a==1 \\\n    --hash=sha256:00\nb>=2\n"
        facts, issues = vc.requirements_issues(text)
        self.assertEqual(2, facts["pinned_packages"])
        self.assertTrue(any("not pinned" in issue for issue in issues))
        self.assertTrue(any("fewer hashes" in issue for issue in issues))

    def test_header_is_ignored_when_comparing_exports(self) -> None:
        self.assertEqual(
            vc.strip_header("# one\n# two\na==1\n"), vc.strip_header("# other\na==1\n")
        )


class ImageContentTests(unittest.TestCase):
    def member(self, path: str, uid: int = 0, mode: int = 0o644, kind: str = "file") -> object:
        return vc.Member(path, kind, uid, uid, mode, 1)

    def test_forbidden_paths(self) -> None:
        members = [
            self.member("app/main.py"),
            self.member("app/.env"),
            self.member("usr/lib/x/.env.local"),
            self.member("app/tests/test_x.py"),
            self.member("app/planning/STATUS.md"),
            self.member("opt/venv/lib/node_modules/x/index.js"),
            self.member("app/data/generated/cache/a.tar.gz"),
            self.member("app/keys/id_ed25519"),
            self.member("app/src/environment.py"),
            # K23: a root-level env file and an env file reached through a link.
            self.member(".env"),
            self.member("app/link/.env", kind="hardlink"),
            # K4/K15: case variants and the other .gitignore credential names.
            self.member("app/src/.ENV"),
            self.member("app/src/.envrc"),
            self.member("app/src/.netrc"),
            self.member("app/src/tls.KEY"),
            self.member("app/static/cert.pfx"),
            self.member("app/src/state/project-service-account.json"),
            self.member("app/static/client_secret_1.json"),
            self.member("app/src/secrets/token.txt"),
            self.member("app/src/rag/debug.log"),
            # Outside /app, certificates are the base image's or a wheel's business.
            self.member("opt/venv/lib/site-packages/certifi/cacert.pem"),
            self.member("app/src/id_card.py"),
        ]
        self.assertEqual(
            [
                ".env",
                "app/.env",
                "app/data/generated/cache/a.tar.gz",
                "app/keys/id_ed25519",
                "app/link/.env",
                "app/planning/STATUS.md",
                "app/src/.ENV",
                "app/src/.envrc",
                "app/src/.netrc",
                "app/src/rag/debug.log",
                "app/src/secrets/token.txt",
                "app/src/state/project-service-account.json",
                "app/src/tls.KEY",
                "app/static/cert.pfx",
                "app/static/client_secret_1.json",
                "app/tests/test_x.py",
                "opt/venv/lib/node_modules/x/index.js",
                "usr/lib/x/.env.local",
            ],
            vc.forbidden_paths(members),
        )

    def test_installed_packages_must_equal_the_pins(self) -> None:
        # K22: an extra, missing, or different package fails; pip comes with the venv.
        same = {"expected": {"a": "1"}, "installed": {"a": "1", "pip": "25"}}
        self.assertTrue(vc.compare_installed(same)["matches"])
        extra = {"expected": {"a": "1"}, "installed": {"a": "1", "requests": "2"}}
        self.assertEqual(["requests"], vc.compare_installed(extra)["not_in_requirements"])
        missing = {"expected": {"a": "1", "b": "2"}, "installed": {"a": "1"}}
        self.assertEqual(["b"], vc.compare_installed(missing)["missing"])
        other = {"expected": {"a": "1"}, "installed": {"a": "2"}}
        self.assertFalse(vc.compare_installed(other)["matches"])

    def test_whiteouts_and_per_layer_paths(self) -> None:
        # K17: a layer that deletes app/.env still shipped it in an earlier layer, and
        # its whiteout names the path it hides.
        earlier = [self.member("app/.env")]
        later = [self.member("app/.wh..env"), self.member("app/.wh..wh..opq")]
        self.assertEqual(["app/.env"], vc.forbidden_paths(earlier))
        self.assertEqual(["app/.env"], [m.path for m in vc.whiteout_targets(later)])
        self.assertEqual(["app/.env"], vc.forbidden_paths(vc.whiteout_targets(later)))

    def test_member_names_keep_the_dot_of_root_entries(self) -> None:
        # K23: docker export names root entries ".env", not "./.env".
        self.assertEqual(".env", vc.member_name(".env"))
        self.assertEqual(".env", vc.member_name("./.env"))
        self.assertEqual(".dockerenv", vc.member_name(".dockerenv"))
        self.assertEqual("app/main.py", vc.member_name("./app/main.py"))
        self.assertEqual("etc/passwd", vc.member_name("/etc/passwd"))

    def test_ownership_rules(self) -> None:
        members = [
            self.member("app/chroma_index", vc.RUNTIME_UID, kind="dir"),
            self.member("app/chroma_index/chroma.sqlite3", vc.RUNTIME_UID),
            self.member("app/chroma_index/x/header.bin", 0),
            self.member("app/src/api/app.py", vc.RUNTIME_UID),
            self.member("app/main.py", 0, 0o666),
            self.member("app/static/app.js", 0),
        ]
        found = vc.ownership_issues(members)
        self.assertEqual(3, len(found))
        self.assertTrue(any("header.bin is not owned" in issue for issue in found))
        self.assertTrue(any("app.py is owned by the runtime user" in issue for issue in found))
        self.assertTrue(any("main.py is world-writable" in issue for issue in found))

    def test_record_hash_matches_the_wheel_record_format(self) -> None:
        with tempfile.TemporaryDirectory() as holder:
            site = Path(holder)
            (site / "pkg").mkdir()
            (site / "pkg" / "m.py").write_bytes(b"print(1)\n")
            digest = base64.urlsafe_b64encode(hashlib.sha256(b"print(1)\n").digest())
            expected = "sha256=" + digest.rstrip(b"=").decode()
            info = site / "pkg-1.0.dist-info"
            info.mkdir()
            (info / "RECORD").write_text(f"pkg/m.py,{expected},9\npkg-1.0.dist-info/RECORD,,\n")
            self.assertEqual({"pkg/m.py": expected}, vc.read_records(site))
            self.assertEqual(expected, vc.record_hash(site / "pkg" / "m.py"))

    def test_pyc_source(self) -> None:
        self.assertEqual(
            "opt/x/pkg/name.py", vc.pyc_source("opt/x/pkg/__pycache__/name.cpython-313.pyc")
        )
        self.assertIsNone(vc.pyc_source("opt/x/pkg/name.cpython-313.pyc"))
        self.assertIsNone(vc.pyc_source("opt/x/pkg/__pycache__/name.py"))

    def test_recompile_snippet_matches_python_bytecode(self) -> None:
        # The in-image check, run here on a file compiled the way pip compiles.
        import py_compile
        import subprocess

        with tempfile.TemporaryDirectory() as holder:
            source = Path(holder) / "pkg" / "mod.py"
            source.parent.mkdir()
            source.write_text("VALUE = 'x' * 3\n", encoding="utf-8")
            pyc = Path(py_compile.compile(str(source), doraise=True))
            name = str(pyc).lstrip("/")
            done = subprocess.run(
                [sys.executable, "-c", vc.RECOMPILE, name],
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertEqual({name: True}, json.loads(done.stdout))
            pyc.write_bytes(pyc.read_bytes() + b"planted")
            done = subprocess.run(
                [sys.executable, "-c", vc.RECOMPILE, name],
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertEqual({name: False}, json.loads(done.stdout))

    def test_findings_keep_no_matched_text(self) -> None:
        with tempfile.TemporaryDirectory() as holder:
            prefix = Path(holder)
            raw = [
                {
                    "RuleID": "generic-api-key",
                    "File": str(prefix / "app" / "x.py"),
                    "StartLine": 3,
                    "Match": "REDACTED",
                    "Secret": "REDACTED",
                    "Fingerprint": "f",
                }
            ]
            kept = vc.summarize_findings(raw, prefix)
        self.assertEqual([{"rule": "generic-api-key", "path": "app/x.py", "line": 3}], kept)

    def test_venv_integrity_detects_changed_and_unlisted_files(self) -> None:
        with tempfile.TemporaryDirectory() as holder:
            site = Path(holder) / "venv" / "lib" / "python3.13" / "site-packages"
            (site / "pkg").mkdir(parents=True)
            (site / "pkg" / "m.py").write_bytes(b"x = 1\n")
            (site / "pkg" / "m.cpython-313.pyc").write_bytes(b"compiled")
            info = site / "pkg-1.0.dist-info"
            info.mkdir()
            line = f"pkg/m.py,{vc.record_hash(site / 'pkg' / 'm.py')},6\n"
            (info / "RECORD").write_text(line + "pkg-1.0.dist-info/RECORD,,\n")
            self.assertTrue(vc.venv_integrity(site)["intact"])
            (site / "pkg" / "m.py").write_bytes(b"x = 2\n")
            (site / "pkg" / "added.py").write_bytes(b"planted\n")
            result = vc.venv_integrity(site)
            self.assertFalse(result["intact"])
            self.assertEqual(["lib/python3.13/site-packages/pkg/m.py"], result["different"])
            self.assertEqual(["pkg/added.py"], result["unlisted_not_pyc"])


@unittest.skipIf(shutil.which("gitleaks") is None, "gitleaks is not installed")
class ScannerCoverageTests(unittest.TestCase):
    """Gitleaks' default rules skip some paths by name; the verifier rescans them."""

    def setUp(self) -> None:
        self.holder = tempfile.TemporaryDirectory()
        self.addCleanup(self.holder.cleanup)
        self.root = Path(self.holder.name)
        self.target = self.root / "layer"
        alphabet = string.ascii_letters + string.digits
        self.line = 'token = "ghp_' + "".join(secrets.choice(alphabet) for _ in range(36)) + '"\n'
        for path in ("app/src/m.py", "opt/venv/lib/site-packages/p/m.py", "app/idx/d.bin"):
            (self.target / path).parent.mkdir(parents=True, exist_ok=True)
            (self.target / path).write_text(self.line, encoding="utf-8")

    def test_default_rules_skip_site_packages_and_bin_files(self) -> None:
        skipped = vc.skipped_by_scanner(
            vc.regular_files(self.target), ROOT / ".gitleaks.toml", self.root
        )
        self.assertEqual({"opt/venv/lib/site-packages/p/m.py", "app/idx/d.bin"}, skipped)

    def test_full_coverage_finds_a_token_in_a_skipped_path(self) -> None:
        findings, coverage = vc.scan_with_full_coverage(
            self.target, ROOT / ".gitleaks.toml", self.root
        )
        self.assertEqual(
            ["app/idx/d.bin", "app/src/m.py", "opt/venv/lib/site-packages/p/m.py"],
            sorted(finding["path"] for finding in findings),
        )
        self.assertEqual(2, coverage["rescanned"])
        self.assertEqual(self.line, (self.target / "app/idx/d.bin").read_text())
        self.assertNotIn(self.line.strip(), json.dumps(findings))


@unittest.skipIf(shutil.which("gitleaks") is None, "gitleaks is not installed")
class ContentTypeCoverageTests(unittest.TestCase):
    """K13/K18: Gitleaks skips SQLite and other binaries by content type."""

    def setUp(self) -> None:
        self.holder = tempfile.TemporaryDirectory()
        self.addCleanup(self.holder.cleanup)
        self.root = Path(self.holder.name)
        alphabet = string.ascii_letters + string.digits
        self.line = 'token = "ghp_' + "".join(secrets.choice(alphabet) for _ in range(36)) + '"'

    def test_a_token_inside_a_sqlite_file_is_found_and_located(self) -> None:
        import sqlite3

        target = self.root / "layer"
        database = target / "app/chroma_index/chroma.sqlite3"
        database.parent.mkdir(parents=True)
        connection = sqlite3.connect(database)
        connection.execute("CREATE TABLE notes (title TEXT, body TEXT)")
        connection.execute("INSERT INTO notes VALUES (?, ?)", ("public heading", self.line))
        connection.commit()
        connection.close()
        findings, coverage = vc.scan_with_full_coverage(target, ROOT / ".gitleaks.toml", self.root)
        self.assertEqual(["app/chroma_index/chroma.sqlite3"], [f["path"] for f in findings])
        self.assertEqual("sqlite values", findings[0]["text_form"])
        self.assertEqual("notes.body row 1", findings[0]["location"])
        self.assertEqual(1, coverage["skipped_by_content_type"])
        self.assertNotIn(self.line, json.dumps(vc.strip_private(findings)))

    def test_tokens_inside_compressed_and_executable_files_are_found(self) -> None:
        import gzip
        import io
        import zipfile

        target = self.root / "layer"
        (target / "lib").mkdir(parents=True)
        (target / "lib/a.so").write_bytes(b"\x7fELF\x02\x01\x01" + bytes(57) + self.line.encode())
        (target / "lib/b.gz").write_bytes(gzip.compress(self.line.encode()))
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("inner/c.txt", self.line)
        (target / "lib/c.whl").write_bytes(buffer.getvalue())
        findings, _ = vc.scan_with_full_coverage(target, ROOT / ".gitleaks.toml", self.root)
        found = {str(f["path"]).split("!")[0] for f in findings}
        self.assertEqual({"lib/a.so", "lib/b.gz", "lib/c.whl"}, found)

    def test_text_forms_that_start_with_a_magic_number_are_still_scanned(self) -> None:
        # The first image run left six text forms unscanned: strings of bzip2 and ar
        # files begin with printable magic bytes ("BZh", "!<arch>").
        import bz2

        target = self.root / "layer"
        (target / "lib").mkdir(parents=True)
        (target / "lib/d.bz2").write_bytes(bz2.compress(self.line.encode()))
        (target / "lib/e.a").write_bytes(b"!<arch>\n" + bytes(8) + self.line.encode() + bytes(8))
        findings, coverage = vc.scan_with_full_coverage(target, ROOT / ".gitleaks.toml", self.root)
        self.assertEqual({"lib/d.bz2", "lib/e.a"}, {str(f["path"]) for f in findings})
        self.assertEqual([], coverage["uncovered"])
        self.assertEqual("ok", coverage["status"])

    def test_the_self_test_passes(self) -> None:
        self.assertEqual(
            {"sqlite": True, "elf": True, "gzip": True, "status_ok": True},
            vc.content_coverage_self_test(ROOT / ".gitleaks.toml", self.root),
        )


class TextFormTests(unittest.TestCase):
    def test_sqlite_value_dump_puts_each_value_on_its_own_lines(self) -> None:
        import sqlite3

        with tempfile.TemporaryDirectory() as holder:
            database = Path(holder) / "d.sqlite"
            connection = sqlite3.connect(database)
            connection.execute("CREATE TABLE t (a TEXT, b BLOB, c INTEGER)")
            connection.execute(
                "INSERT INTO t VALUES (?, ?, ?)", ("one\ntwo", b"\x00readable\x01", 3)
            )
            connection.commit()
            connection.close()
            out = Path(holder) / "d.txt"
            index = vc.sqlite_value_dump(database, out)
            self.assertIsNotNone(index)
            assert index is not None
            lines = out.read_text(encoding="utf-8").splitlines()
            spans = {location: lines[first - 1 : last] for first, last, location in index}
            self.assertEqual(["one", "two"], spans["t.a row 1"])
            self.assertEqual(["readable"], spans["t.b row 1"])
            self.assertNotIn("t.c row 1", spans)

    def test_binary_text_form_unpacks_gzip_zip_and_tar(self) -> None:
        import gzip
        import io
        import tarfile
        import zipfile

        payload = b"\x00\x01visible text here\x02"
        self.assertIn(b"visible text here", vc.binary_text_form(gzip.compress(payload)))
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("x.bin", payload)
        self.assertIn(b"visible text here", vc.binary_text_form(buffer.getvalue()))
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w") as archive:
            info = tarfile.TarInfo("x.bin")
            info.size = len(payload)
            archive.addfile(info, io.BytesIO(payload))
        self.assertIn(b"visible text here", vc.binary_text_form(buffer.getvalue()))

    def test_skip_lines_are_parsed(self) -> None:
        line = (
            "6:32PM DBG skipping binary file mime_type=application/vnd.sqlite3 path=/x/app/p.sqlite"
        )
        match = vc.SKIP_LINE.search(line)
        assert match is not None
        self.assertEqual(("application/vnd.sqlite3", "/x/app/p.sqlite"), match.groups())

    def test_public_value_review(self) -> None:
        corpus = "PEP 1 heading\nSome body text"
        self.assertTrue(vc.review_public_value({"_value": "PEP 1 heading"}, corpus))
        self.assertFalse(vc.review_public_value({"_value": "not there"}, corpus))
        self.assertFalse(vc.review_public_value({"_value": "PEP 1 heading"}, None))
        self.assertFalse(vc.review_public_value({}, corpus))
        self.assertEqual([{"a": 1}], vc.strip_private([{"a": 1, "_value": "x"}]))


class RunHelperTests(unittest.TestCase):
    def test_parse_sse(self) -> None:
        lines = [
            ": keep-alive",
            "event: token",
            'data: {"text": "a"}',
            "",
            "event: done",
            'data: {"status": "error"}',
            "data: more",
            "",
        ]
        self.assertEqual(
            [("token", '{"text": "a"}'), ("done", '{"status": "error"}\nmore')],
            vc.parse_sse(lines),
        )

    def test_summarize_stream(self) -> None:
        frames = [
            ("trace", json.dumps({"type": "turn_start"})),
            ("error", json.dumps({"code": "providers_unavailable", "message": "m"})),
            ("done", json.dumps({"status": "error"})),
        ]
        summary = vc.summarize_stream(
            {
                "status": 200,
                "headers": {"content-type": "text/event-stream", "x-accel-buffering": "no"},
                "frames": frames,
            }
        )
        self.assertEqual("done", summary["last_frame"])
        self.assertEqual(["providers_unavailable"], summary["error_codes"])
        self.assertEqual("error", summary["done_status"])
        self.assertEqual([], vc.stream_issues(summary, expect_error=True))
        broken = {**summary, "last_frame": "token", "x_accel_buffering": None}
        self.assertEqual(2, len(vc.stream_issues(broken, expect_error=True)))

    def test_summarize_health_keeps_statuses_only(self) -> None:
        payload = {
            "status": "degraded",
            "warmup": {"state": "finished", "vector_index": "ok (16591 chunks)"},
            "components": {
                "configuration": {
                    "status": "ok",
                    "credentials": {"openai": False, "tavily": True},
                },
                "vector_index": {
                    "status": "ok",
                    "warmup_check": "ok (16591 chunks)",
                    "read_only_copy": True,
                    "path": "/app/chroma_index",
                },
                "tavily_mcp": {"status": "unavailable", "state": "failed", "detail": "x"},
            },
        }
        summary = vc.summarize_health(payload)
        self.assertEqual("degraded", summary["status"])
        self.assertTrue(summary["vector_index"]["read_only_copy"])
        self.assertEqual({"openai": False, "tavily": True}, summary["credentials_configured"])
        self.assertNotIn("detail", json.dumps(summary))
        self.assertNotIn("/app/chroma_index", json.dumps(summary))

    def test_parse_memory(self) -> None:
        self.assertEqual(512.3, vc.parse_memory("512.3MiB / 1GiB"))
        self.assertEqual(1228.8, vc.parse_memory("1.2GiB / 2GiB"))
        self.assertEqual(0.5, vc.parse_memory("512KiB / 1GiB"))
        self.assertIsNone(vc.parse_memory("--"))

    def test_expectations(self) -> None:
        scenario = vc.scenarios("s")["read-only"]
        health = {
            "vector_index": {"status": "ok", "read_only_copy": True, "warmup_check": "ok (1)"},
            "warmup": {"metadata_db": "ok (745 PEPs)"},
            "tavily_mcp": {},
        }
        self.assertEqual([], vc.expectation_issues(scenario, health))
        in_place = {**health, "vector_index": {**health["vector_index"], "read_only_copy": False}}
        self.assertTrue(vc.expectation_issues(scenario, in_place))
        self.assertTrue(vc.expectation_issues(vc.scenarios("s")["no-keys"], health))
        # Without an OpenAI key the warm-up cannot open the index; the state after
        # the chunk request decides, and no probe query is expected.
        no_keys = vc.scenarios("s")["no-keys"]
        self.assertFalse(no_keys.expect_probe)
        before = {**in_place, "vector_index": {"status": "degraded", "warmup_check": "failed"}}
        self.assertEqual([], vc.expectation_issues(no_keys, before, in_place))
        failed_probe = {**health, "vector_index": {**health["vector_index"], "warmup_check": "x"}}
        self.assertTrue(vc.expectation_issues(scenario, failed_probe))


def frames(*items: tuple[str, dict[str, object]]) -> list[tuple[str, str]]:
    return [(event, json.dumps(payload)) for event, payload in items]


class KeyedRunTests(unittest.TestCase):
    """K27 and K29: a keyed turn must really answer and do what the native run did."""

    def good_turn(self) -> list[tuple[str, str]]:
        return frames(
            ("trace", {"type": "state_load", "messages": 4}),
            ("trace", {"type": "rag_retrieval", "tool": "search_corpus"}),
            ("trace", {"type": "llm_call", "total_cost_usd": 0.01}),
            ("token", {"text": "Use "}),
            ("token", {"text": "snake_case."}),
            ("citation", {"marker": "S1", "chunk_id": "pep-0008#s32-c01"}),
            (
                "done",
                {
                    "status": "completed",
                    "answer_status": "answered",
                    "summary": {"agents": ["research"], "companies": ["Google", "OpenAI"]},
                },
            ),
        )

    def summary(self, items: list[tuple[str, str]]) -> dict[str, object]:
        return vc.summarize_stream(
            {
                "status": 200,
                "headers": {"content-type": "text/event-stream", "x-accel-buffering": "no"},
                "frames": items,
            }
        )

    def test_turn_facts(self) -> None:
        facts = vc.turn_facts(self.good_turn())
        self.assertEqual(["research"], facts["agents"])
        self.assertEqual(["search_corpus"], facts["tools"])
        self.assertEqual(["chunk"], facts["citation_kinds"])
        self.assertEqual(4, facts["state_load_messages"])
        self.assertEqual(0.01, facts["llm_cost_usd"])
        self.assertEqual("Use snake_case.", vc.answer_text(self.good_turn()))

    def test_a_failed_keyed_turn_is_not_a_pass(self) -> None:
        # K27: before the fix, a turn ending error then done passed the keys run.
        spec = {"expect": {"tools_any": ["search_corpus"], "citation_kinds": ["chunk"]}}
        good = self.good_turn()
        self.assertEqual([], vc.turn_issues(spec, self.summary(good), vc.turn_facts(good), "x"))
        failed = frames(
            ("error", {"code": "providers_unavailable"}),
            ("done", {"status": "error", "answer_status": None, "summary": {}}),
        )
        problems = vc.turn_issues(spec, self.summary(failed), vc.turn_facts(failed), "")
        for expected in (
            "error frames",
            "done status",
            "no token frame",
            "search_corpus",
            "no chunk citation",
        ):
            self.assertTrue(any(expected in p for p in problems), (expected, problems))

    def test_memory_and_answer_expectations(self) -> None:
        spec = {"expect": {"state_load_max": 0, "answer_excludes": ["accepted first"]}}
        turn = self.good_turn()
        problems = vc.turn_issues(
            spec, self.summary(turn), vc.turn_facts(turn), "PEP 634 was accepted first"
        )
        self.assertTrue(any("at most 0" in p for p in problems))
        self.assertTrue(any("must not know" in p for p in problems))

    def test_keyed_health_requires_everything_up(self) -> None:
        healthy = {
            "status": "ok",
            "warmup": {"tavily_mcp": "ok"},
            "components": {
                "providers": "ok",
                "tavily_mcp": "ok",
                "vector_index": "ok",
                "metadata_db": "ok",
            },
            "credentials_configured": {
                "openai": True,
                "anthropic": True,
                "google": True,
                "tavily": True,
            },
        }
        self.assertEqual([], vc.keyed_health_issues(healthy))
        broken = {
            **healthy,
            "warmup": {"tavily_mcp": "failed (TavilyUnavailable)"},
            "components": {**healthy["components"], "tavily_mcp": "degraded"},
            "credentials_configured": {**healthy["credentials_configured"], "google": False},
        }
        problems = vc.keyed_health_issues(broken)
        self.assertTrue(any("google" in p for p in problems))
        self.assertTrue(any("Tavily tool discovery" in p for p in problems))

    def test_the_turn_set_matches_its_native_evidence(self) -> None:
        data = vc.load_turn_set(ROOT / "evaluation/m7/m5-live-set-v1.json")
        self.assertEqual(8, len(data["turns"]))
        self.assertEqual(["Anthropic", "Google", "OpenAI"], data["native_companies"])
        self.assertEqual({"s1"}, {t["session"] for t in data["turns"][:7]})
        self.assertEqual("s2", data["turns"][7]["session"])
        # Per-turn estimates keep the expected total (native about USD 0.33) under the cap.
        self.assertLess(sum(t["native"]["llm_cost_usd"] for t in data["turns"]), 0.40)
        for turn in data["turns"]:
            self.assertLessEqual(vc.turn_estimate(turn), 0.25)

    def test_a_changed_native_evidence_hash_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as holder:
            data = json.loads((ROOT / "evaluation/m7/m5-live-set-v1.json").read_text())
            data["native_evidence"]["sha256"] = "0" * 64
            path = Path(holder) / "set.json"
            path.write_text(json.dumps(data))
            with self.assertRaises(ValueError):
                vc.load_turn_set(path)


class SigtermStreamTests(unittest.TestCase):
    """K8 as M6 implements it: error (server_shutting_down), then done (error)."""

    def test_the_m6_contract_passes(self) -> None:
        good = frames(
            ("trace", {"type": "llm_route"}),
            ("error", {"turn_id": "t", "code": "server_shutting_down", "message": "m"}),
            ("done", {"turn_id": "t", "session_id": "s", "status": "error"}),
        )
        self.assertEqual([], vc.sigterm_stream_issues(good, 3.2, 4.0))
        self.assertTrue(vc.sigterm_stream_issues(good, 4.5, 4.0))

    def test_a_dropped_stream_or_another_code_fails(self) -> None:
        dropped = frames(("trace", {"type": "llm_route"}), ("trace", {"type": "x"}))
        self.assertTrue(vc.sigterm_stream_issues(dropped, 1.0, 4.0))
        other = frames(("error", {"code": "stream_failed"}), ("done", {"status": "error"}))
        self.assertTrue(
            any("code stream_failed" in i for i in vc.sigterm_stream_issues(other, 1.0, 4.0))
        )

    def test_the_constant_matches_the_dockerfile(self) -> None:
        facts, _ = vc.dockerfile_issues(DOCKERFILE, CANCEL_WAIT)
        self.assertEqual(vc.GRACEFUL_SHUTDOWN_SECONDS, facts["graceful_shutdown_seconds"])


@unittest.skipIf(shutil.which("docker") is None, "docker is not installed")
class BasePlatformTests(unittest.TestCase):
    def test_the_base_is_inspected_for_the_requested_platform(self) -> None:
        # The first amd64 image check matched no base layer: without --platform the
        # multi-platform tag resolved to this machine's (arm64) base.
        amd64 = vc.base_inspect(ROOT, "linux/amd64")
        arm64 = vc.base_inspect(ROOT, "linux/arm64")
        if not amd64 or not arm64:
            self.skipTest("the pinned base is not available for both platforms here")
        self.assertEqual("amd64", amd64["Architecture"])
        self.assertEqual("arm64", arm64["Architecture"])
        self.assertNotEqual(amd64["RootFS"]["Layers"], arm64["RootFS"]["Layers"])


class RunHelperDecodingTests(unittest.TestCase):
    def test_output_that_is_not_utf8_does_not_raise(self) -> None:
        # `pmset -g log` contains such bytes; the run B guard reads it.
        done = vc.run([sys.executable, "-c", "import sys; sys.stdout.buffer.write(b'a\\xd5b')"])
        self.assertEqual(0, done.returncode)
        self.assertEqual("a" + chr(0xFFFD) + "b", done.stdout)


class Pid1Tests(unittest.TestCase):
    def test_top_pid1_strips_the_rosetta_wrapper(self) -> None:
        # Seen on linux/amd64 under Docker Desktop's Rosetta emulation.
        emulated = (
            "PID                 COMMAND\n"
            "2278  /run/rosetta/rosetta /opt/venv/bin/python /opt/venv/bin/python x\n"
            "2263  /run/rosetta/rosetta /usr/bin/tini /usr/bin/tini -e 143 -- sh -c u\n"
        )
        self.assertEqual("/usr/bin/tini -e 143 -- sh -c u", vc.top_pid1(emulated))
        native = "PID  COMMAND\n91   /usr/bin/tini -e 143 -- sh -c u\n95   python x\n"
        self.assertEqual("/usr/bin/tini -e 143 -- sh -c u", vc.top_pid1(native))
        self.assertEqual("", vc.top_pid1("PID COMMAND\n"))


class BatteryRuleTests(unittest.TestCase):
    """Owner decision 2026-10-28T03:00:29Z: battery allowed, 20 percent floor, and an
    up-front estimate that the battery lasts the run."""

    AC = "Now drawing from 'AC Power'\n -InternalBattery-0 (id=1)\t96%; charged; 0:00 remaining"
    BATTERY = (
        "Now drawing from 'Battery Power'\n"
        " -InternalBattery-0 (id=1)\t74%; discharging; 5:12 remaining present: true"
    )

    def test_parse_battery(self) -> None:
        self.assertEqual(
            {"ac_power": False, "percent": 74, "minutes_left": 312},
            vc.parse_battery(self.BATTERY),
        )
        self.assertTrue(vc.parse_battery(self.AC)["ac_power"])
        estimating = "Now drawing from 'Battery Power'\n x\t50%; discharging; (no estimate)"
        self.assertIsNone(vc.parse_battery(estimating)["minutes_left"])

    def test_battery_plan(self) -> None:
        self.assertTrue(vc.battery_plan(vc.parse_battery(self.AC), 8)[0])
        self.assertTrue(vc.battery_plan(vc.parse_battery(self.BATTERY), 8)[0])
        low = {"ac_power": False, "percent": 19, "minutes_left": 300}
        self.assertFalse(vc.battery_plan(low, 8)[0])
        short = {"ac_power": False, "percent": 60, "minutes_left": 20}
        self.assertIn("ask the owner", vc.battery_plan(short, 8)[1])
        unknown = {"ac_power": False, "percent": 60, "minutes_left": None}
        self.assertIn("ask the owner", vc.battery_plan(unknown, 8)[1])


class LeakPatternTests(unittest.TestCase):
    def test_tavily_patterns(self) -> None:
        key = "tvly-dev-" + "".join(secrets.choice(string.ascii_letters) for _ in range(32))
        self.assertTrue(vc.TAVILY_LEAK.search(f"TAVILY_API_KEY={key}"))
        self.assertTrue(
            vc.TAVILY_LEAK.search(f"https://mcp.tavily.com/mcp/?tavilyApiKey={key[5:]}")
        )
        self.assertFalse(vc.TAVILY_LEAK.search("https://mcp.tavily.com/mcp/?tavilyApiKey=***"))
        self.assertFalse(vc.TAVILY_LEAK.search("https://mcp.tavily.com/mcp/"))

    def test_only_entries_inherited_unchanged_are_scrubbed(self) -> None:
        text = 'ENV GPG_KEY=ABC123 && ENV OPENAI_API_KEY=sk-x "GPG_KEY=DIFFERENT"'
        scrubbed = vc.scrub_inherited(text, ["GPG_KEY=ABC123"])
        self.assertNotIn("ABC123", scrubbed)
        self.assertIn("OPENAI_API_KEY=sk-x", scrubbed)
        self.assertIn("GPG_KEY=DIFFERENT", scrubbed)

    def test_dirty_paths_ignore_ledger_records(self) -> None:
        porcelain = (
            "?? assignment2/planning/events/1.json\n"
            "?? assignment2/planning/evidence/r.json\n"
            " M assignment2/Dockerfile\n"
        )
        self.assertEqual(["Dockerfile"], vc.dirty_paths(porcelain, "assignment2/"))
        self.assertEqual(
            [], vc.dirty_paths("?? assignment2/planning/events/1.json\n", "assignment2/")
        )


class ScenarioSafetyTests(unittest.TestCase):
    def test_fake_keys_are_the_sentinel_and_only_keys_uses_an_env_file(self) -> None:
        sentinel = "sentinel-value"
        for name, scenario in vc.scenarios(sentinel).items():
            with self.subTest(scenario=name):
                for key, value in scenario.env.items():
                    if vc.SECRET_NAME.search(key):
                        self.assertEqual(sentinel, value)
                    if key.endswith("_BASE_URL") or key.endswith("_MCP_URL"):
                        # Fake keys only ever go to a local or in-network endpoint.
                        self.assertRegex(value, r"^http://(127\.0\.0\.1|a2-m7-tarpit)")
                self.assertEqual(name == "keys", scenario.needs_env_file)
                self.assertNotIn("--env-file", scenario.docker_args)

    def test_guards_return_before_any_docker_call(self) -> None:
        scenarios = vc.scenarios("s")
        refused = vc.run_scenario("img", scenarios["keys"], "s")
        self.assertFalse(refused["passed"])
        self.assertIn("this scenario needs --env-file", refused["issues"])
        paid = vc.run_scenario("img", scenarios["no-keys"], "s", paid_turns=1)
        self.assertIn("--paid-turns applies only to keys", paid["issues"])
        unset = vc.run_scenario("img", scenarios["keys"], "s", env_file="f", paid_turns=1)
        self.assertIn("--paid-turns needs a turn set", unset["issues"])

    def test_the_new_scenarios(self) -> None:
        scenarios = vc.scenarios("s")
        self.assertEqual(9090, scenarios["port-9090"].port)
        self.assertEqual({"PORT": "9090"}, scenarios["port-9090"].env)
        self.assertEqual(0.3, scenarios["sigterm-during-startup"].sigterm_at_start)
        self.assertFalse(scenarios["no-network"].network)

    def test_a_report_with_a_finding_keeps_only_why(self) -> None:
        report = {"scenario": "keys", "image": "i", "passed": True, "issues": [], "health": {}}
        self.assertEqual(0, vc.guard_report(report, 0)["report_gitleaks_findings"])
        self.assertTrue(vc.guard_report(report, 0)["passed"])
        flagged = vc.guard_report(report, 1)
        self.assertEqual({"scenario", "image", "passed", "issues"}, set(flagged))
        self.assertFalse(flagged["passed"])
        self.assertFalse(vc.guard_report(report, None)["passed"])

    def test_synthetic_context_never_copies_file_content(self) -> None:
        with tempfile.TemporaryDirectory() as holder:
            root = Path(holder) / "a2"
            for name in ("Dockerfile", ".dockerignore", ".gcloudignore"):
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_text("*\n", encoding="utf-8")
            (root / "src" / "__pycache__").mkdir(parents=True)
            (root / "src" / "a.py").write_text("real code\n", encoding="utf-8")
            (root / "src" / "__pycache__" / "a.pyc").write_bytes(b"x")
            (root / ".env").write_text("REAL=1\n", encoding="utf-8")
            (root / "main.py").write_text("real\n", encoding="utf-8")
            target = Path(holder) / "copy"
            expected = vc.synthetic_tree(root, target)
            self.assertEqual(["main.py", "src/a.py"], expected)
            self.assertEqual("", (target / "src" / "a.py").read_text(encoding="utf-8"))
            self.assertEqual("probe\n", (target / ".env").read_text(encoding="utf-8"))

    def plant(self, root: Path, names: tuple[str, ...]) -> None:
        for name in names:
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_text("x\n", encoding="utf-8")

    RUNTIME = (
        "main.py",
        "src/x.py",
        "static/app.js",
        "chroma_index/c.sqlite3",
        "data/generated/peps.sqlite",
        "data/corpus/manifest-v2.json",
    )
    WANTED = (
        ".env.example",
        "docs/sections/a.md",
        "pyproject.toml",
        "requirements.txt",
        "tests/app/test_x.py",
    )
    # Git-ignored local files that must never reach a build context (K16/K19).
    PRIVATE = (
        ".env",
        ".env.local",
        ".envrc",
        ".artifacts/m9/answers.json",
        ".private/raw.jsonl",
        "logs/server.log",
        "secrets/sa-key.json",
        "credentials.json",
        "deploy-key.pem",
        "tests/.envrc",
        "docs/notes.log",
        ".claude/settings.local.json",
        "my-service-account.json",
    )

    def test_suite_extras_without_git_use_the_allowlist(self) -> None:
        with tempfile.TemporaryDirectory() as holder:
            root = Path(holder) / "a2"
            self.plant(root, self.RUNTIME + self.WANTED + self.PRIVATE)
            target = Path(holder) / "repo"
            count, source = vc.copy_repo_extras(root, target)
            copied = sorted(
                p.relative_to(target).as_posix() for p in target.rglob("*") if p.is_file()
            )
            self.assertEqual("allowlist", source)
            self.assertEqual(sorted(self.WANTED), copied)
            self.assertEqual(len(self.WANTED), count)

    @unittest.skipIf(shutil.which("git") is None, "git is not installed")
    def test_suite_extras_with_git_copy_tracked_files_only(self) -> None:
        import subprocess

        with tempfile.TemporaryDirectory() as holder:
            root = Path(holder) / "a2"
            self.plant(root, self.RUNTIME + self.WANTED)
            env = {
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_GLOBAL": "/dev/null",
                "PATH": "/usr/bin:/bin:/opt/homebrew/bin",
            }
            subprocess.run(["git", "init", "-q"], cwd=root, check=True, env=env)
            subprocess.run(["git", "add", "-A"], cwd=root, check=True, env=env)
            self.plant(root, self.PRIVATE)  # Present but untracked, as if ignored.
            target = Path(holder) / "repo"
            _, source = vc.copy_repo_extras(root, target)
            copied = sorted(
                p.relative_to(target).as_posix() for p in target.rglob("*") if p.is_file()
            )
            self.assertEqual("git ls-files", source)
            self.assertEqual(sorted(self.WANTED), copied)


if __name__ == "__main__":
    unittest.main()
