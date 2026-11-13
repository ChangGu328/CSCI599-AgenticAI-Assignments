"""Security baseline for the Hermes configuration (T-SEC-07, T-SEC-17, ADR 0043).

This module owns the security-relevant keys of ``config.yaml``, not the whole file: the
model, provider, memory and deployment keys belong to other milestones. ``security_baseline``
returns the required keys, ``render_yaml`` writes them to
``deploy/hermes/security-baseline.yaml``, and ``isolation.check_config`` compares a real
configuration with them.

Every toolset name, tool name and configuration key below was read in the pinned Hermes
source (tag v0.22.7, commit b200f5bc). Paths in the comments are relative to that source
tree. They were read, not run: the deployed startup report repeats the check on the real
configuration. Standard library only.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any

# Platform keys of ``platform_toolsets`` (hermes_cli/platforms.py:15-35). These four are the
# only surfaces the assistant runs on.
PLATFORMS: tuple[str, ...] = ("cli", "api_server", "telegram", "cron")

# The plugin toolset. Equal to ``manifest.TOOLSET``; kept literal so that this module can be
# imported by a start supervisor without loading the tool modules. A test pins the equality.
PLUGIN_TOOLSET = "a3_assistant"
PLUGIN_NAME = "a3_assistant"

# Sentinel entry of a platform row or a per-job cron list that switches every MCP server off
# for it (hermes_cli/tools_config.py:746-747, cron/scheduler.py:443-444). Without it every
# globally enabled MCP server is added to an explicit row (tools_config.py:751-752).
NO_MCP = "no_mcp"

# The only toolsets a platform row may name. Built-in names from toolsets.py: memory :126,
# todo :125, skills :100-104, clarify :151, session_search :128.
ALLOWED_TOOLSETS: tuple[str, ...] = (
    PLUGIN_TOOLSET,
    "memory",
    "todo",
    "skills",
    "clarify",
    "session_search",
)

# ``clarify`` waits for an answer from a person. A cron run has nobody to answer and Hermes
# removes the toolset there anyway (cron/scheduler.py:423-427). The API server bundle of
# Hermes leaves it out for the same reason (toolsets.py:193-197), so the row does too.
_NO_CLARIFY_PLATFORMS: frozenset[str] = frozenset({"api_server", "cron"})

# Toolsets that must never be enabled. A platform row is an allowlist, so a name that is
# neither here nor in ALLOWED_TOOLSETS is refused as well; this list exists to name the
# dangerous ones and to give the checker a precise message.
#   toolsets.py: web :73, search :74, computer_use :93-98, terminal :99, browser :109-113,
#   file :119-123, connections :129, catalog :146-150, code_execution :152, delegation :153,
#   debugging :171 (terminal + web + file), safe :172 (includes web), coding :178-183 (posture
#   with terminal, file, web, browser, execute_code and delegate_task).
_FORBIDDEN_BASE_TOOLSETS: tuple[str, ...] = (
    "terminal",
    "code_execution",
    "file",
    "browser",
    "delegation",
    "computer_use",
    "web",
    "search",
    "connections",
    "catalog",
    "debugging",
    "safe",
    "coding",
)

# Composite bundles: each one re-lists the core tools, terminal and file access included
# (toolsets.py:11-36 for the core list, :188-240 for the bundles). A platform whose row is
# missing falls back to its bundle (hermes_cli/tools_config.py:579-581).
_FORBIDDEN_COMPOSITE_TOOLSETS: tuple[str, ...] = (
    "hermes-acp",
    "hermes-api-server",
    "hermes-cli",
    "hermes-cron",
    "hermes-telegram",
    "hermes-discord",
    "hermes-whatsapp",
    "hermes-slack",
    "hermes-signal",
    "hermes-bluebubbles",
    "hermes-email",
    "hermes-mattermost",
    "hermes-matrix",
    "hermes-dingtalk",
    "hermes-feishu",
    "hermes-weixin",
    "hermes-qqbot",
    "hermes-wecom",
    "hermes-wecom-callback",
    "hermes-yuanbao",
    "hermes-sms",
    "hermes-webhook",
    "hermes-gateway",
)

# Old spellings that Hermes still expands: "hermes" becomes hermes-cli plus hermes-api-server
# (hermes_cli/tools_config.py:592-594); the "*_tools" names map to tools in
# model_tools.py:179-188.
_FORBIDDEN_LEGACY_TOOLSETS: tuple[str, ...] = (
    "hermes",
    "web_tools",
    "terminal_tools",
    "file_tools",
)

FORBIDDEN_TOOLSETS: tuple[str, ...] = (
    _FORBIDDEN_BASE_TOOLSETS + _FORBIDDEN_COMPOSITE_TOOLSETS + _FORBIDDEN_LEGACY_TOOLSETS
)

# The four toolsets that T-SEC-07 names literally: terminal, code execution, file, browser.
DANGEROUS_TOOLSETS: tuple[str, ...] = ("terminal", "code_execution", "file", "browser")

# ``agent.disabled_toolsets`` is subtracted last, tool by tool, on every path, a per-job cron
# list included (hermes_cli/tools_config.py:636-642, cron/scheduler.py:428-436,
# model_tools.py:300-328). Composite and posture names are left out on purpose: Hermes strips
# only their non-core delta (model_tools.py:307-310), so listing them would add nothing.
REQUIRED_DISABLED_TOOLSETS: tuple[str, ...] = (
    "terminal",
    "code_execution",
    "file",
    "browser",
    "delegation",
    "computer_use",
    "web",
    "connections",
)

# Tool names of the forbidden toolsets. The plugin hook refuses them by name on every
# platform, so that a per-job cron list or a default cannot bring one back. Each name is the
# ``name=`` of a registry call in the pinned source:
FORBIDDEN_TOOLS: tuple[str, ...] = (
    "terminal",  # tools/terminal_tool.py:1748
    "process_manage",  # tools/process_registry.py:2747
    "execute_code",  # tools/code_execution_tool.py:969
    "read_file",  # tools/file_tools.py:1410
    "write_file",  # tools/file_tools.py:1411
    "patch",  # tools/file_tools.py:1434
    "search_files",  # tools/file_tools.py:1435
    "browser_exec",  # tools/browser_use_cli.py:1036
    "browser_cdp",  # tools/browser_cdp_tool.py:500
    "browser_dialog",  # tools/browser_dialog_tool.py:97
    "browser_vault",  # tools/browser_vault_tool.py:706
    "delegate_task",  # tools/delegate_tool.py:921
    "computer_use",  # tools/computer_use_tool.py:14
    "web_search",  # tools/web_tools.py:560
    "web_extract",  # tools/web_tools.py:566
    "manage_connections",  # tools/connectors/tool.py:154
    "manage_catalog",  # tools/connectors/tool.py:172
)


def approved_toolsets(platform: str) -> tuple[str, ...]:
    """The toolsets a row for ``platform`` may name, without the MCP sentinel."""
    if platform in _NO_CLARIFY_PLATFORMS:
        return tuple(name for name in ALLOWED_TOOLSETS if name != "clarify")
    return ALLOWED_TOOLSETS


def platform_row(platform: str) -> list[str]:
    """The baseline row for ``platform``: the approved toolsets, then the MCP sentinel."""
    return [*approved_toolsets(platform), NO_MCP]


def security_baseline() -> dict[str, Any]:
    """The security-relevant keys of ``config.yaml`` and the values they must have.

    A fresh structure on every call, so a caller may change its copy.
    """
    return {
        # An explicit list is an allowlist; a missing row means the full hermes-<platform>
        # bundle (hermes_cli/tools_config.py:571-581). The plugin toolset is listed by name,
        # so the row does not depend on the default-on rule for plugin toolsets
        # (tools_config.py:520-527) or on ``known_plugin_toolsets``.
        "platform_toolsets": {platform: platform_row(platform) for platform in PLATFORMS},
        "agent": {"disabled_toolsets": list(REQUIRED_DISABLED_TOOLSETS)},
        # Plugins are opt-in (hermes_cli/plugins_discovery.py:122-128). Without this entry the
        # plugin does not load, and its hooks are the second layer of every rule here.
        "plugins": {"enabled": [PLUGIN_NAME]},
        # hermes_cli/config_defaults.py:1652-1668. The default mode is "smart" (a model
        # approves low-risk commands); "off" equals --yolo (:1644). The three binary modes
        # are read as approve or deny (tools/approval_context.py:347-354).
        "approvals": {
            "mode": "manual",
            "cron_mode": "deny",
            "unattended_mode": "deny",
            "single_query_mode": "deny",
        },
        # Default True (config_defaults.py:798); read fail-open in
        # agent/background_review.py:228-246.
        "auxiliary": {"background_review": {"enabled": False}},
        # Default 10 (config_defaults.py:1309, agent/agent_init.py:1244); fires only when > 0.
        "memory": {"nudge_interval": 0},
        # Code default 10 (agent/agent_init.py:1286-1288); absent from config_defaults.py.
        "skills": {"creation_nudge_interval": 0},
        # Default True (config_defaults.py:1485-1486, agent/curator.py:106-107).
        "curator": {"enabled": False},
        "tools": {
            # Default "auto" (config_defaults.py:1976-1983). False is read as "off"
            # (tools/tool_search.py:88-94): no bridge tool can call a tool by another name.
            "tool_search": {"enabled": False},
            # Default True (config_defaults.py:2015, tools/connectors/gateway/config.py:35-41).
            "connectors": {"enabled": False},
        },
        # An explicit ``enabled: false`` wins over the four EMAIL_* variables that would
        # otherwise switch the IMAP and SMTP platform on (gateway/config_loader.py:152-170,
        # gateway/config_env.py:93-118).
        "platforms": {"email": {"enabled": False}},
    }


# --- YAML rendering ---------------------------------------------------------------------

_HEADER = (
    "# GENERATED FILE - do not edit by hand.",
    "# Source: a3_assistant/hermes_config.py, security_baseline(), rendered by render_yaml().",
    "# Regenerate from the assignment directory with:",
    '#   python3 -c "from a3_assistant import hermes_config as h;'
    " print(h.render_yaml(h.security_baseline()), end='')\" > deploy/hermes/security-baseline.yaml",
    "# These are the security keys of the Hermes config.yaml (Hermes Agent v0.22.7), not the",
    "# whole file. a3_assistant/isolation.py checks a real configuration against them.",
)

_PLAIN = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*\Z")
# Plain words that YAML 1.1 reads as a boolean or null: they must be quoted to stay strings.
_YAML_RESERVED = frozenset(
    {"y", "n", "yes", "no", "on", "off", "true", "false", "null", "none", "nan", "inf"}
)
_INDENT = "  "


def _scalar(value: Any) -> str:
    # bool is tested before int: True is an int in Python and must not be written as 1.
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        if _PLAIN.match(value) and value.lower() not in _YAML_RESERVED:
            return value
        # A JSON string is a valid YAML double-quoted scalar, and ensure_ascii keeps the
        # file ASCII whatever the input.
        return json.dumps(value, ensure_ascii=True)
    raise TypeError(f"render_yaml cannot write a value of type {type(value).__name__}")


def _key(key: Any) -> str:
    if not isinstance(key, str):
        raise TypeError("render_yaml needs string keys")
    return _scalar(key)


def _emit(value: Any, depth: int, lines: list[str]) -> None:
    pad = _INDENT * depth
    if isinstance(value, Mapping):
        for key, item in value.items():
            if isinstance(item, (Mapping, list, tuple)):
                if item:
                    lines.append(f"{pad}{_key(key)}:")
                    _emit(item, depth + 1, lines)
                else:
                    empty = "{}" if isinstance(item, Mapping) else "[]"
                    lines.append(f"{pad}{_key(key)}: {empty}")
            else:
                lines.append(f"{pad}{_key(key)}: {_scalar(item)}")
        return
    for item in value:
        if isinstance(item, (Mapping, list, tuple)):
            if item:
                lines.append(f"{pad}-")
                _emit(item, depth + 1, lines)
            else:
                lines.append(f"{pad}- " + ("{}" if isinstance(item, Mapping) else "[]"))
        else:
            lines.append(f"{pad}- {_scalar(item)}")


def render_yaml(data: Mapping[str, Any]) -> str:
    """Render ``data`` as block-style YAML 1.1 with a header that marks the file as generated.

    Deterministic: keys keep the order of the mapping. Only mappings with string keys, lists,
    strings, integers and booleans are accepted; anything else raises ``TypeError``, because
    a value this emitter cannot write exactly must not reach a security file.
    """
    if not isinstance(data, Mapping):
        raise TypeError("render_yaml needs a mapping at the top level")
    lines = list(_HEADER)
    if data:
        _emit(data, 0, lines)
    else:
        lines.append("{}")
    return "\n".join(lines) + "\n"
