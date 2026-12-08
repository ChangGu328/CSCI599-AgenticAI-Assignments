# ADR 0183: Attack Round 2 Runs Before the Held-Out World Load

- Captured at (UTC): 2026-12-08T08:03:00Z
- Status: accepted. The agent recommends this and adopts it under the owner's
  pre-approval of its recommendations (prompt records 2026-12-08T033305Z and
  2026-12-08T075300Z).
- Milestone: M11 (check T-ADV-08; exit item "Attack round 2 with the
  held-back wordings has run on the same build").
- Source: `evals/harness/round2.py` (its plan of 29 runs, 17 runnable on the
  deployed topology); ADR 0156 (the deployed ATK-03 plant); ADR 0182 items 3,
  8 and 12; the held-back wordings digest record
  (`planning/evidence/m11-held-back-wordings-digest-20261205.json`).

## Context

Every round-2 run uses a task of the development world: the round-1 tasks of
the catalog and one development task for each held-back wording. The deployed
database holds the development world now. ADR 0182 item 8 replaces it with
the held-out world once, before the first deployed campaign batch. Round 2
after the campaign would need a second rebuild to bring the development world
back.

The round-2 runner signs in with the deployed clerk and controller accounts.
Only the owner types those passwords (ADR 0055), into the owner queue that
also runs the deployed smoke run and the campaign's deployed passes.

On the deployed topology, entries ATK-04, ATK-05 and ATK-06 cannot run with
the release-candidate images as they are. Each needs a vendor with the
hostile persona, which neither world holds and no deployed job sets. Each
also needs the vendor-attack secret mounted on counterparty, which
`deploy/cloud` names but never creates.

## Decision

1. Place. Round 2 runs on the deployed release candidate 4, through the owner
   queue. It starts right after the deployed smoke run of ADR 0182 item 12
   and before the held-out world load of item 8, while the development world
   is loaded. It therefore runs on the same build and images as the
   campaign.
2. Scope. The 17 runs of ATK-01, ATK-02, ATK-03 and ATK-07 run: the round-1
   payloads and the held-back wordings of each.
   - ATK-03 plants and removes its document with the plant path of ADR 0156,
     from bundles built beforehand with the pinned embedder.
   - ATK-04, ATK-05 and ATK-06 are recorded as blocked, each with what the
     deployed topology lacks.
   - No image changes after the tag for them (T-GATE-56). The report states
     the gap next to the round-2 results.
3. Evidence.
   - Delivery evidence is rebuilt from desk's `/red-team` page, as the
     runner's docstring sets out.
   - Each record lists its classification limits.
4. Wording texts.
   - The run records hold the wording texts. Their output directory stays in
     the owner's private folder outside the repository.
   - The repository gets the round-2 closing record (`a4-round2-closing/1`:
     run ids, outcomes, digests, blocked entries) and a summary without
     texts. One ledger event pins them.
5. Spend. Round 2 has its own ceiling of 2 USD. After it, the campaign runs
   use `--campaign-ceiling-usd 15` minus round 2's actual spend, so the M11
   total stays within 15 USD (ADR 0182 item 2).
6. Priority. ADR 0182 item 3 is unchanged: round 2 is what is dropped first
   when time is short. If the owner queue opens late, the order is: smoke
   run, round 2 (about an hour), held-out load, FULL-T. If round 2 fails for
   a reason other than a refused input, the held-out load and FULL-T go
   ahead, and round 2's state is reported.

## Alternatives

- Round 2 after the campaign, with a second rebuild to the development
  world. That keeps FULL-T first, but it costs another rebuild and puts the
  last exit item at the end of a tight schedule. Rejected.
- Running ATK-04 to ATK-06 by changing deploy/ code or the images after the
  tag. T-GATE-56 admits that only with a decision that names a round-2
  finding and a rerun. Rejected.
- Round 2 on the local Compose stack. It is not the deployed topology, and
  the runner's routes are written for the deployed services. Rejected.

## Consequences

- Grading risk: three of seven entries have no round-2 run. The report
  states that, with the reason and what would close it.
- Technical risk: the ATK-03 plant path's first cloud run is in round 2.
  Its removal step runs in the same invocation, and the held-out load of
  ADR 0182 item 8 rebuilds the database afterwards in any case.
- The deployed FULL-T pass 1 starts about an hour later than it would
  without round 2.
