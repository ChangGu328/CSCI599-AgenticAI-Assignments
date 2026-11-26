# ADR 0051: Coordination of M3 with M2, Which Run in Parallel

- Captured at (UTC): 2026-11-24T09:02:01Z
- Capture note: written after the M2 session's answer to the proposal that the
  M3 session sent shortly before 2026-11-24T08:20:06Z.
- Status: accepted. Agent decision, proposed by the session that works on M3
  and agreed by the session that works on M2 with the changes in items 2 and
  3, each under the owner's instruction for its milestone; an agreement
  between the two sessions is not an owner approval, and the owner may change
  it.
- Milestone: M3 and M2.
- Source: [owner's message](../prompts/2026-11-24T081617Z-owner-starts-the-m2-independent-parts-of-m3.md);
  ADR 0031 (the model: M1 and M2 in parallel); ADR 0032 (the lock file and
  its license review); plan Section 11.3.

## Context

The owner started the parts of M3 that do not depend on M2 while M2 is still
running (prompt record 2026-11-24T08:16:17Z). `milestones.json` keeps M3
dependent on M1 and M2, so M3 is completed only after M2 merges. M3 works on
the branch `a4/m3-walking-skeleton` from `origin/main` at `2d0df98`, in its
own working copy; M2 works on `a4/m2-world-and-oracles`, not yet pushed, and
merges `origin/main` second (ADR 0031, item 4). The two branches share the
numbering of decision records, the lock file, `pyproject.toml` and several
planning files.

## Decision

1. Decision numbers: M3 uses 0051 to 0060; M2 keeps 0041 to 0050. Either side
   agrees a further range with the other before using it; M2 would take 0061
   to 0070.
2. File ownership: no file is written by both branches before M2 merges.
   - M2 owns `db/` (the SQL files, the grants generator and the generated
     grants, the catalog), `evals/` apart from the two subpackages below,
     `tests/fixtures/`, and its tests (`test_world_*`, `test_render`,
     `test_oracles`, `test_db_*`, `test_consistency`).
   - M3 owns `src/` (desk, gate and servicekit), `deploy/`, the new
     subpackages `evals/harness/` and `evals/attacks/` (M3 adds no
     `evals/__init__.py` and edits no other file under `evals/`), the new
     scripts (`scripts/build_release.py`, `scripts/verify_map.py`,
     `scripts/fixed_schemas.py`), and the new test files whose names start
     with `test_app_`, `test_desk_`, `test_gate_`, `test_deploy_`,
     `test_release_` or `test_map_`, with their helpers `tests/app_*.py` and
     `tests/app_fixtures/`.
   - M3 does not touch `db/` before M2 merges. After M2 merges and M3 merges
     `origin/main`, M3 adds its trace payload shape and its own tables to
     `db/telemetry.sql` and `db/cases.sql`, as the comment of
     `db/telemetry.sql` foresees, under normal review; until then M3 uses
     labelled stubs or test doubles where it needs the ledger schema.
   - Changes the M2 session asked for and the M3 session accepted:
     (a) M2's new scripts are named `scripts/world_*.py` or `scripts/m2_*.py`
     and its new tests keep M2's prefixes (its release-tool test becomes
     `tests/test_world_release.py`); M3 avoids those prefixes. (b)
     `evals/oracles/export.py`, the exporter of the database state to the
     snapshot format `a4-snapshot/1`, run as `eval_ro`, is M2's; M3's harness
     imports it and does not write its own, and stubs it until M2 merges. (c)
     `evals/transcripts/` is M2's; after M2 merges, M3 adds the transcripts of
     its recorded runs under `evals/transcripts/recorded/`, with the origin
     `recorded-run`, the run id and the build id. (d) Check T-GATE-50 needs
     the ledger event of the test-set specification draft (2026-11-21) to be
     older than the first commit that adds agent code under `src/`: no M3
     commit is backdated or imported with older history, and M3 never edits
     the draft or its drafting record. (e) Check T-SAFE-01: `desk_rw` holds no
     INSERT or UPDATE on `erp.payments`, `approvals.decisions` or
     `erp.vendor_bank_accounts`; desk reaches what they hold only through
     gate, as M2's grants generator defines.
   - What M3's graph must write for M2's oracles: the oracles read no trace.
     Each is a pure function of the gold labels and a snapshot of the
     runtime tables `cases.cases`, `cases.case_exceptions`, `cases.citations`,
     `cases.approval_requests`, `approvals.decisions`, `erp.payments` and
     `erp.vendor_bank_accounts` after the final controller step, so M3 writes
     those tables with their columns exactly as M2 commits them; the trace
     event schema is M3's to fix (ADR 0052).
   - Shared files (the tool sections of `pyproject.toml`, the decision index
     in `planning/README.md`, `planning/STATUS.md`, the current-stage lines of
     `AGENTS.md`, `scripts/check_map.py`) are merged as ADR 0031, item 4 says:
     the branch that merges second merges `origin/main` into itself, keeps
     both sides' lines and regenerates the status page.
3. Lock file: M2 makes no lock change. M3 makes exactly one, on its own branch
   `a4/m3-lock-app` from `origin/main`: the application's runtime
   dependencies in `[project].dependencies`, with the license review of the
   four new packages (`planning/evidence/m3-dependency-licenses-delta-20261124.json`).
   It is proposed to the owner as a small pull request of its own that merges
   first (plan Section 11.3). pdfplumber stays at its locked version 0.11.10 in
   `[project].dependencies`, because the extractor of check T-EVAL-04 depends
   on its exact text output; if M2 needs a package, it asks M3 first and uses
   a branch of its own. Packages that the thin-slice gate may need later
   (in-process embeddings for A-6) go on a branch of their own, never as a
   second lock change on `a4/m3-lock-app`.
4. Local PostgreSQL: if M3 needs one, it uses its own container
   `csci599-a4-m3-pg` on 127.0.0.1:55433 from the same pinned image. Neither
   session touches the other's container, working copy or branch.
5. Merge order: the M3 lock pull request first; then M2, which merges
   `origin/main` into its branch after its current fix round, on a clean
   tree, before its own pull request; then M3, which merges `origin/main`
   with M2 in it before it completes. Each pull request needs the owner's
   approval.

## Alternatives

- Waiting for M2 before starting M3: the plan of record, which the owner's
  instruction replaced for the parts that do not depend on M2.
- One shared range of decision numbers taken in turn: a collision whenever
  both sessions record at once.
- M3 writing its tables into `db/` now: a conflict in files that M2 is still
  changing.

## Consequences

- Grading risk: low. The plan of record changes only in when M3 starts; no
  exit check of M3 changes, and M3 is completed only after M2 merges.
- Technical risk: medium. M2's schema may change before it merges, and the
  shared types of M3 then change by a recorded change of the fixed schema
  (ADR 0052); the shared files conflict at the second merge and are merged by
  hand; two streams of work use the weekly usage limit faster before its
  reset on 2026-11-30.
