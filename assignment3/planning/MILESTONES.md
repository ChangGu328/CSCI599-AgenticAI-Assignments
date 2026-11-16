# Milestones

- Written at (UTC): 2026-11-11T10:16:28Z; revised after the M0 review at
  2026-11-11T10:34:15Z. Written in M0; M1 to M3 are merged and none is marked complete (see the "Open after merge" notes).
- Stable definitions live in `milestones.json` (no status field). State comes only
  from milestone events, and `STATUS.md` is generated. A milestone is complete
  only when every exit check listed here passes with linked evidence. A deferred
  check is never a passed check.
- Each milestone starts on a fresh branch from current `origin/main`; branch names
  are suggestions. Push, pull request and merge each need the owner's approval.
- A check listed under several milestones runs in each of them (offline first,
  deployed later). M10 re-audits everything (T-SUB-07).
- The code freeze is at the end of M8. The public skill is published in M3. The
  48-hour window is M9 and must start by about 2026-11-15 for the recorded due
  date of 2026-11-17 (Pacific Time by owner statement, ADR 0026; 23:59 is the working time of day; one grace day). The dates are
  recorded facts and never a reason to cut scope or a check (ADR 0015).

| ID | Milestone | Rubric weight mainly carried | Depends on |
| --- | --- | --- | --- |
| M0 | Planning package, owner prerequisites, and credential-expiry ledger | enables all | - |
| M1 | Risk spikes with numeric gates | de-risks all | M0 |
| M2 | Routing proxy | Routing 20 | M1 |
| M3 | Skills and public skill publication | Skills 15, Advanced 10 | M1 |
| M4 | Security and attack suite | Security 15 | M3 |
| M5 | Memory, personalization, persistence, and concurrent-write safety | Memory 15 | M2 |
| M6 | Proactive features | Proactive 15 | M3, M4, M5 |
| M7 | Container and Cloud Run instance deployment, web UI, recovery | Memory 15 (bucket), Security 15 (isolation), all live proof | M2, M6 |
| M8 | Deployed acceptance and code freeze | all criteria, on the deployed build | M7 |
| M9 | 48-hour window, evidence export, performance comparison report | Memory 15 (48-hour run), Routing 20 (report) | M8 |
| M10 | Documentation, security audit, Process Log facts, video, final rubric audit, ZIP, submission | Code quality, documentation, and demo 10; all documentation clauses | M9 |

## M0 Planning package, owner prerequisites, and credential-expiry ledger

- Branch: `a3/m0-planning`.
- Requirement rows with a check in this milestone: SEC 9, DOC 1, VID 2, DEP 1, REL 1, SUB 1.
- Deliverables:
  - `AGENTS.md`, the planning package (implementation plan, requirements, test plan, milestones, submission checklist, ADRs 0001 to 0017, prompt records), the workflow utility, ignore rules, the Gitleaks configuration with custom rules, foundation tests, `tests/test_secret_scan.py` and `tests/test_traceability.py`.
  - Owner prerequisites table and credential-expiry ledger template (plan Sections 9 and 10).
- Exit statements:
  - Every extracted handout row has a requirement ID, at least one defined check and a milestone; the traceability test passes.
  - Owner prerequisites table lists every account, key and sign-in with its lead time.
  - Credential-expiry ledger template lists 12 credentials and holds 0 values.
- Exit checks (4): T-SUB-08, T-DOC-06, T-SEC-01, T-SEC-21.
- Owner gates:
  - Confirm or amend ADRs 0001 to 0015; ADR 0013 (restart cadence) was closed by ADR 0018 on 2026-11-11: the owner adopted the provisional plan and chose not to ask the instructor.
  - Done 2026-11-11: ADR 0016 (design note N4) decided by the owner in ADR 0025: ASCII hyphen in every attribution format, no substitution statement.
  - Approve or decline the root-level CI workflow branch (ADR 0014).
  - Approve a separate root branch and PR that updates root `AGENTS.md`: Assignment 3 has local instructions in `assignment3/AGENTS.md`; A3 PRs merge after the A3 CI workflow passes on the exact head (ADR 0014); the published custom skill is the single public exception (ADR 0008). Until then the root file still says Assignment 3 is unknown, which contradicts this package.
  - Partly done 2026-11-11: the owner stated that the deadline is in Pacific Time (ADR 0026). The year and the time of day (working value 23:59 on 2026-11-17) are not in the owner's own words; the owner checks them against the course site before upload.
  - Done 2026-11-11: the coordinating agent confirmed the first four prompt translations in `prompts/` against the original messages and recorded their ledger events.

