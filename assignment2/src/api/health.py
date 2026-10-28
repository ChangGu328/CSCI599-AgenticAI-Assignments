"""The `/health` payload (REL-01, MCP-07; checks T-MCP-04 M5 part, T-REL-01).

`/health` always answers HTTP 200 while the process serves requests, with an
overall `status` of `ok` or `degraded` and one entry per dependency. It never
makes a network call: provider, index, metadata, and Tavily facts come from M4's
`dependency_status()`, which reads only local state, plus the app's own facts
(configuration, the graph runtime, conversation memory, the page files, and the
warm-up's checks of the index count and the metadata database). A warm-up check
that failed marks its component degraded. No value of any credential is reported,
only whether one is configured.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from src.api.limits import UsageLimits
from src.api.runtime import LoadedSettings, RuntimeHolder
from src.graph import dependency_status
from src.rag.store import read_only_copy
from src.telemetry.redaction import Redactor

PAGE_FILES: Final = ("index.html", "app.js", "styles.css")
# Warm-up results that check a component M4's dependency_status also reports.
WARMUP_CHECKS: Final = ("vector_index", "metadata_db")


def _present(path: Path) -> bool:
    try:
        return path.is_file()
    except OSError:  # an unreadable directory (ADR 0040 P13)
        return False


def _frontend(static_dir: Path) -> dict[str, Any]:
    missing = [name for name in PAGE_FILES if not _present(static_dir / name)]
    if missing:
        return {"status": "degraded", "missing": missing}
    return {"status": "ok", "files": list(PAGE_FILES)}


def _apply_warmup(components: dict[str, Any], warmup: dict[str, Any]) -> None:
    for name in WARMUP_CHECKS:
        result = warmup.get(name)
        part = components.get(name)
        if not isinstance(result, str) or not isinstance(part, dict):
            continue
        part["warmup_check"] = result
        if result.startswith("failed"):
            part["status"] = "degraded"


def _configuration(loaded: LoadedSettings) -> dict[str, Any]:
    """Every configuration problem is reported together (ADR 0039)."""
    part: dict[str, Any] = {"status": "ok"}
    notes: list[str] = []
    if loaded.defaults_only:
        notes.append(
            "The settings could not be read; every setting uses its default and no "
            "credential is configured."
        )
    elif loaded.rejected:
        notes.append("Some configured values were invalid and replaced by defaults.")
    if loaded.env_file_unreadable:
        notes.append("The .env file could not be read; only environment variables apply.")
    if loaded.rejected:
        part["rejected"] = loaded.rejected
    if loaded.env_file_unreadable:
        part["env_file_unreadable"] = True
    if notes:
        part["status"] = "degraded"
        part["detail"] = " ".join(notes)
    if not loaded.defaults_only:
        part["credentials"] = loaded.settings.credential_status()
    return part


def health_payload(
    loaded: LoadedSettings,
    holder: RuntimeHolder,
    *,
    started_at: str,
    warmup: dict[str, Any],
    redactor: Redactor,
    static_dir: Path | None = None,
    limits: UsageLimits | None = None,
) -> dict[str, Any]:
    components: dict[str, Any] = {"configuration": _configuration(loaded)}
    if limits is not None:
        # Degraded only while the daily spend ceiling is reached (ADR 0044).
        components["usage_limits"] = limits.status()
    if static_dir is not None:
        components["frontend"] = _frontend(static_dir)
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
        _apply_warmup(components, warmup)
        index = components.get("vector_index")
        if isinstance(index, dict):
            handle = runtime.deps.index
            if handle is not None and handle.detail:
                index["open_detail"] = handle.detail
            copy = read_only_copy(handle.path) if handle is not None else None
            if copy is not None:
                index["read_only_copy"] = True
                index["note"] = (
                    "The index directory is not writable, so a temporary copy is in use."
                )
        memory = dict(runtime.memory)
        if runtime.saver is not None:
            memory["sessions"] = runtime.saver.sessions
            memory["evicted"] = runtime.saver.evicted
        if runtime.store is not None:
            # The latest outcome of each kind of store call (no store is contacted).
            store = runtime.store.status()
            memory["store"] = store
            if store["status"] == "degraded":
                memory["status"] = "degraded"
                memory["note"] = (
                    "The latest conversation-store call failed ("
                    + ", ".join(store["failing"])
                    + "); turns answer without earlier turns while the store cannot be "
                    "read, and say so."
                )
        components["conversation_memory"] = memory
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
