# Owner Decisions: Rerun Live with a Higher-Limit Tavily Key; the Coordinator Pushes

- Captured at (UTC): 2026-10-27T07:58:56.536325+00:00
- Source: project owner, through questions in the coordinating Claude Code
  session, relayed to this M4 session on 2026-10-27, after the live run at
  `cf01932` failed on a Tavily HTTP 429. This session did not see the original
  exchange.
- Capture mode: the coordinator's English translations, as relayed. The owner's
  first answer was free text; the second was a selected option. The Chinese
  originals are not copied into the repository. The steps paraphrase the
  coordinator's message.
- Relevant milestone: M4. Checks T-ORCH-07, T-MCP-03 (live part), T-MCP-04 (M4
  part).
- Authority: explicit owner decisions. Decision 1 pre-approves one full live run
  with a hard cap of USD 0.50. Decision 2 assigns the push, the PR comment, and the
  merge to the coordinating session.
- Working branch: `a2/m4-supervisor-agents`, head `c4926ac`. Production code and
  the live-check tool are unchanged since `cf01932`.

## Decision 1 (coordinator's translation)

Owner's answer, translated by the coordinator: "I changed the Tavily API key and
set it to a key with a higher quota; you can try again."

Recorded as a fact only. The Tavily credential in the assignment's `.env` file
(outside the repository) was replaced by the owner with a key on a higher limit.
This record contains nothing about the key value, its prefix, or its length, and
this session never reads, prints, or compares it.

Effect (paraphrase):

- No code or tool changes for this run. The production code and the live-check
  tool stay exactly as at `cf01932`/`c4926ac`. If a change seems needed, stop and
  report.
- Run the full live suite once on the current head with `--max-usd 0.50`, passing
  the same `.env` path with `--env-file`.
- If the pre-run estimate exceeds USD 0.50, or any criterion fails, stop and
  report before any further spend. If the first Tavily call fails with an auth
  error, stop and report without retrying.

## Decision 2 (coordinator's translation)

Selected option: "You (the coordinator) push (recommended)".

Option text (coordinator's translation): the M4 session finishes the live run,
the records, and the exact-head checks, then stops. The coordinator verifies the
final head independently, pushes only `a2/m4-supervisor-agents`, posts the
exact-head comment, and then merges PR #29.

Effect for this session: no push and no PR comment. If the run passes, write the
superseding completion record (with the full live spend history and the key
change as a fact), run the full ADR 0005 exact-head set on the final head, draft
the PR comment in the scratchpad, report the paths, and stop. This settles the
push question this session had asked the owner directly: this session no longer
pushes.

## Note recorded by this session

The live-check tool runs every Tavily probe and graph turn in one process, so it
cannot stop after its first Tavily call without a code change. To honor "if the
first Tavily call fails with auth, stop", this session first runs one
`tavily_search` through the production client, from a script outside the
repository. That costs one Tavily credit and no LLM spend, and it prints only the
outcome status and error kind. The full suite starts only if that call succeeds.
