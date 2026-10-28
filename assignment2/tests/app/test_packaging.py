"""T-PKG-01, T-PKG-02, T-PKG-05, and the offline part of T-PKG-04 for the source ZIP
tool, `scripts/package_source.py` (SUB-02, SUB-03, SUB-12, SUB-14). The clean reproduction,
T-PKG-03, installs packages and runs the whole suite, so it runs as
`package_source.py reproduce` with a recorded report, not here.

Fixture trees and Git repositories are built in temporary directories; the values that
look like secrets are synthetic path probes, never real credentials.
"""

from __future__ import annotations

import ast
import hashlib
import io
import json
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from scripts.package_source import (
    ASSIGNMENT_ROOT,
    MANIFEST_NAME,
    PROCESS_LOG_SECTIONS,
    REQUIRED_FILES,
    PackagingError,
    SourceFile,
    _clean_env,
    _interpreter,
    _step,
    build_package,
    classify,
    compare_sources,
    final_document_problems,
    gitleaks_scan,
    is_application,
    is_production,
    key_content,
    main,
    readme_scan_problems,
    release_manifest,
    scan_check,
    served_image_link,
    verify_package,
)

GIT = shutil.which("git")
needs_git = pytest.mark.skipif(GIT is None, reason="git is not installed")
needs_gitleaks = pytest.mark.skipif(shutil.which("gitleaks") is None, reason="no gitleaks")
# One of the 46 reviewed pre-ADR-0037 events: five public test-file digests that the
# default generic-api-key rule reports and the shipped allowlist exempts (ADR 0037).
REVIEWED_EVENT = "planning/events/01793097572562985000-3e0283f47946.json"
REVIEWED_EVENT_FINDINGS = 5
FAKE_HASH = "0" * 64
PINNED = f"fastapi==0.162.0 \\\n    --hash=sha256:{FAKE_HASH}\n    # via test\nuvicorn==0.54.0\n"


@pytest.mark.parametrize(
    "path",
    [
        ".env",
        ".env.local",
        ".envrc",
        "secrets/token.txt",
        "src/.ssh/id_ed25519",
        "identity.pem",
        "deploy/identity.key",
        "project-service-account-prod.json",
        "credentials-prod.json",
        "client_secret_1.json",
        "application_default_credentials.json",
        ".config/gcloud/config.json",
        ".claude/settings.local.json",
        ".codex/sessions/s.jsonl",
        ".netrc",
    ],
)
def test_secret_and_private_paths_are_forbidden(path: str) -> None:
    assert classify(path)[0] == "forbidden", path


@pytest.mark.parametrize(
    "path",
    [
        "chroma_index/chroma.sqlite3",
        "data/generated/peps.sqlite",
        "data/generated/cache/peps.tar.gz",
        ".venv/pyvenv.cfg",
        "src/__pycache__/a.cpython-313.pyc",
        ".pytest_cache/v/state",
        ".ruff_cache/x",
        ".mypy_cache/x",
        "node_modules/a/index.js",
        ".artifacts/release/old.zip",
        ".DS_Store",
        "server.log",
        "data/x.sqlite-wal",
    ],
)
def test_generated_and_local_paths_are_excluded(path: str) -> None:
    assert classify(path)[0] == "excluded", path


@pytest.mark.parametrize(
    "path",
    [
        ".env.example",
        "README.md",
        "src/rag/chunking.py",
        "data/corpus/manifest-v2.json",
        "planning/events/01793146470838485000-9ad8c56ba4b7.json",
        "tests/app/test_api_app.py",
        "static/index.html",
    ],
)
def test_source_paths_are_included(path: str) -> None:
    assert classify(path) == ("included", ""), path


def make_tree(root: Path, *, complete: bool = False) -> None:
    files = {
        "README.md": "# fixture\n",
        "requirements.txt": PINNED,
        ".env.example": "OPENAI_API_KEY=\n",
        "main.py": "app = None\n",
        "src/a.py": "VALUE = 1\n",
        "tests/app/test_api_example.py": "def test_x() -> None:\n    pass\n",
        "data/corpus/manifest-v2.json": "{}\n",
    }
    if complete:
        files.update({name: "x\n" for name in REQUIRED_FILES if name not in files})
        files["PROCESS_LOG.md"] = process_log(64)
    for name, body in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")


def process_log(words_per_section: int, extra: str = "") -> str:
    """A synthetic, labeled process-log fixture with four sections (not the owner's text)."""
    body = " ".join(["fixture"] * words_per_section)
    sections = [f"{heading}\n\n{body}\n" for heading in PROCESS_LOG_SECTIONS]
    return "# Process Log\n\n" + "\n".join(sections) + extra


def scan_readme(count: int, *, names: bool = True) -> str:
    named = (
        "Run `gitleaks dir . --config .gitleaks.toml`. The findings are reviewed in "
        "`planning/evidence/m5-scanner-review-20261027.json` (ADR 0037, ADR 0038)."
        if names
        else "Reviewed elsewhere."
    )
    stated = f"Default rules: it reports {count} `generic-api-key` findings in 46 files."
    return f"# fixture\n\n## Secret scanning\n\n{named}\n{stated}\n"


def add_scan_fixture(root: Path, readme_count: int = REVIEWED_EVENT_FINDINGS) -> None:
    """The shipped config, one reviewed event, and a README section stating the count."""
    for name in (".gitleaks.toml", REVIEWED_EVENT):
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ASSIGNMENT_ROOT / name, target)
    (root / "README.md").write_text(scan_readme(readme_count), encoding="utf-8")


def add_local_only_files(root: Path) -> None:
    for name in (
        ".env",
        ".env.local",
        "identity.pem",
        ".venv/pyvenv.cfg",
        "src/__pycache__/a.cpython-313.pyc",
        "chroma_index/chroma.sqlite3",
        "data/generated/peps.sqlite",
        ".artifacts/release/old.zip",
    ):
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("synthetic local-only probe\n", encoding="utf-8")


def zip_names(zip_path: Path) -> set[str]:
    with zipfile.ZipFile(zip_path) as zf:
        return {name.split("/", 1)[1] for name in zf.namelist()}


