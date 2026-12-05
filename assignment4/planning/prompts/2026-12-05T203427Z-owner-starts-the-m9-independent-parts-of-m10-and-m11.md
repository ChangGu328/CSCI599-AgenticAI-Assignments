# The Owner Starts the M9-Independent Parts of M10 and M11

- Captured at (UTC): 2026-12-05T20:34:27Z
- Source: project owner, a typed message in the coordinating session of
  Assignment 4, passed to this M10 session in its task brief.
- Capture mode: faithful English translation from Chinese.
- Capture note: the message arrived earlier on 2026-12-05 in the coordinating
  session; its exact time is not known to this session. The brief asks that it
  be recorded and not asked again.
- Milestone: M10 and M11 (preparation only), while M9 is open on its own
  branch.
- Authority: explicit owner instruction; the scope reading below is the agent's
  interpretation.
- Working branch: `a4/m10-release-candidate`, cut from `origin/main` at
  `619a06b0`.

## Translated request

"You may start, at the same time, the parts of M10 and M11 that do not depend on
earlier milestones. Note: start first with the parts that affect nothing else,
do not duplicate or redo work, and make sure that once a later milestone starts
it does not affect the work of the milestones before it."

## Agent interpretation

- Two sessions start now: one for M10 (branch `a4/m10-release-candidate`) and
  one for M11 (branch `a4/m11-sealed-evaluation`). M9 stays first. Nothing these
  sessions do changes a file that M9 changes or imports, a resource M9 uses, or
  M9's evidence. M9's working tree, its branch and its helper branches are not
  touched.
- "Parts that affect nothing else" first: new files only, outside `src/`, `db/`
  and `deploy/` (tooling that runs on or after the release candidate lives under
  `evals/release/` or `scripts/`, because check T-GATE-56 flags every commit
  after the release-candidate tag that changes those three directories). Edits
  to existing files that M9 does not touch come second, and only deploy
  mechanics that must be final before the release-candidate tag go into
  `deploy/`.
- "Do not duplicate or redo work": existing detectors, flows and helpers are
  imported, not rewritten; M2's demo seed is the M10 demo seed; the exporter of
  state snapshots stays the one module that already exists.
- "Do not affect the earlier milestones": no edit of the files M9 changes or
  imports (among them `planning/README.md`, `README.md`, the milestone list, the
  status page, the plans, the register, the test plan, `src/`, `db/`,
  `deploy/drills.py` and `deploy/headless.py`) before M9 is merged into the
  branch; no milestone event and no decision record before then, because a
  decision record needs a row in the decision index that M9 also edits. The
  merge records of pull requests 86 and 87 are held by M9's branch and are not
  recorded again here.
- Commits stage named paths only and are gated on the exit status of the staged
  check and of the pinned staged secret scan, because the push gate scans every
  local branch, so a finding on an M10 or M11 commit would also block M9.
- Decision numbers are split by block (a note event records the blocks): M9 up
  to 0150, M10 0151 to 0180, M11 0181 to 0210.

Not granted: a push (also of a branch only), a pull request, a merge, a tag, a
paid model call, a cloud action or any gcloud command, any Docker use, a
download, a change to the lock or to `pyproject.toml`, an edit of the milestone
list, the test plan or the shared types, a milestone event, a decision record,
and any read of the sealed data.
