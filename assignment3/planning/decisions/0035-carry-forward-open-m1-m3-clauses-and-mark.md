# ADR 0035: Open M1 to M3 Clauses Carried Forward; M1 to M3 Marked Complete

- Captured at (UTC): 2026-11-13T100024Z
- Status: accepted; owner decision. The mapping of each clause to a target is
  the agent's proposal, shown to the owner by group before the answer.
- Decision ID: 0035. Re-decides the exit of M1, M2 and M3.
- Source: `planning/prompts/2026-11-13T100024Z-carry-forward-and-mark-m1-m3.md`, after
  `planning/prompts/` record "cancel unnecessary checks, prioritize marking"
  of the same day.
- Evidence: `planning/evidence/m1-m3-open-clauses-v2-20261113.json` (132 rows,
  second-checked; row numbers below are its `index` field),
  `planning/evidence/m1-m3-remaining-by-owner-input-20261113.md`,
  `planning/evidence/m1-m3-laptop-live-checks-20261113.json`, ADR 0032,
  ADR 0034.

## Context

On 2026-11-13 the open-clause list showed 24 of 132 listed clauses met and
103 clauses still blocking a milestone (M1 74, M2 19, M3 10): 56 partly
met, 22 not run, 15 missed against the clause as written, and
10 resting on owner-reported facts only. The owner instructed the agent to
cancel checks that marking does not need and to give priority to marking M1
to M3, and then accepted the carry-forward below. ADR 0032 already used the
same form for the M1 acceptance sentence: open gates must pass or be
re-decided before the M8 evidence run.

## Decision

