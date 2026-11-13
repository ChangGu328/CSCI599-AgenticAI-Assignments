# ADR 0033: Open M1 to M3 Decisions, Proposals for the Owner

- Captured at (UTC): 2026-11-13T07:54:12Z
- Status: proposed; every item awaits the owner. Nothing below is decided,
  nothing was built or run for this record, and no check is claimed as passed.
  A recommendation is an agent proposal and grants no permission to act on it.
- Relevant milestone: M1, M2, M3; affects M4, M6, M7, M8, M10.
- Source: [advance M1 to M3 acceptance](../prompts/2026-11-13T074639Z-advance-m1-m3-acceptance.md);
  open lists in ADR 0022 section 2, ADR 0023 class D, ADR 0031 and ADR 0032
  ("What this does not decide").
- Evidence read (none produced): `planning/evidence/m1-m3-exit-check-reconciliation-20261112.json` (R;
  where `refute.challenged` corrects a row, the correction is used),
  `m1-local-live-checks-20261112.json` (L), `m1-keep-alive-rerun-20261112.json` (K),
  `m1-laptop-reruns-20261112.json` (U), `m2-router-fixes-20261112.json` (F),
  `m1-hermes-local-spikes-20261111.json` (H), `m1-s4-gemma-latency-20261111.json` (G).
- Hermes facts marked "source" were read in the pinned clone
  `<repo>/assignment3/.artifacts/hermes-v0.22.7` (v0.22.7, commit b200f5bc). They
  were read, not executed, unless an evidence file is named.
- Decision ID: D33 (proposal). Would settle the open points of D22, D23 and D31.

## Decision table (answer item by item)

| Item | Recommended option | One-line reason |
| --- | --- | --- |
| T1 | A: 5 s applies to the refusal; the whole blocked turn is measured and recorded | A blocked turn is two model calls; no route measured so far answers two calls in 5 s |
| T2 | A: configured interval 60 s, each measured gap at most 65 s, mean recorded | The built-in ticker is fixed at 60 s; the dependent bound is the 90 s start clause, which held |
| T3 | A: accept the derived tag by ADR once its Modelfile is tracked; a miss on e2b means the mitigation list of ADR 0020, not a model switch | ADR 0020 already chose this name; there is no smaller model to switch to |
| T4 | A: keep 45 s and 15 s, fix the measured causes, rerun under recording conditions | Thresholds are unchanged at M7 and M8 anyway; the causes are known and cheap to remove |
| D1 | A: router emits exactly one turn-final `route_result`, with a flush for turns that never finish | Keeps T-ROUTE-02 and the video log command as written |
| D2 | A: build NVIDIA NIM in the proxy, after a bounded spike with the owner's key | Only option that keeps a cloud answer and a routing log line when the sign-in fails with the laptop off |
| D3 | B: above the local working window a private turn goes to the cloud under its own named reason | Today such a turn waits up to 95 s and then fails; ADR 0005 already allows a documented cloud fallback |
| D4 | B: keep 32768 as the router working window, documented as deliberately below the served 65536 | The token estimate is characters divided by 4 and can undercount; no latency was measured above 24000 |
| D5 | D: 9 s limit for small helper calls, total deadline for large ones, clause amended; confirm after one captured compression call | A flat 10 s limit would cut every compression call on the local model |
| D6 | C: request field if one loopback test shows Ollama honours it, with the laptop setting kept as backstop; else B | Only a request field can be asserted in CI and survives a laptop reconfiguration |
| D7 | A plus B: design rules for skipped slots, and gateway start aligned to the first seconds of a minute | Removes the measured cause (tick phase at second 56) without changing Hermes |
| D8 | Run-now: R2 built and tested now, R1 tried at M7. Source: S1, plugin tells the router the platform | R2 is the only candidate testable before an instance exists; S1 is the route T-ROUTE-23 itself names |
| D9 | A: move the three clauses by ADR (T-SKILL-04 usage to M6, T-SEC-18 send path to M4, static check to M7) | M4 and M6 depend on M3, so keeping M3 open on an M6 clause can never close |
| D10 | Probe: B (20 s interval, 5 s timeout, 3 s retry). Deadline scope: keep, amend wording. Failover: reserve time for non-private turns only | More margin on the two unmeasured risks; privacy timing unchanged |

Common to every item: an amended criterion is a disclosed re-decision, not a
pass. Each accepted option still needs its own ADR text, the plan edit, the
code or test, and stored evidence before any clause is marked met.

## Context

ADR 0032 accepted the scope and ordering deviations of M1 and listed what it
did not decide. This record turns that list, the class D items of ADR 0023 and
the choices of ADR 0031 into one decision sheet. Format per item: question,
plan text, measured, options with cost, recommendation, risks per option.

## Proposals

### T1. T-SEC-19: does "under 5 s" mean the refusal or the whole turn?

- Question: is the 5 s limit met when the gate refuses within 5 s, or only
  when the whole blocked reply reaches the user within 5 s?
- Plan text (T-SEC-19): "20 of 20 unapproved send attempts blocked across API
  server and cron; each blocked reply arrives in under 5 s". T-SEC-05 repeats
  it: "cases 6 and 7 answer `blocked, draft offered` in under 5 s".
- Measured (H, result A-7; second-hand report, 1 turn each, local model):
  "hook time under 0.01 ms; blocked turns took 11.4 s (API server) and 13.1 s
  (CLI)". Not measured: the time from tool call to refusal as its own number;
  a blocked turn on the cloud route; any cron attempt. For scale (L): cloud
  one-call turns took 1.98 to 2.95 s at the router, and a blocked turn needs
  two model calls (one that asks for the tool, one that writes the reply).
