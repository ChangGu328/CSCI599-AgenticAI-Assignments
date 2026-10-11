# Process Log

<!--
DRAFT FOR OWNER REVIEW. Sections 2 and 3 were drafted by Claude Code from the project
records (planning/prompts/, planning/decisions/, planning/evidence/, and
planning/AGENT_DEVELOPMENT_NOTES.md). Section 1 is the owner's text with factual
corrections. Revise everything into your own voice and confirm every statement
before submission. Section 4 must be written by the owner. Delete this comment when
you finish.
-->

## 1. AI Tools Used

Utilized OpenAI Codex (GPT-6 Astra) and Claude Code (Claude Opus 5.5) for task planning,
code implementation and testing, containerization, and CI deployment.

- **OpenAI Codex (Sept 24-30):**
  - Used the GPT-6 Astra model (Ultra thinking mode) for early-stage project planning.
  - Generated a comprehensive production and testing plan comprising eight phases (M0-M7), as documented in [MILESTONES.md](planning/MILESTONES.md).
  - Used Codex to establish the framework and generate the project's [AGENTS.md](AGENTS.md) file.
  - Handled M1-M5 implementation and addressed acceptance testing fixes for the MCP weather feature.
- **Claude Code (Sept 30-Oct 8):**
  - Used the Claude Opus 5.5 model to cross-audit the code and work produced by Codex after local M5 development was complete but prior to containerization and deployment.
  - Identified several issues in the Codex-generated code, documented in [REQUIREMENTS.md](planning/REQUIREMENTS.md) (ADRs 0018-0023), which Claude Code then fixed.
  - Following the fixes, managed the implementation of M5C, M6, and M7, and updated the draft [README.md](README.md) into the final delivery version based on actual project progress.
  - Claude Code repeatedly launched sub-agents using the same model to independently write held-out evaluation cases.

## 2. Development Narrative

I started on September 24 with an empty private repository. My first prompt to Codex
(translated from Chinese) was: "First create the project framework and write
`AGENTS.md`," with English-only, self-contained deliverables and automatic records
of my prompts and decisions. Codex drafted the milestone plan, and I reordered it
so that Docker came only after the local service worked and GCP came last.

From September 25 to 30, Codex built M1-M5: version checks, the FastAPI and
LangGraph service with native memory, the MCP integrations, an evaluator, and fault
tests. My third server was originally a read-only SQLite MCP. I replaced it:
"Replace the self-selected third MCP server in M3 with the Open-Meteo weather MCP,
which uses the free weather API and requires no API key." Weather and search
acceptance still failed several times before the answers were grounded properly.

Before containerizing, I asked Claude Code to cross-audit Codex's work against the
handout. It found that a 512-token output cap made detailed questions fail with
HTTP 502, and a held-out case failed because a quote dropped Markdown backticks. I
decided: "Directly remove the current output limit and also remove the tool
budget," leaving the 180-second deadline as the bound. A second audit found startup
and memory risks. I chose to report a Tavily outage in `/health` instead of
failing, and to expire idle sessions.

Docker exposed new problems, such as Python ignoring `SIGTERM` as PID 1, fixed with
`tini`. The handout's "us-west1 (Los Angeles)" is Oregon, so I deployed to
`us-west2`. Finally, I turned the sample notes into a Los Angeles trip plan so one
question uses all three servers, and pinned a patched MCP SDK after a new npm
advisory failed CI.

## 3. Verification Narrative

I did not accept a milestone on a single successful run.

- **Tests.** 563 offline tests (189 subtests) cover HTTP validation, memory, the tool
  loop, gateway schemas, and failure handling, along with ruff and strict mypy. GitHub
  CI reruns them on every pull request and also scans the Git history for secrets and
  audits the Python and npm dependencies.
- **Making MCP servers fail.** A real stdio fault server injects transport failures,
  server tool errors, and malformed responses through the production HTTP app. I
  started the service with an invalid Tavily key: `/health` reported `degraded`, and
  search returned `integration_unavailable`. The container was also started with no
  network.
- **Inspecting tool execution.** Each request logs its tool names, success, and token
  counts, never prompts. The live check matches every request against Cloud Logging.
- **Reference documentation.**
  - Search cases require an exact quote from the official page actually returned
    (FastAPI, React, Docker, NumPy).
  - Weather answers must match the returned Open-Meteo values.
  - In M1, dependencies were checked against official documentation; the archived
    `langchain-mcp-adapters` package was rejected in favor of `langchain.mcp`.
- **Held-out evaluation.** After the code was frozen, an independent agent wrote new
  questions that ran once. Four such runs failed:
  - a weather answer omitted the city name;
  - a quote dropped Markdown backticks;
  - the evaluator allowed only one search;
  - a quote was near-verbatim rather than exact.

  They were kept, not tuned away.
- **End to end.** The native service passed 22/22 checks, a hardened container 29/29,
  and the public Cloud Run URL 24/24, including memory recall and session isolation.

## 4. What I Learned

<!--
Owner-only section: 2-3 sentences in your own words on what the AI tools could not do
that you had to figure out yourself. The agent does not draft it, because it would
invent your learning. Decisions the records show you made, as candidate material:
- the build order: run everything locally first, then Docker, then GCP;
- replacing the SQLite server with Open-Meteo;
- removing the output and tool budgets instead of raising them;
- the P3 and P4 designs: report Tavily outages without 503, and expire idle sessions;
- choosing the handout's --set-env-vars credential method, and the Los Angeles region;
- turning the notes into a trip plan so the three servers work together;
- requiring independent held-out tests and keeping their failures.
-->