## M1 Risk spikes with numeric gates

- Branch: `a3/m1-risk-spikes`.
- Requirement rows with a check in this milestone: ROUTE 17, PRO 3, SEC 13, SKILL 3, DOC 1, VID 10, ADV 1, DEP 10, REL 4.
- Deliverables:
  - Spike reports S1 to S13 as evidence, pass or fail, with probe scripts stored as `.py.txt`. Spikes run on the M1 spike stack defined in `TEST_PLAN.md` Section 2, never on artifacts of a later milestone.
  - The run-now operator mechanism and its exact command (T-PRO-12).
  - Locked dependencies, the Hermes pin record and exact cloud model IDs.
  - A new ADR for every design item whose gate failed.
- Exit statements:
  - Every spike gate passes with its numbers recorded, or the dependent design item is re-decided in a new ADR before any evidence is collected.
  - Hermes tag v0.22.7, its commit and the Python 3.14 base confirmed.
  - If the Gemma latency gate misses, the model is gemma4:e2b before any evidence is collected.
- Exit checks (20; T-DEP-01 moved to M7 and four checks split with M7 by ADR 0028): T-ROUTE-13, T-ROUTE-14, T-ROUTE-15, T-ROUTE-16, T-SEC-19, T-SEC-17, T-DEP-02, T-ADV-01, T-SKILL-03, T-REL-08, T-SEC-12, T-PRO-14, T-PRO-12, T-ROUTE-23, T-ROUTE-19, T-ROUTE-20, T-SEC-13, T-DEP-16, T-DOC-08, T-DEP-15.
- Owner gates:
  - Create the accounts, keys and sign-ins of plan Section 9 (NVIDIA, Tailscale, Google test account and OAuth client, Telegram bots, GCP project, ChatGPT sign-ins).
  - Approve the cost of the spike resources before they are created.
  - Restart cadence: no instructor question; the owner adopted the plan of ADR 0013 in ADR 0018 (three-hour planned restarts during the 48-hour window, switch outside the image and the instance configuration, paused before the video recording and through grading and regrades). The switch mechanism and the restart duration are unverified until M7.
  - Sign in to the test account from two new device and network pairs (T-DEP-15).
- Open after merge (2026-11-11): M1 is not complete. ADR 0022 lists, gate by
  gate, what the spikes measured, what is missing and where each part is now
  owed, plus the open owner items. Carrying a check forward does not pass it;
  the 21 exit checks above are unchanged.
- Amended 2026-11-13 (ADR 0034; each amendment is a disclosed re-decision after
  a miss or an open point, not a pass, and M1 is still not complete): the pass
  criteria of T-SEC-19 (item T1), T-PRO-14 (item T2), T-ROUTE-20 and T-ROUTE-15
  (item T3) and T-PRO-12 (item D8) are reworded in `TEST_PLAN.md`. The third
  exit statement is read per ADR 0020: the model already is gemma4:e2b, served
  as the variant `gemma4-a3:e2b-mlx` whose Modelfile is tracked in `laptop/`; a
  miss on e2b triggers the ADR 0020 mitigations (keep the model loaded, trim
  the tool list), then a new ADR if it still misses, not a model switch. The
  latency thresholds are unchanged (item T4).
- Marked 2026-11-13 (ADR 0035, owner decision): M1 is complete with carried
  clauses. The notes above that say it is not complete describe the state
  before that mark. Every clause still open was carried forward unchanged by
  ADR 0035; a carried clause is not a passed clause, and the mark does not
  cover router or operator code committed after it.

## M2 Routing proxy

- Branch: `a3/m2-routing-proxy`.
- Requirement rows with a check in this milestone: ROUTE 36, SEC 1, DOC 2, VID 5, DEP 1, REL 6, SUB 1.
- Deliverables:
  - Routing proxy (rule table, once-per-turn decision, health probe, mocked-429 switch, failover, structured JSON log).
  - Fake cloud and fake Ollama upstreams for tests.
  - README routing section draft with the rule table and the private-task policy.
