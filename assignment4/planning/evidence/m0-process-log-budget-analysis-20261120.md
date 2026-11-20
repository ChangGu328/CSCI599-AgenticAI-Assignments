<!-- Recorded at (UTC): 2026-11-20T08:17:15Z. Analysis by the design-addenda agent in the fix round of pull request 68; the basis of ADR 0027. -->

# Process-Log Budget: Can the T-LOG Checks All Be Met?

- Drafted at (UTC): 2026-11-20, by a model agent (Claude Opus 5.5) working on
  the findings of the pre-merge review of pull request 68. A draft for the
  coordinating agent; not a ledger record.
- Finding: `process-log-budget-infeasible` in `pr68-handout-coverage.json`,
  status contested.
- Read: ADR 0021, ADR 0013 and ADR 0016; rows T-LOG-01, T-LOG-03, T-LOG-04,
  T-LOG-08, T-LOG-10 and T-LOG-11 of `planning/TEST_PLAN.md`; rows LOG-01 to
  LOG-11 and INT-08 of `planning/REQUIREMENTS.md`;
  `planning/evidence/m0-academic-integrity-template-20261120.json`; the
  AI-tool inventory `m0-ai-tool-inventory-20261119.json`; the owner's prompt
  record behind ADR 0021; `planning/IMPLEMENTATION_PLAN.md` Sections 5, 10 and
  11.3; storyboard version 2 in `m0-design-gate-20261119.json`; the
  process-log exemption in `scripts/workflow.py` and its tests at commit
  `ea8100e`; the Git history of `assignment4/`; and the handout
  `Assignment_4_Description.pdf` (pages 7, 9, 10 and the rubric pages 10 to
  13), text extracted with the installed `pdftotext`. Its SHA-256,
  `193df9fd...4612108`, equals the digest in
  `a4-source-inputs-20261119.json`.
- Nothing in the repository was changed.

## 1. Verdict

The finding holds in part.

- Confirmed: ADR 0021's estimate is wrong. Its item 2 plans a narrative of
  about 200 to 215 words and about 85 words for the other four sections. With
  the 23 tokens of the five headings that is 308 to 323 tokens, over the 300
  the same item sets. Read the kindest way, with the 85 including the four
  other headings, a 215-word narrative still gives 304.
- Confirmed: the attribution as the plan describes it cannot fit. Plan
  Section 10 and ADR 0021 item 2 group the entries by package, and T-LOG-11
  gives each entry one path. The planned layout has at least nine packages
  under `src/` (storyboard version 2) before `evals/` and the tests are
  counted. One entry per package costs at least 72 tokens for those nine, and
  the whole log is then at least 303 tokens even with empty verification and
  learned sections.
- Not confirmed as stated: "the process-log checks cannot all be met with the
  planned code layout". Two forms meet every check as written: three entries
  for the top-level code directories (299 tokens), or one entry whose
  description lists every package path (295 tokens for 20 packages). Both need
  terse sections and a narrative held at 200 or 201 tokens, and leave a margin
  of 1 to 5 tokens. No planning file records either form, and the second goes
  over 300 under a counter that splits paths at slashes.
- Severity: major for the consistency of the plan, whose own figures and
  stated attribution form fail its own checks. Small for grading: the rubric
  has no process-log criterion and the only stated penalty is for a missing
  log, as long as the form below is fixed and the counters run before M12.

## 2. What the handout asks, and what it does not

- Deliverable 5 (page 9): one `PROCESS_LOG.md`, "Per Academic Integrity
  template", of 200 to 300 words per team member, covering five items: AI tools
  used, development narrative, AI-generated code attribution, verification
  narrative, and what was learned.
- Hard caps (page 7) and Section 7 (page 10): a missing log costs 10
  percentage points; output of a language model needs no source attribution,
  but its use must be disclosed in the log.
- The rubric (pages 10 to 13) has no criterion for the log.
- The handout sets no floor for the narrative. The 200-word narrative comes
  from the earlier assignments' template (template record,
  `length_rules.template`). The owner chose that template's format (ADR 0021
  item 1). Holding its narrative length together with the handout's limit for
  the whole file is the agent's reconciliation (ADR 0021 item 2; the prompt
  record lists it under "Agent reading, not the owner's words"), which the
  owner may change (ADR 0021 status line).
- ADR 0024, recorded by the coordinator during this round of fixes and not
  yet committed, lists the quoted template among the instructor documents.
  That supports reading the template's narrative length literally (owner
  priority 3), and so keeping the 200-word floor.

