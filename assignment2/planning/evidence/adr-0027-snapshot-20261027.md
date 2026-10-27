# ADR 0027: Live Scorer v3, One Full Rerun, and Web Reading of License-Excluded PEPs

- Captured at (UTC): 2026-10-27T03:12:30.834649+00:00
- Status: accepted by explicit owner decisions, relayed by the coordinating session.
- Relevant milestone: M4. Checks T-ORCH-07, T-MCP-03, T-MCP-04 (live parts).
- Source: [owner decisions](../prompts/2026-10-27T031230Z-m4-v3-scorer-full-rerun-and-web-reading.md).
- Supersedes, in part: [ADR 0012](0012-pep-corpus-pin-license-gate-and-tuning-protocol.md)
  "Risks" wording that an excluded PEP's answer must say it is "not in the licensed
  text corpus" (the disclosure now names the local corpus and allows live web
  reading); [ADR 0026](0026-m4-review-fixes.md) row R8 (the scorer's tool rule).
  The license gate itself (which texts are embedded) is unchanged.

## Context

The live rerun at `2ad760f` (`../evidence/m4-live-20261027T030320Z.json`, query set
v2) failed one criterion: `required_tools_any` for the license-excluded query. The
v2 scorer counted a tool only when its status was `ok`. For a license-excluded PEP
the correct result of a filtered `search_corpus` is `empty` with the metadata-only
notice, so the criterion could not pass for correct behavior. The agent then read
the public PEP 3 page through Tavily and cited it as a web source, while the notice
said the PEP "cannot be quoted or cited".

## Decision 1: scorer v3 and one full rerun

- `evaluation/m4/dev_live_queries_v3.json` replaces v2 for the next run; v1 and v2
  stay unchanged. Every v2 criterion stands except one rule: a required tool
  counts if it finished without error (status `ok` or `empty`), not only `ok`. The
  license-excluded query must also produce the metadata-only notice
  (`required_notice`).
- The v2 result is disclosed unchanged in the v3 file and in the completion report.
- After all production changes and a full offline pass on a clean tree, the full
  live suite runs once on the final head with `--max-usd 0.50`; if the pre-run
  estimate exceeds USD 0.50, the run does not start.

## Decision 2: license-excluded PEPs may be read from the web

- The notice now reads: "PEP N (title) is in the metadata database, but its text is
  not in the local licensed corpus (license class: X), so the corpus has no chunks
  of it to cite. Its header facts are available locally; a public web page about it
  can still be read and cited as a web source."
- The Research and Summary prompts, the finalize prompt, `list_documents` output,
  the orchestration document, and the tests use the new wording. "cannot be quoted
  or cited" is removed.
- What stays: excluded texts are never chunked, embedded, or stored; answers never
  claim such a PEP does not exist.

## Not applied in this ADR

The AGENTS.md loop-guard sentence (ADR 0025) still awaits the owner's direct
confirmation in this session. It does not affect runtime, and the rerun is not
blocked on it.

## Consequences and risks

- **Grading.** Reading a public PEP page with a web citation is ordinary live
  research; refusing it would narrow the Research Agent below the handout's "web
  search plus RAG". Risk low.
- **Integrity.** The license gate concerns what this project stores and embeds;
  live reading with attribution stores nothing. Risk low.
- **Live variance.** A full rerun can still fail on model behavior; the session
  then stops and reports.
