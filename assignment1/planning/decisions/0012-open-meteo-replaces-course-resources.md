# ADR 0012: Open-Meteo Replaces the Course Resources Server

- Status: owner-directed architecture change; supersedes the third-server portions
  of ADRs 0001 and 0011 and the SQLite implementation reference in ADR 0008.
- Source: [replacement request](../prompts/2026-09-30T001045Z-replace-sqlite-with-open-meteo.md).
- Branch: `a1/m3-open-meteo-replacement`.
- Starting revision: `265b9eb011e87f0ed3d59bae798dafeb66f3b63a` (M3 PR #6 merge).
- Requirements: MCP-01/02/03, EXTRA-01/02, API-01, QUALITY-01, SEC-01, and
  owner traceability, standalone, branch, and sequencing requirements.

## Context

The assignment handout explicitly lists Open-Meteo weather MCP as an accessible
additional-server option: it uses a free weather API and needs no API key. The
owner selected that option after the original Course Resources SQLite MCP had been
implemented and merged. The current runtime, tests, plans, diagrams, and guides
must therefore use Open-Meteo as the third server. Immutable earlier prompts,
events, decisions, and evidence remain historical facts and are not current design.

Open-Meteo itself provides a public no-key JSON API. For non-commercial use the
documented free allowance is up to 10,000 calls per day and the data requires
CC BY 4.0 attribution. The API and the selected MCP implementation are external
services/software and must be attributed in the README.

## Decision

Pin `open-meteo-mcp-server` 2.5.0 from
https://github.com/cmer81/open-meteo-mcp in the assignment Node lockfile. Launch
its installed `dist/index.js` directly with the pinned Node 24.21.0 runtime over
stdio. Never use `npx`, `@latest`, a public hosted MCP endpoint, or runtime package
installation. Version 2.5.0 requires Node 22 or newer, is MIT licensed, publishes
npm provenance, and discovers 17 read-only tools. Startup does not need a weather
credential.

Expose only two namespaced capabilities through the existing MCPAdapter boundary:

1. `weather_geocode_location` maps to upstream `geocoding`. Accept a bounded place
   name, at most five results, and an optional uppercase country code. Force JSON
   output and English labels. Return only bounded location name, coordinates,
   country/region, timezone, and result count.
2. `weather_get_forecast` maps to upstream `weather_forecast`. Accept one latitude
   and longitude, one to seven forecast days, and Celsius or Fahrenheit. Force the
   best-match model, automatic local timezone, fixed current/daily variable lists,
   fixed wind/precipitation units, and ISO timestamps. Return only bounded current
   conditions, daily summaries, units, coordinates, timezone, and attribution.

The application-owned schemas must reject extra fields and validate translated
arguments against the real discovered upstream schemas before every `tools/call`.
Results must be parsed and rebuilt into the public shape before reaching the model.
The gateway must retain its existing byte/character/time limits, secret checks,
safe errors, tracing suppression, fixed process command, stripped child environment,
and owned-process cleanup. The child environment explicitly selects stdio, disables
the external server cache, and does not inherit endpoint overrides, credentials,
proxies, tracing, or Node options.

Filesystem and Open-Meteo are local stdio MCP processes; Open-Meteo tool calls
make outbound requests to fixed default Open-Meteo hosts. `local` mode starts these
two subprocesses without Tavily and can verify discovery without internet calls.
`all` adds Tavily and is the complete production configuration. An explicit online
protocol probe must genuinely call Open-Meteo geocoding and forecast plus Tavily.
The production HTTP probe must exercise Filesystem, a dependent weather
geocode-to-forecast chain, and Tavily with bounded model/tool calls and no retries.

## Removal and history policy

Delete the Course Resources server, catalog implementation, builder, catalog JSON,
SQLite-specific note files, dedicated tests, generated-cache documentation, and
all current runtime/plan/diagram claims that it is active. Remove its Python typing
scope and current verification paths. Retain generic public Filesystem notes that
remain useful.

Do not delete or edit immutable historical prompts, events, evidence, or ADRs 0001,
0008, and 0011. New current documents must identify ADR 0012 as the active decision
and state that older SQLite evidence is superseded. PROCESS_LOG may retain the
factual chronology only when it also records the owner-directed replacement.

## Validation

Before restoring M3 to complete, require locked installation, real `tools/list`
for the local weather process, real Open-Meteo `tools/call` for geocoding and
forecast, schema/extra-field rejection, bounded result reconstruction, transport
cleanup, the three targeted model-backed HTTP cases, full offline quality checks,
dependency audits, a fresh standalone assignment copy, and secret scans. Preserve
all failed attempts. Ordinary CI does not need provider credentials or Tavily; it
must at least start and discover the real pinned Open-Meteo MCP server and retain
offline schema/error coverage.

M4 still owns broad semantic/no-tool/dependent/held-out behavior evaluation. M5
still owns complete failure and security acceptance. Containerization remains M5C,
and all GCP setup/deployment remains M6.

## Alternatives and sources

The Python `openmeteo-mcp-server` package and broader multi-provider weather MCPs
were not selected because the pinned Node implementation matches the existing
runtime, directly targets Open-Meteo, has a reproducible npm package, and supports
the two-tool dependent task. The `@latest` launch pattern was rejected because it
would make builds and schemas change without review. A hosted MCP endpoint was
rejected because it adds another service operator and authentication boundary.

Sources checked on 2026-09-30 UTC:

- Assignment 1 handout, sections 3.2, 6, and 7.5.
- https://github.com/cmer81/open-meteo-mcp
- https://www.npmjs.com/package/open-meteo-mcp-server
- https://open-meteo.com/
- https://github.com/open-meteo/open-meteo