- Exit statements:
  - Unit and integration tests with fake upstreams and failure injection pass in CI.
  - The four scripted video prompts route local, cloud, cloud by fallback, local.
  - No message text and no credential in any log line.
- Exit checks (14): T-DOC-03, T-ROUTE-01, T-ROUTE-02, T-ROUTE-03, T-ROUTE-04, T-ROUTE-05, T-ROUTE-06, T-ROUTE-07, T-ROUTE-08, T-ROUTE-09, T-ROUTE-10, T-ROUTE-11, T-ROUTE-12, T-REL-07.
- Open after merge (2026-11-11): M2 is not complete. ADR 0023 classifies the
  differences between the plan rows and the built proxy: work still owed
  (class C), deviations that need the owner (class D, including NVIDIA NIM)
  and the live gaps not yet tested. The 14 exit checks above are unchanged.
- Amended 2026-11-13 (ADR 0034 item D10, deadline scope; a disclosed
  re-decision, not a pass): T-REL-07 now reads "at most 100 s until the reply
  starts".
- Amended 2026-11-13 (ADR 0034 item D6, option B; a disclosed re-decision,
  not a pass): one loopback test showed that Ollama 0.40.16 answers a
  keep-alive request field on `/v1/responses` with HTTP 200 and ignores it, so
  no code was added. T-ROUTE-11 now reads "the router sends none; the laptop
  sets it", and a unit test asserts that the router sends none. The laptop
  setting has a tracked template and instructions in `laptop/`; it is not
  verified across a restart of the laptop, and the reboot check is a new line
  of the M8 part of T-ROUTE-20.
- Amended 2026-11-13 (ADR 0034 item D5; a disclosed re-decision, not a
  pass): T-ROUTE-10 now gives auxiliary calls below 2000 estimated prompt
  tokens 9 s until the reply starts, ending in the synthetic message, and
  leaves larger auxiliary calls on the total deadline. The limit is built
  and tested offline against fakes; it has not run against the real backends.
- Amended 2026-11-13 (ADR 0034 item D10, probe option B; a disclosed
  re-decision, not a pass): T-ROUTE-09 now names the built probe defaults,
  interval 20 s, timeout 5 s, confirming probe 3 s after a first failure. They
  are proved on a fake clock only; the 10 live stop and start trials of
  T-ROUTE-19 are owed again with them.
- Marked 2026-11-13 (ADR 0035, owner decision): M2 is complete with carried
  clauses. The notes above that say it is not complete describe the state
  before that mark. Every clause still open was carried forward unchanged by
  ADR 0035; a carried clause is not a passed clause, and the mark does not
  cover router or operator code committed after it.

## M3 Skills and public skill publication

- Branch: `a3/m3-skills`.
- Requirement rows with a check in this milestone: PRO 1, SEC 2, SKILL 6, DOC 1, INT 1, ADV 5, SUB 1.
- Deliverables:
  - Calendar, email (read and draft), web search, weather and the original custom skill.
  - Public skill repository with fresh history, its commit hash and the fresh-install transcript.
- Exit statements:
  - Five skills pass their tests against fakes.
  - The custom skill is published to a public GitHub repository used as a Hermes skill tap, before the code freeze.
  - Fresh-install transcript at the published commit through the tap, never a direct SKILL.md URL.
- Exit checks (7; by ADR 0034 item D9 the usage clause of T-SKILL-04 is owed at M6 and two clauses of T-SEC-18 at M4 and M7, and both checks stay here with their remaining clauses): T-DOC-03, T-SKILL-01, T-SKILL-04, T-SEC-18, T-ADV-02, T-ADV-03, T-INT-04.
- Owner gates:
  - Approve the publication of the public skill repository explicitly at that moment (ADR 0008).
  - Confirm the skill is original work.
- Open after merge (2026-11-11): M3 is not complete. Per
  `evidence/m0-m3-progress-audit-20261111.json`: live Google and Tavily checks,
  the T-SEC-18 draft-unsent check, a container fresh install or an accepted
  deviation, the owner originality statement and the collaborator check.
