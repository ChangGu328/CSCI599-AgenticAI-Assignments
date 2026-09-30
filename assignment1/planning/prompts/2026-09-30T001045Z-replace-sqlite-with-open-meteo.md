# Owner Request: Replace the Third M3 Server with Open-Meteo

- Captured at (UTC): 2026-09-30T00:10:45+00:00
- Source: owner message in the current work unit.
- Capture mode: faithful English translation from Chinese; not a verbatim English quote.
- Milestone: M3 architecture correction after the original M3 merge.
- Requirements: MCP-01, MCP-02, MCP-03, EXTRA-01, EXTRA-02, OWNER-02 through OWNER-11.
- Branch: `a1/m3-open-meteo-replacement`.
- Starting revision: `265b9eb011e87f0ed3d59bae798dafeb66f3b63a` (M3 PR #6 merge).

## Translated instruction

Replace the self-selected third MCP server in M3 with the Open-Meteo weather MCP,
which uses the free weather API and requires no API key. Stop using the current
original read-only SQLite MCP. Modify the related documentation, plans, designs,
and code, and ensure that obsolete code and current documentation for the original
server are removed.

## Effect on work

Create a new non-main branch and superseding architecture decision. Verify the
actual maintained Open-Meteo MCP implementation, tool schemas, runtime dependency,
no-key boundary, and assignment rubric fit before integration. Replace the Course
Resources server throughout the current runtime, tests, probes, CI, guides,
diagrams, requirements, and plans. Remove its obsolete source data, builder, server,
and tests from the current project. Preserve immutable historical prompts,
decisions, events, and evidence as factual records of earlier work, while new
records clearly state that the prior server was superseded. Re-run real protocol,
HTTP, standalone, quality, and security acceptance before M3 is considered current.
Do not start container or GCP work.
