"""Security baseline for the Hermes configuration (T-SEC-07, T-SEC-17, T-SEC-18, ADR 0043).

This module owns the security-relevant keys of ``config.yaml``, and since M6 the three keys
that the proactive jobs rely on (``timezone``, ``cron.wrap_response`` and
``plugins.hook_callback_timeout``), not the whole file: the model, provider, memory and
deployment keys belong to other milestones. ``security_baseline`` returns the required
keys, ``render_yaml`` writes them to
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
# The memory source plugin (ADR 0051), approved for the deployment by ADR 0071 point 3. Its
# one tool, ``memory_sources``, only reads. Kept literal like the names above.
MEMORY_PLUGIN = "a3_memory"
MEMORY_TOOLSET = "a3_memory"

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

# --- Mail paths of Hermes itself (T-SEC-18, M4 clause) ------------------------------------
#
# The ways the pinned Hermes could send or auto-answer mail that were found by reading the
# source, and what closes each. This is a list of what was found, not a proof that nothing
# else exists. The assistant's own send path is the gated tool of the plugin (ADR 0040);
# none of the paths below may exist next to it on api_server, telegram or cron.
#
# 1. The email platform: IMAP polling in, SMTP out, one answer per accepted mail
#    (plugins/platforms/email/adapter.py:1-2, :854, registered at :1013-1029). Closed by
#    ``platforms.email.enabled: false`` and by the absence of the EMAIL_* variables.
#    Hermes reads a platform block in four places (gateway/platform_activation.py:35-41
#    names them). Three are merged, the later one winning: ``gateway.platforms``,
#    top-level ``platforms``, then the ``gateway.<platform>`` shorthand
#    (gateway/config_loader.py:139-173, the merge at :163). The fourth is a block at the
#    root of the file under the platform's own name (``email:``), read by exact name
#    (config_loader.py:184-195, the lookup at :188). Its ``enabled`` key is written after
#    the merge (:373, :378-380; the merge runs at :526, this step at :550), so it wins
#    over all three, an explicit ``platforms.email.enabled: false`` included. A key counts
#    as a platform name after it is trimmed and lower-cased, and the manifest name of a
#    bundled platform plugin ("email-platform") stands for its platform
#    (gateway/config.py:244-267). The checker therefore refuses an enabling block for the
#    email platform, or for any other platform outside the deployment, in all four places
#    and in any such spelling (HERMES_PLATFORM_NAMES below). At the root Hermes itself
#    looks the exact name up; the checker judges every spelling there too, which can only
#    report more.
# 2. The one-shot SMTP sender of that platform (adapter.py:967-989). Cron delivery uses it
#    when no gateway adapter is live. It is reached only through a deliver target. Delivery
#    refuses a platform that is not enabled (cron/scheduler_delivery.py:1211-1212), with
#    two exceptions in the same function that skip this refusal: an adapter shared by a
#    primary profile (:1166-1183, "neither its absence nor enabled: false may veto"), and a
#    relay transport or a live adapter without a platform block (:1202-1210). Neither
#    exists in this deployment: one profile, and no relay. The relay is switched on by
#    ``gateway.relay_url`` or by GATEWAY_RELAY_* variables (gateway/relay/__init__.py:148,
#    :157), which the checker reports. Because of these exceptions the deliver target
#    itself is refused as well (item 7); the enabled flag is not the only barrier.
# 3. A ``send_message`` tool: absent. At this tag it is not registered as a model tool
#    (tools/send_message_tool.py:28-30, toolsets.py:185-186); its helpers serve cron
#    delivery and the operator command ``hermes send`` (hermes_cli/send_cmd.py:233-240),
#    which needs a shell that no platform row grants.
# 4. Remote connectors, which include Gmail actions: one tool, ``manage_connections``
#    (tools/connectors/tool.py:153-155). Closed by ``tools.connectors.enabled: false``, by
#    ``connections`` in ``agent.disabled_toolsets`` and by the tool name in FORBIDDEN_TOOLS.
# 5. Skills that operate a mailbox from a shell: MAIL_SKILLS (bundled) and
#    OPTIONAL_MAIL_SKILLS (in the optional catalogue, not installed by default) below. They
#    are instructions, not tools: they need the terminal or code execution toolset, which
#    every row forbids. ``skills.disabled`` also takes them out of the skill list on every
#    platform (agent/skill_utils.py:281-293). The bundled email category holds a third
#    skill, MAIL_POLICY_SKILLS: it runs no command itself, but it tells the model to send
#    after an approval given in the chat, which is not the owner's typed command of ADR
#    0040. It is disabled as well. ``skills.external_dirs`` is not checked: the
#    assistant's own skill may be installed that way, and a skill cannot run a program
#    without the forbidden toolsets.
# 6. MCP servers: none is approved. NO_MCP on every row and on every per-job list, and an
#    empty ``mcp_servers``.
# 7. Cron deliver targets: see ALLOWED_DELIVER_WORDS and ALLOWED_DELIVER_PLATFORMS below.
# 8. A cron job that runs a script (``script``, ``monitor_script``, ``no_agent``;
#    cron/jobs.py:474, :1758-1763). The script is a program under the Hermes home that runs
#    without any toolset row and, with ``no_agent``, its output is delivered without the
#    agent and its guards. No script is approved: APPROVED_CRON_SCRIPTS below is empty.
# 9. Another plugin. The toolset of an enabled plugin is on by default on every platform,
#    also beside an explicit row (hermes_cli/tools_config.py:520-527), and a plugin may
#    register a platform. Only APPROVED_PLUGINS may be listed in ``plugins.enabled``.

# skills/email/himalaya/SKILL.md:2-3 ("IMAP/SMTP email from terminal") and
# skills/productivity/google-workspace/SKILL.md:2-3, :193-195 (``gmail send`` commands). ADR
# 0030 rejected the second one for the assistant. The names are the ``name:`` of each skill,
# which is what ``skills.disabled`` matches (agent/skill_utils.py:466-470).
MAIL_SKILLS: tuple[str, ...] = ("himalaya", "google-workspace")

# skills/email/email-inbox-triage/SKILL.md:2 and :16 ("connector skills (himalaya,
# google-workspace) own provider commands"), :70 ("Send, label, archive, or create
# follow-ups only within approval"). The skill has no command of its own and the two
# connector skills it relies on are disabled, so it could not send; it is disabled because
# its approval rule (a chat answer) contradicts the assistant's (the owner's typed command),
# and because the assistant has its own email skill. skills/email holds these two
# directories and nothing else at the pinned tag.
MAIL_POLICY_SKILLS: tuple[str, ...] = ("email-inbox-triage",)

# optional-skills/email/agentmail/SKILL.md:2-3 (a mail service operated from a shell or an
# MCP server) and optional-skills/security/unbroker (its scripts/emailer.py:27 imports
# smtplib). Neither is installed by default; naming a skill that is not installed in
# ``skills.disabled`` changes nothing, and it keeps a later install from listing it.
OPTIONAL_MAIL_SKILLS: tuple[str, ...] = ("agentmail", "unbroker")

# What the baseline writes in ``skills.disabled`` and the checker requires there.
DISABLED_SKILLS: tuple[str, ...] = MAIL_SKILLS + MAIL_POLICY_SKILLS + OPTIONAL_MAIL_SKILLS

# Variables of the email platform. The first four switch it on when no explicit
# ``enabled: false`` is written (plugins/platforms/email/gateway_env.py:6); the fifth is the
# address a bare ``email`` deliver target resolves to (adapter.py:1025).
EMAIL_PLATFORM_ENV: tuple[str, ...] = (
    "EMAIL_ADDRESS",
    "EMAIL_PASSWORD",
    "EMAIL_IMAP_HOST",
    "EMAIL_SMTP_HOST",
    "EMAIL_HOME_ADDRESS",
)

# Every variable of the relay starts with this (gateway/relay/__init__.py:148, :157;
# gateway/config_env.py:313-323). A relay fronts other platforms and skips the enabled
# flag of the platform it fronts (item 2 above), so any such variable is reported.
RELAY_ENV_PREFIX = "GATEWAY_RELAY_"

# What a cron job may name in ``deliver`` and ``failure_deliver``
# (cron/scheduler_delivery.py:863-871; a comma-separated string or a list, :795-803).
# ``local`` delivers nowhere (:603-604). ``origin`` is the chat the job was created from, or
# a home channel when there is none (:613-630). ``telegram`` is the Telegram home channel and
# ``telegram:<chat>`` a named Telegram chat (:632-670). All of these end as a Telegram
# message from the bot, or as nothing: a chat message to the owner, not a mail, and no SMTP
# or Gmail call is involved. Every other target is refused by the checker: another platform
# (``email`` first of all), the broadcast word ``all`` (:855-861), ``bot-chat`` (:818-829).
ALLOWED_DELIVER_WORDS: tuple[str, ...] = ("local", "origin")
ALLOWED_DELIVER_PLATFORMS: tuple[str, ...] = ("telegram",)

# Script names a cron job may carry in ``script`` or ``monitor_script``. Empty: a later
# milestone that needs a script adds its exact name here, with the reason.
APPROVED_CRON_SCRIPTS: tuple[str, ...] = ()

# The plugins ``plugins.enabled`` may list.
APPROVED_PLUGINS: tuple[str, ...] = (PLUGIN_NAME, MEMORY_PLUGIN)

# The zone of the Hermes scheduler and of its own times (M6, T-PRO-06 "scheduler timezone is
# set explicitly"). Equal to the default of A3_TIMEZONE (calendar_tools.DEFAULT_TIMEZONE)
# and of the job registration (a3_state.registration.DEFAULT_TIMEZONE); kept literal so
# that this module loads no tool module. A test pins the equality.
SCHEDULER_TIMEZONE = "America/Los_Angeles"

# Seconds that Hermes gives one in-process plugin hook callback before it abandons it and
# goes on without its result (``plugins.hook_callback_timeout``, default 30 in
# hermes_cli/config_defaults.py:1704, read at hermes_cli/plugins.py:1049-1073; 0 means no
# cap). A proactive run answers inside the ``pre_llm_call`` hook and keeps to its own budget
# of 24 seconds (``proactive.RUN_BUDGET_SECONDS``); a shorter cap would abandon the hook and
# hand the cron turn to a model (T-PRO-06). The baseline writes the value out, and the
# checker reports a cap above 0 and below it.
HOOK_CALLBACK_TIMEOUT_SECONDS = 30

# Platform names of the pinned source. ``gateway.<name>`` is read as a platform block only
# for these names (gateway/config_loader.py:171-172 and :176-181), and a block at the root
# of the file only under the name of a platform (:188, called for each platform at :356),
# so the checker needs the table to tell a platform block from another block of the
# gateway section (for example ``gateway.streaming``) or of the root (``skills``,
# ``agent``). Three sources: the values of the ``Platform`` enum
# (gateway/config.py:220-242), the directories of the bundled platform plugins
# (plugins/platforms/<name>/ with a manifest; gateway/config.py:279-298), and the manifest
# name of each such plugin, which is the directory name followed by "-platform". A platform
# registered at run time by another plugin is not in the table; that plugin would have to
# be listed in ``plugins.enabled``, which is reported (item 9 above).
_PLATFORM_ENUM_VALUES: tuple[str, ...] = (
    "local",
    "telegram",
    "discord",
    "whatsapp",
    "whatsapp_cloud",
    "slack",
    "signal",
    "mattermost",
    "matrix",
    "email",
    "sms",
    "dingtalk",
    "api_server",
    "webhook",
    "msgraph_webhook",
    "feishu",
    "wecom",
    "wecom_callback",
    "weixin",
    "bluebubbles",
    "qqbot",
    "yuanbao",
    "relay",
)
_PLATFORM_PLUGIN_DIRS: tuple[str, ...] = (
    "a2a",
    "bluebubbles",
    "buzz",
    "dingtalk",
    "discord",
    "email",
    "feishu",
    "google_chat",
    "irc",
    "line",
    "matrix",
    "mattermost",
    "ntfy",
    "photon",
    "qqbot",
    "raft",
    "signal",
    "simplex",
    "slack",
    "sms",
    "teams",
    "telegram",
    "wecom",
    "weixin",
    "whatsapp",
    "whatsapp_cloud",
    "yuanbao",
)
PLATFORM_MANIFEST_SUFFIX = "-platform"
HERMES_PLATFORM_NAMES: frozenset[str] = frozenset(
    (
        *_PLATFORM_ENUM_VALUES,
        *_PLATFORM_PLUGIN_DIRS,
        *(name + PLATFORM_MANIFEST_SUFFIX for name in _PLATFORM_PLUGIN_DIRS),
    )
)


def platform_name(key: object) -> str:
    """``key`` as Hermes reads a platform name: trimmed and lower-cased; "" when not text.

    The manifest name of a bundled platform plugin is turned into its platform, so
    "Email", " email " and "email-platform" all give "email" (gateway/config.py:244-267).
    """
    if not isinstance(key, str):
        return ""
    name = key.strip().lower()
    if name.endswith(PLATFORM_MANIFEST_SUFFIX):
        base = name[: -len(PLATFORM_MANIFEST_SUFFIX)]
        if base in _PLATFORM_PLUGIN_DIRS:
            return base
    return name


def approved_toolsets(platform: str) -> tuple[str, ...]:
    """The toolsets a row for ``platform`` may name, without the MCP sentinel.

    The built-in toolsets and the assistant toolset of ``ALLOWED_TOOLSETS``, then the
    memory source toolset (ADR 0071 point 3).
    """
    if platform in _NO_CLARIFY_PLATFORMS:
        names = tuple(name for name in ALLOWED_TOOLSETS if name != "clarify")
    else:
        names = ALLOWED_TOOLSETS
    return (*names, MEMORY_TOOLSET)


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
        # plugin does not load, and its hooks are the second layer of every rule here. No
        # other plugin is approved: its toolset would be on by default on every platform.
        "plugins": {
            "enabled": list(APPROVED_PLUGINS),
            # M6: the time a proactive run may take inside its hook (see the constant).
            "hook_callback_timeout": HOOK_CALLBACK_TIMEOUT_SECONDS,
        },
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
        "skills": {
            # Code default 10 (agent/agent_init.py:1286-1288); absent from config_defaults.py.
            "creation_nudge_interval": 0,
            # No default: without the key the bundled mail skills stay in the skill list
            # of every platform (agent/skill_utils.py:281-293).
            "disabled": list(DISABLED_SKILLS),
        },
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
        # gateway/config_env.py:93-118). It also stops cron delivery to that platform
        # (cron/scheduler_delivery.py:1211-1212), except through a shared adapter or a
        # relay (:1166-1183, :1202-1210), which this deployment does not have. It does not
        # win over a ``gateway.email`` block or a root-level ``email:`` block that says
        # otherwise (item 1 above); the checker reports either.
        "platforms": {"email": {"enabled": False}},
        # M6, the proactive jobs. Default "" (hermes_cli/config_defaults.py:1514), which is
        # the server's local time (hermes_time.py:83-107; UTC on Cloud Run): the scheduler
        # zone is written out (T-PRO-06). Each job also names its own zone.
        "timezone": SCHEDULER_TIMEZONE,
        # Default True (config_defaults.py:1825): the cron delivery then puts a header and a
        # footer around every reply (cron/scheduler_delivery.py:1818-1838). False delivers
        # the text that the plugin rendered and that the deliveries ledger stores (T-PRO-10).
        "cron": {"wrap_response": False},
    }


# --- YAML rendering ---------------------------------------------------------------------

_HEADER = (
    "# GENERATED FILE - do not edit by hand.",
    "# Source: a3_assistant/hermes_config.py, security_baseline(), rendered by render_yaml().",
    "# Regenerate from the assignment directory with:",
    '#   python3 -c "from a3_assistant import hermes_config as h;'
    " print(h.render_yaml(h.security_baseline()), end='')\" > deploy/hermes/security-baseline.yaml",
    "# These are the security keys of the Hermes config.yaml (Hermes Agent v0.22.7) and the",
    "# keys of the proactive jobs (timezone, cron.wrap_response, plugins.hook_callback_timeout),",
    "# not the whole file.",
    "# a3_assistant/isolation.py checks a real configuration against them.",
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