def built_zip(manifest: dict[str, object], out: Path) -> Path:
    zip_info = manifest["zip"]
    assert isinstance(zip_info, dict)
    return out / str(zip_info["name"])


def test_directory_build_leaves_out_secrets_generated_data_and_caches(tmp_path: Path) -> None:
    source = tmp_path / "assignment2"
    make_tree(source)
    add_local_only_files(source)
    out = tmp_path / "out"
    manifest = build_package(out, source_dir=source)
    names = zip_names(built_zip(manifest, out))
    assert ".env.example" in names and "src/a.py" in names and MANIFEST_NAME in names
    for left_out in (".env", ".env.local", "identity.pem", ".venv/pyvenv.cfg"):
        assert left_out not in names
    assert not any(n.startswith(("chroma_index/", "data/generated/", ".artifacts/")) for n in names)
    assert not any("__pycache__" in n for n in names)
    assert manifest["forbidden_left_out"] == [".env", ".env.local", "identity.pem"]
    assert manifest["generated_index_included"] is False
    zip_path = built_zip(manifest, out)
    assert verify_package(zip_path, zip_path.with_name(zip_path.stem + ".manifest.json"))["passed"]


def git(repo: Path, *args: str) -> str:
    assert GIT is not None
    base = [GIT, "-c", "user.name=fixture", "-c", "user.email=fixture@example.invalid"]
    base += ["-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null"]
    result = subprocess.run([*base, *args], cwd=repo, capture_output=True, text=True, check=True)
    return result.stdout.strip()


