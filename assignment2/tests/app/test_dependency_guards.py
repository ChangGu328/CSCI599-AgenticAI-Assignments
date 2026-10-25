"""Keep the reviewed advisories unreachable (security/dependency-advisories.json)."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCE_DIRS = ("src", "scripts")
GUARD_FILE = Path(__file__).resolve()


def project_python_files() -> list[Path]:
    files = []
    for directory in SOURCE_DIRS:
        files.extend((ROOT / directory).rglob("*.py"))
    return [path for path in files if path.resolve() != GUARD_FILE]


def test_project_has_sources_to_check() -> None:
    assert any(path.name == "config.py" for path in project_python_files())


def test_no_chroma_server_or_remote_code_trust() -> None:
    forbidden = re.compile(
        r"HttpClient|AsyncHttpClient|chromadb\.server|chromadb\.app|chroma run|trust_remote_code"
    )
    offenders = [
        path.relative_to(ROOT).as_posix()
        for path in project_python_files()
        if forbidden.search(path.read_text(encoding="utf-8"))
    ]
    assert offenders == []


def test_ragas_is_imported_only_by_the_offline_evaluation_code() -> None:
    importer = re.compile(r"^\s*(from|import)\s+ragas\b", re.MULTILINE)
    allowed = {"src/eval", "scripts/compatibility.py"}
    offenders = []
    for path in project_python_files():
        relative = path.relative_to(ROOT).as_posix()
        if importer.search(path.read_text(encoding="utf-8")) and not any(
            relative == item or relative.startswith(item + "/") for item in allowed
        ):
            offenders.append(relative)
    assert offenders == []


def test_multimodal_ragas_metrics_are_not_used() -> None:
    pattern = re.compile(r"multi_modal|MultiModal")
    offenders = [
        path.relative_to(ROOT).as_posix()
        for path in project_python_files()
        if pattern.search(path.read_text(encoding="utf-8"))
    ]
    assert offenders == []
