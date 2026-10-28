# Rubric Gap Audit of main d528e58 (coordinator, 2026-10-27)

- Workflow wf_fb7f5d26-d2a: 9 finders, 2 verifiers per gap (one reproduces, one tries to refute or shows it is already planned), and a completeness critic, 156 agents in all. Read-only, over a fresh `git archive d528e58` export, with no network and no paid calls.
- Classification: CONFIRMED means both verifiers confirmed. PLANNED means both found it already planned. REFUTED means both refuted. DISPUTED means a split. CRITIC means critic items, which were not separately verified.
- Counts: CONFIRMED 51, DISPUTED 16, CRITIC 12, PLANNED 2, REFUTED 4.
- 'Home' is the coordinator's routing. Code-affecting items must land before the M6 freeze, because a later fix would void the frozen held-out suite.
- Full output, which may be cleaned up: /private/tmp/claude-501/-Users-changgu-PycharmProjects-CSCI599-AgenticAI-Assignments--claude-worktrees-assignment-2-review-cfc9a2/a84f4120-f44d-4c55-b824-6444bce59312/scratchpad/rubric-d528e58/audit.json

## G1. Loop-guard notice fires whenever an agent uses all 3 tool rounds, so routine answers (incl. the page's real-time example) are labeled 'partial' with an internal setting name

- CONFIRMED; verifiers: confirmed/minor, confirmed/minor; source finder:orchestration; area orchestration; kind planned_but_check_insufficient.
- Handout: 4.6 query that exercises the real-time knowledge path; 7.2 failure handling. Points at risk: 1-3 pts: the grader's natural real-time query (also page example 4) returns a 'partial' answer whose Notes read like a failure ('reached its limit ... AGENT_MAX_TOOL_ROUNDS'), which looks like weak orchestration or failure noise under orchestration and frontend
- Evidence: src/agents/agent.py:491-501: the notice is added unconditionally once round_no > max_rounds, i.e. whenever round 3 had tool calls, even if the model would have answered anyway. finalize.py:308-316: any notice becomes a Notes line and status becomes partial. agent.py:272-281: round 3 already tells the model 'Round 3 of at most 3 tool rounds', so a round-count hint alone does not change this. Probe test_three_tool_rounds_then_answer_is_flagged_partial (search, search, search, then answer) gives agent status ok but answer_status partial with the Notes line. Live: m5-live-browser-run2 turn 4 and run3 turn 4 ('What is new in the latest Python release?', static/index.html:56) were both partial only because of this guard. Run2 turn 7 (a data follow-up) and the M4 license-excluded turn were the same. T-REL-03 checks only that guards ARE disclosed, never that ordinary queries do not trip them.
- Suggested action: Owner decision, because REL-03 wants guards visible in the Notes. Disclose 'limit reached' only when the agent actually wanted more tools. For example: say 'this is your last tool round' in round N; run the extra round with tools still bound; record not_run plus the notice only if it still asks for tools. Alternatively keep the trace notice but do not move answer_status to partial for a guard-only note. Add an acceptance criterion (held-out suite and the five page examples) that ordinary queries end 'answered' without loop-guard Notes.
- Finder's home: in_flight:round-count hints in tool rounds (M6). Coordinator's home: OWNER DECISION (loop-guard labeling), then M6.

## G2. No reliable multi-agent example: the page's compound-looking example routes to the Research Agent only, and M5 live runs never showed two agents in one turn

- CONFIRMED; verifiers: confirmed/minor, confirmed/minor; source finder:orchestration; area orchestration; kind grader_visible_risk.
- Handout: 1: three or more specialized agents cooperate; 7.2 single agent dressed as multi-agent. Points at risk: 1-3 pts: a grader who clicks the five examples sees only single-agent turns. Agent cooperation in one turn is the core of the 25-pt criterion, and the risk is a 'single agent dressed as multi-agent' impression
- Evidence: static/index.html:51-57 has five examples. Example 5 ('Which PEPs introduced pattern matching, and what does the current Python documentation say about it?') ran on research only in both m5-live-browser-run2 and run3 (turn 6, agents ['research']). Supervisor prompt rule 1 (src/graph/supervisor.py:80-82) puts both PEP content and live web under research, so many natural compound questions stay single-agent. The only live multi-agent evidence (data then research) is M4 m4-live-20261027T080108Z.json at 3c63b46. README.md has no example queries. T-DOC-07 and T-LIVE-04 do not tie the page examples or README to an expected multi-agent route.
- Suggested action: Add a page example that reliably spans agents, e.g. a count plus content question like the M4 'multi-agent' query, or a summary plus a metadata question. In the README, name which example shows multi-agent orchestration and what the trace should show. In T-LIVE-04 (M8) and the local GT-08 run (M6), verify each page example's expected route on the live URL, including at least one turn with two or more agents.
- Finder's home: M8. Coordinator's home: M6 page examples via a2-m6-ui + M8 evidence.

## G3. Per-turn raw source text is checkpointed; one heavy turn can exceed Firestore's 1 MiB document limit

- CONFIRMED; verifiers: confirmed/minor, confirmed/minor; source finder:orchestration; area deployment; kind not_met_unplanned.
- Handout: 2.7/4.4: multi-turn state must use durable external persistence. Points at risk: 1-3 pts: on Firestore, a heavy multi-document turn fails or loses its memory, while all offline tests (InMemorySaver) pass. If the turn errors, the grader sees a failed reasonable query; if writes degrade, the follow-up (GT-05) loses context. Probability is low to moderate.
- Evidence: src/graph/state.py:47 puts `sources` in AgentState. src/agents/sources.py:85-103: SourceEntry.text holds full chunk or page text. firestore_saver.py:12 and 277-299 store one channel value per version as one document. ADR 0023 (lines 173-176) chose to store sources in state. ADR 0009 (lines 32-34) plans to bound only long conversations. Probe state_size_probe.py (real index, real serializer) on the largest PEPs: 8 PEPs = 1,040,595 bytes, 9 PEPs = 1,157,670 bytes, above the 1 MiB limit. 7 typing PEPs = 383,349 bytes. The Summary Agent can run 12 get_document calls per invocation (4 per round x 3 rounds). tavily_extract allows 30,000 chars x 5 URLs per call (src/mcp/tavily.py:71). The pending `writes` document for a worker update carries the same entries. Every graph test uses InMemorySaver, which has no size limit.
- Suggested action: Keep bulk per-turn text out of checkpointed state. For example, store SourceEntry.text and retrieval payloads in a per-turn, non-checkpointed store on TurnContext, and keep only marker, IDs, URL and title in `sources`. Or make the per-turn channels ephemeral. Make the saver check blob size and turn an oversize write into a reported state_save failure, never a failed turn. Add a T-STATE-01 emulator case with a turn whose state exceeds 1 MiB, then a follow-up turn.
- Finder's home: M6. Coordinator's home: M6 code (pre-freeze).

## G4. Supervisor and finalize protect only their LLM calls; any other exception there aborts the turn, discards finished agent work, and leaves memory out of sync with what the user saw

- CONFIRMED; verifiers: confirmed/minor, confirmed/minor; source finder:orchestration; area orchestration; kind grader_visible_risk.
- Handout: 7.2: Missing failure-mode handling in the orchestration layer. Points at risk: 0-2 pts: needs a latent bug to trigger. A code-reading grader may notice that workers have catch-all capture while the supervisor and finalize do not.
- Evidence: supervisor.py:182-194: the prompt (history_text, _results_text) is built before the try at :196, and _repeats and the emits at :240-262 are also outside it. finalize.py:200-213 (prompt, signals, filter) and :267-320 (citation repair, disclosure_notes, citations) are outside its try. Probe test_supervisor_internal_error: an exception at hop 2 ends the turn with 'The turn failed unexpectedly (TypeError)', and the Data Agent's finished answer never reaches the user. Probe test_finalize_internal_error_then_follow_up: the user was streamed 'There are 3 PEPs.' and then got an error. Checkpointed messages hold only the HumanMessage, so the next turn's history shows 'User: How many PEPs?' with no answer. T-ORCH-05 (tests/app/test_graph_failures.py) injects exceptions only into workers and the finalize LLM stream.
- Suggested action: Wrap the supervisor body in a catch-all that records an agent_errors entry and takes the default route (finish when results exist). Wrap finalize post-processing in a catch-all that emits the fallback answer and still returns the AIMessage. Add both to the T-ORCH-05/T-REL-01 fault matrix.
- Finder's home: M6. Coordinator's home: M6 code (pre-freeze).

## G5. T-DOC-02 drift test checks docs/sections/orchestration.md, not docs/architecture.md, the file the rubric names

- PLANNED; verifiers: already_planned/nit, already_planned/nit; source finder:orchestration; area orchestration; kind planned_but_check_insufficient.
- Handout: 7.2: State schema documented in docs/architecture.md. Points at risk: 0-2 pts on ORCH-06 if architecture.md only links to the section file or drifts from AgentState
- Evidence: tests/app/test_orchestration_doc.py:15 sets DOC = ROOT / 'docs/sections/orchestration.md'. docs/architecture.md does not exist yet. TEST_PLAN T-DOC-02 (M4, M10) does not say the test will be retargeted. orchestration.md:6 says it is only 'the source' for architecture.md.
- Suggested action: When M10 writes architecture.md, put the state-schema table (and the agent, tool and bounds tables) inline there. Point T-DOC-02 and the drift tests at docs/architecture.md, or at both files.
- Finder's home: M10. Coordinator's home: M10.

## G6. Session busy gate is per-process; with durable state on several Cloud Run instances, a Stop followed by a new question can run two writers on one thread

- CONFIRMED; verifiers: confirmed/minor, confirmed/nit; source finder:orchestration; area deployment; kind not_met_unplanned.
- Handout: 4.4: Cloud Run may recycle, restart, or scale application instances. Points at risk: 0-1 pts: rare (needs Stop, slow cancellation, and a different instance). The visible effect is a follow-up that later loses its context.
- Evidence: src/api/app.py:196-222: the session gate is an in-process dict. The M6-inputs file, finding R7, already notes that within one process a cancelled call can keep running alongside the next same-session turn. With max-instances 3 and no session affinity, the next request can land on another instance and write the same Firestore thread concurrently. firestore_saver.py uses plain batches, with no parent-checkpoint compare-and-set.
- Suggested action: Choose a cross-instance guard: a Firestore lease document per session, a parent-checkpoint check in aput, or Cloud Run session affinity plus a documented limitation. Include the case in the M6 cancellation fixes.
- Finder's home: M6. Coordinator's home: M6 disposition (nit per critic G83).

## G7. RAGAS, the only unmet RAG full-credit clause, cannot start until Cloud Run (M8) passes, though it needs no live URL

- CONFIRMED; verifiers: confirmed/major, confirmed/major; source finder:rag; area rag; kind grader_visible_risk.
- Handout: 7.2 RAG partial credit: 'RAG pipeline works but no RAGAS evaluation'. Points at risk: Depends on schedule. If docs/evaluation.md has no RAGAS numbers at submission, this partial-credit trap applies: about 4-8 of RAG 20, plus the 5.4 RAGAS deliverable item.
- Evidence: planning/milestones.json M9 "depends_on": ["M8"]. IMPLEMENTATION_PLAN.md section 7: a milestone starts only after its dependencies pass their full exit gates. T-EVAL-01 runs src/eval/ragas_eval.py against the local chroma_index and does not need the deployed URL; only T-EVAL-02/03 (latency, TTFT, cold start) do. At d528e58 there is no docs/evaluation.md, only the 5-question dev dry run (planning/evidence/m2-final-ragas-dry-run-hybrid-20261025.json), which is labeled 'not M9 results'. Due date D9 is 2026-10-27 23:59 PT.
- Suggested action: Owner decision (new ADR): split M9 into M9a and M9b. M9a covers RAGAS and the per-provider quality comparison and depends on the M6 freeze. M9b covers live latency, TTFT, cold start and cost and depends on M8. Two things can run in parallel now: an independent agent authors the frozen ~25-question set with reference answers (it needs only the PEP texts and manifest, like the T-RAG-06 author), and the graph-path runner is built (next gap). Run the scored pass once, on the frozen build.
- Finder's home: M9. Coordinator's home: OWNER DECISION (start M9a RAGAS now).

## G8. RAGAS scores a chain the deployed app never runs; T-EVAL-01 does not require the deployed path or a statement of which path was scored