def make_repo(tmp_path: Path) -> tuple[Path, Path]:
    repo = tmp_path / "repo"
    assignment = repo / "assignment2"
    assignment.mkdir(parents=True)
    git(repo, "init", "-q")
    make_tree(assignment)
    (repo / "outside.txt").write_text("not part of the assignment\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "fixture")
    return repo, assignment


@needs_git
def test_git_build_packages_the_commit_not_the_working_tree(tmp_path: Path) -> None:
    repo, assignment = make_repo(tmp_path)
    commit = git(repo, "rev-parse", "HEAD")
    add_local_only_files(assignment)
    (assignment / "src/a.py").write_text("VALUE = 2  # uncommitted\n", encoding="utf-8")
    (assignment / "src/new.py").write_text("UNTRACKED = True\n", encoding="utf-8")
    out = tmp_path / "out"
    manifest = build_package(out, root=assignment, commit="HEAD")
    source = manifest["source"]
    assert isinstance(source, dict)
    assert source["commit"] == commit and source["path_in_repository"] == "assignment2"
    zip_path = built_zip(manifest, out)
    names = zip_names(zip_path)
    assert "src/new.py" not in names and "outside.txt" not in names and ".env" not in names
    with zipfile.ZipFile(zip_path) as zf:
        assert zf.read("assignment2/src/a.py") == b"VALUE = 1\n"
        internal = json.loads(zf.read(f"assignment2/{MANIFEST_NAME}"))
    assert internal["source"]["commit"] == commit
    again = build_package(tmp_path / "again", root=assignment, commit=commit)
    assert again["zip"] == manifest["zip"], "the same commit must give the same ZIP"


@needs_git
def test_a_committed_secret_stops_the_build(tmp_path: Path) -> None:
    repo, assignment = make_repo(tmp_path)
    (assignment / ".env").write_text("OPENAI_API_KEY=synthetic\n", encoding="utf-8")
    git(repo, "add", "-f", "assignment2/.env")
    git(repo, "commit", "-q", "-m", "mistake")
    with pytest.raises(PackagingError, match=r"forbidden paths.*\.env"):
        build_package(tmp_path / "out", root=assignment, commit="HEAD")
    assert not (tmp_path / "out").exists()


def test_unpinned_requirements_stop_the_build(tmp_path: Path) -> None:
    source = tmp_path / "assignment2"
    make_tree(source)
    (source / "requirements.txt").write_text(PINNED + "httpx>=0.28\n", encoding="utf-8")
    with pytest.raises(PackagingError, match="unpinned lines: httpx>=0.28"):
        build_package(tmp_path / "out", source_dir=source)


def test_final_mode_requires_every_handout_file(tmp_path: Path) -> None:
    source = tmp_path / "assignment2"
    make_tree(source)
    with pytest.raises(PackagingError, match="Required files are missing: PROCESS_LOG.md"):
        build_package(tmp_path / "out", source_dir=source, final=True)
    make_tree(source, complete=True)
    add_scan_fixture(source)
    if shutil.which("gitleaks") is None:
        with pytest.raises(PackagingError, match="needs Gitleaks"):
            build_package(tmp_path / "out", source_dir=source, final=True)
        return
    manifest = build_package(tmp_path / "out", source_dir=source, final=True)
    assert manifest["required_files"] == {
        "present": list(REQUIRED_FILES),
        "missing": [],
        "complete": True,
    }


def test_omitted_prefixes_are_left_out_and_recorded(tmp_path: Path) -> None:
    source = tmp_path / "assignment2"
    make_tree(source)
    (source / "planning/events").mkdir(parents=True)
    (source / "planning/events/1.json").write_text("{}\n", encoding="utf-8")
    out = tmp_path / "out"
    manifest = build_package(out, source_dir=source, omit=["planning/events"])
    assert "planning/events/1.json" not in zip_names(built_zip(manifest, out))
    assert manifest["omitted_prefixes"] == ["planning/events/1.json"]


def rewrite(zip_path: Path, target: Path, change: dict[str, bytes | None]) -> None:
    """Copy a ZIP, replacing (bytes) or removing (None) entries, and adding new ones."""
    with zipfile.ZipFile(zip_path) as src, zipfile.ZipFile(target, "w") as dst:
        for info in src.infolist():
            if info.filename in change:
                continue
            dst.writestr(info, src.read(info.filename))
        for name, body in change.items():
            if body is not None:
                dst.writestr(name, body)


def test_verify_reports_tampered_missing_extra_and_forbidden_entries(tmp_path: Path) -> None:
    source = tmp_path / "assignment2"
    make_tree(source)
    out = tmp_path / "out"
    manifest = build_package(out, source_dir=source)
    zip_path = built_zip(manifest, out)
    assert verify_package(zip_path)["passed"]
    cases = {
        "digest differs: src/a.py": {"assignment2/src/a.py": b"VALUE = 3\n"},
        "missing from the ZIP: main.py": {"assignment2/main.py": None},
        "not in the manifest: extra.py": {"assignment2/extra.py": b"X = 1\n"},
        "forbidden path in the ZIP": {"assignment2/.env": b"synthetic\n"},
        "excluded path in the ZIP": {"assignment2/chroma_index/chroma.sqlite3": b"x"},
    }
    for index, (expected, change) in enumerate(cases.items()):
        target = tmp_path / f"case{index}.zip"
        rewrite(zip_path, target, change)
        report = verify_package(target)
        assert not report["passed"]
        assert any(expected in problem for problem in report["problems"]), (expected, report)


def test_verify_checks_the_release_manifest(tmp_path: Path) -> None:
    source = tmp_path / "assignment2"
    make_tree(source)
    out = tmp_path / "out"
    manifest = build_package(out, source_dir=source)
    zip_path = built_zip(manifest, out)
    release = zip_path.with_name(zip_path.stem + ".manifest.json")
    assert verify_package(zip_path, release)["passed"]
    data = json.loads(release.read_text(encoding="utf-8"))
    data["zip"]["sha256"] = "0" * 64
    release.write_text(json.dumps(data), encoding="utf-8")
    problems = verify_package(zip_path, release)["problems"]
    assert "the ZIP digest differs from the release manifest" in problems


def test_the_zip_is_deterministic_and_has_one_root(tmp_path: Path) -> None:
    source = tmp_path / "assignment2"
    make_tree(source)
    first = build_package(tmp_path / "a", source_dir=source)
    second = build_package(tmp_path / "b", source_dir=source)
    assert first["zip"] == second["zip"]
    with zipfile.ZipFile(built_zip(first, tmp_path / "a")) as zf:
        assert {i.date_time for i in zf.infolist()} == {(1980, 1, 1, 0, 0, 0)}
        assert {n.split("/", 1)[0] for n in zf.namelist()} == {"assignment2"}


def test_reproduction_environment_has_no_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GOOGLE_API_KEY", "TAVILY_API_KEY"):
        monkeypatch.setenv(name, "synthetic-sentinel")
    monkeypatch.setenv("VIRTUAL_ENV", "/elsewhere")
    env = _clean_env()
    assert "synthetic-sentinel" not in env.values() and "VIRTUAL_ENV" not in env


def test_step_records_counts_not_output(tmp_path: Path) -> None:
    script = "print('secret-looking output'); print('==== 3 passed, 1 skipped in 0.1s ====')"
    step = _step("fixture", [sys.executable, "-c", script], tmp_path)
    assert step["passed"] and step["pytest_summary"] == "3 passed, 1 skipped in 0.1s"
    step.pop("_output")
    assert "secret-looking" not in json.dumps(step)


@pytest.mark.skipif(shutil.which("gitleaks") is None, reason="gitleaks is not installed")
def test_the_source_manifest_adds_no_default_rule_finding(tmp_path: Path) -> None:
    """The manifest lists a path and a digest on separate lines (ADR 0037)."""
    source = tmp_path / "assignment2"
    make_tree(source)
    out = tmp_path / "out"
    manifest = build_package(out, source_dir=source)
    extracted = tmp_path / "extracted"
    with zipfile.ZipFile(built_zip(manifest, out)) as zf:
        zf.extractall(extracted)
    scan = gitleaks_scan(extracted / "assignment2", None)
    assert scan["ran"] and scan["findings"] == 0, scan


def repository_head() -> bool:
    if GIT is None:
        return False
    probe = subprocess.run(
        [GIT, "rev-parse", "--verify", "HEAD"], cwd=ASSIGNMENT_ROOT, capture_output=True
    )
    return probe.returncode == 0


@pytest.mark.skipif(not repository_head(), reason="not inside a Git checkout with a HEAD")
def test_the_head_commit_packages_cleanly(tmp_path: Path) -> None:
    """T-PKG-02 on this repository's HEAD: no secret, no generated index, pins intact."""
    out = tmp_path / "out"
    manifest = build_package(out, commit="HEAD")
    zip_path = built_zip(manifest, out)
    report = verify_package(zip_path, zip_path.with_name(zip_path.stem + ".manifest.json"))
    assert report["passed"], report["problems"]
    assert manifest["forbidden_left_out"] == [] and manifest["generated_index_included"] is False
    present = manifest["required_files"]
    assert isinstance(present, dict)
    for name in ("README.md", "requirements.txt", ".env.example", "main.py", "uv.lock"):
        assert name in present["present"], name
    assert "docs/architecture.md" in present["present"]
    if shutil.which("gitleaks"):
        extracted = tmp_path / "extracted"
        with zipfile.ZipFile(io.BytesIO(zip_path.read_bytes())) as zf:
            zf.extractall(extracted)
        tree = extracted / "assignment2"
        scan = gitleaks_scan(tree, tree / ".gitleaks.toml")
        assert scan["ran"] and scan["findings"] == 0, scan
        # T-PKG-05 on HEAD: the README's count equals a fresh default-rule scan.
        recorded = manifest["secret_scan"]
        assert isinstance(recorded, dict)
        check = scan_check(zip_path, recorded)
        assert check["passed"], check["problems"]


@pytest.mark.parametrize(
    ("path", "production"),
    [
        ("src/graph/supervisor.py", True),
        ("static/app.js", True),
        ("data/corpus/manifest-v2.json", True),
        ("main.py", True),
        ("requirements.txt", True),
        ("uv.lock", True),
        ("Dockerfile", True),
        (".gcloudignore", True),
        ("deploy.sh", True),
        (".env.example", True),
        ("deploy/service.env", False),
        ("deploy/cloudbuild.yaml", False),
        ("src/eval/ragas_eval.py", False),
        ("docs/architecture.md", False),
        ("README.md", False),
        ("PROCESS_LOG.md", False),
        ("planning/STATUS.md", False),
        ("tests/app/test_packaging.py", False),
        ("scripts/package_source.py", False),
    ],
)
def test_the_production_file_set(path: str, production: bool) -> None:
    """ADR 0071: what the service runs or is built from, without the evaluation runner."""
    assert is_production(path) is production


def manifest_of(tmp_path: Path, name: str, source: Path) -> str:
    manifest = build_package(tmp_path / name, source_dir=source)
    zip_path = built_zip(manifest, tmp_path / name)
    return str(zip_path.with_name(zip_path.stem + ".manifest.json"))


def test_compare_passes_when_only_documents_and_evaluation_code_change(tmp_path: Path) -> None:
    source = tmp_path / "assignment2"
    make_tree(source)
    accepted = manifest_of(tmp_path, "accepted", source)
    (source / "README.md").write_text("# finished documentation\n", encoding="utf-8")
    (source / "src/eval").mkdir()
    (source / "src/eval/ragas_eval.py").write_text("RUNS = 1\n", encoding="utf-8")
    report = compare_sources(accepted, manifest_of(tmp_path, "release", source))
    assert report["passed"] and report["other_files_differing"] == 2
    # requirements.txt, .env.example, main.py, src/a.py, data/corpus/manifest-v2.json
    assert report["production_files"] == {"accepted": 5, "release": 5}


@pytest.mark.parametrize(
    ("change", "field", "path"),
    [
        ({"src/a.py": "VALUE = 2\n"}, "changed", "src/a.py"),
        ({"src/b.py": "NEW = 1\n"}, "added", "src/b.py"),
        ({"main.py": None}, "removed", "main.py"),
        ({"requirements.txt": PINNED + "httpx==0.28.1\n"}, "changed", "requirements.txt"),
    ],
)
def test_compare_fails_on_any_production_change(
    tmp_path: Path, change: dict[str, str | None], field: str, path: str
) -> None:
    source = tmp_path / "assignment2"
    make_tree(source)
    accepted = manifest_of(tmp_path, "accepted", source)
    for name, body in change.items():
        if body is None:
            (source / name).unlink()
        else:
            (source / name).write_text(body, encoding="utf-8")
    report = compare_sources(accepted, manifest_of(tmp_path, "release", source))
    assert not report["passed"] and report[field] == [path], report


def test_compare_reads_a_zip_and_rejects_a_tampered_one(tmp_path: Path) -> None:
    source = tmp_path / "assignment2"
    make_tree(source)
    out = tmp_path / "out"
    zip_path = built_zip(build_package(out, source_dir=source), out)
    release = str(zip_path.with_name(zip_path.stem + ".manifest.json"))
    assert compare_sources(str(zip_path), release)["passed"]
    tampered = tmp_path / "tampered.zip"
    rewrite(zip_path, tampered, {"assignment2/src/a.py": b"VALUE = 9\n"})
    with pytest.raises(PackagingError, match="fails verification"):
        compare_sources(str(tampered), release)


def test_an_empty_production_set_never_passes(tmp_path: Path) -> None:
    manifest = tmp_path / "docs-only.manifest.json"
    files = [{"path": "README.md", "sha256": FAKE_HASH, "bytes": 1}]
    manifest.write_text(json.dumps({"source": {"mode": "directory"}, "files": files}))
    report = compare_sources(str(manifest), str(manifest))
    assert report["production_files"] == {"accepted": 0, "release": 0}
    assert not report["passed"]


@needs_git
def test_compare_between_commits(tmp_path: Path) -> None:
    repo, assignment = make_repo(tmp_path)
    accepted = git(repo, "rev-parse", "HEAD")
    (assignment / "README.md").write_text("# docs after deployment\n", encoding="utf-8")
    git(repo, "commit", "-qam", "docs")
    docs = compare_sources(f"git:{accepted}", "git:HEAD", root=assignment)
    assert docs["passed"] and docs["accepted"]["commit"] == accepted
    (assignment / "src/a.py").write_text("VALUE = 5\n", encoding="utf-8")
    git(repo, "commit", "-qam", "late fix")
    late = compare_sources(f"git:{accepted}", "git:HEAD", root=assignment)
    assert not late["passed"] and late["changed"] == ["src/a.py"]


def imported_modules(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
            names.update(f"{node.module}.{alias.name}" for alias in node.names)
    return names


def test_no_production_module_imports_the_evaluation_runner() -> None:
    """ADR 0071 leaves src/eval/ out of the production set only while this holds."""
    sources = [ASSIGNMENT_ROOT / "main.py", *(ASSIGNMENT_ROOT / "src").rglob("*.py")]
    for path in sources:
        relative = path.relative_to(ASSIGNMENT_ROOT).as_posix()
        if not is_production(relative):
            continue
        bad = {n for n in imported_modules(path) if n == "src.eval" or n.startswith("src.eval.")}
        assert not bad, (relative, bad)


def test_the_readme_section_check() -> None:
    """T-PKG-05 without Gitleaks: heading, named records and command, and the count."""
    assert readme_scan_problems(scan_readme(246), 246) == []
    assert readme_scan_problems("# no section\n", 246) == [
        "README.md has no '## Secret scanning' section"
    ]
    problems = readme_scan_problems(scan_readme(246, names=False), 246)
    assert len(problems) == 4 and all(p.startswith("the section does not name") for p in problems)
    assert readme_scan_problems(scan_readme(245), 246) == [
        "the section does not state the default-rule count 246"
        " as 'reports <count> `generic-api-key` findings'"
    ]
    assert readme_scan_problems(None, 0) == ["README.md is missing"]


@needs_gitleaks
def test_build_records_both_scans_and_a_fresh_scan_matches(tmp_path: Path) -> None:
    source = tmp_path / "assignment2"
    make_tree(source)
    add_scan_fixture(source)
    out = tmp_path / "out"
    manifest = build_package(out, source_dir=source)
    recorded = manifest["secret_scan"]
    assert isinstance(recorded, dict) and recorded["ran"]
    assert recorded["assignment"]["findings"] == 0
    assert recorded["default"] == {
        "ran": True,
        "config": "default rules only",
        "findings": REVIEWED_EVENT_FINDINGS,
        "rules": {"generic-api-key": REVIEWED_EVENT_FINDINGS},
        "folders": {"planning/events": REVIEWED_EVENT_FINDINGS},
    }
    check = scan_check(built_zip(manifest, out), recorded)
    assert check["passed"], check["problems"]


@needs_gitleaks
def test_scan_check_fails_on_a_wrong_readme_count_or_a_changed_record(tmp_path: Path) -> None:
    source = tmp_path / "assignment2"
    make_tree(source)
    add_scan_fixture(source, readme_count=7)
    out = tmp_path / "out"
    manifest = build_package(out, source_dir=source)
    recorded = manifest["secret_scan"]
    assert isinstance(recorded, dict)
    zip_path = built_zip(manifest, out)
    wrong_readme = scan_check(zip_path, recorded)["problems"]
    assert wrong_readme == [
        "the section does not state the default-rule count 5"
        " as 'reports <count> `generic-api-key` findings'"
    ]
    changed = json.loads(json.dumps(recorded))
    changed["default"]["findings"] = 4
    assert (
        "the default scan differs from the release manifest"
        in scan_check(zip_path, changed)["problems"]
    )
    assert "the release manifest records no secret_scan" in scan_check(zip_path, None)["problems"]


@needs_gitleaks
def test_a_final_build_without_the_readme_section_is_refused(tmp_path: Path) -> None:
    source = tmp_path / "assignment2"
    make_tree(source, complete=True)
    add_scan_fixture(source)
    (source / "README.md").write_text("# no section\n", encoding="utf-8")
    out = tmp_path / "out"
    with pytest.raises(PackagingError, match="Secret scanning"):
        build_package(out, source_dir=source, final=True)
    assert not list(out.glob("*.zip")) and not list(out.glob("*.json"))


@needs_gitleaks
def test_verify_cli_runs_the_secret_scan_check(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / "assignment2"
    make_tree(source)
    add_scan_fixture(source)
    out = tmp_path / "out"
    zip_path = built_zip(build_package(out, source_dir=source), out)
    release = zip_path.with_name(zip_path.stem + ".manifest.json")
    report_path = tmp_path / "verify.json"
    args = ["verify", "--zip", str(zip_path), "--manifest", str(release), "--gitleaks", "both"]
    assert main([*args, "--report", str(report_path)]) == 0
    capsys.readouterr()
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["passed"] and report["secret_scan_check"]["passed"]
    data = json.loads(release.read_text(encoding="utf-8"))
    data["secret_scan"]["default"]["findings"] = 6
    release.write_text(json.dumps(data), encoding="utf-8")
    assert main(args) == 1


@pytest.mark.parametrize(
    "path",
    [
        ".ENV",
        ".Env",
        "src/.ENV",
        ".ENV.local",
        ".ENV.EXAMPLE",
        ".ENVRC",
        "ID_RSA",
        "key.PEM",
        "deploy/server.KEY",
        ".NETRC",
        "Credentials.json",
        "Service-Account.json",
        "Secrets/token.txt",
        ".SSH/config",
    ],
)
def test_forbidden_rules_ignore_case(path: str) -> None:
    """E34: a case-sensitive checkout does not ignore `.ENV`; the packager still refuses it."""
    assert classify(path)[0] == "forbidden", path


@pytest.mark.parametrize(
    "path",
    [".VENV/pyvenv.cfg", "CHROMA_INDEX/chroma.sqlite3", "data/GENERATED/peps.sqlite", "src/x.PYC"],
)
def test_exclusion_rules_ignore_case(path: str) -> None:
    assert classify(path)[0] == "excluded", path


def synthetic_keys() -> dict[str, str]:
    """Key-shaped synthetic values, assembled at run time so no source line holds one."""
    tavily = "tv" + "ly-" + "dev-" + "Q7" * 16
    return {
        "tavily env line": f"TAVILY_API_KEY={tavily}\n",
        "tavily json": json.dumps({"tavily_api_key": tavily}),
        "tavily python": f'TAVILY_KEY = "{tavily}"\n',
        "tavily url query": f"URL = 'https://mcp.tavily.com/mcp/?tavilyApiKey={tavily}'\n",
        "openai": "OPENAI_API_KEY=" + "s" + "k-proj-" + "A1" * 12 + "\n",
        "google": "GOOGLE_API_KEY=" + "AI" + "za" + "B2" * 17 + "C" + "\n",
        "private key": "-----BEGIN " + "PRIVATE KEY-----\nMIIB\n",
    }


@pytest.mark.parametrize("label", list(synthetic_keys()))
def test_key_content_is_refused_in_any_file(tmp_path: Path, label: str) -> None:
    """E34: Gitleaks misses some Tavily forms, so the packager checks content itself."""
    body = synthetic_keys()[label]
    source = tmp_path / "assignment2"
    make_tree(source)
    (source / "src/settings_local.py").write_text(body, encoding="utf-8")
    with pytest.raises(PackagingError, match="Key-like content.*src/settings_local.py") as caught:
        build_package(tmp_path / "out", source_dir=source)
    assert body.strip()[-12:] not in str(caught.value), "the message must not echo the value"
    assert key_content([]) == []


@needs_git
def test_a_committed_upper_case_env_with_a_key_stops_the_build(tmp_path: Path) -> None:
    repo, assignment = make_repo(tmp_path)
    (assignment / ".ENV").write_text(synthetic_keys()["tavily env line"], encoding="utf-8")
    git(repo, "add", "-f", "assignment2/.ENV")
    git(repo, "commit", "-q", "-m", "mistake")
    with pytest.raises(PackagingError, match=r"forbidden paths.*\.ENV"):
        build_package(tmp_path / "out", root=assignment, commit="HEAD")


def test_verify_reports_key_content_and_case_variants_in_a_zip(tmp_path: Path) -> None:
    source = tmp_path / "assignment2"
    make_tree(source)
    out = tmp_path / "out"
    zip_path = built_zip(build_package(out, source_dir=source), out)
    planted = tmp_path / "planted.zip"
    body = synthetic_keys()["tavily url query"].encode("utf-8")
    rewrite(zip_path, planted, {"assignment2/src/a.py": body, "assignment2/.ENV": b"X=1\n"})
    problems = verify_package(planted)["problems"]
    assert "key-like content in the ZIP: src/a.py" in problems
    assert any(p.startswith("forbidden path in the ZIP") and p.endswith(".ENV") for p in problems)


@needs_git
def test_the_zip_holds_the_committed_blobs_whatever_the_git_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """E35: autocrlf, eol, and export-ignore (global or committed) never change the ZIP."""
    repo, assignment = make_repo(tmp_path)
    (assignment / ".gitattributes").write_text(
        "tests/** export-ignore\n*.py text eol=crlf\n", encoding="utf-8"
    )
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "attributes")
    plain = build_package(tmp_path / "plain", root=assignment, commit="HEAD")
    attributes = tmp_path / "attributes"
    attributes.write_text("src/** export-ignore\n* text eol=crlf\n", encoding="utf-8")
    for index, (key, value) in enumerate(
        [("core.autocrlf", "true"), ("core.eol", "crlf"), ("core.attributesFile", str(attributes))]
    ):
        monkeypatch.setenv(f"GIT_CONFIG_KEY_{index}", key)
        monkeypatch.setenv(f"GIT_CONFIG_VALUE_{index}", value)
    monkeypatch.setenv("GIT_CONFIG_COUNT", "3")
    hostile = build_package(tmp_path / "hostile", root=assignment, commit="HEAD")
    assert hostile["zip"] == plain["zip"] and hostile["files"] == plain["files"]
    names = zip_names(built_zip(hostile, tmp_path / "hostile"))
    assert "tests/app/test_api_example.py" in names and "src/a.py" in names
    committed = {
        line.split("\t", 1)[1]: line.split()[2]
        for line in git(repo, "ls-tree", "-r", "HEAD:assignment2").splitlines()
    }
    files = hostile["files"]
    assert isinstance(files, list)
    for entry in files:
        blob = (assignment / entry["path"]).read_bytes()
        header = f"blob {len(blob)}\0".encode()
        assert hashlib.sha1(header + blob).hexdigest() == committed[entry["path"]], entry


@pytest.mark.parametrize(
    ("path", "application"),
    [
        ("src/graph/supervisor.py", True),
        ("static/app.js", True),
        ("data/corpus/manifest-v2.json", True),
        ("main.py", True),
        ("uv.lock", True),
        ("requirements.txt", True),
        ("src/eval/ragas_eval.py", False),
        ("Dockerfile", False),
        (".dockerignore", False),
        (".gcloudignore", False),
        ("deploy.sh", False),
        ("pyproject.toml", False),
        (".env.example", False),
        ("README.md", False),
    ],
)
def test_the_application_file_set(path: str, application: bool) -> None:
    """ADR 0073: evaluation evidence run before deployment is linked on this set."""
    assert is_application(path) is application
    if application:
        assert is_production(path), "the application set is part of the production set"


def test_compare_on_the_application_set_ignores_build_and_deploy_files(tmp_path: Path) -> None:
    """E43: M9a evidence predates the Dockerfile and deploy.sh, yet links on app files."""
    source = tmp_path / "assignment2"
    make_tree(source)
    evaluated = manifest_of(tmp_path, "evaluated", source)
    for name in ("Dockerfile", ".dockerignore", ".gcloudignore", "deploy.sh", "pyproject.toml"):
        (source / name).write_text("added by M7 and M8\n", encoding="utf-8")
    (source / ".env.example").write_text("OPENAI_API_KEY=\nNEW_SETTING=\n", encoding="utf-8")
    accepted = manifest_of(tmp_path, "accepted", source)
    application = compare_sources(accepted, evaluated, file_set="application")
    assert application["passed"] and application["file_set"] == "application"
    assert application["application_files"] == {"accepted": 4, "release": 4}
    production = compare_sources(accepted, evaluated)
    assert not production["passed"] and ".env.example" in production["changed"]
    (source / "src/a.py").write_text("VALUE = 8\n", encoding="utf-8")
    later = manifest_of(tmp_path, "later", source)
    changed = compare_sources(later, evaluated, file_set="application")
    assert not changed["passed"] and changed["changed"] == ["src/a.py"]


@pytest.mark.parametrize("count", [46, 100, 245, 0, 5, 2460])
def test_other_numbers_in_the_readme_section_do_not_count(count: int) -> None:
    """E36: '46 event files' and '--redact=100' are not the stated finding count."""
    readme = (ASSIGNMENT_ROOT / "README.md").read_text(encoding="utf-8")
    assert readme_scan_problems(readme, 246) == []
    assert readme_scan_problems(readme, count) != []


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ({"PROCESS_LOG.md": process_log(64, "\n[OWNER: write here]\n")}, "'[OWNER:'"),
        ({"PROCESS_LOG.md": process_log(64, "\n## Facts for the owner\n")}, "Facts for the owner"),
        ({"PROCESS_LOG.md": "<!-- SKELETON ONLY -->\n" + process_log(64)}, "SKELETON ONLY"),
        ({"PROCESS_LOG.md": process_log(40)}, "160 words in its four sections"),
        ({"PROCESS_LOG.md": process_log(80)}, "320 words in its four sections"),
        ({"PROCESS_LOG.md": process_log(64).replace("## What I learned", "## Ideas")}, "lacks"),
        ({"docs/architecture.md": "> **Pending (M8).** Not built.\n"}, "docs/architecture.md"),
        ({"README.md": "> **Draft; verified in M8.**\n"}, "README.md still has"),
    ],
)
def test_final_mode_refuses_unfinished_documents(
    tmp_path: Path, change: dict[str, str], expected: str
) -> None:
    """E37: the skeleton, a short or long log, and Pending or draft markers stop --final."""
    source = tmp_path / "assignment2"
    make_tree(source, complete=True)
    for name, body in change.items():
        (source / name).write_text(body, encoding="utf-8")
    with pytest.raises(PackagingError, match="Documents are not final") as caught:
        build_package(tmp_path / "out", source_dir=source, final=True)
    assert expected in str(caught.value)


