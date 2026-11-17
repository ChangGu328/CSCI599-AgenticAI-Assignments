"""Offline tests of ``scripts/build_release.py`` (T-SUB-01, T-SUB-02, T-SUB-04).

Every ZIP here is built from a TEST DOUBLE: a temporary Git repository with a tiny
synthetic ``assignment3`` tree and synthetic versions of the three records the release
manifest reads. These tests show what the tool does with such a tree, not that the real
release is complete or secret-free: that is what a build and a verify of the real commit
show. Unsafe samples (a mail address outside the reserved domains, a Cloud Run host, a
credential shape, a private key header) are assembled at run time, so that this file
holds none. Standard library and ``git``; no network.
"""

from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "build_release.py"


def _load() -> Any:
    name = "a3_build_release_under_test"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Registered before execution: dataclasses look their module up by name.
    sys.modules[name] = module
    saved = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = saved
    return module


release: Any = _load()

GIT = shutil.which("git")
GITLEAKS = shutil.which("gitleaks")
# A synthetic ZIP name of the required shape; the words are distinctive so that a test
# can show that they appear nowhere but in the name of the output file.
ZIP_NAME = "zqfirst_zqlast_a3.zip"
NAME_WORDS = ("zqfirst", "zqlast")
AT = "@"
OUTSIDE_ADDRESS = "pat.sample" + AT + "zqmailhost" + ".com"
RESERVED_ADDRESS = "pat.sample" + AT + "example" + ".org"
CLOUD_RUN = "run" + "." + "app"
VIDEO = "c0ffee" * 10 + "abcd"
DIGEST = "sha256:" + "ab" * 32
SKILL_COMMIT = "0123456789abcdef" * 2 + "01234567"
IMAGE_COMMIT = "fedcba9876543210" * 2 + "fedcba98"
START = "2026-11-15T09:20:57Z"
END = "2026-11-17T09:25:05Z"


def records() -> dict[str, str]:
    """Synthetic versions of the three records the manifest reads."""
    freeze = {
        "freeze": {
            "freeze_commit": "abc1234",
            "image_source_commit": IMAGE_COMMIT,
            "image_digest": DIGEST,
            "build_id_on_instance": "fedcba987654",
            "instance_description": {"name": "demo-instance", "region": "demo-region1"},
            "lockfiles": [{"path": "assignment3/uv.lock", "sha256": "cd" * 32}],
        }
    }
    skill = {"public_repository": {"commit": SKILL_COMMIT}}
    window = {"window": {"start_utc": START, "end_utc": END}}
    return {
        release.FREEZE_RECORD: json.dumps(freeze, indent=1) + "\n",
        release.SKILL_RECORD: json.dumps(skill, indent=1) + "\n",
        release.WINDOW_END_RECORD: json.dumps(window, indent=1) + "\n",
    }


def base_files() -> dict[str, str]:
    return {
        "README.md": "# Synthetic fixture\n",
        "pyproject.toml": '[project]\nname = "fixture"\n',
        "uv.lock": "version = 1\n",
        ".gitleaks.toml": 'title = "fixture"\n\n[extend]\nuseDefault = true\n',
        "src/app.py": 'print("fixture")\n',
        "scripts/run.sh": "#!/bin/sh\necho fixture\n",
        "notes/contact.md": "Write to " + RESERVED_ADDRESS + " for the synthetic demo.\n",
        **records(),
    }


def git_env() -> dict[str, str]:
    """The environment of the fixture's own git commands: no user or system settings."""
    identity = "fixture" + AT + "example" + ".invalid"
    return {
        **os.environ,
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "Fixture",
        "GIT_AUTHOR_EMAIL": identity,
        "GIT_COMMITTER_NAME": "Fixture",
        "GIT_COMMITTER_EMAIL": identity,
        "GIT_AUTHOR_DATE": "2026-11-17T00:00:00Z",
        "GIT_COMMITTER_DATE": "2026-11-17T00:00:00Z",
    }


def run_git(repo: Path, *arguments: str) -> str:
    assert GIT is not None
    done = subprocess.run(
        [GIT, "-C", str(repo), "-c", "commit.gpgsign=false", *arguments],
        capture_output=True,
        check=True,
        env=git_env(),
        stdin=subprocess.DEVNULL,
        timeout=60,
    )
    return done.stdout.decode("utf-8").strip()