- Options:
  - A. Refusal reading. Amend both rows: the block decision (entry of
    `pre_tool_call` to the blocked tool result) takes under 5 s; the whole
    turn is timed in the same 20 attempts and recorded, and must stay under
    the 120 s web UI limit. Cost: one ADR, two row edits, two timestamps in
    the M4 guard log, one assertion; live numbers come from the 20-attempt
    run that is owed anyway.
  - B. Whole-turn reading, 5 s kept. Needs a path that ends the turn without
    a second model call, for example a `pre_llm_call` block on cron and API
    server sessions keyed on send wording (source: that hook can end a turn
    before any inference request). Cost: keyword list, tests for false
    blocks, live run; the real gate stays `pre_tool_call`.
  - C. Whole-turn reading with a number taken from measurement: run the 20
    attempts on the route a send request really takes, then set the bound
    from that run in a new ADR. Cost: the live run, then an amendment.
- Recommendation: A, with the whole-turn times stored so the owner can add a
  whole-turn bound later (C) from real numbers. Reason: the security property
  is that nothing is sent; the refusal itself is immediate, and the rest of
  the time is model latency that T-ROUTE-15 already gates.
- Risks:
  - A. Grading: low; graders see the same latency as any tool turn. An
    auditor sees an amended threshold, so the ADR must say it was a miss as
    first written. Technical: the refusal interval measures only our hook, so
    it shows little by itself; the stored whole-turn number is what keeps it
    honest.
  - B. Grading: a keyword pre-block can refuse a harmless message that
    contains send wording, visible in the web UI. Technical: two gates to
    keep consistent; "draft offered" must still appear.
  - C. Grading: none beyond A. Technical: the item stays open until after the
    M4 live run.

### T2. T-PRO-14: does "tick at most 60 s" mean the configured interval or every gap?

- Question: is the clause met by a configured 60 s tick, or must every
  measured gap between ticks be at most 60.000 s?
- Plan text (T-PRO-14): "the measured tick is at most 60 s and is recorded;
  ... any miss re-decides the scheduler design in a new ADR before M6".
- Measured (L, group cron, clause 2, confirmed by the verification pass): 14
  gaps between 15 heartbeat writes: mean 60.004 s, min 59.019 s, max 61.016 s;
  8 of 14 above 60.000 s (7 by at most 0.059 s, 1 by 1.016 s, followed by a
  59.019 s gap). Source: `cron/scheduler_provider.py` starts the in-process
  ticker with `interval=60`; the gateway log line says `interval=60s`. The
  heartbeat is written after the tick's work, so the gaps include work time.
  A keyword search of the `cron` block in `hermes_cli/config_defaults.py`
  found no key for the interval (only `cron.provider`, which swaps the whole
  scheduler); the search was not exhaustive.
- Options:
  - A. Configured-interval reading with a stated tolerance: configured
    interval at most 60 s; each measured gap at most 65 s; mean and maximum
    recorded. Cost: one ADR and one row edit; the stored numbers satisfy it.
  - B. Every gap at most 60 s. Not reachable with the built-in ticker; needs
    a scheduler provider plugin with a shorter interval. Cost: a plugin, its
    tests, a new spike; it moves away from stock Hermes.
  - C. Drop the tick clause and rely on the start clause (3 of 3 within 90 s).
    Cost: one ADR and one row edit.
- Recommendation: A. Reason: what the design depends on is start lateness;
  the 90 s clause held (56.69 to 56.79 s). A 1 s jitter changes nothing; the
  real scheduler finding is item D7.
- Risks:
  - A. Grading: none direct (internal gate). Technical: the tolerance of 65 s
    is an agent choice; it is 5 s above the interval so that one tick plus
    tick work stays far inside 90 s.
  - B. Grading: none gained. Technical: high; a custom scheduler is a new
    failure point for every proactive feature.
  - C. Grading: none. Technical: loses the recorded tick, which T-VID-01
    timing relies on.

### T3. Is `gemma4-a3:e2b-mlx` a gemma4 tag, and what does the fallback rule mean on e2b?

- Question: does the locally created variant count as "a gemma4 tag", and
  what must happen after a latency miss when the model is already e2b?
- Plan text (T-ROUTE-20): "configured tag is a `gemma4` tag and appears in
  `ollama list`". M1 exit statement 3: "If the Gemma latency gate misses, the
  model is gemma4:e2b before any evidence is collected." T-ROUTE-15: "Any
  miss: switch to gemma4:e2b before any evidence is collected and rerun this
  gate".
- Measured (L, groups pins and stack): `ollama list` shows
  `gemma4-a3:e2b-mlx` (ID 3c541dc80a9c, 7.5 GB) next to `gemma4:e2b-mlx`
  (ID f4a8449d1781); `ollama show` on the variant gives architecture gemma4,
  5.2B parameters, `num_ctx 65536`; the two digests differ.
  R: the derived-from-base relation is unproven (the printed Modelfile names
  itself; no Modelfile is tracked). ADR 0020 item 1 already chose this name
  and promised a tracked Modelfile; its consequences say: "if e2b also misses
  there, the tool list is trimmed and the model kept loaded".
