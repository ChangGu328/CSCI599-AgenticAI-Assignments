"""Assignment 3 assistant plugin for Hermes Agent.

Hermes loads this package from ``$HERMES_HOME/plugins/a3_assistant`` and calls ``register``.
The plugin registers:

- the tools of six skills (calendar with its calendar intelligence, email, web search,
  weather, deadline radar, and the proactive ledger) in the toolset ``a3_assistant``. That
  toolset must be listed for every platform in ``platform_toolsets`` or the tools do not
  exist for the model;
- the security hooks of ``guard.py`` (forbidden tools, tainted turns, the send block);
- the hooks of the proactive features, after the guard hooks (``proactive.py``): a
  ``pre_llm_call`` hook that answers the three cron jobs a3-briefing, a3-recap and
  a3-watcher with text computed by the plugin and no model call, and the five hooks of the
  activity ledger (``activity.ActivityRecorder``), which record each user turn without its
  text;
- the owner command ``/approve-send``, the only way a filed email is ever sent. The owner
  types it; there is no button, and nothing the model writes can stand in for it;
- two observer hooks, ``pre_api_request`` and ``pre_auxiliary_call``, that report the session
  platform and the helper task name to the routing proxy (``source_report.py``).
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Any

PLUGIN_NAME = "a3_assistant"


def register(ctx: Any, *, env: Mapping[str, str] | None = None, broker: Any = None) -> None:
    """Hermes plugin entry point. Hermes calls ``register(ctx)``.

    ``env`` and ``broker`` exist for tests: an environment to read instead of the
    process environment, and a ready broker client instead of the one built from it.
    A part of Hermes that is missing (no hooks, no commands) or that refuses a
    registration never stops the rest: the tools are registered first, and the send
    rules are also enforced inside the send tool itself.
    """
    from . import broker_client, google_client, manifest, send_tools
    from .common import urllib_transport
    from .guard import Guard, carry_turns_from_env, register_hooks

    settings: Mapping[str, str] = os.environ if env is None else env
    if broker is None:
        broker = broker_client.from_env(settings)

    # Calendar and email use a Google client. With a broker (ADR 0041) the token stays in
    # the broker process. Without a broker address the client reads an access token from
    # the environment, for local development only, and the tools answer "not configured"
    # when none is present. A broker that is named but unusable is never replaced by a
    # token in this process.
    if broker is not None:
        google_client.configure(broker_client.BrokerGoogleClient(broker))
    elif broker_client.requested(settings):
        google_client.configure(None)
    else:
        google_client.configure(
            google_client.GoogleClient(urllib_transport, google_client.env_token_provider())
        )

    # A3_TAINT_CARRY_TURNS (0 to 20, default 1): a taint also covers that many later turns.
    guard = Guard(env=env, carry_turns=carry_turns_from_env(settings))
    send_tools.configure(guard=guard, broker=broker, ctx=ctx)

    for tool in manifest.all_tools():
        ctx.register_tool(
            name=tool.name,
            toolset=manifest.TOOLSET,
            schema=tool.schema(),
            handler=tool.handler,
            description=tool.description,
        )

    register_hooks(ctx, guard)

    # The proactive jobs and the activity ledger (M6): registered after the guard hooks, so
    # that the guard sees every turn first; each registration only when the context has
    # ``register_hook``. Delivered text is redacted with the guard's own list of secrets.
    # The recap counts the pending send approvals with the send module's read-only listing
    # (``send.pending``, the one the owner's command shows); it sends nothing.
    from . import proactive

    try:
        proactive.register_hooks(
            ctx, env=env, redact=guard.redact, approvals=send_tools.pending_count
        )
    except Exception:  # noqa: S110 - a missing proactive hook stops no other part
        pass

    # ``register_command(name, handler, description, args_hint)`` is
    # hermes_cli/plugins.py:649 of the pinned source; the handler gets the raw arguments
    # and the session context keywords it declares (hermes_cli/plugin_command_dispatch.py).
    register_command = getattr(ctx, "register_command", None)
    if callable(register_command):
        try:
            register_command(
                send_tools.COMMAND_NAME,
                send_tools.approve_send_command,
                description=send_tools.COMMAND_DESCRIPTION,
                args_hint=send_tools.COMMAND_ARGS_HINT,
            )
        except Exception:  # noqa: S110 - a missing command blocks sends; it opens nothing
            pass

    # Tell the routing proxy which platform each session belongs to (ADR 0034 item D8).
    # Off unless A3_ROUTER_SOURCE_URL is set; it can never delay or fail a model request.
    from . import source_report

    source_report.register_hooks(ctx)
