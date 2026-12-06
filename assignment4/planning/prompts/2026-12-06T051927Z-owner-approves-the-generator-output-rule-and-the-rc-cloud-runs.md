# The Owner Approves the Generator-Output Rule and the Release-Candidate Cloud Runs

- Captured at (UTC): 2026-12-06T05:19:27Z
- Source: project owner, answers chosen in this M10 session on two questions
  the agent asked in Chinese.
- Capture mode: faithful English translation of the questions and of the
  options the owner chose.
- Capture note: the answers arrived shortly before this clock reading.
- Milestone: M10 (checks T-SRC-08, T-GATE-54, T-GATE-41, T-GATE-42, T-DEP-04,
  T-DEP-05, T-DEP-06, T-DEP-07; the release candidate).
- Authority: explicit owner decision. The reading below is the agent's
  interpretation.
- Working branch: `a4/m10-release-candidate`.

## Context given with the questions

A dry run of T-SRC-08 on f2b45359 with the full dependency corpus passed the
dependency, recorded-source and coverage criteria and failed the point-of-use
criterion on two generated schema files only: src/desk/schemas/case_state.schema.json
and src/servicekit/schemas/trace_event.schema.json share 76 runs of 6 or 7
normalized lines (lines such as a null type and a null default) with the JSON
samples of pydantic's docs page docs/concepts/json_schema.md. Both files are
written by pydantic's schema generator through scripts/fixed_schemas.py, and
tests/test_app_graph.py checks that the committed files equal its output. JSON
holds no comment line.

## Translated request

Question 1, the option chosen: "Generator-output rule (recommended): the check
gains one rule: a generated file listed in module_compare.GENERATED_SCHEMAS,
whose generator test exists, counts as pydantic output where it matches
pydantic's own docs. Each run stays listed in the report, marked as generator
output, and an ADR explains why. Grading risk low to medium: a grader may read
it as an exemption, but it is narrow and documented. Technical risk low."

The options not chosen: leave the criterion failing and explain it in a
decision record; or drop pydantic's JSON-sample pages from the corpus.

Question 2, as asked: once the helpers finish (the O3 harness imports and the
structured JSON logs) and the full test suite passes, may the agent run, in
order: (1) the pre-release-candidate deployment from a clean checkout (Cloud
Build builds the images, the Monitoring API is enabled, the cloud database is
rebuilt: every row deleted, the instance kept; then the migration job and the
three services); (2) the development-set dress rehearsal T-GATE-54 (120
development tasks with model calls, about 0.3 to 0.6 USD at list price, a
worst-case budget of about 3.4 USD); (3) fixes, then the release-candidate cut
and its deployment; (4) the drills: the T-DEP-04 public-access toggle, the
T-DEP-05 idle scale-in, the T-DEP-07 redeploy, the cold start and the Cloud Run
start-up half of T-GATE-42; (5) local Docker runs under a private project name
only: the free ATK-03 plant-only smoke run, the Compose half of T-GATE-42 and
the T-DEP-06 restart drill. No minimum instance; Cloud Build and Cloud Run are
billed per use.

The option chosen: "Approve all, cap 5 USD (recommended): steps 1 to 5 in
order. Model spend is capped at 5 USD list; if the projection goes over, the
agent stops and asks again. Before the uptime check is created the owner still
gives the numeric id of the email notification channel (O6)."

## Agent interpretation

- T-SRC-08: scripts/attribution_tree.py gains the generator-output rule for the
  files of module_compare.GENERATED_SCHEMAS only, when the generator test
  (tests/test_app_graph.py, scripts/fixed_schemas.py) exists and the template
  belongs to the generating dependency (pydantic). Every such run stays in the
  report, marked. A decision record in the M10 block explains the reading.
- Cloud, Docker and paid steps 1 to 5 are approved in that order, after the
  helpers' work is reviewed and committed and the full suite passes. The model
  spend of all of them together stays within 5 USD at list price; the agent
  projects it before each paid batch and stops and asks when the projection
  would pass the cap.
- Still needed from the owner before the uptime check and alert policy are
  created: the numeric id of the email notification channel, given at run time
  and never recorded.
- Docker runs use a private Compose project name of M10 only, after read-only
  checks of the running projects, ports and disk.
- Not part of this reply: a push to main, a pull request, a merge, a tag pushed
  to origin, a minimum instance, a change to the lock or to pyproject.toml, any
  download, or any sealed-set run.