- DISPUTED; verifiers: confirmed/minor, already_planned/minor; source finder:rag; area rag; kind planned_but_check_insufficient.
- Handout: 2.4 'Evaluation via RAGAS ... over a fixed test question set'. Points at risk: About 2-4 of RAG 20. A grader comparing evaluation.md with the architecture or trace would find the numbers describe a non-shipped, non-routed chain.
- Evidence: src/eval/ragas_eval.py:253 builds chain = build_rag_chain(retriever, generator). The generator comes from make_generator (lines 134-160): a direct ChatGoogleGenerativeAI or ChatOpenAI, with no router. It is invoked with only {"question"}, so no PEP filter is passed. build_rag_chain and build_prompt_chain are called only from src/eval/ragas_eval.py and from tests (test_rag_chain.py, test_routed_model.py), never from src/graph, src/api or src/agents. The production RAG path is different: Research Agent rounds (src/agents/agent.py, RESEARCH_PROMPT plus AGENT_ROUND_TEMPLATE in src/agents/prompts.py), search_corpus with a PEP filter the model chooses (src/agents/tools.py:193), then a finalize.integrate rewrite on the reasoning tier (src/graph/finalize.py). ADR 0023 (Consequences) says 'M9 must decide which path RAGAS evaluates and say so', which is still open. The T-EVAL-01 pass criterion only asks for 'Four metrics with concrete numbers in docs/evaluation.md'. The difference matters in practice. In dry-run D04 the unfiltered chain missed the PEP 517 mandatory-hook chunks (s07, s08), answered not_in_sources, and scored context_recall 0.0. With a PEP 517 filter, BM25 alone ranks s07/s08 at 12-16 (probes/rag/lexical_d04.out).
- Suggested action: Evaluate the shipped path. Run each frozen question through the graph (run_turn, or a local POST /api/chat with STATE_BACKEND=memory). Score the final answer with its Notes section removed (without_notes). Pass as retrieved_contexts the text of every [S#] chunk and [W#] web result in that turn's SourceRegistry. Record the agents, providers and llm_route rules for each question. The chain run can stay as a clearly labeled ablation. Amend T-EVAL-01's pass criterion to require that the scored path is the deployed graph and that evaluation.md states the path, the generator routing and the judge.
- Finder's home: M9. Coordinator's home: M9.

## G9. RAG docs describe build_rag_chain as the generation path and its template, not the augmentation template production uses; the drift test does not check templates

- CONFIRMED; verifiers: confirmed/minor, confirmed/minor; source finder:rag; area deliverables; kind planned_but_check_insufficient.
- Handout: 5.3 'RAG pipeline shape ... augmentation prompt template'. Points at risk: About 1-2: the 5.3 RAG-shape item, plus grader confusion when cross-checking the docs against the code.
- Evidence: docs/sections/rag-pipeline.md:120-134 documents the build_rag_chain prompt and says 'the router supplies it from M4 on'. It also says build_prompt_chain exists 'for callers that stream tokens from their own routed model', but no such caller exists. docs/sections/orchestration.md:109-110 and src/agents/routed_model.py:7 say 'The M2 chain (build_rag_chain) also runs through the router', which is true only inside tests/app/test_routed_model.py. The deployed templates are RESEARCH_PROMPT, SUMMARY_PROMPT and AGENT_ROUND_TEMPLATE (src/agents/prompts.py) and FINALIZE_PROMPT (src/graph/finalize.py). T-DOC-03 (tests/app/test_rag_docs.py) compares only the configuration table, and T-DOC-01 is a review checklist. rag-pipeline.md says it 'will be merged into docs/architecture.md in M10'.
- Suggested action: In architecture.md, show the deployed augmentation template: the Research round template with <source> blocks and the citation and refusal rules, plus the finalize rule. Label build_rag_chain as the reference or evaluation chain, or remove it if M9 moves to the graph path. Add a drift test that checks the documented template excerpts are substrings of the prompts in code. Correct the two misleading sentences now.
- Finder's home: M10. Coordinator's home: M10.

## G10. RAGAS runner cannot give a fair per-provider comparison: no Anthropic, a stale duplicate price table, and the judge grades its own provider

- DISPUTED; verifiers: confirmed/minor, already_planned/minor; source finder:rag; area deliverables; kind planned_but_check_insufficient.
- Handout: 5.4 'Comparison across the LLM providers you routed to'. Points at risk: About 1-3 on the 5.4 provider comparison and the credibility of the RAG quality numbers.
- Evidence: src/eval/ragas_eval.py:135 says 'Anthropic is not offered here (no dated price)', and --generator accepts only google and openai. Its own PRICES table (line 82) lists only gpt-6-sol and gemini-3.8-flash, but src/llm/pricing.py already has a dated anthropic-claude-sonnet-5-5-standard entry. The judge is fixed to settings.openai_model (lines 254-256), that is gpt-6-sol. That is also the OpenAI generator option and the production reasoning and finalize tier, so it would grade its own provider's answers. The T-EVAL-05 criterion ('Same question set per provider') requires neither all three routed providers nor a judge-bias control.
- Suggested action: Reuse src/llm/pricing.py and add Anthropic as a generator. Amend T-EVAL-05 to cover all three routed providers: OpenAI, Anthropic and Gemini. Handle judge bias in one of two ways: score with two judges from different providers and report both, or disclose the same-provider bias next to the numbers.
- Finder's home: M9. Coordinator's home: M9.

## G11. Runner defaults can silently truncate the frozen set, and the report cannot be audited (NaN rule, refusals, answers not shipped)

- CONFIRMED; verifiers: confirmed/minor, confirmed/minor; source finder:rag; area rag; kind planned_but_check_insufficient.
- Handout: 7.2 'RAGAS metrics reported over a fixed test question set with concrete numbers'. Points at risk: About 1-3: reported numbers that do not cover the whole fixed set, or that a grader cannot check.
- Evidence: In src/eval/ragas_eval.py, --limit defaults to 5 (line 421) and line 238 takes questions[:limit]. 'passed' (line 401) is compared against the truncated list, so a 25-question file run without --limit reports passed=true on 5 questions. The means (334-338) become None for a metric if any sample is NaN. RAGAS returns NaN on parse failures, and a None metric fails the run, which invites reruns of a frozen set. Refusals score faithfulness 1.0 (dry-run D04: not_in_sources, faithfulness 1.0, context_recall 0.0), which inflates the faithfulness mean. Generated answers go only to the Git-ignored .artifacts/ directory (line 340), so the per-question scores cannot be checked from the repo or the ZIP. The report label and artifact directory still say 'M2 RAGAS dry run' (lines 340, 430).
- Suggested action: Default to every question. Assert that samples_requested equals the frozen file's question count and that the file's SHA matches the freeze record. Pre-register the NaN rule (report n per metric and list NaN samples) and run once. Report the refusal count and faithfulness without refusals alongside. Ship a per-question table (ID, retrieved chunk IDs, answer, four scores) under evaluation/ and summarize it in docs/evaluation.md; the PEP text is CC0 or public domain. Give the metrics their handout names: answer_relevancy is answer relevance, llm_context_precision_with_reference is context precision.
- Finder's home: M9. Coordinator's home: M9.

## G12. rag-pipeline.md overstates what hybrid retrieval fixed on the dry run

- CONFIRMED; verifiers: confirmed/minor, confirmed/minor; source finder:rag; area rag; kind claimed_but_not_holding.
- Handout: 2.4 stage 3 'Retrieval - retrieve top-k chunks for a query'. Points at risk: About 0-1. Accuracy and honesty of a section that will be merged into architecture.md.
- Evidence: docs/sections/rag-pipeline.md:159-162 gives PEP 517 'mandatory hooks' as the reason for adding BM25, and lines 174-175 say 'hybrid hit all five reference sections'. In m2-final-ragas-dry-run-hybrid-20261025.json, D04 retrieved pep-0517#s13-c02, s12-c01, s21-c01, pep-0650#s17-c01 and s05-c01. None of these is a Mandatory hooks chunk (s07-c01/c02 build_wheel, s08-c01/c02 build_sdist). The 'hit' came only from the 'Optional hooks' label of s12-c01 (m2-dryrun-retrieval-compare: targets taken from the last heading). The answer was not_in_sources, with context_recall 0.0 and answer_relevancy 0.0. The offline BM25 probe does not rank s07/s08 in the top 20 without a filter.
- Suggested action: Reword before merging: D04 matched a labeled section only through 'Optional hooks' and still missed the mandatory-hook chunks. Justify hybrid with the independent acceptance result instead: section hit 0.853 hybrid vs 0.794 vector-only (m2-t-rag-06-acceptance-20261025.json). Vector-only would fail the 0.80 threshold.
- Finder's home: M10. Coordinator's home: M10.

## G13. Query embeddings have no fallback: an OpenAI embeddings outage or exhausted quota disables every corpus answer

- REFUTED; verifiers: refuted/nit, refuted/nit; source finder:rag; area cross-cutting; kind grader_visible_risk.
- Handout: 7.2 Deployment 'responds to arbitrary reasonable queries'. Points at risk: About 0-2. Unlikely, but if it happens during grading, the RAG function is gone entirely.
- Evidence: src/rag/retriever.py retrieve() and aretrieve() call embedder.embed_query before anything else, so an embedding failure ends retrieval before BM25 runs. src/agents/tools.py:205-221 then reports 'Corpus search is unavailable'. rag-pipeline.md and RAG-08 say keyword results never stand alone. Generation falls back across providers, but embeddings (OpenAI only) do not. The T-REL-01 pass criterion accepts losing RAG ('streamed answer or error then done'), and the embedding API is not listed as its own dependency.
- Suggested action: Add the query-embedding API as its own row in the M6 fault matrix, with /health reporting it. Owner decision: optionally add a BM25-only degraded mode, labeled in the trace and in Notes as a non-vector fallback (this needs an amendment to RAG-08). Keep OpenAI spend limits high enough that M9 runs cannot exhaust the quota before grading.
- Finder's home: M6. Coordinator's home: M6.

## G14. Citation section links collide for repeated section titles (about 1.5% of sections)

- CONFIRMED; verifiers: confirmed/minor, confirmed/nit; source finder:rag; area rag; kind grader_visible_risk.
- Handout: 2.6 'Citations for RAG-retrieved content, linked to source document identifiers'. Points at risk: About 0-0.5. The chunk ID and the 'Show chunk text' button already satisfy the clause.
- Evidence: src/rag/chunking.py:65-76 section_anchor builds the anchor from the last heading only and does not de-duplicate. A SQLite probe over data/generated/peps.sqlite found 186 of 12,769 chunked sections, in 56 PEPs, whose anchor repeats an earlier section's. Examples: PEP 207 'abstract' at s01 and s12; PEP 327 'from-int-or-long' at s16 and s24. docutils most likely gives a duplicate title a different ID, so those citation links open the earlier section. Non-ASCII letters are dropped rather than transliterated.
- Suggested action: Low priority. Generate IDs the way docutils does, including per-document duplicate IDs, or check the anchors against the rendered peps.python.org HTML at the pinned commit. Updating the stored chunk url metadata needs a metadata update or a rebuild (about USD 0.07 of embeddings). Otherwise, link to the PEP page without the anchor for colliding sections.
- Finder's home: M10. Coordinator's home: M10.

## G15. Live checks pass with a missing, revoked or rotated provider, or a deployment that falls back on every call

- CONFIRMED; verifiers: confirmed/minor, confirmed/minor; source finder:routing; area routing; kind planned_but_check_insufficient.
- Handout: 4.6 'correct LLM provider routed to'; 3.2 'exact deployable model IDs ... when you submit'. Points at risk: 2-4 pts on 7.2 routing. If a deployment lacks a key, or a key or model ID is wrong, every Summary call shows 'fallback ... not configured' or 'attempt 1 ... failed', and with two providers lost the router always picks the same one (a partial-credit trap). Every planned check would still pass.
- Evidence: TEST_PLAN.md:110 T-LIVE-05 says 'Both providers handle normal calls', but the system claims three. TEST_PLAN.md:59 T-ROUTE-04 requires only 'Each configured provider', so an unconfigured Anthropic drops out of that criterion. REQUIREMENTS.md:55 ROUTE-07 also says 'both providers'. src/graph/health.py:54 reports providers 'ok' when 2 or more are usable, and 'configured' means only that a key is present, so a revoked key still reads ok. TEST_PLAN.md:106 T-LIVE-01 (the M8 check and the M10 submission-day check) checks health, page and RAG citations only. TEST_PLAN.md:61 T-ROUTE-06 at M10 compares IDs with the 2026-10-25 M1 evidence and makes no new live probe. GT-04 (TEST_PLAN.md:149) checks only that agent, provider and reason are visible, not that the provider is the correct one. Meanwhile static/index.html, .env.example and llm-routing.md all name three providers.
- Suggested action: In scripts/verify_live.py (M8) and the submission-day T-LIVE-01, assert that /health shows all three documented providers configured with circuits closed. On normal-condition live turns, assert zero 'fallback.next_healthy' decisions, and assert that each call site's provider equals the routing table's primary (supervisor and data_sql.fast on Google, research.grounded and finalize.integrate on OpenAI, summary on Anthropic). Replace 'both' with 'all three documented providers' in T-LIVE-05, T-ROUTE-04 and ROUTE-07. Before submission, make one bounded live call per provider to re-verify the model IDs.
- Finder's home: M8. Coordinator's home: M8.

## G16. The visible route reason contradicts itself: 'a document of about 0 tokens is long-context synthesis'; the Summary rule ignores its own signal

- CONFIRMED; verifiers: confirmed/minor, confirmed/minor; source finder:routing; area routing; kind grader_visible_risk.
- Handout: 2.3 'cannot tell why provider A got the query'; 7.2 'and why'. Points at risk: 1-3 pts. The 'Why' column is what a grader reads to decide whether routing is intelligent or hard-coded. A reason whose stated signal contradicts its conclusion reads as boilerplate, which fits the 7.2 'decision is opaque' and 2.3 'hard-coded' readings.
- Evidence: src/llm/rules.py:136-146: summary.long_context matches 'Always', and its explain text prints document_tokens and calls the call 'long-context synthesis' whatever the size. src/agents/agent.py:287 computes signals before each round runs, and :144 _summary_signals is empty in round 1, before get_document returns. The graph-doubles probe (probes/routing/graph-reasons.out.json) shows round 1 as 'Summary: Summarizing a document of about 0 tokens is long-context synthesis ...' and round 2 as 'about 54 tokens is long-context synthesis'. Research round 1 likewise shows 'Grounded research synthesis over about 0 retrieved or web context tokens' (rules.py:131) for a round that only plans tool calls. Live M5 run 1, turn 3 had 'Summary Agent x2', so the 0-token round is what graders will see on a summary turn. LONG_CONTEXT_TOKENS is 12,000 for research and finalize but is never applied to summary.
- Suggested action: Fix before the M6 freeze, because router rules are hashed into the freeze. Make the explain text truthful when signals are not yet known. For example: 'Summary Agent: the document size is unknown until get_document returns; summaries stay on the long-context tier so every round of one summary uses one model' in round 1, and the real size afterwards. Either keep the rule as 'Always' with a rationale that does not depend on size, or make it conditional, after weighing that this would lower Anthropic's share (owner decision; state the risk). Apply the same treatment to the research tool-planning round. Add a test that no reason contains 'about 0' together with a capability claim.
- Finder's home: M6. Coordinator's home: M6 code (pre-freeze; router rule text).

## G17. Signal-driven rules never fire in any real graph turn, and the distribution check would pass even if they were dead code

- DISPUTED; verifiers: confirmed/minor, refuted/nit; source finder:routing; area routing; kind planned_but_check_insufficient.
- Handout: 7.2 no credit: 'Routing configuration exists but is not exercised'; 2.3 Papa's rule. Points at risk: 1-2 pts. In practice the router behaves as a fixed assignment per agent: Research on OpenAI, Summary on Anthropic, Data and the supervisor on Gemini, finalize on OpenAI. The only provider change that depends on the query is a greeting moving to Gemini. A grader can read this as hard-coded per agent, and the 'hybrid, signal-driven' claim in llm-routing.md section 1 has no end-to-end evidence.
- Evidence: A count of rule IDs across m3-live-router-20261025T215144Z, all m4-live-*.json and m5-live-browser-run1/2/3: research.long_context, finalize.long_context and finalize.complex_direct appear in none of them. data_sql.escalate appears only in the synthetic M3 executor scenario, never in a graph turn. In offline tests these three rules are covered only by tests/app/test_router_rules.py; the graph e2e tests cover only data_sql.escalate (test_graph_e2e.py:138). The M5 run 1 notes record that even a turn with two tavily_extract calls peaked at about 6,140 context tokens, under the 12,000 threshold. Despite this, llm-routing.md:92 lists 'Research over extracted full web pages -> research.long_context (Anthropic)' as a typical turn. T-ROUTE-04's criterion (TEST_PLAN.md:59) is a nonzero share per provider, which ignores rule coverage.
- Suggested action: Extend T-ROUTE-04 to require per-rule counts (each rule fired at least once in normal-condition live runs, plus the fallback count), and publish the per-provider and per-rule distribution table in docs/evaluation.md. Add M8/M9 live queries built to trigger research.long_context (for example, extracting two long docs.python.org pages), a SQL repair (data_sql.escalate in a graph turn) and finalize.complex_direct. In M6, add an offline graph test in which a fake extract pushes context past 12,000 tokens and the next Research round switches to Anthropic within the agent loop.
- Finder's home: M9. Coordinator's home: M9.

## G18. No measured cost or capability evidence explains why the reasoning tier goes to OpenAI and the long-context tier to Anthropic

- CONFIRMED; verifiers: confirmed/minor, confirmed/minor; source finder:routing; area routing; kind grader_visible_risk.
- Handout: 1 'based on cost-vs-capability tradeoffs'; 7.2 'Routing rationale documented'. Points at risk: 1-2 pts. A grader asking why Summary goes to Anthropic but Research to OpenAI finds a tier label that comes from the handout's provider table, not a cost or capability difference. Both models cost $2/$10 per 1M tokens and both have windows of about 1M tokens.
- Evidence: docs/sections/llm-routing.md:54-58 justifies Anthropic with the gpt-6-sol price step above 272K input tokens, but the long-context rules fire at 12,000 estimated tokens. In that range the two models' prices and context windows are identical (catalog.py MODEL_LIMITS; the price table in llm-routing.md section 7). The other argument is one M1 time-to-first-text probe (0.71 s). router.py:200 appends a price comparison only to 'cost' rules, so capability and hybrid reasons never say why the other provider was not picked. The M9 plan (IMPLEMENTATION_PLAN.md 3.10, T-EVAL-05) compares providers but does not feed the results back into the routing rationale, and has no routed-versus-single-provider cost or quality baseline.
- Suggested action: In M9, report quality, latency and cost per call site for each provider, from the T-EVAL-05 runs, and add a 'routed versus all-OpenAI or all-Anthropic' cost and quality line to docs/evaluation.md. In M10, cite those numbers in the architecture routing table as the reason each tier has its primary. If the data contradicts an assignment, raise it with the owner, noting that a change after the M6 freeze needs a fresh held-out suite.
- Finder's home: M9. Coordinator's home: M9.

## G19. The per-turn 'Why' column cuts the reason at 260 characters, removing the cost comparison; the other candidates appear only in raw JSON

- CONFIRMED; verifiers: confirmed/nit, confirmed/nit; source finder:routing; area frontend; kind grader_visible_risk.
- Handout: 2.6 'Visible routing decision per turn (... why)'. Points at risk: 0-1 pt. The full text is still in the trace panel, but the routing card a grader reads first loses the part that answers 'why not provider B'.
- Evidence: static/app.js:762 applies shorten(r.reason, 260); the full text appears only as a title tooltip, which does not work on touch screens. The probe (probes/routing/reasons.out.json) shows supervisor reasons at 353 chars and data_sql.fast at 419 chars, cut to '... Price per 1M toke...', so the 'versus OpenAI $2/$10 and Anthropic $2/$10' text is never shown. finalize.direct (280 chars) loses 'stays on the cheap tier'. The candidates list (selected, standby or skipped, with notes) is shown only under 'Details (raw JSON)'. This is not among the in-flight M6 page items (R13-R16, R25-R29).
- Suggested action: Add to the M6 page changes: show the full reason, wrapped or behind an inline 'more' toggle, and give each LLM call a short 'Other providers' line built from the candidates (for example, 'Anthropic: standby (eligible fallback); Google: skipped (circuit open)'). Add a page-render test asserting that no reason text is cut in the routing card.
- Finder's home: M6. Coordinator's home: a2-m6-ui page.

## G20. The routing-table drift test checks docs/sections/llm-routing.md, not docs/architecture.md, which ROUTE-03 and handout 5.3 require

- CONFIRMED; verifiers: confirmed/minor, confirmed/minor; source finder:routing; area deliverables; kind planned_but_check_insufficient.
- Handout: 5.3 'LLM routing table - which routing dimension drives each decision'. Points at risk: 0-1 pt. If architecture.md only links to the section, or its copied table drifts, T-DOC-04 still passes.
- Evidence: src/llm/docs_check.py:20 sets ROUTING_DOC = docs/sections/llm-routing.md. REQUIREMENTS.md:51 says ROUTE-03 means 'docs/architecture.md has a routing table that matches the router's rule table' via T-DOC-04. ADR 0020 says only that 'M10 must keep the architecture document's table in sync', and no mechanism is planned.
- Suggested action: In M10, point the docs_check (or a second instance of it) at docs/architecture.md with the same begin/end markers. Require the rules table in architecture.md to carry the dimension column and the per-agent provider table (SUB-06), and fail the test when architecture.md lacks the markers.
- Finder's home: M10. Coordinator's home: M10.

## G21. Provider-comparison tooling leaves out Anthropic and keeps its own price table

- DISPUTED; verifiers: confirmed/minor, already_planned/nit; source finder:routing; area deliverables; kind planned_but_check_insufficient.
- Handout: 5.4 'Comparison across the LLM providers you routed to'. Points at risk: 1-2 pts on the 5.4 evaluation deliverable if the comparison omits the long-context provider or its costs disagree with the router's pricing. A grader reading src/eval also sees that Anthropic is excluded.
- Evidence: src/eval/ragas_eval.py:135 says 'Anthropic is not offered here (no dated price)', which is stale, because src/llm/pricing.py prices claude-sonnet-5-5. ragas_eval.py:419 offers --generator with choices ['google','openai']. ragas_eval.py:82 has a separate PRICES table without Anthropic and without the Gemini 2027-01-01 price window, and the T-DOC-04 drift check does not cover it. The runner calls ChatOpenAI and ChatGoogleGenerativeAI directly, so its runs produce no llm_route events for T-ROUTE-04's 'evaluation runs'. The planned 'evaluation-only provider override' (TEST_PLAN.md:132 T-EVAL-05) does not exist yet, and its criterion ('Quality, latency, and cost compared') names neither the providers nor a single pricing source.
- Suggested action: In M9, add Anthropic to the generator choices. Delete the local PRICES table and use src.llm.pricing.estimate_cost. Restate T-EVAL-05 as: all three routed providers, the same frozen question set, one pricing source. Take T-ROUTE-04's distribution from runs of the routed graph (not the direct-generator runner), and keep the forced-provider runs separate and labeled.
- Finder's home: M9. Coordinator's home: M9.

## G22. The README's first links lead to a plan whose routing table contradicts the shipped router

- CONFIRMED; verifiers: confirmed/minor, confirmed/nit; source finder:routing; area routing; kind grader_visible_risk.
- Handout: 7.2 'Routing rationale documented'. Points at risk: 0-1 pt if planning/ ships in the ZIP and a grader compares it with the trace (GT-15 style).
- Evidence: README.md:17 lists planning/IMPLEMENTATION_PLAN.md under 'Start here'. IMPLEMENTATION_PLAN.md:156 says Research 'at or under threshold: cheap tier', and :158 says Finalize 'one short result: cheap tier'. The code after ADR 0022 sends both to the reasoning tier, OpenAI (rules.py research.grounded and finalize.integrate), and live traces confirm this.
- Suggested action: In M10, add a 'superseded by ADR 0022; see docs/architecture.md' note to IMPLEMENTATION_PLAN.md 3.4, or exclude planning/ from the reader-facing path, and point the README at docs/architecture.md for the routing table.
- Finder's home: M10. Coordinator's home: M10.

## G23. Reloading the page (or a discarded tab) drops the conversation, so durable memory cannot be resumed or shown from the UI

- DISPUTED; verifiers: confirmed/minor, refuted/nit; source finder:frontend; area deployment; kind grader_visible_risk.
- Handout: 4.6 'verify that state survives instance replacement/restart'; 2.7 multi-turn state. Points at risk: 1-3 pts. Partial credit on the 7.2 deployment durable-state clause if a grader checks memory by reloading or returning later, plus frontend usability. The claim is made but cannot be shown from the browser.
- Evidence: static/app.js:1193 sets state.sessionId = newSessionId() on every load, and app.js never uses localStorage or sessionStorage. Browser probe on the doubles server: before reload, session 9337c4bc-..., 2 turns, storage 0/0; after reload, session cf1cfbe8-..., 0 turns. ADR 0034 section 11 chose this on purpose ('Each page load starts a new session'). src/api/app.py has no route to read a session's earlier messages. IMPLEMENTATION_PLAN 3.8 says graders using a chat UI will naturally ask follow-ups. T-LIVE-07 (TEST_PLAN:112) and GT-05/GT-13 (150, 158) test follow-ups only inside one live page session, never after a reload. In a real grading session, the browser's memory saver discards an idle tab, and the next visit after a scale-to-zero cold start reloads it with a new session, so earlier context is lost even though Firestore still holds it.
- Suggested action: With owner approval (this reverses ADR 0034 section 11):
- Keep session_id in sessionStorage, wrapped in try/catch, so a reload or tab discard resumes the conversation. Reset clears it.
- Add GET /api/sessions/{id}/messages, which reads the checkpointer's messages as text only, so the page can re-render earlier turns with a 'Resumed conversation: N earlier messages (durable store)' notice.
- Add a grader task 'reload mid-conversation, then ask a follow-up' to TEST_PLAN section 10. Run it locally in M6 and live after a forced new revision in M8.
- Finder's home: M6. Coordinator's home: OWNER DECISION (same as G60).

## G24. No example prompt triggers a multi-agent turn; the compound example and every live browser turn used one agent

- REFUTED; verifiers: refuted/nit, refuted/nit; source finder:frontend; area frontend; kind grader_visible_risk.
- Handout: 2.6 'which agent was invoked'; 7.2 'single agent dressed as multi-agent'. Points at risk: 1-3 pts. A grader who judges orchestration and per-turn routing from the page's own examples never sees two or more agents in one turn, which invites the 7.2 'single agent dressed as multi-agent' / hard-coded reading. The risk falls mostly on orchestration (25) and partly on frontend routing visibility.
- Evidence: static/index.html:53-57 lists five examples. The compound one, 'Which PEPs introduced pattern matching, and what does the current Python documentation say about it?', went to agents ['research'] only in m5-live-browser-run2 turn 6 and run3 turn 6. No turn in either live run used two or more agents. T-UI-02 (TEST_PLAN:68) requires a browser run of 'research, data, and multi-agent queries'. The M5 completion cites live run 2 plus the doubles run for T-UI-02, so its multi-agent part rests only on doubles (m5-browser-doubles-v2: 'Data Agent -> Summary Agent'). M4 live evidence shows a query that does fan out: 'How many Standards Track PEPs are currently Accepted, and what problem does PEP 701 solve?' went to data then research (m4-live-20261027T080108Z.json).
- Suggested action: - Add or replace an example with a query proven live to need two agents (for example the M4 multi-agent query: a count plus an explanation). Do not present the pattern-matching example as compound.
- In the M6 local grader-task run and in M8 GT-08/T-LIVE-04, click the page's own multi-agent example and record that the routing box shows 'Agents invoked: X -> Y' with both providers.
- Finder's home: M6. Coordinator's home: refuted.

## G25. The 'no node_modules in the image' clause is never checked against a built image

- CONFIRMED; verifiers: confirmed/nit, confirmed/nit; source finder:frontend; area frontend; kind planned_but_check_insufficient.
- Handout: 2.6 'no node_modules in the container image'. Points at risk: 0-1 pt. The current risk is low: the export has no node_modules or package.json, and test_page_render.py uses the system node only. But no check proves the clause for the shipped image.
- Evidence: TEST_PLAN:67: T-UI-01 inspects 'static files and image contents' but is scheduled for M5 only, before any image existed. MILESTONES M7 (lines 107-113) lists UI-08 but its exit checks are T-CON-01, T-CON-02 and T-SEC-02. The T-CON-01 criteria (TEST_PLAN:102) and T-CON-02 criteria (TEST_PLAN:103: index present, no .env or keys) say nothing about node_modules, framework bundles or build output.
- Suggested action: Add 'T-UI-01 (image part)' to M7's exit checks. List the built image's filesystem and assert:
- no node_modules, package.json, package-lock.json, dist/ or *.map;
- static/ holds exactly index.html, app.js and styles.css.
In M8, also check that the deployed /static assets match the repository's static/ files byte for byte.
- Finder's home: M7. Coordinator's home: M7.

## G26. Routing table's 'Why' column is clipped below about 1150 px viewport width

- CONFIRMED; verifiers: confirmed/minor, confirmed/minor; source finder:frontend; area frontend; kind grader_visible_risk.
- Handout: 2.6 'which LLM provider was routed to, why'. Points at risk: 0-1 pt. The rubric-critical 'why' is cut off mid-word on a laptop-width or split-screen browser. The trace still shows the full reason.
- Evidence: Probe at a 1024x768 viewport: the .table-wrap clientWidth was 410 and scrollWidth 491, so the Why column ran past the edge and needed a hidden horizontal scroll. The same clipping showed at 800 px. Causes:
- styles.css:143 fixes the side panel at minmax(320px,460px) until the 960px breakpoint (:149);
- :255 sets overflow-x:auto;
- :264 gives td.why min-width 14rem.
Also, app.js:762 cuts each reason to 260 characters with '...'; the full text is only in a hover title, which touch devices cannot show.
- Suggested action: Let the routing table wrap within the chat column: drop the Why min-width, or stack each call as provider/model, then rule, then a full-width why line, below about 1200 px. Show the full reason on click or in a details element instead of a hover-only title. Recheck at 1024 and 1280 px in the M6 page pass.
- Finder's home: M6. Coordinator's home: a2-m6-ui page.

## G27. In an all-providers-down turn, the trace says 'Turn completed' while the page reports an error

- CONFIRMED; verifiers: confirmed/minor, confirmed/nit; source finder:frontend; area frontend; kind grader_visible_risk.
- Handout: 7.2 'Trace log exists but is inscrutable'. Points at risk: 0-1 pt. This only shows when every provider fails at grading time (credits or keys), but then the grader reads contradictory status lines. R26 covers only the graph-crash path, not this one.
- Evidence: No-key probe (probes/frontend/chat1.json): the turn_end trace has status 'completed' and answer_status 'fallback', then comes an error frame (code providers_unavailable) and done with status 'error'. app.js:512-516 renders turn_end as 'Turn completed: ...', while finishStatus (app.js:926) shows 'Finished with an error' and an error box. src/api/chat.py:149-168 escalates to an error after turn_end has already been sent.
- Suggested action: Fold this into the R26 page fix. When done.status is 'error' or answer_status is 'fallback', relabel the turn_end row (for example 'Turn ended without a model answer'). Alternatively, have the graph emit turn_end status 'error' when the answer is a fallback and no agent produced a result. Add a page-render test for that case.
- Finder's home: M6. Coordinator's home: a2-m6-ui page (+ M6 if the backend label is wrong).

## G28. Fresh-project deploy check runs only in the preconfigured shared project

- CONFIRMED; verifiers: confirmed/minor, confirmed/minor; source finder:deployment; area deployment; kind planned_but_check_insufficient.
- Handout: 7.2: deploy commands a TA can run against a fresh GCP project. Points at risk: Partial credit on the README/fresh-project bullet of Deployment, about 1-3 of 15, if a TA's run fails at build or deploy
- Evidence: TEST_PLAN.md:104 T-DEP-01 'Walk the README commands as a checklist and record which ran' / 'run at least once'. ADR 0010 rule 4 (line 33) requires fresh-project reproducibility, but line 48 records that a 'true fresh-project rehearsal' was 'Not chosen'. gcp-project-check-20261025.json shows run, cloudbuild, artifactregistry, iam and datastore APIs already enabled, plus an existing AR repo 'csci599', billing, and gcloud auth. In that project the enable, create and grant steps are no-ops, so an omitted step cannot be detected. Fresh-project failures this run cannot show: the Cloud Build build service account lacking roles in new projects (no automatic Editor grant), giving PERMISSION_DENIED on 'gcloud builds submit'; service agents not yet provisioned right after 'gcloud services enable'; a TA's project whose (default) database already exists in Datastore mode; missing secretAccessor on each secret for the runtime SA; missing iam.serviceAccountUser for the deployer.
- Suggested action: With owner approval, run README plus deploy.sh once against a throwaway new project, record it as T-DEP-01 evidence, then delete the project. Failing that, change T-DEP-01's pass criterion to 'each step shown non-no-op or run from an empty project'. In deploy.sh: grant the build SA roles explicitly (or pass --service-account to builds submit); wait and retry after enabling APIs; create a named Firestore database (for example csci599-a2, set through FIRESTORE_DATABASE) instead of relying on (default); add a value-free preflight that checks every prerequisite and prints the exact fix.
- Finder's home: M8. Coordinator's home: M8.

## G29. A TA deploying from the source ZIP has no index, and no check covers ZIP to index build to image

- CONFIRMED; verifiers: confirmed/major, confirmed/minor; source finder:deployment; area deployment; kind not_met_unplanned.
- Handout: 5.2 exclude 'generated vector-index artifacts'; 7.2 TA-runnable deploy commands. Points at risk: Part of the fresh-project README bullet (1-3), plus RAG answers degraded on a TA-built deployment
- Evidence: .gitignore:104-105 ignore chroma_index/ and **/data/generated/. SUB-02 (REQUIREMENTS.md:107) and T-PKG-02 (TEST_PLAN.md:134) exclude the generated index from the ZIP. DEP-04 (REQUIREMENTS.md:80) lists 'enablement, IAM, store, secret, build, deploy, and verify' but not the paid index build ('python -m src.rag.ingest build', which needs OPENAI_API_KEY and the corpus fetch), build-db, or verify_index. T-PKG-03 (TEST_PLAN.md:135) only reproduces 'install; test; run' locally. The image needs chroma_index (254 MiB) and data/generated/peps.sqlite (28 MiB). With the handout's 'COPY . .' shape, a missing index builds silently and the deployed RAG path degrades.
- Suggested action: Start the README deploy section with corpus fetch, ingest build (with its cost), build-db and verify_index. Have the Dockerfile COPY chroma_index/ and data/generated/ explicitly and fail the build when chroma.sqlite3 or peps.sqlite is missing. Extend T-PKG-03 (or T-DEP-01) to go from the extracted ZIP through the index build to a local image that passes T-CON-02.
- Finder's home: M7. Coordinator's home: M7.

## G30. No check covers the Cloud Build upload context: .gitignore inheritance drops the index, and .env/.venv can be uploaded

- CONFIRMED; verifiers: confirmed/minor, confirmed/minor; source finder:deployment; area deployment; kind planned_but_check_insufficient.
- Handout: 7.2: credentials are managed outside source code; 4.5 gcloud builds submit. Points at risk: 0-2: an image without the index found only at T-LIVE-01, or a key-bearing .env uploaded to the Cloud Build GCS bucket
- Evidence: .gitignore:104-105 exclude the generated index. When no .gcloudignore exists, 'gcloud builds submit' generates a default one that includes .gitignore, so the index is not uploaded. Conversely, a hand-written .gcloudignore that re-includes generated files must still exclude .env, .venv (829 MiB in this export) and .git. T-CON-02 (TEST_PLAN.md:103) uses a local docker build, which reads .dockerignore only. T-SEC-02 (:93) scans image layers and Cloud Run config only. Nothing inspects the uploaded source tarball, although assignment AGENTS.md (Security section) requires excluding secrets from 'cloud upload contexts'. M7 lists .gcloudignore as a deliverable but no check reads it.
- Suggested action: Add an offline assertion on 'gcloud meta list-files-for-upload' (it only lists files locally) to T-CON-01/T-SEC-02. The list must contain chroma_index/chroma.sqlite3 and data/generated/peps.sqlite, and must not contain .env*, .venv/, .git/ or credential patterns. Run it before the first builds submit.
- Finder's home: M7. Coordinator's home: M7.

## G31. Durable memory is invisible to a grader: every page load starts a new session with no restore

- DISPUTED; verifiers: confirmed/minor, refuted/nit; source finder:deployment; area deployment; kind grader_visible_risk.
- Handout: 7.2 partial: claims durable multi-turn state but stores it only in process memory. Points at risk: 1-3: a grader who reloads or returns in a new tab sees no memory and may score the claim as in-process
- Evidence: static/app.js:1193 sets 'state.sessionId = newSessionId()' on every load, and app.js has 0 uses of localStorage or sessionStorage. No route returns a stored conversation: the routes are /, /health, /api/chat and /api/chunks only (src/api/app.py:410-488), and the transcript lives only in the DOM. GT-05, GT-13 and T-LIVE-07 (TEST_PLAN.md:112,150,158) test follow-ups only inside one open tab. The only durability signal is a 'durable' flag in trace rows.
- Suggested action: Keep the session id in sessionStorage (or localStorage with a visible New conversation control). Add GET /api/sessions/{id} that rebuilds the transcript from the Firestore checkpoint. Show 'Memory: Firestore (durable), N earlier messages' in the routing card. Add a GT row 'reload after instance replacement; the conversation is still there' and verify it in T-LIVE-07. State the claim's exact scope in architecture.md.
- Finder's home: M6. Coordinator's home: OWNER DECISION (same as G60).

## G32. T-LIVE-07 cannot show which instance or revision served each turn

- DISPUTED; verifiers: confirmed/minor, refuted/nit; source finder:deployment; area deployment; kind planned_but_check_insufficient.
- Handout: 4.6: verify that state survives instance replacement/restart. Points at risk: 1-2 on the durable-state bullet: the evidence cannot show 'not merely consecutive requests to one process'
- Evidence: A grep for K_REVISION or an instance id in src, main.py and static finds nothing; only K_SERVICE in main.py:45. /health carries only started_at (src/api/health.py:119-126). state_load/state_save carry only the checkpointer name and the durable flag (src/graph/runner.py:63-64). T-LIVE-07 (TEST_PLAN.md:112) passes on 'Follow-up uses turn 1 context; store read is traced'. The 'scale to zero' variant (IMPLEMENTATION_PLAN.md:243) cannot be confirmed from outside without an identity.
- Suggested action: Add K_REVISION and a per-process instance id (a uuid made at startup) to /health, to the state_load/state_save trace events, and to the routing card. T-LIVE-07 should require: different instance ids between turn 1 and the follow-up (and a different revision in the redeploy variant); state_load showing AsyncFirestoreSaver, durable=true and messages>0; a value-free read of the thread document. Run both the redeploy and the idle scale-to-zero variants.
- Finder's home: M6. Coordinator's home: M6.

## G33. Memory sizing has no check under Cloud Run's memory-backed filesystem, and Chroma rewrites chroma.sqlite3 on read

- CONFIRMED; verifiers: confirmed/minor, confirmed/minor; source finder:deployment; area deployment; kind planned_but_check_insufficient.
- Handout: 7.2 partial: Cold-start behavior causes visible failures; 4.5 --memory 1Gi. Points at risk: 0-2: an out-of-memory restart under load or after a fallback copy means dropped streams
- Evidence: Probe probes/deployment/index_w_sha_before.txt vs index_w_sha_after.txt: one open of a writable copy plus the warm-up probe query changed chroma.sqlite3's sha (aa2c9ef2 to ecc6de6b) at an unchanged size of 161,312,768 bytes. On Cloud Run the writable layer is memory, so this file is likely copied whole into memory even with COPY --chown. src/rag/store.py:13-14 assumes a writable index avoids that memory cost. The read-only fallback adds a 254.3 MiB copy (index_mem_readonly.out). Measured macOS RSS: about 215 MiB after opening the index and querying (index_mem_writable.out); about 260 MiB after the provider SDK and Firestore imports (coldstart_probe.out); both before any turn and before concurrency 10. IMPLEMENTATION_PLAN.md:252-253 says 'memory sized from the measured index (1 GiB minimum)', but T-DEP-02 (TEST_PLAN.md:105) only reads the setting and T-CON-02 runs on Docker's disk-backed overlay.
- Suggested action: In M7, run the image with --memory=1g through the native suites. In M8, after T-LIVE-06 and the live T-REL-02 run, read Cloud Run's container memory utilization metric and record the peak. Size --memory with at least 30% headroom (2Gi is likely safer), and record the measured basis in the deployment ADR.
- Finder's home: M8. Coordinator's home: M8.

## G34. Nothing keeps the URL answering through the grading window

- CONFIRMED; verifiers: confirmed/major, confirmed/major; source finder:deployment; area deployment; kind planned_but_check_insufficient.
- Handout: 7.2 no credit: Deployment URL returns errors or does not respond. Points at risk: Most or all of the 15 Deployment points (and live proof for other criteria) if the service breaks while being graded; expected 1-5
- Evidence: DEP-09 (REQUIREMENTS.md:85) says the URL is 'monitored before submission and after the deadline window', but its only check, T-LIVE-01 (TEST_PLAN.md:106), runs in M8 and M10. MILESTONES.md:143 plans a final check only 'on the day of submission'. /health answers 200 even when degraded (src/api/app.py:421-442), so a plain uptime probe misses degradation. R23 (in flight) notes a revoked Tavily key reads ok until the first web call. Risks after submission: provider spend caps (IMPLEMENTATION_PLAN.md:324 'provider-side spend limits'), Tavily plan credits, education credit or billing, model retirement, and a public unauthenticated URL with no rate limit spending credit.
- Suggested action: Add a post-submission check: a Cloud Monitoring uptime check on /health with a content matcher for '"status":"ok"' and an email alert, plus a billing budget alert. Run dated manual or scheduled RAG and web smoke queries through the regrade window and log them as evidence. Size keys and spend caps for grader traffic, and document the response steps (rotate a key, raise a cap).
- Finder's home: M10. Coordinator's home: M10.

## G35. Stock Gitleaks on the source tree reports 246 'leaks' in planning/events

- CONFIRMED; verifiers: confirmed/minor, confirmed/minor; source finder:deployment; area deployment; kind grader_visible_risk.
- Handout: 7.2: Environment variables and credentials are managed outside source code. Points at risk: 0-2: a TA scanning the ZIP with a default scanner sees 'leaks found: 246' against the credentials bullet
- Evidence: probes/deployment/gitleaks-default.log: gitleaks 8.30.1 'dir' with default rules only, run on the export, prints 'leaks found: 246'. All 246 are generic-api-key in planning/events (gitleaks-default.json). With the repo's own config (.gitleaks.toml:16-31 allowlist) it prints 'no leaks found'. T-PKG-02 (TEST_PLAN.md:134) does not say which config it uses. ADR 0038 decision 1 already says the A1 workflow will show these findings.
- Suggested action: Run T-PKG-02 with stock rules and no repository allowlist, since that is what a TA would run. Either leave the pre-ADR-0037 recorder event files out of the ZIP (they are ledger records, not deliverables), or ship a short note naming them as reviewed file digests that points to m5-scanner-review.
- Finder's home: M10. Coordinator's home: M10.

## G36. A secret with a trailing newline breaks every provider and Tavily call

- DISPUTED; verifiers: confirmed/minor, refuted/nit; source finder:deployment; area deployment; kind not_met_unplanned.
- Handout: 4.5: Add environment variables; 7.2 credentials managed outside source code. Points at risk: 0-2: a live or TA deployment where every LLM call fails while /health shows the keys configured
- Evidence: src/config.py:46-51 and :76 declare SecretStr key fields with no whitespace strip. probes/deployment/secret_newline_probe.out: OPENAI_API_KEY='...\n' is kept verbatim, and tavily_endpoint() contains %0A. header_newline_probe.out: httpx raises LocalProtocolError when it sends that bearer header. A secret created with 'echo "$KEY" | gcloud secrets create --data-file=-', a common pattern a TA may use, carries this newline. Neither D6 nor any M8 check mentions it.
- Suggested action: Add a Settings validator that strips surrounding whitespace from every key field, with a unit test. Use printf '%s' in deploy.sh and the README when creating secret versions. Make T-LIVE-01 assert that one call per provider succeeds, not only the configured flags.
- Finder's home: M8. Coordinator's home: M6 code (pre-freeze).

## G37. The cold-start check is one forced sample and does not cover a cold start where POST /api/chat is the first request

- DISPUTED; verifiers: confirmed/minor, refuted/nit; source finder:deployment; area deployment; kind planned_but_check_insufficient.
- Handout: 7.2: Deployment handles cold-start behavior without request failure. Points at risk: 0-2 on the cold-start bullet
- Evidence: T-LIVE-06 (TEST_PLAN.md:111) is a single forced new instance with pass criterion 'Request succeeds'. GT-01 (:146) covers opening the URL after idle. A grader who leaves the page open past Cloud Run's idle period sends POST /api/chat as the first request to a new instance. That turn runs while the background warm-up (src/api/app.py:295-318) opens the 254 MiB index and runs Tavily discovery, and it makes the first Firestore read of the instance. The deploy settings (IMPLEMENTATION_PLAN.md:251-254) do not include --cpu-boost.
- Suggested action: Define T-LIVE-06 as at least three cold starts for each entry path: GET / first, and POST /api/chat first from an already-open page. Include a web-route turn and a follow-up turn, each ending with done and no error frame. Record TTFT for M9. Evaluate --cpu-boost and record its effect.
- Finder's home: M8. Coordinator's home: M8.

## G38. T-DEP-02 omits public access, state backend, secret wiring and the scaling rationale

- DISPUTED; verifiers: confirmed/minor, refuted/nit; source finder:deployment; area deployment; kind planned_but_check_insufficient.
- Handout: 4.5: Adjust based on your state-store design; 4.3 request timeout. Points at risk: 0-1: settings drift, and a 'documented and justified' clause with no check
- Evidence: T-DEP-02 (TEST_PLAN.md:105) checks only timeout, concurrency, instances, memory and probe 'as documented'. DEP-11 (REQUIREMENTS.md:87) requires concurrency and the instance cap to be 'documented and justified', but neither of its checks reads any document, and the T-DOC-01 and T-DOC-07 checklists (TEST_PLAN.md:120,126) do not mention scaling settings. The deploy settings at IMPLEMENTATION_PLAN.md:251-253 omit --allow-unauthenticated. The criterion 'covers the turn deadline' understates the real outer limit: TURN_DEADLINE 240 s + STREAM_GRACE 20 s (src/api/chat.py:48) + CANCEL_WAIT 5 s = 265 s before any cold-start wait, against a 300 s timeout.
- Suggested action: Extend T-DEP-02 with value-free reads of: allUsers roles/run.invoker, plus an unauthenticated curl from a clean client; STATE_BACKEND=firestore and FIRESTORE_DATABASE on the revision; keys referenced as secretKeyRef, not literal values; runtime SA csci599-a2-runtime; timeoutSeconds of at least deadline + grace + cancel wait + a cold-start allowance. Add 'deployment settings and rationale' to the T-DOC-01 or T-DOC-07 checklist.
- Finder's home: M8. Coordinator's home: M8.

## G39. The one-turn-per-session gate is per process, so turns on two instances can write the same Firestore thread

- DISPUTED; verifiers: confirmed/minor, already_planned/nit; source finder:deployment; area deployment; kind not_met_unplanned.
- Handout: 4.5: per-user orchestration state and provider rate limits argue against blindly maximizing concurrency. Points at risk: 0-1: a rare lost turn from conversation memory after Stop-and-resend when traffic spreads across instances
- Evidence: SessionGate is an in-process dict (src/api/app.py:195-222) entered at :453. The plan allows up to 3 instances (IMPLEMENTATION_PLAN.md:252) and has no --session-affinity. The page's Stop-then-resend relies on a 409 from this gate (R16). A resend routed to another instance runs while the cancelled turn may still finish on the first (R7: a model call can outlive Stop). Both then write checkpoints for one thread_id, and the latest checkpoint can drop one turn's messages. None of the 31 carried M6 findings covers this.
- Suggested action: Add --session-affinity to deploy.sh (cheap, best effort). Either back the gate with a per-session Firestore lease (create-if-absent with an expiry inside a transaction), or document the limitation in the architecture doc's concurrency rationale. Add a fault-matrix case: two same-session requests to two app processes that share the emulator.
- Finder's home: M6. Coordinator's home: M6 disposition.

## G40. After a cold start on Cloud Run, the background Tavily discovery can time out and block live web search for 60 s, so the grader's first web query fails

- CONFIRMED; verifiers: confirmed/major, confirmed/minor; source finder:mcp; area mcp; kind grader_visible_risk.
- Handout: 7.2 Deployment: cold-start visible failures; MCP: integration not exercised. Points at risk: MCP 3-5 of 10 if the grader's MCP check lands in the window; also Deployment 3-5 (cold-start partial-credit trap). How likely this is depends on Cloud Run's default request-based CPU throttling, which is plausible but not yet measured.
- Evidence: src/api/app.py:353-358 starts _warm_up as a background task, and uvicorn starts serving at the yield. _warm_up opens the index and checks it, then calls tavily.discover() at app.py:314. The only request that wakes a fresh instance (GET /, then the static files and /health) finishes in milliseconds, so Cloud Run will normally throttle CPU while the discovery is still running. src/mcp/tavily.py:555-566: asyncio.timeout(15 s) is measured on wall-clock monotonic time, and an expiry calls _mark_unavailable, which sets a 60 s retry_at (lines 589-593). After that, call() returns 'unavailable' at lines 539-540 and 695-706 without trying again. Probe A (probes/mcp/probe_mcp.out): warm-up gives 'TavilyUnavailable: timeout'; the first request then gets status=unavailable, attempts=0, 0.0 ms, and the loader is never called again. ADR 0034 section 8 accepts the 60 s window after a failed discovery, but nothing in the planning files mentions CPU allocation or throttling (grep: no hits). IMPLEMENTATION_PLAN 3.9 sets no CPU-allocation flag. T-LIVE-06 and GT-01 only require that the 'first query succeeds'; neither asks for a web query some seconds after the page loads on a new instance.
- Suggested action: Decide this in the M8 deployment ADR. Options, best kept together: (a) deploy with --no-cpu-throttling, or run a bounded warm-up before the server starts accepting requests, which also gets the startup CPU boost; (b) do not open the 60 s unavailable window when the failure is a background-warm-up discovery timeout, so the first request discovers again at once. Add a live check to T-LIVE-06/GT-01: on a forced new instance, load the page, wait 30-60 s idle, ask the web example question; pass only if tavily_search returns ok. Add an offline test that reproduces probe A.
- Finder's home: M8. Coordinator's home: M6 code (pre-freeze: no 60 s block after a warm-up discovery timeout) + M8 (CPU settings).

## G41. The page does not show the MCP sharing: no example query sends the Summary Agent to tavily_search, and the trace shows one turn at a time

- DISPUTED; verifiers: confirmed/minor, refuted/minor; source finder:mcp; area mcp; kind grader_visible_risk.
- Handout: 7.2 MCP: 'Same MCP tool invoked by different agents in different contexts'. Points at risk: 2-5 of 10: a grader who uses the example buttons sees only the Research Agent use MCP, which matches the partial-credit trap 'second agent does not participate'.
- Evidence: static/index.html:53-57: the only web example, 'What is new in the latest Python release?', goes to the Research Agent (supervisor rule 1, src/graph/supervisor.py:80-84; M5 browser run3 turn 4: research, 6 tavily_search calls and 1 tavily_extract). 'Summarize PEP 572.' goes to Summary with get_document only. The only queries known to bring in Summary's tavily_search are typed ones ('Summarize this week's news coverage...', run3 turn 5). static/app.js:596 renderTrace and 707 selectTurn show the trace of the selected turn only, so the two agents' calls never appear together. renderRouting (app.js:717-800) lists agents and LLM routes but not the tools or MCP calls per agent. /health tavily_mcp (src/graph/health.py:64; probe C) has no shared_by field or per-agent call counts. Live, a single turn where both agents call tavily_search has never been shown; only the offline double in tests/app/test_mcp_sharing.py does that. No page or doc change for this exists in M6's carried items (R13-R29) or in M10.
- Suggested action: In M6's page plan change: (1) add an example button that sends Summary to the web, e.g. 'Summarize this week's news coverage of Python packaging.'; (2) add a compound example and prove live that it calls both Research and Summary tavily_search in one turn, so one trace shows the sharing; (3) show tools used per agent in the routing box, with an 'MCP: tavily_search' tag; (4) add bound_to: [research, summary] and per-agent call counts to the /health tavily_mcp component. Re-run T-UI-02/03 in the browser.
- Finder's home: M6. Coordinator's home: M6 page examples via a2-m6-ui.