def test_a_finished_process_log_passes_the_document_check() -> None:
    files = [SourceFile("PROCESS_LOG.md", process_log(50).encode())]
    assert final_document_problems(files) == []
    # The repository's log is the owner-confirmed text (committed in ba41685), so it is final.
    real = (ASSIGNMENT_ROOT / "PROCESS_LOG.md").read_bytes()
    assert final_document_problems([SourceFile("PROCESS_LOG.md", real)]) == []


def test_a_directory_with_a_real_virtualenv_and_index_packages(tmp_path: Path) -> None:
    """E38: a venv's bin/python link and unreadable generated files are never touched."""
    source = tmp_path / "assignment2"
    make_tree(source)
    subprocess.run(
        [sys.executable, "-m", "venv", "--without-pip", str(source / ".venv")], check=True
    )
    assert any(p.is_symlink() for p in (source / ".venv").rglob("*")), "venv has links"
    locked = source / "chroma_index" / "chroma.sqlite3"
    locked.parent.mkdir()
    locked.write_bytes(b"generated")
    locked.chmod(0)
    try:
        out = tmp_path / "out"
        manifest = build_package(out, source_dir=source)
    finally:
        locked.chmod(0o600)
    names = zip_names(built_zip(manifest, out))
    assert not any(n.startswith((".venv/", "chroma_index/")) for n in names)
    excluded = manifest["excluded"]
    assert isinstance(excluded, dict)
    assert excluded["generated index or data"] == 1
    assert excluded["local or generated directory .venv/"] == 1


