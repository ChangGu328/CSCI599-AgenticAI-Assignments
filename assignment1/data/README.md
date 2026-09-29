# Bundled public educational data

`resources.json` is the ASCII source for the original read-only resource catalog.
The six Markdown files in `notes/` are original, AI-assisted educational notes
written for this assignment. They are public demonstration content, not official
course handouts, instructor statements, private student submissions, or copied
third-party documentation. Each note links to the official reference used to check
its technical topic. No third-party data files or images are redistributed.

| Resource ID | Topic | Relative note |
| --- | --- | --- |
| `session-memory` | Native graph session memory | `notes/session-memory.md` |
| `mcp-tool-contracts` | MCP discovery and tool contracts | `notes/mcp-tool-contracts.md` |
| `sqlite-read-only` | Read-only catalog access | `notes/sqlite-read-only.md` |
| `http-validation` | HTTP request validation | `notes/http-validation.md` |
| `parameterized-queries` | SQL values and parameters | `notes/parameterized-queries.md` |
| `structured-tool-results` | Structured tool results | `notes/structured-tool-results.md` |

These records support actual retrieval and cross-server chaining. They do not
establish agent correctness on held-out questions. Evaluation fixtures and runtime
logs belong elsewhere; do not put credentials or personal conversations here.

The catalog builder validates every record and referenced note, then generates an
ignored SQLite file under `.artifacts/catalog/`. The runtime database server opens
that generated file read-only. Only the dedicated `notes/` directory is intended
for the application's restricted Filesystem MCP capability. See the
[server guide](../mcp_servers/README.md) for preparation, interface, and bounds.
