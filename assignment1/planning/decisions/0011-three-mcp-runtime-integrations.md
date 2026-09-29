# ADR 0011: Three Genuine MCP Runtime Integrations

- Status: agent implementation decision within owner-authorized M3.
- Source: [M3 start request](../prompts/2026-09-29T001152Z-start-m3.md).
- Branch: `a1/m3-mcp-integrations`.
- Starting revision: `ce7fbac1152dda8f817da7cfdfcc23b4e860f5f7` (M2 PR #5 merge).
- Requirements: MCP-01/02/03, EXTRA-01/02, API-01, MEM-01 through MEM-04,
  QUALITY-01, SEC-01, and owner traceability/sequencing requirements.

## Context and decision

Preserve the locked M1/M2 Python, Node, model, and adapter baseline. Implement a
production gateway using the maintained `langchain.mcp.MCPAdapter` and real MCP
connections. Runtime discovery obtains original schemas; a narrow application
allowlist exposes safe, namespaced model tools. Validate constrained public inputs
and translated arguments against the actual discovered schema before invocation.
Model function schemas use explicit `strict=False` to retain valid optional MCP
fields; local schema and authorization checks remain mandatory.

The three independent servers are:

1. Pinned Filesystem MCP over stdio. Expose only `read_text_file` through
   `filesystem_read_text_file`, with note names relative to bundled `data/notes`.
   Reject traversal, symlinks, unknown/non-text paths, excessive files and output.
   Supply only the dedicated public notes root, preferably a read-only temporary
   snapshot; do not change the owner's source file permissions. Upstream discovery
   may advertise other tools, but no write tool enters the callable allowlist.
2. Tavily Remote MCP at the fixed HTTPS endpoint over Streamable HTTP. Send the
   existing private key only in an Authorization header. Expose only
   `tavily_search` with a bounded query and at most three basic-search results.
   Do not expose crawl, extract, arbitrary URL, image or raw-content options.
3. An original Course Resources MCP server over stdio. Expose
   `resources_search_resources` and `resources_get_resource`. A small original
   English catalog links topics to bundled notes and official source URLs.
   Parameterized SQLite SELECT queries use a read-only immutable connection and
   query_only mode; no arbitrary SQL, user-selected database, or mutation tool.

Keep catalog sources as reviewed ASCII JSON and Markdown. An assignment-local
builder validates them and creates the derived SQLite database only beneath
ignored `.artifacts/catalog`. Verify an existing generated database before reuse;
never trust or overwrite an unrelated file. This avoids treating a binary database
as English text in the foundation validator, while retaining genuine SQLite
queries at runtime and reproducible source data in the standalone submission.

## Runtime and lifetime

Production startup defaults to all three integrations. Explicit `local` mode
omits remote Tavily for offline protocol tests; explicit `off` mode retains the
historical M2 no-tool probe. Neither restricted mode proves the complete M3 runtime.
Missing required dependencies or credentials fail startup with a safe explanation.
The lifespan owns gateway, provider clients, graph, and telemetry. Transport child
environments exclude application credentials and inherited tracing/proxies; runtime
commands and endpoints are fixed by code, not caller configuration. Bound tool
calls and cleanup; retain the distinction between application permissions and an
OS sandbox. Complete security/fault acceptance remains M5.

Use automatic model tool choice, not keywords or a forced production tool. Within
a native LangGraph node, perform the bounded model/tool loop using real gateway
results, returning to the model for synthesis or another dependent call. Allow a
no-tool answer. Default to at most three tool calls and four model requests per
HTTP turn; at most one Tavily search per turn. The existing graph request deadline
still bounds the whole turn, including lock wait. Do not add SDK retries.

Keep pending work separate from committed native conversation history. Commit the
human input, supported assistant tool calls, tool responses, and final answer only
when the turn completes successfully. Strip provider metadata and hidden reasoning
from retained history. Preserve native session isolation and limits; count-based
memory limits are not a measured byte budget.

Runtime telemetry remains private and content-minimal: generated request and
instance IDs, salted session tag, counts, aggregate usage, known tool/server names,
status/error code, duration, and bounded result-size metadata. Do not persist raw
queries, tool arguments/results, responses, credentials, or model reasoning.
Curated reports use public fixture matches, schema/source hashes, counts and safe
outcomes. They remain immutable and separate from operational logs.

## Validation and boundaries

First run offline unit and actual local subprocess MCP checks, including SQLite
read-only/schema/content validation and filesystem permission boundaries. Verify
all three servers with at most one direct paid Tavily search in the online
protocol probe. Run at most three real production HTTP smoke requests after offline
checks, with a maximum of twelve model requests and three Tavily searches under the
per-turn limits. Preserve any failure before targeted reruns; never silently retry
or claim unused budget was consumed. Ordinary tests and CI use no provider keys.

These bounded smoke cases prove connected runtime behavior, not broad semantic or
held-out query quality. M4 owns that evaluation; M5 owns full failure/security and
native acceptance. M5C containerization and M6 GCP remain deferred. Do not alter
those milestone definitions or start cloud/container operations.

## Alternatives and sources

Counting ordinary Python helpers as MCP servers would not meet genuine protocol
requirements. Arbitrary SQL or the full Filesystem/Tavily tool surface would expand
access unnecessarily. A checked-in opaque database would complicate source review;
a validated deterministic build keeps the third server useful and reproducible.

Official documentation and installed pinned implementations were inspected:

- https://docs.langchain.com/oss/python/langchain/mcp
- https://github.com/modelcontextprotocol/servers/tree/main/src/filesystem
- https://docs.tavily.com/documentation/mcp
- https://developers.openai.com/api/docs/guides/function-calling

The additional server contributes structured topic/resource lookup and links to a
local note, making a catalog-to-note-to-current-source task possible. Three tools
in one server would not replace the requirement for three independent servers.