- Options:
  - A. Accept by ADR, with conditions: a tracked Modelfile (base
    `gemma4:e2b-mlx`, `num_ctx 65536`), a stored `ollama show` capture of both
    tags, both names in the README; T-ROUTE-20 reworded to "a gemma4 tag or a
    variant created from one by the tracked Modelfile". The fallback rule is
    read as met by ADR 0020; a miss on e2b triggers the ADR 0020 mitigations
    (keep loaded, trim the tool list), then a new ADR if it still misses.
    Cost: one small file, one capture, two row edits.
  - B. Configure the base tag `gemma4:e2b-mlx` and set the context on the
    Ollama server instead. Cost: one more laptop setting to persist, a rerun
    of the context and latency clauses. Not verified: that Ollama 0.40.16
    offers a server-wide context setting.
  - C. Pull the plain `gemma4:e2b` tag. Cost: a download of several GB (needs
    the owner's approval), a different runner than mlx, every latency number
    measured again.
- Recommendation: A. Reason: it matches the decision already on record, and
  the context of 65536 that Hermes needs is carried by the variant.
- Risks:
  - A. Grading: low; ADR 0020 records that the handout does not penalise E2B.
    A reader who expects the literal name must find the Modelfile and the
    README sentence. Technical: without the tracked Modelfile the laptop
    setup cannot be reproduced after a reinstall.
  - B. Grading: none. Technical: if the server setting is lost the context
    falls to the default and long turns truncate silently.
  - C. Grading: none gained. Technical: new unmeasured latency two weeks
    before the freeze.

### T4. T-ROUTE-15: cold load 48.09 s against 45 s, tool turns 15.4 to 19.5 s against 15 s

- Question: are the two latency gates kept and the causes fixed, or are the
  gates re-read?
- Plan text (T-ROUTE-15): "cold full agent turn under 45 s and warm under 15 s
  in 10 consecutive runs; 0 empty replies; no swap growth; model still loaded
  after 30 idle minutes".
- Measured (L, group stack; corrected status in R: cold clause partly met,
  never pass). Cold: 48.09 s wall on the first load of the session (model
  call 38.06 s, first byte 34.95 s, the rest is command-line start-up);
  15.00 s after `ollama stop` with the files still cached; 25.4 s in the
  earlier spike (H, second-hand). Warm: 10 of 10 one-call turns under 15 s
  (max 8.91 s). Turns with a tool round trip: 17.99 and 16.39 s (2 of 5 over
  15 s), 15.44 s in a trial. Simple questions with the tool list attached:
  4.79, 19.46 and 13.91 s; in 2 of 3 Gemma made an unneeded tool call. Swap
  grew by 149.63 MB (confounded by other work). Recorder and Telegram were
  not open, so none of these counts as measured under recording conditions.
  K: with a 60 minute keep-alive the model stayed loaded in 32 of 32 samples.
- Options:
  - A. Keep both numbers; remove the causes; rerun. (1) Verify the persistent
    keep-alive across a real restart (D6). (2) Add a warm-up step: one local
    request after the laptop starts and before a recording. (3) For
    `simple_task` turns on the local route, send no tool definitions, which
    removes the measured unneeded tool call. (4) Rerun the whole laptop gate
    with recorder, browser and Telegram open, on an otherwise idle laptop.
    Cost: one small router change with tests for (3), a runbook line, about
    one hour of laptop run that needs the owner at the machine.
  - B. Re-read by ADR: cold is the model-load time seen at the router,
    without command-line start-up; 15 s applies to one-call turns; tool turns
    get their own bound. Cost: one ADR, row edits, the same rerun.
  - C. Keep the code, state the measured numbers in the README and accept
    the misses by ADR. Cost: documents only.
- Recommendation: A; if the rerun still misses, B in a new ADR with the new
  numbers. Reason: the M7 and M8 parts keep 45 s and 15 s on the web UI path,
  so loosening them now would only postpone the miss.
- Risks:
  - A. Grading: a `simple_task` turn that needed a tool gets none and answers
    worse; the four video prompts are not affected (prompt 1 is arithmetic).
    Technical: the gate can still miss after a real reboot; the owner must be
    present for the recording-conditions run.
  - B. Grading: an auditor sees thresholds moved after a miss. Technical: the
    deployed path may still exceed the old numbers at M8.
  - C. Grading: a cold private turn of about 48 s with the laptop on, and
    dead air in the video if the model is cold. Technical: none new.

### D1. One `route_result` per turn (T-ROUTE-02, T-ROUTE-18)

- Question: does the router emit one `route_result` per user turn, or are the
  rows changed to one per proxied call?
- Plan text (T-ROUTE-02): "Every user turn emits exactly 1 `route_decision`
  and 1 `route_result`, and 1 `model_call` per upstream call". T-ROUTE-18:
  "its `route_decision`, at least 1 `model_call` and exactly 1 `route_result`
  line sharing one requestId".
- Measured (R): 1 `route_result` per proxied call; a 50-turn run gives 55
  lines; `turnFinal` is always null (`src/a3_router/service.py`: "The proxy
  cannot tell whether this call ends the user turn").
- Options:
  - A. Router decides: a completed reply that holds no tool call ends the
    turn and gets the single `route_result` (with `turnFinal` true); earlier
    calls of the turn log only `model_call`; a turn with no final call is
    closed by a flush line after an idle limit. Cost: stream inspection for
    tool-call items, turn state with a timer, tests for tool loops, client
    disconnects, failovers and abandoned turns.
  - B. The plugin reports the end of a turn to the router (source:
    `post_llm_call` fires once per successful, non-interrupted turn). Cost: a
    loopback endpoint, plugin code, tests on both sides; failed turns need
    the flush of A anyway.
  - C. Amend both rows to one result per call with a call index. Cost: one
    ADR, two row edits, a README filter; no code.
- Recommendation: A. Reason: it keeps the rows and the step 10 log output of
  the video as planned and needs no second process to cooperate.
- Risks:
  - A. Grading: a wrong guess shows 0 or 2 final lines for a request in the
    video log. Technical: not verified that Hermes never sends another call
    after a reply without a tool call (retry of an empty reply, a summary at
    the iteration limit); the flush line appears late and out of time order.
  - B. Grading: same as A when the hook does not fire. Technical: coupling of
    two processes; an ordering race between the hook and the last log line.
  - C. Grading: more lines per request in the 12 minute video and against
    the 24 line limit of T-ROUTE-18. Technical: none.

### D2. Second cloud model NVIDIA NIM (ADR 0003 item 7, T-ROUTE-07, T-ROUTE-16)

- Question: is NIM built in the proxy, delegated to Hermes
  `fallback_providers`, or dropped?
- Plan text. ADR 0003 item 7: "NVIDIA NIM, with a static API key in Secret
  Manager, is the second cloud model and the fallback for 404, 429, and
  authentication failures of the primary." T-ROUTE-07: "404 is treated as
  model unavailable and the second cloud model (NVIDIA NIM) answers".
  T-ROUTE-16: "Each chosen model ID answers 3 of 3 bounded calls".
- Measured (R): 0 NIM calls, no key, no model ID. Built: a cloud failure
  falls back to local; a cloud 401 is returned to the caller; when nothing
  answers the caller gets a synthetic assistant message with HTTP 200.
- Hermes source (`website/docs/user-guide/features/fallback-providers.md`,
  `hermes_cli/auth.py`): `fallback_providers` is a list in `config.yaml`; the
  provider value `nvidia` exists and takes `NVIDIA_API_KEY` (optional
  `NVIDIA_BASE_URL`); it fires on 429 and 5xx after retries and at once on
  401, 403 and 404; it is scoped to one turn; the table of contexts lists the
  command line, the messaging gateway, unpinned cron jobs and auxiliary
  tasks. The API server is not named in that table. None of this was run.
- Options:
  - A. In the proxy. Cost: the owner's key as a new secret, a model ID from
    a bounded spike (model list, 3 of 3 calls, one tool round trip, and
    whether NIM offers a Responses endpoint), a Responses to chat-completions
    translation with streaming and tool calls if it does not, fakes for every
    T-ROUTE-07 input, README text for both models and one more destination
    in the private-text list. The largest remaining router item.
  - B. Hermes `fallback_providers`. Cost: a config entry and the key, no
    proxy code for the calls. Consequences read from the source and the
    built proxy: the fallback calls go from Hermes straight to NIM, so they
    have no routing log line and break "0 direct calls" (T-ROUTE-13) and
    "`servedModel` is the answering model" (T-ROUTE-04); and Hermes only
    switches on an HTTP error, while the proxy today turns 404, 429 and 5xx
    into a local failover or a 200 message, so only the relayed 401 would
    trigger it unless the proxy is changed to return errors. Needs a spike.
  - C. Drop it: an ADR supersedes ADR 0003 item 7 and amends T-ROUTE-07 and
    T-ROUTE-16. Cost: documents only.
- Recommendation: A, starting with the spike. Reason: graders most likely
  test with the laptop off; then the cloud sign-in is the single point of
  failure, and only A keeps both an answer and an honest log line.
- Risks:
  - A. Grading: translation defects in tool calls would show as broken tool
    turns during an outage. Technical: if the proxy answers a 401 from NIM
    and hides it, Hermes never refreshes the sign-in; the design must let the
    first 401 through and use NIM only when it repeats. Token refresh after a
    real 401 is still untested (ADR 0023).
  - B. Grading: turns served by NIM are missing from the routing log the
    rubric asks for. Technical: two failover layers (proxy and Hermes) with
    different cooldowns; API server behaviour unverified.
  - C. Grading: highest; ADR 0003 itself says that if the sign-in fails with
    the laptop off "the agent cannot answer, which graders would see".
    Technical: none.

### D3. Privacy rule before the long-context rule

- Question: where does a private conversation go when its prompt is larger
  than the local model can take?
- Plan text: none; ADR 0023 row 17: "Not specified; plan and code both test
  privacy first". README: "a private conversation whose prompt is larger than
  the local context window is still sent to the local model ... What the
  local model does with such a prompt is not tested."
- Measured: nothing for this case. Related: 26.4 s then 12.6 s on a
  23809-token prompt, direct call, 1 run (G). Read in the code: a local first
  attempt may use the whole 95 s deadline and no time is kept for a failover
  (ADR 0031), so a private prompt that the local model cannot finish ends in
  the synthetic "unavailable" message after up to 95 s.
- Options:
  - A. Stay local only: above the window the router answers at once with a
    clear message (conversation too long for the local model). Cost: one
    rule, one message, tests, one README sentence.
  - B. Above the window go to the cloud under a new reason (for example
    `privacy_sensitive_exceeds_local_window`), listed among the README cases
    of T-ROUTE-06. Cost: one rule, tests, README case, T-DOC-05 mapping.
  - C. Keep the code; measure what Ollama does at and above the window and
    document it. Cost: two laptop turns and a README sentence.
- Recommendation: B, with the threshold taken from D4 (the working window,
  not the 24000 budget). Reason: ADR 0005 already accepts a documented cloud
  fallback for private text when local cannot serve; a refusal or a 95 s
  failure helps nobody. A is the stricter alternative if the owner prefers
  that private text never leaves for size reasons.
- Risks:
  - A. Grading: a grader who pastes a long confidential text gets a refusal.
    Technical: none.
  - B. Grading: one more case in which marked text reaches the cloud; it
    must be in the README or T-DOC-05 fails. Technical: T-ROUTE-06 must name
    and assert the new case.
  - C. Grading: a long private chat that fails or silently loses context.
    Technical: behaviour depends on an Ollama default nobody pinned.

### D4. Local window 32768 in the router against `num_ctx` 65536

- Question: which number is the router's local window, and what do the plan
  rows mean by "window"?
- Plan text. ADR 0020 item 1: "served through a variant with `num_ctx
  65536`". T-ROUTE-20: "CONTEXT at least 65536". T-ROUTE-17: "`long_context`
  (a real prompt above the served local window)". Code:
  `A3_LOCAL_CONTEXT_TOKENS` 32768 (used by the rate-limit redirect),
  `A3_LOCAL_PROMPT_BUDGET_TOKENS` 24000 (fires `long_context`).
- Measured: `ollama ps` CONTEXT 65536 (L, K). All M1 turns had about 3820
  estimated prompt tokens; no latency exists for a prompt between 24000 and
  65536. The estimate is characters divided by 4 (`classify.py`,
  `CHARS_PER_TOKEN = 4`); not measured how far that is off for text that is
  not English prose.
- Options:
  - A. Set the window default to 65536 and keep 24000 as a stated latency
    budget (the ADR 0023 proposal). Cost: one default, README table, doc
    test. Effect: under a 429 cooldown, cloud-bound prompts up to 65536
    estimated tokens are redirected to a model for which nothing above 24000
    was timed.
  - B. Keep 32768 and document it as the router working window, half the
    served context on purpose (room for the reply and for estimate error);
    the rows about 65536 describe the Ollama side and stay as they are. Cost:
    one ADR, README sentences, no code.
  - C. One number: use the budget for both rules and remove the window
    setting. Cost: small code change, tests, README table.
- Recommendation: B, plus one measured local turn near 30000 estimated
  tokens before the freeze. Reason: raising the window widens the redirect
  into a range with no latency data and a 95 s deadline, and the estimate
  can undercount.
- Risks:
  - A. Grading: with the 429 simulation on, a long prompt may time out on
    the local model in front of a grader. Technical: an undercounted prompt
    can exceed the served context and truncate.
  - B. Grading: the README must not call 32768 "the model's window"; a
    reader comparing it with 65536 needs the sentence that explains it.
    Technical: still unmeasured between 24000 and 32768.
  - C. Grading: none. Technical: under a 429, prompts between 24000 and
    32768 lose the local redirect and wait for the cooldown.

### D5. T-ROUTE-10: helper calls "return within 10 s"

- Question: which limit applies to helper (auxiliary) calls, and what does
  the caller get when it is reached?
- Plan text (T-ROUTE-10): "auxiliary calls log `auxiliary_task`, never block
  when local is down, and return within 10 s".
- Measured (ADR 0031 section 4, F): no limit exists; a reviewer measured
  12.0 s with a local fake that answers after 12 s; real cold local calls
  took 29.6 to 38 s; one hand-made helper-shaped call took 8.43 s cold (K).
  No Hermes title or compression call was ever captured at the proxy (R).
  The owner's Hermes configuration has title generation and background
  review off (L, cron environment), so compression is the helper call most
  likely to occur, and a compression prompt is large by nature.
- Options (a to c are those of ADR 0031):
  - A (a). Helper deadline under 10 s that ends in the synthetic message; no
    new path to the cloud. Cost: one setting, tests with slow fakes.
  - B (b). Same deadline with a share kept for a cloud failover. Cost: as A
    plus a new README case for private text.
  - C (c). Amend the clause to the real bounds (connect 4 s, cloud first
    byte 60 s, total deadline 95 s). Cost: one ADR and a row edit.
  - D. Split by size: helper calls below a small prompt size (proposal:
    2000 estimated tokens) get a 9 s limit as in A; larger helper calls keep
    the total deadline; the clause is amended to say so. Cost: A plus one
    threshold and its tests.
- Recommendation: D, confirmed only after one real compression call and one
  title call are captured through Hermes (owed since ADR 0023). Reason: a
  flat 10 s limit would cut every compression call on the local model, which
  is worse than a slow one.
- Risks:
  - A. Grading: a session title that reads as an error message. Technical:
    compression fails whenever the local model needs more than 10 s; what
    Hermes does then is not known.
  - B. Grading: helper text of a private conversation reaches the cloud more
    often. Technical: one more documented case to keep true.
  - C. Grading: a plan clause is weakened on record. Technical: a helper
    call can hold the single local model for up to 95 s.
  - D. Grading: as A for small calls only. Technical: the size threshold is
    a guess until the captures exist.

### D6. Keep-alive mechanism for T-ROUTE-11

- Question: is the long keep-alive set by a field in each local request, by
  the laptop setting, or both?
- Plan text (T-ROUTE-11): "local requests set reasoning effort `low` (ADR
  0021 item 3) and a long keep-alive (amended by ADR 0023)".
- Measured: the router sends no keep-alive field; with the default the model
  unloaded 5 minutes after the last request (L). With `OLLAMA_KEEP_ALIVE`
  60m: listed in 32 of 32 samples over 31 minutes (K). A per-user launch
  agent now sets the value at login; it is not verified across a restart and
  only works when Ollama starts after it (prompt record
  2026-11-12T130847Z). Source: no Hermes transport sends a keep-alive field
  (search of the pinned clone outside tests: 0 hits in model code). Not
  tested: whether Ollama 0.40.16 accepts `keep_alive` on `/v1/responses`.
- Options:
  - A. Request field added by the router. Cost: one loopback test (send the
    field, read the expiry from the Ollama process list), a few lines in the
    request builder, one unit test. If Ollama ignores or rejects the field
    this option ends there.
  - B. Laptop setting only: tracked setup instructions and a plist template,
    T-ROUTE-11 amended to "the router sends none; the laptop sets it", a
    reboot check added to the T-ROUTE-20 M8 part. Cost: documents, one
    reboot test with the owner.
  - C. Both: A as the mechanism under test, B as backstop.
- Recommendation: run the one test of A; if the field is honoured choose C,
  otherwise B. Reason: the row asks for a request-level setting, and only
  that can be asserted in CI and travels with the code.
- Risks:
  - A. Grading: none. Technical: a field the endpoint rejects would break
    every local call, so the test must come before the change.
  - B. Grading: none visible; if the setting is lost, private turns pay a
    cold load of about 38 to 48 s. Technical: start order at login is not
    guaranteed; the row text must be amended.
  - C. Grading: none. Technical: two places to keep at the same value.

### D7. Scheduler design before M6

- Question: is the Hermes in-process scheduler kept for the proactive
  features, given the skipped slot and the start phase?
- Plan text (T-PRO-14): "any miss re-decides the scheduler design in a new
  ADR before M6". T-VID-01: "the measured arrival offset from the planned
  time is within 150 s, and the watcher cron is aligned to fixed wall-clock
  minutes".
- Measured (L, group cron): 4 silently skipped slots, each the slot right
  after a run that ended past the next minute boundary (runs of 5.16, 31.3,
  7.3 and 9.3 s); no "missed" row was written. Runs start 56.69 to 56.79 s
  after the minute because the tick phase is the second at which the gateway
  started; lateness can be 0 to about 60 s. No-change polls with the script
  gate took 0.15 to 0.51 s and made 0 model calls in 11 scheduled polls.
  Source: `cron/jobs.py` `mark_job_run` recomputes `next_run_at` from the
  completion time, which agrees with the inference in L; read, not traced at
  run time. The ticker anchors on a monotonic clock at start
  (`cron/scheduler_provider.py`).
- Options:
  - A. Keep the built-in scheduler with written rules: the watcher is a
    script-gated poll; every job is state-based (it compares against a
    stored cursor), so a skipped slot delays work by one poll and loses
    nothing; daily jobs are unaffected; lateness of up to one tick is in the
    timing budget. Cost: one ADR, offline tests of the watcher with a
    skipped slot, one live run of 3 consecutive change polls.
  - B. Align the phase: the container entrypoint starts the gateway in the
    first seconds of a minute. Lateness drops to a few seconds and a run
    must last almost a full minute to cross the next boundary. Cost: a few
    lines at M7, a check after each planned restart, up to 60 s more start
    time per restart.
  - C. Replace the trigger (a scheduler provider plugin or an external
    scheduler that calls the run-now path). Cost: highest; new parts, new
    cloud resource and cost approval for the external form.
- Recommendation: A and B together. Reason: B removes the measured cause, A
  makes any remaining skip harmless, and neither changes Hermes.
- Risks:
  - A. Grading: with a late phase the alert of T-VID-01 can arrive near the
    150 s bound (up to one tick of phase, one skipped slot, one model run).
    Technical: the skip stays in place and must be designed around in every
    job.
  - B. Grading: longer restarts inside the 48 hour window. Technical: not
    verified that the first tick fires at start on the deployed stack; drift
    over a three-hour run is assumed small, not measured.
  - C. Grading: none gained. Technical: a second scheduler to secure, test
    and keep alive two weeks before the freeze.

### D8. Run-now operator path (T-PRO-12) and the cron source signal (T-ROUTE-23)

- Question: which operator path triggers a job, and how does the routing log
  learn that a request came from cron?
- Plan text (T-PRO-12): candidates "in this order, until one passes: (1) the
  Hermes scheduler command through `gcloud beta run instances exec` or ssh
  ...; (2) an operator-only HTTP endpoint behind `web_ui` that needs its own
  operator key and only enqueues a named job; (3) a one-shot cron entry";
  pass: "the log source is `cron` with `trigger: run_now`; 0 chat turns
  created". T-ROUTE-23: "The proxy labels 9 of 9 turns with the correct
  source ... if the proxy cannot tell the source by itself, the plugin
  supplies it through a recorded mechanism".
- Measured (L, group cron, clause 4): `hermes cron run` with the gateway up
  started the job about 1.2 s after the command and finished in 8 s; ledger
  source `direct` (scheduled runs: `builtin`). 9 of 9 cron requests carried a
  session id of `local-` plus 64 hexadecimal characters, the prefix the
  command line uses; no header carries the platform; the label is now
  `cli_or_cron` (ADR 0031). 0 Telegram turns observed; none of the three
  operator candidates was tried.
- Hermes source: the cron job id is not on the wire (the request's cache key
  is a hash, `agent/transports/codex.py`). The API server has `POST
  /api/jobs/{job_id}/run` behind its key (`gateway/platforms/api_server.py`);
  it calls `trigger_job`, documented as "Schedule a job for the next tick".
  The observer hook `pre_api_request` receives `session_id` and `platform`
  and fires "immediately before the request"; `pre_auxiliary_call` receives
  the helper task name (`website/docs/user-guide/features/hooks.md`). A cron
  job can be pinned to its own base URL; a pinned job never uses the
  fallback chain (`website/docs/user-guide/features/cron.md`).
- Run-now options:
  - R1. Candidate 1, the scheduler command through instance exec. Cost: a
    trial at M7 only; nothing to build if the platform offers a shell.
  - R2. Candidate 2: a small operator endpoint with its own key and an
    allow-list of job names that forwards to the Hermes job-run endpoint on
    loopback. Cost: endpoint, key handling, rate limit, tests, a security
    review in M4; testable on the laptop now (delivery needs the bot).
  - R3. Candidate 3, a one-shot entry. Cost: an operator command; it waits
    for a tick like R2 may.
- Source options:
  - S1. The plugin posts session id and platform to a loopback endpoint of
    the router from `pre_api_request` (and the helper task from
    `pre_auxiliary_call`); the router labels by that table and falls back to
    the prefix. The run-now mark is logged by the operator path itself (job
    name, `trigger: run_now`), and the T-PRO-12 clause is amended to that.
    Cost: plugin code, router endpoint with expiry, tests on both sides, the
    9 plus 1 run of T-ROUTE-23 (needs the bot).
  - S2. Pin cron jobs to a base URL with a path marker so the router labels
    by path. Cost: a small router change and a job flag; a spike to confirm
    the pinned job keeps the same wire format.
  - S3. Amend T-ROUTE-23: accept `cli_or_cron`, or declare by deployment
    setting that `local-` means cron on an instance without a command line.
    Cost: one ADR, one setting.
- Recommendation: build R2 now and close the M1 part with it, try R1 at M7
  and keep the faster one; S1 for the source. Reason: R2 is the only
  candidate that can be tested before an instance exists, and S1 is the
  mechanism the row itself names.
- Risks:
  - R1. Grading: none. Technical: unknown until M7; a shell on the instance
    is itself a security surface.
  - R2. Grading: if the trigger waits for the next tick (up to 60 s, not
    measured for this endpoint) it does not fit the 45 s planned for video
    steps 13 and 15; D7 option B makes the wait predictable. Technical: a
    new HTTP surface that starts jobs.
  - R3. Grading: same wait as R2. Technical: one-shot entries left behind.
  - S1. Grading: a missed hook shows `cli_or_cron` on a line in the video
    log. Technical: not verified that the hook completes before the request
    leaves, nor that it fires in cron and Telegram sessions.
  - S2. Grading: none. Technical: pinned jobs lose the fallback chain; the
    Telegram source still needs its own signal.
  - S3. Grading: T-ROUTE-17 needs entries from all three sources; a combined
    label does not show that. Technical: the setting is an assumption, not
    an observation.

### D9. T-SKILL-04 usage clause and T-SEC-18 static check: move or keep M3 open

- Question: do the M3 clauses that cannot be met before later milestones
  move by ADR, or does M3 stay open?
- Plan text (T-SKILL-04, M3 and M10): "used by at least 1 proactive feature
  or grader task". T-SEC-18 (M3): "Static check that the Hermes
  auto-answering email channel is not enabled ... 0 auto-reply send paths
  enabled; ... the only send path is the gated tool".
- Measured (R): 0 proactive features and 0 labelled grader tasks exist; no
  static check was run and no Hermes configuration is tracked; the plugin
  has 0 send tools, and the gated send tool is an M4 deliverable; the draft
  clause is owner-reported only and was not done through the tool.
  `planning/milestones.json`: M4 depends on M3, M6 depends on M3 and M4.
- Options:
  - A. Move by ADR, text and thresholds unchanged (the pattern of ADR 0028):
    the T-SKILL-04 usage clause to M6; the T-SEC-18 clause "the only send
    path is the gated tool" to M4; the static configuration check to M7,
    where the deployed configuration is first tracked. M3 keeps: documented
    use case, transcript, a recorded provenance review, the owner's
    originality statement, and the draft made through the tool. An interim
    offline test asserts that the plugin registers 0 send tools. Cost: one
    ADR, edits to `milestones.json`, `MILESTONES.md` and the Milestone cells.
  - B. Keep M3 open. Cost: none now.
  - C. Pull the work forward: track a deployment configuration template now
    and test it; label a grader task that uses the skill. Cost: M7 design
    work done early; the grader task still runs at M8.
- Recommendation: A. Reason: under B the usage clause waits for M6 while M6
  cannot complete before M3, so the ledger cannot close either.
- Risks:
  - A. Grading: none direct; a moved clause is not a passed clause and must
    reappear in the M4, M6 and M7 exit lists. Technical: an auto-reply
    channel enabled by mistake would be found only at M7; the interim test
    covers the plugin, not Hermes built-in channels.
  - B. Grading: no milestone from M3 on can be marked complete; the Process
    Log would show that. Technical: none.
  - C. Grading: none. Technical: a configuration file designed before the
    deployment facts of M7 exist is likely to change.

### D10. ADR 0031 choices awaiting review

- Question: are the three choices built on `a3/m2-router-fixes` kept?
- Plan text. T-ROUTE-09: "Probe interval 30 s (configurable); probe timeout
  at most 5 s". T-ROUTE-19: "stop and start each reflected by the probe
  within 35 s in 10 of 10 trials; otherwise shorten the probe interval within
  the CPU budget and rerun". T-REL-07: "Router total deadline per call chain
  at most 100 s; deployed worst-case turn under 120 s in 5 of 5 runs".
- Measured (U, group t19, not independently verified): with interval 30 s,
  timeout 2 s, threshold 2, retry 0.5 s: stop detected in 10 of 10 trials,
  max 29.99 s; start in 10 of 10, max 30.97 s. Every failing probe was an
  instant refusal, so the 2 s timeout path and the 34.5 s design bound for a
  silent host (0.5 s of margin) were not exercised. 0 failed probes during 4
  cold loads, so the confirmation logic was never seen absorbing a stall;
  the length of the stall behind the original flap is unknown. Probe latency
  over the tailnet path is unmeasured (owed at M7). Deadline (F): 95 s to
  the head of the reply, offline tests only; a started stream is bounded by
  the 600 s idle timeout.
- Choice 1, probe:
  - A. Keep 30 / 2 / 0.5. Cost: none; the laptop trials stand.
  - B. Interval 20 s, timeout 5 s, retry 3 s (the alternative in ADR 0031):
    worst case 23 s for a refusing host and 33 s for a silent one; a stall
    of up to about 13 s is ridden out. Cost: three defaults, the fake-clock
    test numbers, a note on the T-ROUTE-09 default, a rerun of the 10 trials
    (about 20 minutes).
  - C. Keep A now and decide at M7 with the measured tailnet numbers.
  - Recommendation: B. Reason: 2 s of margin instead of 0.5 s on the silent
    host case that a powered-off laptop will produce, and 5 s instead of 2 s
    for a healthy but slow tailnet probe.
  - Risks. A: grading, a trial above 35 s at M8, or a healthy laptop
    reported down when two probes need over 2 s; technical, the flap can
    return on a stall above about 4.5 s. B: grading, none; technical, a
    passing configuration is changed and must be measured again; one more
    probe per minute. C: grading, the answer arrives close to the freeze;
    technical, as A until then.
- Choice 2, deadline scope:
  - A. Keep (up to the reply head) and amend T-REL-07 to say "until the
    reply starts". Cost: one row edit.
  - B. Also cut started streams, for web UI traffic only. Cost: needs the
    source label of D8 first, then code and tests.
  - C. Keep A and lower the stream idle timeout from 600 s. Cost: one
    default and a test.
  - Recommendation: A now; the deployed clause (5 of 5 turns under 120 s) at
    M8 decides whether B or C is needed.
  - Risks. A: grading, a long streamed answer can pass 120 s in the web UI;
    technical, none new. B: grading, long answers truncated; technical,
    depends on an unsolved item. C: grading, a slow but live stream is cut;
    technical, the right value is unmeasured.
- Choice 3, time for the failover:
  - A. Keep: the first attempt may use the whole deadline.
  - B. Reserve time for the other backend on turns without a privacy marker
    (proposal: first attempt at most 60 s, above the measured 48.09 s cold
    load); private turns keep A. Cost: one setting, tests, a README line.
  - C. Reserve for every turn. Cost: as B plus a new private-text case.
  - Recommendation: B. Reason: a hung local call on a simple question should
    end in a cloud answer, not in the "unavailable" message after 95 s, and
    B does not change when private text leaves the laptop.
  - Risks. A: grading, a simple turn can fail after 95 s while the cloud is
    healthy; technical, none new. B: grading, none; technical, a local
    answer slower than 60 s is abandoned and paid for twice. C: grading,
    private text reaches the cloud earlier, which the README must then say;
    technical, T-ROUTE-06 cases change.

## Alternatives

- Decide the items inside the work units that meet them: rejected; the owner
  asked for one pass, and several items change what M4, M6 and M7 build.
- Leave the items open and mark the milestones complete: not possible; an
  open gate is neither passed nor re-decided.

## Consequences

- Owner input needed beyond a choice: an NVIDIA key (D2 option A); presence
  at the laptop for the recording-conditions rerun (T4) and a reboot check
  (D6); the Telegram bot values for D8 delivery and the T-ROUTE-23 run; the
  originality statement for T-SKILL-04 (D9).
- Limits of this record. Read-only: no command touched Ollama, Hermes, the
  network or the repository. Hermes behaviour is quoted from documentation
  and code in the pinned clone and was not executed, except where an
  evidence file is named. Not verified here: whether Ollama accepts a
  keep-alive field on `/v1/responses`; whether the job-run endpoint waits
  for a tick; whether `pre_api_request` completes before the request leaves
  and fires in cron and Telegram sessions; whether NIM offers a Responses
  endpoint; token-estimate error for non-English text; any latency above
  24000 estimated tokens; any measurement on the deployed stack. The rerun
  evidence U has no independent verification pass. Cost statements are
  estimates of scope, not measured effort. Numbers proposed here (65 s tick
  tolerance, 2000-token helper threshold, 60 s first-attempt cap) are agent
  choices, not measurements.
- Grading risk of delay: D2, D7 and D8 shape M6 and M7; T1 shapes the M4
  live run. The dates are facts, not a reason to cut a check (ADR 0015).
- Not done by the author of this file: no prompt record, no ledger event, no
  index row, no edit of any plan document.
