# Allow the Local Docker Engine to Start for the Wait Drill

- Captured at (UTC): 2026-11-29T05:13:48Z
- Source: project owner, selection in the M4 session's question dialog.
- Capture mode: faithful English translation from Chinese. The selection preceded the clock reading.
- Milestone: M4; T-PLAN-11.

## Translated request

Asked whether to start local Docker Desktop and, only if necessary, the dedicated M4 PostgreSQL test container, the owner chose "Start and verify" rather than leaving the engine stopped.

## Agent interpretation

Start the local engine and, if it did not resume, only the existing `csci599-a4-m4-pg`. Docker may apply its own previously configured container restart policies when the engine starts. Do not rebuild, pull an image, change those policies, start another stack explicitly or use the existing Compose database on 55444. Preserve the exact-name fresh database preflight, scope and cleanup rules. No provider, cloud or Git remote action follows from this selection.
