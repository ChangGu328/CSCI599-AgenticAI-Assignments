"""The `/health` payload (REL-01, MCP-07; checks T-MCP-04 M5 part, T-REL-01).

`/health` always answers HTTP 200 while the process serves requests, with an
overall `status` of `ok` or `degraded` and one entry per dependency. It never
makes a network call: provider, index, metadata, and Tavily facts come from M4's
`dependency_status()`, which reads only local state, plus the app's own facts
(configuration, the graph runtime, conversation memory, the warm-up).
No value of any credential is reported, only whether one is configured.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from src.api.runtime import LoadedSettings, RuntimeHolder
from src.graph import dependency_status
from src.telemetry.redaction import Redactor


def _configuration(loaded: LoadedSettings) -> dict[str, Any]:
    if loaded.defaults_only:
        return {
            "status": "degraded",
            "detail": "The settings could not be read; every setting uses its default "
            "and no credential is configured.",
            "rejected": loaded.rejected,
        }
    if loaded.rejected:
        return {
            "status": "degraded",
            "detail": "Some configured values were invalid and replaced by defaults.",
            "rejected": loaded.rejected,
        }
    return {"status": "ok", "credentials": loaded.settings.credential_status()}


def health_payload(
    loaded: LoadedSettings,
    holder: RuntimeHolder,
    *,
    started_at: str,
    warmup: dict[str, Any],
    redactor: Redactor,
) -> dict[str, Any]:
    components: dict[str, Any] = {"configuration": _configuration(loaded)}
    runtime = holder.runtime
    if runtime is None:
        components["graph"] = {
            "status": "degraded",
            "detail": "The graph runtime could not be built"
            + (f" ({holder.error})." if holder.error else "."),
            "attempts": holder.attempts,
        }
    else:
        components["graph"] = {"status": "ok"}
        try:
            components.update(dependency_status(runtime.deps)["components"])
        except Exception as error:  # noqa: BLE001 - health must answer even if a probe fails
            components["dependencies"] = {
                "status": "degraded",
                "detail": f"Dependency status could not be read ({type(error).__name__}).",
            }
        components["conversation_memory"] = dict(runtime.memory)
    degraded = any(part.get("status") == "degraded" for part in components.values())
    payload = {
        "status": "degraded" if degraded else "ok",
        "service": "csci599-a2",
        "checked_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "started_at": started_at,
        "warmup": warmup,
        "components": components,
    }
    value: dict[str, Any] = redactor.value(payload)
    return value