## 3. How the checks count

- Rule A, the largest count: whitespace-separated tokens of the whole file,
  headings and Markdown marks included (T-LOG-01). The whole file must stay at
  or under 300 by this rule (T-LOG-01, T-LOG-10).
- Rule B, the smallest count: tokens that hold a letter or digit, in the body
  with heading lines removed (T-LOG-01). The body must reach 200 (T-LOG-01),
  and so must the narrative alone, "under both rules" (T-LOG-10), so rule B
  binds the narrative.
- The five headings of the template record, written as Markdown headings
  (`## 1. AI tools used` and so on), take 5 + 4 + 5 + 4 + 5 = 23 tokens. A
  title heading would add tokens and could count as an extra section under
  T-LOG-10.
- Hence the fixed budget: the bodies of sections 1, 3, 4 and 5 share at most
  300 - 23 - 200 = 77 whitespace tokens, list marks and dashes included. That
  maximum holds only when every narrative token holds a letter or digit; a
  standalone dash or symbol in the narrative counts under rule A and not under
  rule B, and costs one token of the 77. Each narrative token above 200 also
  costs one.

## 4. What the attribution must name

- T-LOG-08: every package that holds a model-written module is named in the
  attribution section, and a module is model-written when a commit that added
  or changed it carries an AI co-author trailer. In the Git history, 15 of the
  15 Assignment 4 work commits carry a Claude co-author trailer; the 16th
  commit touching `assignment4/` is a repository initialization of 2026-09-24
  that added a four-line placeholder README, not a module. Every module will
  therefore count as model-written, and every package must be named.
- T-LOG-11: each entry reads "<path> <long dash> <what was generated> by <a
  model of the inventory with its version>, <what changed>", its path existing
  in the archive. The ledger tool accepts one path token before the dash and
  any printable ASCII after it (`LOG_ATTRIBUTION_LINE` at `ea8100e`), so an
  entry may name further paths in its description. The shortest entry is 8
  tokens: the path, the dash, one word, "by", the three tokens of "Claude Opus
  5.5," and one word. The template's own example is 13.
- The layout: one package per service under `src/` with one package per
  feature inside it (plan Section 5); storyboard version 2 already names nine:
  `src/desk/intake/`, `planning/`, `retrieval/`, `approvals/`, `memory/`,
  `vendor_link/` and `status/`, `src/gate/approvals/` and
  `src/counterparty/personas/`. The archive also holds the application tests
  and `evals/` (ADR 0016 item 2), whose plan names a generator, a harness,
  oracles and an attack suite (plan Section 5).
- T-LOG-04: section 1 names every tool and model of the inventory. Today that
  is Claude Code with Claude Fable 5.2 and Claude Opus 5.5, 9 tokens with a
  list mark; each model added later costs about 3 more.

## 5. Counts

A scratch script built candidate logs: the five headings, a narrative of
exactly 200 tokens that each hold a letter and include one quoted prompt, and
different forms of the other sections. It counted each log by rules A and B,
checked every attribution line against the exemption pattern and against the
T-LOG-11 form, and counted the sentences of the last section. It also gives two
counts a grader might use: the words of the rendered text (heading and list
marks removed, tokens that hold a letter or digit) and the runs of letters and
digits, which is what a counter that splits at slashes, dots and hyphens
returns. Package lists: P9 is the storyboard's nine; P14 adds the four `evals/`
packages and `tests/`; P20 adds six packages that are illustrative, not named
by any plan file.