## G42. T-LIVE-08 and the grader-task list are too weak to prove 'different agents, different contexts' on the deployed URL

- CONFIRMED; verifiers: confirmed/minor, confirmed/minor; source finder:mcp; area mcp; kind planned_but_check_insufficient.
- Handout: 7.2 MCP: 'Integration exists but is not exercised by the deployed system'. Points at risk: 1-3 of 10: the evidence could pass on the author's own practiced queries while the summary-web path fails for a grader's wording, or while calls came back unavailable.
- Evidence: TEST_PLAN.md:113. T-LIVE-08 asks only for 'Queries that trigger Research and Summary web use' and 'tavily_search called by both agents in live traces'. It does not require: status ok with result_count > 0; that the frames come from the deployed URL's SSE stream rather than an in-process run; different subtasks or arguments; or wording not used in development. The M4 live_check criterion (src/graph/live_check.py:610-623) does require status ok, but the plan row does not. All 7 M4 runs used the same dev query, 'Summarize this week's news coverage of Python packaging.' (dev_live_queries_v3). The only other wording on record is M5 run3 turn 5. The GT list (TEST_PLAN.md:146-160) has no 'summarize recent web coverage' task: GT-03 goes to Research, GT-07 is a document summary. The held-out protocol (section 11) does not require an MCP-sharing case.
- Suggested action: Sharpen T-LIVE-08's pass rule. Run it through scripts/verify_live.py against the Cloud Run URL, read the SSE trace frames, and require mcp_tool_call tool=tavily_search, status=ok and result_count > 0 for both agents. The two calls must have different subtasks and arguments, and the Summary answer must cite [W#] from its own call. Include at least 3 web-summary paraphrases that were not used in development, plus one compound turn that calls both agents. Add a GT-16 'summarize recent news on X' row and run it in M6 and M8.
- Finder's home: M8. Coordinator's home: M8.

