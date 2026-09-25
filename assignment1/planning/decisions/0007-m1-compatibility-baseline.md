# ADR 0007: M1 Compatibility Baseline and Bounded Experiments

- Captured at (UTC): 2026-09-25T03:37:17.835713+00:00
- Status: agent-selected baseline within owner-authorized M1 work; online and cloud gates remain unverified.
- Milestone: M1; requirements: MCP integration, native memory, deployment readiness, OWNER-08 and OWNER-09.
- Source: [owner start request](../prompts/2026-09-25T032135Z-start-m1.md).
- Branch: `a1/m1-compatibility`.
- Starting main revision: `f6d0081da9681c47bf43e3e159b611edc466ef21`.

## Context and decision

Use Python 3.13.15, Node 24.21.0 LTS, uv 0.12.18, and exact Python/npm locks.
Select the maintained `langchain[mcp]` integration with `MCPAdapter`, FastMCP 4.0.9,
MCP 2.2.0, LangChain 1.4.2, and LangGraph 1.2.12. The old adapter repository was
archived on 2026-09-17 and its last inspected release constrained MCP below 2.
The selected adapter is beta. Preserve exact pins, run genuine protocol probes,
and require regression verification before future upgrades.

Keep standalone experiments separate from the production HTTP service. Use an
unpredictable public fixture, the discovered read tool, schema validation, and the
native `InMemorySaver` with distinct thread IDs. Offline deterministic checks prove
plumbing only; a separate bounded OpenAI experiment must verify the components
together. The forced compatibility tool call is not semantic-selection evidence.

Use `gpt-5.4-mini-2026-03-17` as the template candidate because official docs list
function calling and a fixed snapshot. Honor existing explicit model settings.
Actual account access and integrated behavior determine acceptance; no successful
model call or measured cost is claimed by this choice alone.

Use Tavily's documented keyless remote MCP mode for a free bounded exploration
when no local Tavily key is configured. If a key exists, use a header, never a
credential-bearing URL. Keyless access is rate limited and is not a production
quota guarantee. Retain only reviewed metadata, result counts and hashes.

Read local credential presence and selected-project prerequisites safely. Do not
change billing, APIs, IAM, account configuration, or deploy a service during this
preflight. Missing model access, project selection, credit or permission evidence
keeps the corresponding gate unverified. M1 remains in progress until its gates
are satisfied; no result is inferred from a plan or successful package import.

## Alternatives and consequences

The archived adapter plus MCP 1.x would avoid a beta integration but retain an
unmaintained compatibility boundary. Building a custom adapter would add more
assignment code and test burden. The maintained pinned adapter with a genuine
probe provides the narrower baseline for this project.

A local personal cloud server is unnecessary for M1. Cloud Build remains an
option when local Docker is unavailable, subject to later explicit deployment
scope. The final assignment will keep all runtime and verification commands inside
its own directory; root GitHub CI is only an automation layer.

## Evidence

- [Dependency installation, audits, hashes, and sources](../evidence/m1-dependency-verification.json).
- [Local tool and cloud prerequisite inspection](../evidence/m1-cloud-local-preflight.json).
- [M1 commands, experiment boundaries, and remaining gates](../M1_COMPATIBILITY.md).

A separate immutable snapshot is linked by the decision event. Preserve earlier
records; later verified online/cloud results must add new evidence.