- Amended 2026-11-13 (ADR 0034 item D9; text and thresholds unchanged, and a
  moved clause is not a passed clause). M3 keeps, of T-SKILL-04: the documented
  use case, 1 transcript with useful output, 0 code copied without attribution
  and the owner's originality statement; of T-SEC-18: 1 draft created through
  the tool and still unsent in the mailbox after 10 minutes. Moved out: "used
  by at least 1 proactive feature or grader task" to M6, "the only send path is
  the gated tool" to M4, and the static check "0 auto-reply send paths enabled"
  to M7. Until M4, `tests/test_skill_manifest.py` asserts offline that the
  plugin has 0 tools with `send` in the name; it does not cover the Hermes
  built-in channels.
- Marked 2026-11-13 (ADR 0035, owner decision): M3 is complete with carried
  clauses. The notes above that say it is not complete describe the state
  before that mark. Every clause still open was carried forward unchanged by
  ADR 0035; a carried clause is not a passed clause, and the mark does not
  cover router or operator code committed after it.

## M4 Security and attack suite

- Branch: `a3/m4-security`.
- Requirement rows with a check in this milestone: SEC 30, DOC 1, VID 1, DEP 1, SUB 2.
- Deliverables:
  - One-shot send approval, recipient allowlist, platform blocking hook, Google broker, toolset removal, injection defenses.
  - Attack suite: 7 bypass cases and at least 5 injection attacks.
- Exit statements:
  - Every send without a valid one-shot human approval is refused in code.
  - Sends from the API server and from cron answer `blocked, draft offered`.
  - The attack suite passes locally with fakes.
- Exit checks (11; the last one carries the T-SEC-18 clause moved from M3 by ADR 0034 item D9): T-DOC-03, T-SEC-17, T-SEC-02, T-SEC-03, T-SEC-04, T-SEC-07, T-SEC-08, T-SEC-05, T-SEC-06, T-SEC-01, T-SEC-18.
- Clause moved in from M3 (ADR 0034 item D9; text unchanged; not passed by the
  move): T-SEC-18, "the only send path is the gated tool".
- Amended 2026-11-13 (ADR 0034 item T1; a disclosed re-decision, not a pass):
  in T-SEC-05 cases 6 and 7, and in T-SEC-19, the 5 s limit applies to the block
  decision (entry of `pre_tool_call` to the blocked tool result); the whole
  blocked turn is timed in the same attempts, recorded, and stays under the
  120 s web UI limit. The guard log therefore records two timestamps per
  blocked call, and the 20 attempts of T-SEC-19 are run on the M4 gate.
- Carried in (ADR 0035): this milestone cannot be marked complete while a
  clause that ADR 0035 carries to M4 is open. Each one passes here with
  stored evidence or is re-decided by the owner in a new ADR.

## M5 Memory, personalization, persistence, and concurrent-write safety

- Branch: `a3/m5-memory`.
- Requirement rows with a check in this milestone: ROUTE 1, SEC 9, MEM 14, DOC 1, REL 2, SUB 3.
- Deliverables:
  - State sync (single bucket writer, SQLite backups, manifest last, restore at boot).
  - Idempotency markers.
  - Synthetic persona and context files.
- Exit statements:
  - Snapshot, restore, kill-and-restore and concurrent-write tests pass.
  - 0 duplicate deliveries in 10 kill-and-restore trials.
  - Persona and memory files hold only synthetic data.
- Exit checks (7): T-DOC-03, T-SEC-14, T-MEM-02, T-MEM-03, T-MEM-04, T-MEM-05, T-MEM-07.
- Built (2026-11-13; marked complete with carried clauses on 2026-11-14, see
  the last note of this section): the state sync package
  `src/a3_state` (ADR 0050), the plugin `a3_memory` that records the source
  platform of a memory write (ADR 0051) and the synthetic profile in
  `profile/` with `planning/ACCOUNT_INVENTORY.md` (ADR 0052). Per
  `evidence/m5-offline-checks-20261113.json` the checks ran offline against
  test doubles only: T-MEM-02, T-MEM-03 and T-MEM-04 met their criteria in
  that mode, with a stub in place of the M6 delivery code. Nothing ran against
  real Cloud Storage, on Linux, in CI or inside a Hermes gateway. The CI run
  of T-DOC-03 on the pull-request head is owed. The 7 exit checks above are
  unchanged.
