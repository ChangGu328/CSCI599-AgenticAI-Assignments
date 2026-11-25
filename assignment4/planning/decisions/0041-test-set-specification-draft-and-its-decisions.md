# ADR 0041: The Test-Set Specification Draft of M2 and Its Decisions

- Captured at (UTC): 2026-11-21T03:12:36Z
- Status: accepted. Agent decisions under the owner's instruction to start
  M2; the owner may change any of them by a new version of the
  specification, written under the same restriction, before the first commit
  that adds agent code under `src/` (specification decision P01).
- Milestone: M2.
- Source: [owner starts M2](../prompts/2026-11-20T221118Z-owner-starts-m2.md);
  ADR 0008 item 4; test-plan checks T-GATE-50 and T-GATE-52; the draft
  `planning/evidence/m2-test-set-specification-draft-v4-20261121.md`, its
  drafting record and the check summary
  `planning/evidence/m2-test-set-specification-checks-20261121.json`.

## Context

ADR 0008 item 4 asks for a test-set specification written by an author that
has not seen the agent code. M2 drafts it and records the hash of the draft
in the ledger before any commit adds agent code under `src/` (T-GATE-50). It
is sealed in M9, and after the hash only its A2A-dependent part (Section 10)
may change (T-GATE-52). Every rule outside Section 10 therefore had to be
settled, consistent and implementable in the M2 draft.

Four versions were written. Each came from a fresh model agent whose only
inputs were an export of the planning package at `origin/main` (commit
`02051e5`), the handout, the previous version and its drafting record, and
the findings of the independent checks of that version; the drafting record
of each version lists every input with its SHA-256 and states that no agent
source, spike code or model prompt was read. Each version was checked by
agents that had not written it:

| Version | Checks | Blocking | Major | Outcome |
| --- | --- | --- | --- | --- |
| 1 | one | 1 | 3 | revised |
| 2 | one | 0 | 3 | revised |
| 3 | two (provenance; consistency) | 0 | 2 | revised |
| 4 | two (provenance; consistency) | 0 | 0 | the M2 draft |

The check summary lists every blocking and major finding of each round.

## Decision

1. The M2 draft is version 4, SHA-256
   `b41c70b595cb54e9289265e8b36e7f298d2380e1f8e1e60461f66e15e9dc2292`, with
   its drafting record. One ledger event pins both files, the three earlier
   versions with their drafting records and the check summary; its time is
   the recorded time of the hash for T-GATE-50.
2. The decisions P01 to P56 of the specification's Section 14 are adopted as
   written there, each with its source and its grading and technical risk:
   P01 document control, P02 development set from the same tables, P03
   generator contract, P04 fresh world per seed, P05 world constants and
   currency, P06 price tolerance, P07 the policy states every rule, P08 world
   dates, P09 empty memory at batch start, P10 decision semantics, P11
   exception codes, P12 gold ledger rows, P13 sequence gold, P14 evidence
   needs, P15 needs-revision flag and planner premises, P16 common
   parameters, P17 free text, P18 set-level minima and distractors, P19 three
   tasks per vendor, P20 classes, P21 changed bank details, P22 sequence
   scoring, P23 sequence run structure, P24 seal-seed rules, P25 seed
   register, P26 personas (Variant A), P27 structured artifact (Variant A),
   P28 defects after the hash, P29 pinning the files of the application tree,
   P30 seal record, P31 campaign structure, P32 concurrency, P33
   not-delivered rule, P34 ablation groups and analysis-plan inputs, P35
   sequence kinds, P36 no world change during a vendor wait, P37 near-miss
   pool, P38 ceiling, P39 threshold boundary and bank-detail route, P40
   exception-code definitions and precedence, P41 unit-conversion rule, P42
   contract references and multi-hop construction, P43 round count and
   budgets, P44 freight and tax only where named, P45 rerun sets, P46
   distinctness checks, P47 campaign files in the application tree, P48
   supersession relative to the invoice date, P49 scope of the class-cue
   rule, P50 replaced sections and lines, P51 service lines, P52 record scope
   of the vendor channel, P53 builds in the campaign manifest, P54 governing
   section of a unit-of-measure need, P55 release-candidate re-run, P56
   invoice-date filter, the S-STALE construction and the development checks.
3. On each check round the coordinator decided how the findings were to be
   resolved; the drafting records of versions 2 to 4 list those decisions.
   Among them: every former proposal became a decision (P01 to P39); the seed
   register is a set of seed files, each pinned by its own event, never an
   appended file (P25); the gold payable includes a billable freight or tax
   charge only in the named classes, and gate's ceiling must cover such
   charges (P38, P44); eleven exception codes with one order of precedence
   (P40); the contract reference printed on purchase orders and invoices is
   only the base contract number (P42); supersession is judged on the invoice
   date (P48); the class-cue rule covers task inputs and task-specific records
   only (P49); every rerun set has 120 tasks (P45).
4. A fact the coordinator supplied to the authors, P29, is confirmed against
   `AGENTS.md` (Event ledger and evidence): only a file under
   `planning/evidence/`, `planning/decisions/` or `planning/prompts/` can be
   the evidence of an event. The seal event therefore pins the manifest
   digests held by the seal record, not the files of the application tree.
5. The requirements on the system of the specification's Section 5.6 bind
   the milestones it names: vendor identities keyed by slot (M2, M7); world
   constants and limits that admit every batch (M9, M10); every policy date
   from the world dates (M2, M3); gate's outcome rows and the confirmed bank
   change in the payment transaction (M3, M6); the desk's need rule and the
   retrieval construction (M5); the first plan drawn from the invoice's facts
   and recalled memory (M4); round and revision budgets of at least 3 and 2
   (M4, M5); gate's ceiling covering billable freight and tax (M6). A design
   that cannot meet one is changed, or the specification is revised under P01
   before agent code exists, or under P28 after.
6. The checks that the specification itself defines (DV-1, DV-2 and RC-1)
   are added to `planning/TEST_PLAN.md` by a reviewed edit with a `trace` run
   in the milestone that first runs each; until then the specification is
   their source.

## Alternatives

- The owner drafts the specification: equally blind to the code, but the
  owner's time would sit on the critical path of M2.
- Record the hash of version 1 or 2 and correct it later: every correction
  outside Section 10 would make T-GATE-52 fail as written (P28).
- Keep open proposals until sealing: T-GATE-52 allows only Section 10 to
  change after the hash, so an open proposal could never be settled.

## Consequences

- Grading risk: low for T-GATE-50 and T-GATE-52, whose evidence is the
  ledger event, the drafting records and their input manifests. The authors
  were model agents directed by the coordinator; their independence is from
  the agent code, which none of them saw, not from the people and tools that
  build the system, and the report says so. A grader who reads the check
  summary sees three failed versions and their findings, which supports the
  claim that the specification was tested before it was fixed.
- Technical risk: the requirements of Decision item 5 are fixed for later
  milestones, and the generator must implement version 4 exactly; the
  independent consistency checker of M2 compares the generated sets with the
  specification's rules. A defect found while implementing it before agent
  code exists costs a new version and drafting record (P01); after that it
  needs an owner decision under P28.
