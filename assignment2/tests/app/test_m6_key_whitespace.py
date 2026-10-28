"""Rubric audit G36 (ADR 0044): surrounding whitespace is never part of a key.

A secret created with `echo "$KEY" | gcloud secrets create --data-file=-` carries a
trailing newline. Before the fix the newline was kept, so the Tavily endpoint held
`%0A` and httpx refused the bearer header for every provider call, while `/health`
reported the key as configured.
"""

from __future__ import annotations

import httpx
import pytest

from src.config import Settings

# Listed here, not imported, so the test also runs against d528e58.
CREDENTIAL_FIELDS = ("openai_api_key", "anthropic_api_key", "google_api_key", "tavily_api_key")

SENTINEL = "unit-test-key-value-0123456789"


def test_the_list_matches_the_settings() -> None:
    from src import config

    assert getattr(config, "CREDENTIAL_FIELDS", CREDENTIAL_FIELDS) == CREDENTIAL_FIELDS


@pytest.mark.parametrize("field", CREDENTIAL_FIELDS)
@pytest.mark.parametrize("raw", [SENTINEL + "\n", SENTINEL + "\r\n", "  " + SENTINEL + "\t"])
def test_surrounding_whitespace_is_dropped(field: str, raw: str) -> None:
    settings = Settings(_env_file=None, **{field: raw})  # type: ignore[call-arg]
    value = getattr(settings, field)
    assert value is not None
    assert value.get_secret_value() == SENTINEL


@pytest.mark.parametrize("field", CREDENTIAL_FIELDS)
def test_whitespace_only_key_is_not_configured(field: str) -> None:
    settings = Settings(_env_file=None, **{field: " \n"})  # type: ignore[call-arg]
    assert getattr(settings, field) is None


def test_key_from_the_environment_is_stripped(monkeypatch: pytest.MonkeyPatch) -> None:
    for field in CREDENTIAL_FIELDS:
        monkeypatch.setenv(field.upper(), SENTINEL + "\n")
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert all(settings.credential_status().values())
    assert "%0A" not in settings.tavily_endpoint()
    for provider in ("openai", "anthropic", "google"):
        key = settings.provider_key(provider)  # type: ignore[arg-type]
        assert key is not None
        # The header a provider SDK sends is valid; with the newline httpx raised
        # LocalProtocolError when sending it.
        request = httpx.Request(
            "POST",
            "https://example.invalid/",
            headers={"Authorization": f"Bearer {key.get_secret_value()}"},
        )
        assert request.headers["Authorization"] == f"Bearer {SENTINEL}"
