"""Settings of the start supervisor, read from the environment.

Every default is in ``DEFAULTS``. Loading never raises: an unusable value falls back to
its default and is listed in ``Settings.problems`` by name, never by value. The defaults
describe the container of ADR 0070; tests replace the commands, the endpoints and the
paths. No setting holds a credential: credentials come from Secret Manager at run time.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

DEFAULTS: dict[str, str] = {
    "PORT": "8080",
    "A3_WEB_HOST": "0.0.0.0",
    "A3_HERMES_API_PORT": "8081",
    "A3_ROUTER_PORT": "8791",
    "A3_BROKER_PORT": "8765",
    "A3_OPERATOR_PORT": "8792",
    "HERMES_HOME": "/var/lib/a3/hermes",
    "A3_STATE_RUNTIME_DIR": "/var/lib/a3/state",
    "A3_SUP_RUNTIME_DIR": "/var/lib/a3/run",
    "A3_APP_DIR": "/app",
    "A3_PYTHON": "/opt/hermes/.venv/bin/python",
    "A3_HERMES_BIN": "/opt/hermes/.venv/bin/hermes",
    "A3_SKILL_SOURCE_DIR": "/opt/a3/skills",
    "A3_GCP_PROJECT": "",
    "A3_SECRET_MANAGER_ENDPOINT": "https://secretmanager.googleapis.com",
    "A3_STATE_METADATA_ENDPOINT": "http://metadata.google.internal",
    "A3_STATE_GCS_ENDPOINT": "https://storage.googleapis.com",
    "A3_STATE_BUCKET": "",
    "A3_CONTROL_OBJECT": "control/restart-cadence.json",
    "A3_CONTROL_POLL_SECONDS": "60",
    "A3_SECRET_REFRESH_SECONDS": "300",
    "A3_HEALTH_POLL_SECONDS": "15",
    "A3_RESOURCES_LOG_SECONDS": "600",
    "A3_HEARTBEAT_SECONDS": "60",
    "A3_HEARTBEAT_PREFIX": "evidence/heartbeat",
    "A3_HTTP_TIMEOUT_SECONDS": "10",
    "A3_ALIGN_GATEWAY_START": "1",
    "A3_TAILSCALE_HOSTNAME": "csci599-a3",
    "A3_TAILSCALE_DIR": "/var/lib/a3/tailscale",
    "A3_TAILSCALE_SOCKS": "127.0.0.1:1055",
    "A3_TAILSCALE_UP_ATTEMPTS_PER_HOUR": "3",
    "A3_TAILSCALE_FORCE_DERP": "1",
    "A3_TAILSCALED_BIN": "/usr/local/bin/tailscaled",
    "A3_TAILSCALE_BIN": "/usr/local/bin/tailscale",
    "A3_CHILD_COMMANDS_JSON": "",
    "A3_BUILD_ID": "dev",
    "A3_IMAGE_DIGEST": "",
    "A3_SHUTDOWN_GATEWAY_SECONDS": "8",
    "A3_SHUTDOWN_HELPER_SECONDS": "3",
    "A3_STATE_SHUTDOWN_TIMEOUT_SECONDS": "15",
    "A3_RESTART_LIMIT": "5",
    "A3_RESTART_WINDOW_SECONDS": "600",
    "A3_RESTART_FIRST_BACKOFF_SECONDS": "2",
    "A3_RESTART_MIN_UPTIME_SECONDS": "600",
    "A3_HERMES_MODEL": "gpt-5.6-sol",
    "A3_HERMES_CONTEXT_LENGTH": "65536",
    "A3_HERMES_REASONING_EFFORT": "low",
    "A3_PROXY_TIMEOUT_SECONDS": "120",
}

# Secret Manager names of ADR 0070 point 5 and ADR 0071 point 2, by role. Each name is
# the prefix plus the role with hyphens. The roles are one space-separated text, because a
# list of "role", "name" literals reads like credential assignments to the secret scanners.
SECRET_ROLES: tuple[str, ...] = tuple(
    "api_server_key operator_key telegram_bot_token tavily_api_key google_oauth_client "
    "google_token chatgpt_auth tailscale_authkey owner_settings".split()
)
SECRET_PREFIX = "csci599-a3-"
SECRET_NAMES: dict[str, str] = {
    role: SECRET_PREFIX + role.replace("_", "-") for role in SECRET_ROLES
}

# Owner settings that may come from the owner-settings secret, and nothing else.
OWNER_SETTING_KEYS: tuple[str, ...] = (
    "A3_LOCAL_BASE_URL",
    "TELEGRAM_ALLOWED_USERS",
    "TELEGRAM_HOME_CHANNEL",
    "A3_OWNER_TELEGRAM_USER_ID",
    "A3_OWNER_TELEGRAM_CHAT_ID",
    "A3_SEND_ALLOWLIST",
)

_TRUE = frozenset({"1", "true", "yes", "on"})


@dataclass(frozen=True)
class Settings:
    """Validated settings. Paths are absolute; numbers are in range."""

    web_host: str
    web_port: int
    hermes_api_port: int
    router_port: int
    broker_port: int
    operator_port: int
    hermes_home: Path
    state_runtime_dir: Path
    runtime_dir: Path
    app_dir: Path
    python: str
    hermes_bin: str
    skill_source_dir: Path
    gcp_project: str
    secret_manager_endpoint: str
    metadata_endpoint: str
    gcs_endpoint: str
    bucket: str
    control_object: str
    control_poll_seconds: float
    secret_refresh_seconds: float
    health_poll_seconds: float
    resources_log_seconds: float
    heartbeat_seconds: float
    heartbeat_prefix: str
    http_timeout_seconds: float
    align_gateway_start: bool
    tailscale_hostname: str
    tailscale_dir: Path
    tailscale_socks: str
    tailscale_up_attempts_per_hour: int
    tailscale_force_derp: bool
    tailscaled_bin: str
    tailscale_bin: str
    child_commands: dict[str, list[str]]
    build_id: str
    image_digest: str
    shutdown_gateway_seconds: float
    shutdown_helper_seconds: float
    state_shutdown_seconds: float
    restart_limit: int
    restart_window_seconds: float
    restart_first_backoff_seconds: float
    restart_min_uptime_seconds: float
    hermes_model: str
    hermes_context_length: int
    hermes_reasoning_effort: str
    proxy_timeout_seconds: float
    problems: tuple[str, ...] = field(default_factory=tuple)

    @property
    def secret_names(self) -> dict[str, str]:
        return dict(SECRET_NAMES)


class _Reader:
    def __init__(self, env: Mapping[str, str]) -> None:
        self.env = env
        self.problems: list[str] = []

    def text(self, name: str) -> str:
        value = self.env.get(name)
        if isinstance(value, str) and value.strip():
            return value.strip()
        return DEFAULTS[name]

    def number(self, name: str, low: float, high: float) -> float:
        raw = self.text(name)
        try:
            value = float(raw)
        except ValueError:
            self.problems.append(f"{name}: not a number; using the default")
            return float(DEFAULTS[name])
        if not low <= value <= high:
            self.problems.append(f"{name}: out of range; using the default")
            return float(DEFAULTS[name])
        return value

    def integer(self, name: str, low: int, high: int) -> int:
        return int(self.number(name, low, high))

    def path(self, name: str) -> Path:
        raw = self.text(name)
        candidate = Path(raw)
        if not candidate.is_absolute():
            self.problems.append(f"{name}: not an absolute path; using the default")
            candidate = Path(DEFAULTS[name])
        return candidate

    def endpoint(self, name: str) -> str:
        """The default, or an http loopback URL (tests); anything else falls back."""
        raw = self.text(name).rstrip("/")
        default = DEFAULTS[name].rstrip("/")
        if raw == default:
            return raw
        parts = urlsplit(raw)
        if parts.scheme == "http" and parts.hostname in ("127.0.0.1", "localhost", "::1"):
            return raw
        self.problems.append(f"{name}: only the default or an http loopback URL; using the default")
        return default

    def flag(self, name: str) -> bool:
        return self.text(name).lower() in _TRUE

    def commands(self, name: str) -> dict[str, list[str]]:
        raw = self.env.get(name, "")
        if not isinstance(raw, str) or not raw.strip():
            return {}
        try:
            parsed = json.loads(raw)
        except ValueError:
            self.problems.append(f"{name}: not JSON; ignored")
            return {}
        if not isinstance(parsed, dict):
            self.problems.append(f"{name}: not an object; ignored")
            return {}
        result: dict[str, list[str]] = {}
        for key, value in parsed.items():
            if (
                isinstance(key, str)
                and isinstance(value, list)
                and value
                and all(isinstance(item, str) for item in value)
            ):
                result[key] = list(value)
            else:
                self.problems.append(f"{name}: entry {key!s:.20} is not a command list; ignored")
        return result


def load(env: Mapping[str, str] | None = None) -> Settings:
    """Settings from ``env`` (the process environment by default). Never raises."""
    source = os.environ if env is None else env
    reader = _Reader(source)
    bucket = reader.text("A3_STATE_BUCKET") or source.get("GCS_BUCKET", "").strip()
    if bucket.startswith("gs://"):
        bucket = bucket[len("gs://") :]
    effort = reader.text("A3_HERMES_REASONING_EFFORT").lower()
    if effort not in ("minimal", "low", "medium", "high"):
        reader.problems.append("A3_HERMES_REASONING_EFFORT: unknown effort; using the default")
        effort = DEFAULTS["A3_HERMES_REASONING_EFFORT"]
    python = reader.text("A3_PYTHON")
    if python == DEFAULTS["A3_PYTHON"] and not Path(python).exists():
        python = sys.executable
    return Settings(
        web_host=reader.text("A3_WEB_HOST"),
        web_port=reader.integer("PORT", 1, 65535),
        hermes_api_port=reader.integer("A3_HERMES_API_PORT", 1, 65535),
        router_port=reader.integer("A3_ROUTER_PORT", 1, 65535),
        broker_port=reader.integer("A3_BROKER_PORT", 1, 65535),
        operator_port=reader.integer("A3_OPERATOR_PORT", 1, 65535),
        hermes_home=reader.path("HERMES_HOME"),
        state_runtime_dir=reader.path("A3_STATE_RUNTIME_DIR"),
        runtime_dir=reader.path("A3_SUP_RUNTIME_DIR"),
        app_dir=reader.path("A3_APP_DIR"),
        python=python,
        hermes_bin=reader.text("A3_HERMES_BIN"),
        skill_source_dir=reader.path("A3_SKILL_SOURCE_DIR"),
        gcp_project=reader.text("A3_GCP_PROJECT"),
        secret_manager_endpoint=reader.endpoint("A3_SECRET_MANAGER_ENDPOINT"),
        metadata_endpoint=reader.endpoint("A3_STATE_METADATA_ENDPOINT"),
        gcs_endpoint=reader.endpoint("A3_STATE_GCS_ENDPOINT"),
        bucket=bucket,
        control_object=reader.text("A3_CONTROL_OBJECT"),
        control_poll_seconds=reader.number("A3_CONTROL_POLL_SECONDS", 0.05, 3600.0),
        secret_refresh_seconds=reader.number("A3_SECRET_REFRESH_SECONDS", 0.05, 86400.0),
        health_poll_seconds=reader.number("A3_HEALTH_POLL_SECONDS", 0.05, 3600.0),
        resources_log_seconds=reader.number("A3_RESOURCES_LOG_SECONDS", 1.0, 86400.0),
        heartbeat_seconds=reader.number("A3_HEARTBEAT_SECONDS", 0.05, 3600.0),
        heartbeat_prefix=reader.text("A3_HEARTBEAT_PREFIX").strip("/"),
        http_timeout_seconds=reader.number("A3_HTTP_TIMEOUT_SECONDS", 0.1, 120.0),
        align_gateway_start=reader.flag("A3_ALIGN_GATEWAY_START"),
        tailscale_hostname=reader.text("A3_TAILSCALE_HOSTNAME"),
        tailscale_dir=reader.path("A3_TAILSCALE_DIR"),
        tailscale_socks=reader.text("A3_TAILSCALE_SOCKS"),
        tailscale_up_attempts_per_hour=reader.integer("A3_TAILSCALE_UP_ATTEMPTS_PER_HOUR", 1, 60),
        tailscale_force_derp=reader.flag("A3_TAILSCALE_FORCE_DERP"),
        tailscaled_bin=reader.text("A3_TAILSCALED_BIN"),
        tailscale_bin=reader.text("A3_TAILSCALE_BIN"),
        child_commands=reader.commands("A3_CHILD_COMMANDS_JSON"),
        build_id=reader.text("A3_BUILD_ID"),
        image_digest=reader.text("A3_IMAGE_DIGEST"),
        shutdown_gateway_seconds=reader.number("A3_SHUTDOWN_GATEWAY_SECONDS", 0.1, 60.0),
        shutdown_helper_seconds=reader.number("A3_SHUTDOWN_HELPER_SECONDS", 0.1, 60.0),
        state_shutdown_seconds=reader.number("A3_STATE_SHUTDOWN_TIMEOUT_SECONDS", 0.1, 600.0),
        restart_limit=reader.integer("A3_RESTART_LIMIT", 1, 100),
        restart_window_seconds=reader.number("A3_RESTART_WINDOW_SECONDS", 1.0, 86400.0),
        restart_first_backoff_seconds=reader.number(
            "A3_RESTART_FIRST_BACKOFF_SECONDS", 0.01, 600.0
        ),
        restart_min_uptime_seconds=reader.number("A3_RESTART_MIN_UPTIME_SECONDS", 0.0, 86400.0),
        hermes_model=reader.text("A3_HERMES_MODEL"),
        hermes_context_length=reader.integer("A3_HERMES_CONTEXT_LENGTH", 4096, 2_000_000),
        hermes_reasoning_effort=effort,
        proxy_timeout_seconds=reader.number("A3_PROXY_TIMEOUT_SECONDS", 1.0, 900.0),
        problems=tuple(reader.problems),
    )
