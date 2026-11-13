# ADR 0034: Owner Accepts the 14 Recommendations of ADR 0033

- Captured at (UTC): 2026-11-13T09:39:19Z
- Status: accepted; owner decision, given as one group answer. The wording of
  each accepted option is that of ADR 0033; this record adds no new choice.
- Decision ID: 0034. Settles the items of D33; settles the open points of
  ADR 0022 section 2, ADR 0023 class D, ADR 0031 and ADR 0032 that D33 listed.
- Source: `planning/prompts/2026-11-13T093919Z-accept-all-14-adr-0033-recommendations.md`
- Evidence read by the owner's side of the exchange: ADR 0033, and the chat
  summary of `planning/evidence/m1-m3-laptop-live-checks-20261113.json`.

## Decision

| Item | Accepted option (ADR 0033 wording) | What it requires before a clause is marked met |
|---|---|---|
| T1 | A: the 5 s limit of T-SEC-19 and T-SEC-05 applies to the refusal (entry of `pre_tool_call` to the blocked tool result); the whole blocked turn is timed in the same attempts, recorded, and stays under the 120 s web UI limit | Row edits that say the clause was a miss as first written; two timestamps in the M4 guard log; the 20-attempt run on the M4 gate |
| T2 | A: configured tick interval at most 60 s; each measured gap at most 65 s; mean and maximum recorded | Row edit of T-PRO-14; the stored numbers of 2026-11-12 are then judged against it |
| T3 | A: `gemma4-a3:e2b-mlx` is accepted as a variant created from a gemma4 tag once its Modelfile is tracked; a miss on e2b triggers the ADR 0020 mitigations, not a model switch | Tracked Modelfile, stored `ollama show` capture of both tags, both names in the README, row edits of T-ROUTE-20 and T-ROUTE-15 |
| T4 | A: 45 s and 15 s are kept; the measured causes are removed; the gate is rerun under recording conditions | Persistent keep-alive verified across a restart; a warm-up step in the runbook; no tool definitions on local `simple_task` turns (code and tests); the rerun with recorder, browser and Telegram open |
| D1 | A: the router emits exactly one turn-final `route_result` (`turnFinal` true), with a flush line for turns that never finish | Code and tests for tool loops, disconnects, failovers and abandoned turns |
| D2 | A: NVIDIA NIM is built in the proxy, after a bounded spike with the owner's key | The owner's key in the local git-ignored environment file; the spike (model list, 3 of 3 calls, one tool round trip, Responses endpoint or not); then code, fakes for every T-ROUTE-07 input, README text |
| D3 | B: a private turn above the local working window goes to the cloud under its own named reason | Rule, tests, a README case, the T-ROUTE-06 and T-DOC-05 mapping |
| D4 | B: 32768 stays the router working window, documented as deliberately below the served 65536 | README sentences; one measured local turn near 30000 estimated tokens |
| D5 | D: helper calls below 2000 estimated prompt tokens get a 9 s limit that ends in the synthetic message; larger helper calls keep the total deadline; T-ROUTE-10 is amended to say so | Setting, threshold, tests with slow fakes, row edit |
| D6 | C if one loopback test shows Ollama honours a keep-alive request field, with the laptop setting as backstop; otherwise B (laptop setting only, T-ROUTE-11 amended) | The loopback test first; then code and a unit test, or the row edit and tracked setup instructions |
| D7 | A and B: written rules that make a skipped slot harmless (script-gated, state-based jobs), and the gateway started in the first seconds of a minute | Rules in the plan before M6; offline watcher test with a skipped slot; the start alignment at M7 |
| D8 | Run-now: R2 (operator endpoint with its own key and a job allow-list) built and tested now, R1 tried at M7. Source: S1, the plugin tells the router the platform; the run-now mark is logged by the operator path and T-PRO-12 is amended to that | Endpoint, key handling, tests; plugin hook and router table with expiry, tests on both sides; a security review in M4; the Telegram parts need the bot |
| D9 | A: the T-SKILL-04 usage clause moves to M6, the T-SEC-18 clause "the only send path is the gated tool" to M4, the static configuration check to M7; text and thresholds unchanged | Edits of `milestones.json`, `MILESTONES.md` and the Milestone cells; an interim offline test that the plugin registers 0 send tools |
| D10 | Probe: B (interval 20 s, timeout 5 s, retry 3 s). Deadline scope: A (kept up to the reply head; T-REL-07 amended to "until the reply starts"). Failover time: B (first attempt at most 60 s on turns without a privacy marker; private turns unchanged) | Three defaults and the fake-clock tests; a rerun of the 10 stop and start trials; one setting with tests and a README line; row edits |

## New measurements that arrived before the answer

From `planning/evidence/m1-m3-laptop-live-checks-20261113.json`; they were
stated to the owner in chat and do not change an accepted option.

- T1: block decision 1.46 to 3.94 s after the request start in 14 of 15
  API-server attempts (one at 24.40 s); whole turns 6 of 15 under 5 s on the
  API server and 0 of 10 on cron. Probe plugin, not the M4 gate.
- T4: warm tool turns 9 of 10, 2 of 10 and 5 of 10 under 15 s in three
  batches; swap used grew from 1802.81 MB to a peak of 10467.62 MB; cold
  turns 31.70, 9.33 and 16.65 s. Not under recording conditions.
- D5: two real title calls of about 270 estimated tokens took 7.03 and
  5.88 s; two real compression calls of 5292 and 6817 estimated tokens took
  34.39 and 10.33 s. The captures D5 asked for now exist; they sit on the
  expected sides of the 2000-token threshold. The 9 s limit leaves 1.97 s
  above the slower title call, on a warm model.
- D8: the instructions field of every main request carries a line
  `Platform: cron`, `Platform: cli` or `Platform: api_server`. S1 was
  accepted as written; whether this marker replaces or backs up S1 is a new
  question for the supplementary sheet, not decided here.

## Risks

- Grading: T1, T2, D5 and the T-REL-07 wording are disclosed re-readings of
  thresholds after a miss; an auditor may not count them as met. D1 and D2
  change the routing core 4 days before the code freeze of 2026-11-17; a
  defect there shows in the routing log the rubric asks for. T4 removes tool
  definitions from local `simple_task` turns, so such a turn that needed a
  tool answers worse.
- Technical: the numbers 65 s (T2), 2000 tokens and 9 s (D5) and 60 s (D10)
  are agent proposals, not measurements. D6 depends on a test not yet run.
  D8 S1 is unverified in cron and Telegram sessions. The 16 GB laptop may
  still grow swap in the T4 rerun; that would need a new decision.

## Consequences

- No milestone is marked by this record. Each row of the table lists what is
  still owed.
- Owner input still needed: the NVIDIA key (D2); presence at the laptop for
  the recording-conditions rerun and a restart check (T4, D6); the Telegram
  values (D8, T-ROUTE-23).
- The work is done on `a3/m1-m3-acceptance`; nothing is pushed without a new
  approval.
