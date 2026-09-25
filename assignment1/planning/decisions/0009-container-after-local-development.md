# ADR 0009: Containerize Only After Native Local Acceptance

- Captured at (UTC): 2026-09-25T21:57:54.887647+00:00
- Status: accepted owner sequencing decision; M5C is the agent-selected stage mapping.
- Source: [owner request](../prompts/2026-09-25T215754Z-container-after-local.md).
- Branch: `docs/a1-container-after-local`; starting revision: `4c47f3b30f7d689ea1e54fe1a9f9667150381055` from `origin/main`.
- Requirements: OWNER-07 through OWNER-11, DEPLOY-02, DEPLOY-03; all rubric criteria remain unchanged.
- Supersedes: the M2 container and M5 container-regression allocation in ADR 0008. Its final-stage GCP decision remains in force.

## Context and decision

The owner requests containerization after local development is complete and works.
M2-M5 therefore implement and verify the application directly on the local Python
and Node runtimes. M2 supplies HTTP and native memory, M3 all three real MCP servers,
M4 real model behavior, and M5 failure/security handling plus integrated native HTTP
acceptance. OpenAI and Tavily may still be used; native local does not mean offline.

Add M5C between M5 and M6, without renumbering existing milestones. Begin Dockerfile
implementation, image construction, container startup, and container-specific tests
only after M5 completion evidence establishes the full native application works.
Docker daemon availability must not block M2-M5. Existing container placeholders,
ignore rules, and documented release constraints remain protective scaffolding;
their presence is not container implementation or verification.

M5C must verify the slim multi-stage non-root image, injected PORT and binding,
installed MCP packages without startup downloads, bundled data, process cleanup,
and integrated application behavior through the local container. Record image and
source identities and repeat affected integration and security tests. Do not move
GCP builds earlier as a substitute for this local container gate.

M6 depends on completed M5C and retains GCP project/readiness, first deployment,
final live acceptance, cost disclosure, and service availability through grading.
M7 retains the final English documents and standalone submission. Preserve earlier
prompts, ADRs, evidence, and completed milestone states. This change adds only a
pending stage and revised dependencies; it does not claim any runtime work passed.

## Alternatives and consequences

Keeping the image in M2 conflicts with the new request. Combining containerization
and cloud deployment into one undifferentiated gate would obscure the local image
verification. M5C makes the ordering and separate acceptance evidence explicit
while preserving M6/M7 references and all grading requirements.

Container-specific problems may appear after native development; resolve them and
repeat affected checks in M5C before cloud deployment. Keep the application runtime
configurable during local development, without making Docker an early prerequisite.

## Evidence

The [immutable plan revision](../evidence/container-after-local-plan-20260925.json)
contains the old/new milestone definitions and this decision. M1 remains complete
under its recorded compatibility scope; M2-M7, including M5C, remain pending.
