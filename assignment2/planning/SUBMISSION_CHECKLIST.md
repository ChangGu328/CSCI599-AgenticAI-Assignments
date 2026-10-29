# Brightspace Submission Checklist (M10)

- Status: final (M10 complete; the docs fix round after T-AUDIT-01 on branch
  `a2/m10-final-docs`). It maps the six items of handout Section 5 to what is uploaded
  and to the checks that passed first. First written as a preparation draft (ADR 0070).
- Who acts: the owner uploads. When and how to submit is the owner's decision
  (ADR 0004); on 2026-10-27T23:45:48Z the owner chose to decide the timing closer to
  the due time ([decision record](prompts/2026-10-27T234548Z-rubric-audit-decisions.md),
  question 3). No agent uploads anything.
- Submission timing (decided): on 2026-10-28T05:23:47Z the owner chose to use a grace
  day and submit after everything is complete, including M10's packaging and release
  manifest; there is no snapshot submission at the recorded due time
  ([decision record](prompts/2026-10-28T052347Z-submission-timing-grace-day.md)). The
  owner does the Brightspace submission and the grace-day use personally, and confirms
  that a grace day is available. The decision changes no scope or check (ADR 0004).
- Recorded due time: 2026-10-27 23:59, assumed US Pacific (2026-10-28T06:59Z; ADR
  0003, D9). It is recorded only and changes no scope or check.

## 1. The six handout items

