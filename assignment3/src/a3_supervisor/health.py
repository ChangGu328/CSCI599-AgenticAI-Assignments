"""``/health`` content: one entry per dependency, from what the supervisor observed.

The dependency names follow the fault matrix (TEST_PLAN.md Section 12): ``local_model``
(F01), ``tailscale`` (F02), ``cloud_signin`` (F03), ``cloud_model`` (F04, F05),
``cloud_fallback`` (F06), ``google`` (F07), ``telegram`` (F08), ``bucket`` (F09),
``snapshot`` (F10) and ``secrets`` (F11), plus the processes, the scheduler, chat and the
restart switch. Each entry has ``status`` (``ok`` or a word that names the problem) and
details without any value of a secret. Pure functions over a plain mapping.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

OK = "ok"
STARTING = "starting"
# States that are not failures: nothing is logged when a dependency enters one.
NOT_FAILURES = frozenset({OK, STARTING})
# A helper this young that does not answer yet is starting, not failed.
START_GRACE_SECONDS = 20.0
FAULT_DEPENDENCIES: tuple[str, ...] = (
    "local_model",
    "tailscale",
    "cloud_signin",
    "cloud_model",
    "cloud_fallback",
    "google",
    "telegram",
    "bucket",
    "snapshot",
    "secrets",
)
# Secrets whose absence is a fault of the secrets entry itself. The owner settings and
# the NVIDIA key are not in it (ADR 0071 point 2).
REQUIRED_SECRETS: tuple[str, ...] = (
    "api_server_key",
    "operator_key",
    "telegram_bot_token",
    "tavily_api_key",
    "google_oauth_client",
    "google_token",
    "chatgpt_auth",
    "tailscale_authkey",
)


def _get(data: Any, *path: str) -> Any:
    node = data
    for part in path:
        if not isinstance(node, Mapping):
            return None
        node = node.get(part)
    return node


def _entry(status: str, **detail: Any) -> dict[str, Any]:
    return {"status": status, **{k: v for k, v in detail.items() if v is not None}}


def _young(obs: Mapping[str, Any], child: str) -> bool:
    """True while ``child`` is running and younger than the start grace."""
    info = _get(obs, "children", child)
    if not isinstance(info, Mapping) or info.get("state") != "running":
        return False
    uptime = info.get("uptimeSeconds")
    return isinstance(uptime, (int, float)) and uptime < START_GRACE_SECONDS


def local_model(obs: Mapping[str, Any]) -> dict[str, Any]:
    router = obs.get("router")
    available = _get(router, "local", "available")
    if available is True:
        return _entry(OK, since=_get(router, "local", "lastChangeTs"))
    if available is False:
        if _get(router, "local", "lastChangeCause") == "startup":
            return _entry(STARTING, reason="the first probes of the local model are running")
        return _entry(
            "down",
            since=_get(router, "local", "lastChangeTs"),
            cause=_get(router, "local", "lastChangeCause"),
            routing="local-preferred turns go to the cloud model",
        )
    if _young(obs, "router"):
        return _entry(STARTING)
    return _entry("unknown", reason="router not answering")


def tailscale(obs: Mapping[str, Any]) -> dict[str, Any]:
    ts = obs.get("tailscale") or {}
    daemon = _get(obs, "children", "tailscaled", "state")
    up = ts.get("up")
    if up == "no_key":
        return _entry("no_auth_key", daemon=daemon)
    if up == "auth_failed":
        return _entry("auth_failed", daemon=daemon, retries=ts.get("attempts"))
    if daemon in ("failed", "restarting", "not_started"):
        return _entry("daemon_down", daemon=daemon)
    backend = ts.get("backend")
    if up == "ok" and backend == "Running":
        return _entry(OK, node=ts.get("selfName"), laptopOnline=ts.get("laptopOnline"))
    if up in (None, "pending"):
        return _entry(STARTING, daemon=daemon)
    return _entry("degraded", backend=backend, daemon=daemon)


def cloud_signin(obs: Mapping[str, Any]) -> dict[str, Any]:
    state = obs.get("auth_state")
    rejected = _get(obs, "router_events", "cloud_auth_rejected")
    if state == "present" and not rejected:
        return _entry(OK, seed=obs.get("auth_seed"))
    if state == "present":
        return _entry("rejected", detail="the cloud model refused the sign-in")
    return _entry(state or "missing", seed=obs.get("auth_seed"))


def cloud_model(obs: Mapping[str, Any]) -> dict[str, Any]:
    router = obs.get("router")
    if router is None:
        if _young(obs, "router") or _get(obs, "children", "router") is None:
            return _entry(STARTING)
        return _entry("unknown", reason="router not answering")
    if _get(router, "simulate429", "on"):
        return _entry("rate_limited", simulated=True)
    if _get(router, "cloud", "cooldownActive"):
        return _entry(
            "rate_limited",
            cooldownRemainingSeconds=_get(router, "cloud", "cooldownRemainingSeconds"),
        )
    events = obs.get("router_events") or {}
    if events.get("failing"):
        return _entry("failing", failoversRecent=events.get("failing"))
    return _entry(OK)


def cloud_fallback(_obs: Mapping[str, Any]) -> dict[str, Any]:
    return _entry("not_built", detail="the NVIDIA NIM second cloud model is not built")


def google(obs: Mapping[str, Any]) -> dict[str, Any]:
    secrets = obs.get("secrets") or {}
    if secrets.get("google_token") != "ok" or secrets.get("google_oauth_client") != "ok":
        return _entry(
            "reauthorization_needed",
            token=secrets.get("google_token"),
            client=secrets.get("google_oauth_client"),
        )
    broker = _get(obs, "children", "broker", "state")
    if broker == "running" and obs.get("broker_ok") is not True and _young(obs, "broker"):
        return _entry(STARTING)
    if broker != "running" or obs.get("broker_ok") is not True:
        return _entry("broker_down", broker=broker)
    return _entry(OK, tokenCreated=obs.get("google_token_created"))


def telegram(obs: Mapping[str, Any]) -> dict[str, Any]:
    if (obs.get("secrets") or {}).get("telegram_bot_token") != "ok":
        return _entry("not_configured")
    state = _get(obs, "hermes_detail", "platforms", "telegram", "state")
    if state is None:
        if _young(obs, "gateway") or _get(obs, "children", "gateway") is None:
            return _entry(STARTING)
        if obs.get("hermes_detail") is None:
            return _entry("unknown", reason="gateway detail not readable")
        return _entry("not_connected")
    if str(state).lower() in ("connected", "running", "ok"):
        return _entry(OK)
    return _entry("degraded", state=str(state)[:40])


def bucket(obs: Mapping[str, Any]) -> dict[str, Any]:
    record = obs.get("restore") or {}
    sync = obs.get("sync_status")
    if record.get("reason") == "no_bucket" or (sync and sync.get("bucket_configured") is False):
        return _entry("not_configured")
    if sync is None:
        if _young(obs, "sync") or _get(obs, "children", "sync") is None:
            return _entry(STARTING)
        return _entry("sync_daemon_down", daemon=_get(obs, "children", "sync", "state"))
    if sync.get("blocked"):
        return _entry("snapshot_blocked", reason=sync.get("blocked_reason"))
    if (sync.get("queued") or 0) > 0:
        return _entry("unavailable", queuedFailures=sync.get("queued"))
    if record.get("reason") == "bucket_unavailable" and not sync.get("snapshots"):
        return _entry("unavailable", restore="no snapshot restored")
    return _entry(OK, lastSnapshot=sync.get("snapshot_id"), snapshots=sync.get("snapshots"))


def snapshot(obs: Mapping[str, Any]) -> dict[str, Any]:
    record = obs.get("restore") or {}
    # Snapshots the restore passed over: the record lists the rejected ones, the restore
    # log line also those without a manifest.
    rejected = sorted({*(record.get("rejected") or []), *(obs.get("restore_skipped") or [])})
    if record.get("outcome") == "restored":
        if rejected:
            return _entry(
                "skipped_incomplete",
                restored=record.get("snapshot_id"),
                skipped=len(rejected),
            )
        return _entry(OK, restored=record.get("snapshot_id"))
    reason = record.get("reason")
    if reason == "no_snapshot_found":
        return _entry(OK, restored=None, detail="first boot: no snapshot yet")
    if reason == "no_complete_snapshot":
        return _entry("no_complete_snapshot", skipped=len(rejected))
    if not record:
        return _entry("unknown", reason="no restore record")
    return _entry("not_restored", reason=reason)


def secrets_entry(obs: Mapping[str, Any]) -> dict[str, Any]:
    states = obs.get("secrets") or {}
    missing = sorted(role for role in REQUIRED_SECRETS if states.get(role) != "ok")
    if not states:
        return _entry(STARTING)
    if missing:
        return _entry("missing", roles=missing)
    return _entry(OK)


def chat(obs: Mapping[str, Any]) -> dict[str, Any]:
    if (obs.get("secrets") or {}).get("api_server_key") != "ok" or not obs.get("api_key_usable"):
        return {"available": False, "reason": "the API server key is not configured"}
    if obs.get("hermes") is None:
        return {"available": False, "reason": "the agent is starting or not answering"}
    return {"available": True}


def dependencies(obs: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        "local_model": local_model(obs),
        "tailscale": tailscale(obs),
        "cloud_signin": cloud_signin(obs),
        "cloud_model": cloud_model(obs),
        "cloud_fallback": cloud_fallback(obs),
        "google": google(obs),
        "telegram": telegram(obs),
        "bucket": bucket(obs),
        "snapshot": snapshot(obs),
        "secrets": secrets_entry(obs),
    }


def failing(entries: Mapping[str, Mapping[str, Any]]) -> list[str]:
    return sorted(name for name, entry in entries.items() if entry.get("status") != OK)
