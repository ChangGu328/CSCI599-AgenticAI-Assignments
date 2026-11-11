# ADR 0020: Local Model Is gemma4:e2b-mlx at a 64K Context

- Captured at (UTC): 2026-11-11T11:09:37Z
- Status: accepted by the pre-registered rule of ADR 0006 (any miss of the
  latency gate switches to E2B before evidence is collected). The owner named
  the two mlx tags to test.
- Relevant milestone: M1; affects M2, M7, M8, M10.
- Source: [M1 start](../prompts/2026-11-11T105606Z-start-m1-provisional-restart-lighter-checks.md);
  evidence `planning/evidence/m1-s4-gemma-latency-20261111.json`.
- Decision ID: D20. Amends D5 (ADR 0006).

## Context

ADR 0006 chose gemma4:e4b with a numeric gate. The owner's laptop has
gemma4:e2b-mlx and gemma4:e4b-mlx installed and the owner asked to verify with
those two. Hermes needs a context of at least 64000 tokens.

## Decision

1. The local model is `gemma4:e2b-mlx`, served through a variant with
   `num_ctx 65536` (name `gemma4-a3:e2b-mlx`; the Modelfile will live in the
   repository).
2. `reasoning_effort: "none"` is sent for local requests.
3. e4b is not used: on a 23809-token prompt it took 103.1 s first and 37.2 s
   repeated, and swap grew by about 2.7 GB; e2b took 26.4 s and 12.6 s with about
   0.25 GB of swap growth.

## Alternatives

- e4b with a smaller prompt or tool list. Not chosen: the web UI gives up at
  120 s and the video has a 12-minute cap; the margin is too small on 16 GB.

## Consequences

- Grading risk: none from model size; the handout says E2B carries no penalty.
  Output quality of E2B is lower, which the performance comparison report must
  measure and state.
- Technical risk: these are direct Ollama calls, one run each. The full agent
  turn through the web UI over Tailscale is still to be measured; if e2b also
  misses there, the tool list is trimmed and the model kept loaded.
