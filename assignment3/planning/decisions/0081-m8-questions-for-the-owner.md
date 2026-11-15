# ADR 0081: M8 Questions for the Owner

- Captured at (UTC): 2026-11-15T07:46:26Z
- Status: proposed; open. Every recommendation below is an agent proposal.
  Nothing here is decided, and logging a proposal grants no permission to act.
- Relevant milestone: M8 (some items reach M9 and M10).
- Source: the M8 preparation instruction
  (`planning/prompts/2026-11-15T073615Z-owner-asks-for-m8-preparation-in-parallel-with-m7.md`);
  the M8 owner gates in `planning/MILESTONES.md`; ADR 0035 (the clauses carried
  to "before the M8 evidence run"); ADRs 0018, 0027, 0054, 0061 and 0062;
  `planning/TEST_PLAN.md` Sections 9 and 12 to 16. The M7 design (ADR 0070) is
  not merged and was not read; the interfaces used here are the ones the
  coordinating session relayed.
- Decision ID: D81.

## Context

M8 runs every acceptance check on the deployed build and ends with the code
freeze. The owner asked for one batch of questions. These are the questions
that only the owner can settle. The agent keeps working on the offline
preparation without waiting for the answers. Each item states the grading
risk, the technical risk and the recommendation; items are ordered by how
early the answer is needed.

## Questions (each recommendation is a proposal)

### Q1. M8 go-ahead and cost

The live M8 run calls: `gcloud beta run instances describe`, `stop` and
`start` on `csci599-a3` (about 50 restarts across the drills with the full
F11 scope of Q8; see Q16);
Cloud Logging and Cloud Monitoring reads; Secret Manager version disable,
enable and add, and one IAM binding removal and re-add (Q8); chat turns
through the public URL (cloud model through the instance's ChatGPT sign-in,
the NIM fallback, Tavily search, the Google APIs of the test account);
Telegram deliveries. It creates no new resource. The instance is billed while
it runs whatever M8 does (M7's cost report has the daily figure); M8 adds log
volume and model calls under the existing sign-ins and free tiers. The NIM and
Tavily limits are not recorded anywhere, so their margin is unknown. The
budget used so far cannot be read from this session. Removal: nothing new to
remove; every drill restores its secret version or binding in the same work
unit.

- Grading risk: without the go-ahead no M8 exit check can pass.
- Technical risk: a failed restore of a destructive drill leaves a feature
  broken right before the window (each drill has a restore and a check).
- Recommendation: give the M8 go-ahead now, effective when M7 reports its
  deployed checks finished, for the list above, with the destructive drills
  as in Q8. The agent repeats the cost report with M7's figures before the
  first live call.

### Q2. Schedule and the grace day

Serial estimate of the live M8 run, on one instance, after M7: about 15 to
17 hours including the 6-hour preliminary soak, before any fix (gate items
about 1 h; grader tasks in both laptop states about 3 h; restart drills about
1.5 h; the 44 fault drills about 4 h, F11 alone about 2 h; held-out runs about
2 h; video rehearsals about 1.5 h; soak 6 h). The window may start only after
the soak passes, and must be 48 h; export, the report, the video and the ZIP
follow. The working due time is 2026-11-18T07:59Z with one grace day
(2026-11-19T07:59Z).

- Grading risk: no full 48-hour window loses the Memory criterion's run;
  cutting M8 checks to save time is excluded by ADR 0015; a submission after
  the grace day is late.
- Technical risk: compressing the drills raises the chance that a destructive
  step overlaps another check.
- Recommendation: plan on the grace day now, with a window start no later
  than about 2026-11-16T20:00Z; cut no check; the agent reports progress
  against this plan after each phase. Accept the soak overlap of Q16.

### Q3. Owner decisions that ADR 0035 requires before the M8 evidence run

ADR 0035 lets the evidence run start only when every clause carried to
"before the M8 evidence run" passed or was re-decided. The questions below
come from the open list of 2026-11-13 (labels NEW-A to NEW-L of
`planning/evidence/m1-m3-remaining-by-owner-input-20261113.md`). The judging
record of this milestone states which of them later records already settled;
an item settled there needs no answer.

- NEW-A (rows 22, 24, 27, 63, 75): close these M1 spike-stack clauses with the
  deployed run of the same clause in M8 (T-ROUTE-20 after a deployed tool turn
  and a reboot; the deployed `auxiliary_task` line of T-ROUTE-17; the
  fresh-install run in the clean image; the no-change polls of T-PRO-06 on
  the instance), recorded in one ADR. The deleted spike stack is not rebuilt.
  Grading risk: low; the deployed evidence is the stronger evidence.
  Recommendation: accept.
- NEW-B (row 11): reword the T-ROUTE-15 method "thinking disabled for short
  local tasks" to the built behaviour "reasoning effort low" (ADR 0021
  item 3), and state that value as the README thinking setting (T-DOC-01).
  Alternative: prove thinking is off in the deployed run. Grading risk: the
  README thinking statement must equal the running setting. Recommendation:
  reword.