## G43. Monitoring during the grading window never calls Tavily, so a quota, rate-limit or key failure would go unnoticed

- CONFIRMED; verifiers: confirmed/minor, confirmed/minor; source finder:mcp; area mcp; kind planned_but_check_insufficient.
- Handout: 5.1 'responds to arbitrary reasonable queries'; 7.2 MCP 'not exercised by the deployed system'. Points at risk: 1-3 of 10, low-to-moderate likelihood: if the Tavily plan runs out (HTTP 432/433) or hits rate limits while graders are testing, every web answer says 'Live web search failed' and the sharing is not visible.
- Evidence: REQUIREMENTS.md:85 (DEP-09) relies on T-LIVE-01 (TEST_PLAN.md:106: 'Health 200, page loads, RAG answer with citations'), which never calls Tavily. /health shows the Tavily state only after a call (src/graph/health.py:22-27; R23, in flight, covers only an invalid key). One example button already uses 7 Tavily calls in a single turn (m5-live-browser-run3 turn 4), and Research often sets search_depth=advanced. Two of the seven M4 runs got HTTP 429 on the first call (m4-live 052455Z and 074910Z; ADR 0033). The M9 evaluation and held-out runs will also spend Tavily credits. No planning file mentions Tavily quota or grading-window headroom (grep: no hits).
- Suggested action: Add one web-summary turn on the deployed URL to the pre-submission and post-deadline monitoring (T-LIVE-01 or a new check), requiring tavily_search status ok. In M9 cost_analysis, record Tavily credits per query type and compare the plan's remaining credits with M9 plus grading load. Schedule a credit check before the submission day.
- Finder's home: M8. Coordinator's home: M8.