def make_repo(
    parent: Path,
    files: Mapping[str, str] | None = None,
    omit: tuple[str, ...] = (),
    executable: tuple[str, ...] = ("scripts/run.sh",),
) -> tuple[Path, str]:
    """A Git repository under ``parent`` whose ``assignment3`` holds ``files`` (default:
    the base fixture). Returns the assignment directory and the commit id."""
    repo = parent / "repo"
    assignment = repo / "assignment3"
    chosen = dict(base_files() if files is None else files)
    for name in omit:
        chosen.pop(name)
    for name, text in chosen.items():
        path = assignment / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="ascii")
    run_git(repo, "init", "-q")
    run_git(repo, "add", "-A")
    for name in executable:
        run_git(repo, "update-index", "--chmod=+x", f"assignment3/{name}")
    run_git(repo, "commit", "-q", "-m", "synthetic fixture")
    return assignment, run_git(repo, "rev-parse", "HEAD")


def run_main(*arguments: str) -> tuple[int, str, str]:
    out = io.StringIO()
    err = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = release.main(list(arguments))
    return code, out.getvalue(), err.getvalue()


@contextlib.contextmanager
def temporary() -> Iterator[Path]:
    with tempfile.TemporaryDirectory(prefix="a3-release-test-") as raw:
        yield Path(raw)


def rewrite_zip(source: Path, target: Path, changes: Mapping[str, bytes | None]) -> None:
    """Copy ``source`` to ``target``, replacing (bytes) or dropping (None) the entries of
    ``changes`` by name and adding the names it does not hold."""
    with zipfile.ZipFile(source) as old, zipfile.ZipFile(target, "w") as new:
        for info in old.infolist():
            if info.filename in changes:
                replacement = changes[info.filename]
                if replacement is not None:
                    new.writestr(info, replacement)
                continue
            new.writestr(info, old.read(info))
        held = {info.filename for info in old.infolist()}
        for name, content in changes.items():
            if name not in held and content is not None:
                new.writestr(release.zip_info(name, release.FILE_MODE), content)


def nest_zip(source: Path, target: Path, folder: str) -> None:
    """Copy ``source`` to ``target`` with every entry moved under ``folder``: the layout
    with one top-level folder that the release no longer uses."""
    with zipfile.ZipFile(source) as old, zipfile.ZipFile(target, "w") as new:
        for info in old.infolist():
            new.writestr(release.zip_info(f"{folder}/{info.filename}", 0o644), old.read(info))


