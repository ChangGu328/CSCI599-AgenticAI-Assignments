# The Owner Approves the Anthropic Lock Pull Request and Claude Spend up to USD 25

- Captured at (UTC): 2026-11-21T04:08:00Z
- Source: project owner, current conversation; two answers chosen in a
  question dialog.
- Capture mode: verbatim. The answers are the English labels of options; the
  agent wrote the questions, the options and their descriptions, and the owner
  chose one option for each question.
- Capture note: both answers arrived together, shortly before this clock
  reading; their exact arrival time was not captured. No Claude call has been
  made.
- Milestone: M1 (spike A-3; check T-LLM-01; plan Section 11.3).
- Authority: explicit user decision, in answer to the agent's questions.
- Working branch: this record is kept on `a4/m1-risk-spikes` at `aae6b1b`; the
  lock change is on `a4/m1-lock-anthropic` at `2208f79`.

## Translated request

The first question, as the agent asked it: "Your route decision (no NVIDIA NIM,
Claude API preferred) means the A-3 bake-off needs the official Claude SDK. A
small lock branch swaps openai (used only by the excluded NIM route) for
anthropic 2.8.0 (Apache-2.0, released 2026-11-10, inside the cooling-window
rule). It is committed locally as 2208f79 with its license check, and all local
checks pass. Push it, open its pull request, and merge once CI passes?" The
options were "Push, PR and merge (Recommended)" and "Push and PR only". The
owner's answer:

"Push, PR and merge (Recommended)"

The second question, as the agent asked it: "The bake-off would add three
Claude models (claude-haiku-5-5, claude-sonnet-5-5, claude-opus-5-5): 50 cases
each with up to 2 attempts, plus a 2-minute rate probe. Worst case about USD 22
(Haiku ~0.4, Sonnet ~7, Opus ~15), expected well below that; this is on top of
the USD 3 for Gemini and inside the USD 45 cap. The harness refuses any
candidate whose worst case exceeds what is approved. What may the Claude part
spend?" The options were "Up to USD 25 (Recommended)", "Haiku and Sonnet, USD
10" and "Wait for the exact figure". The owner's answer:

"Up to USD 25 (Recommended)"

## Agent interpretation

Explicit in the owner's answers:

- The lock branch is to be pushed, a pull request opened, and merged once the
  workflow passes.
- The Claude part of the A-3 bake-off may spend up to USD 25, for the three
  Claude models named.

Agent reading, not the owner's words:

- The approval covers the branch `a4/m1-lock-anthropic`, pushed by its
  explicit name, its one pull request and its merge with a merge commit locked
  to the exact head, under the repository's conditions: the push gate passes
  immediately before the push, the workflow passes on the exact head, and an
  independent review finds nothing that blocks the merge; a fix within the
  same change needs no new approval.
- The bake-off's approved spend becomes USD 28 in all: USD 3 for the Gemini
  models (ADR 0035) and USD 25 for the Claude models, inside the cap of USD 45
  (ADR 0006, item 5). The harness keeps refusing any paid candidate whose
  worst case exceeds what is left. The paid run starts only after the Claude
  candidates are built and reviewed and the owner's Claude API key is in the
  local key file.
- The other questions of the side session (whether the USD 200 credit is
  credit for the Claude API, and whether to raise the cap) stay open; neither
  answer changes the approval above.

Not granted by the answers: any other push, pull request or merge, or spend
beyond the amounts named.
