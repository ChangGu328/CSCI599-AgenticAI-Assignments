# ADR 0061: M6 Readings That Need the Owner

- Captured at (UTC): 2026-11-15T01:10:00Z
- Status: accepted as a whole by the owner in
  [ADR 0062](0062-owner-accepts-adr-0061-and-pre-approves-m6-acceptance.md)
  (each proposal, not its alternative). A moved clause is not a passed clause.
- Revised at (UTC): 2026-11-15T05:14:02Z: points 11 and 12 added and point 4 extended before
  the owner's acceptance.
- Relevant milestone: M6, M8, M10.
- Source: ADR 0060; `planning/TEST_PLAN.md` rows T-PRO-04, T-PRO-06,
  T-PRO-07, T-PRO-10 and T-SKILL-04; `IMPLEMENTATION_PLAN.md` sections 3.3
  and 3.6; the carried M5 rows 15 and 99.
- Decision ID: D61.

## Context

Four M6 rows list the modes "offline, deployed" for M6 and M8 under one
criterion, as three M5 rows did before ADR 0052 and ADR 0053. A few other
clauses need a reading that only the owner can accept. The M5 precedent is
that the owner settles such readings in one batch.

## Decision (proposed, accepted by ADR 0062)

1. Split of the four mixed rows. M6 is judged on the offline part; the
   deployed part stays an exit check of M8, unchanged.

   | Check | Shown in M6 (offline, with fakes or on the pinned Hermes) | Left for M8 (deployed) |
   | --- | --- | --- |
   | T-PRO-04 | Overlap tests for touching, nested and all-day events; the suggested slot lies in a real gap of sufficient length; the meeting context cites at least 1 seeded related email (seed files of ADR 0060 point 10); a 30-minute call and a 2-hour focus block get different slots that follow the profile, each with its reason | 3 of 3 deployed prompts correct; 2 of 2 replies with the reason on the deployed agent |
   | T-PRO-06 | The static scan; scheduler tests with a fixed clock and an explicit time zone; `source: cron` and a `trigger` on every run in the tests and in the real-Hermes check; 0 runs caused by a chat turn; the run-now mark logged with its operator path; polling every 5 minutes; 0 model calls on a poll with no change | The deployed job history |
   | T-PRO-07 | The same function object for both triggers (test); run-now through the operator endpoint on the pinned Hermes, same job and same delivery target | 2 of 2 deployed run-now deliveries in the same Telegram chat in under 120 s |
   | T-PRO-10 | Offline ledger tests: append-only, the five fields, the delivered text, time and trigger for briefings and recaps, activity records with a short label and 0 message text | The web UI answer to "what alerts have you sent today?" |

2. Reading of "0 `sleep`-loop polling constructs in our code" (T-PRO-06). The
   proactive triggers (the three jobs and every proactive module) contain
   none. Waiting loops of the infrastructure (the state sync daemon, the
   router health probe, the restore retry, the marker service accept loop,
   the live-check runners) are not proactive triggers; each is listed in the
   table that `tests/test_no_sleep_polling.py` prints, with its reason and
   exact call count, and a new one fails the test. Alternative: rewrite those
   loops as event waits, a change to M2 and M5 code with its own risk.
