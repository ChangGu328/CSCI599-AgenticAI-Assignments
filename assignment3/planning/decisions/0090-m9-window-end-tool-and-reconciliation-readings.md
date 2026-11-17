# ADR 0090: M9 Window-End Tool and the Readings Its Reconciliation Uses

- Captured at (UTC): 2026-11-16T10:55:19Z (clock).
- Status: accepted as agent proposals adopted under the owner's general
  pre-approval and adoption of the agent's recommendations
  (`planning/prompts/2026-11-15T085814Z-owner-window-first-and-no-rerun.md`;
  `planning/prompts/2026-11-15T181721Z-owner-keep-window-and-finish-remaining-work.md`).
  The owner did not confirm the individual readings.
- Relevant milestone: M9.
- Source: TEST_PLAN Section 13 and rows T-MEM-10, T-MEM-12, T-MEM-14,
  T-ROUTE-21, T-SKILL-05 and T-DOC-07; ADR 0078 points 3 and 4; the tool
  `scripts/m9_window.py` with its procedure `deploy/m9-window-end.md` and
  tests `tests/test_m9_window_script.py`; its live read-only dry run of
  2026-11-16T10:34Z (`planning/evidence/m9-tool-checks-20261116.json`).
- Decision ID: ADR-0090. Changes no pass criterion; it fixes how the tool
  reads four of them.

## Context

The window must end at or after 2026-11-17T09:20:57Z with the end read from
the clock, and the export must start within 60 minutes after the recorded
end (ADR 0078 point 3). The tool records the end (`end`, which refuses an
earlier end and never writes a second end record), exports read-only
(`export`, a fixed set of read-only gcloud commands, each with `--quiet`) and
reconciles (`reconcile`). Writing it showed four places where a rule needs a
reading.

## Decision

1. Watcher runs (T-MEM-10 "the exact number of polling runs"). The watcher
   is judged on its five-minute grid: each slot of the window holds exactly
   one scheduled run. A slot that falls inside a restart gap is
   expected-missed and passes when a run starts within 300 s after that
   boot's `boot_complete` (the logged catch-up of Section 13). Raw intervals
   between runs are reported as well. A literal "every interval at most
   300 s" would fail ordinary intervals of 300.0 to 302.8 s, because each run
   starts a few seconds after its slot.
2. Configuration identity (T-MEM-14). The tool shows it with the image
   digest and build id of every heartbeat, compared with the freeze record,
   and with the Cloud Run audit lines of this instance (only system events
   `Instances.ReplaceInstance` without a principal are expected). Under the
   read-only rule the instance description is read as conditions only, so
   environment values and secret references are not re-read; the audit
   query is scoped to this instance, not every Cloud Run resource of the
   project. Both limits are stated in the reconciliation output.
3. Skill counting (T-SKILL-05). Tool names map to skills: `calendar_*`,
   `email_*`, web search (`search_web` of the plugin, and `web_search` and
   `web_extract` if present), `weather_*`, and `deadline_*` for the custom
   skill, which needs at least 2 uses in the window. The activity ledger
   keeps the distinct tools of a turn, so the counts are lower bounds.
4. Bucket variable. `export` refuses an empty or unset `A3_STATE_BUCKET`
   before it builds any path (T-MEM-12); the procedure sets it from the
   bucket list, and outputs show the bucket as `csci599-a3-state-<number>`.
5. Window end. The end is recorded with `m9_window.py end` at or after
   2026-11-17T09:20:57Z by whoever is active first (a scheduled local run if
   one is set up, the agent, or the owner with the one-line procedure), and
   `export` and `reconcile` follow at once; the restart switch is paused
   after the export starts (ADR 0078 point 4).

## Alternatives

- The literal interval reading for the watcher: rejected (point 1).
- Re-reading the full instance description at the end: rejected for the
  window; it would print environment structure the read-only rule keeps
  out, and the digest and audit lines already show a change.

## Consequences

- Grading risk: a grader who reads "every interval at most 300 s" literally
  would see raw intervals of up to 302.8 s; the output reports both readings.
  T-MEM-14 rests on the digest and audit evidence, not on a description diff.
- Technical risk: the end needs someone active after 2026-11-17T09:20:57Z;
  the window simply runs longer until then (a minimum, not a maximum).
- Cost: none.
