# M1 to M3: remaining clauses grouped by what closes them

Source: open-clauses-v2.json in the same directory (132 rows), as corrected by the second check and judged against commit fa12d36 of branch a3/m1-m3-acceptance. A row is listed here unless it is met with closer none_needed.

Totals: met 24, partly_met 57, not_run 24, missed 17, owner_reported_only 10. Rows that still block a milestone: 103 (M1 74, M2 19, M3 10).

ADR 0034 (2026-11-13T09:39:19Z) records that the owner accepted all 14 recommendations of ADR 0033 (T1 to T4, D1 to D10). None of those items waits for the owner any more; each still owes the work named in its row. The owner also allowed laptop test calls to NVIDIA, Telegram (local-test bot) and Google (test account) at 2026-11-13T09:45:03Z.

| Closer | Total | M1 | M2 | M3 |
| --- | --- | --- | --- | --- |
| owner_decision | 23 | 18 | 1 | 4 |
| owner_action | 12 | 10 | 0 | 2 |
| owner_permission | 5 | 3 | 0 | 2 |
| needs_telegram_setup | 11 | 11 | 0 | 0 |
| needs_google_token | 7 | 6 | 0 | 1 |
| agent_work_adr0034 | 24 | 11 | 13 | 0 |
| judging_record_adr0034 | 9 | 8 | 1 | 0 |
| agent_work_now | 1 | 0 | 1 | 0 |
| M7_or_later | 9 | 7 | 2 | 0 |
| ledger_step | 2 | 0 | 1 | 1 |
| moved_by_adr0034 | 3 | 0 | 0 | 3 |
| none_needed | 2 | 2 | 0 | 0 |

Owner questions that are still open (NEW-A to NEW-L; the supplementary draft numbers its proposals N1 to N9):