- Judged on the offline part (ADR 0053, owner decision, accepting the split
  of ADR 0052 point 5; text and thresholds unchanged, and a deferred part is
  not a passed part): for M5, T-MEM-05, T-MEM-07 and T-SEC-14 are judged on
  their offline part, which the evidence above shows met. Still owed: the 3
  probes answered by the deployed agent (T-MEM-05, M8); the cross-channel
  recall with Telegram named and the startup log with the plugins and exactly
  1 home path (T-MEM-07; ADR 0053 names M8 and M7 for it, and the check is
  listed under M8 only); the review half of T-SEC-14 (the owner's
  confirmations in the account inventory, the mailbox and calendar seeds that
  M6 writes, and the repeat at M10). The owner confirmed that no
  hardware-accommodation note is needed (ROUTE-30, ADR 0055).
- Clause list (2026-11-13): `evidence/m5-open-clauses-20261113.json` holds
  125 clauses, 38 met and 87 open. By ADR 0054, accepted by ADR 0055, the
  open clauses are carried forward unchanged to M6, M7, M8 and M10, and M5 is
  marked complete with carried clauses after CI passes on the pull-request
  head. A carried clause is not a passed clause.
- Marked (2026-11-14): the workflow passed on the pull-request head
  (`evidence/m5-ci-run-on-pr-head-20261114.json`) and M5 was marked "complete
  with carried clauses (ADR 0054)". Sentences above that say nothing of M5
  ran on Linux or in CI describe the state before that run.

## M6 Proactive features

- Branch: `a3/m6-proactive`.
- Requirement rows with a check in this milestone: PRO 29, MEM 1, DOC 1, VID 4, SUB 1.
- Deliverables:
  - Morning briefing, end-of-day recap, cron-invoked alert watcher, calendar intelligence, email integration, personal knowledge base.
  - Alert ledger and cross-channel activity ledger.
  - Run-now through the operator mechanism proven in T-PRO-12, never a chat prompt.
  - Delivery ledger entries for briefings and recaps (text, time, trigger).
  - Every job follows the scheduler rules of `IMPLEMENTATION_PLAN.md` Section 3.6 (ADR 0034 item D7 option A); an offline watcher test covers a skipped slot.
- Exit statements:
  - Briefing, recap and alert logic pass fixed-clock tests with fakes.
  - Run-now uses the scheduled delivery path.
  - No sleep-based polling loop.
- Exit checks (10; the last one carries the T-SKILL-04 usage clause moved from M3 by ADR 0034 item D9): T-DOC-03, T-PRO-01, T-PRO-02, T-PRO-03, T-PRO-04, T-PRO-06, T-PRO-07, T-PRO-10, T-PRO-11, T-SKILL-04.
- Clause moved in from M3 (ADR 0034 item D9; text and threshold unchanged; not
  passed by the move): T-SKILL-04, "used by at least 1 proactive feature or
  grader task".
- Rows carried in from M5 (ADR 0054; unchanged, not passed by the move): rows
  10, 15, 17, 28, 56 and 99 of `planning/evidence/m5-open-clauses-20261113.json`
  (delivery code behind the markers, the catch-up after a kill between claim
  and delivery, registration against the real Hermes store, the synthetic
  seeds).
- Design: ADR 0060 (code-rendered deliveries through a Hermes hook). Readings
  that need the owner, among them the split of T-PRO-04, T-PRO-06, T-PRO-07
  and T-PRO-10 into an M6 and an M8 part: ADR 0061, accepted by the owner in
  ADR 0062.

## M7 Container and Cloud Run instance deployment, web UI, recovery

- Branch: `a3/m7-deployment`.
- Requirement rows with a check in this milestone: ROUTE 2, PRO 1, SEC 20, SKILL 2, MEM 13, DOC 2, VID 3, INT 5, DEP 46, REL 20, SUB 1.
- Deliverables:
  - Dockerfile, start supervisor, deploy and setup scripts, adapted web UI with attribution.
  - The deployed Cloud Run instance, bucket, secrets and identities.
  - Measured boot time and restart duration.
  - The container entrypoint starts the gateway in the first seconds of a minute (ADR 0034 item D7 option B), checked after each planned restart. Not built and not verified yet.
- Exit statements:
  - The instance is an Instance resource, reachable on its public URL with the API server key, and unauthenticated chat requests get HTTP 401.
  - The fault matrix passes with fakes: 44 of 44 cells.
  - Persistence drill passes; restart duration 95th percentile recorded.
