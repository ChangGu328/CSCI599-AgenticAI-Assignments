"""Settings must never block startup, never reveal secrets, and match .env.example."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from src.config import (
    DEFAULT_ANTHROPIC_MODEL,
    DEFAULT_GEMINI_MODEL,
    DEFAULT_OPENAI_EMBEDDING_MODEL,
    DEFAULT_OPENAI_MODEL,
    Settings,
    redact_url,
)

ROOT = Path(__file__).resolve().parents[2]
# Built at runtime so the source never contains a key-shaped literal.
SENTINEL = "-".join(["tvly", "SENTINEL", "not", "a", "real", "key", "0123456789"])


def make(tmp_path: Path, env_text: str = "", **values: str) -> Settings:
    env_file = tmp_path / ".env"
    env_file.write_text(env_text, encoding="utf-8")
    return Settings(_env_file=env_file, **values)  # type: ignore[call-arg]


def test_missing_credentials_do_not_raise(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GOOGLE_API_KEY", "TAVILY_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    settings = make(tmp_path)
    assert settings.credential_status() == {
        "openai": False,
        "anthropic": False,
        "google": False,
        "tavily": False,
    }


def test_empty_values_fall_back_to_defaults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENAI_MODEL", "")
    settings = make(tmp_path, "ANTHROPIC_MODEL=\nGCP_REGION=\nSTATE_BACKEND=\n")
    assert settings.openai_model == DEFAULT_OPENAI_MODEL
    assert settings.anthropic_model == DEFAULT_ANTHROPIC_MODEL
    assert settings.gcp_region == "us-west2"
    assert settings.state_backend == "memory"


def test_secret_values_are_hidden_in_repr(tmp_path: Path) -> None:
    settings = make(tmp_path, f"TAVILY_API_KEY={SENTINEL}\n")
    assert SENTINEL not in repr(settings)
    assert SENTINEL not in str(settings.model_dump())
    assert settings.credential_status()["tavily"] is True


def test_tavily_key_goes_only_into_the_query_parameter(tmp_path: Path) -> None:
    settings = make(tmp_path, f"TAVILY_API_KEY={SENTINEL}\n")
    endpoint = settings.tavily_endpoint()
    assert endpoint == f"https://mcp.tavily.com/mcp/?tavilyApiKey={SENTINEL}"
    assert settings.public_tavily_endpoint() == "https://mcp.tavily.com/mcp/"
    assert SENTINEL not in redact_url(endpoint)


def test_tavily_endpoint_requires_a_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    with pytest.raises(ValueError):
        make(tmp_path).tavily_endpoint()


def test_redact_url_removes_user_info_query_and_fragment() -> None:
    # Assembled at runtime so the source holds no credential-shaped URL.
    url = "https://" + "user:" + "pw@example.com:8443/a/b?key=1#frag"
    assert redact_url(url) == "https://example.com:8443/a/b"


def env_example() -> dict[str, str]:
    values = {}
    for line in (ROOT / ".env.example").read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            name, _, value = line.partition("=")
            values[name] = value
    return values


def test_env_example_lists_exactly_the_settings_fields() -> None:
    assert set(env_example()) == {name.upper() for name in Settings.model_fields}


def test_env_example_has_placeholders_only() -> None:
    values = env_example()
    for name in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GOOGLE_API_KEY", "TAVILY_API_KEY"):
        assert values[name] == ""
    assert values["GCP_PROJECT_ID"] == ""


def test_env_example_model_ids_match_code_defaults_without_placeholders() -> None:
    values = env_example()
    expected = {
        "OPENAI_MODEL": DEFAULT_OPENAI_MODEL,
        "ANTHROPIC_MODEL": DEFAULT_ANTHROPIC_MODEL,
        "GEMINI_MODEL": DEFAULT_GEMINI_MODEL,
        "OPENAI_EMBEDDING_MODEL": DEFAULT_OPENAI_EMBEDDING_MODEL,
    }
    for name, default in expected.items():
        assert values[name] == default
        assert re.fullmatch(r"[a-z0-9][a-z0-9.\-]*", default), f"{name} looks like a placeholder"


def test_firestore_project_falls_back_to_the_deployment_project(tmp_path: Path) -> None:
    assert make(tmp_path, "GCP_PROJECT_ID=demo-project\n").resolved_firestore_project() == (
        "demo-project"
    )
    explicit = make(tmp_path, "GCP_PROJECT_ID=demo-project\nFIRESTORE_PROJECT_ID=other\n")
    assert explicit.resolved_firestore_project() == "other"


def test_llm_call_bounds_have_documented_defaults(tmp_path: Path) -> None:
    settings = make(tmp_path)
    assert settings.llm_first_output_timeout_seconds == 60.0
    assert settings.llm_call_timeout_seconds == 180.0
    assert settings.llm_circuit_failure_threshold == 3
    assert settings.llm_circuit_cooldown_seconds == 30.0
    values = env_example()
    assert values["LLM_FIRST_OUTPUT_TIMEOUT_SECONDS"] == "60"
    assert values["LLM_CALL_TIMEOUT_SECONDS"] == "180"
    assert values["LLM_CIRCUIT_FAILURE_THRESHOLD"] == "3"
    assert values["LLM_CIRCUIT_COOLDOWN_SECONDS"] == "30"


def test_llm_call_bounds_reject_non_positive_values(tmp_path: Path) -> None:
    from pydantic import ValidationError

    for text in ("LLM_CALL_TIMEOUT_SECONDS=0\n", "LLM_CIRCUIT_FAILURE_THRESHOLD=0\n"):
        with pytest.raises(ValidationError):
            make(tmp_path, text)
