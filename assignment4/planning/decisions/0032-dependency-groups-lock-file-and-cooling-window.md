# ADR 0032: Dependency Groups, the Lock File and a Cooling Window for New Releases

- Captured at (UTC): 2026-11-21T00:41:24Z
- Status: accepted. Agent decision under the owner's instruction to start M1;
  the owner may change it.
- Milestone: M1 (check T-GATE-05) and M2 (the world group, ADR 0031 item 2).
- Source: [owner's message](../prompts/2026-11-20T220842Z-owner-starts-m1.md);
  ADR 0031 item 2; plan Section 11.3; check T-GATE-05; the license review
  `planning/evidence/m1-dependency-licenses-20261121.json` with its summary
  `planning/evidence/m1-dependency-licenses-summary-20261121.md`.

## Context

The M1 risk spikes are the first code of this assignment that needs
third-party packages: the A2A SDK, LangGraph with its PostgreSQL checkpointer,
a PostgreSQL driver, the clients of two model routes, Google identity tokens
and an ASGI server. M2 needs packages to write and read synthetic invoice files
and to test against PostgreSQL (ADR 0031 item 2). Plan Section 11.3 allows one
lock-file change per branch, merged first. Check T-GATE-05 needs the project
table, the dependency groups and the lock file, with `uv lock --check` exiting
0. The workflow "Assignment 4 offline verification" pins ruff 0.17.6 and mypy
2.4.1 and runs them through uvx. An unconstrained resolution on 2026-11-20
picked several releases uploaded less than a day earlier, among them openai
3.57.0 and langgraph 1.2.24.

## Decision

1. `pyproject.toml` declares a virtual project: a `[project]` table with no
   runtime dependency and no build system, so uv installs dependency groups
   only. The application declares its own dependencies when it is written
   (M3).
2. Three dependency groups (PEP 735):
   - `dev`: ruff 0.17.6 and mypy 2.4.1, the workflow's pins.
   - `spike`: what the M1 spikes import. Only the plan's pin is exact: a2a-sdk
     1.3.1 with the extras `http-server` and `postgresql`. The other entries
     are unbounded and the lock fixes their versions: google-auth with
     `requests`, google-genai, httpx, httpx2, jsonschema, langgraph,
     langgraph-checkpoint-postgres, openai (the NVIDIA route serves an
     OpenAI-compatible endpoint), psycopg with `binary` and `pool`, pydantic
     and uvicorn.
   - `world`: what M2 asked for: pdfplumber 0.11.10, reportlab 5.1.0 and
     psycopg with `binary`, which the lock keeps at the same version as in
     `spike`.
3. `uv.lock` is the only source of exact versions. It is resolved for every
   platform and for Python 3.12 or later.
4. A cooling window: `[tool.uv] exclude-newer = "2026-11-13T00:00:00Z"`, seven
   days before the lock was written, so a release enters the lock only after a
   week in public. An exact pin chosen on purpose whose release falls inside
   the window is admitted by a date of its own: a2a-sdk until 2026-11-18
   (1.3.1 was uploaded on 2026-11-17) and ruff until 2026-11-20 (0.17.6 was
   uploaded on 2026-11-19). Moving the window is a reviewed change of its own.
5. The license of every locked package was checked (the review named under
   Source). The direct packages, and those that requested extras add, were
   checked in three places; the transitive ones in their metadata and
   packaged files; the Linux wheels that Cloud Run installs were inspected
   too. No license forbids this project's use. psycopg and its parts are
   LGPL-3.0-only; certifi, orjson and pathspec carry MPL-2.0. Several binary
   wheels ship without the notices of libraries they bundle, which matters
   only if an image or wheels are redistributed. reportlab bundles fonts under
   other terms, so a PDF that this project ships uses the standard fonts,
   which reportlab references without embedding them.
6. Open until M3: ADR 0016 puts the lock file in the submission archive and
   keeps the spikes out. When the application declares its dependencies, the
   `spike` group is removed or reduced, so that the archived lock names only
   what the release uses.

## Alternatives

- No cooling window: the lock would have taken openai 3.57.0 and langgraph
  1.2.24 within a day of their upload, and a compromised release would have
  entered the lock before anyone could notice.
- Exact pins for every direct dependency in `pyproject.toml`: they duplicate
  the lock, and every upgrade becomes a change in two files.
- A requirements file with hashes: a second tool next to uv, which the
  workflow already uses.
- One lock per group: the groups share psycopg, whose version must not differ
  between M1 and M2.

## Consequences

- Grading risk: low. Check T-GATE-05 can pass once the lock merges. Decision 6
  must be settled before M12; otherwise the archived lock lists spike packages
  that the release does not use.
- Technical risk: the window holds back fixes, security fixes included,
  published in the last seven days. Against the unconstrained resolution it
  moved back, among others, openai 3.57.0 to 3.50.0, langgraph 1.2.24 to
  1.2.21, google-genai 3.6.1 to 3.3.0 (which prints a SyntaxWarning on its
  first import) and pydantic 2.14.4 to 2.14.3. A fix needed inside the window
  is admitted by a date of its own and recorded like the two above. With the
  window in place, the workflow's uvx runs of ruff and mypy still resolve
  (checked with an empty cache). The workflow does not run `uv lock --check`
  yet; the root change of ADR 0031 item 3 adds the locked environment, which
  fails on a stale lock.
