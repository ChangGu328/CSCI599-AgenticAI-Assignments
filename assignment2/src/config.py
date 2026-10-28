"""Typed runtime settings for Assignment 2.

Every credential is optional so the service can always start and report which
dependencies are unavailable (a missing key degrades a feature; it never stops
startup). An empty value in the environment or in `.env` means "use the default".
Secret values are held as `SecretStr` and are never logged or returned.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlencode, urlsplit, urlunsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ASSIGNMENT_ROOT = Path(__file__).resolve().parents[1]

# Candidate model IDs from the handout and the provider catalogs. The M1 online
# compatibility probe must verify each one with a live call. Change them only
# together with `.env.example` and a fresh verification record.
DEFAULT_OPENAI_MODEL = "gpt-6-sol"
DEFAULT_ANTHROPIC_MODEL = "claude-sonnet-5-5"
DEFAULT_GEMINI_MODEL = "gemini-3.8-flash"
DEFAULT_OPENAI_EMBEDDING_MODEL = "text-embedding-3-small"
DEFAULT_TAVILY_MCP_URL = "https://mcp.tavily.com/mcp/"

Provider = Literal["openai", "anthropic", "google"]
PROVIDER_COUNT = 3
# Settings that hold a credential (SecretStr); their surrounding whitespace is dropped.
CREDENTIAL_FIELDS = ("openai_api_key", "anthropic_api_key", "google_api_key", "tavily_api_key")


class Settings(BaseSettings):
    """Settings read from the environment, then from `assignment2/.env` if present."""

    model_config = SettingsConfigDict(
        env_file=ASSIGNMENT_ROOT / ".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
        case_sensitive=False,
    )

    # LLM providers (handout Section 3.6 names).
    openai_api_key: SecretStr | None = None
    openai_model: str = DEFAULT_OPENAI_MODEL
    anthropic_api_key: SecretStr | None = None
    anthropic_model: str = DEFAULT_ANTHROPIC_MODEL
    google_api_key: SecretStr | None = None
    gemini_model: str = DEFAULT_GEMINI_MODEL

    # LLM call bounds and fallback (docs/sections/llm-routing.md). These are
    # per-attempt timeouts, not output or call budgets.
    llm_first_output_timeout_seconds: float = Field(default=60.0, gt=0)
    llm_call_timeout_seconds: float = Field(default=180.0, gt=0)
    llm_circuit_failure_threshold: int = Field(default=3, ge=1)
    llm_circuit_cooldown_seconds: float = Field(default=30.0, gt=0)
    # Bound on one non-streaming attempt (structured routing, agent rounds), so a
    # stalled provider falls back in time (ADR 0025).
    llm_attempt_timeout_seconds: float = Field(default=45.0, gt=0)

    # Orchestration bounds (docs/sections/orchestration.md, ADR 0023). They end
    # loops and bound waiting; none of them caps an answer's length.
    graph_hop_limit: int = Field(default=6, ge=1)
    turn_deadline_seconds: float = Field(default=240.0, gt=0)
    finalize_reserve_seconds: float = Field(default=60.0, gt=0)
    agent_max_tool_rounds: int = Field(default=3, ge=1)
    agent_max_tool_calls_per_round: int = Field(default=4, ge=1)

    # Embeddings and the vector store.
    openai_embedding_model: str = DEFAULT_OPENAI_EMBEDDING_MODEL
    chroma_persist_dir: Path = Path("chroma_index")

    # Real-time knowledge through Tavily Remote MCP (Streamable HTTP).
    tavily_api_key: SecretStr | None = None
    tavily_mcp_url: str = DEFAULT_TAVILY_MCP_URL
    tavily_discovery_timeout_seconds: float = Field(default=15.0, gt=0)
    tavily_call_timeout_seconds: float = Field(default=30.0, gt=0)
    tavily_retry_after_seconds: float = Field(default=60.0, gt=0)
    # One bounded retry for HTTP 429 inside the call time limit (ADR 0030). The wait is
    # capped at run time so the retry fits in the call timeout (ADR 0031).
    tavily_rate_limit_retries: int = Field(default=1, ge=0, le=1)
    tavily_rate_limit_max_wait_seconds: float = Field(default=10.0, ge=0)

    # Usage limits on the public chat route (ADR 0044); 0 turns a limit off. Both are
    # per instance, and lenient so graders who share an address are not blocked.
    rate_limit_turns_per_hour: int = Field(default=60, ge=0)
    # Which X-Forwarded-For hop names the client on Cloud Run: "rightmost" (what
    # Google's front end saw) or N, the N-th hop from the right.
    rate_limit_client_hop: str = "rightmost"
    daily_spend_limit_usd: float = Field(default=5.0, ge=0)

    # On SIGTERM, how long an open chat stream waits for its turn to stop before it
    # sends `error` (server_shutting_down) and `done` (K8, ADRs 0046 and 0047). Keep it
    # at least 0.5 s below uvicorn's --timeout-graceful-shutdown.
    shutdown_cancel_seconds: float = Field(default=3.0, gt=0, le=8.0)

    # Durable conversation state.
    state_backend: Literal["memory", "firestore"] = "memory"
    firestore_project_id: str | None = None
    firestore_database: str = "(default)"

    # Cloud Run deployment metadata (used by deploy.sh and health output only).
    gcp_project_id: str | None = None
    gcp_region: str = "us-west2"
    cloud_run_service: str = Field(default="csci599-a2")

    @field_validator(*CREDENTIAL_FIELDS, mode="before")
    @classmethod
    def _strip_credential(cls, value: object) -> object:
        """Surrounding whitespace is never part of a key: a secret stored with a
        trailing newline (`echo "$KEY" | gcloud secrets create --data-file=-`) would
        otherwise break every call that sends it (rubric audit G36, ADR 0044). A key
        of whitespace only counts as not configured."""
        if isinstance(value, SecretStr):
            value = value.get_secret_value()
        if isinstance(value, str):
            value = value.strip()
            return value or None
        return value

    @field_validator("rate_limit_client_hop")
    @classmethod
    def _client_hop(cls, value: str) -> str:
        text = value.strip().lower()
        if text != "rightmost" and not (text.isdigit() and int(text) >= 1):
            raise ValueError("RATE_LIMIT_CLIENT_HOP must be 'rightmost' or a positive integer.")
        return text

    @field_validator("tavily_mcp_url")
    @classmethod
    def _tavily_url_parses(cls, value: str) -> str:
        """An http(s) URL that urlsplit accepts, with a valid port (ADR 0039)."""
        try:
            parts = urlsplit(value)
            _ = parts.port
        except ValueError as error:
            raise ValueError("TAVILY_MCP_URL is not a valid URL.") from error
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError("TAVILY_MCP_URL must be an http(s) URL with a host.")
        return value

    @model_validator(mode="after")
    def _bounds_fit_the_turn(self) -> Settings:
        """Every provider of a tier must fit into the agents' share of the turn."""
        window = self.turn_deadline_seconds - self.finalize_reserve_seconds
        if window <= 0:
            raise ValueError("FINALIZE_RESERVE_SECONDS must be below TURN_DEADLINE_SECONDS.")
        if PROVIDER_COUNT * self.llm_attempt_timeout_seconds > window:
            raise ValueError(
                "LLM_ATTEMPT_TIMEOUT_SECONDS times the three providers must fit into "
                "TURN_DEADLINE_SECONDS minus FINALIZE_RESERVE_SECONDS."
            )
        return self

    def resolved_firestore_project(self) -> str | None:
        """Use FIRESTORE_PROJECT_ID when set, otherwise the deployment project."""
        return self.firestore_project_id or self.gcp_project_id

    def resolved_chroma_dir(self) -> Path:
        """Resolve a relative persist directory against the assignment root."""
        path = self.chroma_persist_dir
        return path if path.is_absolute() else ASSIGNMENT_ROOT / path

    def provider_key(self, provider: Provider) -> SecretStr | None:
        return {
            "openai": self.openai_api_key,
            "anthropic": self.anthropic_api_key,
            "google": self.google_api_key,
        }[provider]

    def provider_model(self, provider: Provider) -> str:
        return {
            "openai": self.openai_model,
            "anthropic": self.anthropic_model,
            "google": self.gemini_model,
        }[provider]

    def credential_status(self) -> dict[str, bool]:
        """Report which credentials are configured, never their values."""
        return {
            "openai": self.openai_api_key is not None,
            "anthropic": self.anthropic_api_key is not None,
            "google": self.google_api_key is not None,
            "tavily": self.tavily_api_key is not None,
        }

    def tavily_endpoint(self) -> str:
        """Return the Remote MCP URL with the key as the `tavilyApiKey` query parameter.

        The result contains a credential. Pass it only to the MCP client; log and
        trace `public_tavily_endpoint()` instead.
        """
        if self.tavily_api_key is None:
            raise ValueError("TAVILY_API_KEY is not configured.")
        parts = urlsplit(self.tavily_mcp_url)
        query = urlencode({"tavilyApiKey": self.tavily_api_key.get_secret_value()})
        return urlunsplit((parts.scheme, parts.netloc, parts.path, query, ""))

    def public_tavily_endpoint(self) -> str:
        """Return the Remote MCP URL without any query string or fragment."""
        return redact_url(self.tavily_mcp_url)


def redact_url(url: str) -> str:
    """Drop the query string, fragment, and any user info from a URL.

    A malformed port is kept as written instead of raising, so one bad setting
    cannot break every status report that shows the URL (ADR 0036)."""
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
    except ValueError:
        return "(invalid URL)"
    try:
        port = parts.port
    except ValueError:
        netloc = parts.netloc.rpartition("@")[2]
    else:
        netloc = f"{host}:{port}" if port else host
    return urlunsplit((parts.scheme, netloc, parts.path, "", ""))


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide settings, read once."""
    return Settings()