def test_a_symbolic_link_that_would_be_packaged_stops_the_build(tmp_path: Path) -> None:
    source = tmp_path / "assignment2"
    make_tree(source)
    (source / "src" / "link.py").symlink_to(source / "src" / "a.py")
    with pytest.raises(PackagingError, match="Symbolic links are not packaged: src/link.py"):
        build_package(tmp_path / "out", source_dir=source)


def test_the_reproduction_records_each_installers_interpreter(tmp_path: Path) -> None:
    """E39: the report names the environment's Python, not only the driver's."""
    version = ".".join(str(n) for n in sys.version_info[:3])
    assert _interpreter([sys.executable], tmp_path) == version
    assert _interpreter([sys.executable, "-c", "raise SystemExit(3)"], tmp_path) is None


@needs_git
def test_the_release_manifest_records_every_comparison_as_computed(tmp_path: Path) -> None:
    """T-PKG-04: a docs-only ZIP commit passes; an evaluation run on other code does not."""
    repo, assignment = make_repo(tmp_path)
    evaluated = git(repo, "rev-parse", "HEAD")  # the code an evaluation ran on
    (assignment / "src/a.py").write_text("VALUE = 2\n", encoding="utf-8")
    git(repo, "commit", "-qam", "a later fix, then deployed")
    accepted = git(repo, "rev-parse", "HEAD")
    (assignment / "README.md").write_text("# final documents\n", encoding="utf-8")
    git(repo, "commit", "-qam", "docs after deployment")
    out = tmp_path / "out"
    manifest = build_package(out, root=assignment, commit="HEAD")
    zip_path = built_zip(manifest, out)
    release = zip_path.with_name(zip_path.stem + ".manifest.json")
    common = {
        "accepted": accepted,
        "image_digest": "sha256:" + FAKE_HASH,
        "revision": "fixture-00001",
        "root": assignment,
    }
    linked = release_manifest(
        zip_path,
        release,
        label=accepted[:12],
        links=[
            ("deployed checks", accepted, "production"),
            ("evaluation", evaluated, "application"),
        ],
        **common,
    )
    by_name = {c["name"]: c for c in linked["comparisons"]}
    assert by_name["ZIP commit"]["passed"] and by_name["deployed checks"]["passed"]
    assert by_name["evaluation"]["changed"] == ["src/a.py"] and not by_name["evaluation"]["passed"]
    assert linked["revision_label"]["names_accepted_commit"] and not linked["passed"]
    clean = release_manifest(zip_path, release, label=accepted[:12], links=[], **common)
    assert clean["passed"]
    for label in (None, "unknown", evaluated[:12]):
        assert not release_manifest(zip_path, release, label=label, links=[], **common)["passed"]


