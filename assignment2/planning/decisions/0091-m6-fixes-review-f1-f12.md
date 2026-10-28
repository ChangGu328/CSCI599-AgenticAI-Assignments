# ADR 0091: Fixes of the Review of a2/m6-fixes at 52d0e8f (F1 to F12)

- Captured at (UTC): 2026-10-28T08:59:32Z
- Status: accepted. The coordinator routed the findings
  (planning/prompts/2026-10-28T082011Z-m6-fixes-review-52d0e8f-f1-f12.md).
  Its stated authority is the owner's pre-approval of 2026-10-28T07:10:00Z for this
  PR (planning/prompts/2026-10-28T071000Z-four-pr-preapproval.md): the PR is
  rechecked before it merges. The number is from this branch's range, 0090 to 0094.
- Relevant milestone: the M6 follow-up fixes, before the M8 freeze.
- Branch: `a2/m6-fixes`. It extends ADR 0090, which is not edited.
- Evidence: `m6-fixes-regression-power-v2-20261028.json`.
- Snapshot: `adr-0091-snapshot-20261028.md`.

## Context

The coordinator's hybrid review of `a2/m6-fixes` (e097961..52d0e8f) found nothing
blocking or major. It verified B5, B6, B3/B8, B21, and the PEP version facts as
fixed, and it listed twelve more findings, F1 to F12. Each was confirmed by a
verifier. F3 is a regression from the B10 fix. F5 to F12 must be fixed before M8 runs
the sealed suite B. Each fix has a test that fails on 52d0e8f, and the reviewer's
probe is rerun where one exists.

## Decision

Production code:

- **F3 (a regression from B10).** The spend meter charges an attempt only when it
  reached billing:
  - reported usage, as reported;
  - an attempt without reported usage, only when the provider answered: it streamed
    output, or it returned a refusal, an empty response, or output that failed the
    schema. It is charged its estimated prompt plus the text it streamed.

  An attempt the provider rejected or never received is charged nothing: a rate
  limit, a refused connection, an auth or server error, a bad request. So is one
  cancelled or timed out before any output. An outage therefore can no longer use up
  `DAILY_SPEND_LIMIT_USD` and block every chat until 00:00 UTC.
- **F1.** `search_corpus` reports the header facts of every PEP the call names before
  those of the returned chunks. A license-excluded PEP, which has no chunks, then
  shows the facts its notice says are available. The sample corpus's excluded PEP 4
  gains Python-Version 2.7.
- **F2 (nit).** `list_documents` rows show the version as " | Python X.Y", and the
  tool has its own 5,200-character budget, still inside the 6,000-character tool-log
  entry. Wide filters list at least as many PEPs as before the version was added.
  On the real database, Typing lists 49 of 49 PEPs, against 40 at 52d0e8f.
- **F4 (nit).** The history route waits twice a guarded store's read bound plus 1 s.
  On first use the guard builds its client within one read bound and then reads
  within another, and the guard's own timeout must fire first.

Held-out evaluator (`src/eval/heldout.py`; written by a subagent that owned only that
file and its tests, reviewed and checked here):

- **F7.**
  - A /health read is retried twice, 0.5 s apart.
  - A read that still fails is recorded in `health_read_errors`.
  - It never skips a POST or leaves a case unjudged.
  - `--rejudge` takes a stopped case whose turns all ran.
- **F5.**
  - The runner handles SIGTERM and SIGHUP itself, before uvicorn starts. They stop the
    run with a final report that says `completed: false`, and the process exits with
    128 plus the signal number.
  - A signal that arrives while a turn streams lets that turn finish, and the turn is
    kept.
  - The partial log starts with the run header and gets a line per finished turn and
    per finished case.
  - SIGKILL still leaves only the partial log.
- **F10.** A system-side break is a `system_error`, and its case is judged. Such a
  break is a stream cut after its status line, an unparsable SSE frame (kept raw
  while parsing goes on), or a /health without valid JSON. Only a failure on the
  evaluator side is an inconclusive transport error: no response at all, or a local
  exception.
- **F11.** A turn's cost is the app meter's change: `usage_limits.spent_today_usd`
  between the readings around the turn. The llm_call sum is its floor and its
  fallback. Both figures and the one used are recorded.
- **F12.** The first judge call is admitted on an estimate from its input length:
  characters / 4 input tokens plus 2,000 output tokens, at the pinned model's dated
  rates. A retry reserves the larger of that estimate, the failed attempt's cost, and
  USD 0.05.
- **F6.**
  - A case that continues one that did not run fully is not run, and it is
    inconclusive.
  - Each earlier turn shown to the judge carries its HTTP status, the `state_save`
    status, and a note when the app did not store it.
- **F8.** `health_before` and `health_after` hold the whole /health payload, bounded,
  plus a status-only view.
- **F9.** Each judged case stores the exact `judge_input` text its first call sent.
  `--rejudge` sends that text and never rebuilds it.

## Alternatives

- For F3, keep charging the estimate for timeouts and cancellations before output,
  as the review's own suggestion allowed. Rejected: the coordinator asked to charge
  only attempts that streamed output or reached billing. A provider may bill a
  prompt it processed and then timed out on, so the ceiling can now undercount such
  attempts. This is safer than overcounting into a full-day outage.
- For F6, run and judge a case that continues a broken case. Rejected: its judge
  would be told the session held turns it never held.
- For F9, document that `--rejudge` sees ASCII-folded records. Rejected: keeping the
  exact text is cheap and removes the doubt.

## Consequences

- The evaluator file and the judge prompt changed again, so M8's refreeze (ADR 0090)
  covers these too.
- Reports are larger: each case stores its `judge_input`, and each turn stores the
  full /health readings. Judge inputs grow with the /health payloads; the F12
  estimate keeps the cap honest.
- The meter-based turn cost assumes one instance (its scope is "this instance"). In
  a live run against several Cloud Run instances, the llm_call floor is the reliable
  part.
- F3 changes what B10's tests assert for no-output attempts; those tests now follow
  the F3 rule.
- Not done here: a live mode of the held-out runner (M8).
