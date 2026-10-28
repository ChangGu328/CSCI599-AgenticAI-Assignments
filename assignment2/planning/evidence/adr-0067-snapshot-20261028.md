# ADR 0067: M9a Verified Review (E1-E23, E42-E44): Context Recovery, Remaining Fixes, and Dispositions

- Captured at (UTC): 2026-10-28T04:17:23.061703+00:00
- Status: agent fixes and dispositions at the coordinator's instruction, before any
  scored call; E43's linkage rule is a coordinator decision. They refine ADR 0061,
  ADR 0064, ADR 0065, and ADR 0066.
- Relevant milestone: M9 (part M9a). Checks T-EVAL-01, T-EVAL-05; T-PKG-04 for E43.
- Source: [coordinator instruction on the verified review](../prompts/2026-10-28T040515Z-coordinator-full-review-e1-e45.md).

## 1. E42 (critical): contexts recovered outside production code

a2-m6 stores sources without text (ADR 0044, `stored_sources`), so on the M6 build
the final state would have given RAGAS empty contexts. Fixed in `src/eval/` only,
so the M6 freeze digest is unaffected:

- `ContextTexts` recovers each chunk's text from the same index by chunk ID (the
  retriever and `get_document` return the stored document as the chunk text), and
  each web result's text from `RecordingTavily`, a subclass of the production
  Tavily client that records each result's text by URL (keyed with `safe_web_url`,
  keeping the longest text per URL as the source registry does). The evaluator
  passes it to `GraphDeps.from_settings`; the API never builds it.
- Texts are joined in order with the final state's source metadata. A state text
  that is present must equal the recovered one.
- Fail closed: a scorable sample with a source whose text is empty or mismatched
  fails and stops the run.
- Tested on the current tree (recovered texts equal the stored documents and the
  state's texts) and on an uncommitted scratch merge with `a2/m6-state-acceptance`
  (0dde29a): state texts 0 of 5, recovered 5 of 5, every M9 test passing
  (`planning/evidence/m9a-e42-scratch-merge-check-20261028.json`). Three failing
  tests in that merge belong to M6's own `test_ui_doubles_harness.py` and fail on
  M6 alone too.
- The comparison count is derived from the pre-registered files instead of the
  pinned 120 (M6 adds GT-16 to GT-18).
- This refines ADR 0061 Section 2 (contexts are the recovered texts of the state's
  sources, not the state's own text field); `docs/evaluation.md` 1.2 says so.

## 2. Dispositions

| ID | Finding | Disposition |
| --- | --- | --- |
| E1, E12 | Untyped judge projections; no mid-pass stop; `passed` ignored the cap | Fixed in ADR 0065 (typed and context-scaled projections, live guard, `within_cap` in `passed`, stop when a settle crosses the limit) |
| E2, E21 | Self-judging fixed per configuration | Fixed in ADR 0065 (per-sample writer, cross-provider headline, self-judged lists) |
| E3 | Outage text scored | Fixed in ADR 0065; fallback and partial IDs listed |
| E4 | Refusal flag on cited partial answers | Fixed in ADR 0065 |
| E5 | Model-written Notes truncated | Fixed in ADR 0065 (only the last Notes, only for partial or fallback status) |
| E6 | Refused passes reported as NaN | Fixed in ADR 0065 (`not_scored_ids`) |
| E7, E22 | Stated judge concurrency wrong | Numbers corrected in ADR 0065; here `JUDGE_PASSES_PER_PROVIDER` is lowered to 1, so a provider sees at most six judge calls, a sequential run's peak |
| E8 | Embedding tokens double-counted | Fixed in ADR 0065 (per-pass embedders) |
| E9 | Summed-usage pricing | Fixed in ADR 0065 (per-call pricing) |
| E10 | Comparison table showed means only | Fixed: each cell shows the mean, n of the questions, and the conservative mean |
| E11 | Parallel turns could overrun the cap together | Fixed in ADR 0065 (shared live guard after every routed call); here a parallel-mode test with costly doubles checks that spending stays within the limit plus one call per configuration |
| E13 | Records written only at the end | Progress file in ADR 0066; here a write probe of both output folders before any paid call, and a failed report naming the progress file if the run raises or is interrupted |
| E14 | Systematic non-infrastructure judge failure | Refuted by both verifiers; no change. A NaN-only metric shows `n = 0` and a conservative mean of 0, and infrastructure failures already stop the run |
| E15 | Judge load could rate-limit forced turns | Fixed: one pass per judge provider at a time, and a graph call that fails with `rate_limit` stops the run |
| E16 | Tavily "upper estimate" was not a bound | Fixed: renamed a typical estimate with a note; calls are counted per tool in the report. Credit accounting by depth stays with M9b's cost analysis |
| E17 | Plan labels | One verifier refuted; the label now says hand estimates at the src/llm/pricing.py rates |
| E18 | `--max-usd` accepted nan and inf | Fixed: a non-finite or non-positive cap is refused |
| E19 | Overlap matcher blind to whole-PEP and m4 labels | Fixed matcher; round 3 reviewed (`planning/evidence/m9a-ragas-overlap-review-round3-20261028.json`): R01 and R19 distinct; R20 the same information need as the m4 PEP 701 query and dev R26 (round-1 verdict revised). Replacing R20 needs an author round on the owner's Claude Code account; approval was requested, and the set stays frozen until then |
| E20 | Six references written without reading their sections | Not editable; this session's review found all six supported (`planning/evidence/m9a-reference-support-review-20261028.json`); README and docs say so. Future sets add a reference-support review to the pre-registered checks |
| E23 | Docs overstated isolation and the sample record | Fixed wording |
| E42 | Empty contexts on the M6 build | Fixed (Section 1) |
| E43 | Evidence linkage | Implemented as decided: `source_digests` links on `src/` minus `src/eval/`, `static/`, `main.py`, `uv.lock`, `requirements.txt`, and `data/corpus/`; aligned with `scripts/package_source.py` when both merge |
| E44 | Index neither checked nor recorded | Fixed: the free `verify_index` check runs before any paid call and a failure refuses the run; the index manifest fields are recorded in the report header; a corpus tool failure stops the run. Shipping the scored index or recording its manifest in the release manifest is an M7 and M10 item |

## Consequences and risks

- Lowering the judge gate lengthens the run to about 60 to 90 minutes in parallel;
  the battery estimate before the run uses 90 minutes.
- A transient rate limit on any graph call now stops the run; that trades a possible
  early stop for not scoring load-damaged answers.
- R20's disposition waits for the approval decision; if it is replaced, the new set
  gets a new file name, validation, and freeze record before the run.