DEPLOYED_URL = "https://fixture.example.test"
IMAGE = "sha256:" + "a" * 64
OTHER_IMAGE = "sha256:" + "b" * 64


def deploy_record(root: Path, name: str, revision: str, started: str, finished: str, image: str):
    path = root / f"{name}.json"
    record = {
        "schema": "a2-m8-deploy-record/2",
        "started_at": started,
        "finished_at": finished,
        "deploy": {"url": DEPLOYED_URL, "revision": revision, "image": f"registry/app@{image}"},
    }
    path.write_text(json.dumps(record), encoding="utf-8")
    return path


def live_run(root: Path, name: str, start: str, end: str, url: str = DEPLOYED_URL) -> Path:
    path = root / f"{name}.json"
    run = {"url": url, "started": {"at_utc": start}, "ended": {"at_utc": end}}
    path.write_text(json.dumps({"run": run}), encoding="utf-8")
    return path


def test_the_deployment_files_are_required_but_not_production_files() -> None:
    """ADR 0074: presence only; the deployed settings are read back live instead."""
    for name in (
        "deploy/service.env",
        "deploy/create_secrets.sh",
        "deploy/cloudbuild.yaml",
        "deploy/compact_sqlite.py",
    ):
        assert name in REQUIRED_FILES
        assert (ASSIGNMENT_ROOT / name).is_file()
        assert classify(name) == ("included", "")
        assert not is_production(name)


