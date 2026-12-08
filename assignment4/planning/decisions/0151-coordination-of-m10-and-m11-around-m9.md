# ADR 0151: Coordination of M10 and M11 Around M9

- Captured at (UTC): 2026-12-06T05:13:47Z
- Status: accepted; agent decisions under the owner's instruction to start the
  M9-independent parts of M10 and M11, recorded after M9 merged.
- Milestone: M10 (release candidate); M11 (sealed evaluation).
- Source: [the owner's start of the M9-independent parts](../prompts/2026-12-05T203427Z-owner-starts-the-m9-independent-parts-of-m10-and-m11.md);
  [the owner's report of the M9 merge](../prompts/2026-12-06T050318Z-owner-reports-the-m9-merge-and-asks-to-merge-main-and-speed-up-m10.md);
  [ADR 0128](0128-the-fault-plan-stays-in-the-production-images.md); the
  coordinator session's final plan for the early start (kept outside the
  repository).

## Context

On 2026-12-05 the owner allowed M10 and M11 to start, at the same time as M9,
the parts that did not depend on M9, on the condition that a later milestone
never changes the work of an earlier one and that nothing is done twice. M9
was then open on its own branch and changed about 820 files. Its merge (pull
request 88, merge commit e059eaf4) reached origin/main on 2026-12-06, and
origin/main was merged into `a4/m10-release-candidate` (merge commit
cde5d462). Before that merge no decision record or milestone event could be
written on the M10 branch, because each needs an index row in
planning/README.md, which M9 also changed. This record states the rules both
sessions followed and what was built under them.

## Decision

1. M9 first. While M9 was open, M10 and M11 changed no file M9 changed or
   imported, used no resource M9 used and touched no M9 evidence. A hot set
   of files (README.md, AGENTS.md, the planning index, status and plan files,
   pyproject.toml, uv.lock, db/, src/, the Compose and drill modules M9
   imports, every existing file under evals/, the test wiring) was not edited
   before the merge. The merge of origin/main found no file changed on both
   sides.
2. Location rule. T-GATE-56 flags every commit after the release-candidate
   tag that changes src/, db/ or deploy/. New tooling that runs on or after
   the release candidate and might still need a fix lives outside those
   trees: M10 tooling under `evals/release/` and `scripts/`, M11 tooling
   under `evals/report/`, `evals/harness/campaign.py` and `scripts/`. Only
   deployment mechanics go into deploy/, and they are final before the tag:
   the redeploy option (`deploy/cloud/redeploy.py`), monitoring as code
   (`deploy/cloud/monitoring.py`, `deploy/monitoring/`), the database readers
   of `deploy/db_report.py` and the optional round-2 secret in
   `deploy/cloud/names.py`. For the same reason the T-SAFE-20 judge is
   `evals/release/safe20.py` rather than an edit of the live grant checks.
3. Decision numbers. M9 used up to 0150; M10 uses 0151 to 0180 and M11 0181
   to 0210. The holes 0045 to 0050, 0070 and 0078 to 0080 stay empty.
4. Merge order. M11 builds new files only, on `a4/m11-sealed-evaluation`.
   M10 merged M11's branch twice with merge commits (827d6931 and 9a9342d5)
   and will merge it again before its own pull request; M11 then merges main.
   One pull request each for M10 and M11, after M9.
5. Ledger while M9 was open: prompt, change and note events only. Each owner
   choice made in the M10 session in that time has its prompt record; its
   decision record is written now, from ADR 0152 on.
6. No sealed data in tooling: trees are read through git with the sealed paths
   excluded, `world_release.py seal` is never run, and no sealed task id
   enters a run record or fixture before the analysis-plan event.
7. Work done on the M10 branch before the merge, each with offline tests on
   the standard library: the redeploy option; the probes, digest and A2A
   timing readers; monitoring as code; the reach scan (T-FEAT-04) and the
   whole-tree attribution check (T-SRC-08); the release-candidate record,
   the start-up drill and the A2A timing reader; the T-SAFE-20 judge; the
   demo driver, demo reset, legibility check and restart drill; the deployed
   database reads; the request-log reader (T-MEM-14) and the redeploy drill
   (T-DEP-07); the idle scale-in drill (T-DEP-05); the monitoring half of the
   incident drill (T-DEP-04).
8. Work that waited for the merge and starts now: the structured JSON logs of
   the services and the log half of T-DEP-04; the harness imports of src/
   (O3, left to M10 by ADR 0128 item 3); the probe writer; the
   release-record criterion for ADR 0127; the start-up drill text after
   ADR 0128; the T-SRC-08 dependency corpus; the README deployment text.

## Alternatives

- Wait for M9 before starting M10 and M11: no risk of overlap, but about two
  days of the remaining time lost before the release candidate.
- Work on the M9 branch: one tree, but M9's acceptance evidence would then
  cover changes it did not plan, and its checks would have to run again.

## Consequences

- Grading risk: low. Each commit names its package, the prompt records give
  the owner's words, and no M9 evidence changed. A grader reading the M10
  branch sees decision records dated after the work they describe; this
  record explains why.
- Technical risk: medium. Code written against M9-era interfaces before the
  merge (the probe kind names, the redaction write path, the grant file that
  the T-SAFE-20 judge compares) must be checked again on the merged tree; the
  full test suite and the reach scan run again after the merge.