@unittest.skipIf(GIT is None, "git is not installed")
class BuildTests(unittest.TestCase):
    """A ZIP built twice from the same commit is the same file, and holds what the commit
    holds at the ZIP root, laid out and stamped as the build promises."""

    base: Path
    assignment: Path
    commit: str
    zip_a: Path
    zip_b: Path
    report_a: dict[str, Any]
    report_b: dict[str, Any]

    @classmethod
    def setUpClass(cls) -> None:
        holder = tempfile.TemporaryDirectory(prefix="a3-release-test-")
        cls.addClassCleanup(holder.cleanup)
        cls.base = Path(holder.name)
        cls.assignment, cls.commit = make_repo(cls.base)
        cls.zip_a = cls.base / "out-a" / ZIP_NAME
        cls.zip_b = cls.base / "out-b" / ZIP_NAME
        cls.report_a = release.build(cls.assignment, cls.commit, ZIP_NAME, cls.zip_a.parent, None)
        cls.report_b = release.build(cls.assignment, cls.commit, ZIP_NAME, cls.zip_b.parent, None)

    def manifest(self, path: Path | None = None) -> dict[str, Any]:
        with zipfile.ZipFile(path or self.zip_a) as archive:
            data: dict[str, Any] = json.loads(archive.read(release.MANIFEST))
        return data

    def test_two_builds_are_byte_identical(self) -> None:
        first = self.zip_a.read_bytes()
        second = self.zip_b.read_bytes()
        self.assertEqual(first, second)
        digest = hashlib.sha256(first).hexdigest()
        self.assertEqual(self.report_a["zip_sha256"], digest)
        self.assertEqual(self.report_b["zip_sha256"], digest)

    def test_every_entry_is_at_the_zip_root_with_fixed_stamps_and_modes(self) -> None:
        with zipfile.ZipFile(self.zip_a) as archive:
            infos = archive.infolist()
            names = [info.filename for info in infos]
            self.assertEqual(names, sorted(names))
            self.assertEqual(set(names), {*base_files(), release.MANIFEST})
            # README.md and the manifest sit at the root, with no folder above them.
            self.assertIn("README.md", names)
            self.assertIn(release.MANIFEST, names)
            self.assertIsNone(archive.testzip())
            self.assertEqual(archive.comment, b"")
            for info in infos:
                with self.subTest(name=info.filename):
                    self.assertTrue(info.filename.isascii())
                    self.assertFalse(info.filename.startswith(("/", "..")))
                    self.assertFalse(info.is_dir())
                    self.assertEqual(info.date_time, (1980, 1, 1, 0, 0, 0))
                    self.assertEqual(info.compress_type, zipfile.ZIP_DEFLATED)
                    self.assertEqual(info.create_system, 3)
                    self.assertEqual(info.extra, b"")
                    mode = info.external_attr >> 16
                    wanted = 0o100755 if info.filename == "scripts/run.sh" else 0o100644
                    self.assertEqual(mode, wanted)
            for name, text in base_files().items():
                self.assertEqual(archive.read(name), text.encode("ascii"))

    def test_manifest_fields(self) -> None:
        manifest = self.manifest()
        tree = run_git(self.assignment.parent, "rev-parse", f"{self.commit}:assignment3")
        files = base_files()
        self.assertEqual(manifest["schema"], "a3-release-manifest-v1")
        self.assertEqual(manifest["commit"], self.commit)
        self.assertEqual(manifest["assignment_tree"], tree)
        self.assertEqual(
            manifest["lockfiles"],
            [
                {"path": name, "sha256": hashlib.sha256(files[name].encode()).hexdigest()}
                for name in ("uv.lock", "pyproject.toml")
            ],
        )
        freeze = manifest["freeze"]
        self.assertEqual(freeze["record"], release.FREEZE_RECORD)
        self.assertEqual(freeze["freeze_commit"], "abc1234")
        self.assertEqual(freeze["image_source_commit"], IMAGE_COMMIT)
        self.assertEqual(freeze["image_digest"], DIGEST)
        self.assertEqual(freeze["build_id"], "fedcba987654")
        self.assertEqual(freeze["instance"], {"name": "demo-instance", "region": "demo-region1"})
        self.assertEqual(
            freeze["lockfiles"], [{"path": "assignment3/uv.lock", "sha256": "cd" * 32}]
        )
        self.assertEqual(manifest["public_skill"]["commit"], SKILL_COMMIT)
        self.assertEqual(manifest["public_skill"]["record"], release.SKILL_RECORD)
        self.assertEqual(manifest["window"]["start_utc"], START)
        self.assertEqual(manifest["window"]["end_utc"], END)
        self.assertEqual(manifest["window"]["record"], release.WINDOW_END_RECORD)
        self.assertIsNone(manifest["video"])
        self.assertEqual(manifest["file_count"], len(files))
        self.assertEqual(
            manifest["files"],
            [
                {"path": name, "sha256": hashlib.sha256(files[name].encode()).hexdigest()}
                for name in sorted(files)
            ],
        )

    def test_the_name_is_written_nowhere_in_the_zip_or_the_report(self) -> None:
        with zipfile.ZipFile(self.zip_a) as archive:
            for info in archive.infolist():
                text = archive.read(info).decode("ascii")
                for word in NAME_WORDS:
                    self.assertNotIn(word, info.filename)
                    self.assertNotIn(word, text, info.filename)
        printed = json.dumps(self.report_a)
        for word in NAME_WORDS:
            self.assertNotIn(word, printed)

    def test_video_digest_is_recorded_when_given(self) -> None:
        with temporary() as out:
            code, printed, _ = run_main(
                "build",
                "--commit",
                self.commit[:12],
                "--name",
                ZIP_NAME,
                "--out",
                str(out),
                "--video-sha256",
                VIDEO.upper(),
                "--repo",
                str(self.assignment),
            )
            self.assertEqual(code, release.EXIT_OK)
            manifest = self.manifest(out / ZIP_NAME)
            self.assertEqual(manifest["video"], {"sha256": VIDEO})
            self.assertEqual(manifest["commit"], self.commit)
            report = json.loads(printed)
            data = (out / ZIP_NAME).read_bytes()
            self.assertEqual(report["zip_sha256"], hashlib.sha256(data).hexdigest())
            for word in NAME_WORDS:
                self.assertNotIn(word, printed)

    def test_an_existing_output_file_is_never_replaced(self) -> None:
        before = self.zip_a.read_bytes()
        code, printed, errors = run_main(
            "build",
            "--commit",
            self.commit,
            "--name",
            ZIP_NAME,
            "--out",
            str(self.zip_a.parent),
            "--repo",
            str(self.assignment),
        )
        self.assertEqual(code, release.EXIT_REFUSED)
        self.assertEqual(printed, "")
        self.assertIn("exists already", errors)
        self.assertEqual(self.zip_a.read_bytes(), before)

    def test_usage_errors_write_nothing(self) -> None:
        cases = (
            ("First_last_a3.zip", self.commit, None),
            ("first_last.zip", self.commit, None),
            ("first-last_a3.zip", self.commit, None),
            ("x/first_last_a3.zip", self.commit, None),
            (ZIP_NAME, "HEAD", None),
            (ZIP_NAME, "--output=x", None),
            (ZIP_NAME, self.commit, "abc"),
        )
        for name, commit, video in cases:
            with self.subTest(name=name, commit=commit), temporary() as base:
                out = base / "out"
                arguments = ["build", "--commit", commit, "--name", name, "--out", str(out)]
                if video is not None:
                    arguments += ["--video-sha256", video]
                code, printed, errors = run_main(*arguments, "--repo", str(self.assignment))
                self.assertEqual(code, release.EXIT_USAGE)
                self.assertEqual(printed, "")
                self.assertTrue(errors)
                self.assertFalse(out.exists())
                self.assertNotIn(name, errors)


