"""Isolation check: compare a Hermes configuration with the security baseline.

For T-SEC-07, T-SEC-17 and the Hermes side of T-SEC-18 (no built-in mail path next to the
gated send tool), and since M6 for the keys the proactive jobs rely on (the scheduler
zone, T-PRO-06; ``cron.wrap_response: false``, T-PRO-10; and a hook time limit that leaves
a proactive run its time). ``check_config`` reads a parsed ``config.yaml`` (a plain
mapping),
``check_cron_jobs`` reads job definitions and ``check_environment`` reads the process
environment. Each returns findings; none raises, changes anything or stops a start. The
start supervisor (M7) runs ``isolation_report`` and reports a failed check; what it then
does is its own decision.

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
from zoneinfo import ZoneInfo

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

_EMAIL_PLATFORM = "email"
# The four places where Hermes reads a platform block, in the order it applies them
# (gateway/platform_activation.py:35-41 in the pinned source names all four). The first
# three are merged, the ``gateway.<platform>`` shorthand last, so it wins over
# ``platforms.<platform>`` (gateway/config_loader.py:139-173). The fourth is the root of
# the file, written here as the empty path: a ``<platform>:`` block there is looked up by
# name (:184-195) and its ``enabled`` key is written after the merge (:373, :378-380), so
# it wins over the other three.
_ROOT_SECTION: tuple[str, ...] = ()
_PLATFORM_SECTIONS: tuple[tuple[str, ...], ...] = (
    ("gateway", "platforms"),
    ("platforms",),
    ("gateway",),
    _ROOT_SECTION,
)
# Sections that hold other blocks beside platform blocks: there only a key that is a
# platform name is judged.
_MIXED_SECTIONS: frozenset[tuple[str, ...]] = frozenset({("gateway",), _ROOT_SECTION})
# Hermes skips this platform when it reads root-level blocks (config_loader.py:354-355), and
# it is no messaging platform: a root-level ``local`` block is left alone.
_LOCAL_PLATFORM = "local"
# The baseline writes this one key, and ``_check_tool_surface`` requires it to be false.
_REQUIRED_EMAIL_KEY = ("platforms", _EMAIL_PLATFORM)
# The two fields of a cron job that name where a result goes
# (cron/scheduler_delivery.py:863-871).
_DELIVER_FIELDS = ("deliver", "failure_deliver")
# The fields of a cron job that name a program to run (cron/jobs.py:1758-1763).
_SCRIPT_FIELDS = ("script", "monitor_script")
_PLATFORM_NAME = re.compile(r"[a-z][a-z0-9_-]{0,31}\Z")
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
                findings.extend(
                    _row_findings(
                        key, row, (*hermes_config.ALLOWED_TOOLSETS, hermes_config.MEMORY_TOOLSET)
                    )
                )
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
    findings.extend(_platform_block_findings(config))
    servers = _get(config, "mcp_servers")
    if servers is not _MISSING and servers:
        findings.append(Finding("mcp_servers", "is not empty: no MCP server is approved"))
    if _get(config, "cron", "allow_agent_scheduling") not in (_MISSING, False):
        findings.append(
            Finding("cron.allow_agent_scheduling", "lets a scheduled run create further jobs")
        )
    return findings


def _platform_block_findings(config: Mapping[str, Any]) -> list[Finding]:
    """Findings for platform blocks that switch on a platform outside the deployment.

    Hermes reads a block in four places (``_PLATFORM_SECTIONS``) and reads its key
    leniently: trimmed, lower-cased, and the manifest name of a bundled platform plugin
    stands for its platform (``hermes_config.platform_name``). Every spelling is judged by
    the platform it means. Under ``gateway`` and at the root of the file only a key that
    is a platform name is a platform block; the other blocks there (``gateway.streaming``,
    the root-level ``skills``) are left alone. An ``enabled`` key is a finding unless it
    is missing or exactly false; for the email platform a null value is a finding too. A
    root-level block is reported under ``<platform>.enabled``.
    """
    findings: list[Finding] = []
    for section in _PLATFORM_SECTIONS:
        blocks = _get(config, *section)
        if not isinstance(blocks, Mapping):
            continue
        mixed = section in _MIXED_SECTIONS
        for key, block in blocks.items():
            if (*section, key) == _REQUIRED_EMAIL_KEY:
                continue
            if mixed and (key == "platforms" or not isinstance(block, Mapping)):
                continue
            name = hermes_config.platform_name(key)
            if mixed and name not in hermes_config.HERMES_PLATFORM_NAMES:
                continue
            if name in _EXPECTED_PLATFORM_BLOCKS:
                continue
            if section == _ROOT_SECTION and name == _LOCAL_PLATFORM:
                continue
            enabled = _get(block, "enabled")
            where = ".".join((*section, _label(key), "enabled"))
            if name == _EMAIL_PLATFORM:
                if enabled is not _MISSING and enabled is not False:
                    findings.append(
                        Finding(
                            where,
                            "is not false: this block can switch the Hermes email platform on",
                        )
                    )
            elif enabled not in (_MISSING, False):
                findings.append(
                    Finding(where, "switches on a platform that is not part of the deployment")
                )
    return findings


def _check_mail_paths(config: Mapping[str, Any]) -> list[Finding]:
    """T-SEC-18: the built-in mail paths of Hermes that only these keys close.

    The other paths are checked where their key already is: the platform blocks, the
    connectors, the MCP servers, the plugin list and the toolset rows.
    """
    findings: list[Finding] = []
    disabled = _get(config, "skills", "disabled")
    if not isinstance(disabled, list):
        findings.append(
            Finding(
                "skills.disabled",
                "is missing or not a list: the bundled mail skills stay in the skill list",
            )
        )
    else:
        findings.extend(
            Finding("skills.disabled", f"lacks the mail skill {name}")
            for name in hermes_config.DISABLED_SKILLS
            if name not in disabled
        )
    relay = _get(config, "gateway", "relay_url")
    if relay is not _MISSING and relay not in (None, ""):
        # gateway/relay/__init__.py:148 in the pinned source: the address alone switches
        # the relay on, and cron delivery through a relay skips the enabled flag of the
        # platform it fronts (cron/scheduler_delivery.py:1202-1210).
        findings.append(
            Finding(
                "gateway.relay_url",
                "is set: a relay fronts other platforms and is not part of the deployment",
            )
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
    if isinstance(enabled, list):
        # The toolset of an enabled plugin is on by default on every platform, also beside
        # an explicit row (hermes_cli/tools_config.py:520-527 in the pinned source).
        for entry in enabled:
            if isinstance(entry, str) and entry in hermes_config.APPROVED_PLUGINS:
                continue
            findings.append(
                Finding(
                    "plugins.enabled",
                    f"lists {_label(entry)}, which is not an approved plugin: its tools "
                    "would be on by default on every platform",
                )
            )
    return findings


def _known_zone(name: str) -> bool:
    try:
        ZoneInfo(name)
    except Exception:  # an unknown or malformed key, or no zone database at all
        return False
    return True


def _check_proactive_keys(config: Mapping[str, Any]) -> list[Finding]:
    """M6: the scheduler zone is written out (T-PRO-06), cron replies are delivered without
    the Hermes header and footer, so that they equal the ledger text (T-PRO-10), and the
    hook time limit leaves a proactive run its time (``_check_hook_timeout``)."""
    findings: list[Finding] = []
    zone = _get(config, "timezone")
    if zone is _MISSING:
        findings.append(
            Finding("timezone", "is missing: the Hermes default is the server's local time")
        )
    elif not isinstance(zone, str) or not zone.strip():
        findings.append(Finding("timezone", "is not the name of a time zone"))
    elif not _known_zone(zone.strip()):
        findings.append(Finding("timezone", "is not a known IANA time zone"))
    findings.extend(_require_false(config, ("cron", "wrap_response"), "true"))
    findings.extend(_check_hook_timeout(config))
    return findings


def _check_hook_timeout(config: Mapping[str, Any]) -> list[Finding]:
    """M6: ``plugins.hook_callback_timeout`` leaves a proactive run its time. Hermes reads the
    value with ``float()`` and keeps its default of 30 seconds for a missing, unreadable or
    negative value; 0 means no cap (hermes_cli/plugins.py:1049-1073). A cap above 0 and below
    ``hermes_config.HOOK_CALLBACK_TIMEOUT_SECONDS`` would abandon the ``pre_llm_call`` hook of
    a proactive run, and the cron turn would go to a model (T-PRO-06)."""
    value = _get(config, "plugins", "hook_callback_timeout")
    if value is _MISSING or value is None:
        return []
    try:
        seconds = float(value)
    except (TypeError, ValueError, OverflowError):
        return []
    if 0 < seconds < hermes_config.HOOK_CALLBACK_TIMEOUT_SECONDS:
        return [
            Finding(
                "plugins.hook_callback_timeout",
                f"is below {hermes_config.HOOK_CALLBACK_TIMEOUT_SECONDS} seconds: Hermes would "
                "abandon the hook of a proactive run and hand the cron turn to a model",
            )
        ]
    return []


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
        *_check_mail_paths(config),
        *_check_proactive_keys(config),
    )


def _deliver_targets(value: Any) -> list[str] | None:
    """The targets a deliver value names, or None when it is not text or a list of text."""
    if isinstance(value, str):
        parts = [value]
    elif isinstance(value, (list, tuple)) and all(isinstance(item, str) for item in value):
        parts = list(value)
    else:
        return None
    return [piece.strip() for part in parts for piece in part.split(",") if piece.strip()]


def _deliver_findings(job: Mapping[str, Any], name: str) -> list[Finding]:
    """Findings for where one cron job sends its result (T-SEC-18).

    Allowed: nothing, ``local``, ``origin``, ``telegram`` and ``telegram:<chat>``, in the
    exact spelling the baseline writes. A finding names a platform only when the target
    starts with a plain platform name; an address or a chat id is never repeated.
    """
    findings: list[Finding] = []
    uses_origin = False
    for field in _DELIVER_FIELDS:
        key = f"cron.jobs[{name}].{field}"
        value = job.get(field)
        if value is None or value == "":
            continue
        targets = _deliver_targets(value)
        if targets is None:
            findings.append(Finding(key, "is not a delivery target or a list of them"))
            continue
        for target in targets:
            platform = target.split(":", 1)[0]
            if target in hermes_config.ALLOWED_DELIVER_WORDS:
                uses_origin = uses_origin or target == "origin"
            elif platform in hermes_config.ALLOWED_DELIVER_PLATFORMS:
                continue
            elif platform == _EMAIL_PLATFORM:
                findings.append(Finding(key, "delivers by mail through the Hermes email platform"))
            elif _PLATFORM_NAME.match(platform):
                findings.append(
                    Finding(key, f"names the delivery target {platform}, which is not approved")
                )
            else:
                findings.append(Finding(key, "names a delivery target that is not approved"))
    origin = job.get("origin")
    created_on = origin.get("platform") if isinstance(origin, Mapping) else None
    if uses_origin and isinstance(created_on, str) and created_on:
        # ``origin`` goes back to the platform the job was created on.
        if created_on.lower() not in hermes_config.PLATFORMS:
            findings.append(
                Finding(
                    f"cron.jobs[{name}].origin",
                    "is a platform outside the deployment, and the job delivers to its origin",
                )
            )
    return findings


def _script_findings(job: Mapping[str, Any], name: str) -> list[Finding]:
    """Findings for a cron job that runs a program instead of, or before, the agent.

    ``script`` and ``monitor_script`` name a program under the Hermes home; it runs
    without any toolset row. With ``no_agent`` its output is delivered as it is, without
    the agent and the guards of the plugin (cron/jobs.py:1842-1848 in the pinned source).
    Only a script named in ``hermes_config.APPROVED_CRON_SCRIPTS`` passes. The name of the
    script is never repeated.
    """
    findings: list[Finding] = []
    approved = True
    named = False
    for field in _SCRIPT_FIELDS:
        value = job.get(field)
        if value is None or value == "":
            continue
        named = True
        if not isinstance(value, str) or value not in hermes_config.APPROVED_CRON_SCRIPTS:
            approved = False
            findings.append(
                Finding(
                    f"cron.jobs[{name}].{field}",
                    "runs a program outside the toolset rows, and it is not an approved script",
                )
            )
    if job.get("no_agent") not in (None, False) and not (named and approved):
        findings.append(
            Finding(
                f"cron.jobs[{name}].no_agent",
                "delivers the output of a program without the agent and its guards",
            )
        )
    return findings


def check_cron_jobs(jobs: Iterable[Mapping[str, Any]]) -> tuple[Finding, ...]:
    """Findings for per-job ``enabled_toolsets`` lists, delivery targets and scripts.

    A job that carries its own list skips the ``cron`` platform row
    (cron/scheduler.py:482-487 in the pinned source), so the list must pass the same test
    as the row. No list (the row applies) and an empty list (no toolset at all) are fine.
    A delivery target must be one the baseline allows (``_deliver_findings``), and a job
    may not run a script that is not approved (``_script_findings``).
    """
    findings: list[Finding] = []
    approved = hermes_config.approved_toolsets("cron")
    for index, job in enumerate(jobs):
        if not isinstance(job, Mapping):
            findings.append(Finding(f"cron.jobs[{index}]", "is not a job definition"))
            continue
        ident = job.get("id") or job.get("name")
        name = _label(ident) if isinstance(ident, str) and ident else str(index)
        findings.extend(_deliver_findings(job, name))
        findings.extend(_script_findings(job, name))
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
    for name in hermes_config.EMAIL_PLATFORM_ENV:
        if _present(env, name):
            findings.append(
                Finding(name, "is set: it belongs to the Hermes email platform, which can send")
            )
    relay = sorted(
        name
        for name in env
        if isinstance(name, str) and name.startswith(hermes_config.RELAY_ENV_PREFIX)
    )
    for name in relay:
        if _present(env, name):
            findings.append(
                Finding(
                    _label(name),
                    "is set: it belongs to the Hermes relay, which fronts other platforms "
                    "and is not part of the deployment",
                )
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
