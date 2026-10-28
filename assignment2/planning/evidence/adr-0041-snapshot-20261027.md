# ADR 0041: Superseding M6 Dispositions After the Owner's Scope and Split Decisions

- Captured at (UTC): 2026-10-27T22:29:54.123241+00:00
- Status: Decisions 1 and 2 are owner decisions; Decision 3 is the coordinator's
  agreement under the owner's standing delegation; Decision 4 records this
  session's handling. ADR 0040 is not edited; the rows below supersede its rows.
- Relevant milestone: M6. Requirements as in ADR 0040, plus SEC-01 (R21).
- Sources:
  [all M5 leftovers in M6](../prompts/2026-10-27T222657Z-m6-all-m5-leftovers-in-m6.md)
  (owner, 21:22:46Z);
  [page split, sealed held-out, P1 to P12](../prompts/2026-10-27T222711Z-m6-page-split-sealed-heldout-and-p1-p12.md)
  (owner, 21:37:53Z, and the coordinator's answers);
  [M6 start](../prompts/2026-10-27T212524Z-start-m6.md) (owner, 21:19:39Z).
- Supersedes, in part: [ADR 0040](0040-m6-plan-change-and-carried-dispositions.md)
  Sections 3 and 4 (the rows named below). The rest of ADR 0040 stands.

## Decision 1 (owner, 21:22:46Z): every M5 leftover is fixed in M6

The whole M5 carry-over list (R1 to R29, C1, C2) is fixed in M6 by default, each with
a regression test that fails on `d528e58`, and tested together with M6. Superseding
rows:

| Item | Disposition (supersedes ADR 0040 Section 4) |
| --- | --- |
| R21 | Fixed in M6 (was: deferred to M10): anchor the allowlist path in `assignment2/.gitleaks.toml`, with its own reviewed record and reruns of the Assignment 2 history and full-history scans. |
| R22 | Fixed in M6 (was: deferred to M10) by a superseding correction record for ADR 0038's open-item wording. |
| R19, R20 | Handled at posting (unchanged). |
| R17, R18 | Fixed by the superseding correction record `m6-correction-m5-records-20261027.json` (unchanged). |
| Every other R and C item | Fixed in M6 (as in ADR 0040), now by owner decision rather than proposal. |

An exception (refuted with evidence, or belonging to a later milestone's artifact)
needs the coordinator's OK with the reason before it is recorded. None is claimed.
R14 is partly fixed in the hand-off (Decision 2); its remainder is a2-m6-ui's.

## Decision 2 (owner, 21:37:53Z): the page items move to session a2-m6-ui

| Item | Disposition (supersedes ADR 0040) |
| --- | --- |
| R13, R14, R15, R16, R25, R26, R28, R29 | Fixed in M6 by session a2-m6-ui on `a2/m6-ui-fixes` (from `d528e58`), changing only `static/` and the page tests; merged into this branch with a merge commit when the coordinator reports it verified, then tested together with M6. |
| R27 | Stays with this session (fixed at `ee3ae6f`). |

This session had committed its own fixes for those eight items at `15c6f94`, before
the decision reached it. They are withdrawn by the forward commit `333b2c4`
(`static/app.js` and `tests/app/test_page_render.py` restored to `d528e58`,
`tests/app/test_page_m6_fixes.py` removed; ledger events kept) and handed off as a
patch with its README in the side-session notes folder
(`handoff-m6-page-wip/`). The page row of
`m6-regression-power-v1-20261027.json` describes that withdrawn code; the page's
regression power on this branch is recorded after the merge.

The plan change of ADR 0040 Section 1 (M6 requirements, exit checks, the T-UI
reruns) is unchanged: the page fixes remain M6 deliverables, made in a second
session.

## Decision 3 (coordinator): ADR 0040 Section 3, P1 to P12, agreed with conditions

- Each change has a regression test that fails on `d528e58`, the reviewer probe is
  rerun where one exists, and the regression power is recorded.
- P1's degrade path and write guard are covered in the fault matrix (state store x
  startup, request, shutdown).
- P4's tail hold-back is bounded by the longest configured secret, always flushed at
  the end of a turn, and measured: the record states how much it delays the first
  token frame (it interacts with R24).
- P11 is a prompt change: it lands before the freeze, and the freeze record notes
  that it changes live behavior.
- P13, P14, and P15 (added to ADR 0040 after the question was sent) still need the
  coordinator's agreement.

## Decision 4: ADR numbers and records

- This session uses ADR 0040 to 0047; a2-m6-ui uses 0048 and 0049; a2-m7 uses 0050
  to 0059.
- The held-out order changes in ADR 0042.

## Consequences

- Fix commits for M5 items stay separate from M6 feature commits, small, each
  naming its R or C ID.
- `static/` and `tests/app/test_page_render.py` are not edited on this branch until
  the merge of `a2/m6-ui-fixes`. The new state statuses of P1 need plain page
  wording; that is noted in the hand-off for a2-m6-ui.
