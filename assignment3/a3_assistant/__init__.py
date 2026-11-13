"""Assignment 3 assistant plugin for Hermes Agent.

Hermes loads this package from ``$HERMES_HOME/plugins/a3_assistant`` and calls ``register``.
The plugin registers the tools of five skills (calendar, email, web search, weather and
deadline radar) in the toolset ``a3_assistant``. That toolset must be listed for every platform
in ``platform_toolsets`` or the tools do not exist for the model.

It also registers two observer hooks, ``pre_api_request`` and ``pre_auxiliary_call``, that
report the session platform and the helper task name to the routing proxy
(``source_report.py``).
"""

from __future__ import annotations

from typing import Any

PLUGIN_NAME = "a3_assistant"


def register(ctx: Any) -> None:
    """Hermes plugin entry point."""
    from . import google_client, manifest
    from .common import urllib_transport

    # Calendar and email use the Google client. The token provider is replaced by the
    # credential broker in the security milestone; until then it reads an access token from
    # the environment, and the tools answer "not configured" when none is present.
    google_client.configure(
        google_client.GoogleClient(urllib_transport, google_client.env_token_provider())
    )

    for tool in manifest.all_tools():
        ctx.register_tool(
            name=tool.name,
            toolset=manifest.TOOLSET,
            schema=tool.schema(),
            handler=tool.handler,
            description=tool.description,
        )

    # Tell the routing proxy which platform each session belongs to (ADR 0034 item D8).
    # Off unless A3_ROUTER_SOURCE_URL is set; it can never delay or fail a model request.
    from . import source_report

    source_report.register_hooks(ctx)