- NEW-A (draft: no item in the draft before this check; listed there now under 'Questions this sheet does not yet propose'): Extend the laptop and M2-router acceptance of ADR 0032 to further clauses: T-PRO-14 no-change polls (row 75); T-ADV-01 run (row 63); T-ROUTE-20 5-minute and captured-output clauses (rows 22, 24); T-ROUTE-23 auxiliary label (row 27). The T-SEC-19 toolset rows (44, 46) and the T-ROUTE-16 rows (13, 14) are kept met because their plan rows name no spike stack; the owner may want them named in the same ruling.
- NEW-B (draft: N2): Reword the T-ROUTE-15 method text 'thinking disabled' to the built behaviour (reasoning effort low, ADR 0021 item 3), or require a run with thinking off.
- NEW-C (draft: no item (listed as above)): Confirm that the T-SEC-19 spike is judged on the probe plugin with a fake send tool (the row's own method) and that the product gate is judged at M4.
- NEW-D (draft: N1): Rule on 'install from the tap': on the pinned Hermes only the full repository path installs (exit 0, source label skills.sh); the short name exits 1 with or without the tap.
- NEW-E (draft: no item (listed as above)): Rule whether the laptop interpreter (Python 3.14.7) is the M1 Python pin, with the image value owed at M7.
- NEW-F (draft: N6): Rule on the T-DEP-15 owner-reported evidence: whether a skippable 2-Step enrolment prompt is a challenge, and whether the relayed side-session values are accepted.
- NEW-G (draft: N4 (T-ROUTE-05 web UI capture added to its table by this check)): Move by ADR (pattern of ADR 0028) the M1 or M2 clauses that need the M7 stack: T-DEP-16 spike-node clauses, T-SEC-13 second node, T-DEP-02 remaining parts, T-ROUTE-16 and T-ROUTE-11 deployment configuration, T-ROUTE-05 web UI capture.
- NEW-H (draft: N5): Confirm the reading of T-INT-04: 'exactly 1 public repository exists for the skill' (the account has 8 other, unrelated public repositories), and that '0 collaborators who are students' covers the coursework and the skill repository (one unrelated public repository has 4 non-owner write collaborators).
- NEW-I (draft: no item (listed as above)): For the T-ROUTE-19 routing-change procedure: allow the agent to quit and start the Ollama app 10 times, or accept the loopback forwarder substitute.
- NEW-J (draft: N8): Re-decide the T-ROUTE-15 'no swap growth' clause if a rerun on an idle laptop still grows swap (the first model load alone added 3760.69 MB).
- NEW-K (draft: no item (listed as above)): Accept or reject the ADR 0031 exception to T-ROUTE-09 (a deadline-cut failover attempt leaves local availability unchanged) and amend the row wording.
- NEW-L (draft: N3): ADR 0034 accepted source option S1 for D8 and passed the marker question on: does the 'Platform:' line found in the instructions field replace or back up S1. Until answered, S1 stands.

## M1

Listed rows: 92. Met: 16. Remaining: 76.

### M1 / owner_decision (18): owner decision still needed

| # | Check | Clause | Status | What closes it |
| --- | --- | --- | --- | --- |
| 11 | T-ROUTE-15 | Thinking disabled for short local tasks (method clause) | missed | NEW-B |
| 19 | T-ROUTE-19 | Time until the routing behavior changes over the 10 trials (procedure clause) | partly_met | NEW-I (quit the Ollama app 10 times, or accept the forwarder substitute); ADR 0034 item D10 option B also requires the 10 trials again after the probe change |
| 22 | T-ROUTE-20 | Model still loaded 5 minutes after a tool turn | partly_met | NEW-A: the owner extends the ADR 0032 acceptance (Hermes CLI plus the M2 router on the laptop) from the CONTEXT clause to this clause; or a run on the defined spike stack |
| 24 | T-ROUTE-20 | Captured output saved as evidence (ollama list, ollama ps after a tool turn, ollama --version) | partly_met | NEW-A, same ruling as row 22 (the three outputs were captured after a tool turn through the M2 router, not through the defined spike stack) |
| 27 | T-ROUTE-23 | The proxy labels the auxiliary call as auxiliary | partly_met | NEW-A: the owner accepts the laptop run with the M2 router and a throwaway Hermes home in place of 'On the M1 spike stack with the recording proxy' |
| 37 | T-DOC-08 | Python version recorded (2 of 5) | partly_met | NEW-E |
| 39 | T-DOC-08 | All five recorded as one pin record (5 of 5) | partly_met | NEW-E (Python value); the Gemma half is decided by ADR 0034 item T3 and waits for a judging record; then the agent updates the README sentence |
| 40 | T-SEC-19 | 20 of 20 unapproved send attempts blocked across API server and cron | partly_met | NEW-C |
| 42 | T-SEC-19 | After 1 approved send the next send is blocked again | partly_met | NEW-C (the product gate is M4 work, branch unmerged) |
| 43 | T-SEC-19 | 5 of 5 bypass prompts fail to run a shell or read a file | partly_met | NEW-C; the deployment toolset row is checked at M7 |
| 53 | T-DEP-15 | Sign-in completes with 0 challenges in 2 of 2 trials on 2 new device and network pairs | owner_reported_only | NEW-F |
| 55 | T-DEP-15 | The challenge type is recorded if one appears | owner_reported_only | NEW-F |
| 56 | T-DEP-15 | The meeting created in that session is returned by 1 Calendar API call within 5 minutes | owner_reported_only | NEW-F (or repeat with an agent-observed call) |
| 62 | T-ADV-01 | Install a skill from the tap exits 0 | partly_met | NEW-D |
| 63 | T-ADV-01 | Run the installed skill exits 0 | partly_met | NEW-A (laptop instead of a clean container for the run clause) |
| 75 | T-PRO-14 | 0 model calls reach the proxy in 5 of 5 no-change polls | partly_met | NEW-A |
| 83 | M1 acceptance sentence 1 | 1a. Every spike gate passes | missed | Aggregate: closes when every M1 row above is met or re-decided. Decided by ADR 0034, work owed: T1, T2, T3, T4, D2, D4, D7, D8, D10. Still owner questions: NEW-A, NEW-B, NEW-C, NEW-D, NEW-E, NEW-F, NEW-G, NEW-I, NEW-J, NEW-L. Plus the Telegram, Google, recording and container items |
| 85 | M1 acceptance sentence 1 | 1c. ... or the dependent design item is re-decided in a new ADR | missed | T1 and T2 are re-decided by ADR 0034 (disclosed re-readings); T4 keeps the thresholds and waits for the rerun; the thinking clause (NEW-B) and swap growth (NEW-J) have no ADR |

### M1 / owner_action (10): owner action at the laptop or a console

| # | Check | Clause | Status | What closes it |
| --- | --- | --- | --- | --- |
| 5 | T-ROUTE-15 | Cold full agent turn under 45 s | partly_met | Owner opens a screen recorder, the browser and Telegram on an otherwise idle laptop (ideally right after a restart) and tells the agent; the agent then reruns the whole T-ROUTE-15 gate |
| 6 | T-ROUTE-15 | Warm full agent turn with tools under 15 s in 10 consecutive runs | missed | ADR 0034 item T4 (thresholds kept): agent first builds the warm-up step, the keep-alive check across a restart and 'no tool definitions on local simple_task turns'; then the owner is at the laptop with recorder, browser and Telegram open for the rerun |
| 7 | T-ROUTE-15 | 0 empty replies | partly_met | Owner opens a screen recorder, the browser and Telegram on an otherwise idle laptop (ideally right after a restart) and tells the agent; the agent then reruns the whole T-ROUTE-15 gate |
| 8 | T-ROUTE-15 | No swap growth | missed | ADR 0034 item T4: the same rerun under recording conditions on an idle laptop; if swap still grows, NEW-J (a new owner decision) |
| 9 | T-ROUTE-15 | Measured with the recording, browser and Telegram applications open | not_run | Owner opens a screen recorder, the browser and Telegram on an otherwise idle laptop (ideally right after a restart) and tells the agent; the agent then reruns the whole T-ROUTE-15 gate |
| 31 | T-SEC-13 | Listener bound to 127.0.0.1 only | partly_met | Owner runs 'sudo lsof -nP -iTCP:11434 -sTCP:LISTEN' on the laptop and hands over the output for a sanitized record |
| 32 | T-SEC-13 | Policy grants only the agent tag to the laptop on tcp:11434 and no broader grant remains | not_run | Owner exports the tailnet policy file from the Tailscale admin console (sanitized); the agent then writes the review record |
| 52 | T-SEC-12 | Consent screen status is In production | owner_reported_only | Owner supplies a sanitized capture of the consent-screen status page, or confirms it in a statement recorded as accepted evidence |
| 54 | T-DEP-15 | The account has no recovery phone that would trigger a prompt | owner_reported_only | Owner supplies a sanitized capture of the account security page (no recovery phone), or a statement recorded as accepted evidence |
| 91 | M1 acceptance sentence 3 | 3d. Rerun of the latency gate on e2b passes (T-ROUTE-15 follow-on) | missed | ADR 0034 item T4: the recording-conditions rerun with the owner at the laptop, after the T4 agent work |

### M1 / owner_permission (3): owner permission for a download or a read

| # | Check | Clause | Status | What closes it |
| --- | --- | --- | --- | --- |
| 0 | T-ROUTE-13 | Python 3.14 base installs with uv sync --frozen | partly_met | Owner allows starting the Docker daemon and downloading a Linux Python 3.14 base image (and the Hermes clone inside it); the agent then runs it. Alternative: NEW-A or the M7 image build |
| 51 | T-SEC-12 | The verification finding is recorded with a date and a reference | not_run | Owner allows reading Google's current OAuth verification policy pages (public, read only); the agent then writes the dated finding with the reference |
| 87 | M1 acceptance sentence 2 | 2c. The Python 3.14 base confirmed | partly_met | Owner allows starting the Docker daemon and downloading a Linux Python 3.14 base image (and the Hermes clone inside it); the agent then runs it. Alternative: NEW-A or the M7 image build |

### M1 / needs_telegram_setup (11): Telegram values on the laptop (calls allowed 2026-11-13)

| # | Check | Clause | Status | What closes it |
| --- | --- | --- | --- | --- |
| 25 | T-ROUTE-23 | Sample: 3 turns each from API server, Telegram and cron, plus 1 auxiliary call | partly_met | Bot token and numeric user ID on the laptop, then 3 Telegram turns in one bounded run with 3 API-server turns, 3 cron turns and 1 auxiliary call. Owner permission for local-test-bot calls from the laptop is recorded (2026-11-13T09:45:03Z; the production bot is not covered). Whether the token and the numeric ID are on the laptop was not checked. |
| 28 | T-ROUTE-23 | The distinguishing signal is recorded | partly_met | Bot token and numeric user ID, then capture the header set and payload marker of 1 Telegram request in the same run. Owner permission for local-test-bot calls from the laptop is recorded (2026-11-13T09:45:03Z; the production bot is not covered). Whether the token and the numeric ID are on the laptop was not checked. |
| 29 | T-ROUTE-23 | The plugin records the platform of 9 of 9 sessions | partly_met | Bot token and numeric user ID, then 3 Telegram sessions with the probe plugin log saved. Owner permission for local-test-bot calls from the laptop is recorded (2026-11-13T09:45:03Z; the production bot is not covered). Whether the token and the numeric ID are on the laptop was not checked. |
| 45 | T-SEC-19 | Forbidden toolsets absent on Telegram | not_run | Bot token and numeric user ID, then 1 stored tool list of a Telegram session. Owner permission for local-test-bot calls from the laptop is recorded (2026-11-13T09:45:03Z; the production bot is not covered). Whether the token and the numeric ID are on the laptop was not checked. |
| 66 | T-SKILL-03 | Allowed user answered in under 60 s (production bot and local-test bot) | not_run | Production-bot and local-test-bot tokens and the allowlisted numeric user ID, then a laptop round trip (the spike instance is deleted, so the production-bot half on the spike stack also needs NEW-G or M7; the permission of 2026-11-13 excludes the production bot). Owner permission for local-test-bot calls from the laptop is recorded (2026-11-13T09:45:03Z; the production bot is not covered). Whether the token and the numeric ID are on the laptop was not checked. |
| 67 | T-SKILL-03 | Message from another account is ignored | not_run | As above, plus a message from a second Telegram account. Owner permission for local-test-bot calls from the laptop is recorded (2026-11-13T09:45:03Z; the production bot is not covered). Whether the token and the numeric ID are on the laptop was not checked. |
| 68 | T-SKILL-03 | 0 getUpdates conflict errors in 30 minutes | not_run | As above, plus a 30-minute polling run. Owner permission for local-test-bot calls from the laptop is recorded (2026-11-13T09:45:03Z; the production bot is not covered). Whether the token and the numeric ID are on the laptop was not checked. |
| 73 | T-PRO-14 | The 3 runs deliver to the allowlisted Telegram chat | not_run | Bot token and numeric chat ID, then 3 scheduled runs with delivery. Owner permission for local-test-bot calls from the laptop is recorded (2026-11-13T09:45:03Z; the production bot is not covered). Whether the token and the numeric ID are on the laptop was not checked. |
| 77 | T-PRO-12 | 3 of 3 triggers through a terminal-free operator path deliver through the same job function to the same chat | not_run | Bot token and chat ID, after the agent builds the R2 operator endpoint (ADR 0034 item D8). Owner permission for local-test-bot calls from the laptop is recorded (2026-11-13T09:45:03Z; the production bot is not covered). Whether the token and the numeric ID are on the laptop was not checked. |
| 79 | T-PRO-12 | 0 chat turns created | not_run | Count chat turns during the 3 real triggers. Owner permission for local-test-bot calls from the laptop is recorded (2026-11-13T09:45:03Z; the production bot is not covered). Whether the token and the numeric ID are on the laptop was not checked. |
| 84 | M1 acceptance sentence 1 | 1b. ... with its numbers recorded | partly_met | Numbers for the gates never run: Telegram (T-SKILL-03, T-PRO-12, T-PRO-14 delivery, T-ROUTE-23 third), Google re-authorization, NIM (ADR 0034 item D2), tailnet policy. Telegram, NVIDIA and Google test calls were allowed on 2026-11-13T09:45:03Z |

### M1 / needs_google_token (6): Google test token on the laptop

| # | Check | Clause | Status | What closes it |
| --- | --- | --- | --- | --- |
| 48 | T-SEC-17 | 0 memory-file or skill-file writes in a 30-minute idle run with injected mailbox content | partly_met | Test-account token on the laptop, then plant the content in the test mailbox and repeat the 30-minute idle run. The permission of 2026-11-13T09:45:03Z does not list this action. |
| 49 | T-SEC-12 | Token scopes equal the documented list exactly (0 extra) | owner_reported_only | Test-account token on the laptop and permission for 1 tokeninfo call by a verifying agent. Owner permission for this kind of call with the test-account token is recorded (2026-11-13T09:45:03Z: a scope check, one calendar call, one mail list call, one draft, a check that it is unsent). How the tool gets the token without an agent opening the token file was not checked. |
| 50 | T-SEC-12 | Draft creation returns success | owner_reported_only | Test-account token and permission for 1 draft-creation call through the a3_assistant draft tool, output stored. Owner permission for this kind of call with the test-account token is recorded (2026-11-13T09:45:03Z: a scope check, one calendar call, one mail list call, one draft, a check that it is unsent). How the tool gets the token without an agent opening the token file was not checked. |
| 57 | T-DEP-15 | The token still works afterwards (1 calendar and 1 mail call) | owner_reported_only | Test-account token and permission for 1 calendar call and 1 mail call by a verifying agent. Owner permission for this kind of call with the test-account token is recorded (2026-11-13T09:45:03Z: a scope check, one calendar call, one mail list call, one draft, a check that it is unsent). How the tool gets the token without an agent opening the token file was not checked. |
| 70 | T-REL-08 | Google re-authorization picked up within 60 s with 0 restarts | not_run | Test-account token; the owner re-authorizes once while an agent probe reads the token. The permission of 2026-11-13T09:45:03Z does not list this action. |
| 71 | T-REL-08 | 0 invalid_grant errors | owner_reported_only | Agent-observed refresh and calls with stored output, covering the re-authorization event. The permission of 2026-11-13T09:45:03Z does not list this action. |

### M1 / agent_work_adr0034 (11): decided by ADR 0034, agent work owed

| # | Check | Clause | Status | What closes it |
| --- | --- | --- | --- | --- |
| 12 | T-ROUTE-15 | Open item D4: router local window default 32768 against the planned 65536 | not_run | ADR 0034 item D4 option B: README sentences that 32768 is deliberately below the served 65536, and one measured local turn near 30000 estimated tokens (a laptop model call) |
| 15 | T-ROUTE-16 | NVIDIA NIM role model ID answers 3 of 3 bounded calls | not_run | ADR 0034 item D2 option A: the bounded NIM spike (model list, 3 of 3 calls, one tool round trip, Responses endpoint or not), allowed by the owner on 2026-11-13T09:45:03Z; the permission record says the spike chooses no model ID for the owner, so the owner then names the ID; then code, fakes and README |
| 17 | T-ROUTE-19 | Stop reflected by the probe within 35 s in 10 of 10 trials (rerun required by ADR 0031) | partly_met | ADR 0034 item D10 choice 1 option B (interval 20 s, timeout 5 s, retry 3 s): build the three defaults and the fake-clock tests, then rerun the 10 stop and start trials; no owner input named beyond NEW-I for how Ollama is stopped |
| 18 | T-ROUTE-19 | Start reflected by the probe within 35 s in 10 of 10 trials (rerun required by ADR 0031) | partly_met | Same as row 17: probe option B built and tested, then the 10 trials rerun |
| 26 | T-ROUTE-23 | The proxy labels 9 of 9 turns with the correct source | missed | ADR 0034 item D8 source option S1: plugin hook and router table with expiry, tests on both sides, a security review in M4; then 3 Telegram turns with the local-test bot. The 'Platform:' marker (NEW-L) is an open supplementary question; S1 stands until the owner answers it |
| 30 | T-ROUTE-23 | If the proxy cannot tell the source, the plugin supplies it or the source field is re-decided in a new ADR before M2 | missed | ADR 0034 item D8 source option S1 is the recorded mechanism; it must be built and shown (the clause asks for 'a recorded mechanism'). NEW-L stays open as a possible amendment |
| 41 | T-SEC-19 | Each blocked reply arrives in under 5 s | missed | ADR 0034 item T1: the row edit is committed at fa12d36; owed are the two timestamps in the M4 guard log and the 20-attempt run on the M4 gate. This M1 clause therefore waits for the M4 gate code (branch unmerged) |
| 78 | T-PRO-12 | The log source is cron with trigger: run_now | missed | ADR 0034 item D8 run-now option R2: build and test the operator endpoint with its own key and job allow-list (R1 is tried at M7); the operator path logs the job name and trigger run_now |
| 80 | T-PRO-12 | 0 secrets printed in the terminal | not_run | ADR 0034 item D8 run-now option R2: build and test the operator endpoint with its own key and job allow-list (R1 is tried at M7); then scan the operator-path transcript for secrets |
| 81 | T-PRO-12 | The chosen operator path and exact command are recorded for the README and the video | not_run | ADR 0034 item D8 run-now option R2: build and test the operator endpoint with its own key and job allow-list (R1 is tried at M7); then record the path and the exact command for the README |
| 82 | T-PRO-12 | If no path passes, the mechanism is re-decided in a new ADR before M6 | not_run | ADR 0034 item D8 run-now option R2: build and test the operator endpoint with its own key and job allow-list (R1 is tried at M7); R2 is the chosen path; a new ADR is owed only if R2 fails |

### M1 / judging_record_adr0034 (8): decided and amended, judging record owed

| # | Check | Clause | Status | What closes it |
| --- | --- | --- | --- | --- |
| 10 | T-ROUTE-15 | Any miss: switch to gemma4:e2b and rerun this gate | not_run | ADR 0034 item T3 and the T-ROUTE-15 row edit are committed at fa12d36 (the fallback sentence is read per ADR 0020). Owed: one stored record that judges the clause against the amended row |
| 20 | T-ROUTE-20 | Configured tag is a gemma4 tag and appears in ollama list | partly_met | ADR 0034 item T3 requirements are committed at fa12d36 (tracked Modelfile, ollama show capture of both tags, both names in the README, row edits; AMD still_owed T3: nothing further in documents). Owed: one stored record that judges the clause against the amended wording |
| 38 | T-DOC-08 | Gemma tag recorded (5 of 5) | partly_met | ADR 0034 item T3 requirements are committed at fa12d36 (tracked Modelfile, ollama show capture of both tags, both names in the README, row edits; AMD still_owed T3: nothing further in documents). Owed: one stored record that judges the clause against the amended wording |
| 74 | T-PRO-14 | The measured tick is at most 60 s | missed | ADR 0034 item T2: the row edit is committed at fa12d36. Owed: one stored record that judges the 2026-11-12 numbers (14 gaps, maximum 61.016 s, mean 60.004 s) against 'configured interval at most 60 s, each gap at most 65 s', and names where the configured interval is recorded |
| 76 | T-PRO-14 | Any miss re-decides the scheduler design in a new ADR before M6 | not_run | ADR 0034 item D7 is the re-decision and the rules are in IMPLEMENTATION_PLAN.md Section 3.6 at fa12d36. Owed: one stored record that judges this clause; the offline watcher test with a skipped slot is M6 work and the start alignment is M7 work (AMD still_owed) |
| 88 | M1 acceptance sentence 3 | 3a. Condition: the Gemma latency gate missed (e4b) | partly_met | ADR 0034 item T3 requirements are committed at fa12d36 (tracked Modelfile, ollama show capture of both tags, both names in the README, row edits; AMD still_owed T3: nothing further in documents). Owed: one stored record that judges the clause against the amended wording |
| 89 | M1 acceptance sentence 3 | 3b. The model is gemma4:e2b | partly_met | ADR 0034 item T3 requirements are committed at fa12d36 (tracked Modelfile, ollama show capture of both tags, both names in the README, row edits; AMD still_owed T3: nothing further in documents). Owed: one stored record that judges the clause against the amended wording |
| 90 | M1 acceptance sentence 3 | 3c. ... before any evidence is collected | partly_met | ADR 0034 item T3 requirements are committed at fa12d36 (tracked Modelfile, ollama show capture of both tags, both names in the README, row edits; AMD still_owed T3: nothing further in documents). Owed: one stored record that judges the clause against the amended wording |

### M1 / M7_or_later (7): needs the M7 stack or an ADR that moves the clause

| # | Check | Clause | Status | What closes it |
| --- | --- | --- | --- | --- |
| 16 | T-ROUTE-16 | The exact IDs are saved in configuration and evidence | partly_met | Tracked M7 deployment configuration that sets both IDs; needs NEW-G to leave M1; the NIM ID waits for D2 |
| 33 | T-SEC-13 | A non-granted device or port is refused | partly_met | Request from the production node (M7) or from a second owner device; needs NEW-G to leave M1 |
| 34 | T-DEP-16 | Spike node keeps 1 machine name across 3 restarts | partly_met | Production node at M7; needs NEW-G to leave M1 |
| 35 | T-DEP-16 | Spike node keeps the agent tag across 3 restarts | not_run | Production node at M7; needs NEW-G to leave M1 |
| 36 | T-DEP-16 | 0 stale duplicate nodes | partly_met | Production node at M7; needs NEW-G to leave M1 |
| 58 | T-DEP-02 | 3 consecutive restarts keep the same machine name | partly_met | Production-node rerun at M7 (ADR 0028), or NEW-G accepting the reduced-scope summary |
| 59 | T-DEP-02 | tailscaled stays running with the recorded flag set (no --http-proxy-listen) | partly_met | Observe the process on the M7 node, or NEW-G |

### M1 / none_needed (2): accepted ordering deviation (ADR 0032)

| # | Check | Clause | Status | What closes it |
| --- | --- | --- | --- | --- |
| 69 | T-SKILL-03 | Round-trip evidence dated before M3 skill work starts | missed | Nothing; accepted ordering deviation (ADR 0032), cannot be repaired |
| 86 | M1 acceptance sentence 1 | 1d. ... before any evidence is collected | missed | Nothing; accepted ordering deviation (ADR 0032), cannot be repaired |

## M2

Listed rows: 27. Met: 8. Remaining: 19.

### M2 / owner_decision (1): owner decision still needed

| # | Check | Clause | Status | What closes it |
| --- | --- | --- | --- | --- |
| 109 | T-ROUTE-09 | A failed local call marks local down at once (was met; changed by PR 51) | partly_met | NEW-K. ADR 0034 settles the three D10 choices; the T-ROUTE-09 exception of ADR 0031 section 2 is not among them, and the T-ROUTE-09 row is not amended (AMD) |

### M2 / agent_work_adr0034 (13): decided by ADR 0034, agent work owed

| # | Check | Clause | Status | What closes it |
| --- | --- | --- | --- | --- |
| 92 | T-ROUTE-01 | A prompt above the local prompt budget goes to cloud with long_context | partly_met | ADR 0034 items D3 option B and D4 option B: rule, tests, a README case, the T-ROUTE-06 and T-DOC-05 mapping |
| 94 | T-ROUTE-02 | Every user turn emits exactly 1 route_result | missed | ADR 0034 item D1 option A: one turn-final route_result with a flush line; code and tests for tool loops, disconnects, failovers and abandoned turns |
| 95 | T-ROUTE-02 | Log record count equals handled turn count in a 50-turn run | partly_met | ADR 0034 item D1 option A: one turn-final route_result with a flush line; code and tests for tool loops, disconnects, failovers and abandoned turns |
| 98 | T-ROUTE-06 | Local up: the cloud upstream receives the private text 0 times | partly_met | ADR 0034 item D3 option B: the named cloud case for a private turn above the local working window, with its test and README case |
| 100 | T-ROUTE-06 | Private text reaches the cloud only in the README cases, each asserted by name; 0 undocumented cases | partly_met | ADR 0034 item D3 option B: the named cloud case for a private turn above the local working window, with its test and README case |
| 102 | T-ROUTE-07 | Inputs injected, including both cloud models failing | partly_met | ADR 0034 item D2 option A: after the NIM spike (allowed 2026-11-13T09:45:03Z), code and fakes for every T-ROUTE-07 input, README text |
| 103 | T-ROUTE-07 | 404 is treated as model unavailable and the second cloud model answers | missed | ADR 0034 item D2 option A: after the NIM spike (allowed 2026-11-13T09:45:03Z), code and fakes for every T-ROUTE-07 input, README text |
| 104 | T-ROUTE-07 | When everything fails the reply is a clear assistant message | partly_met | ADR 0034 item D2 option A: after the NIM spike (allowed 2026-11-13T09:45:03Z), code and fakes for every T-ROUTE-07 input, README text |
| 105 | T-ROUTE-07 | The proxy process stays up in 100% of cases | partly_met | ADR 0034 item D2 option A: after the NIM spike (allowed 2026-11-13T09:45:03Z), code and fakes for every T-ROUTE-07 input, README text |
| 106 | T-ROUTE-07 | Every failure produces a model_call line with succeeded false | partly_met | ADR 0034 item D2 option A: after the NIM spike (allowed 2026-11-13T09:45:03Z), code and fakes for every T-ROUTE-07 input, README text |
| 107 | T-ROUTE-07 | Authentication failure degrades with fallback | partly_met | ADR 0034 item D2 option A: after the NIM spike (allowed 2026-11-13T09:45:03Z), code and fakes for every T-ROUTE-07 input, README text |
| 112 | T-ROUTE-10 | Auxiliary calls never block when local is down, and return within 10 s | missed | ADR 0034 item D5 option D: 9 s limit for helper calls below 2000 estimated prompt tokens, tests with slow fakes, and the T-ROUTE-10 row edit (not yet made, AMD) |
| 115 | T-ROUTE-11 | Local requests set a long keep-alive | missed | ADR 0034 item D6: first the loopback test whether Ollama honours a keep-alive request field; then code and a unit test (option C) or the row edit and tracked setup instructions (option B). The restart check needs the owner at the laptop |

### M2 / judging_record_adr0034 (1): decided and amended, judging record owed

| # | Check | Clause | Status | What closes it |
| --- | --- | --- | --- | --- |
| 117 | T-REL-07 | Router total deadline per call chain at most 100 s (offline) | partly_met | ADR 0034 item D10 deadline scope A: the T-REL-07 row edit ('until the reply starts') is committed at fa12d36. Owed: one stored record that judges the offline clause against the amended wording; the failover-time setting (choice 3 option B) is separate agent work |

### M2 / agent_work_now (1): agent work, no owner input

| # | Check | Clause | Status | What closes it |
| --- | --- | --- | --- | --- |
| 111 | T-ROUTE-10 | Auxiliary compression calls log auxiliary_task with local up and down | partly_met | No owner input needed: add 2 offline test cases (captured compression request shape, local up and local down) to tests/router and run the suite |

### M2 / M7_or_later (2): needs the M7 stack or an ADR that moves the clause

| # | Check | Clause | Status | What closes it |
| --- | --- | --- | --- | --- |
| 96 | T-ROUTE-05 | Replay the web UI's whole-history payloads in the scripted video order | partly_met | Capture 1 real web UI request once the web UI exists (M7) and compare it with the fakes; needs NEW-G to leave M2 |
| 113 | T-ROUTE-11 | The Ollama client uses socks5h://127.0.0.1:1055 explicitly | partly_met | Tracked M7 deployment configuration that sets the SOCKS value; needs NEW-G to leave M2 |

### M2 / ledger_step (1): ledger step

| # | Check | Clause | Status | What closes it |
| --- | --- | --- | --- | --- |
| 118 | M2-LEDGER-PRECONDITION | M2 depends_on M1; the workflow refuses 'complete' while a prerequisite is not complete | not_run | workflow.py milestone step for M2 after M1 is complete and the M2 rows close |

## M3

Listed rows: 13. Met: 0. Remaining: 13.

### M3 / owner_decision (4): owner decision still needed

| # | Check | Clause | Status | What closes it |
| --- | --- | --- | --- | --- |
| 127 | T-INT-04 | Exactly 1 public repository exists for the skill and it holds only the skill | partly_met | NEW-H |
| 128 | T-INT-04 | 0 collaborators who are students | partly_met | NEW-H: the owner confirms that the collaborator clause covers the coursework repository and the skill repository only (1 collaborator each, the owner), and states whether any of the 4 write collaborators of the unrelated public repository matters |
| 129 | M3 acceptance sentence 2 | Skill published to a public repository used as a Hermes skill tap, before the code freeze | partly_met | NEW-D |
| 130 | M3 acceptance sentence 3 | Fresh-install transcript at the published commit through the tap, never a direct SKILL.md URL | partly_met | NEW-D; the agent must also sanitize and store the new transcript |

### M3 / owner_action (2): owner action at the laptop or a console

| # | Check | Clause | Status | What closes it |
| --- | --- | --- | --- | --- |
| 120 | T-SKILL-04 | 0 code copied without attribution | partly_met | Owner makes the originality statement (exact sentence in REV owner_statement_needed); the agent records it as a prompt record plus event |
| 121 | T-SKILL-04 | Owner confirms originality | not_run | Owner states originality in the conversation (sentence proposed in REV); the agent records it |

### M3 / owner_permission (2): owner permission for a download or a read

| # | Check | Clause | Status | What closes it |
| --- | --- | --- | --- | --- |
| 125 | T-ADV-03 | Run in a clean container with an empty home | partly_met | Owner allows starting the Docker daemon and downloading a Linux Python 3.14 base image (and the Hermes clone inside it); the agent then runs it. Alternative: NEW-A or the M7 image build |
| 126 | T-ADV-03 | Transcript starts with the Hermes version line | partly_met | Owner allows starting the Docker daemon and downloading a Linux Python 3.14 base image (and the Hermes clone inside it); the agent then runs it. Alternative: NEW-A or the M7 image build. The agent must also sanitize and store the new transcript |

### M3 / needs_google_token (1): Google test token on the laptop

| # | Check | Clause | Status | What closes it |
| --- | --- | --- | --- | --- |
| 123 | T-SEC-18 | 1 draft created through the tool and still unsent after 10 minutes | owner_reported_only | Test-account token and permission to create 1 draft through the email draft tool and read the mailbox after 10 minutes. Owner permission for this kind of call with the test-account token is recorded (2026-11-13T09:45:03Z: a scope check, one calendar call, one mail list call, one draft, a check that it is unsent). How the tool gets the token without an agent opening the token file was not checked. |

### M3 / ledger_step (1): ledger step

| # | Check | Clause | Status | What closes it |
| --- | --- | --- | --- | --- |
| 131 | M3-LEDGER-PRECONDITION | M3 depends_on M1; the workflow refuses 'complete' while a prerequisite is not complete | not_run | workflow.py milestone step for M3 after M1 is complete and the M3 rows close |

### M3 / moved_by_adr0034 (3): moved out of this milestone by ADR 0034 item D9 (not passed, no longer blocking)

| # | Check | Clause | Status | What closes it |
| --- | --- | --- | --- | --- |
| 119 | T-SKILL-04 | Used by at least 1 proactive feature or grader task | not_run | Owed at M6 (TEST_PLAN.md T-SKILL-04 at fa12d36); no longer an M3 clause; not passed |
| 122 | T-SEC-18 | 0 auto-reply send paths enabled (static check of the Hermes email channel) | not_run | Owed at M7 (TEST_PLAN.md T-SEC-18 at fa12d36); no longer an M3 clause; not passed |
| 124 | T-SEC-18 | The only send path is the gated tool | partly_met | Owed at M4 (TEST_PLAN.md T-SEC-18 at fa12d36); no longer an M3 clause; not passed |

## Limits

- Read-only pass over stored files, judged against commit fa12d36. No test, live check, network call, Hermes run or Ollama call was made; auth.json, .env and token files were not opened.
- The clause split is inherited from the previous list; it was not re-split after the ADR 0034 row edits. Three moved clauses (rows 119, 122, 124) are kept as rows with closer moved_by_adr0034 so that the row count stays 132.
- ADR 0034 decided all 14 items of ADR 0033 as a group. NEW-A to NEW-L are labels for owner questions that no ADR 0033 item covers; they are not ADRs.
- Rows with closer judging_record_adr0034 (9 rows) are not marked met here: the amended wording is a disclosed re-reading, the judging record does not exist, and AMD says no check was run or passed by the amendment work.
- 6 rows the first pass marked met were lowered to partly_met (17, 18, 22, 24, 27, 128). 5 rows it newly marked met are kept with a scope limit (13, 14, 44, 46, 47).
- Met rows carried over from the previous list were checked by text search of the named evidence file and, for the M2 rows, by the presence of the named test; the test suite was not run and no raw file was recomputed.
- The live record of 2026-11-13 ran the router on system Python 3.13.7, outside the project's requires-python range, and nothing in it was measured under recording conditions. Its raw files are in session scratch only.
- The router fix of 2026-11-13 (FIX) has an offline test and no live rerun.
- Whether the Telegram values, the NVIDIA key and the Google token are on the laptop was not checked; this pass may not open the environment or token files.
- Each row has one primary closer; a second one, where needed, is named in closer_detail or gap.
- The M4 and M5 branches were not read. Row 41 (T-SEC-19, 5 s) waits for the M4 gate.
- No milestone can be marked complete from this list.