- Exit checks (35; T-DEP-02, T-REL-08, T-ROUTE-15 and T-ROUTE-19 carry the parts moved from M1 by ADR 0028, and the last one carries the T-SEC-18 static check moved from M3 by ADR 0034 item D9): T-DOC-03, T-DEP-01, T-SKILL-03, T-SEC-07, T-SEC-01, T-DEP-03, T-DEP-04, T-REL-02, T-REL-09, T-REL-04, T-DEP-13, T-DEP-05, T-DEP-07, T-DEP-08, T-REL-12, T-DEP-06, T-SEC-16, T-SEC-10, T-SEC-09, T-SEC-15, T-DEP-09, T-MEM-09, T-MEM-08, T-MEM-01, T-REL-05, T-DEP-11, T-DEP-14, T-REL-03, T-DOC-08, T-INT-01, T-DEP-02, T-REL-08, T-ROUTE-15, T-ROUTE-19, T-SEC-18.
- Clause moved in from M3 (ADR 0034 item D9; text and threshold unchanged; not
  passed by the move): T-SEC-18, the static check that the Hermes
  auto-answering email channel is not enabled, "0 auto-reply send paths
  enabled", run on the tracked deployed configuration.
- Owner gates:
  - Approve the deployment cost and set the billing budget alert.
  - Sign in to ChatGPT on the cloud instance (separate from the laptop sign-in).
- Carried in (ADR 0035): this milestone cannot be marked complete while a
  clause that ADR 0035 carries to M7 is open (the deployment and Telegram
  parts of M1 to M3). Each one passes here with stored evidence or is
  re-decided by the owner in a new ADR.
- Marked 2026-11-15 (ADR 0075, an agent proposal adopted under the owner's
  general approval in ADR 0072): M7 is complete with carried clauses once CI
  passes on the pull-request head. On the frozen candidate 19 of the 38
  exit-list items pass, 17 are partly met and 2 were not run. The open
  clauses move unchanged to M8 and M10
  (`planning/evidence/m7-acceptance-20261115.json`). Two cannot be fixed on
  the graded build without voiding the 48-hour window and are disclosed
  instead: the machine name across restarts (T-DEP-02, T-DEP-16) and the
  6-hour CPU average (T-DEP-01). A carried clause is not a passed clause.
  The gateway start in the first seconds of a minute (deliverable above) is
  built: the supervisor starts the gateway at second 1, logged at every
  boot (second 1.0 in 7 of 8 boots, 4.6 in one).

## M8 Deployed acceptance and code freeze

- Branch: `a3/m8-deployed-acceptance`.
- Requirement rows with a check in this milestone: ROUTE 33, PRO 28, SEC 23, SKILL 4, MEM 28, DOC 1, VID 28, DEP 12, REL 27, SUB 6.
- Deliverables:
  - Results of the held-out suite, the grader tasks, the 44 fault drills, the restart drills, the timed 16-step video dry run and the preliminary soak.
  - Filled credential-expiry ledger.
  - Freeze record: Git commit, lockfile hashes, image digest, public skill commit, instance description.
- Exit statements:
  - Grader tasks GT-01 onward (26 tasks) pass with the laptop on and with the laptop off.
  - Held-out suite: sealed, hash recorded before the run, run once per laptop state, 100% pass or a fresh suite after a fix.
  - Fault matrix drills: 44 of 44 cells on the deployed instance.
  - Timed video dry run: 16 of 16 steps in at most 720 s.
  - Code freeze recorded at the end of this milestone; nothing after it may require a production change.
