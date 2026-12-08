# The Owner Runs M11 on rc-4 with a 15 USD Model Spend Ceiling

- Captured at (UTC): 2026-12-08T03:07:13Z
- Source: project owner, answers to two questions the agent asked in the M11
  session, received shortly before this capture.
- Capture mode: faithful English translation from Chinese; the owner picked
  one of the offered options for each question.
- Milestone: M11 (sealed evaluation, attack round 2 and freeze); checks
  T-EVAL-02, T-ADV-08 and T-GATE-56; ADR 0177 (open defect on rc-4); ADR 0181
  item 13.
- Authority: explicit owner choices; the reading below is the agent's
  interpretation.
- Working branch: `a4/m11-sealed-evaluation`, with `origin/main` at `e8a8e538`
  (pull request 89) and the M10 record commits up to `1069aa52` merged.

## Context

The owner's hand-over from M10 to M11 is recorded first-hand in the M10
session (prompt record 2026-12-08T025937Z, merged into this branch). It asks
the M11 session to move M11 delivery and acceptance forward as fast as
possible, and it grants no merge, push to main, paid run, cloud change or
sealing step. ADR 0177 leaves a defect open on release candidate 4: after a
scale-in, a trace-sink write can fail, the case parks with reason
`trace_unavailable`, and the tick never takes it up again. In the M10 drills
it appeared only after a 20-minute idle window and a scale-in; the M10 dress
rehearsal, 120 development tasks run without such a pause, had no such park.

## Questions as asked (translated)

1. How should the rc-4 `trace_unavailable` defect be handled before the sealed
   passes? Options: run on rc-4 (recommended): the runner keeps the passes
   continuous with no long idle window, and any such park is counted as a
   named infrastructure failure under ADR 0181 item 13; or fix it in M10 first
   and cut a release candidate 5, which reruns the RC-1 checks and costs about
   half a day to a day.
2. What list-price ceiling applies to the M11 paid model calls (sealed passes,
   ablations, attack round 2 and one fix rerun)? The estimate was about 4 to 7
   USD, from the M10 dress rehearsal's 0.46 USD for 120 cases. The spend guard
   stops a run at the ceiling. The ceiling covers model charges only; opening
   the held-out set and any cloud change are asked separately once the tooling
   passes its offline checks. Options: 15 USD (recommended), 45 USD, or not
   yet.

## Translated request

The owner's answers: "Run directly on rc-4 (Recommended)" and "15 USD
(Recommended)".

## Agent interpretation

- M11 runs on release candidate 4 (tag `a4-m10-rc-4` on `b0b9a26d`). No
  release candidate 5 is cut for this defect before the sealed passes.
- The campaign runner keeps each pass continuous. A case that parks with
  `trace_unavailable`, or with the ledger-read park of the same drills, is a
  failed run of its task in its pass, reported under its own failure kind
  (ADR 0181 item 13; `metrics.failure_kinds`). The report states that the
  defect was known before the campaign (ADR 0177).
- The M11 model spend ceiling is 15 USD at list price across all M11 runs, as
  the spend guard measures it (`--ceiling-usd`). A run that would pass it
  stops and the agent asks the owner again.
- Not granted by these answers: opening the held-out set, a cloud change (a
  redeploy, an environment variable, IAM or a data load), a push, a pull
  request or a merge. Each is asked when the tooling has passed its offline
  checks.
