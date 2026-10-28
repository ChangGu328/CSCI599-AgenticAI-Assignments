# Owner Decision: Raise the Suite B Live Run Cap From USD 1.60 to USD 2.00

- Captured at (UTC): asked 2026-10-28T11:12:01.546Z and answered 2026-10-28T11:12:23.042Z,
  in the coordinating session.
- Source: the project owner, answering directly in the coordinating session.
- Capture mode: the owner selected an option written in English. This record repeats
  the question and the selected option.
- Relevant milestone: M8 (T-LIVE-03 live, sealed suite B).
- Amends: `m8-setup-settings-budget-approval-record-20261028T054532Z.md`, question 3.
  That record set the live held-out suite B cap at USD 1.60.
- Basis: M8's stop report (head `e6c5328`).
  - `src.eval.heldout --plan` estimated USD 3.00: 16 turns at the runner's fixed
    estimate of USD 0.15 each, plus 12 judge calls at USD 0.05 each, with the judge
    anthropic claude-sonnet-5-5. That is above the cap, so M8 stopped before any call.
  - M8's realistic estimate is USD 1.40-1.90:
    - the turns cost about USD 0.9, at the full run's measured USD 0.056 per turn;
    - the judge calls cost about USD 0.5-1.0, since F12 makes the judge read more.
  - M8 had already done the following:
    - verified the hashes and recorded the release in 697add2 (suite opened
      11:09:09Z);
    - confirmed the freeze unchanged;
    - confirmed the serving revision `csci599-a2-00002-ngw`.
    Nothing had been sent to the URL or the judge.

## Question

"Suite B's cost check estimates USD 3.00 using fixed per-turn figures; M8's realistic
estimate is USD 1.40-1.90. At the approved USD 1.60 cap, late cases or judge calls
could be skipped and end inconclusive, and a sealed suite cannot be rerun. Raise its
cap?"

## Selected option

"Raise to USD 2.00 (Recommended)". The option said:
- USD 2.00 is the evaluator's built-in maximum, so there is no code change and no
  refreeze;
- it likely covers the whole run, at most 0.40 more than approved;
- M8's total live spend stays within the USD 5.30 the owner approved at 05:45Z; the
  spend outside suite B so far is about 1.59;
- small remaining risk: if the real cost runs near 2.00, the last case could still be
  cut.

Not selected: "Keep USD 1.60". That option said there would be no extra spend, but a
real chance that the last cases or judge calls are skipped and recorded as
inconclusive. That would weaken the one-shot acceptance (T-LIVE-03) for good.

## Effect

- Suite B runs once with `--max-usd 2.00`. No other part of the command or the
  evaluator changes.
- The plan estimate of USD 3.00 is above USD 2.00. That is accepted: it comes from
  fixed per-turn figures, and the runner's own pre-turn and judge checks still
  enforce USD 2.00.
- Every other rule of the run stands. If the evaluator refuses to start because the
  plan exceeds `--max-usd`, M8 stops and reports. It does not change code.

## Why this record is outside the repository

The coordinator does not commit. M8 commits this record unchanged before the run.