- NEW-C (rows 40, 42, 43): judge the T-SEC-19 spike rows on the M4 gate
  results. Recommendation: accept, unless the M4 records already did.
- NEW-D (rows 62, 129, 130): read "install from the tap" as the full
  repository path that installs on the pinned Hermes (the short name exits 1
  with or without the tap); the README gives the exact working command.
  Grading risk: a grader who tries the short name fails; the README command
  is the mitigation. Recommendation: accept.
- NEW-E (rows 37, 39): the laptop interpreter (Python 3.14.7) is the M1
  Python pin; the image value is recorded at M7 (T-DOC-08). Recommendation:
  accept.
- NEW-F (rows 53, 55, 56): read a 2-Step enrolment prompt that can be skipped
  without a code as no challenge, record its type, and accept the relayed
  side-session values for M1; the M10 trial within 24 hours before upload is
  run anyway. Grading risk: a grader who meets a prompt can skip it.
  Recommendation: accept.
- NEW-G: superseded; ADR 0035 already carried those clauses to M7.
  Recommendation: close as superseded.
- NEW-H (rows 127, 128): "exactly 1 public repository exists for the skill"
  means exactly one public repository holds the skill and only the skill (the
  owner's 8 unrelated public repositories hold no part of it); "0
  collaborators who are students" covers the coursework and skill
  repositories. Alternative: make the unrelated repositories private.
  Recommendation: accept the reading.
- NEW-I (rows 17, 18, 19): allow the agent to quit and start the Ollama app
  on the laptop 10 times in the deployed T-ROUTE-19 run (`osascript -e 'quit
  app "Ollama"'`, `open -a Ollama`), and count that run for the carried M1
  probe clauses. Technical risk: none beyond 10 model reloads.
  Recommendation: allow.
- NEW-J (rows 8, 91): see Q4.
- NEW-K (row 109): accept the ADR 0031 exception (a failover attempt cut by
  the deadline leaves local availability unchanged) and amend the T-ROUTE-09
  wording after M7 merges. Recommendation: accept.
- NEW-L (rows 26, 30): the "Platform:" line is only a backup of source option
  S1; S1 stands. Recommendation: accept.

### Q4. Gemma latency rerun under recording conditions (T-ROUTE-15)

Owner action, about 30 minutes at the laptop, ideally right after a reboot:
Zoom ready to record, Chrome and Telegram desktop open, nothing else heavy.
The agent then runs 1 cold and 10 consecutive warm full agent turns with
tools through the deployed web UI, with `ollama ps`, swap readings and the
keep-alive check. Questions: (a) when; (b) count this deployed run for the
carried M1 rows 5 to 10 and 91 (the M1 spike stack is deleted; the M8
criterion uses the same thresholds); (c) NEW-J: read "no swap growth" as no
growth during the 10 warm runs after the model is loaded (the first load
alone added 3760.69 MB on 2026-11-13), or keep it literal.

- Grading risk: a slow local turn endangers the 720 s video cap and the 120 s
  web UI limit, and local Gemma must visibly answer video steps 4 and 9.
- Technical risk: the warm 15 s threshold was missed on e2b before; a new miss
  triggers the ADR 0020 mitigations (keep the model loaded, trim the tool list
  on local turns) and then a new ADR.
- Recommendation: run it as the first live M8 item after M7, in the same
  laptop session as Q5; accept (b); accept the reading (c) with every swap
  number disclosed.

### Q5. Tailscale exposure check (T-SEC-13)

Owner action, about 10 minutes, outputs given to the agent for a sanitized
record: `sudo lsof -nP -iTCP:11434 -sTCP:LISTEN`; `tailscale serve status`;
`tailscale funnel status`; `curl --noproxy '*' -m 5` to the laptop's LAN
address on port 11434 (must fail) and to 127.0.0.1 (must succeed); an export
of the tailnet policy file saved outside the repository for the agent to
review. The probe of a non-granted port from the instance node is part of
the M8 run.

- Grading risk: an Ollama reachable beyond the agent tag is a Security finding
  a grader can test.
- Technical risk: a default "allow all" policy left in place exposes every
  laptop port to the instance node.
- Recommendation: do it in the Q4 laptop session.

### Q6. Other owner actions carried to before the M8 evidence run

- Row 52: a sanitized capture of the consent-screen page showing "In
  production" (see Q10 for why it matters through regrades).
- Row 54: a sanitized capture of the test account's security page showing no
  recovery phone.
- Rows 120 and 121: the originality statement for the published skill, in the
  owner's words, which the agent records as a prompt record.
- Grading risk: these rows block the evidence run until done.
- Technical risk: none.
- Recommendation: do all three in one sitting; no value goes into the
  repository.

### Q7. What "laptop off" means for the M8 runs

It applies to the grader tasks, T-DEP-10, T-REL-10 and the held-out run.

- Proposal: laptop off = Ollama quit and `tailscale down` on the laptop, so the
  instance sees the peer offline exactly as with the lid closed; the runner
  calls the public URL from the laptop over the internet. In addition, GT-15
  and GT-16 run once with the lid really closed, sent by the owner from a
  phone browser.
- Grading risk: graders most likely test with the laptop really off. Quitting
  Ollama alone keeps the tailnet path up and fails fast (connection refused),
  which hides the slower peer-offline case that the under-60 s clauses must
  survive.
- Technical risk: `tailscale up` must be run again before any local turn.
- Recommendation: accept the proposal.

### Q8. The destructive fault drills (T-REL-01)

These change a secret version, an IAM binding, the sign-in state or an
account: F02 (an invalid Tailscale auth-key version), F03 (an invalid test
copy of the ChatGPT sign-in state), F06 (the NIM key version disabled), F07
(the Google token revoked in the test account), F08 (a second Telegram
long-poll consumer with the production token for 2 minutes), F09 (the runtime
identity's bucket role removed), F11 (one secret version disabled at a time).

- Proposal: approve the set as one block, with these rules. The agent runs
  the gcloud steps that disable or enable a version, remove or re-add the
  binding and upload or delete the crafted snapshot objects, each printed in
  `DRY_RUN` first. The owner performs every step that enters a secret value,
  F07 (revoke, then consent again) and F08 (the consumer script reads the
  token from the owner's shell and never prints it). A version holding a
  synthetic invalid value (F02, F03) is restored by the owner adding the good
  value again as a newer version, because Secret Manager's `latest` alias does
  not fall back to an older version. Every drill restores in the same work
  unit and checks `/health` within 120 s; none overlaps another session's
  live check (a lock note in the shared notes folder); all finish before the
  freeze; F03 runs only after a good copy of the sign-in state is confirmed
  in the bucket, with the owner ready to sign in again.
- F11 scope: every one of the 9 runtime secrets, one at a time, in each of the
  4 phases (about 2 hours). Alternative: the API server key plus one secret
  per dependency class (about 40 minutes).
- Grading risk: any skipped cell leaves T-REL-01 below 44 of 44, the exact
  failure that cost Assignment 1 points; the reduced F11 scope may be read as
  a partial drill.
- Technical risk: F03 can cost a new ChatGPT sign-in on the instance (the
  refresh token is single-use); F09's restore waits on IAM propagation, which
  can exceed the 120 s restore criterion; F11 on the API server key makes
  chat unavailable for the drill (the page must say so).
- Recommendation: approve the block with the full F11 scope.

### Q9. The kill drill on Cloud Run (T-MEM-13 part b; M5 row 13)

Cloud Run instances offer no shell, so a `kill -9` of the gateway right after
a briefing delivery and before the next snapshot needs a mechanism, unless
ADR 0070 already provides one.

- Option (a): a one-shot control object in the state bucket, beside the
  restart switch, that makes the supervisor send SIGKILL to the gateway once.
  No new HTTP surface; only the runtime identity and the owner can write the
  bucket.
- Option (b): an operator-endpoint action behind the operator key: a new HTTP
  surface, and a leaked key could kill the gateway repeatedly.
- Option (c): accept `gcloud beta run instances stop` as a disclosed
  substitute: it tests a graceful stop, not an unclean death.
- Grading risk: with (c) the duplicate-briefing claim (MEM-33, REL-16) rests
  on the offline tests for an unclean death.
- Technical risk: (a) is supervisor code (M7's files), built by M7 or in M8
  before the freeze with a redeploy; (b) widens the attack surface.
- Recommendation: (a).

### Q10. Google authorization renewal and the consent screen

- Proposal: renew once, as the restore step of fault drill F07: revoke the
  token in the test account, observe, consent again, enter the new refresh
  token as a new Secret Manager version, and time the broker's pickup (the
  M8 clause of T-REL-08: within 60 s and 0 restarts). Run it as the last
  destructive drill, within about 24 hours before the window; the video falls
  within 7 days of it. The row 52 capture (Q6) shows that the 7-day expiry of
  a Testing-mode token does not apply through regrades.
- Grading risk: with the consent screen in Testing the refresh token stops 7
  days after issue, during grading, and email and calendar fail with
  `invalid_grant` (Skills and Proactive points).
- Technical risk: entering the token is an owner-only step; if the broker did
  not read the token at call time, a restart would be needed, which is a
  production change inside the window; this run proves it before the window.
- Recommendation: accept the proposal.

### Q11. Seed schedule and the second test sender (T-PRO-13; ADR 0061 point 9)

The seeds in `deploy/seeds/` (5 events, 5 messages) are written, not
planted. The schedule must keep, every day from the soak through the regrade
close date, at least 3 events with 1 gap plus 1 early event the next day, and
at least 3 unread synthetic emails with 1 urgent at briefing time.

- Proposal: (a) the owner creates a second dedicated test mail account as the
  sender, recorded by role in the account inventory, which is also the
  allowlisted recipient for GT-04, GT-05 and the T-SEC-05 positive control;
  (b) the agent plants the day-0 calendar seeds once through the broker's
  event insert (a live step approved at the time), and the owner creates 3
  recurring daily synthetic events (one early) once in the calendar web UI;
  (c) a short Google Apps Script in the second account, with a daily
  time-driven trigger, sends 3 synthetic emails (1 urgent) from the dated
  list before briefing time; it runs on Google's servers, needs no laptop and
  no agent ever handles a credential; the owner pastes and authorizes it once.
- Alternatives: the owner sends the emails by hand every day through
  regrades; `messages.insert` from the agent (an extra scope that breaks the
  T-SEC-12 "0 extra scopes" clause); a cron job on the instance (a production
  feature that plants into the account it reads).
- Grading risk: an empty inbox or calendar during grading gives thin
  briefings (PRO-05 partial credit) and fails T-PRO-08 and T-PRO-13; mail
  sent by the test account itself would not be from an outside sender
  (GT-03).
- Technical risk: the script is a new component in a test account; its daily
  mail quota (about 100 recipients for a consumer account, to confirm) is far
  above 3 messages.
- Recommendation: approve (a), (b) and (c); the agent first writes the dated
  schedule and the script text (synthetic data only) for review.

### Q12. Regrade close date and the credential dates (T-SEC-21)

The handout says the regrade window closes 2 days after the regrade form is
posted; the posting date is unknown.

- Proposal: the owner gives the date if known; otherwise a working date of
  2027-01-15 is recorded in an ADR and revised when the form is posted; the
  owner may stop the instance after the real close.
- The ledger also needs, by name and date only: Tailscale auth key created
  and expiry (at most 90 days, reusable, tagged, non-ephemeral); NVIDIA key
  and Tavily key created and expiry (or none); Google authorization date
  (after Q10); ChatGPT cloud sign-in date (M7); API server key created; and
  which Telegram bot is production (account inventory item 2).
- Grading risk: a credential that expires before regrades close stops a
  feature during a regrade (REL-23).
- Technical risk: the Tailscale key is used at every boot; an expired key
  ends local inference at the next restart. A later date means more billed
  days.
- Recommendation: accept the proposal.

### Q13. Conflict C8: where the video goes (ADR 0027)

- Proposal: ask the instructor now: "For Assignment 3, should the demo video
  be uploaded only as the separate MP4 named Assignment3-CSCI599-<login>.mp4,
  or should a copy also be inside the ZIP?" Without an answer before the ZIP
  is built, record the absence and follow ADR 0027 (separate upload; the
  README says where the video is).
- Grading risk: a grader following the description looks in the ZIP; the
  README statement mitigates; both copies double the upload size, whose
  course-site limit is unknown.
- Technical risk: none.
- Recommendation: send the question today.

### Q14. Who runs the held-out suite (T-SUB-09)

Another session writes and seals the suite outside the repository.

- Proposal: (a) a fresh agent session that has not read the source, the
  plan or the grader tasks runs each task exactly as written through the
  public URL, with the owner doing the Telegram, calendar and mailbox steps;
  the implementing sessions see only the result; (b) the sealing session
  hands over the SHA-256 and the location; this branch records them in an
  evidence file and a ledger event before the first run, without opening the
  suite.
- Grading risk: an implementing agent as runner weakens the independence of
  Section 14 point 3.
- Technical risk: a failure needs a fix, a new freeze and a fresh suite from
  a fresh author.
- Recommendation: approve (a) and (b).

### Q15. Owner presence for the attended steps

- Three timed video rehearsals (T-VID-01) with the real setup: USC Zoom
  sharing the full Desktop 1, Telegram desktop, the System Report window and
  the gcloud terminal; about 15 minutes each plus setup; the owner performs
  the on-screen steps and the agent times and checks them; the step budgets
  (645 s planned, 720 s cap) are confirmed after the first rehearsal.
- The Telegram turns of the grader tasks and T-MEM-07: the owner's personal
  Telegram account is used (ADR 0055), so the agent never drives it.
- The calendar steps of GT-01, GT-02, GT-06 and GT-12, "from another browser
  session signed in to the test account": the owner signs in once in the
  app's built-in browser pane, or performs those steps by hand.
- Grading risk: the rehearsals are the only check of the 720 s cap and of the
  alert timing (3 of 3); the video is a graded deliverable.
- Technical risk: none.
- Recommendation: book about 45 minutes for Q4 and Q5, about 2 hours of
  availability for the Telegram and calendar steps in both laptop states,
  and about 75 minutes for the rehearsals before the freeze.

### Q16. Two scheduling proposals (veto only)

- One restart may serve several checks when each check's own criterion is
  measured on it, for example the restart of a boot drill also counts toward
  the 3 restarts of T-DEP-06 and T-DEP-16. A restart made while a dependency
  is broken never counts for a check that needs it healthy.
- The 6-hour preliminary soak (T-MEM-15) runs with the laptop off and is also
  the laptop-off soak (T-REL-10); both criteria are measured over the same
  hours.
- Grading risk: a reader may count fewer restarts than the sum of the rows;
  each check's evidence names its restarts.
- Technical risk: none.
- Recommendation: accept both.

Not a question now: the ADR 0018 confirmation that the README states the
restart cadence comes when the README text exists, after the M7 merge.

### Addendum (clock reading 2026-11-15T08:12:49Z when written; from the judging record)

The judging record of the carried clauses
(`planning/evidence/m8-carried-clauses-judging-20261115.json`) found three
more points that only the owner can settle. They complete the batch above.

### Q17. The second cloud model is not built (ADR 0035 rows 15, 102 to 107)

ADR 0034 item D2 (option A, accepted on 2026-11-13) orders a bounded NVIDIA NIM
spike and then the fallback code; ROUTE-54 (a must, from the owner's decision
in ADR 0003) says NIM answers when the primary cloud model returns 404, 429 or
an authentication failure. `src/a3_router` on main 550e949 has no second cloud
model, and the account inventory has no record that an NVIDIA key exists.
Without it, T-ROUTE-07 (404 and both-cloud-models cases), row 15 of T-ROUTE-16
and the fault drills F03, F04 and F06 cannot pass.

- Proposal: (a) the owner confirms that an NVIDIA key exists, or creates one,
  and allows the bounded spike of ADR 0034 item D2 (model list, 3 of 3 calls,
  one tool round trip, with the key read from the owner's environment), then
  names the model ID; (b) a separate session builds the fallback in
  `src/a3_router` with its fakes, tests and README text on its own branch, so
  that it is merged and deployed before the M8 evidence run and before the
  freeze; (c) the owner enters the key in Secret Manager.
- Alternative: re-decide ROUTE-54 in an ADR (fallback to local only, and a
  clear message when the laptop is off); the F04 and F06 cells and the
  T-ROUTE-07 clauses are then amended, not passed.
- Grading risk: graders most likely test with the laptop off; without a second
  cloud model a failure of the ChatGPT sign-in or a 404 leaves the agent unable
  to answer at all, and REL-01 reads "consider configuring a second cloud
  model". The alternative also removes a must row decided by the owner.
- Technical risk: new router code close to the freeze; the spike is a bounded
  call on a free tier whose limits are not recorded.
- Recommendation: (a), (b) and (c), started now in parallel with M7.

### Q18. Live clauses that the deployed instance can show first (rows 26, 30, 42)

Row 26 (the proxy labels 9 of 9 turns with the correct source: 3 API server, 3
Telegram, 3 cron), row 30 (the plugin supplies the source; `sourceBy` plugin
on Telegram and cron turns) and row 42 (after 1 approved send the next send is
blocked) need a live run with Telegram, which only the deployed instance has.

- Proposal: run these three as a short check on the deployed instance right
  after M7 and before the M8 evidence run (the owner sends 3 Telegram messages
  and approves one send with `/approve_send` to an allowlisted address; the
  agent sends 3 API turns and runs the briefing, recap and watcher once), and
  count it for the carried rows. The one approved send is the positive control
  of T-SEC-05 as well.
- Grading risk: low; the deployed run is the stronger evidence.
- Technical risk: one real email is sent to an allowlisted test address.
- Recommendation: accept.

### Q19. Readings of four rows and one tracking gap (rows 92, 94; Section 12; GT-15, GT-16; M5 row 125)

- Row 92 (T-ROUTE-01, a prompt above the local budget goes to the cloud with
  `long_context`): accept that ADR 0034 items D3 and D4 and the README cases
  define the exceptions for marked private prompts and for the cloud cooldown,
  and amend the T-ROUTE-01 wording after the M7 merge. Recommendation: accept.
- Row 94 (T-ROUTE-02, every user turn emits exactly 1 `route_result`): accept
  the two documented double-result cases as written in the router records, or
  order a merge rule (new router code). Recommendation: accept the documented
  cases and disclose them in the README.
- "No effect" cells of the fault matrix (TEST_PLAN Section 12): the common
  criterion asks that every cell shows the failure in `/health` and in one log
  line, while a "No effect" cell must only complete normally with the failure
  present. In F10 R, C and S the crafted snapshot matters only at a boot, so
  nothing can detect it. Reading: criterion 3 applies where the phase can
  detect the failure; such a cell passes on the other criteria. The drill tool
  marks it "needs_review" until the owner accepts the reading. Recommendation:
  accept.
- GT-15 and GT-16 are written for the laptop off, while Section 16 says every
  task runs in both laptop states. Reading: their pass is judged on the
  laptop-off run, as their method says; the laptop-on run sends the same
  prompts and records the route (local) as information. Recommendation:
  accept.
- M5 row 125 (T-MEM-07): the M7 exit list does not name T-MEM-07 although ADR
  0053 and MILESTONES.md place its startup-log part at M7. Recommendation: run
  the whole deployed part of T-MEM-07 in M8 (owner's Telegram turn, web UI
  recall) and record it there; a later record corrects the overstatement in
  `m5-offline-checks-20261113.json` without editing it.
- Grading risk: a literal reader of T-ROUTE-01 or T-ROUTE-02 may count the
  exceptions as misses; the README states them.
- Technical risk: none for the readings; a merge rule for row 94 would be new
  router code.

### Addendum 2 (clock reading 2026-11-15T10:11:16Z when written; the window is running)

The coordinating session relayed at that time that the 48-hour window has run
since 2026-11-15T09:20:57Z (prompt record
`planning/prompts/2026-11-15T101116Z-coordinator-relays-window-start-and-drill-freeze.md`).
Nothing may deploy, update, stop or restart the instance, or change a secret or
an IAM binding, while it runs; a production change voids the window
(`AGENTS.md`, TEST_PLAN Section 13). The window started without the M8
evidence run, the freeze record and the preliminary soak of
`deploy/m8-run-plan.md`.

### Q20. Whether, when and how the fault drills and the restart drill run now

The 44 fault drills (T-REL-01), the 5-cycle restart drill (T-REL-05) and the
restart drills of T-MEM-13 stop or start the instance, disable secret versions
or change an IAM binding, so none of them can run during the window. Evidence
that exists or can exist without them: the offline 44-cell fault matrix with
fakes (T-REL-02, an M7 check), the window's own planned restarts every three
hours (ADR 0018) with their stop, start, restore and first-job lines, and the
laptop offline periods of the window (normal operation, TEST_PLAN Section 13),
which are the F01 failure seen in the request and cron phases.

- (a) Record the drills and the restart drills as not run on the deployed
  instance; the evidence is the offline fault matrix, the planned restarts and
  the laptop offline periods of the window; the README, the security audit and
  the final rubric audit say so plainly.
  - Grading risk: T-REL-01, T-REL-05 and T-MEM-13 stay unpassed, so M8 cannot
    be marked complete with them and the rubric audit carries an exception; a
    grader can test only the laptop-off case, which the window and the grader
    tasks show anyway.
  - Technical risk: none for the window; a degradation defect that only a drill
    would show stays hidden until it happens for real during grading.
- (b) Run the drills after the window ends and before submission, restore every
  step, and leave the instance exactly as frozen for grading. Order: first the
  window evidence export (it must start within 60 minutes after the end), then
  the drills, then the video recording with the restart switch paused.
  - Grading risk: low for the drill evidence; but a drill that finds a defect
    cannot lead to a fix, because a code or image change after the window voids
    the completed window and a new 48 hours do not fit before the due time; such
    failures are disclosed. The second cloud model (Q17) cannot be built, so
    F03, F04 and F06 fail as things stand and are disclosed.
  - Technical risk: the window ends 2026-11-17T09:20:57Z; the drills take about
    5 hours, then the video and the ZIP follow before 2026-11-18T07:59Z (or the
    grace day); a failed restore (F03 sign-in, F07 token) needs the owner at
    once, and a broken agent at upload time is the worst case.
- (c) Void the window and start a new one after M8 as planned: the second cloud
  model (Q17) and any fix built and deployed, the 44 drills and restart drills
  run, the freeze recorded, the preliminary soak passed.
  - Grading risk: the strongest drill and freeze evidence and room for fixes;
    but the first hour of the window is lost, and a new window that starts
    after about 12 more hours of M8 work ends around 2026-11-17T22:00Z, which
    leaves about 10 hours before the due time for the export, the report, the
    video and the ZIP, so the grace day is likely needed; a slip anywhere risks
    a late submission or no complete window.
  - Technical risk: more churn on the instance and new router code under time
    pressure.
- Variant of (a) or (b) during the window, with the owner's consent: F01 in the
  request and cron phases (Ollama quit or the laptop offline, no change to the
  instance) observed as a logged laptop offline period, and GT-08 using the next
  planned restart of the window instead of an operator restart.
- Recommendation: (b), with the variant during the window. It keeps the window,
  which carries the 48-hour run of the Memory criterion, runs every drill
  before submission, narrows no check, and discloses any failure it cannot fix.
  (c) is the choice if the owner ranks drill passes and the second cloud model
  above the deadline risk.

### What the running window changes in the earlier questions

- Q1 (go-ahead and cost) now covers normal use during the window only: the
  chat turns of the grader tasks in both laptop states, the single held-out run,
  the video rehearsals and run-now of the briefing and recap. They call the chat
  API (the cloud model through the instance's ChatGPT sign-in, no per-call
  charge), Tavily search on its free tier (a few dozen searches), the Google
  APIs of the test account (no charge), Telegram (no charge) and Cloud Logging
  reads (inside the free allotment). The instance is billed by the window
  anyway. Expected extra cost: about zero (an estimate, not a measurement). The
  budget used so far cannot be read from this session. Nothing is created, so
  nothing needs removing. Pausing the restart switch before a rehearsal is the
  owner's allowed operation 2, logged with a UTC time.
- Q2 (schedule) is superseded: the window started at 2026-11-15T09:20:57Z.
- Q8 (destructive drills) and Q9 (the kill drill) wait for Q20; the kill
  mechanism of Q9 is a code change, possible only under (c).
- Q10 (Google renewal): under (a) the renewal is allowed operation 1
  (re-authorization without a restart), done before the video and within 7
  days of it; under (b) it can still be the restore step of F07 after the
  window.
- Q16 (soak overlap) is superseded: no preliminary soak ran before the window.
- Q17 (second cloud model): building and deploying it voids the window, so it
  is possible only under (c); under (a) or (b) its absence is disclosed.
- The freeze record (M8): the frozen build is the one deployed at the window
  start; it is recorded from read-only describes (image digest, revision,
  instance description), which is allowed operation 5.

## Alternatives

Each question names its alternatives. Asking the questions one at a time was
not chosen: the owner asked for one batch.

## Consequences

- Grading risk: until Q1, Q3, Q4, Q5 and Q6 are settled the M8 evidence run
  cannot start (ADR 0035 point 1; the M1 latency and exposure gates). Until
  Q11 and Q12 are settled, T-PRO-13 and T-SEC-21 cannot pass.
- Technical risk: none from the record itself. The offline preparation (drill
  procedures, runners, checklists, the judging record) does not depend on the
  answers; the live runs do.