| Row | Attribution form | Tools, verification, learned (tokens) | Attribution tokens | Rule A, whole file | Rendered words | Letter and digit runs | Result under the checks |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | One entry per package, P9, 8-token entries | 9, 11, 6 | 72 | 321 | 306 | 337 | fail |
| 2 | One entry per package, P9, 8-token entries | 9, 18, 14 | 72 | 336 | 321 | 352 | fail |
| 3 | One entry per package, P9, 14-token entries (about the template's length) | 9, 18, 14 | 126 | 390 | 366 | 397 | fail |
| 4 | One entry listing every package, P14 | 9, 18, 14 | 25 | 289 | 281 | 308 | pass; over 300 by runs |
| 5 | One entry listing every package, P20 | 9, 18, 14 | 31 | 295 | 287 | 324 | pass; over 300 by runs |
| 6 | One entry listing every package, P20 | 11, 33, 29 | 31 | 327 | 319 | 356 | fail |
| 7 | Three top-level entries (`src/`, `evals/`, `tests/`), 12 or 13 tokens each | 9, 18, 14 | 37 | 301 | 289 | 295 | fail by one token |
| 8 | Three top-level entries, tightened to 35 tokens (Section 8) | 9, 18, 14 | 35 | 299 | 287 | 293 | pass |
| 9 | Row 8 with a 201-token narrative | 9, 18, 14 | 35 | 300 | 288 | 294 | pass |
| 10 | Row 8 with one more model in the inventory | 12, 18, 14 | 35 | 302 | 290 | 297 | fail |
| 11 | Owner alternative: narrative 165, three top-level entries, full sections | 11, 33, 29 | 35 | 296 | 284 | 290 | within 300; fails today's narrative floor |
| 12 | Owner alternative: narrative 140, five entries (`src/desk/`, `src/gate/`, `src/counterparty/`, `evals/`, `tests/`), full sections | 11, 33, 29 | 64 | 300 | 284 | 295 | within 300; fails today's narrative floor |

Every attribution line of every row matched both the exemption pattern and the
T-LOG-11 form, and every last section had two sentences.

Bounds that follow:

- One entry per package: 23 + 200 + 8 (the shortest tools line) + 8n +
  verification + learned must be at most 300, so 8n is at most 69 minus the two
  sections. With n = 9, the storyboard's packages alone, 72 exceeds 69: no form
  fits even with both sections empty (303 tokens). With a one-sentence
  verification and two short learned sentences (5 tokens each at the least), n
  is at most 7; with the sections of row 2, n is at most 4 at 8 tokens an
  entry, 3 at 11 and 2 at the template's 13.
- One entry listing the packages: 11 + n tokens, so up to 25 packages fit
  beside the sections of row 2, under rule A only.

## 6. The finding's claims, one by one

- "ADR 0021's own split ... is already at or over 300 once headings count":
  confirmed (Section 1).
- "about 75 whitespace tokens for four sections": confirmed; the exact figure
  is 77 at most (Section 3).
- "T-LOG-08 and T-LOG-11 require one full template-form entry for every
  package": not what the rows say. T-LOG-08 asks that each package be named in
  the attribution section; T-LOG-11 fixes the form of each entry; an entry may
  name further paths after the dash, and the exemption allows it. The plan's
  own wording (Section 10 and ADR 0021 item 2, entries grouped by package),
  read with T-LOG-11's one path per entry, does mean one entry per package,
  and that is infeasible (rows 1 to 3).
- "The checks cannot all be met with the planned code layout": refuted as
  stated; rows 4, 5, 8 and 9 meet every check as written, with terse sections,
  a narrative of 200 or 201 tokens and a form that no planning file records.
- From the grader's seat: a log over 300 words breaks the handout's literal
  length. The listing form goes over 300 under a counter that splits paths
  (rows 4 and 5); the top-level form stays at or under 300 under every count
  computed here (row 8: 299, 293 and 287).

## 7. The smallest consistent change (proposal)

Change 1. Correct ADR 0021's arithmetic. ADR 0021 is immutable, so this is a
new decision record; it is an agent decision inside the reconciliation that
ADR 0021 delegated, and the owner may change it. Proposed wording:

> Correction of the estimate in ADR 0021 item 2 and of its grading-risk
> sentence. The binding rules do not change: the development narrative has at
> least 200 words and the whole file at most 300, both by the two counting
> rules of ADR 0013. Old estimate: a narrative of about 200 to 215 words and
> about 85 words for the other four sections, which totals 308 to 323 once the
> five headings (23 tokens) count. New budget: the narrative is written to 200
> to 202 tokens, each holding a letter or digit; the bodies of sections 1, 3, 4
> and 5 share at most 77 whitespace tokens, list marks and dashes included,
> less every narrative token above 200. Working split: tools 9, attribution
> 35, verification 18, what was learned 14 (76 in all).

Documents: the new record (coordinator); the PROCESS_LOG.md row of plan
Section 10 cites the new budget (docs agent). T-LOG-01 and T-LOG-10 stay as
they are.

Change 2. Fix the unit and the form of the attribution. Two options.

- Option 2b, recommended: one template-form entry per top-level directory of
  the archive that holds model-written code (in the planned layout `src/`,
  `evals/` and `tests/`; `deploy/` or `db/` only if a model-written module
  lands there). The description says what was generated and what changed, and
  may name sub-packages.
  - T-LOG-08 gains its unit: "a package is a top-level directory of the
    archive that holds a module"; its JSON report keeps the per-module list by
    sub-package.
  - T-LOG-11 stays as it is.
  - Plan Section 10: "grouped by package ... the log names them by package"
    becomes "one entry per top-level code directory".
  - The new record supersedes the sentence of ADR 0021 item 2 that groups the
    attribution by package.
  - Is this a weakening? Under the deepest reading of "package" it asks for
    fewer names. It discloses as much: every Assignment 4 commit carries an AI
    co-author trailer, so every module under a named directory is
    model-written by T-LOG-08's own definition, and the per-module list stays
    in the T-LOG-08 report and in the comparison results of T-OBJ-05 to
    T-OBJ-10. T-LOG-08 has not run, so test-plan rule 2 does not apply, but the
    record should still state the old and the new wording. If the coordinator
    counts this as weakening a check, take option 2a or ask the owner.
- Option 2a, no change to any check: keep every package as the unit, and write
  one entry whose description lists every package path. It meets every check
  as written (rows 4 and 5) for up to 25 packages; only plan Section 10's
  wording changes, with an optional sentence in T-LOG-11 that an entry may
  name further paths. Costs: it goes over 300 under a counter that splits paths
  (308 at 14 packages, 324 at 20), and a grader reads one long line of paths.

Change 3, optional (it adds a check and weakens none): a dry run when the M3
skeleton fixes the directories. A skeleton `PROCESS_LOG.md` with a placeholder
narrative of exactly 200 tokens, the real inventory and the M3 directories
passes the counters of T-LOG-01, T-LOG-08, T-LOG-10 and T-LOG-11. It would be
a new row (for example T-LOG-12 at M3) or a line in an existing M3 row, owned
by the docs agent and the coordinator, since it changes the check counts and
the trace.

Owner decision:

- Changes 1 and 2 sit inside the agent decision that ADR 0021 delegated (how
  the template meets the handout's length rule) and need no owner decision;
  owner priority 2 still asks that the owner be told the risks below with the
  recommendation.
- Lowering the narrative floor needs the owner. It changes how the owner's
  chosen template is applied, lowers the threshold of T-LOG-10, and departs
  from a document that ADR 0024 counts among the instructor documents; this
  analysis does not recommend it. Rows 11 and
  12 show what it buys: a 165-word narrative leaves room for full verification
  and learned sections beside three entries; a 140-word narrative for five
  entries, one per service package.

Risks of the recommended path (changes 1 and 2b):

- Grading risk: both length rules are met literally, and the log stays at or
  under 300 under every count computed here. Verification and what was learned
  get one or two short sentences each: each item is covered, thinly. The
  margin is one token, so one more model in the inventory or one more code
  directory in the archive forces a cut elsewhere (row 10).
- Technical risk: low. The counters are already checks; change 3 finds drift
  in M3 instead of M12.

## 8. A skeleton that passes (sizes and forms only)

The narrative, the verification narrative and what was learned are the
owner's words (ADR 0013 item 4); the placeholders below only show sizes. The
entries show the form, not facts: no code exists yet. `<long dash>` stands for
U+2014, which only `PROCESS_LOG.md` may hold. Counted with the real dash and
placeholder text of these sizes, the file is row 8 of Section 5: 299 tokens by
rule A, a narrative of 200 by rule B.

```text
## 1. AI tools used

- Claude Code: Claude Fable 5.2, Claude Opus 5.5

## 2. Development narrative

<the owner's narrative: 200 tokens, each holding a letter or digit, quoting one prompt>

## 3. AI-generated code attribution

- src/ <long dash> three services drafted by Claude Opus 5.5, guards rewritten
- evals/ <long dash> harness drafted by Claude Opus 5.5, oracles rewritten
- tests/ <long dash> tests drafted by Claude Opus 5.5, removal tests added

## 4. Verification narrative

<one sentence of 18 tokens>

## 5. What you learned

<two sentences of 14 tokens in all>
```

## 9. Limits

- The counts come from a scratch script, not from the M12 check script, which
  does not exist yet. Rule B is implemented as T-LOG-01 words it; the rendered
  count is a rough removal of Markdown marks.
- P14 is the storyboard's nine packages, the four `evals/` packages of plan
  Section 5 and `tests/`; six of the P20 packages are illustrative.
- The exemption pattern was copied from `scripts/workflow.py` at `ea8100e`;
  the ledger-code agent may change it in this round of fixes.
- Which counter a grader would use is unknown; the table gives three.
