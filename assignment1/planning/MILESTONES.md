# Assignment 1 Milestones

This is the execution plan, not a claim of implemented features. The current stage
is foundation work. Consult [STATUS.md](STATUS.md) for recorded states, the event
ledger for transitions, and `planning/evidence/` from the assignment root for reports.
Do not advance a milestone based solely on the presence of a plan or placeholder.

| ID | Milestone | Main outputs | Completion gate |
| --- | --- | --- | --- |
| M0 | Foundation | Self-contained directory, local instructions, English docs, workflow records, repository setup | Local checks and tests pass; standalone copy checked; exclusions reviewed; repository setup verified |
| M1 | Compatibility and deployment preflight | Selected dependency versions, compatibility evidence, resource readiness, lockfiles | Model tool calling, stdio MCP, remote MCP, native memory, and documented cloud prerequisites verified |
| M2 | HTTP agent and first cloud deployment | Real `/chat`, graph, OpenAI integration, native session memory, first service URL | Local and live basic requests, two-turn recall, isolation, runtime port, and controlled errors verified |
| M3 | Three real MCP servers | Filesystem, Tavily Search, Course Resources server, manifest, data | Genuine discovery and invocation demonstrated for each server; argument schemas validated |
| M4 | Agent reasoning evaluation | Semantic selection, no-tool path, chained calls, held-out questions | Actual model evaluations support appropriate selection and dependent multi-step behavior |
| M5 | Failure handling and security | Three required fault classes, resource limits, access restrictions, sanitized telemetry | Controlled fault tests pass; no unhandled crashes, secret exposure, or tested boundary violations |
| M6 | Release and cloud verification | Pinned image, tested revision, live acceptance evidence, measured cost notes | Final live URL passes the rubric scenarios and reasonable held-out queries |
| M7 | Final submission | Accurate README and diagrams, owner process narrative, standalone ZIP, release manifest | Empty-directory reproduction succeeds; English/secret/package review passes; submission items are complete |

## M0: Foundation

Create a framework for subsequent work without pretending the application exists.
The assignment directory contains its own instructions, planning files, workflow
utility, tests, configuration placeholders, and future application boundaries.

Acceptance evidence:

- The local workflow check and standard-library tests execute successfully.
- A copy outside the semester repository can execute the foundation checks.
- No parent file is needed by assignment-local scripts or documentation links.
- `.env`, credential files, caches, virtual environments, and build artifacts are
  excluded appropriately.
- Git repository configuration and the intended private remote are checked.
- The bootstrap prompt and foundational decisions are preserved in English.

M0 does not establish model compatibility, live MCP integration, or deployment.

## M1: Compatibility and deployment preflight

Verify the Python 3.13 baseline and select exact framework, adapter, MCP SDK, Python
patch, and Node versions using current official documentation and real compatibility
experiments. The earlier planning
discussion flagged adapter migration and SDK version drift; those observations are
not verified-current facts in this scaffold and must be checked now.

Confirm available model tool calling, credentials through safe local configuration,
Tavily access or an explicitly documented alternative, GCP project selection,
education credit/billing, relevant APIs, and public Cloud Run accessibility. Do not
log credential values. Do not silently alter account or billing configuration.

Produce a bounded compatibility report and lockfiles. A passing model call alone
does not prove protocol adapters and memory work together.

## M2: HTTP agent and early cloud path

Implement request validation, one reusable graph and checkpointer, session mapping,
the documented response shape, observability, and the no-tool response path. Build
the non-root container and deploy the first useful service early enough to expose
platform problems before the end of the project.

Verify same-instance memory and interleaved session isolation locally and on the
live service. Record instance/revision identifiers so memory limitations are clear.

## M3: Genuine MCP integration

Connect three separate servers, discover their actual tools, and call each over the
protocol. Package public or clearly labeled synthetic resource data locally. Check
that Filesystem and SQLite cannot read or change material beyond their intended
scope. Provide a purpose for the third server in the README.

Use unpredictable test fixture values to demonstrate that tool results were read
from actual sources rather than memorized answers. Keep fixture generation separate
from production data and never count an error-test double as a real integration.

## M4: Tool choice and multi-step behavior

Evaluate no-tool, single-tool, and dependent multi-tool tasks with real model calls.
Check tool names, argument shapes, dependencies between steps, and grounded final
facts instead of brittle exact wording. Reserve held-out variants until release.
Retain failures that informed fixes and document known limitations.

## M5: Failure handling and safety

Exercise connection failures, tool-execution failures, and malformed responses as
distinct categories. Verify bounded recovery, understandable outcomes, and the
ability to handle another request afterward. Test path boundaries, forbidden tool
use, arbitrary SQL rejection, prompt injection, input/output limits, and redaction.

## M6: Verified cloud release

Build a fixed artifact and record its source revision, lockfile digests, image
digest, and Cloud Run revision. Test the service from a client that does not rely on
the developer's existing cloud authentication. Verify three MCP servers, memory,
multi-step behavior, reasonable unfamiliar queries, and failure handling as safely
as the deployed environment allows. Record measured costs and test coverage limits.

## M7: Independent submission

Rewrite provisional README sections and all diagrams to describe the tested code.
The owner writes the required process narrative and personal reflection. Package
the assignment directly at the ZIP root, extract it to an empty directory, and run
only the supplied instructions. Check English content and sensitive files manually
as well as automatically. Record the final archive checksum and Brightspace items.

Keep the live service available through grading. Archive the completed milestone
evidence before moving attention to Assignment 2.