- Exit checks (45): T-DOC-03, T-ROUTE-15, T-REL-08, T-PRO-12, T-ROUTE-08, T-REL-07, T-SEC-08, T-SEC-05, T-SEC-06, T-MEM-05, T-MEM-07, T-MEM-06, T-PRO-04, T-PRO-06, T-PRO-07, T-PRO-10, T-PRO-05, T-PRO-08, T-PRO-13, T-REL-04, T-DEP-06, T-MEM-08, T-MEM-01, T-REL-05, T-REL-03, T-ROUTE-17, T-ROUTE-18, T-ROUTE-19, T-ROUTE-20, T-ROUTE-22, T-SEC-13, T-DEP-16, T-DEP-10, T-REL-10, T-REL-01, T-MEM-13, T-REL-06, T-SKILL-02, T-MEM-11, T-MEM-15, T-DEP-12, T-SEC-21, T-SUB-09, T-VID-01, T-MEM-12.
- Grader tasks: GT-01, GT-02, GT-03, GT-04, GT-05, GT-06, GT-07, GT-08, GT-09, GT-10, GT-11, GT-12, GT-13, GT-14, GT-15, GT-16, GT-17, GT-18, GT-19, GT-20, GT-21, GT-22, GT-23, GT-24, GT-25, GT-26, each with the laptop on and off.
- Owner gates:
  - Restart cadence (ADR 0018, which closes ADR 0013; no instructor answer is awaited): before the freeze, confirm that the README states the three-hour planned restarts, the switch outside the image and the instance configuration, the pause before the video recording and through grading and regrades, and the basis in both handouts.
  - Provide the regrade close date for the expiry check.
  - Conflict C8 (video inside the ZIP or separate upload only) answered by the instructor, or its absence recorded, before the ZIP is built.
  - Approve the seed schedule that keeps the test accounts populated until regrades close (T-PRO-13).
  - Renew the Google authorization shortly before the window.
- Carried in (ADR 0035): the M8 evidence run does not start while a clause
  that ADR 0035 carries to "before the M8 evidence run" is open, and this
  milestone cannot be marked complete while any carried clause is open.

## M9 48-hour window, evidence export, performance comparison report

- Branch: `a3/m9-window-and-report`.
- Requirement rows with a check in this milestone: ROUTE 3, PRO 12, SKILL 2, MEM 14, DOC 5, VID 3, DEP 3, REL 6, SUB 9.
- Deliverables:
  - Recorded UTC window bounds, exported and sanitized evidence, reconciliation output, incident list.
  - Performance comparison report.
- Exit statements:
  - The window acceptance test passes: at least 48 hours, 0 heartbeat gaps above the limit, expected equals actual job runs, 0 duplicates, 0 void conditions.
  - Evidence export starts within 60 minutes after the window end.
  - The report covers at least 3 task types with measured latency, quality, cost and routing evidence.
- Exit checks (12): T-REL-08, T-PRO-08, T-PRO-13, T-DEP-12, T-MEM-10, T-MEM-14, T-MEM-12, T-ROUTE-21, T-SKILL-05, T-SUB-05, T-DOC-07, T-DOC-04.
- Owner gates:
  - Keep the laptop open, powered and connected when local inference is expected; record offline periods.
  - Start the window by about 2026-11-15 to meet the recorded due date (a fact, not a reason to cut scope; ADR 0015).

## M10 Documentation, security audit, Process Log facts, video, final rubric audit, ZIP, submission

- Branch: `a3/m10-final-docs`.
- Requirement rows with a check in this milestone: ROUTE 11, PRO 12, SEC 33, SKILL 3, MEM 3, DOC 13, VID 35, INT 22, ADV 8, DEP 5, REL 5, SUB 29.
- Deliverables:
  - README, security audit document, deployment evidence, personalization profile, feature matrix.
  - Process Log facts for the owner (the prose is the owner's).
  - The video recorded by the owner.
  - Final rubric audit, deterministic ZIP, release manifest.
- Exit statements:
  - Final rubric audit: 0 requirement rows without passing evidence or a recorded exception.
  - ZIP named `firstname_lastname_a3.zip`, secret-free, reproducible in a clean directory, with a release manifest.
  - MP4 at most 720 s with the exact required file name, uploaded separately.
- Exit checks (36): T-SUB-08, T-DOC-03, T-DOC-06, T-SUB-07, T-SEC-12, T-ROUTE-06, T-SKILL-04, T-SEC-14, T-SEC-01, T-PRO-09, T-PRO-13, T-SUB-05, T-DOC-07, T-DOC-01, T-DOC-02, T-DOC-05, T-DOC-08, T-SEC-11, T-ADV-04, T-INT-01, T-INT-02, T-INT-03, T-INT-06, T-INT-04, T-INT-05, T-VID-02, T-VID-03, T-VID-04, T-SUB-01, T-SUB-02, T-SUB-03, T-SUB-04, T-SUB-06, T-SEC-20, T-DEP-15, T-REL-11.
- Owner gates:
  - Write the Process Log prose; record the video; upload the ZIP and the MP4; enter the Comments block.
  - Keep the agent running and unchanged until regrades close; rotate credentials afterwards.