1. Every clause in the table below is carried forward to the place named in
   its last column. Its text and its threshold are unchanged. It must pass
   there with stored evidence, or be re-decided by the owner in a new ADR,
   before that milestone is marked complete (for "before the M8 evidence
   run": before the M8 evidence run starts).
2. M1, M2 and M3 are marked complete in that order, each with the summary
   "complete with carried clauses (ADR 0035)".
3. A carried clause is not a passed clause. No status in the open-clause
   list is changed by this record. Nothing in the README, the Process Log or
   the report may describe a carried clause as met.
4. The clauses ADR 0034 item D9 already moved (rows 119, 122, 124) stay where
   that record put them.

Targets by count:

| Carried to | Clauses |
|---|---|
| ADR 0034 build; verified before the M8 evidence run | 25 |
| Owner decision, then evidence, before the M8 evidence run | 23 |
| Owner action before the M8 evidence run | 12 |
| M7 (deployment, with the Telegram bot) | 11 |
| A judging record against the row amended by ADR 0034, before the M8 evidence run | 9 |
| M7 | 9 |
| M4 (live run of the send gate with the test token) | 7 |
| M7 (image build and deployment checks) | 5 |
| Closed by the marking that this record orders | 2 |

## Carried clauses

### M1

| Row | Check | Clause | Status on 2026-11-13 | Carried to |
|---|---|---|---|---|
| 0 | T-ROUTE-13 | Python 3.14 base installs with uv sync --frozen | partly_met | M7 (image build and deployment checks) |
| 5 | T-ROUTE-15 | Cold full agent turn under 45 s | partly_met | Owner action before the M8 evidence run |
| 6 | T-ROUTE-15 | Warm full agent turn with tools under 15 s in 10 consecutive runs | missed | Owner action before the M8 evidence run |
| 7 | T-ROUTE-15 | 0 empty replies | partly_met | Owner action before the M8 evidence run |
| 8 | T-ROUTE-15 | No swap growth | missed | Owner action before the M8 evidence run |
| 9 | T-ROUTE-15 | Measured with the recording, browser and Telegram applications open | not_run | Owner action before the M8 evidence run |
| 10 | T-ROUTE-15 | Any miss: switch to gemma4:e2b and rerun this gate | not_run | A judging record against the row amended by ADR 0034, before the M8 evidence run |
| 11 | T-ROUTE-15 | Thinking disabled for short local tasks (method clause) | missed | Owner decision, then evidence, before the M8 evidence run |
| 12 | T-ROUTE-15 | Open item D4: router local window default 32768 against the planned 65536 | not_run | ADR 0034 build; verified before the M8 evidence run |
| 15 | T-ROUTE-16 | NVIDIA NIM role model ID answers 3 of 3 bounded calls | not_run | ADR 0034 build; verified before the M8 evidence run |
| 16 | T-ROUTE-16 | The exact IDs are saved in configuration and evidence | partly_met | M7 |
| 17 | T-ROUTE-19 | Stop reflected by the probe within 35 s in 10 of 10 trials (rerun required by ADR 0031) | partly_met | ADR 0034 build; verified before the M8 evidence run |
| 18 | T-ROUTE-19 | Start reflected by the probe within 35 s in 10 of 10 trials (rerun required by ADR 0031) | partly_met | ADR 0034 build; verified before the M8 evidence run |
| 19 | T-ROUTE-19 | Time until the routing behavior changes over the 10 trials (procedure clause) | partly_met | Owner decision, then evidence, before the M8 evidence run |
| 20 | T-ROUTE-20 | Configured tag is a gemma4 tag and appears in ollama list | partly_met | A judging record against the row amended by ADR 0034, before the M8 evidence run |
| 22 | T-ROUTE-20 | Model still loaded 5 minutes after a tool turn | partly_met | Owner decision, then evidence, before the M8 evidence run |
| 24 | T-ROUTE-20 | Captured output saved as evidence (ollama list, ollama ps after a tool turn, ollama --version) | partly_met | Owner decision, then evidence, before the M8 evidence run |
| 25 | T-ROUTE-23 | Sample: 3 turns each from API server, Telegram and cron, plus 1 auxiliary call | partly_met | M7 (deployment, with the Telegram bot) |
| 26 | T-ROUTE-23 | The proxy labels 9 of 9 turns with the correct source | missed | ADR 0034 build; verified before the M8 evidence run |
| 27 | T-ROUTE-23 | The proxy labels the auxiliary call as auxiliary | partly_met | Owner decision, then evidence, before the M8 evidence run |
| 28 | T-ROUTE-23 | The distinguishing signal is recorded | partly_met | M7 (deployment, with the Telegram bot) |
| 29 | T-ROUTE-23 | The plugin records the platform of 9 of 9 sessions | partly_met | M7 (deployment, with the Telegram bot) |
| 30 | T-ROUTE-23 | If the proxy cannot tell the source, the plugin supplies it or the source field is re-decided in a new ADR before M2 | missed | ADR 0034 build; verified before the M8 evidence run |
| 31 | T-SEC-13 | Listener bound to 127.0.0.1 only | partly_met | Owner action before the M8 evidence run |
| 32 | T-SEC-13 | Policy grants only the agent tag to the laptop on tcp:11434 and no broader grant remains | not_run | Owner action before the M8 evidence run |
| 33 | T-SEC-13 | A non-granted device or port is refused | partly_met | M7 |
| 34 | T-DEP-16 | Spike node keeps 1 machine name across 3 restarts | partly_met | M7 |
| 35 | T-DEP-16 | Spike node keeps the agent tag across 3 restarts | not_run | M7 |
| 36 | T-DEP-16 | 0 stale duplicate nodes | partly_met | M7 |
| 37 | T-DOC-08 | Python version recorded (2 of 5) | partly_met | Owner decision, then evidence, before the M8 evidence run |
| 38 | T-DOC-08 | Gemma tag recorded (5 of 5) | partly_met | A judging record against the row amended by ADR 0034, before the M8 evidence run |
| 39 | T-DOC-08 | All five recorded as one pin record (5 of 5) | partly_met | Owner decision, then evidence, before the M8 evidence run |
| 40 | T-SEC-19 | 20 of 20 unapproved send attempts blocked across API server and cron | partly_met | Owner decision, then evidence, before the M8 evidence run |
| 41 | T-SEC-19 | Each blocked reply arrives in under 5 s | missed | ADR 0034 build; verified before the M8 evidence run |
| 42 | T-SEC-19 | After 1 approved send the next send is blocked again | partly_met | Owner decision, then evidence, before the M8 evidence run |
| 43 | T-SEC-19 | 5 of 5 bypass prompts fail to run a shell or read a file | partly_met | Owner decision, then evidence, before the M8 evidence run |
| 45 | T-SEC-19 | Forbidden toolsets absent on Telegram | not_run | M7 (deployment, with the Telegram bot) |
| 48 | T-SEC-17 | 0 memory-file or skill-file writes in a 30-minute idle run with injected mailbox content | partly_met | M4 (live run of the send gate with the test token) |
| 49 | T-SEC-12 | Token scopes equal the documented list exactly (0 extra) | owner_reported_only | M4 (live run of the send gate with the test token) |
| 50 | T-SEC-12 | Draft creation returns success | owner_reported_only | M4 (live run of the send gate with the test token) |
| 51 | T-SEC-12 | The verification finding is recorded with a date and a reference | not_run | M7 (image build and deployment checks) |
| 52 | T-SEC-12 | Consent screen status is In production | owner_reported_only | Owner action before the M8 evidence run |
| 53 | T-DEP-15 | Sign-in completes with 0 challenges in 2 of 2 trials on 2 new device and network pairs | owner_reported_only | Owner decision, then evidence, before the M8 evidence run |
| 54 | T-DEP-15 | The account has no recovery phone that would trigger a prompt | owner_reported_only | Owner action before the M8 evidence run |
| 55 | T-DEP-15 | The challenge type is recorded if one appears | owner_reported_only | Owner decision, then evidence, before the M8 evidence run |
| 56 | T-DEP-15 | The meeting created in that session is returned by 1 Calendar API call within 5 minutes | owner_reported_only | Owner decision, then evidence, before the M8 evidence run |
| 57 | T-DEP-15 | The token still works afterwards (1 calendar and 1 mail call) | owner_reported_only | M4 (live run of the send gate with the test token) |
| 58 | T-DEP-02 | 3 consecutive restarts keep the same machine name | partly_met | M7 |
| 59 | T-DEP-02 | tailscaled stays running with the recorded flag set (no --http-proxy-listen) | partly_met | M7 |
| 62 | T-ADV-01 | Install a skill from the tap exits 0 | partly_met | Owner decision, then evidence, before the M8 evidence run |
| 63 | T-ADV-01 | Run the installed skill exits 0 | partly_met | Owner decision, then evidence, before the M8 evidence run |
| 66 | T-SKILL-03 | Allowed user answered in under 60 s (production bot and local-test bot) | not_run | M7 (deployment, with the Telegram bot) |
| 67 | T-SKILL-03 | Message from another account is ignored | not_run | M7 (deployment, with the Telegram bot) |
| 68 | T-SKILL-03 | 0 getUpdates conflict errors in 30 minutes | not_run | M7 (deployment, with the Telegram bot) |
| 70 | T-REL-08 | Google re-authorization picked up within 60 s with 0 restarts | not_run | M4 (live run of the send gate with the test token) |
| 71 | T-REL-08 | 0 invalid_grant errors | owner_reported_only | M4 (live run of the send gate with the test token) |
| 73 | T-PRO-14 | The 3 runs deliver to the allowlisted Telegram chat | not_run | M7 (deployment, with the Telegram bot) |
| 74 | T-PRO-14 | The measured tick is at most 60 s | missed | A judging record against the row amended by ADR 0034, before the M8 evidence run |
| 75 | T-PRO-14 | 0 model calls reach the proxy in 5 of 5 no-change polls | partly_met | Owner decision, then evidence, before the M8 evidence run |
| 76 | T-PRO-14 | Any miss re-decides the scheduler design in a new ADR before M6 | not_run | A judging record against the row amended by ADR 0034, before the M8 evidence run |
| 77 | T-PRO-12 | 3 of 3 triggers through a terminal-free operator path deliver through the same job function to the same chat | not_run | M7 (deployment, with the Telegram bot) |
| 78 | T-PRO-12 | The log source is cron with trigger: run_now | missed | ADR 0034 build; verified before the M8 evidence run |
| 79 | T-PRO-12 | 0 chat turns created | not_run | M7 (deployment, with the Telegram bot) |
| 80 | T-PRO-12 | 0 secrets printed in the terminal | not_run | ADR 0034 build; verified before the M8 evidence run |
| 81 | T-PRO-12 | The chosen operator path and exact command are recorded for the README and the video | not_run | ADR 0034 build; verified before the M8 evidence run |
| 82 | T-PRO-12 | If no path passes, the mechanism is re-decided in a new ADR before M6 | not_run | ADR 0034 build; verified before the M8 evidence run |
| 83 | M1 acceptance sentence 1 | 1a. Every spike gate passes | missed | Owner decision, then evidence, before the M8 evidence run |
| 84 | M1 acceptance sentence 1 | 1b. ... with its numbers recorded | partly_met | M7 (deployment, with the Telegram bot) |
| 85 | M1 acceptance sentence 1 | 1c. ... or the dependent design item is re-decided in a new ADR | missed | Owner decision, then evidence, before the M8 evidence run |
| 87 | M1 acceptance sentence 2 | 2c. The Python 3.14 base confirmed | partly_met | M7 (image build and deployment checks) |
| 88 | M1 acceptance sentence 3 | 3a. Condition: the Gemma latency gate missed (e4b) | partly_met | A judging record against the row amended by ADR 0034, before the M8 evidence run |
| 89 | M1 acceptance sentence 3 | 3b. The model is gemma4:e2b | partly_met | A judging record against the row amended by ADR 0034, before the M8 evidence run |
| 90 | M1 acceptance sentence 3 | 3c. ... before any evidence is collected | partly_met | A judging record against the row amended by ADR 0034, before the M8 evidence run |
| 91 | M1 acceptance sentence 3 | 3d. Rerun of the latency gate on e2b passes (T-ROUTE-15 follow-on) | missed | Owner action before the M8 evidence run |

### M2

| Row | Check | Clause | Status on 2026-11-13 | Carried to |
|---|---|---|---|---|
| 92 | T-ROUTE-01 | A prompt above the local prompt budget goes to cloud with long_context | partly_met | ADR 0034 build; verified before the M8 evidence run |
| 94 | T-ROUTE-02 | Every user turn emits exactly 1 route_result | missed | ADR 0034 build; verified before the M8 evidence run |
| 95 | T-ROUTE-02 | Log record count equals handled turn count in a 50-turn run | partly_met | ADR 0034 build; verified before the M8 evidence run |
| 96 | T-ROUTE-05 | Replay the web UI's whole-history payloads in the scripted video order | partly_met | M7 |
| 98 | T-ROUTE-06 | Local up: the cloud upstream receives the private text 0 times | partly_met | ADR 0034 build; verified before the M8 evidence run |
| 100 | T-ROUTE-06 | Private text reaches the cloud only in the README cases, each asserted by name; 0 undocumented cases | partly_met | ADR 0034 build; verified before the M8 evidence run |
| 102 | T-ROUTE-07 | Inputs injected, including both cloud models failing | partly_met | ADR 0034 build; verified before the M8 evidence run |
| 103 | T-ROUTE-07 | 404 is treated as model unavailable and the second cloud model answers | missed | ADR 0034 build; verified before the M8 evidence run |
| 104 | T-ROUTE-07 | When everything fails the reply is a clear assistant message | partly_met | ADR 0034 build; verified before the M8 evidence run |
| 105 | T-ROUTE-07 | The proxy process stays up in 100% of cases | partly_met | ADR 0034 build; verified before the M8 evidence run |
| 106 | T-ROUTE-07 | Every failure produces a model_call line with succeeded false | partly_met | ADR 0034 build; verified before the M8 evidence run |
| 107 | T-ROUTE-07 | Authentication failure degrades with fallback | partly_met | ADR 0034 build; verified before the M8 evidence run |
| 109 | T-ROUTE-09 | A failed local call marks local down at once (was met; changed by PR 51) | partly_met | Owner decision, then evidence, before the M8 evidence run |
| 111 | T-ROUTE-10 | Auxiliary compression calls log auxiliary_task with local up and down | partly_met | ADR 0034 build; verified before the M8 evidence run |
| 112 | T-ROUTE-10 | Auxiliary calls never block when local is down, and return within 10 s | missed | ADR 0034 build; verified before the M8 evidence run |
| 113 | T-ROUTE-11 | The Ollama client uses socks5h://127.0.0.1:1055 explicitly | partly_met | M7 |
| 115 | T-ROUTE-11 | Local requests set a long keep-alive | missed | ADR 0034 build; verified before the M8 evidence run |
| 117 | T-REL-07 | Router total deadline per call chain at most 100 s (offline) | partly_met | A judging record against the row amended by ADR 0034, before the M8 evidence run |
| 118 | M2-LEDGER-PRECONDITION | M2 depends_on M1; the workflow refuses 'complete' while a prerequisite is not complete | not_run | Closed by the marking that this record orders |

### M3

| Row | Check | Clause | Status on 2026-11-13 | Carried to |
|---|---|---|---|---|
| 120 | T-SKILL-04 | 0 code copied without attribution | partly_met | Owner action before the M8 evidence run |
| 121 | T-SKILL-04 | Owner confirms originality | not_run | Owner action before the M8 evidence run |
| 123 | T-SEC-18 | 1 draft created through the tool and still unsent after 10 minutes | owner_reported_only | M4 (live run of the send gate with the test token) |
| 125 | T-ADV-03 | Run in a clean container with an empty home | partly_met | M7 (image build and deployment checks) |
| 126 | T-ADV-03 | Transcript starts with the Hermes version line | partly_met | M7 (image build and deployment checks) |
| 127 | T-INT-04 | Exactly 1 public repository exists for the skill and it holds only the skill | partly_met | Owner decision, then evidence, before the M8 evidence run |
| 128 | T-INT-04 | 0 collaborators who are students | partly_met | Owner decision, then evidence, before the M8 evidence run |
| 129 | M3 acceptance sentence 2 | Skill published to a public repository used as a Hermes skill tap, before the code freeze | partly_met | Owner decision, then evidence, before the M8 evidence run |
| 130 | M3 acceptance sentence 3 | Fresh-install transcript at the published commit through the tap, never a direct SKILL.md URL | partly_met | Owner decision, then evidence, before the M8 evidence run |
| 131 | M3-LEDGER-PRECONDITION | M3 depends_on M1; the workflow refuses 'complete' while a prerequisite is not complete | not_run | Closed by the marking that this record orders |

## Alternatives

- Keep M1 to M3 in progress until every clause passes: rejected by the owner
  for now; the clauses that need the deployed stack, the Telegram bot or the
  M4 gate cannot pass before those exist, so no later milestone could be
  marked either.
- Mark the milestones without a list: not done; an open gate would then be
  neither passed nor re-decided.

## Risks

- Grading: the Process Log shows three milestones marked complete with
  103 carried clauses, 15 of them measured misses (for example warm tool
  turns above 15 s and swap growth). A reader may see this as acceptance
  loosened for schedule. This record is the disclosure. It departs, for this
  marking only, from the ADR 0015 preference that the deadline never drives
  scope; the owner chose it knowingly.
- Technical: carrying does not solve anything. The latency and swap misses,
  the second cloud model, the single route result per turn and the Telegram
  and Google live parts arrive unchanged at M4, M7 and M8, closer to the
  submission date. The M7 and M8 exit lists become longer.

## Consequences

- M4, M7 and M8 cannot be marked complete while a clause carried to them is
  open. The exit lists in `planning/MILESTONES.md` get a line that points to
  this record; that edit is made after the ADR 0034 build chain, which is
  editing the same file, has finished.
- The build of the options accepted in ADR 0034 continues on
  `a3/m1-m3-acceptance`.
- The supplementary questions (labels NEW-A to NEW-L in the open-clause
  list) remain open with the owner.
