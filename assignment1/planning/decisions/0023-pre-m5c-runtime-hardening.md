# ADR 0023: Pre-M5C Runtime Hardening

- Status: accepted. Items 3 and 4 follow designs the owner chose; the other items are
  agent implementation choices within the owner's instruction to fix P1-P8.
- Owner prompt: [fix the pre-M5C findings](../prompts/2026-10-02T000335Z-fix-pre-m5c-findings.md).
- Findings: [pre-M5C audit report](../evidence/pre-m5c-audit-20261001.json).
- Decision snapshot: [hardening decision](../evidence/pre-m5c-hardening-decision-20261002.json).
- Branch: `fix/a1-pre-m5c-findings`.
- Amends [ADR 0021](0021-cloud-run-readiness-and-integration-health.md) decisions 3 and 5
  and corrects the memory claim in
  [ADR 0022](0022-deadline-aware-answers-and-quotation-notice.md) decision 2.

## Context

The pre-M5C audit found these problems:
- P1: an empty environment value failed startup, while the same empty value in `.env`
  meant the default. Both the handout's `source .env` flow and `docker run --env-file`
  produce empty environment values.
- P2: `InMemorySaver` keeps every checkpoint version, so retained memory grows
  quadratically with turns. ADR 0022 compaction shrinks only the live state.
- P3: a Tavily outage stops startup, and with a liveness probe it causes a crash loop.
- P4: the session table never evicts, so 128 session IDs lock out new users.
- P5: an Open-Meteo no-match reply is reported as a malformed response.
- P6: the truncation notice names a configured output limit that production lacks.
- P7: a malformed tool call from the quotation correction returns HTTP 502.
- P8: the documentation had drifted from the code.

## Decision

1. **Empty settings mean the default.** An environment value still takes precedence
   over `.env`. Whichever one applies, an empty or blank value now means the
   documented default. For the optional budgets the default is no limit, so an
   empty environment value still overrides a `.env` budget.
2. **Keep only the latest checkpoint.** `PruningInMemorySaver` subclasses LangGraph's
   `InMemorySaver` and implements the framework's `prune` contract
   (`keep_latest` and `delete`). After each invocation, inside the session lock,
   the agent prunes that thread to its latest checkpoint and the channel blobs it
   references. The graph has no `DeltaChannel`, so older checkpoints are not needed.
   ADR 0022 compaction bounds the live state and the model context; this pruning is
   what bounds retained process memory.
3. **Tavily failures do not take the service down** (owner design).
   - If Tavily discovery fails after its three attempts, the service starts anyway.
   - `tavily_search` stays visible to the model, but every call returns
     `integration_unavailable` without contacting Tavily, so the model can say
     search is unavailable instead of silently skipping it.
   - `/health` reports `tavily` as `unavailable` with status `degraded`, but answers
     HTTP 200.
   - The same applies after three consecutive runtime transport failures. Restarting
     an instance cannot repair a remote service, so only a failed local stdio child
     returns HTTP 503.
   - A missing or malformed Tavily credential is still a startup configuration error.
4. **Idle sessions expire** (owner design).
   - `A1_SESSION_IDLE_SECONDS` (default 1,800, range 60-86,400) sets the timeout.
   - Each admission removes sessions that are idle longer than that and not in use.
   - Removal deletes their LangGraph thread, so their ID starts a new conversation.
5. **No geocoding match is an empty result.** An Open-Meteo reply without `results` and
   without `error` becomes a successful empty result list.
6. **Neutral truncation notice.** The notice now says the answer reached the output or
   time limit for the request.
7. **The draft survives a failed correction.** Once a quotation draft exists, the single
   correction replaces it only when it returns a text answer that satisfies the
   quotation contract. Any other outcome returns the draft with the quotation notice,
   including:
   - a tool call or malformed tool call;
   - unusable content;
   - an answer that still fails the contract;
   - a provider error.
8. **Documentation matches the code.** The README flow diagram, status line, and
   PROCESS_LOG tool list are updated. ADR 0021 and 0022 receive status notes.

## Alternatives

- Treat every empty value as unset, falling back to `.env`: rejected. The evaluators
  rely on an empty environment budget overriding a `.env` budget.
- Use `durability="exit"` instead of pruning: rejected. It still keeps one full
  message list per turn, so growth stays quadratic.
- Hide `tavily_search` when Tavily is unavailable: rejected. The model could then
  answer current-information questions without saying search was unavailable.
- Rediscover Tavily inside a request: rejected. MCP contexts must exit in their owning
  task (ADR 0021), and a per-request session would add a second invocation path.
- Evict the least recently used session only when the table is full: rejected in
  favor of the owner's idle-timeout design.

## Consequences

- An instance whose Tavily discovery failed keeps search unavailable until it is
  replaced; Cloud Run replaces idle instances. A remote session that stays broken is
  reported but not restarted automatically.
- A conversation idle for more than 30 minutes by default is forgotten.
- LangGraph state history for a session holds only the latest checkpoint.
- Runtime and test changes require the ADR 0013 cycle before acceptance.
