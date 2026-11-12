# ADR 0028: M1 Check Parts That Need the M7 Stack Move to M7

- Captured at (UTC): 2026-11-12T00:05:14Z
- Status: accepted. Owner-decided: the group of M1 checks that can only run on
  the M7 deployment stack moves to M7, with every check and pass criterion
  unchanged. Agent reading: the exact list of check parts below, taken from
  ADR 0022.
- Relevant milestone: M1, M7.
- Source: [move the M7-stack checks](../prompts/2026-11-12T000421Z-move-m7-stack-checks-two-bots-local-live-go-ahead.md);
  ADR 0022.
- Decision ID: D28. Settles open point (a) of ADR 0022 for these parts only.

## Context

ADR 0022 listed, gate by gate, what M1 measured and what is missing. Some
missing parts need the real deployed stack (Hermes, the router, the state sync
and the web UI on a Cloud Run instance), which exists only from M7. While they
sit in the M1 acceptance list, M1 cannot close before M7, and the ledger then
blocks M2 to M6. The owner agreed to move them.

## Decision

1. Moved to M7, wording and thresholds unchanged:

   | Check | Part that moves to M7 | Part that stays in M1 |
   | --- | --- | --- |
   | T-DEP-01 | The whole "M1 (spike stack)" part not yet measured: 6-hour CPU average, cold start to healthy, peak memory, start with one secret absent, local-disk survival, exactly 1 volume in the describe output, secret read at run time | None. The facts measured in M1 (instance kind, bucket write and read, read-only volume, secret delivery) stay as early evidence, not as a passed check |
   | T-DEP-02 | Machine name and tag kept across 3 restarts with the tag recorded; refusal of a non-granted port that has a listener; a Hermes turn after each restart; all on the production node | 20 of 20 calls through the SOCKS path and 3 restarts keeping name and address, as measured with reduced scope |
   | T-REL-08 | The ChatGPT clauses of the M1 part: separate sign-in on the instance, refreshed sign-in file copied to the bucket within 10 s, 3 of 3 restarts followed by a cloud turn | The Google clauses of the M1 part (re-authorization picked up within 60 s, 0 invalid-grant errors), owed to the Google work unit |
   | T-ROUTE-15 | The clause "through the web UI of the M1 spike stack": agent turns through the web UI over the SOCKS path | The same thresholds on full agent turns on the laptop with the recording, browser and Telegram applications open, and the keep-alive check |
   | T-ROUTE-19 | The clause "through the SOCKS path" | 10 quit and start trials against the router's health probe on the laptop |

2. `planning/milestones.json`: T-DEP-01 leaves the M1 acceptance list (it is
   already in the M7 list); T-DEP-02, T-REL-08, T-ROUTE-15 and T-ROUTE-19 are
   added to the M7 list and stay in the M1 list for their remaining parts.
   `MILESTONES.md` and the Milestone cells of `TEST_PLAN.md` follow. No pass
   criterion text is removed; each moved row gains a note that names this ADR.
3. Not moved, although ADR 0022 had placed them at M7: the version pin
   evidence (T-ROUTE-13 tag object, peeled commit and frozen install; T-DOC-08
   M1 part). These can run on the laptop and are run in the local live-check
   work unit instead. This is narrower than the group the agent described to
   the owner and keeps more in M1.
4. Not decided here: the clean-container clause of the tap install (T-ADV-01)
   and the instance-exec candidate of T-PRO-12 stay open as in ADR 0022.
5. The requirement rows of `REQUIREMENTS.md` and the per-milestone row counts
   in `MILESTONES.md` are not recounted; they still name M1 for rows whose
   check keeps an M1 part.

## Alternatives

- Keep everything in M1 and close M1 only after M7: rejected by the owner; it
  blocks the ledger for M2 to M6.
- Mark the M1 parts passed on the spike data: rejected; an unrun check is not a
  passed check.

## Consequences

- Grading risk: instance budget, sign-in persistence on the instance and the
  web UI path over SOCKS are first measured at M7, close to the freeze. A miss
  there (for example memory above the limit or a sign-in that does not survive
  a restart) leaves little time. The agent stated this before the decision.
- Technical risk: M4 to M6 are built before those facts exist; the design
  keeps the fallbacks of the plan (2 GiB decision, re-sign-in procedure).
- M1 can close once its remaining parts (laptop, Telegram, Google) pass with
  evidence or are re-decided; nothing here marks any of them passed.
