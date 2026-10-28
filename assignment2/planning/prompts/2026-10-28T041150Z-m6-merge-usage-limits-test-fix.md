# Coordinator Instruction: Fix the Usage-Limits Harness Test After a2-m6's Merge

- Captured at (UTC): 2026-10-28T04:11:50.515130+00:00
- Source: one message from the coordinating session after a2-m6 merged
  `a2/m6-ui-fixes` at `416dca7` into its branch as `0dde29a` (no conflicts).
- Capture mode: paraphrase of the coordinator's English message.
- Relevant milestone: M6 (page), item F (G84) of ADR 0049 section 7.
- Authority: coordinator instruction; a2-m6's note relayed by the coordinator.
- Working branch: `a2/m6-ui-fixes`, head `416dca7` when captured.

## Instruction (paraphrase)

- On the merge `0dde29a` the full suite gives 1079 passed and 3 failed, all three the
  cases of `tests/app/test_ui_doubles_harness.py::test_the_doubles_serve_the_usage_limits_health_component`.
  The test asserts that the plain doubles app has no `usage_limits` component in
  `/health`; with M6's real code the app always reports one (status ok, state ok,
  scope "this instance").
- Fix it on this branch as a small commit, without rewriting history: in the plain
  app, expect the real component when the app has one; keep the `--usage-limits`
  override replacing it; the test must pass on this branch alone and on a merge with
  `a2/m6-state-acceptance`. A local scratch merge of that branch may be made for the
  check, not committed. Then report the head.
- a2-m6's note: the harness's HistoryDouble intercepts `GET /api/sessions/{id}/messages`
  and wraps `POST /api/chat`, so the harness serves a double history, not M6's real
  route. That is fine for the page tests; the harness's docstring (or a README) must
  say plainly that this is a labeled double. a2-m6 runs its browser recheck against
  the real app.

## Effect

- The test accepts the app's own `usage_limits` component (absent on this branch, the
  real one after the merge) and still requires the labeled override to replace it.
- The harness docstring states that its history route and chat wrapper are labeled
  doubles that shadow a real route when one exists.
