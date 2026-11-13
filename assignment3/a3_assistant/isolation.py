"""Isolation check: compare a Hermes configuration with the security baseline (T-SEC-07, T-SEC-17).

``check_config`` reads a parsed ``config.yaml`` (a plain mapping), ``check_cron_jobs`` reads
job definitions and ``check_environment`` reads the process environment. Each returns
findings; none raises, changes anything or stops a start. The start supervisor (M7) runs
``isolation_report`` and reports a failed check; what it then does is its own decision.

The check is strict on purpose. A key that Hermes would read leniently (a string "false",
a list written as a string) is still a finding here, because the baseline file writes one
exact form and a second accepted form is a second thing to get wrong. A missing key is a
finding wherever the Hermes default is the unsafe value.

Findings and reports hold key names and toolset names only, never a configuration value
that could be a secret. Source references are to the pinned Hermes v0.22.7 tree; see
``hermes_config`` for the lines. Standard library only.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from . import hermes_config

_MISSING: Any = object()
_UNSAFE_LABEL = re.compile(r"[^A-Za-z0-9_.-]")
_MAX_LABEL = 40

# Which of the four dangerous toolsets a composite, posture or legacy name brings in
# (toolsets.py:171-183 and :188-240, model_tools.py:179-188 in the pinned source).
# hermes-webhook is the one bundle without them (toolsets.py:39, :229).
_ALL_DANGEROUS = hermes_config.DANGEROUS_TOOLSETS
_BRINGS: dict[str, tuple[str, ...]] = {
    "debugging": ("terminal", "file"),
    "coding": _ALL_DANGEROUS,
    "terminal_tools": ("terminal",),
    "file_tools": ("file",),
    "hermes-webhook": (),
}

# Messaging platforms other than these are not part of the deployment. cli and cron are
# not gateway platforms, but naming them keeps a harmless block from becoming a finding.
_EXPECTED_PLATFORM_BLOCKS = frozenset({"telegram", "api_server", "cli", "cron"})

_EMAIL_PLATFORM_ENV = ("EMAIL_ADDRESS", "EMAIL_PASSWORD", "EMAIL_IMAP_HOST", "EMAIL_SMTP_HOST")
YOLO_ENV = "HERMES_YOLO_MODE"
BROKER_URL_ENV = "A3_BROKER_URL"
ACCESS_TOKEN_ENV = "A3_GOOGLE_ACCESS_TOKEN"


@dataclass(frozen=True)
class Finding:
    """One difference from the baseline: the configuration key and what is wrong with it."""

    key: str
    problem: str


def _label(value: Any) -> str:
    """A name that is safe to print: configuration text is not trusted to be a clean name."""
    text = value if isinstance(value, str) else type(value).__name__
    cleaned = _UNSAFE_LABEL.sub("?", text)
    return cleaned[:_MAX_LABEL] + ("..." if len(cleaned) > _MAX_LABEL else "")


def _get(config: Any, *path: str) -> Any:
    node = config
    for part in path:
        if not isinstance(node, Mapping) or part not in node:
            return _MISSING
        node = node[part]
    return node


def _is_forbidden(name: str) -> bool:
    # Any hermes-<platform> name is a bundle, also one derived for a plugin platform
    # (hermes_cli/tools_config.py:192-194), so the prefix is refused, not only the list.
    return name in hermes_config.FORBIDDEN_TOOLSETS or name.startswith("hermes-")


def _row_findings(key: str, row: Any, approved: tuple[str, ...]) -> list[Finding]:
    """Findings for one toolset list: a platform row or a per-job cron list."""
    findings: list[Finding] = []
    names: list[str] = []
    for entry in row:
        if not isinstance(entry, str):
            findings.append(Finding(key, "holds an entry that is not a toolset name"))
            continue
        names.append(entry)
        if entry == hermes_config.NO_MCP or entry in approved:
            continue
        if _is_forbidden(entry):
            findings.append(Finding(key, f"lists the forbidden toolset {_label(entry)}"))
        else:
            # Unknown names pass through as custom toolsets or MCP servers
            # (hermes_cli/tools_config.py:627-629), so an unlisted name is refused too.
            findings.append(
                Finding(key, f"lists {_label(entry)}, which is not approved for this platform")
            )
    if hermes_config.NO_MCP not in names:
        findings.append(
            Finding(
                key,
                f"lacks {hermes_config.NO_MCP}: every enabled MCP server would be added",
            )
        )
    return findings


def _check_platform_rows(config: Mapping[str, Any]) -> list[Finding]:
    findings: list[Finding] = []
    table = _get(config, "platform_toolsets")
    if table is not _MISSING and not isinstance(table, Mapping):
        findings.append(Finding("platform_toolsets", "is not a mapping of platform to list"))
        table = _MISSING
    for platform in hermes_config.PLATFORMS:
        key = f"platform_toolsets.{platform}"
        row = _get(table, platform)
        if not isinstance(row, list):
            findings.append(
                Finding(
                    key,
                    "is missing or not a list: Hermes falls back to the "
                    f"hermes-{platform.replace('_', '-')} bundle, which holds forbidden tools",
                )
            )
            continue
        findings.extend(_row_findings(key, row, hermes_config.approved_toolsets(platform)))
        if hermes_config.PLUGIN_TOOLSET not in row:
            findings.append(
                Finding(key, f"lacks the assistant toolset {hermes_config.PLUGIN_TOOLSET}")
            )
    if isinstance(table, Mapping):
        # A row for a platform outside the deployment still must not grant a forbidden
        # toolset: it would apply the moment that platform is switched on.
        for platform, row in table.items():
            if platform in hermes_config.PLATFORMS:
                continue
            key = f"platform_toolsets.{_label(platform)}"
            if isinstance(row, list):
                findings.extend(_row_findings(key, row, hermes_config.ALLOWED_TOOLSETS))
            else:
                findings.append(Finding(key, "is not a list"))
    return findings


def _check_disabled_toolsets(config: Mapping[str, Any]) -> list[Finding]:
    key = "agent.disabled_toolsets"
    value = _get(config, "agent", "disabled_toolsets")
    if not isinstance(value, list):
        return [
            Finding(
                key,
                "is missing or not a list: nothing removes the forbidden toolsets from a "
                "per-job cron list",
            )
        ]
    findings = [
        Finding(key, f"lacks the forbidden toolset {name}")
        for name in hermes_config.REQUIRED_DISABLED_TOOLSETS
        if name not in value
    ]
    if hermes_config.PLUGIN_TOOLSET in value:
        findings.append(
            Finding(key, f"removes the assistant toolset {hermes_config.PLUGIN_TOOLSET}")
        )
    return findings


def _check_approvals(config: Mapping[str, Any]) -> list[Finding]:
    findings: list[Finding] = []
    mode = _get(config, "approvals", "mode")
    if mode is _MISSING:
        findings.append(
            Finding("approvals.mode", "is missing: the Hermes default is smart, not manual")
        )
    elif mode != "manual":
        # False is what YAML 1.1 makes of a bare ``off``; Hermes reads it as off (yolo).
        yolo = mode is False or (isinstance(mode, str) and mode.strip().lower() == "off")
        detail = "switches approvals off (yolo)" if yolo else "is not manual"
        findings.append(Finding("approvals.mode", detail))
    for name in ("cron_mode", "unattended_mode", "single_query_mode"):
        value = _get(config, "approvals", name)
        if value is _MISSING:
            findings.append(Finding(f"approvals.{name}", "is missing: the baseline needs deny"))
        elif value != "deny":
            findings.append(Finding(f"approvals.{name}", "is not deny"))
    allowlist = _get(config, "command_allowlist")
    if allowlist is not _MISSING and allowlist:
        # Filled by an "always" answer to an approval prompt: a standing approval.
        findings.append(Finding("command_allowlist", "is not empty: it holds standing approvals"))
    return findings


def _require_false(config: Mapping[str, Any], path: tuple[str, ...], default: str) -> list[Finding]:
    key = ".".join(path)
    value = _get(config, *path)
    if value is _MISSING:
        return [Finding(key, f"is missing: the Hermes default is {default}")]
    if value is not False:
        return [Finding(key, "is not false")]
    return []


def _require_zero(config: Mapping[str, Any], path: tuple[str, ...]) -> list[Finding]:
    key = ".".join(path)
    value = _get(config, *path)
    if value is _MISSING:
        return [Finding(key, "is missing: the Hermes default is 10 turns")]
    # ``type(...) is int`` keeps False out: it equals 0 but is not what the baseline writes.
    if type(value) is not int or value != 0:
        return [Finding(key, "is not 0")]
    return []


def _check_background_work(config: Mapping[str, Any]) -> list[Finding]:
    """T-SEC-17: background review, memory and skill nudges, and the curator are off."""
    return [
        *_require_false(config, ("auxiliary", "background_review", "enabled"), "true"),
        *_require_zero(config, ("memory", "nudge_interval")),
        *_require_zero(config, ("skills", "creation_nudge_interval")),
        *_require_false(config, ("curator", "enabled"), "true"),
    ]


def _check_tool_surface(config: Mapping[str, Any]) -> list[Finding]:
    findings = [
        *_require_false(config, ("tools", "tool_search", "enabled"), "auto (on)"),
        *_require_false(config, ("tools", "connectors", "enabled"), "true"),
        *_require_false(
            config, ("platforms", "email", "enabled"), "on when the EMAIL_* variables are set"
        ),
    ]
    blocks = _get(config, "platforms")
    if isinstance(blocks, Mapping):
        for name, block in blocks.items():
            if name in _EXPECTED_PLATFORM_BLOCKS or name == "email":
                continue
            if _get(block, "enabled") not in (_MISSING, False):
                findings.append(
                    Finding(
                        f"platforms.{_label(name)}.enabled",
                        "switches on a platform that is not part of the deployment",
                    )
                )
    servers = _get(config, "mcp_servers")
    if servers is not _MISSING and servers:
        findings.append(Finding("mcp_servers", "is not empty: no MCP server is approved"))
    if _get(config, "cron", "allow_agent_scheduling") not in (_MISSING, False):
        findings.append(
            Finding("cron.allow_agent_scheduling", "lets a scheduled run create further jobs")
        )
    return findings


def _check_plugins(config: Mapping[str, Any]) -> list[Finding]:
    findings: list[Finding] = []
    disabled = _get(config, "plugins", "disabled")
    if isinstance(disabled, list) and hermes_config.PLUGIN_NAME in disabled:
        findings.append(
            Finding(
                "plugins.disabled",
                f"contains {hermes_config.PLUGIN_NAME}: its tools and its send and "
                "tool guards would not load",
            )
        )
    enabled = _get(config, "plugins", "enabled")
    if not isinstance(enabled, list) or hermes_config.PLUGIN_NAME not in enabled:
        findings.append(
            Finding(
                "plugins.enabled",
                f"does not list {hermes_config.PLUGIN_NAME}: plugins are opt-in, so its "
                "guards would not load",
            )
        )
    return findings


def check_config(config: Mapping[str, Any]) -> tuple[Finding, ...]:
    """Every difference between ``config`` and the security baseline. Empty means it conforms."""
    if not isinstance(config, Mapping):
        return (Finding("config", "is not a mapping: nothing could be checked"),)
    return (
        *_check_platform_rows(config),
        *_check_disabled_toolsets(config),
        *_check_plugins(config),
        *_check_approvals(config),
        *_check_background_work(config),
        *_check_tool_surface(config),
    )


def check_cron_jobs(jobs: Iterable[Mapping[str, Any]]) -> tuple[Finding, ...]:
    """Findings for per-job ``enabled_toolsets`` lists.

    A job that carries its own list skips the ``cron`` platform row
    (cron/scheduler.py:482-487 in the pinned source), so the list must pass the same test
    as the row. No list (the row applies) and an empty list (no toolset at all) are fine.
    """
    findings: list[Finding] = []
    approved = hermes_config.approved_toolsets("cron")
    for index, job in enumerate(jobs):
        if not isinstance(job, Mapping):
            findings.append(Finding(f"cron.jobs[{index}]", "is not a job definition"))
            continue
        ident = job.get("id") or job.get("name")
        name = _label(ident) if isinstance(ident, str) and ident else str(index)
        key = f"cron.jobs[{name}].enabled_toolsets"
        toolsets = job.get("enabled_toolsets")
        if toolsets is None:
            continue
        if not isinstance(toolsets, list):
            findings.append(Finding(key, "is not a list"))
        elif toolsets:
            findings.extend(_row_findings(key, toolsets, approved))
    return tuple(findings)


def _present(env: Mapping[str, str], name: str) -> bool:
    value = env.get(name)
    return isinstance(value, str) and bool(value.strip())


def check_environment(env: Mapping[str, str]) -> tuple[Finding, ...]:
    """Findings for environment variables that weaken the baseline. Values are never read out."""
    if not isinstance(env, Mapping):
        return (Finding("environment", "is not a mapping: nothing could be checked"),)
    findings: list[Finding] = []
    if _present(env, YOLO_ENV):
        # Any value is refused, also a "false" one: the variable has no place in a deployment.
        findings.append(Finding(YOLO_ENV, "is set: it can switch every approval off"))
    for name in _EMAIL_PLATFORM_ENV:
        if _present(env, name):
            findings.append(
                Finding(name, "is set: it belongs to the Hermes email platform, which can send")
            )
    if _present(env, ACCESS_TOKEN_ENV) and _present(env, BROKER_URL_ENV):
        findings.append(
            Finding(
                ACCESS_TOKEN_ENV,
                f"is set although {BROKER_URL_ENV} is set: the Google token must live with "
                "the broker, not in the agent process",
            )
        )
    return tuple(findings)


def dangerous_toolsets_present(config: Mapping[str, Any], platform: str) -> tuple[str, ...]:
    """Which of terminal, code_execution, file and browser ``config`` leaves on ``platform``.

    This is the number T-SEC-07 asks for (0 of 4 on each platform). It follows the reading of
    the pinned resolver recorded in ``hermes_config``: a missing row is the full bundle, a
    composite name brings its members, and ``agent.disabled_toolsets`` is subtracted last.
    Only a toolset disabled by its own name is subtracted, which can over-report and never
    under-reports.
    """
    row = _get(config, "platform_toolsets", platform)
    present: set[str] = set()
    if not isinstance(row, list):
        present.update(_ALL_DANGEROUS)
    else:
        for entry in row:
            if not isinstance(entry, str):
                continue
            if entry in _ALL_DANGEROUS:
                present.add(entry)
            elif entry in _BRINGS:
                present.update(_BRINGS[entry])
            elif entry == "hermes" or entry.startswith("hermes-"):
                present.update(_ALL_DANGEROUS)
    disabled = _get(config, "agent", "disabled_toolsets")
    if isinstance(disabled, list):
        present.difference_update(entry for entry in disabled if isinstance(entry, str))
    return tuple(name for name in _ALL_DANGEROUS if name in present)


def google_mode(env: Mapping[str, str]) -> str:
    """How the plugin reaches Google: ``broker``, ``direct_env_token`` or ``not_configured``.

    ``direct_env_token`` is the local development mode of ADR 0041: the token sits in the
    agent process. It is reported, not refused, so that local work keeps running.
    """
    if not isinstance(env, Mapping):
        return "not_configured"
    if _present(env, BROKER_URL_ENV):
        return "broker"
    if _present(env, ACCESS_TOKEN_ENV):
        return "direct_env_token"
    return "not_configured"


def _safe(check: str, run: Any) -> tuple[Finding, ...]:
    # A check that breaks must show up as a failed check, never as a passed one or a crash.
    try:
        return tuple(run())
    except Exception as exc:  # noqa: BLE001 - the report must be produced whatever happens
        return (Finding(check, f"could not be checked ({type(exc).__name__})"),)


def isolation_report(
    config: Mapping[str, Any],
    env: Mapping[str, str],
    jobs: Iterable[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """One JSON-ready report for the start supervisor. Names only, no values, never raises."""
    findings = (
        *_safe("config", lambda: check_config(config)),
        *_safe("environment", lambda: check_environment(env)),
        *_safe("cron.jobs", lambda: check_cron_jobs(jobs)),
    )
    rows: dict[str, list[str] | None] = {}
    dangerous: dict[str, list[str]] = {}
    mode = "unknown"
    try:
        for platform in hermes_config.PLATFORMS:
            row = _get(config, "platform_toolsets", platform)
            rows[platform] = [_label(entry) for entry in row] if isinstance(row, list) else None
            dangerous[platform] = list(dangerous_toolsets_present(config, platform))
        mode = google_mode(env)
    except Exception as exc:  # noqa: BLE001 - same rule as _safe: report, never raise
        findings = (*findings, Finding("report", f"could not be completed ({type(exc).__name__})"))
    return {
        "ok": not findings,
        "findings": [{"key": item.key, "problem": item.problem} for item in findings],
        "platform_toolsets": rows,
        "dangerous_toolsets_present": dangerous,
        "google_mode": mode,
    }