## G44. The docs claim every Tavily call emits mcp_tool_call, but a call cut short by the agent's tool time limit is traced as a plain tool_call

- CONFIRMED; verifiers: confirmed/minor, confirmed/nit; source finder:mcp; area mcp; kind claimed_but_not_holding.
- Handout: 7.2 MCP: tool-sharing rationale documented; trace inspectability. Points at risk: 0-1: an edge case near the turn deadline. The trace row reads 'Tool call ... ran tavily_search', not 'MCP tool call', and has no server or endpoint fields.
- Evidence: docs/sections/orchestration.md:158 says 'Every call emits an mcp_tool_call trace event naming the agent, server, endpoint'. src/agents/agent.py:320-348: _bounded() catches TimeoutError and returns a ToolOutput whose trace_type defaults to 'tool_call'. _tool_seconds() drops below TAVILY_CALL_TIMEOUT_SECONDS (30 s) once fewer than 31 s remain before the worker deadline. Probe B: the emitted event is type=tool_call, agent=summary, tool=tavily_search, server=None, endpoint=None, error_kind=tool_timeout. The cancelled call is also not counted by TavilyMCP's failure state.
- Suggested action: In the M6 fault matrix, make _bounded keep the tool's trace type: emit mcp_tool_call with server, endpoint and status=timeout for Tavily tools. Or reword the doc sentence. Add a test with the deadline close.
- Finder's home: M6. Coordinator's home: M6 code/docs.

## G45. The rationale does not explain that agents bind a fixed proxy schema, so a reader of the code may conclude agents never use the MCP tools

- REFUTED; verifiers: refuted/nit, refuted/nit; source finder:mcp; area mcp; kind grader_visible_risk.
- Handout: 7.2 MCP: 'MCP servers exposed as tools accessible to two or more agents'. Points at risk: 0-2: a grader reading src/agents/tools.py may count tavily_search as a local function rather than an exposed MCP tool.
- Evidence: src/agents/tools.py:134-145: as_langchain_tool() binds a StructuredTool with the app-defined TavilySearchArgs and a coroutine that raises 'Agent tools are executed by the agent loop'. The real MCP tool from load_mcp_tools is invoked only inside TavilyMCP.call (src/mcp/tavily.py:524-533, 643-649). ADR 0023 section 6 item 3 and its 'Binding the discovered MCP tools directly' alternative explain this, but docs/sections/orchestration.md section 4 (the planned source for architecture.md) does not. _allowed_arguments (tavily.py:438-445) silently drops any argument the server's schema stops defining, e.g. Summary's time_range, so the agent's context could change without any notice. T-DOC-05 asks only for 'Section present and accurate'.
- Suggested action: In the architecture.md MCP section, explain the proxy design: one shared MCP client, the fixed schema and why (bindings stay visible when Tavily is down, arguments are bounded), and the per-call path to the discovered tool. Include a short excerpt of both agents' mcp_tool_call events from the deployed URL with the queries to reproduce them. Also emit a notice or trace field when the discovered schema drops an argument.
- Finder's home: M10. Coordinator's home: M10.

## G46. docs/architecture.md is unbuilt and every doc drift test reads docs/sections, so the graded file is never checked