def test_a_live_run_links_through_the_image_that_served_it(tmp_path: Path) -> None:
    """ADR 0074: the serving revision is the latest deploy finished before the window."""
    records = [
        deploy_record(
            tmp_path, "d1", "rev-1", "2026-01-01T10:00:00+00:00", "2026-01-01T10:05:00+00:00", IMAGE
        ),
        deploy_record(
            tmp_path, "d2", "rev-2", "2026-01-01T11:00:00+00:00", "2026-01-01T11:01:00+00:00", IMAGE
        ),
        deploy_record(
            tmp_path,
            "d3",
            "rev-3",
            "2026-01-01T12:00:00+00:00",
            "2026-01-01T12:01:00+00:00",
            OTHER_IMAGE,
        ),
    ]
    run = live_run(tmp_path, "run", "2026-01-01T10:30:00.5+00:00", "2026-01-01T10:40:00+00:00")
    link = served_image_link("run", run, records, IMAGE, tmp_path)
    (window,) = link["windows"]
    assert window["revisions"] == ["rev-1"] and window["image_digests"] == [IMAGE]
    assert (
        link["passed"] and link["evidence_sha256"] == hashlib.sha256(run.read_bytes()).hexdigest()
    )
    across = live_run(tmp_path, "across", "2026-01-01T10:59:00+00:00", "2026-01-01T11:02:00Z")
    (window,) = served_image_link("across", across, records, IMAGE, tmp_path)["windows"]
    assert window["revisions"] == ["rev-1", "rev-2"] and window["passed"]
    failing = {
        "other image": live_run(
            tmp_path, "late", "2026-01-01T12:30:00+00:00", "2026-01-01T12:31:00+00:00"
        ),
        "before any deploy": live_run(
            tmp_path, "early", "2026-01-01T09:00:00+00:00", "2026-01-01T09:01:00+00:00"
        ),
        "other URL": live_run(
            tmp_path,
            "url",
            "2026-01-01T10:30:00+00:00",
            "2026-01-01T10:31:00+00:00",
            "https://other.example.test",
        ),
    }
    for reason, path in failing.items():
        assert not served_image_link(reason, path, records, IMAGE, tmp_path)["passed"], reason


