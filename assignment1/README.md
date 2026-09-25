# CSCI 599 Assignment 1: Tool-Using Agent with MCP

**Status: M1 compatibility complete under the revised local-first plan.** Locked
dependencies and real model/MCP/native-memory probes have verified evidence.
The HTTP agent, custom SQLite server, and container remain unimplemented. M2-M5
cover native local development and testing without Docker. M5C containerization
begins only after the complete local application passes; M6 GCP setup and deployment
follow container verification, then M7 final submission. Consult
[the M1 completion report](planning/evidence/m1-completion-local-first-20260925.json)
and [ADR 0008](planning/decisions/0008-final-stage-cloud-deployment.md), with container
timing updated by [ADR 0009](planning/decisions/0009-container-after-local-development.md).

This directory is the complete Assignment 1 project and future submission root.
It must remain independently usable outside the semester repository. All submission
content is English. Read [AGENTS.md](AGENTS.md) for development rules and
[planning/STATUS.md](planning/STATUS.md) for generated milestone status.

## Available now

- Assignment-local requirements, milestones, test plan, and decision records.
- A standard-library workflow utility for checks, evidence recording, and status.
- An English-only documentation foundation and an honest process-log outline.
- Locked Python and Node dependencies, actual local MCP compatibility probes,
  framework-native memory checks, and explicit online preflight commands.
- Automated regression, lint, format, type, dependency, and secret checks.
- A structure for future application code, MCP servers, tests, and release evidence.

Compatibility probes do not establish that the final HTTP agent satisfies a rubric
criterion. M1 completion covers actual model, local/remote MCP, native memory,
locked dependencies, and quality/reproduction evidence. Cloud readiness is pending
in M6, not passed or waived. See [M1 setup and commands](planning/M1_COMPATIBILITY.md).

## Foundation setup and checks

Use Python 3.13, matching `pyproject.toml` (`>=3.13,<3.14`). No API keys, cloud account, or third-party packages are
needed for the foundation checks. Run these commands from this directory:

Install Git as well to run the ignore-policy regression tests. The assignment does
not need a Git checkout or semester root files for standalone verification.

```sh
python3 scripts/workflow.py check
python3 -m unittest discover -s tests -p test_workflow.py -v
python3 -m unittest discover -s tests -p test_ignore_policy.py -v
python3 scripts/workflow.py status
```

To record a verification command's start, finish, elapsed time, and exit status:

```sh
python3 scripts/workflow.py run --label foundation-tests -- python3 -m unittest discover -s tests -p test_workflow.py -v
```

The recorder does not persist command arguments, environment variables, stdout, or
stderr. Use a separate reviewed English evidence report when detailed results are
needed, then link its immutable snapshot from an event.

To record a meaningful change or decision:

```sh
python3 scripts/workflow.py record --kind change --summary "Describe the completed change in English"
```

See [planning/README.md](planning/README.md) for evidence handling and limitations.
The GitHub workflow is a convenience layer; the commands above are available without
the parent repository or GitHub.
See [the repository safety workflow](planning/REPOSITORY_SAFETY.md) for the agent
development loop, staged-content checks, secret scanning, and safe CI exports.

## Verified foundation

The initial foundation passed 18 tests both locally and in an isolated copy containing only
this assignment. Ruff 0.16.9 static and formatting checks, local documentation links,
standalone ignore rules, and explicit unimplemented-entry-point guards also passed.
See [the verification report](planning/evidence/foundation-verification.json) for
the exact scope and limitations. These results do not verify an agent runtime.

The subsequent [repository safety audit](planning/evidence/repository-safety-audit.json)
records expanded regression tests, ignore-policy path probes, secret scans,
standalone verification, and repository configuration limits. Historical evidence
is preserved; later results describe the code inspected during that audit.

## Proposed application

The agent will help a user find course resources, read local research notes, and
compare them with current web information. It will also answer general questions
without tools when a tool is unnecessary.

The intended HTTP contract is:

```text
POST /chat
Request:  {"query": "A user question", "session_id": "a-conversation-id"}
Response: {"response": "The final answer"}
```

The proposed stack is FastAPI, LangGraph, an OpenAI cloud model, a compatible MCP
client adapter, and a framework-native in-memory checkpointer. A process-level
checkpointer maps each request's `session_id` to a LangGraph `thread_id`. Memory is
required only while that Cloud Run instance remains alive.

| Proposed MCP server | Transport | Purpose | Planned restriction |
| --- | --- | --- | --- |
| Filesystem MCP | Local stdio subprocess | Read and search bundled notes | Dedicated read-only directory and allowed read tools |
| Tavily Search MCP | Remote Streamable HTTP | Retrieve current web information | Controlled endpoint, protected credentials, bounded results |
| Course Resources MCP | Local stdio subprocess | Query a bundled SQLite resource catalog | Read-only parameterized queries; no arbitrary SQL |

