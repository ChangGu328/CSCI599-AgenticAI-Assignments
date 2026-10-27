"""MCP access: the shared Tavily Remote MCP client (MCP-01, MCP-02, MCP-06, MCP-07)."""

from src.mcp.tavily import (
    EXTRACT_TOOL,
    SEARCH_TOOL,
    SERVER_NAME,
    TRANSPORT,
    McpCallOutcome,
    TavilyMCP,
    TavilyUnavailable,
    WebResult,
    classify_mcp_error,
    parse_results,
)

__all__ = [
    "EXTRACT_TOOL",
    "SEARCH_TOOL",
    "SERVER_NAME",
    "TRANSPORT",
    "McpCallOutcome",
    "TavilyMCP",
    "TavilyUnavailable",
    "WebResult",
    "classify_mcp_error",
    "parse_results",
]