def test_a_summary_of_live_runs_links_each_source_window(tmp_path: Path) -> None:
    records = [
        deploy_record(
            tmp_path, "d1", "rev-1", "2026-01-01T10:00:00+00:00", "2026-01-01T10:05:00+00:00", IMAGE
        )
    ]
    summary = tmp_path / "summary.json"
    sources = [
        {
            "path": "a.json",
            "url": DEPLOYED_URL,
            "started_at": "2026-01-01T10:10:00+00:00",
            "finished_at": "2026-01-01T10:11:00+00:00",
        },
        {
            "path": "b.json",
            "url": DEPLOYED_URL,
            "started_at": "2026-01-01T09:10:00+00:00",
            "finished_at": "2026-01-01T09:11:00+00:00",
        },
    ]
    summary.write_text(json.dumps({"sources": sources}), encoding="utf-8")
    link = served_image_link("summary", summary, records, IMAGE, tmp_path)
    assert [w["source"] for w in link["windows"]] == ["a.json", "b.json"]
    assert [w["passed"] for w in link["windows"]] == [True, False] and not link["passed"]
    (tmp_path / "none.json").write_text("{}", encoding="utf-8")
    with pytest.raises(PackagingError, match="No live run window"):
        served_image_link("none", tmp_path / "none.json", records, IMAGE, tmp_path)


def test_the_recorded_m9b_live_runs_were_served_by_the_accepted_image() -> None:
    """ADR 0074 on the committed records: every M8 revision ran the accepted image."""
    evidence = ASSIGNMENT_ROOT / "planning" / "evidence"
    records = sorted(evidence.glob("m8-*deploy-record-20261028.json"))
    image = "sha256:4bed118e3b0bda425fbd921181cbe99100f1482a5ff93bebe5250e24ad804411"
    for name in (
        "m9b-live-gap-run-20261028T112531Z.json",
        "m9b-live-records-summary-20261028.json",
    ):
        link = served_image_link(name, evidence / name, records, image)
        assert link["passed"], link


@needs_git
def test_served_image_links_are_recorded_beside_the_comparisons(tmp_path: Path) -> None:
    """ADR 0074: a second, separately labelled link; it never changes T-PKG-04's result."""
    repo, assignment = make_repo(tmp_path)
    accepted = git(repo, "rev-parse", "HEAD")
    out = tmp_path / "out"
    manifest = build_package(out, root=assignment, commit="HEAD")
    zip_path = built_zip(manifest, out)
    release = zip_path.with_name(zip_path.stem + ".manifest.json")
    record = deploy_record(
        tmp_path, "d1", "rev-1", "2026-01-01T10:00:00+00:00", "2026-01-01T10:05:00+00:00", IMAGE
    )
    run = live_run(tmp_path, "run", "2026-01-01T12:30:00+00:00", "2026-01-01T12:31:00+00:00")
    common = {"accepted": accepted, "revision": "rev-1", "label": accepted[:12], "root": assignment}
    report = release_manifest(
        zip_path,
        release,
        image_digest=OTHER_IMAGE,
        links=[("live run commit", accepted, "production")],
        served=[("live run served", run)],
        deploy_records=[record],
        **common,
    )
    assert [c["name"] for c in report["comparisons"]] == ["ZIP commit", "live run commit"]
    assert [s["name"] for s in report["served_image_links"]] == ["live run served"]
    assert not report["served_image_links_passed"] and report["passed"]
    with pytest.raises(PackagingError, match="deploy records"):
        release_manifest(
            zip_path, release, image_digest=IMAGE, links=[], served=[("x", run)], **common
        )


def test_the_test_plan_names_exactly_the_required_files() -> None:
    """T-PKG-02's row lists the same required files as the tool (ADR 0074)."""
    plan = (ASSIGNMENT_ROOT / "planning" / "TEST_PLAN.md").read_text(encoding="utf-8")
    (row,) = [line for line in plan.splitlines() if line.startswith("| T-PKG-02 |")]
    named = re.findall(r"`([^`]+)`", row.split("every required file present:", 1)[1])
    assert sorted(named) == sorted(REQUIRED_FILES)