The third server earns coverage for the additional-server criterion and supplies a
structured lookup step before reading a note or searching the web. It must be a real
independent MCP server, not an ordinary Python helper counted as a server.

A representative multi-step task is: find a catalog entry about session memory,
read the linked local note, search current official guidance, and compare the two.
Production responses must come from genuine protocol discovery and invocation.

## Proposed system architecture

This diagram is a design proposal, not a record of a working implementation. Update
it after implementation and verify it against the release.

```mermaid
flowchart LR
    USER[User or grading client] <-->|POST /chat| API[FastAPI]
    subgraph CLOUD[Cloud Run container]
        API <--> GRAPH[LangGraph state graph]
        GRAPH <--> MEMORY[Native in-memory checkpointer]
        GRAPH <--> WRAPPER[MCP client wrapper]
        WRAPPER <-->|stdio| FS[Filesystem MCP]
        WRAPPER <-->|stdio| RES[Course Resources MCP]
        FS <--> NOTES[Read-only notes]
        RES <--> DB[Read-only SQLite catalog]
    end
    GRAPH <--> MODEL[OpenAI model: GPT-5.6 Sol verified in M1]
    WRAPPER <-->|Streamable HTTP| SEARCH[Tavily Search MCP]
```

## Proposed tool invocation flow

This diagram includes the return to reasoning after a tool result. No-tool answers
and bounded error recovery are part of the intended behavior.

```mermaid
flowchart TD
    INPUT[User query] --> ENTRY[Agent entry: restore session state]
    ENTRY --> REASON[LLM reasoning step]
    REASON --> SELECT{Tool selection}
    SELECT -->|No tool needed| FINAL[Final response]
    SELECT -->|Tool needed| VALIDATE[Validate permission and arguments]
    VALIDATE --> CALL[MCP tools/call request]
    CALL --> RESULT[MCP server result or controlled error]
    RESULT --> SYNTHESIS[LLM synthesis step]
    SYNTHESIS --> MORE{More information needed?}
    MORE -->|Yes, within limits| REASON
    MORE -->|No| FINAL
    FINAL --> SAVE[Save framework checkpoint and return response]
```

## Proposed deployment topology

The final deployment command and secret handling remain to be verified. Ordinary
configuration will use shell variables and `--set-env-vars`; the proposed secret
path uses Secret Manager to inject credentials as runtime environment variables.
Document the exact mechanism and its relationship to the course deployment example
after it is tested.

```mermaid
flowchart LR
    ENV[Local .env] --> NATIVE[Native local development M2-M5]
    NATIVE -->|Native acceptance passed| LOCAL[Local container verification M5C]
    ENV --> LOCAL
    NATIVE <--> LLM[OpenAI cloud model]
    LOCAL <--> LLM
    ENV -->|Non-secret values| SHELL[Shell environment variables]
    LOCAL -->|Container acceptance passed| BUILD[Release image build in M6]
    COMMIT[Source at a recorded Git commit] --> BUILD
    BUILD --> REGISTRY[Artifact Registry]
    REGISTRY --> SERVICE[Cloud Run service]
    SERVICE --> URL[Public HTTPS live URL]
    SERVICE <--> LLM
    SHELL -->|--set-env-vars| SERVICE
    SECRET[Secret Manager: proposed] -->|Runtime secret environment variables| SERVICE
```

## Runtime setup, run, and deployment

These instructions are pending implementation and verification. Do not treat the
foundation commands as an agent launch or deployment procedure.

M1 selects Python 3.13.15, Node 24.21.0, and exact dependency locks. Its guide
contains installation and probe commands. The configured model and remote MCP
passed bounded compatibility checks; full application behavior remains unverified.
M2 will provide tested native local launch instructions; M3-M5 complete local
integrations, evaluations, safety, and full HTTP acceptance without Docker. M5C
then implements and verifies the container, including integrated image regression.
Only after M5C passes will M6 create/select the GCP project, verify prerequisites,
deploy the first service, and run final live acceptance. Docker and a GCP project
are not prerequisites for M2-M5. M7 finalizes documentation and the standalone
submission.

Planned deployment requirements include:

- Read `PORT` and bind to `0.0.0.0`.
- Build a slim multi-stage image and run as a non-root user.
- Install MCP dependencies during image construction instead of at cold start.
- Use a cloud-accessible model, not a deployed local Ollama server.
- Start with one application worker, minimum zero instances, and maximum one
  instance; verify and document the limits of instance-lifetime memory.
