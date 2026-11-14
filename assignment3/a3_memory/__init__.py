"""Assignment 3 memory-sources plugin for Hermes Agent.

Hermes loads this package from ``$HERMES_HOME/plugins/a3_memory`` and calls ``register``.
The built-in Hermes ``memory`` tool stores entries as plain text without metadata, so this
plugin keeps a side ledger with the platform each entry was told on (Telegram, the web
chat page, the command line or a cron job) and registers the ``memory_sources`` tool in the
toolset ``a3_memory``. That toolset must be listed for every platform in
``platform_toolsets`` or the tool does not exist for the model.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

PLUGIN_NAME = "a3_memory"


def register(ctx: Any) -> None:
    """Hermes plugin entry point. A registration that fails is skipped, never raised."""
    from . import hooks

    handlers = hooks.MemoryHooks(ctx)
    for hook_name, callback in handlers.callbacks():
        try:
            ctx.register_hook(hook_name, callback)
        except Exception:
            continue
    try:
        ctx.register_tool(
            name=hooks.TOOL_NAME,
            toolset=hooks.TOOLSET,
            schema=hooks.tool_schema(),
            handler=handlers.memory_sources,
            description=hooks.TOOL_DESCRIPTION,
        )
    except Exception:
        return


def describe(home: Path | str | None = None) -> dict[str, Any]:
    """Plugin name, ledger path relative to the home, and counts, for a startup log line."""
    from . import sources

    return sources.describe(Path(home) if home is not None else sources.resolve_home())