@unittest.skipIf(GIT is None, "git is not installed")
class CommitOnlyTests(unittest.TestCase):
    """The ZIP holds the commit, never the working tree, and a commit that the build
    cannot export faithfully is refused before anything is written."""

    def test_working_tree_changes_and_untracked_files_are_not_exported(self) -> None:
        with temporary() as base:
            assignment, commit = make_repo(base)
            (assignment / "README.md").write_text("changed, not committed\n", encoding="ascii")
            (assignment / "untracked.txt").write_text("not committed\n", encoding="ascii")
            release.build(assignment, commit, ZIP_NAME, base / "out", None)
            with zipfile.ZipFile(base / "out" / ZIP_NAME) as archive:
                self.assertEqual(archive.read("README.md"), b"# Synthetic fixture\n")
                self.assertNotIn("untracked.txt", archive.namelist())

    def assert_refused(self, assignment: Path, commit: str, base: Path, words: str) -> None:
        out = base / "out"
        arguments = ["--commit", commit, "--name", ZIP_NAME, "--out", str(out)]
        code, printed, errors = run_main("build", *arguments, "--repo", str(assignment))
        self.assertEqual(code, release.EXIT_REFUSED, errors)
        self.assertEqual(printed, "")
        self.assertIn(words, errors)
        self.assertFalse((out / ZIP_NAME).exists())
        self.assertEqual(list(out.glob("*")) if out.exists() else [], [])

    def test_a_missing_record_refuses_the_build(self) -> None:
        for record in (release.FREEZE_RECORD, release.SKILL_RECORD, release.WINDOW_END_RECORD):
            with self.subTest(record=record), temporary() as base:
                assignment, commit = make_repo(base, omit=(record,))
                self.assert_refused(assignment, commit, base, record)

    def test_a_record_without_a_field_refuses_the_build(self) -> None:
        with temporary() as base:
            files = base_files()
            files[release.WINDOW_END_RECORD] = json.dumps({"window": {"start_utc": START}})
            assignment, commit = make_repo(base, files)
            self.assert_refused(assignment, commit, base, "window.end_utc is missing")

    def test_a_missing_lockfile_refuses_the_build(self) -> None:
        with temporary() as base:
            assignment, commit = make_repo(base, omit=("uv.lock",))
            self.assert_refused(assignment, commit, base, "uv.lock is missing")

    def test_a_changing_export_attribute_refuses_the_build(self) -> None:
        with temporary() as base:
            files = base_files()
            files[".gitattributes"] = "stamp.txt export-subst\n"
            files["stamp.txt"] = "$Format:%H$\n"
            assignment, commit = make_repo(base, files)
            self.assert_refused(assignment, commit, base, "differ from the committed blob")

    @unittest.skipIf(os.name == "nt", "symbolic links need privileges on Windows")
    def test_a_symbolic_link_refuses_the_build(self) -> None:
        with temporary() as base:
            repo = base / "repo"
            (repo / "assignment3").mkdir(parents=True)
            os.symlink("README.md", repo / "assignment3" / "link.md")
            assignment, commit = make_repo(base)
            self.assert_refused(assignment, commit, base, "is not a regular file")

    def test_a_manifest_already_in_the_commit_refuses_the_build(self) -> None:
        with temporary() as base:
            files = base_files()
            files[release.MANIFEST] = "{}\n"
            assignment, commit = make_repo(base, files)
            self.assert_refused(assignment, commit, base, "already holds")


