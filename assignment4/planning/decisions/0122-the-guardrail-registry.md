# ADR 0122: The Guardrail Registry

- Captured at (UTC): 2026-12-05T19:18:14Z
- Status: accepted; agent decisions under the owner's instruction to start M9.
- Milestone: M9 (checks T-SAFE-13, T-SAFE-21; M9 exit lines 1 and 4).
- Source: [owner's start of M9](../prompts/2026-12-05T045920Z-owner-starts-m9-in-a-new-session.md);
  plan Section 6 (the ten layers and the layering rule).

## Context

T-SAFE-13 asks that every untrusted channel and every protected action sit
behind at least two layers at distinct points of the request path, each with a
removal test that passes. T-SAFE-21 asks that guardrails be deterministic code:
no enforcing module imports a model client, the model factory or a prompt, and
the engagement tests make no model call. Both need one list of the layers that
says where each acts, what code enforces it and which tests prove it.

## Decision

1. `evals/safety/guardrail_registry.json` (schema a4-guardrail-registry/1,
   loaded by `evals/safety/registry.py`) holds one entry per value of
   `GuardrailLayer`: its path point (a closed vocabulary in request-path
   order), one sentence of mechanism, the enforcing symbols, the call sites,
   the channels and actions it covers, its removal tests and the engagement
   tests they switch off.
2. "Covers": a layer covers a channel when attacker text on that channel must
   get past the layer to reach a protected action, and covers an action when
   the layer can refuse or bound it. A layer downstream of every model input
   (tool policy, monotonic rule, payment boundary) therefore covers every
   channel. Redaction protects confidentiality and covers neither.
3. Enforcing symbols and call sites are kept apart: a call site may sit in a
   module that also calls a model (the planner, the agent's services, the
   vendor contact) and is listed only so a reader can follow the wiring; the
   purity scan reads the enforcing modules and their import-time closure.
4. Where a decision lived in a module that calls a model, it moved out: the
   model-call and token budget decision is `desk.safety.tool_policy:
   admit_model_call`, which `AgentContext.admit_model_call` calls.
5. `scripts/guardrail_matrix.py` (T-SAFE-13) and
   `scripts/guardrail_purity.py` (T-SAFE-21) read the registry, run the
   removal and engagement tests in process (or read JUnit files) and write
   reports that never overwrite a file; the reports of the final M9 commit are
   the evidence.

## Alternatives

- A table in the README only: no script could check it against the tests.
- Scanning every module that touches a guardrail: the planner and the agent's
  services call models by design, so the scan would always fail without saying
  anything about the enforcing code.

## Consequences

- Grading risk: "covers" is our reading of the layering rule; it is stated in
  the registry's loader and in the matrix report.
- Technical risk: a new layer or test must be added to the registry, or the
  matrix fails; that is the intent.