3. T-SKILL-04, M6 clause ("used by at least 1 proactive feature or grader
   task", review and owner modes). The deadline-radar skill is used by the
   deadlines section of the briefing, by the recap and by the watcher's
   deadline alerts. The owner is asked to confirm the clause on that basis.
4. Reading of "exactly once" (T-MEM-04 title, REL-16, rows 15 and 99): a
   slot is delivered at most once; a run killed before the hand-off to Hermes
   is delivered again as a logged catch-up; an explicit delivery failure is
   retried at most 3 times; an unknown outcome is not retried. The remaining
   loss window is a crash between the `done` marker and the Hermes delivery.
   A briefing or recap whose run died before the hand-off is caught up by the
   watcher's sweep a few minutes later; Hermes itself never runs that
   occurrence again. Proposal: accept the window after `done` as a limit of
   ADR 0050, so that rows 15 and 99 are judged on the death before the
   hand-off; until then they stay partly open.
5. The plan owes "one live run of 3 consecutive change polls (M6)"
   (section 3.6). Proposal: the run of `scripts/m6_cron_check.py` on the
   pinned Hermes scheduler counts as that run for M6 (real scheduler ticks,
   fake broker, dummy model, every-minute watcher schedule for the run). The
   timing on the deployed stack stays with M8 and T-VID-01.
6. Urgent and unanswered mail. A message that is both urgent and unanswered
   gets one alert, not two, so the owner is not pinged twice for one message.
   A literal reading of T-PRO-03 could expect two.
7. Run-now of a paused job. Hermes `trigger_job` also re-enables a paused job,
   so a run-now through the operator endpoint resumes the briefing or recap
   for good. Proposal: accept, and say so in the README. Alternative: refuse
   run-now for a paused job.
8. The router `trigger` field on `cron` lines (section 3.3, "owed before M6",
   ADR 0023 class C). Proactive runs make no model call and never reach the
   router, so the field could only appear on a fallback run. Proposal: close
   the owed item as not applicable by design; the trigger evidence of every
   proactive run is the plugin's JSON log line and the activity `job_run`
   record, and the operator endpoint writes the run-now mark.
9. Seed planting (M8). The calendar seeds can be planted through the broker's
   existing event insert. The mail seeds need a second test sender, which is
   a new account row in `planning/ACCOUNT_INVENTORY.md`. Both are live steps
   that need the owner's approval at the time.
10. Template risk (PRO-05: "Content is thin or largely template output" earns
    partial credit). ADR 0060 has code compose every delivery from the live
    data: events, computed gaps, conflicts, related mail, people of the
    profile, deadlines and the forecast, so the text changes with the account
    data and T-PRO-02 requires two days to differ in every data-bearing line,
    which is the review hint of PRO-05. The sentence frames are fixed, so a
    grader may still call the form a template. Proposal: keep the
    code-composed text. Alternative: let a model rewrite the computed facts of
    the briefing and the recap into prose, without tools (two model calls a
    day; the watcher stays code only). Its costs: untrusted mail text reaches
    a model, the delivered text is no longer the tested text, a slower and
    less certain run on the local model, and a model call inside the hook,
    which is new code.
11. The fallback when the hook does not run (ADR 0060 point 1). Hermes runs a
    proactive job as an ordinary agent turn; if the plugin hook did not answer
    (it ran past Hermes' 30-second hook limit, or the plugin is not loaded), a
    model answers the job's prompt instead. The jobs are registered with no
    tools, and the prompt asks for one fixed notice: "Morning briefing
    unavailable: the assistant could not prepare it this time. Ask me in chat
    for today's calendar, mail and weather." (the recap has its own notice;
    the watcher's is silent). Proposal: accept. Alternative: keep the tools of
    the `cron` platform and let the model write the briefing or recap itself
    in that case. Grading risk of the proposal: on a day the hook fails, the
    owner and a grader get a notice instead of a briefing (the owner priority
    on capabilities, AGENTS.md, asks that such a trade be raised); the risk is
    small because the hook fails only when its 24-second budget is overrun by
    more than 6 seconds or the plugin is broken, and a broken plugin removes
    the chat tools as well. Grading risk of the alternative: a model-written
    briefing is not in the deliveries ledger (T-PRO-10 would miss it), bypasses
    the markers (a duplicate is possible), and is written by a model that reads
    untrusted mail in an unattended run, the widest injection surface of the
    assistant.
12. Allow-list additions of the send-path scan (ADR 0060 point 15), each with
    its reason and no rule removed. The one that touches the send module:
    the plugin entry may now take `pending_count` from it, a read-only count
    over the broker's existing `send.pending` listing, so that the recap can
    report the send approvals waiting in state (T-PRO-02, "approvals that exist
    in state"). A scan test shows that it reaches no function that names a send
    operation and that `proactive.py` never names the send module. Proposal:
    confirm. Alternative: refuse it; the recap then says the send approvals
    were not read, and that T-PRO-02 clause is not met.

## Alternatives

- Keep the four rows unsplit and leave them open at M6: M6 could then not be
  marked complete before M8, although its offline work is done and recorded.
- Treat each reading as settled by the agent: rejected; the capture rules
  reserve rubric readings to the owner.

## Consequences

- Grading risk: a grader may read T-PRO-06's static clause literally and count
  the infrastructure loops; the README states the reading and points at the
  printed table. Points 1 and 5 move nothing to a pass; they decide what M6
  must show.
- Technical risk: none from the record itself. If the owner rejects point 2,
  the infrastructure loops must be rewritten before M6 is marked; if the owner
  rejects point 6 or 7, the watcher or the run-now path changes, with tests; if
  the owner rejects point 11, the jobs get the `cron` platform tools and the
  fallback prompts ask for the job's content again; if the owner rejects point
  12, the approvals count is removed and the recap names approvals as not read.