@unittest.skipIf(GIT is None, "git is not installed")
class VerifyTests(unittest.TestCase):
    """``verify`` passes a clean release and reports each kind of problem, values masked."""

    base: Path
    assignment: Path
    commit: str
    clean: Path

    @classmethod
    def setUpClass(cls) -> None:
        holder = tempfile.TemporaryDirectory(prefix="a3-release-test-")
        cls.addClassCleanup(holder.cleanup)
        cls.base = Path(holder.name)
        cls.assignment, cls.commit = make_repo(cls.base)
        cls.clean = cls.base / "clean" / ZIP_NAME
        release.build(cls.assignment, cls.commit, ZIP_NAME, cls.clean.parent, None)

    def variant(self, label: str, changes: Mapping[str, bytes | None]) -> Path:
        target = self.base / label / ZIP_NAME
        target.parent.mkdir(parents=True, exist_ok=True)
        rewrite_zip(self.clean, target, changes)
        return target

    def rules(self, report: Mapping[str, Any]) -> list[tuple[str, str]]:
        return sorted((item["rule"], item["path"]) for item in report["findings"])

    def test_a_clean_release_passes(self) -> None:
        report = release.verify(self.clean, None)
        self.assertTrue(report["passed"], report["findings"])
        self.assertEqual(report["findings"], [])
        self.assertEqual(report["allowed"], [])
        self.assertEqual(
            report["root_files"],
            {"README.md": True, "PROCESS_LOG.md": False, release.MANIFEST: True},
        )
        self.assertEqual(report["manifest"]["files_listed"], len(base_files()))
        self.assertEqual(report["manifest"]["files_matched"], len(base_files()))
        self.assertEqual(report["manifest"]["commit"], self.commit)
        self.assertEqual(report["files_scanned"], len(base_files()) + 1)
        self.assertEqual(
            report["gitleaks"], {"ran": False, "reason": "gitleaks is not on the path"}
        )
        digest = hashlib.sha256(self.clean.read_bytes()).hexdigest()
        self.assertEqual(report["zip_sha256"], digest)
        for word in NAME_WORDS:
            self.assertNotIn(word, json.dumps(report))

    def test_a_process_log_at_the_root_is_reported(self) -> None:
        variant = self.variant("process-log", {"PROCESS_LOG.md": b"# Process Log\n"})
        report = release.verify(variant, None)
        self.assertTrue(report["root_files"]["PROCESS_LOG.md"])

    def test_a_mail_address_outside_the_reserved_domains_fails(self) -> None:
        with temporary() as base:
            files = base_files()
            files["notes/contact.md"] += "Or write to " + OUTSIDE_ADDRESS + " instead.\n"
            assignment, commit = make_repo(base, files)
            release.build(assignment, commit, ZIP_NAME, base / "out", None)
            code, printed, _ = run_main("verify", "--zip", str(base / "out" / ZIP_NAME))
        self.assertEqual(code, release.EXIT_FAILED)
        report = json.loads(printed)
        self.assertFalse(report["passed"])
        expected = release.finding(
            release.RULE_ADDRESS, "notes/contact.md", 2, release.mask(OUTSIDE_ADDRESS)
        )
        self.assertIn(expected, report["findings"])
        self.assertNotIn(OUTSIDE_ADDRESS, printed)
        self.assertNotIn("zqmailhost", printed)
        for word in NAME_WORDS:
            self.assertNotIn(word, printed)

    def test_a_reserved_domain_address_is_no_finding(self) -> None:
        found, allowed = release.scan_text("notes/a.md", "Mail " + RESERVED_ADDRESS + " now")
        self.assertEqual((found, allowed), ([], []))
        for domain in ("example.com", "sub.example.net", "box.test", "x.invalid", "host.tld"):
            with self.subTest(domain=domain):
                self.assertEqual(release.scan_text("a.md", "a" + AT + domain), ([], []))

    def test_a_cloud_run_host_fails_unless_it_is_the_listed_synthetic_value(self) -> None:
        host = "svc-demo-abc.us-west2." + CLOUD_RUN
        found, allowed = release.scan_text("README.md", "open https://" + host + "/health")
        self.assertEqual([item["rule"] for item in found], [release.RULE_CLOUD_RUN])
        self.assertEqual(allowed, [])
        self.assertNotIn(host, json.dumps(found))
        listed = "tests/test_m9_window_script.py"
        synthetic = "a3-demo-xyz.us-west2." + CLOUD_RUN
        found, allowed = release.scan_text(listed, f'"{synthetic}", "{CLOUD_RUN}", "{host}"')
        self.assertEqual(len(allowed), 1)
        self.assertEqual([item["value"] for item in found], [release.mask(host)])
        # A method name that starts with the domain's letters is no host.
        self.assertEqual(release.scan_text("a.py", "words." + CLOUD_RUN + "end(1)"), ([], []))
        # The bare domain name in prose or in a pattern list is no host.
        self.assertEqual(release.scan_text("a.py", f'refuse "{CLOUD_RUN}" addresses'), ([], []))

    def test_credential_shapes_and_private_key_headers_fail(self) -> None:
        token = "tv" + "ly-" + "A1b2C3d4" * 3
        header = "-----BEGIN " + "RSA PRIVATE" + " KEY-----"
        variant = self.variant(
            "secrets",
            {
                "src/config.py": ("TOKEN = '" + token + "'\n").encode(),
                "deploy/id.txt": (header + "\n").encode(),
            },
        )
        report = release.verify(variant, None)
        self.assertFalse(report["passed"])
        rules = self.rules(report)
        self.assertIn((release.RULE_CREDENTIAL, "src/config.py"), rules)
        self.assertIn((release.RULE_PRIVATE_KEY, "deploy/id.txt"), rules)
        # One finding per span: the header is not reported again as a credential shape.
        self.assertNotIn((release.RULE_CREDENTIAL, "deploy/id.txt"), rules)
        printed = json.dumps(report)
        self.assertNotIn(token, printed)
        self.assertNotIn("RSA PRIVATE", printed)

    def test_files_that_disagree_with_the_manifest_fail(self) -> None:
        variant = self.variant(
            "manifest",
            {
                "README.md": b"# Changed after the build\n",
                "src/app.py": None,
                "extra.md": b"added after the build\n",
            },
        )
        report = release.verify(variant, None)
        problems = {
            (item["path"], item["value"])
            for item in report["findings"]
            if item["rule"] == release.RULE_MANIFEST
        }
        self.assertEqual(
            problems,
            {
                ("README.md", "SHA-256 differs from the manifest"),
                ("src/app.py", "listed but absent"),
                ("extra.md", "present but not listed"),
            },
        )

    def test_the_readme_and_the_manifest_are_required_at_the_root(self) -> None:
        for name in ("README.md", release.MANIFEST):
            with self.subTest(name=name):
                report = release.verify(self.variant(f"no-{name}", {name: None}), None)
                self.assertFalse(report["passed"])
                self.assertIn((release.RULE_ROOT, name), self.rules(report))
                self.assertFalse(report["root_files"][name])
        # The manifest's absence is reported once, by the root rule.
        report = release.verify(self.variant("no-manifest-once", {release.MANIFEST: None}), None)
        self.assertNotIn(release.RULE_MANIFEST, {item["rule"] for item in report["findings"]})

    def test_a_release_under_one_top_level_folder_fails(self) -> None:
        nested = self.base / "nested" / ZIP_NAME
        nested.parent.mkdir(parents=True, exist_ok=True)
        nest_zip(self.clean, nested, "release")
        report = release.verify(nested, None)
        self.assertFalse(report["passed"])
        rules = self.rules(report)
        self.assertIn((release.RULE_ROOT, "README.md"), rules)
        self.assertIn((release.RULE_ROOT, release.MANIFEST), rules)

    def test_entry_names_that_leave_the_root_or_break_the_rules_fail(self) -> None:
        cases: tuple[tuple[str, str], ...] = (
            ("absolute", "/abs.md"),
            ("parent", "../escape.md"),
            ("dot-dot-start", "..hidden.md"),
            ("inner-parent", "notes/../../escape.md"),
            ("not-ascii", "caf" + chr(0xE9) + ".md"),
            ("backslash", "notes\\win.md"),
            ("drive", "C:/win.md"),
        )
        for label, name in cases:
            with self.subTest(case=label):
                report = release.verify(self.variant(label, {name: b"x\n"}), None)
                self.assertFalse(report["passed"])
                self.assertIn(
                    release.RULE_ENTRY_NAME, {item["rule"] for item in report["findings"]}
                )
                self.assertNotIn(name, [item["path"] for item in report["findings"]])

    def test_a_bad_zip_name_fails(self) -> None:
        badly_named = self.base / "badly" / "Release.zip"
        badly_named.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(self.clean, badly_named)
        report = release.verify(badly_named, None)
        self.assertEqual([item["rule"] for item in report["findings"]], [release.RULE_ZIP_NAME])

    def test_symbolic_link_and_binary_entries_fail(self) -> None:
        target = self.base / "link" / ZIP_NAME
        target.parent.mkdir(parents=True, exist_ok=True)
        rewrite_zip(self.clean, target, {"blob.bin": b"\xff\xfe\x00binary"})
        with zipfile.ZipFile(target, "a") as archive:
            link = release.zip_info("link.md", 0o777)
            link.external_attr = (0o120777) << 16
            archive.writestr(link, b"README.md")
        rules = self.rules(release.verify(target, None))
        self.assertIn((release.RULE_LINK, "link.md"), rules)
        self.assertIn((release.RULE_NOT_TEXT, "blob.bin"), rules)

    def test_a_file_that_is_not_a_zip_fails(self) -> None:
        with temporary() as base:
            fake = base / ZIP_NAME
            fake.write_bytes(b"not a zip\n")
            code, printed, _ = run_main("verify", "--zip", str(fake))
        self.assertEqual(code, release.EXIT_FAILED)
        self.assertEqual(
            [item["rule"] for item in json.loads(printed)["findings"]], [release.RULE_ZIP]
        )

    def test_the_gitleaks_command_has_the_required_options(self) -> None:
        command = release.gitleaks_command("gitleaks", "assignment3", "c.toml", "r.json")
        self.assertEqual(command[:3], ["gitleaks", "dir", "assignment3"])
        self.assertEqual(command[command.index("--config") + 1], "c.toml")
        self.assertIn("--redact=100", command)
        self.assertIn("--no-banner", command)

    def test_a_release_without_the_gitleaks_configuration_fails_when_gitleaks_runs(self) -> None:
        variant = self.variant("no-config", {".gitleaks.toml": None})
        # The configuration is checked first, so this path is never started.
        report = release.verify(variant, str(self.base / "no-such-gitleaks"))
        self.assertFalse(report["gitleaks"]["ran"])
        self.assertIn((release.RULE_GITLEAKS, ".gitleaks.toml"), self.rules(report))

    @unittest.skipIf(GITLEAKS is None, "gitleaks is not installed")
    def test_gitleaks_runs_over_the_extracted_files_when_installed(self) -> None:
        report = release.verify(self.clean, GITLEAKS)
        self.assertTrue(report["gitleaks"]["ran"])
        self.assertEqual(report["gitleaks"]["exit_status"], 0)
        self.assertEqual(report["gitleaks"]["leaks"], 0)
        self.assertTrue(report["passed"], report["findings"])


if __name__ == "__main__":
    unittest.main()