- Use `us-west1` unless an actual project constraint requires a documented change.
  Region names and capabilities must be rechecked during deployment preflight.
- Keep the grading service available until grades are posted.

The final README must replace this section with verified setup, run, configuration,
deployment, smoke-test, and troubleshooting instructions, including the live URL.

## Verification plan

[planning/REQUIREMENTS.md](planning/REQUIREMENTS.md) maps every rubric criterion to
acceptance evidence. [planning/TEST_PLAN.md](planning/TEST_PLAN.md) defines tests for
real MCP traffic, semantic tool choice, multi-step reasoning, session memory,
failure handling, safe boundaries, and a standalone submission.

Foundation tests validate the scaffold and workflow. M1 adds pytest, Ruff, strict
typing for the new probes and app package, and genuine protocol experiments.
Production agent evaluations and Cloud Run checks remain later milestones.

## Cost disclosure

M1 probes keep online usage bounded and record executed modes and model token
counts when available. The configured follow-up used five model calls across one
failed attempt and one successful integration run, totaling 1,126 reported input
and 192 output tokens, plus one credential-backed Tavily search. See the
[configured-provider evidence](planning/evidence/m1-configured-provider-verification-20260925.json). Consult the latest preflight evidence to distinguish calls
actually made from unverified gates. No application build or deployment is claimed.
This is not an account-wide billing statement; eventual service costs remain
unmeasured. The keyless Tavily exploration endpoint is free and rate limited.

Before release, record the model and usage basis, Tavily usage, Cloud Run resources,
Cloud Build, Artifact Registry, and relevant logging/storage costs. Separate measured
costs from estimates and free-credit assumptions. Limit online evaluations and
per-request resource use. Budget alerts do not by themselves impose a hard spending
cap. No personal cloud server is required by the proposed design.

## Traceability and process log

Foundation evidence stays inside this assignment under `planning/evidence/`, with
the append-only event ledger in `planning/events/`. Each
meaningful work unit should link requirements, changes, test outcomes, and the
relevant Git revision. Generated events are append-only records; significant
corrections should be new events rather than edits that erase prior results.
Milestone definitions in `planning/milestones.json` contain no mutable status
fields. Status is derived from those definitions and milestone transition events.
The `status` command regenerates the Markdown view without changing definitions.

[PROCESS_LOG.md](PROCESS_LOG.md) is the required human-facing account, not a dump of
machine logs. The owner must author its final 200-300-word development narrative and
2-3-sentence personal reflection using actual evidence and their own voice.

## Submission packaging

The final ZIP must open directly to this assignment's canonical filenames and run
without any parent or sibling directory. Include the complete application, required
data, configuration placeholders, lockfiles, tests, documentation, diagrams, and
necessary sanitized evidence. Exclude credentials, `.env`, `.git`, virtual
environments, `node_modules`, caches, and unnecessary raw logs.

Before release, extract the ZIP into an empty directory and reproduce its checks,
build, and documented launch procedure. Record the Git commit, dependency-lock
digests, image digest, Cloud Run revision, test-run references, and ZIP checksum.

Brightspace requires the live Cloud Run URL, source ZIP, `PROCESS_LOG.md`, and
`README.md`. The deadline is defined in Brightspace and has not been recorded here.

## References and attribution

The course handout, *CSCI 599 Assignment 1 - Tool-Using Agent with MCP Integration*,
Fall 2026, is the requirement source. It is retained externally as read-only
reference material and is not redistributed by this scaffold.

The following are dependency and design references. Actual integration results are
recorded separately; a source link is not verification evidence:

- [LangGraph documentation](https://docs.langchain.com/oss/python/langgraph/overview)
- [LangGraph memory](https://docs.langchain.com/oss/python/langgraph/add-memory)
- [LangChain MCP integration](https://docs.langchain.com/oss/python/langchain/mcp)
- [Legacy MCP adapter repository (archived; not selected)](https://github.com/langchain-ai/langchain-mcp-adapters)
- [MCP Python SDK](https://py.sdk.modelcontextprotocol.io/)
- [Filesystem MCP server](https://github.com/modelcontextprotocol/servers/tree/main/src/filesystem)
- [Tavily MCP documentation](https://docs.tavily.com/documentation/mcp)
- [OpenAI model documentation](https://developers.openai.com/api/docs/models)
- [Cloud Run documentation](https://cloud.google.com/run/docs)

The Course Resources MCP server is planned as original assignment code. Record any
copied or substantially adapted external code in both source comments and the
process log. Update this list to identify exact implementations and versions used.
