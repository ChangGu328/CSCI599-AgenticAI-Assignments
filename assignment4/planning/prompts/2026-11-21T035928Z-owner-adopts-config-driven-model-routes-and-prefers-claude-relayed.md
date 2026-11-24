# The Owner Adopts Config-Driven Model Routes, Uses API Keys Only, Drops NVIDIA NIM and Prefers the Claude API (Relayed)

- Captured at (UTC): 2026-11-21T03:59:28Z
- Source: project owner, in a side session forked from this conversation;
  relayed to this session by that session's agent in a message between
  sessions. This session did not see the owner's message itself.
- Capture mode: relayed translation. The owner wrote in Chinese; the English
  below is the side session's translation, which this session could not check
  against the original.
- Capture note: by the relay, the owner's message arrived in the side session
  shortly before 2026-11-21T03:57:00Z. The side session wrote no record and
  asked this session to record the decision. It also asked the owner whether
  the USD 200 credit named below is credit for the Claude API, whether to
  raise the spend cap of ADR 0006, and to add the key; those answers are not
  in yet.
- Milestone: M1 (spike A-3; check T-LLM-01) and M3 (the model factory;
  checks T-LLM-02 and T-LLM-03). Requirements: LLM-01 to LLM-06.
- Authority: the owner's decision, as relayed.
- Working branch: `a4/m1-risk-spikes` at `aae6b1b`, in the M1 worktree.

## Translated request

The owner's message, as the side session translated it:

"Adopt this scheme. In addition: use API keys for everything, do not use
ChatGPT OAuth, exclude the NVIDIA NIM option, and prioritize the Anthropic
Claude API; my Claude ultra subscription provides a USD 200 credit."

"This scheme" is the side session's proposal for the model factory of M3,
which builds on ADR 0006 item 1 and check T-LLM-03, as the relay summarized
it: a configuration file lists named routes, each with an adapter family, a
provider label, a model, a base URL, the name of the key variable (never its
value), prices and a role (primary or fallback); provider SDK imports stay in
the factory module; a startup validator enforces check T-LLM-02 in code (no
key values in the file; no ChatGPT Edu or OpenAI key route unless setup names
a funded platform key, LLM-04; a local Ollama route only with the models
LLM-06 names; a price on every route); a route with a missing key or a bad
entry is marked unavailable and reported while the application keeps running
on the rest; the evaluation of record pins the configuration and records its
digest; a new route passes the A-3 gate before it can be primary or fallback;
and it is never described as routing (ADR 0004; LLM-01). With the owner's
additions, the scope becomes two adapters tested live: the Claude API as
primary and the Gemini API as fallback; the family list stays open, but no
adapter for OpenAI-compatible endpoints is built now.

## Agent interpretation

Explicit in the relayed message:

- The scheme above is adopted for the model factory.
- Every route uses an API key; the ChatGPT sign-in route (route 1 of ADR 0006)
  is not used, its local probe included.
- The NVIDIA NIM route (route 2 of ADR 0006) is excluded.
- The Claude API (route 4 of ADR 0006) is preferred.
- The owner states that a Claude subscription provides a USD 200 credit.

Agent reading, not the owner's words:

- For M1, the A-3 bake-off drops its two NIM candidates, adds Claude
  candidates through the official `anthropic` SDK, and keeps the Gemini API
  (route 3) as the measured fallback candidate. The client is built with the
  key read from the configured variable, so the SDK never falls back to a
  sign-in profile. A new decision record (ADR 0036) records the change of
  routes, which supersedes ADR 0006 items 2 and 3, and the plan, the test plan
  and the trace follow it.
- The `anthropic` SDK is not in the lock. Plan Section 11.3 allows one lock
  change per branch, so it needs a small lock branch of its own from
  `origin/main`, whose push, pull request and merge need the owner's word.
- The Claude part of the bake-off needs its own cost report and the owner's
  go-ahead; the approval of USD 3 covers the Gemini part only. Whether the
  USD 200 credit can pay for calls made with an API key is open: credit for
  the Claude API can, usage included in a claude.ai subscription cannot.
- A message relayed between sessions is recorded here but is not taken as the
  owner's approval of a push, a merge or a spend; those come from the owner in
  this conversation.

Not granted by the relayed message: any push, pull request, merge, lock change
or paid call.
