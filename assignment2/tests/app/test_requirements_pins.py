"""T-PKG-01: requirements.txt pins every package exactly and agrees with uv.lock."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REQUIREMENT = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)(\[[^\]]*\])?==([^\s;\\]+)")


def normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def requirement_pins() -> dict[str, str]:
    pins: dict[str, str] = {}
    for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith(("#", "--hash")):
            continue
        match = REQUIREMENT.match(stripped)
        assert match, f"Requirement is not pinned with ==: {stripped}"
        pins[normalize(match.group(1))] = match.group(3)
    return pins


def lock_versions() -> dict[str, str]:
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    return {normalize(p["name"]): p["version"] for p in lock["package"] if "version" in p}


def direct_dependencies() -> dict[str, str]:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    pins = {}
    for spec in project["project"]["dependencies"]:
        name, separator, version = spec.partition("==")
        assert separator, f"Direct dependency is not pinned exactly: {spec}"
        pins[normalize(name)] = version
    return pins


def test_every_requirement_line_is_an_exact_pin_with_hashes() -> None:
    text = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    pins = requirement_pins()
    assert len(pins) > 100
    assert text.count("--hash=sha256:") >= len(pins)


def test_requirements_match_the_lockfile() -> None:
    locked = lock_versions()
    for name, version in requirement_pins().items():
        assert locked.get(name) == version, f"{name}=={version} differs from uv.lock"


def test_direct_dependencies_are_exported_with_the_same_pin() -> None:
    pins = requirement_pins()
    for name, version in direct_dependencies().items():
        assert pins.get(name) == version, f"{name} missing or different in requirements.txt"


def test_handout_frameworks_are_pinned_in_requirements() -> None:
    # Handout Section 3.1 framework stack: orchestration, RAG, backend, vector
    # store, evaluation, and real-time knowledge (through the MCP adapter).
    pins = requirement_pins()
    for name in (
        "langgraph",
        "langchain-core",
        "fastapi",
        "uvicorn",
        "chromadb",
        "langchain-chroma",
        "ragas",
        "langchain-mcp-adapters",
        "mcp",
        "langchain-openai",
        "langchain-anthropic",
        "langchain-google-genai",
        "google-cloud-firestore",
    ):
        assert name in pins, f"{name} is not pinned in requirements.txt"
