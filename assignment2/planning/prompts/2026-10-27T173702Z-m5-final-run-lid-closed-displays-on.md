# Owner Decisions: Run the Final Live Turns Now, Lid Closed, Display Sleep Blocked

- Captured at (UTC): 2026-10-27T17:37:02.365164+00:00
- Source: project owner, through three structured questions in the coordinating
  Claude Code session at 2026-10-27T17:35:08Z (time as reported by the
  coordinator), relayed to this M5 session. This session did not see the original
  exchange.
- Capture mode: the coordinator's English translations of the questions, the
  selected options, and their option texts; the option not chosen in question 1 is
  listed. The Chinese originals are not copied into the repository. The "effect"
  lines paraphrase the coordinator's relay.
- Relevant milestone: M5. Checks T-UI-02, T-UI-03, T-UI-04, T-UI-07 (live browser
  run, ADR 0035).
- Authority: explicit owner decisions. They replace the lid-open precondition of the
  2026-10-27T16:58Z decision with display and power checks, start the final run
  before the coordinator's review ends, and pre-approve one more identical run.
- Working branch: `a2/m5-sse-frontend`, head `1e604de` when captured.

## Decision 1: keeping the run from being interrupted (coordinator's translation)

Question: the fixes are done at `1e604de`, and the final run did not start because
the lid reads closed. The coordinator checked that the Mac is closed with two Dell
displays connected and on AC power, normally does not sleep from the lid, and that
the 10:51Z sleep was likely the displays going to standby after 10 idle minutes and
disconnecting. How should the run be kept from being interrupted?

Selected option: "Keep the lid closed; prevent display sleep (recommended)".

Option text: "During the run, use caffeinate -dimsu to block display sleep, so the
external displays stay on. Before every turn, check that the displays are online,
and stop if one drops. The run takes about 10-15 minutes; please do not turn off or
unplug the displays during it. Remaining risk: the displays' own power saving, or an
input switch, could still trigger sleep."

Option not chosen: "I will open the lid".

## Decision 2: timing (coordinator's translation)

Question: should the final run wait for the coordinator's independent review of
these fixes (about 60-90 more minutes)?

Selected option: "Run now; review in parallel (recommended)".

Option text: "The live run tests the new code with real models in parallel with the
review, saving about an hour. The risk is that if the review requires production
code changes, another run is needed. About 13 hours remain before tonight's 23:59
PDT deadline, and M6-M10 are not started."

## Decision 3: one more run pre-approved (coordinator's translation)

Question: if the review finds production code must change again, is one more
identical 8-turn run pre-approved, with a USD 0.60 cap? Including run 1's USD 0.17,
M5 live spend is at most about USD 1.37.

Selected option: "Pre-approve (recommended)".

Option text: "Saves a round trip. The rules are unchanged: stop before any turn that
could cross the cap, and stop and report if any criterion fails."

## Effect (paraphrase of the coordinator's relay)

- The lid rule is replaced. Before starting: on AC power; `AppleClamshellCausesSleep`
  is No; at least one external display online (`system_profiler
  SPDisplaysDataType`).
- During the run: `caffeinate -dimsu` runs throughout; before every turn, a display
  is online and `pmset -g log` shows no new Sleep entry since the start; if either
  fails, stop and report.
- Unchanged: the 8 turns of ADR 0035 on `1e604de` (or a later head that differs only
  in records), cap USD 0.60, the stop rules, a clean tree at start and end.
- If the coordinator's review forces production code changes, one more identical run
  on the final head is pre-approved with the same cap and rules.
- Separately, the coordinator reports that Gitleaks flags 246 `generic-api-key` false
  positives in recorder events (file-digest entries keyed by paths containing "api");
  fix the recorder format, add exact reviewed entries for the committed events, record
  an ADR, and rerun the scans before any push. The live run does not depend on it.
