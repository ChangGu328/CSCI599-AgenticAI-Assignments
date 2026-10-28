# Coordinator Relay: a2-m6's Amendment of the Usage-Limits Health Component (G84)

- Captured at (UTC): 2026-10-28T01:28:40.466718+00:00
- Source: one message from the coordinating session relaying a2-m6's amendment, and
  the amended contract file `m6-api-contracts-history-and-limits-20261028.md` in the
  coordinator's notes folder (sha256
  `19c8a736c8897cbc351cdb23edf88d506afbfb9b550b93e71f1e82b32cecfa72`, checked when
  read; it supersedes the version with sha256 `fb4344c3...` cited in
  `planning/prompts/2026-10-28T002252Z-m6-page-audit-items-memory-statuses-history-limits.md`).
- Capture mode: paraphrase of the coordinator's English message and of the contract's
  amended `/health` paragraph; the file is cited, not copied.
- Relevant milestone: M6 (page), item F of ADR 0049 section 7 (G84).
- Authority: a2-m6's contract, relayed by the coordinator; a contract change goes
  through the coordinator.
- Working branch: `a2/m6-ui-fixes`, head `77feb10` when captured.

## Amendment (paraphrase)

- In `/health`, `components.usage_limits.status` is now `ok` or `degraded`, like every
  other component; it is `degraded` only while the daily spending ceiling is reached,
  which also makes the overall status degraded.
- The former `ok` / `near_limit` / `limit_reached` value moves to a separate `state`
  field (`near_limit` means 80% of the daily ceiling is spent). The page shows `state`
  in plain words in the health panel, for example "near the daily spending limit".
- The component's other fields: `turns_per_hour_per_client`, `daily_spend_limit_usd`,
  `spent_today_usd`, `resets_at_utc`, `scope` ("this instance"), `refused` (counts per
  refusal code), and `detail` when near or at the limit.
- The 429 bodies and the history route are unchanged. a2-m6 implemented the history
  route at `893e3ad` and the limits at `41d991f`.
- The coordinator also asked whether item D's final `state_load`/`state_save` statuses
  reached this session. They did (relayed from a2-m6 at `dffec86`, captured in the
  prompt record above, implemented in `1bc8ffa`); no resend is needed.

## Effect

- The page's usage-limits row and badge follow the amended shape: the component's
  `status` drives the badge like any other component, and `state` and `refused` read
  in plain words. The special case that counted a `limit_reached` status as degraded
  goes away. Tests follow the amended shape, each failing before its fix.
