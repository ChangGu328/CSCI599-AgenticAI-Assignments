# Assignment 1 Milestones

This is the execution plan, not a claim of implemented features. Consult
[STATUS.md](STATUS.md) for the current milestone and recorded states, the event
ledger for transitions, and `planning/evidence/` from the assignment root for reports.
Do not advance a milestone based solely on the presence of a plan or placeholder.

[ADR 0008](decisions/0008-final-stage-cloud-deployment.md) records the owner's
final-stage cloud decision. M1 is compatibility only. M2-M5 complete local
implementation and acceptance. [ADR 0009](decisions/0009-container-after-local-development.md)
places containerization in separate M5C only after M2-M5 native local acceptance.
M6 owns GCP setup and deployment after M5C; M7 packages the verified release.
Container and cloud gates were moved, not satisfied or removed.

| ID | Milestone | Main outputs | Completion gate |
| --- | --- | --- | --- |
| M0 | Foundation | Self-contained directory, local instructions, English docs, workflow records, repository setup | Local checks and tests pass; standalone copy checked; exclusions reviewed; repository setup verified |
| M1 | Compatibility baseline | Selected dependency versions, lockfiles, real component compatibility evidence | Model tool calling, stdio/remote MCP, native memory, quality checks, and standalone reproduction verified |
| M2 | Native local HTTP agent and memory | Real `/chat`, graph, OpenAI integration, native session memory, documented local launch | Native local requests, two-turn recall, isolation, and controlled errors verified without Docker or GCP |
| M3 | Three real MCP servers | Filesystem, Tavily Search, pinned Open-Meteo server, wrapper schemas, attribution | Genuine discovery and invocation demonstrated for each server; argument schemas and bounded translations validated |
| M4 | Agent reasoning evaluation | Semantic selection, no-tool path, chained calls, held-out questions | Actual model evaluations support appropriate selection and dependent multi-step behavior |
| M5 | Failure handling and security | Three fault classes, resource limits, access restrictions, sanitized telemetry, complete native local application | Fault and boundary tests pass; full native HTTP acceptance covers all three MCP servers, behavior, and memory before containerization |
| M5C | Containerization after local completion | Slim non-root image, container launch instructions, image regression evidence | M5 complete; injected port, installed dependencies, data/permissions, process cleanup, and integrated container behavior verified |
| M6 | Final-stage GCP setup and deployment | Project/readiness checks, first deployment, pinned image/revision, live evidence, cost notes | M5C complete; cloud prerequisites verified; final unauthenticated URL passes rubric scenarios and reasonable held-out queries |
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

## M1: Compatibility baseline

Verify the Python 3.13 baseline and select exact framework, adapter, MCP SDK, Python
patch, and Node versions using current official documentation and real compatibility
experiments. The earlier planning discussion flagged adapter migration and SDK
version drift. The M1 evidence records the verified selections and compatibility
results; recheck them when upgrading dependencies or resolving a new mismatch.

Confirm available model tool calling, credentials through safe local configuration,
Tavily access or an explicitly documented alternative, genuine stdio and remote
MCP, native memory retention, and session isolation. Do not log credential values.
GCP project selection and readiness are M6 work under the owner's revised schedule.

Produce a bounded compatibility report and lockfiles, with passing local quality
checks and an assignment-only reproduction. A passing model call alone does not
prove protocol adapters and memory work together. Historical cloud-preflight
results remain evidence of their capture time, not a current completion gate.

## M2: Native local HTTP agent and memory

Implement request validation, one reusable graph and checkpointer, session mapping,
the documented response shape, observability, and the no-tool response path. Supply
and verify native local launch commands using the assignment's Python and Node
environments. Keep configuration explicit; Docker is not an M2-M5 prerequisite.
Do not implement the Dockerfile, build images, or run container-specific checks yet.

Verify two-turn recall and interleaved session isolation through the native HTTP
service. Record process identity so memory limitations are clear. Local model calls
may use OpenAI; local development does not mean an offline model. Container checks
belong to M5C and corresponding live-cloud tests remain mandatory in M6.

## M3: Genuine MCP integration

Connect three separate servers, discover their actual tools, and call each over the
protocol. Package public or clearly labeled synthetic Filesystem data locally.
Launch the pinned community Open-Meteo package from its installed entry point and
expose only bounded geocoding and forecast wrappers. Check that Filesystem cannot
read or change material beyond its intended scope and that callers cannot select
other weather tools, endpoints, or upstream parameters. Attribute the external
server and Open-Meteo data, and explain the third server's purpose in the README.

Use unpredictable test fixture values to demonstrate that tool results were read
from actual sources rather than memorized answers. Keep fixture generation separate
from production data and never count an error-test double as a real integration.

## M4: Tool choice and multi-step behavior

Evaluate no-tool, single-tool, and dependent multi-tool tasks with real model calls.
Check tool names, argument shapes, dependencies between steps, and grounded final
facts instead of brittle exact wording. Run independently authored held-out cases
after freezing the runtime and evaluator in M4; reserve new unfamiliar variants
for the later cloud release. Retain failures that informed fixes and document known
limitations. [ADR 0013](decisions/0013-m4-behavior-evaluation.md) defines the bounded
development/freeze/held-out procedure and [the M4 guide](M4_BEHAVIOR_EVALUATION.md)
explains the evidence boundary.

## M5: Failure handling and safety

Exercise connection failures, tool-execution failures, and malformed responses as
distinct categories. Verify bounded recovery, understandable outcomes, and the
ability to handle another request afterward. Test path boundaries, forbidden tool
and weather-parameter use, endpoint-override rejection, prompt injection,
input/output limits, location privacy, and redaction.

Before entering M5C, retain complete native local HTTP acceptance for the
three real MCP servers, native memory/recall/isolation, semantic selection, no-tool
responses, dependent tool calls, held-out local queries, and failure/security tests.
Prepare accurate local run instructions and review the evidence against requirement
IDs. A minimal M2 response is not the full local acceptance gate.

## M5C: Containerization after native local completion

Begin only after M5 confirms the complete native local application works. Implement
and build the slim multi-stage non-root image and document local container launch.
Resolve local Docker availability here. Verify injected `PORT`, `0.0.0.0`, installed
MCP executables without startup downloads, bundled data, read-only boundaries,
secret exclusions, and process shutdown. Keep existing protective ignore rules.

Repeat integrated HTTP, three-server MCP, native memory/recall/isolation, semantic
and chained tool behavior, and applicable fault/security checks against the image.
Record source, lockfile and image identities. A successful image build alone is not
acceptance. Fix container-specific regressions before proceeding to M6. Do not use
GCP builds or deployments as a workaround before local container acceptance.

## M6: Final-stage GCP setup, deployment, and live verification

Begin only after M5C container acceptance. Create/select the intended GCP project in
the authorized deployment stage; inspect lifecycle, billing and education credits,
required APIs, region, deployer/build/runtime permissions, and public-access policy.
Distinguish account readiness from credit availability. Record any necessary
configuration changes and resolve prerequisite failures before deployment. Recheck
current platform requirements rather than relying on earlier local-tool inventory.

Perform the first deployment here, then fix and verify cloud-specific issues before
calling the release complete. Build a fixed artifact and record its source revision,
lockfile digests, image digest, and Cloud Run revision. Test the service from a client that does not rely on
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