- DISPUTED; verifiers: confirmed/minor, already_planned/nit; source finder:deliverables; area deliverables; kind planned_but_check_insufficient.
- Handout: Section 5.3 'docs/architecture.md covering'; Section 7.2 'State schema documented in docs/architecture.md'. Points at risk: 2-6 pts in total. Several clauses are graded against docs/architecture.md specifically: orchestration (state schema), routing (rationale), MCP (tool-sharing rationale) and RAG (chunking strategy). Credit is at risk if the file links out to docs/sections or falls out of date after M6 state changes or the R24 decision.
- Evidence: All four drift tests read the section files, not the graded file: tests/app/test_orchestration_doc.py:15, tests/app/test_rag_docs.py:15, src/llm/docs_check.py:20 and tests/app/test_api_sse.py:335 read docs/sections/*.md. docs/architecture.md does not exist at d528e58. ADR 0020 says only that M10 'must keep the architecture document's table in sync'. TEST_PLAN T-DOC-02/03/04 do not name the file they compare, and T-DOC-01 is a manual review checklist. The only current diagram (docs/sections/orchestration.md:13-29) shows graph nodes and tools. It does not show the browser/FastAPI SSE path, the router and its providers, or the Firestore checkpointer, and no state fields are annotated. Section 5.3 asks for 'communication paths, and relevant state schema' in the diagram.
- Suggested action: 1. Make docs/architecture.md self-contained: every Section 5.3 bullet, the state schema, the per-agent model and provider table, and the MCP rationale should be inline, not links to docs/sections. 2. Copy the <!-- ...:begin/end --> marked tables into docs/architecture.md and re-point the four drift tests at it, or generate the file from the sections with a byte-equality test. 3. Draw one full-system Mermaid diagram with the state fields on the routing edges. This is docs-only work that can start now, except the durable-state section (M6). Coordinate file ownership with M6, which edits docs/sections (R12, C1).
- Finder's home: M10. Coordinator's home: M10.

## G47. RAG docs say the LCEL chain runs through the router in production, but only the RAGAS runner calls it, with an unrouted model

- CONFIRMED; verifiers: confirmed/minor, confirmed/minor; source finder:deliverables; area rag; kind claimed_but_not_holding.
- Handout: Section 5.3 'augmentation prompt template'; Section 7.2 'Retrieve -> augment -> generate pipeline implemented cleanly'. Points at risk: 1-3 of RAG's 20 pts. GT-15 has the grader compare the docs with the trace; the documented template and the RAGAS target would not match what the deployed agents do.
- Evidence: build_rag_chain has exactly one caller, src/eval/ragas_eval.py:253, and that caller passes a direct ChatGoogleGenerativeAI or ChatOpenAI from make_generator (ragas_eval.py:134-160), not a RoutedChatModel. The deployed agents use a different template: ROUND_PROMPT = system prompt + AGENT_ROUND_TEMPLATE (src/agents/agent.py:69-70 and :296; src/agents/prompts.py:106), with format_sources blocks. Despite this, docs/sections/rag-pipeline.md:130 says 'the router supplies it from M4 on', docs/sections/orchestration.md:110 says build_rag_chain 'also runs through the router with RoutedChatModel', and the src/agents/routed_model.py:7 docstring makes the same claim. So the RAGAS scores in M9 would measure a standalone chain with a different system prompt, no tool loop, no web sources and no finalize step, not the answers graders see. Probe: probes/deliverables/deliverables-probe.txt.
- Suggested action: 1. In docs/architecture.md, document the production augmentation template (agent system prompts + AGENT_ROUND_TEMPLATE + the <source> block) as the RAG augmentation. Describe build_rag_chain as the standalone evaluation chain. 2. Correct rag-pipeline.md:130, orchestration.md:110 and routed_model.py:7 now (docs-only). 3. Ask the owner to decide before M9: either RAGAS scores deployed Research Agent answers (graph turns over the frozen set, with contexts taken from rag_retrieval trace events), or docs/evaluation.md states plainly that RAGAS scores the standalone chain over the same retriever and source format, and why.
- Finder's home: M10. Coordinator's home: M10.

## G48. Evaluation checks leave three things open: where cost per query appears, how TTFT is defined, and the third routed provider

- PLANNED; verifiers: already_planned/nit, already_planned/nit; source finder:deliverables; area deliverables; kind planned_but_check_insufficient.
- Handout: Section 5.4 'Cost per query'; 'Report time-to-first-token (TTFT)'; 'Comparison across the LLM providers'. Points at risk: 1-3 pts across RAG (RAGAS), routing ('exercised', providers compared) and evaluation.md completeness
- Evidence: Cost: T-EVAL-04's pass criterion does not name docs/evaluation.md, while MILESTONES M9 also produces docs/cost_analysis.md, which the handout does not ask for. Provider comparison: ragas_eval.py:135 says 'Anthropic is not offered here (no dated price)', and :419 allows only google and openai. Yet src/llm/pricing.py already has a dated entry anthropic-claude-sonnet-5-5-standard (2026-10-25), so two price tables exist. Anthropic is the routed long-context tier (summary.long_context, research.long_context), so a per-provider comparison through this runner leaves out one of the three routed providers. TTFT: T-EVAL-03 does not define it (first answer token or first SSE byte). In m4-live-20261027T080108Z.json, first_token_seconds is 4.1-27.9 s and is 90%+ of turn_seconds, against the handout's reference of ~1.5-2 s warm (behavior tied to the open R24 decision). Freeze: TEST_PLAN Section 11 step 1 freezes app sources and 'the evaluator', so editing src/eval after the M6 freeze may change the frozen hashes.
- Suggested action: 1. Tighten T-EVAL-04 so the per-query (and per-role) cost table must appear in docs/evaluation.md; cost_analysis.md can stay as a supplement. 2. In ragas_eval.py, add an Anthropic generator and reuse src/llm/pricing.estimate_cost instead of the local price table. 3. Define TTFT as the first `token` frame, also report first-byte time and first-trace-frame time, make warm p50/p95 the representative figures, report cold start separately, and explain why TTFT is close to turn time (link the R24 decision). These src/eval changes are M9-owned and can start now. Land them before the M6 freeze, or state explicitly in the freeze record that src/eval is excluded.
- Finder's home: M9. Coordinator's home: M9.

## G49. ZIP excludes the index, but no check proves a TA can go from the ZIP to an index, an image and a deployment

- CONFIRMED; verifiers: confirmed/minor, confirmed/minor; source finder:deliverables; area deployment; kind planned_but_check_insufficient.
- Handout: Section 5.2 'generated vector-index artifacts where appropriate'; Section 7.2 'TA can run against a fresh GCP project'. Points at risk: 1-3 pts of deployment (README deploy commands). A TA-built deployment would also run without the index, with degraded RAG.
- Evidence: IMPLEMENTATION_PLAN 3.5 says the index is 'excluded from the ZIP, and baked into the image', and .gitignore:102-105 excludes chroma_index/ (254M) and data/generated/ (35M). The checks do not cover rebuilding it: T-PKG-03 ('install; test; run') does not require rebuilding the index or building the image from the extracted ZIP, and T-DEP-01 lists 'enablement, IAM, store, secret, build, and deploy' with no ingestion step. In the README (lines 49-61), ingestion appears only under local run, and it needs a GitHub fetch, an OpenAI key and paid embeddings (~USD 0.07). Without a .gcloudignore, `gcloud builds submit` reads .gitignore and leaves chroma_index/ and data/generated/ out of the build upload. T-CON-02 builds locally with Docker, which reads .dockerignore, so a Cloud Build upload mistake would show up only in the M8 live checks.
- Suggested action: 1. Start the README deploy section with: corpus verify, `ingest build`, `ingest build-db`, `verify_index`, then the image build. 2. Extend T-PKG-03: from the extracted ZIP, rebuild the index at bounded cost, build the container, and assert the index is present in it. 3. Add an offline check that `gcloud meta list-files-for-upload` includes chroma_index/ and data/generated/ and excludes .env. The packaging tool and the T-PKG tests are new files and can be built now, in parallel with M6 and M7.
- Finder's home: M10. Coordinator's home: M10.

## G50. The fresh-project deploy path is only run on the shared Assignment 1 project, which is already set up

- CONFIRMED; verifiers: confirmed/minor, confirmed/minor; source finder:deliverables; area deployment; kind planned_but_check_insufficient.
- Handout: Section 7.2 'README documents deploy commands that a TA can run against a fresh GCP project'. Points at risk: 2-3 of deployment's 15 pts if a TA hits a step that is missing or that only fails on a new project
- Evidence: ADR 0010 'Alternatives' records that a 'true fresh-project rehearsal' was not chosen; rule 4 only asks that nothing from Assignment 1 is relied on. gcp-project-check-20261025.json shows artifactregistry, cloudbuild and datastore already enabled and Artifact Registry repo `csci599` existing, and ADR 0010 allows reusing that repo. milestones.json M8 says only 'README deploy commands reviewed against a fresh-project checklist'. T-DEP-01 requires each step to be 'run at least once', but on this project the enable and create steps are no-ops or return 'already exists'. So these failures cannot be detected: build service-account roles on a new project, creating the Artifact Registry repo, creating the Firestore database, the secret-accessor binding, and the public invoker binding.
- Suggested action: 1. Have T-DEP-01 record, for each command, whether it changed anything or was a no-op, and treat steps that were only ever no-ops as unproven. 2. Have README/deploy.sh create an Assignment 2 Artifact Registry repo idempotently, grant the build service-account roles explicitly, enable run, cloudbuild, artifactregistry, firestore, secretmanager and iam, create the Firestore database and secrets, and deploy with --allow-unauthenticated. 3. Offer the owner a throwaway-project rehearsal (needs owner approval; delete the project afterwards). The README deploy draft can be written now, alongside the GCP prep.
- Finder's home: M8. Coordinator's home: M8.

## G51. No Brightspace submission checklist for the six Section 5 items

- DISPUTED; verifiers: confirmed/minor, already_planned/nit; source finder:deliverables; area deliverables; kind not_met_unplanned.
- Handout: Section 5 'Submit the following to Brightspace' items 1-6. Points at risk: 0-5 pts. Clauses graded from docs (state schema, routing and MCP rationale, RAGAS numbers) are lost if a grader cannot find a document or the URL in the submission itself.
- Evidence: No planning file mentions Brightspace (grep over planning/*.md, decisions/ and AGENTS.md). SUB-01 refers to a 'submission note' that is defined nowhere. M10's deliverables stop at 'the source ZIP, and the release manifest'. AGENTS.md says 'When and how to submit is the owner's decision', but nothing maps the six listed items to what actually gets uploaded.
- Suggested action: Write an M10 submission checklist now (owner performs the upload): 1. URL in the submission text and in the README. 2. The ZIP. 3. docs/architecture.md, docs/evaluation.md, PROCESS_LOG.md and README.md also attached on their own if the form allows. 4. Record the uploaded ZIP's checksum and check it against the release manifest.
- Finder's home: M10. Coordinator's home: M10.

## G52. Live URL must keep answering through grading, but no window, quota headroom or alerting is defined

- CONFIRMED; verifiers: confirmed/minor, confirmed/minor; source finder:deliverables; area deployment; kind grader_visible_risk.
- Handout: Section 5.1 'publicly accessible, responds to arbitrary reasonable queries'; Section 7.2 'URL returns errors'. Points at risk: Low probability, high impact. A URL that fails to respond is no credit on deployment (15 pts), and the frontend criterion then fails to connect, if a key, quota or spend limit runs out while grading.
- Evidence: DEP-09 says only 'monitored before submission and after the deadline window', with no length or frequency. M10's exit has a single T-LIVE-01 'on the day of submission'. The IMPLEMENTATION_PLAN risk table relies on 'provider-side spend limits set by the owner'. ADR 0033: the earlier Tavily key hit 429s, and Section 3.4 notes that 'Quota and plan terms are volatile'. The service is public and unauthenticated with no per-client limit; max-instances 3 bounds concurrency but not volume.
- Suggested action: 1. Set the availability window: through grade release plus the regrade window (Section 7.3). 2. Add a free Cloud Monitoring uptime check on /health and a daily bounded synthetic query (one RAG, one web) with alerts. 3. Turn on budget alerts. 4. Confirm the Tavily and LLM quotas and spend limits leave headroom for graders. 5. Do not rotate or delete keys or secret versions during that window. 6. State the access and cost information in the README.
- Finder's home: M10. Coordinator's home: M10.

## G53. Submission timing: none of the Section 5 items exists about 9 hours before the assumed due time

- CONFIRMED; verifiers: confirmed/major, confirmed/major; source finder:deliverables; area deliverables; kind grader_visible_risk.
- Handout: Header 'Due date: see Brightspace'; Section 7.3 'Grace days apply.'. Points at risk: The late penalty is set by the syllabus, not the handout. The whole grade is at risk if nothing is submitted by the due time and no grace days are used.
- Evidence: D9 records the due time as 2026-10-27 23:59, assumed US Pacific (06:59Z on Oct 28). At 21:57Z on Oct 27 the probe shows PROCESS_LOG.md, docs/architecture.md, docs/evaluation.md, Dockerfile, deploy.sh and verify_live.py all missing, and nothing deployed; STATUS.md shows M6-M10 pending. ADR 0004 withdrew D14 (grace days). The D9 time zone is an assumption.
- Suggested action: Ask the owner for a recorded submission-timing decision now. Per ADR 0004 this changes no scope or gate. It should cover: the exact Brightspace due time and time zone, whether to use grace days and how many, and whether anything is uploaded at the due time. Meanwhile run the prep that leaves milestone gates unchanged in parallel: packaging tool, README deploy draft, architecture.md assembly, independent authoring of the RAGAS set, the evaluation-runner extension, and the owner's PROCESS_LOG draft.
- Finder's home: M10. Coordinator's home: OWNER DECISION (submission timing).

## G54. README local setup requires uv 0.12.18; there is no pip path from the handout-named requirements.txt

- CONFIRMED; verifiers: confirmed/minor, confirmed/minor; source finder:deliverables; area deliverables; kind grader_visible_risk.
- Handout: Section 5.2 'Include requirements.txt with pinned versions'; Section 5.6 'setup, run instructions'. Points at risk: 0-1 pt. A TA without uv may fail setup at the first step.
- Evidence: README.md:35-42 and :63-68 give uv commands only. requirements.txt is a hashed `uv export --no-dev` (header line 2) and matches the lockfile (probes/deliverables/req-*.txt). T-PKG-03 does not say which install method it uses.
- Suggested action: Add a pip alternative to the README, e.g. `python3.13 -m venv .venv && .venv/bin/pip install --require-hashes -r requirements.txt && .venv/bin/uvicorn main:app --port 8080`. Run T-PKG-03 with both uv and pip.
- Finder's home: M10. Coordinator's home: M10.

## G55. Shared-MCP and multi-agent behaviour cannot be found by a grader: no example query or documented recipe triggers the Summary Agent's tavily_search

- CONFIRMED; verifiers: confirmed/minor, confirmed/minor; source finder:traceability; area mcp; kind grader_visible_risk.
- Handout: 7.2 MCP: 'Same MCP tool invoked by different agents in different contexts'. Points at risk: Partial credit on MCP sharing ('one agent uses ... MCP; second agent does not participate'), about 2-5 of 10. Some orchestration perception risk too, because no example shows a two-agent turn.
- Evidence: - static/index.html:53-57: the five example buttons are PEP 8 naming, the Final count, 'Summarize PEP 572.', latest Python release, and pattern matching plus current docs.
- m5-live-browser-run3-20261027.json: the example-style turns 4 and 6 show tavily_search called only by the Research Agent. The Summary Agent's tavily_search (turn 5) needed a hand-written query, 'Summarize recent news coverage about the Python programming language from the past month.'
- In runs 2 and 3, no turn invoked two agents. The agent sets per turn were research, data, summary, research, summary, research, data, none.
- docs/sections/orchestration.md:152-158 describes the two contexts but gives no reproducible query or captured trace.
- REQUIREMENTS.md:96 MCP-03 asks only 'Rationale section present' (T-DOC-05, review).
- TEST_PLAN.md:113 T-LIVE-08 is run by the owner only, so the grader never sees it.
- Suggested action: In the M6 page plan change (ADR 0040 already takes page items), add an example button that routes to the Summary Agent's web search (for example, recent news on a Python topic) and one compound two-agent example (for example, the M4 'multi-agent' query shape). In M10, put the exact queries plus an excerpt of the captured live trace showing tavily_search by both agents in docs/architecture.md (MCP section) and in the README. Extend T-DOC-05 and T-LIVE-08 to require that documented queries reproduce both callers on the deployed URL. The docs and query part can be drafted now, in parallel with M6.
- Finder's home: M6. Coordinator's home: M6 page examples via a2-m6-ui + M8 evidence.

## G56. No check after submission keeps the URL answering during grading, although DEP-09 promises monitoring 'after the deadline window'

- CONFIRMED; verifiers: confirmed/minor, confirmed/minor; source finder:traceability; area deployment; kind planned_but_check_insufficient.
- Handout: 7.2 Deployment no-credit: 'Deployment URL returns errors or does not respond'. Points at risk: Low probability but severe. If Tavily credits, a provider spend cap, billing credit or a key lapses before grading, deployment gets no credit (15) and the frontend 'does not connect' trap applies. About 2-5 expected, worst case 15+.
- Evidence: - REQUIREMENTS.md:85 DEP-09 says 'monitored before submission and after the deadline window'. Its only check is T-LIVE-01, scheduled in M8 and M10.
- MILESTONES.md:143: M10 runs 'a final live health check (T-LIVE-01) on the day of submission'. No milestone or check exists after M10.
- ADR 0033: two full live runs hit Tavily HTTP 429 on their first call, and the key was swapped for a higher-limit one. Quota and plan exhaustion is therefore a demonstrated failure mode.
- IMPLEMENTATION_PLAN risk register relies on provider-side spend limits, and hitting those makes every answer fail.
- The endpoint is public (--allow-unauthenticated) with no call budget, by design.
- Suggested action: Add a post-submission check (for example T-LIVE-10) and an owner runbook. Run a scheduled or manual verify_live smoke at a fixed cadence until grades post: health, one RAG turn and one web turn with Tavily ok. Before submission, record the remaining Tavily credits, provider spend caps and billing-credit expiry as evidence. Reschedule DEP-09 to include it.
- Finder's home: M10. Coordinator's home: M10.

## G57. T-DEP-01 runs only in the shared, pre-provisioned project, so it cannot prove the README works 'against a fresh GCP project'

- CONFIRMED; verifiers: confirmed/minor, confirmed/minor; source finder:traceability; area deployment; kind planned_but_check_insufficient.
- Handout: 7.2 Deployment: 'README documents deploy commands that a TA can run against a fresh GCP project'. Points at risk: Partial credit on the fresh-project clause, about 1-3 of 15, if a TA's build or deploy fails on a step our project already had.
- Evidence: - ADR 0010: deploy goes to the A1 project csci599-agenticai-510708. run, cloudbuild, artifactregistry, datastore and iam are already enabled, the Artifact Registry repo 'csci599' exists, and default and A1 service accounts exist. The ADR says 'A new project ... would give ... a true fresh-project rehearsal. Not chosen.' (gcp-project-check-20261025.json, enabled_relevant_apis).
- TEST_PLAN.md:104 T-DEP-01's criterion is 'Every required step present and run at least once'. In this project, a missing Cloud Build service-account grant, repo creation step or API enablement still succeeds, so the check cannot detect the omission.
- REQUIREMENTS.md:80 DEP-04 lists the command categories but nothing checks that each one is necessary or sufficient on an empty project.
- Suggested action: Choose one, with the owner. (a) Rehearse deploy.sh plus the README in a throwaway project and record it as T-DEP-01 evidence. (b) Strengthen T-DEP-01 into a step-by-step audit: give each resource the README needs (APIs, Artifact Registry repo, runtime service account and roles, the Cloud Build or compute default service account roles, Firestore database, secrets and secretAccessor, and the allUsers invoker) an explicit create or grant command that runs on new csci599-a2-named resources, never reusing csci599. The README deploy section can be drafted now, in parallel with M6 and M7.
- Finder's home: M8. Coordinator's home: M8.

## G58. The ZIP excludes the index, but no requirement or check covers building it before a deploy from the ZIP

- CONFIRMED; verifiers: confirmed/minor, confirmed/minor; source finder:traceability; area deployment; kind planned_but_check_insufficient.
- Handout: 5.2 ZIP 'excluding ... generated vector-index artifacts'; 2.7 'Container ships ... RAG index'. Points at risk: About 1-3 (DEP-04/SUB-02). A TA deploying from the ZIP gets an image with no corpus or metadata DB, or a failed COPY, unless the README orders fetch, embed and build-db first.
- Evidence: - .gitignore:104-105 excludes chroma_index/ and **/data/generated/.
- TEST_PLAN.md:134 T-PKG-02 requires 'No ... generated index'.
- milestones.json M7: 'Generated index and metadata are present in the image'.
- IMPLEMENTATION_PLAN 3.9: the index is baked into the image.
- REQUIREMENTS.md:80 DEP-04 lists 'enablement, IAM, store, secret, build, deploy, and verify' with no index step.
- docs/sections/rag-pipeline.md:215-225: 'ingest build' downloads the GitHub archive and makes paid OpenAI embedding calls (about USD 0.07), and build-db is a separate command.
- TEST_PLAN.md:135 T-PKG-03 ('install; test; run') does not require building the index, building the image, or deploying from the extracted ZIP.
- T-PKG-02's 'required files present' never lists the handout-required files.
- Suggested action: Add the index fetch, embed, build-db and verify_index steps (with cost and key needs) to DEP-04's command list and to the README deploy order. Extend T-PKG-03 so that from the extracted ZIP it builds the index, builds the image (with the same .gcloudignore/.dockerignore the Cloud Build path uses) and confirms vector_index ok in /health of that image. Enumerate T-PKG-02's required files: requirements.txt, .env.example, README.md, PROCESS_LOG.md, docs/architecture.md, docs/evaluation.md, Dockerfile, deploy.sh, main.py and static/*.
- Finder's home: M10. Coordinator's home: M10.

## G59. The RAGAS runner and the documented LCEL chain are not the pipeline the deployed system runs

- CONFIRMED; verifiers: confirmed/minor, confirmed/minor; source finder:traceability; area rag; kind planned_but_check_insufficient.
- Handout: 7.2 RAG: 'RAGAS metrics reported over a fixed test question set'; 5.3 'augmentation prompt template'. Points at risk: About 1-4 of RAG 20. A grader comparing docs/evaluation.md and architecture.md with the trace sees metrics and a prompt template for a path that no user request runs, with a different generator model and a judge from the generator's provider.
- Evidence: - src/eval/ragas_eval.py:9-10 and :253 generate answers with build_rag_chain and 'an explicitly chosen chat model'. Per :14, the judge is the configured OpenAI model.
- build_rag_chain (src/rag/chain.py:138) has no caller in src/graph, src/agents or src/api, only src/eval/ragas_eval.py and tests.
- Production RAG is the Research Agent's tool loop: search_corpus, then ROUND_PROMPT plus AGENT_ROUND_TEMPLATE (src/agents/agent.py:69, src/agents/prompts.py:106), with the router choosing research.grounded, which is OpenAI gpt-6-sol.
- m2-final-ragas-dry-run-hybrid-20261025.json: generator google gemini-3.8-flash, judge openai gpt-6-sol.
- docs/sections/rag-pipeline.md:130 ('the router supplies it from M4 on') and docs/sections/orchestration.md:110 ('The M2 chain ... also runs through the router') describe no real production call.
- TEST_PLAN.md:128 T-EVAL-01 does not say which pipeline must produce the scored answers and contexts.
- Suggested action: Decide now, in parallel with M6, and record in an ADR: score answers and contexts produced by the deployed graph (Research Agent path: retrieved chunks as contexts, final answer as the response), or clearly label chain-level RAGAS as a component evaluation and add a graph-level run. Prefer a judge whose provider is not the generator's, or disclose the overlap. Add that criterion to T-EVAL-01. Make architecture.md's 'augmentation prompt template' the production agent template. Correct the two doc sentences. The frozen question set with reference answers can be authored now by an independent agent.
- Finder's home: M9. Coordinator's home: M9.

## G60. Durable memory cannot be observed across a page reload: each load starts a new session, so a grader's reload test looks like 'in-process only'

- CONFIRMED; verifiers: confirmed/minor, confirmed/minor; source finder:traceability; area deployment; kind grader_visible_risk.
- Handout: 7.2 Deployment partial: 'claims durable multi-turn state but stores it only in process memory'. Points at risk: About 1-3 of 15 if a grader reloads or returns later and concludes the claimed Firestore memory does not persist.
- Evidence: - static/app.js:1193: state.sessionId = newSessionId() on every page load. :1079 does the same on Reset. No sessionStorage, localStorage or URL parameter keeps it, and the page cannot re-show earlier turns.
- docs/sections/api-and-frontend.md:41: without session_id a new conversation starts.
- T-LIVE-07 (TEST_PLAN.md:112) proves durability only by the owner forcing a replacement in one open tab.
- GT-05 (:150) and GT-13 (:158) cover a same-tab follow-up and Reset. No grader task covers reloading, or coming back after the service scaled to zero.
- Handout 4.4 Papa's rule ties the claim to memory 'across sessions or instance replacement'.
- Suggested action: Choose one in M6, with the owner. (a) Persist session_id per tab (sessionStorage, or ?session= in the URL) and restore the transcript from the checkpoint on load, so a reload continues the conversation. (b) Keep per-load sessions, say so plainly in the UI ('a reload starts a new conversation') and in architecture.md's durable-state section, and show the memory backend (Firestore, durable) per turn. Add a grader task for 'reload, or come back after idle, then follow up' and record its expected behaviour.
- Finder's home: M6. Coordinator's home: OWNER DECISION (reload resumes session), then a2-m6-ui/M6.

## G61. No check ties the submitted ZIP and Cloud Run revision to the build that passed live acceptance; later production changes are only health-checked

- CONFIRMED; verifiers: confirmed/minor, confirmed/minor; source finder:traceability; area cross-cutting; kind planned_but_check_insufficient.
- Handout: 5.1 URL 'responds to arbitrary reasonable queries'; 5.2 'Source code archive'. Points at risk: About 0-3, indirect. If M9 (evaluation-only provider override) or a late R24 fix changes production code after the M8 held-out and grader-task runs, the deployed and zipped code is not the code the evidence covers, and the M10 audit cannot pass the affected rows.
- Evidence: - TEST_PLAN.md:17-18: 'A check passes only when ... produced at a recorded revision'. planning/README.md 'Release linkage' and AGENTS.md release bullets require linking commit, image digest, Cloud Run revision and ZIP checksum, but no check ID verifies this.
- MILESTONES.md:141-143: after M8, M10 re-runs only T-LIVE-01 (health and one RAG answer).
- TEST_PLAN Section 11 rule 4 covers re-verification only after a failed suite, not after other production changes.
- T-EVAL-05 needs an 'evaluation-only override' that is not built yet.
- Suggested action: Add a release-linkage check (for example T-PKG-04). Compare the ZIP's source hashes with the M6/M8 freeze record and with the deployed revision's image digest and source commit. Add a rule to MILESTONES that any production-code change after the M8 acceptance requires a redeploy plus a rerun of T-LIVE-01..09 and the grader tasks, with a fresh held-out suite. Keep M9 evaluation-only code out of the production import path. This can be written now.
- Finder's home: M10. Coordinator's home: M10.

## G62. T-DOC-02/03/04 drift tests check docs/sections/*.md, not docs/architecture.md, which the rubric names

- CONFIRMED; verifiers: confirmed/minor, confirmed/minor; source finder:traceability; area deliverables; kind planned_but_check_insufficient.
- Handout: 7.2 Orchestration: 'State schema documented in docs/architecture.md'; 5.3 routing table. Points at risk: About 1-2 (ORCH-06, ROUTE-03, RAG-02). If architecture.md copies the tables, they can drift silently; if it only links the sections, a literal reading of 'in docs/architecture.md' may fail.
- Evidence: - src/llm/docs_check.py:20 ROUTING_DOC is docs/sections/llm-routing.md.
- tests/app/test_orchestration_doc.py:15 reads docs/sections/orchestration.md, and tests/app/test_api_sse.py:335 reads docs/sections/api-and-frontend.md.
- docs/sections/rag-pipeline.md:3-4 says the section 'will be merged into docs/architecture.md in M10'. ADR 0020:64-67 says only that M10 'must keep the architecture document's table in sync'.
- The M4 v3 completion record claims T-DOC-02 passed against the section file. docs/architecture.md does not exist yet.
- Suggested action: Decide how architecture.md is built: generated from the sections, or with tables embedded between the same begin/end markers. Point the T-DOC-02/03/04 drift tests at docs/architecture.md, or at both files. The assembly can be drafted now, since the M2-M5 sections are stable, and refreshed after M6 adds the Firestore state schema.
- Finder's home: M10. Coordinator's home: M10.

## G63. The 'no node_modules in the container image' clause has no check that inspects the image

- CONFIRMED; verifiers: confirmed/nit, confirmed/nit; source finder:traceability; area frontend; kind planned_but_check_insufficient.
- Handout: 2.6 'no node_modules in the container image'. Points at risk: About 0-1. Trivially true today, since the project has no Node, but UI-08's image half would have no passing evidence in the M10 audit.
- Evidence: - REQUIREMENTS.md:70 UI-08 maps to T-UI-01 and T-CON-01 (M5, M7).
- TEST_PLAN.md:67 T-UI-01 says 'Inspect static files and image contents' but is scheduled only in M5, before any image existed. m5-completion-20261027.json says 'UI-08 met for M5 ... the image part is M7'.
- TEST_PLAN.md:102-103: neither the T-CON-01 nor the T-CON-02 criterion mentions node_modules, framework build output, or static files being served from the image.
- Suggested action: Add 'no node_modules or framework build output in the image; static/ served at /' to the T-CON-02 criterion (or schedule T-UI-01 in M7 too), and record it in the M7 image inspection that is in progress now.
- Finder's home: M7. Coordinator's home: M7.

## G64. The README points graders to an IMPLEMENTATION_PLAN that says nothing is implemented and has a routing table that contradicts the shipped router

- CONFIRMED; verifiers: confirmed/minor, confirmed/minor; source finder:traceability; area deliverables; kind grader_visible_risk.
- Handout: 7.2 Routing: 'Routing rationale documented'; 5.6 README. Points at risk: About 0-2, if planning/ ships in the ZIP and a grader follows README 'Start here' and finds documentation that contradicts the code.
- Evidence: - planning/IMPLEMENTATION_PLAN.md:3: 'Stage: M0 planning. Nothing below is implemented or verified yet.'
- IMPLEMENTATION_PLAN.md:156: research synthesis 'at or under threshold: cheap tier'. The shipped rule is research.grounded on the OpenAI reasoning tier (docs/sections/llm-routing.md routing table, ADR 0022). Section 3.3's state table also lacks turn_id, route_history, sources, notices and final_answer.
- README.md:17 lists it as step 2 of 'Start here'.
- SUB-02/T-PKG-02 do not decide whether planning/ is in the ZIP.
- Suggested action: In M10, either mark IMPLEMENTATION_PLAN.md as a historical M0 proposal superseded by docs/architecture.md and the ADRs (and drop it from README 'Start here'), or leave planning/ out of the ZIP. Add a README/T-DOC-07 checklist item saying every doc linked from the README matches the tested implementation.
- Finder's home: M10. Coordinator's home: M10.

## G65. Traceability blind spots: one requirement row has no check for a milestone it names, and a milestone range is not parsed

- CONFIRMED; verifiers: confirmed/nit, confirmed/nit; source finder:traceability; area cross-cutting; kind planned_but_check_insufficient.
- Handout: 7.1 'Base 100%. No bonus criteria.' (all criteria need traceable evidence). Points at risk: 0 directly; it weakens the M10 audit (T-AUDIT-01) that is meant to catch every other gap.
- Evidence: Output of probes/crosscut/xref.out and ledger.out:
- SEC-03 (REQUIREMENTS.md:130) names M4 and M6, but its only check T-SEC-05 is scheduled only in M6.
- MILESTONES.md:137-138 breaks 'SUB-01 to / SUB-13' across a line, so REQUIREMENT_RANGE (tests/test_traceability.py:23) does not expand it, and SUB-02, -05, -06, -08, -09, -10 and -12 appear in no milestone list.
- The test never compares a row's milestone column with MILESTONES Requirements lists. For example, ROUTE-05 says M5 but is listed under M3.
- TEST_PLAN.md:108 T-LIVE-03 cites 'Section 10' (grader tasks) for the held-out suite, which is Section 11.
- TEST_PLAN.md:102 T-CON-01 says '(runs in CI)', although ADR 0005 decided on no CI.
- planning/evidence/m2-merged-verify-index-20261026.json is not linked from any event or record (TEST_PLAN.md:17-18).
- Suggested action: In the ADR 0040 plan edit: add an M4 check or drop M4 from SEC-03; put the M10 range on one line; extend test_traceability.py to assert each row's milestones are a subset of the milestones scheduling its checks and match the MILESTONES Requirements lists; fix the Section 10/11 and CI wording; link or annotate the orphaned evidence file.
- Finder's home: M6. Coordinator's home: M6 records.

## G66. The busy-session gate is per instance, so with max-instances 3 two turns of one session can run on different instances and overwrite each other's Firestore checkpoint

- DISPUTED; verifiers: confirmed/minor, refuted/nit; source finder:traceability; area deployment; kind planned_but_check_insufficient.
- Handout: 2.7 state 'must survive Cloud Run instance recycling, restarts, or scaling'. Points at risk: About 0-1. An edge case: Stop then retry (the R7 window), or a scale-out under load, could fork or lose one turn's memory without an error.
- Evidence: - src/api/app.py:195 and :452-462: SessionGate is an in-process object that returns 409 only for a second request on the same instance.
- IMPLEMENTATION_PLAN 3.9 plans --max-instances 3 and --concurrency 10, with no session affinity anywhere in planning/.
- TEST_PLAN.md:88 T-STATE-01 checks only write and read per session, isolation and degrade. No check covers concurrent writes to one session across processes.
- The in-flight R7 fix covers cancellation inside one process only.
- Suggested action: In the M6 Firestore design, either enforce one active turn per session in the store (a lease document with a transaction and expiry), or detect a concurrent parent checkpoint and report it. Alternatively, document the limitation and set --session-affinity. Add a two-process, same-session case to T-STATE-01.
- Finder's home: M6. Coordinator's home: M6 disposition.

## G67. Durable multi-turn state cannot be observed from the page: every page load or reload starts a new session, and nothing resumes or shows the stored conversation

- REFUTED; verifiers: refuted/nit, refuted/nit; source finder:grader-tasks; area deployment; kind not_met_unplanned.
- Handout: 4.6 "verify that state survives instance replacement/restart"; 7.2 Deployment durable-state clause. Points at risk: Partial credit on 7.2 Deployment durable state, 2-5 of 15. A grader who tests memory by reloading or coming back later sees it lost and may read it as 'claims durable state but stores it only in process memory'.
- Evidence: static/app.js:1193 sets state.sessionId = newSessionId() on every load, and app.js:1079 does the same on Reset. No localStorage, sessionStorage, or URL parameter is used: the browser probe showed both storages empty, and after a reload the session ID changed (513ace13 to ff79ec91) with the transcript cleared. ADR 0034 line 142 says 'Each page load starts a new session', a decision made when memory was in-process only. src/api/app.py has no route that returns a session's stored messages. GT-05 tests a follow-up only inside the same open page. T-LIVE-07 forces instance replacement through the API, not the page. No GT row covers reloading or reopening the page, and the in-flight M6 scope (ADR 0040, R1-R29) does not touch session persistence in the page.
- Suggested action: Revisit ADR 0034's per-load session rule now that M6 claims durable state:
- Keep the session ID per tab in sessionStorage or localStorage, offer 'Resume conversation' next to 'New conversation', and accept ?session=<id> to resume.
- Add GET /api/sessions/{id} that returns the stored messages (redacted) so the page re-renders the transcript after a reload. On load, show 'N earlier messages loaded from the durable store'.
- Add GT-16: chat, reload or reopen the tab, ask a follow-up, and require that the trace's state_load reports the durable store with N earlier messages.
- In the M10 README, add a 'How to verify durable state' recipe a TA can run, for example forcing a new revision with `gcloud run services update`, then continuing the same session.
- Finder's home: M6. Coordinator's home: OWNER DECISION (same as G60).

## G68. The page's own example 'What is new in the latest Python release?' consistently ends 'partial', with a failure-worded status line and about 43 s to the first word; GT-03's pass criterion would not catch it

- CONFIRMED; verifiers: confirmed/minor, confirmed/minor; source finder:grader-tasks; area frontend; kind planned_but_check_insufficient.
- Handout: 7.2 Frontend usability; 5.1 "responds to arbitrary reasonable queries". Points at risk: 1-3 points across Frontend and Deployment. Graders click the advertised examples first; a status line reading 'with notes about partial failures' plus a Notes line about a tool-round limit looks like a defect.
- Evidence: static/index.html:56 offers this example. In planning/evidence/m5-live-browser-run3 turns[3]: answer_status partial, done at 44.9 s, first token at 43.2 s, with 7 Tavily calls hitting AGENT_MAX_TOOL_ROUNDS=3. Run 2 recorded the same outcome. src/agents/agent.py:494-497 adds the notice 'reached its limit of 3 tool rounds'. static/app.js:927 turns any partial status into 'Answered in X s, with notes about partial failures (see Notes below)', though a tool-round budget is not a failure. GT-03 passes on 'Tavily used; web citations; trace shows mcp_tool_call', so a partial answer still passes. The in-flight 'round-count hints' item targets the cause, but no check requires the example questions to finish cleanly.
- Suggested action: - Add a pre-registered criterion to the M6 local live run and the M8 GT run: every example button on the page ends answer_status 'answered', with no Notes, and first words under an agreed bound.
- Reword finishStatus so an informational budget notice is not called a failure, or classify the tool-round limit as a notice instead of partial.
- If the hints do not fix it, swap this example for one that reliably completes within budget.
- Finder's home: M6. Coordinator's home: OWNER DECISION (same as G1), then M6.

## G69. Markdown tables in answers render as raw pipe text; the prompts do not forbid tables, and no GT row asks for multi-column results

- CONFIRMED; verifiers: confirmed/minor, confirmed/minor; source finder:grader-tasks; area frontend; kind not_met_unplanned.
- Handout: 2.6 "Chat UI with ... streaming response area"; 7.2 Frontend usability. Points at risk: 1-2 points of Frontend usability. A grader asking a list question such as 'List the PEPs accepted in 2023 with titles and authors' is likely to get a GPT or Claude table that shows as '| PEP | Title |' and '|---|---|' lines.
- Evidence: renderAnswer in static/app.js:311-417 handles paragraphs, headings, fences, Notes, and lists, with no table branch. Probe probes/grader-ui/table_probe.js runs the real function and outputs '<p>| PEP | Title | Status |<br></br>|---|---|---|<br></br>| 695 | ...</p>'. Neither the finalize prompt (src/graph/finalize.py:41-63) nor the Data Agent's output contract (src/agents/prompts.py:94-98, 'state the exact figures or rows') rules out tables. GT-06 covers only counting. R13-R15 (in flight) cover bold, links, and fences, not tables.
- Suggested action: Either render GFM pipe tables in the page, with bounded linear parsing and cells set through textContent and renderInline, or add 'never use Markdown tables; use bullet lists' to the finalize and Data prompts. Then add a test_page_render case for tables and a GT row with a multi-column list query run live.
- Finder's home: M6. Coordinator's home: a2-m6-ui page (same as page review F7).

## G70. Natural Summary Agent tasks ('summarize this URL', 'summarize this pasted text') have no tool path; GT-07 tests only summarizing a corpus PEP

- DISPUTED; verifiers: confirmed/minor, refuted/nit; source finder:grader-tasks; area orchestration; kind grader_visible_risk.
- Handout: 2.1 "Summary Agent - document summarization with citation preservation". Points at risk: 0-3 points of Orchestration. If a grader gives the Summary Agent a document or URL, a refusal or a summary built from search snippets looks like a weak or cosmetic agent.
- Evidence: src/agents/agent.py:203 gives the Summary Agent list_documents, get_document, and tavily_search only; tavily_extract is the Research Agent's (agent.py:189). The Summary refusal rule (src/agents/prompts.py:71-74) says never to summarize a document or page not read with a tool in the turn, and no tool reads text the user pasted. Supervisor rule 2 (src/graph/supervisor.py SUPERVISOR_PROMPT) routes only 'whole PEPs' or 'recent web coverage' to summary. GT-07 is 'summary of a document', mapped to T-ORCH-07 PEP queries. The A1 deduction came from exactly this kind of handout-implied task the team's own suites did not exercise (owner memory a1-grading-deduction-lessons).
- Suggested action: - Decide and document the behaviour. For example, give the Summary Agent tavily_extract, which also strengthens MCP sharing with the same tool used by two agents in different contexts, so it can summarize a given URL. Let it summarize user-supplied text in the turn, citing it as the user's text.
- Add supervisor rules for both cases.
- Add GT rows 'Summarize this page: <URL>' and 'Summarize the following text: <pasted text>' to the M6 and M8 grader-task runs.
- Finder's home: M6. Coordinator's home: OWNER DECISION (Summary Agent URL/pasted text), then M6.

## G71. The deploy path from the submitted ZIP lacks the index build: the ZIP excludes the generated index, yet DEP-04, T-DEP-01, and T-PKG-03 never walk 'extract ZIP, build index, build image, deploy'

- CONFIRMED; verifiers: confirmed/minor, confirmed/minor; source finder:grader-tasks; area deployment; kind planned_but_check_insufficient.
- Handout: 7.2 "README documents deploy commands that a TA can run"; 5.2 ZIP exclusions. Points at risk: 1-3 points of Deployment. A TA running the README deploy commands from the ZIP gets an image with no corpus index (RAG unavailable) or a failed COPY, unless the README leads with a paid index build that needs an OpenAI key.
- Evidence: IMPLEMENTATION_PLAN.md:180-181 says the index is 'excluded from the ZIP, and baked into the image'. REQUIREMENTS.md:80 (DEP-04) lists 'enablement, IAM, store, secret, build, deploy, and verify', with no corpus fetch or index build. REQUIREMENTS.md:107 (SUB-02) excludes generated index artifacts. T-DEP-01 walks the README commands, presumably in the repository where the index exists. T-PKG-03 is 'Extract the ZIP ...; install; test; run', with no image build or deploy. README.md 'Run the app locally' notes the index is paid (about USD 0.07) and needs OPENAI_API_KEY. data/generated/peps.sqlite, which the Data Agent needs, is also generated.
- Suggested action: - State in the README deploy section, in order: fetch the corpus, build the index, verify_index, then build and deploy.
- Have the Dockerfile or deploy.sh fail loudly when chroma_index or data/generated is missing, for example by running verify_index at build time.
- Extend T-PKG-03 or T-DEP-01 to start from the extracted ZIP: build the index, build the image, run it, and require /health to show the index ok.
- Alternatively, decide (as an ADR) to ship the index in the ZIP 'where appropriate'.
- Finder's home: M10. Coordinator's home: M10.

## G72. The cold-start readiness probe does not gate the background warm-up, and CPU throttling between requests may stall it; T-LIVE-06 does not follow the grader's cold-start path

- CONFIRMED; verifiers: confirmed/minor, confirmed/minor; source finder:grader-tasks; area deployment; kind grader_visible_risk.
- Handout: 7.2 "handles cold-start behavior without request failure"; 4.6 cold start. Points at risk: 0-2 points of Deployment, plus a worse cold-TTFT figure in evaluation.md against the reference of about 20-25 s.
- Evidence: IMPLEMENTATION_PLAN.md:251-254: 'A startup probe hits /health'. src/api/app.py:421-442: /health answers 200 at once. app.py:345-357: the warm-up (opening the 254 MB Chroma index, the HNSW probe, Tavily discovery) runs as a background task after startup, so the probe passes before the index is open. Cloud Run's default request-based CPU allocation throttles CPU outside requests, so the warm-up may not progress until the grader's first chat request, which then pays for it. T-LIVE-06 sends the first request as a query and does not model a grader who loads the page (the cold start), reads, then asks. The planning files I searched mention neither cpu-boost nor no-cpu-throttling. The in-flight GCP prep covers the D8 SSE spike, not this.
- Suggested action: - Choose and record --cpu-boost, and either --no-cpu-throttling or a warm-up awaited in the lifespan (bounded, degrade on timeout), so the startup probe means ready.
- Measure GT-01 as a grader would: a cold GET /, a pause, then the first query, recording both cold page-load time and cold TTFT.
- Finder's home: M8. Coordinator's home: M8.

## G73. The README's no-credential doubles page shows a 'Degraded: Corpus vector index' badge although retrieval works in that harness

- CONFIRMED; verifiers: confirmed/nit, confirmed/nit; source finder:grader-tasks; area frontend; kind grader_visible_risk.
- Handout: 7.2 Frontend "Trace log exists but is inscrutable" (confusing status); 5.6 README run instructions. Points at risk: 0-1 point. Only a TA who follows the README's 'try the page without credentials' path sees a degraded badge with no clear reason.
- Evidence: README.md recommends `tests/app/serve_ui_doubles.py`. Its /health reports vector_index status 'degraded' with query_embeddings_configured false, while opened is 'ok' and warmup_check is 'ok (5 chunks; probe query ok ...)'. src/graph/health.py:47-48 marks the index degraded whenever OPENAI_API_KEY is unset, even when an injected retriever (KeywordEmbeddings) works. The page badge then reads 'Degraded: Corpus vector index'.
- Suggested action: Have the doubles harness report its labeled embeddings as configured, or have dependency_status count an injected retriever that opened successfully as ok. Also say in the README what badge the harness shows and why.
- Finder's home: M6. Coordinator's home: a2-m6-ui page.

## G74. A Cloud Run revision without STATE_BACKEND=firestore silently runs in-process memory, /health calls it 'ok', and no per-deploy check asserts durable memory

- CRITIC; verifiers: n/a; source critic; area deployment; kind planned_but_check_insufficient.
- Handout: 7.2 partial: claims durable multi-turn state but stores it only in process memory. Points at risk: Deployment partial-credit trap, 3-6 pts. It triggers if the submission-day redeploy, a regrade fix, or a TA's README deploy omits the variable; T-LIVE-07 runs only once, in M8.
- Evidence: src/config.py:87 defaults state_backend to 'memory'. .env.example sets STATE_BACKEND=memory. src/api/runtime.py:151-170 memory_status returns status 'ok' for the memory backend whatever the environment. probes/critic/memory_backend_probe.out: with K_SERVICE=csci599-a2 and STATE_BACKEND unset, conversation_memory is {status: ok, backend: memory, durable: false}. TEST_PLAN:106 T-LIVE-01 (also the M10 submission-day check) asserts only health 200, the page, and a RAG answer. The M6 scope listed for ADR 0040 does not include this.
- Suggested action: M6: when K_SERVICE is set and the backend is memory, report conversation_memory as degraded with a plain reason. M8: deploy.sh sets STATE_BACKEND=firestore explicitly. verify_live (T-LIVE-01) asserts backend == firestore and durable == true on every deploy, including the submission-day check. The README fresh-project commands set the variable.
- Finder's home: M6. Coordinator's home: M6 code (pre-freeze) + M8 deploy check.

## G75. Tiebreak (cold-start Tavily block, major vs minor): minor in code; major if M8 keeps request-based CPU, and no plan item covers CPU allocation or warm-up readiness

- CRITIC; verifiers: n/a; source critic; area deployment; kind not_met_unplanned.
- Handout: 7.2 Deployment: 'handles cold-start behavior without request failure'; 4.6 cold start. Points at risk: Cold-start partial credit, 3-5 pts. The grader's first web query could show MCP as failed, 1-3 pts.
- Evidence: src/api/app.py:353 starts the warm-up task in lifespan, so it runs after the server accepts requests. src/mcp/tavily.py:555 runs discovery under a 15 s asyncio.timeout, which counts wall time even while CPU is throttled between GET / and the first question. tavily.py:593 then sets a 60 s retry block that agent calls hit (tavily.py:539-540). IMPLEMENTATION_PLAN.md:250-254 deploy settings name no CPU allocation or startup CPU boost. Their startup probe hits /health, which returns 200 during warm-up (IMPLEMENTATION_PLAN:219). The page's own example (index.html:56) is a web query.
- Suggested action: Code (M6): a failed background warm-up discovery should not arm the retry block, so the first user call retries at once. Gate readiness on warm-up, either a startup probe that waits for it or a /ready route. M8: record the CPU-allocation choice (instance-based, or startup boost plus readiness gating). T-LIVE-06 must send the page's web example as the first chat request, 20 s or more after page load, on a fresh instance.
- Finder's home: M8. Coordinator's home: M8.

## G76. Tiebreak (multi-agent and shared-MCP discoverability): confirmed/minor. The page's compound example runs one agent, while working two-agent and Summary-web queries exist only in dev sets

- CRITIC; verifiers: n/a; source critic; area orchestration; kind grader_visible_risk.
- Handout: 1: 'three or more specialized agents cooperate'; 7.2 MCP 'Same MCP tool invoked by different agents'. Points at risk: Orchestration 'single agent dressed as multi-agent' perception, 2-5 pts. MCP partial ('second agent does not participate'), 2-4 pts.
- Evidence: The index.html:57 compound example ran the Research Agent only, as turn 6 of both m5-live-browser-run2 and run3. In m4-live-20261027T080108Z.json, the 'multi-agent' case ('How many Standards Track PEPs are currently Accepted, and what problem does PEP 701 solve?') ran data and research. M5 run3 turn 5 ('Summarize recent news coverage...') produced the Summary Agent's own mcp_tool_call. Neither query is an example button. Supervisor rule 2 confines Summary web use to 'recent web coverage'.
- Suggested action: Replace example 5 with a data+research compound query that works (the M4 case), and add the Summary web-news query as an example. Tighten T-LIVE-04 and T-LIVE-08: they pass only when the page's own buttons give two or more agents in a turn, and give Summary tavily_search, on the live URL. Quote that live trace in architecture.md.
- Finder's home: M6. Coordinator's home: M6 page examples via a2-m6-ui.

## G77. Warm time-to-first-token is 10-43 s (median about 21 s), against the handout's ~1.5-2 s warm reference; no plan sets a latency target

- CRITIC; verifiers: n/a; source critic; area frontend; kind grader_visible_risk.
- Handout: 5.4 'report warm (steady-state) numbers as your representative latency'; 7.2 streaming trap. Points at risk: Frontend 'delivered only after generation completes' perception, 2-4 pts. Credibility of evaluation.md when set beside the handout's reference figures.
- Evidence: m5-live-browser-run3 client_timing_ms first_token_frame, non-greeting turns: 13.7, 10.9, 21.1, 43.2, 21.5, 23.4 and 27.1 s; the greeting took 4.7 s. Run2 ranges from 15.6 to 43.7 s. done minus first token is 0.3-3.9 s, so the whole answer appears at the end. Every single-agent turn makes a second supervisor call and a finalize re-generation before its first token (llm_routes). T-EVAL-02/03 (TEST_PLAN:129-130) measure latency without a target. R24 (in flight) covers the streaming window, not TTFT.
- Suggested action: Take this into the R24 owner decision: set a warm-TTFT target and break the stage times (supervisor, agent rounds, second supervisor, finalize first token) out of the existing elapsed_ms traces in M6. Options include streaming the last agent round or progress text. Avoid any fix that hard-codes a transition (a 7.2 trap). Report the per-stage breakdown in evaluation.md.
- Finder's home: in_flight:R24 owner decision. Coordinator's home: in_flight:R24 owner decision.

## G78. Tiebreak (Summary Agent natural tasks): confirmed/minor. Pasted text is barred by the prompt, and URL summaries have no extract tool

- CRITIC; verifiers: n/a; source critic; area orchestration; kind grader_visible_risk.
- Handout: 2.1 'Summary Agent - document summarization with citation preservation'. Points at risk: 1-3 pts. A grader's 'summarize this article or paragraph' gets a refusal or a snippet-only summary. Assignment 1 was docked for a capability narrowed below the handout.
- Evidence: src/agents/agent.py:203 gives the Summary Agent list_documents, get_document and tavily_search; tavily_extract is Research-only (agent.py:189). The SUMMARY_PROMPT refusal rule says 'never summarize a document or page you did not read with a tool'. Supervisor rule 2 covers only whole PEPs or recent web coverage. GT-07 (TEST_PLAN:152) tests only a corpus PEP. AGENTS.md lists the narrowing deduction from Assignment 1.
- Suggested action: Give the Summary Agent tavily_extract (list_documents and get_document still keep it distinct). Allow summarizing text pasted in this turn, labeled as user-provided. Extend supervisor rule 2 to URLs and pasted text. Add 'summarize this URL' and 'summarize this pasted paragraph' to the held-out suite and the GT list.
- Finder's home: M6. Coordinator's home: OWNER DECISION (same as G70).

## G79. Tiebreak (signal-driven routing rules): the fact is confirmed, rubric impact is minor, and T-ROUTE-04 cannot detect dead rules

- CRITIC; verifiers: n/a; source critic; area routing; kind planned_but_check_insufficient.
- Handout: 2.3 'If the grader cannot tell why provider A got the query'. Points at risk: Routing 1-3 pts: graders may read the routing as a fixed agent-to-provider table, though three providers do run.
- Evidence: rule_id fields across the seven M4 live runs plus the greeting run (363 entries): supervisor.fast 125, research.grounded 119, finalize.integrate 56, summary.long_context 28, data_sql.fast 28, finalize.direct 7. research.long_context, finalize.long_context, finalize.complex_direct and data_sql.escalate have 0 entries. The only signal rule that ever fired is data_sql.escalate, and only in the M3 direct-router runs. In graph turns, supervisor and data map to Google, research and finalize to OpenAI, and summary to Anthropic (src/llm/rules.py). T-ROUTE-04 asks only that each provider handle a nonzero share.
- Suggested action: Make T-ROUTE-04 require that every non-fallback rule fire at least once in the evaluation or held-out live runs, or be documented as rare and covered by a forced-signal test. Add held-out queries that cross the 12k-token threshold (a multi-page extract, or a multi-PEP summary) and one SQL-repair case.
- Finder's home: M9. Coordinator's home: M9.

## G80. Tiebreak (durable-memory visibility): losing memory on reload is a nit, but T-LIVE-07 cannot tie a turn to an instance (minor)

- CRITIC; verifiers: n/a; source critic; area deployment; kind planned_but_check_insufficient.
- Handout: 4.6 'verify that state survives instance replacement/restart'. Points at risk: Deployment durable-state clause, 1-3 pts, if the evidence cannot show that a different instance served the follow-up.
- Evidence: static/app.js:1193 creates a new session on every page load and stores nothing. A reload is a new conversation, not instance replacement, so it is not itself a rubric miss. src/api/health.py:123 reports a per-process started_at. No turn trace carries K_REVISION or an instance id (grep finds no K_REVISION or metadata-server use). With max-instances 3, a /health read may reach a different instance than the turn did. T-LIVE-07 (TEST_PLAN:112) requires only that the follow-up use context and that the store read be traced.
- Suggested action: Add K_REVISION and a process or instance id to the turn_start/state_load trace and to /health. Run T-LIVE-07 across a forced new revision or a scale-to-zero, and record both ids. Optionally keep the session id in sessionStorage, and show 'Memory: Firestore (durable)' on the page.
- Finder's home: M8. Coordinator's home: M8 (instance attribution) + G60 decision.

## G81. Tiebreak (secret with a trailing newline): confirmed/minor. It breaks OpenAI, Anthropic, embeddings and Tavily, and is misreported as 'could not be reached'

- CRITIC; verifiers: n/a; source critic; area deployment; kind grader_visible_risk.
- Handout: 4.5 'Add environment variables'; 7.2 credentials managed outside source code. Points at risk: 1-3 pts. Only a TA who follows the README, or a re-created secret, hits it, but every answer then degrades.
- Evidence: probes/verify-secret-newline/provider_newline_probe.newline.out: OpenAI, Anthropic and embeddings fail as APIConnectionError, classified 'connection' ('could not be reached'), and the Tavily endpoint contains %0A. With clean keys (.clean.out) the same calls reach the server and fail as auth. Secret Manager values written with echo end in a newline.
- Suggested action: Strip whitespace from credential settings, or reject it with a /health reason. Write the README's secret commands with printf or --data-file and no newline.
- Finder's home: M8. Coordinator's home: M8.

## G82. Tiebreak (ZIP excludes the index, major vs minor): minor. The handout permits excluding it, and one documented command rebuilds the index and the Data Agent database

- CRITIC; verifiers: n/a; source critic; area deliverables; kind planned_but_check_insufficient.
- Handout: 5.2 'excluding ... generated vector-index artifacts where appropriate'. Points at risk: 1-3 pts on the 'TA can run against a fresh GCP project' clause.
- Evidence: .gitignore excludes chroma_index/ and **/data/generated/, which removes the index, peps.sqlite (the Data Agent's database) and the corpus tarball cache. README.md:46-50 documents 'src.rag.ingest build' (about USD 0.07) and verify_index. T-PKG-03 (TEST_PLAN:135) walks extract, install, test and run, but not ingest, image build and deploy.
- Suggested action: Extend T-PKG-03 (or T-DEP-01) to walk: extract the ZIP, ingest, verify_index, build the image, check that the build context contains both generated directories, and deploy. Say in the README that the Data Agent database comes from the same build step.
- Finder's home: M10. Coordinator's home: M10.

## G83. Tiebreak (per-process session gate across instances): nit

- CRITIC; verifiers: n/a; source critic; area deployment; kind grader_visible_risk.
- Handout: 4.5 'per-user orchestration state ... argue against blindly maximizing concurrency'. Points at risk: 0-1 pt. It needs Stop during a web call (R7), a resend, and a second live instance; the result is one lost turn of memory, not a crash.
- Evidence: SessionGate (src/api/app.py:195-220) is an in-process dict. The page creates one session per tab (app.js:1193), so overlapping turns on one session come only from the Stop-and-resend retry. Two writers on one LangGraph thread fork from the same parent checkpoint, and the later write wins.
- Suggested action: Use the cheap mitigations: deploy with --session-affinity, and have the Firestore saver write conditionally on the parent checkpoint. Record the residual risk in the durable-state design.
- Finder's home: M6. Coordinator's home: M6 disposition.

## G84. No turn-rate or spend cap on the public unauthenticated endpoint; quota or budget exhaustion before or during grading is unguarded

- CRITIC; verifiers: n/a; source critic; area deployment; kind not_met_unplanned.
- Handout: 7.2 no credit: 'Deployment URL returns errors or does not respond'. Points at risk: Low probability, high impact: deployment no-credit or partial if a provider budget or the Tavily credits run out during grading.
- Evidence: There is no rate limit, semaphore or spend ceiling in src/api. SessionGate limits only one turn per session id, and clients mint session ids. M5 run3 turns cost USD 0.0014-0.114 (llm_cost_usd_from_trace). The spend guard exists only for live-check runs (src/graph/live_check.py:599). No TEST_PLAN row covers abuse or quota headroom. The existing monitoring gaps cover detection, not prevention.
- Suggested action: Owner decision. A limit can block graders, so keep it generous: for example a per-IP turn rate plus a daily global spend ceiling computed from trace costs, with a clear message, and provider budget alerts and a Tavily credit check before and during the grading window.
- Finder's home: M8. Coordinator's home: OWNER DECISION (rate and spend limits), then M6/M8.

## G85. The strictly linear milestone chain holds every Section 5 deliverable behind Cloud Run, though several need no live URL

- CRITIC; verifiers: n/a; source critic; area cross-cutting; kind grader_visible_risk.
- Handout: 5 'Submit the following to Brightspace' items 2-6; 7.3 'Grace days apply.'. Points at risk: A missing or late architecture.md loses the doc clauses of four criteria (state schema, routing rationale, MCP rationale, durable state): about 5-10 pts. A missing evaluation.md loses RAGAS partial credit, about 5 pts.
- Evidence: In milestones.json, M7 depends on M6, M8 on M7, M9 on M8 and M10 on M9. ADR 0003 D9 sets the due time as 2026-10-28T06:59Z. Material for architecture.md already exists and is drift-tested in docs/sections (four files). RAGAS needs only the local index and keys. The T-PKG-02 ZIP tool and the README's local and fresh-project sections need no deployment. PROCESS_LOG is owner-authored (SUB-08), and no agent may write it.
- Suggested action: Start these now, in parallel with M6 and M7, with non-overlapping file ownership: architecture.md assembly (from the sections plus the M6 state design), the local RAGAS run with a frozen set, the ZIP tool and T-PKG-02, the README local and fresh-project command draft (verified in M8), and the owner's PROCESS_LOG draft. Keep only the live checks (T-LIVE-*, cold and warm latency, the final URL) behind M8.
- Finder's home: M10. Coordinator's home: OWNER DECISION (start M10 docs prep now).
