# ADR 0154: The Dependency Corpus and Generator Output for T-SRC-08

- Captured at (UTC): 2026-12-06T05:25:37Z
- Status: accepted; the owner allowed the downloads and chose the
  generator-output rule, the agent built the corpus and wrote the rule.
- Milestone: M10 (check T-SRC-08).
- Source: [the corpus download](../prompts/2026-12-06T012856Z-owner-chooses-the-narrow-redaction-mirror-and-allows-the-corpus-download.md);
  [the upstream docs download](../prompts/2026-12-06T021731Z-owner-allows-the-upstream-docs-download-for-t-src-08.md);
  [the generator-output rule](../prompts/2026-12-06T051927Z-owner-approves-the-generator-output-rule-and-the-rc-cloud-runs.md);
  [ADR 0152](0152-the-owners-release-candidate-choices.md) item 7;
  planning/evidence/m10-dependency-corpus-20261206.json and its derive
  script planning/evidence/m10-dependency-corpus-derive-20261206.py.txt.

## Context

T-SRC-08 compares every module of the release-candidate tree with "the docs
code and examples of each direct dependency at its locked version" and each
ledger-recorded source, and requires an attribution line at the point of use
for every shared run of 6 or more normalized lines. scripts/attribution_tree.py
does the comparison. Before this record no corpus held any direct dependency.

A first dry run with the 23 locked distributions found that 15 of them ship
no examples, while their upstream repositories publish docs code and
examples; three a2a-sdk sources that the M7 consulted-code list records were
in no corpus. A dry run with the full corpus then found 76 shared runs, all
in the two schema files that pydantic writes for the project
(src/desk/schemas/case_state.schema.json and
src/servicekit/schemas/trace_event.schema.json) against the JSON samples of
pydantic's docs page docs/concepts/json_schema.md: lines such as a null type
and a null default. scripts/fixed_schemas.py writes both files from
`TypeAdapter.json_schema`, and tests/test_app_graph.py fails when the
committed files differ from its output. JSON holds no comment line, so no
attribution line can stand at the point of use.

## Decision

1. The dependency corpus (planning/evidence/m10-dependency-corpus-20261206.json,
   schema a4-template-corpus/1) holds 1099 templates and names all 23 direct
   dependencies as pinned:
   - the example and docs files that each locked distribution ships (each
     distribution checked against its uv.lock SHA-256);
   - 298 docs and example files from the upstream repositories of 15
     dependencies, at the commit that the locked version's tag names, each
     checked against its git blob hash; each template's source is the raw
     URL at that commit, so an attribution line can name it;
   - the code blocks of every docs page (Markdown, reStructuredText, text,
     notebooks, PKG-INFO), extracted into one file per page beside its pinned
     origin, so that code inside prose is compared as code; for
     langgraph-checkpoint-postgres, which publishes no docs directory, this
     is the code of its README;
   - the 14 a2a-sdk modules of the M7 consulted-code list.
   The files stay outside the repository; the manifest pins each by SHA-256.
   The nine corpus manifests of earlier milestones are passed with it, their
   template files copied by digest into the same folder, because their old
   roots live in the build folders of other worktrees.
2. Generator output. A run in a file of `GENERATOR_OUTPUT`
   (scripts/attribution_tree.py: the two pydantic schema files above, a subset
   of module_compare.GENERATED_SCHEMAS) passes as generator output only when
   the template belongs to the generating dependency (pydantic) in the corpus,
   the generator script and its equality test are in the tree and name each
   other and the file, and the module that builds the schema calls pydantic's
   schema generator. Each such run stays in the report with generator_output
   set, and the criterion counts them apart (generator_output_runs). A run in
   any other file, including a copy of a generated file, is judged as before.
3. The record of the check is the tool's report on the release-candidate tree
   with this corpus; dry runs are not evidence.

## Alternatives

- Leave the criterion failing and explain the 76 runs in this record: the
  check's own JSON would show a failure.
- Drop pydantic's JSON-sample pages from the corpus: the check asks for each
  dependency's docs, and shrinking the corpus to pass would be the wrong
  direction.
- Compare against the distributions only: 15 dependencies would be "none
  published", which their repositories show to be untrue.

## Consequences

- Grading risk: low to medium. A grader may read rule 2 as an exemption; it is
  limited to two named files whose generator is checked, each run stays in the
  report, and the owner chose it. The corpus is larger than the check needs,
  which makes the comparison stricter, not weaker.
- Technical risk: low. Code-block extraction is heuristic (fenced blocks,
  literal and code directives, doctest prompts, notebook code cells); a block
  it misses is still compared through the raw page. The corpus folder must be
  kept until the release-candidate run is recorded.
