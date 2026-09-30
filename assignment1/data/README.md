# Bundled public educational notes

The Markdown files in `notes/` are original, AI-assisted educational notes written
for this assignment. They are public demonstration content for the restricted
Filesystem MCP integration, not official course handouts, instructor statements,
private student submissions, or copied third-party documentation. Each note links
to the official reference used to check its technical topic. No third-party data
files or images are redistributed.

| Note | Topic |
| --- | --- |
| `notes/session-memory.md` | Native graph session memory |
| `notes/mcp-tool-contracts.md` | MCP discovery and tool contracts |
| `notes/http-validation.md` | HTTP request validation |

The application creates a temporary read-only snapshot containing only these
reviewed note basenames. Its Filesystem MCP wrapper cannot read another directory,
list files, write content, or accept an absolute path. Evaluation fixtures and
runtime logs belong elsewhere; do not put credentials, personal conversations, or
sensitive location information here.

Live weather data is not bundled. The separate Open-Meteo MCP integration obtains
keyless public weather data at request time through the pinned community package;
see [the M3 integration guide](../planning/M3_MCP_INTEGRATIONS.md) for attribution,
network requirements, exposed tools, and bounds.
