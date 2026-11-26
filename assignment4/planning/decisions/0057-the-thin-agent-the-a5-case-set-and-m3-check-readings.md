# ADR 0057: The Thin Agent, the A-5 Case Set and Readings of Four M3 Checks

- Captured at (UTC): 2026-11-25T09:39:07Z
- Status: accepted. Item 2 is the owner's decision (prompt record
  2026-11-25T08:31:05Z), item 7 rests on the owner's approval of the download
  (same record); items 1, 3 to 6 and 8 to 10 are agent decisions under the owner's
  instruction to carry M3 to its acceptance (prompt record
  2026-11-25T03:04:31Z). The owner may change any item.
- Milestone: M3 (spike A-5 and A-9; checks T-GATE-51, T-EVAL-11, T-GATE-12,
  T-GATE-36 to T-GATE-40, T-GATE-33, T-DEP-03 and T-OBJ-12).
- Source: [owner's decisions](../prompts/2026-11-25T083105Z-owner-sets-the-a5-case-set-and-approves-the-template-corpus.md);
  [owner's instruction](../prompts/2026-11-25T030431Z-owner-asks-to-carry-m3-to-acceptance.md);
  ADR 0017 items 3 and 6, ADR 0054, ADR 0055 items 6 and 7, ADR 0056.

## Context

The thin agent of plan row A-5 was built and reviewed; the A-5 case set that
the generator flags leaves out one of the five classes the gate names; and the
failure drills and the live checks met four places where a check's wording and
the skeleton's behaviour had to be settled.

## Decision

1. The thin agent (`desk.agent`, case wiring `agent`). One planner call writes a
   typed plan from the fixed step vocabulary, its input built only by the
   closed-type allowlist; the ledger steps run in code through the tool
   policy; the fetch-terms step makes one-shot retrieval over the vendor's
   documents in force on the invoice date, chosen by need and heading, and one
   clause-reader call with structured output and no tools, whose sections are
   marked as untrusted evidence; code validates every statement against the
   section picked for its own need and requires every amount, rate, day count
   and quantity to be written in that section; code builds and verifies every
   citation (verbatim span, version hash, the stored section written in the
   hashed text, registered and in force on the invoice date) and computes the
   decision. The terms live only within a run segment; a segment without read
   terms revises the plan to fetch them again. A case that cannot proceed parks
   at once with its reason (evidence_gap, dependency_unavailable,
   trace_unavailable, tool_denied, budget_exhausted) without spending
   revisions; the per-case model-call, token and tool-call budgets count the
   case's telemetry rows, so they hold across segments. An independent review
   found nine defects before commit (decisions on unverified terms, reader
   statements not tied to their need, a second reader call after a resume,
   integrity of the section text, park reasons, swallowed exceptions, unmetered
   budgets, coercing validation, a lost superseding-amendment code); each is
   fixed with a regression test.
2. The A-5 case set (owner). The cases the generator flags for A-5 and every
   case of the superseding-amendment class C05, which the flag leaves out
   because the specification makes all of them multi-hop: 34 development cases
   of the five classes of T-EVAL-11, chosen from the gold alone
   (`evals/harness/score.py`, `--case-set a5`). The baseline and the thin agent
   run the same set once each, with the layout reader of the test wiring, so
   the comparison measures decisions rather than invoice reading.
3. Derived dependencies on the health endpoint (T-GATE-36). When one
   dependency is broken, a dependency that needs it (the database needs its
   password secret; the trace store needs the database) may report degraded
   only when its reason names the broken one as the cause; every other
   dependency reports ok. The drill checks exactly this rule.
4. Refusal without a session (T-GATE-40). Every protected route answers 401 to
   a request without a session: a page with a link to the sign-in form when
   the request accepts HTML, a JSON error otherwise. `/login` and `/health`
   stay open. A redirect to the sign-in form is no longer the refusal.
5. The commit on the pages and health endpoints (T-GATE-33). The deploy reads
   the commit of the checkout and gives it to every service as
   `A4_BUILD_COMMIT` when the assignment tree equals that commit; the services
   show it beside the build id (a digest of the staged image content) and the
   image digest. A deploy from a changed tree or without Git shows no commit,
   and its record says so.
6. Run segments, resumes and the tick (plan row A-9). Every segment holds a
   per-case advisory lock on its own database session and writes every
   state-changing row on that session, so a segment that lost its case stops
   at its next write and only the run holding the case can finalize it or
   insert its approval request. Desk's tick takes up cases parked
   dependency_unavailable (read again from the stored upload) and orphaned
   cases (open with the lock free, continued from the last checkpoint), each
   once per tick; cases whose lock is held are left out of the candidate list,
   the fewest failed pickups go first, and after 5 pickups without progress a
   case parks budget_exhausted for a person. A case started again keeps only
   its plans: every other state key is set explicitly and the next plan takes
   the number after the highest earlier version, so a decided approval
   request is never reused. A resume answers "already applied" without
   running anything unless its request is the one the case's interrupt waits
   on, and a decision routes the case only when it belongs to that request.
   A failure after the case row exists answers with the case id and lets the
   tick continue it, so the clerk does not upload again.
7. The template corpus of T-OBJ-12. The pinned corpus holds the starter and
   server modules of the six repositories the owner approved (the A2A samples'
   host agents and remote-agent starters, the A2A test kit's Python SUT and
   its generated-server template, the plan-and-execute and agentic RAG
   tutorials of LangGraph as code extracts of their notebooks, the
   agents-from-scratch email assistant, the Gemini full-stack quickstart
   backend and the LlamaIndex invoice template) and the installed framework
   wrappers (the A2A SDK server modules and LangGraph's prebuilt agents), 95
   templates by SHA-256 in `planning/evidence/m3-template-corpus-20261125.json`;
   the files stay in the build cache. The A2A purchasing concierge named in
   the design-gate record lives in none of the six repositories and is not in
   the corpus; the other RAG tutorials were not fetched because the approval
   named two.
8. Deadlines. One model call, all its attempts and fallbacks together, has a
   total deadline of 120 s, and one run segment (intake, resume or pickup) has
   240 s for all its model calls together, against Cloud Run's 300 s request
   timeout; gate's delivery of a resume is cut at 10 s of wall-clock time and
   its tick at a 20 s budget. A hung provider or peer degrades like a refusing
   one (plan Section 5, failure handling). The provider SDK's own timeouts
   bound connecting and waiting for a reply; a call is not abandoned
   mid-reply, because an abandoned attempt could be billed with no meter row.
9. A started model call is recorded (T-GATE-12, T-EVAL-06). Each attempt writes
   a trace event of the new kind `model_call_started` before it leaves, and
   `telemetry.model_calls` keeps one row per finished attempt, so the k model
   calls of a run still give exactly k model-call records while a call cut by
   a shutdown still counts against the per-case budget, which counts started
   calls. The trace event schema changes accordingly; the fixed schema files
   and their digests are regenerated by `scripts/fixed_schemas.py`. The
   intake reader's calls carry the case's id, chosen before the read.
10. The duplicate-payment key stays desk's to fill, never to change. desk_rw
   may set `cases.cases.vendor_id` and `vendor_invoice_number` only from NULL
   (a BEFORE UPDATE trigger owned by migrator refuses any other change with
   SQLSTATE 42501), because gate copies the invoice number into
   `erp.payments`, whose unique key prevents a duplicate payment.

## Alternatives

- All 50 development cases of the five classes for A-5: the most literal set;
  the thin agent reaches 64 percent on the development runs, below the 70
  percent bar, and the owner chose item 2.
- Keeping a redirect to the sign-in form as the refusal and defining it in a
  record: kinder to a browser, but T-GATE-40 states 401 or 403.
- Baking the commit into the images: the build id would no longer be a digest
  of the image content alone, and an unchanged image would be rebuilt for every
  commit.

## Consequences

- Grading risk: medium for item 2, low for the rest. On the development runs
  the thin agent reaches 26 of 34 and the baseline 3 of 34; the margin over 70
  percent is about two cases, and the run of record on Docker Compose decides.
  The thin agent's plans are mostly one sequence (110 of 120 first plans),
  which M4's diversity gate will not accept; that is M4's work.
- Technical risk: low to medium. Item 6 adds a lease and a pickup path that
  every later milestone's graph changes must keep; item 4 changes what a
  browser sees when signed out; items 9 and 10 change the schema (a trace
  event kind, a column for failed pickups, a trigger), so the deployed
  database takes the migration again.
- Follow-up: the redeploy with the agent wiring; the owner's live checks; the
  drills rerun on the final images. An independent review of the drill fixes
  found two resume defects and the widened grant before commit; items 6, 9
  and 10 carry their fixes, each with a regression test.
