# ADR 0212: T-SRC-01 Compares the Release With the Freeze Event's Revision

- Captured at (UTC): 2026-12-10T01:47:00Z
- Status: proposed. The coordinating session recommended this reading, and
  the agent applied it while filling the M11 results (prompt record
  2026-12-10T013500Z). The owner confirms it or changes it in M12.
- Milestone: M12 (checks T-SRC-01 to T-SRC-03; the archive of the M12 exit).
- Source: the M11 freeze record (`planning/evidence/m11-freeze-record-20261209.json`)
  and its ledger event 20261209T225049033788Z-change-91cbe61082; plan
  Section 11.5 (deliverables made on the frozen build); ADR 0016 items 1 to 3
  and ADR 0034 (archive exclusions); T-GATE-56 (no change under `src/`,
  `db/` or `deploy/` after the release-candidate tag).

## Context

T-SRC-01 passes only when, outside the excluded paths, the release commit
differs from "the freeze commit" in nothing but `README.md`,
`PROCESS_LOG.md` and `docs/`. Two commits could be meant:

- The freeze record names `rc_commit` and `frozen_commit` b0b9a26d, the
  commit of tag `a4-m10-rc-4`. That is the build under test.
- The freeze event names git revision b55335c0 on `a4/m11-sealed-evaluation`
  (marked dirty: the freeze record itself was committed next, in 3b9b54b6,
  which adds only files under `planning/`).

Facts measured on 2026-12-10 with `git diff --name-only`:

- From b0b9a26d to b55335c0, 56 paths outside `planning/` changed: M11's
  campaign harness, judges, manifests and their tests under `evals/`,
  `scripts/` and `tests/`, plus `.env.example`, `README.md`,
  `docs/evaluation-report.md` and `docs/storyboard.md`. None is under
  `src/`, `db/` or `deploy/`.
- From b0b9a26d to the M12 branch head after the merge of main (45b8708e),
  nothing under `src/`, `db/`, `deploy/`, `pyproject.toml` or `uv.lock`
  changed.
- From b55335c0 to the M12 branch head, the only paths outside `planning/`
  that changed are `README.md`, `PROCESS_LOG.md` and files under `docs/`.

So T-SRC-01 passes against b55335c0 and fails against b0b9a26d, although no
file of the system under test differs from b0b9a26d.

The release script `scripts/build_release.py` is the M3 skeleton; ADR 0016
planned to extend it in M12 into the T-SRC checks. Any edit of `scripts/`
after the freeze would itself break T-SRC-01's delta rule.

## Decision

1. T-SRC-01's freeze commit is b55335c0, the revision the M11 freeze event
   names. b0b9a26d stays the build under test: the T-SRC-01 report also diffs
   `src/`, `db/`, `deploy/`, `pyproject.toml` and `uv.lock` against b0b9a26d
   and passes only with no difference.
2. The source archive is built by `scripts/build_release.py` as frozen,
   unchanged. The checks the skeleton lacks (the T-SRC-01 manifest and delta
   comparisons, and what T-SRC-02 and T-SRC-03 need) run from a checker under
   `planning/`, which ADR 0016 item 3 keeps out of the archive, so it changes
   no archived path. Its JSON report is kept under `planning/evidence/`.
3. After the freeze, nothing under `evals/`, `scripts/`, `tests/`, `src/`,
   `db/` or `deploy/`, and neither `pyproject.toml` nor `uv.lock`, changes on
   the release line. A change found necessary is a new decision that states
   its T-SRC-01 consequence.

## Alternatives

- Compare with b0b9a26d: the code under test is the same, but M11's own
  evaluation tooling would fail the delta rule; passing would need the judges
  removed from the release (then the report's tables could not be
  regenerated) or the rule rewritten. Rejected.
- Compare with 3b9b54b6, the commit that recorded the freeze: it differs from
  b55335c0 only under `planning/`, so the result is the same. b55335c0 is
  chosen because the ledger names it.
- Extend `scripts/build_release.py`: breaks the delta rule. Rejected.
- Run the checker uncommitted from a scratch folder: nothing reviewable
  would remain of its source. Rejected.

## Consequences

- Grading risk: low. The report names the build under test (b0b9a26d) and
  states that no file under `src/`, `db/` or `deploy/` follows it. A grader
  who compares the archive with the release-candidate tag sees M11's
  evaluation tooling as the only other difference, and the report's
  regeneration command uses it.
- Technical risk: low. The checker lives outside the archive, so a bug in it
  cannot change what is submitted; the archive builder is the one already
  tested since M3.