| # | Handout Section 5 item | What goes to Brightspace | Where it comes from | Ready when | State at the final ZIP (Z = the final packaging commit on `a2/m10-final-zip`, after the RAGAS rerun) |
| --- | --- | --- | --- | --- | --- |
| 1 | Live deployment URL, public, answers arbitrary reasonable queries | The Cloud Run URL, in the submission text | `README.md` "Live URL" line; `deploy.sh` output (M8) | M8 complete: T-DEP-01, T-DEP-02, T-LIVE-01 to T-LIVE-09, GT-01 to GT-15 live, the live held-out suite; T-LIVE-01 again on the day of submission | Deployed: <https://csci599-a2-ir4mkrsy5a-wl.a.run.app>, revision `csci599-a2-00004-czm` (label `source_commit=8016915465f9`, image `sha256:4bed118e...`, read 22:29:23Z), one instance warm through grading, an uptime check on `/health` (ADR 0074). Release-day T-LIVE-01 ran once at 22:32Z (one RAG turn, USD 0.0224): health 200 and status ok, page loads, RAG answer with 2 citations; the tool's own verdict is false only on criteria that need turns outside the approved scope, and T-UI-06 `tokens_spread` failed (0.401 s against 0.5 s) (`planning/evidence/m10-release-day-t-live-01-20261028.json`) |
| 2 | Source code ZIP without `.env`, generated index, or secrets; with pinned `requirements.txt` and placeholder `.env.example` | The ZIP built from the final commit Z (the accepted commit C, or a later one with the same production files) | `python3 scripts/package_source.py build --commit <Z> --final` | T-PKG-01, T-PKG-02 and T-PKG-05 (`verify --manifest --gitleaks both`), T-PKG-03 (`reproduce`), and T-PKG-04 (`compare` with the accepted commit) pass on that exact ZIP; release manifest saved as evidence | The ZIP built from Z, the commit on `a2/m10-final-zip` that holds this row: its name is `csci599-assignment2-source-<first 12 hex of Z>.zip`, and Z, its SHA-256, the T-PKG results, and every T-PKG-04 comparison as computed are in `planning/evidence/m10-release-manifest-<Z>-20261029.json` and the build, verify, and reproduce records beside it. It replaces the docs-round ZIP (`3a542d7`, SHA-256 `f87683a1...`) and the earlier `9c93eeb` ZIP (`0c49e619...`). The RAGAS run on the final build (`52afd05`, PR #40) links on the application set; the earlier M9a run (`57fb809`) is kept as historical evaluation. Built: Z = `5dfc6dc`, `csci599-assignment2-source-5dfc6dcdbf51.zip`, SHA-256 `c5145da7a74f505a470705c5a3c11525009ff8586c2850a17611a35824870ebf`; T-PKG-01, -02, -05 and -03 (uv and pip) passed; T-PKG-04 `passed: false` as computed (the M9b runner commits and the historical M9a run fail; the final RAGAS run, the ZIP commit, and the M8 and M10 live-evidence commits match C; the served-image links pass) |
| 3 | `docs/architecture.md` (diagram with state schema, agent responsibilities and tools, routing table, RAG shape, durable-state design) | Inside the ZIP; also attached on its own if the form allows files | `docs/architecture.md` | No "Pending" block left; `tests/app/test_architecture_doc.py` passes; T-DOC-01 to T-DOC-05 review against the final build | Final; no Pending block; drift tests pass |
| 4 | `docs/evaluation.md` (RAGAS four metrics, latency with TTFT and cold versus warm, cost per query, provider comparison) | Inside the ZIP; also on its own if allowed | `docs/evaluation.md` (M9) | T-EVAL-01 to T-EVAL-05 and T-ROUTE-04 pass | Written by M9 and merged (`623e231`), with `docs/cost_analysis.md`; RAGAS rerun on the final build, all four configurations, and merged (PR #40, `efd2bf6`) |
| 5 | `PROCESS_LOG.md`, 200 to 300 words, four sections | Inside the ZIP; also on its own if allowed | `PROCESS_LOG.md`: the owner's adopted text, drafted by the coordinating session at the owner's request | T-DOC-06: owner-confirmed, four sections, word count checked, facts block removed | The owner-confirmed text (drafted by the coordinating session from the records at the owner's request, confirmed 2026-10-28T22:00:07Z), committed verbatim in `ba41685`: four sections, 292 words under the headings (309 by `wc -w`, which counts the headings; the owner kept this text on 2026-10-29T00:54:30Z) |
| 6 | `README.md`: setup, local run, deploy, provider requirements, current cost and access | Inside the ZIP; also on its own if allowed | `README.md` | T-DOC-07 checklist; T-DEP-01 walked the final deploy commands; the live URL is filled in; every linked document matches the tested build | Final: live URL, uv and pip, container, index rebuild, deployment, Secret scanning, known limitations, grading-window note |

## 2. Steps before the upload

1. All milestones M6 to M9 complete with linked evidence; the final rubric audit
   (T-AUDIT-01) shows passing evidence for every requirement row, or a recorded
   exception (`planning/evidence/m10-t-audit-01-result-20261029.json`).
2. The accepted commit C is fixed: the one whose image passed the live checks. The
   final commit Z is C or a later commit that changes no production file (ADR 0071).
3. Build the ZIP from Z with `--final` (every required file present; the owner's
   PROCESS_LOG with its four sections in 200 to 300 words and no skeleton text; no
   "Pending (" or draft marker in `docs/architecture.md` or the README; both secret
   scans recorded), then
   run `verify --manifest <release manifest> --gitleaks both` (T-PKG-02 and T-PKG-05: the
   shipped-config scan is clean, a fresh default-rule scan matches the recorded counts,
   and the README states them) and `reproduce` on that exact ZIP. Save the build
   output, the verification report, and the reproduction report as new immutable files
   under `planning/evidence/`, and record events for them.
4. Release linkage (T-PKG-04, ADR 0071, ADR 0073): run `package_source.py compare
   --accepted git:<C> --release <zip>` (C is the commit whose image passed the M8 live
   checks), and the same production-set comparison between C and the commit of every
   piece of evidence produced on the deployed build (M8 live checks, grader tasks, the
   live held-out suite). Compare C with the commit of the M9a RAGAS run on the
   application set: `compare --set application --accepted git:<C> --release
   git:<run commit>`. Every comparison must show identical files of its set. Read the deployed revision's
   `commit-sha` label and image digest with value-free formats. Save the immutable
   release manifest with C, the ZIP's commit, the ZIP and internal-manifest digests, the
   image digest, and the revision. `package_source.py release --zip <zip> --manifest
   <manifest> --accepted <C> --image-digest <digest> --revision <name> --label <read
   label> --link <name>=<commit>:<set> ... --report <fresh path>` computes every
   comparison and records it exactly as computed; for this release C is `8016915`
   (Cloud Build `2e7daa65`), the revision is `csci599-a2-00004-czm`, and the RAGAS runs
   link on the application set (ADR 0073): the final run (`52afd05`) and the historical
   M9a run (`57fb809`), each recorded as computed. Live-run evidence also gets a second,
   separately labelled served-image link (`--served-link <name>=<evidence>
   --deploy-record <record> ...`, ADR 0074): the revision that served each run window
   and its image digest, compared with C's image. The commit comparisons stay as
   computed.
5. On the day of submission, run the live health and RAG smoke check (T-LIVE-01)
   against the URL that will be submitted.

## 3. The upload (owner)

1. Paste the live URL into the submission text.
2. Upload the ZIP. If the form takes several files, also attach `docs/architecture.md`,
   `docs/evaluation.md`, `PROCESS_LOG.md`, and `README.md` from the same commit.
3. Afterwards, compute the SHA-256 of the uploaded ZIP file and compare it with
   `zip.sha256` in the release manifest. Record the upload time and the digest in a new
   prompt record (the owner's own statement), so the submission is tied to the commit.
4. Add an email notification channel and an alerting policy on the uptime check in the
   console (owner; no agent handles the address).
5. After grading: `MIN_INSTANCES=0 ./deploy.sh --redeploy --yes`, and delete the uptime
   check (README, "Grading window"); otherwise its requests keep an instance running.

## 4. Open decisions for the owner (not decided here)

The release-linkage rule (G61) is decided: ADR 0071, approved by the coordinating
session. The ZIP's handling of the reviewed recorder digests (G35) is decided: the owner
kept `planning/events/` in the ZIP with a README note (ADR 0072). Submission timing (Q3)
is decided: a grace day, with submission after everything is complete
([decision record](prompts/2026-10-28T052347Z-submission-timing-grace-day.md)).

| Item | Question | Why it matters |
| --- | --- | --- |
| G34, G52, G56 | Partly decided (owner, 2026-10-28T21:53:05Z): one instance warm, and an uptime check on `/health` with the owner's own alert channel (ADR 0074). Still proposals: a daily smoke run, a billing budget alert, a record of Tavily credits and provider limits, no key rotation during the window | The URL is graded live after the due time |

## 5. Re-sync after each merge (M6, M7, M8, M9)

After the coordinator merges a milestone into origin/main and origin/main into
`a2/m10-submission`, the M10 session re-syncs the documents with that milestone's
final behaviour, before the final gate. Each item names what to change and the check
that fails until it is done.

| After | Re-sync | Check that enforces it |
| --- | --- | --- |
| M6 (re-synced after the `02d9a38` merge) | Agents and tools (the Summary Agent's `tavily_extract`), state fields, trace events, bounds, SSE frames and error codes (the rate and spend limits), the loop-guard notice, page reload, and memory in `docs/architecture.md`; the Section 10 durable-state design (store, schema, TTL, IAM, failure behaviour, verification) from the M6 records; the README status line and memory notes | `tests/app/test_architecture_doc.py` (marked tables, values, prose bounds, diagram edges); T-DOC-01 review for prose |
| M7 (re-synced after the `623e231` merge) | Section 11 container part; README setup and the deploy draft's image steps; `Dockerfile`, `.dockerignore`, `.gcloudignore` named as existing | `test_named_repository_files_exist_or_are_pending`; T-DOC-07 |
| M8 (re-synced after the `623e231` merge) | Section 11 service part (deploy by digest, probe, memory, IAM, secrets, region) in the same words in `docs/architecture.md` and the README; the verified deploy commands; the live URL; the revision label `commit-sha` (ADR 0071) | T-DEP-01, T-DOC-07, T-PKG-04 |
| M9 (E45; re-synced after the `623e231` merge) | Section 7.3: the RAGAS runner no longer calls `build_rag_chain`; rewrite the caller sentence and the Pending (M9) block from `docs/evaluation.md`. README Documentation entry: link `docs/evaluation.md` and drop "not written yet". `docs/cost_analysis.md`: either it exists (add it to `REQUIRED_FILES` in `scripts/package_source.py`), or the references in `docs/architecture.md` Section 5.7 and `planning/MILESTONES.md` M9 are removed under a recorded decision | `test_documented_rag_chain_callers_are_the_real_ones`, `test_the_readme_links_the_evaluation_report_once_it_exists`, `test_named_repository_files_exist_or_are_pending` |
| Final gate (done) | No Pending block left in `docs/architecture.md` or the README; the `docs/sections` files are kept as marked working notes, with their tests; PROCESS_LOG the owner-confirmed text | `build --final` (E37), T-DOC-01 to T-DOC-08 |
