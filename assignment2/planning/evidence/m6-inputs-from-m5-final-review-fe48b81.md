# M6 Inputs: Findings of the Final M5 Review at fe48b81

- Source: the coordinator's read-only final review of `fe48b81` (workflow wf_eef77fbb-d77,
  65 agents, 6 dimensions, two verifiers per finding: one reproduces, one tries to
  refute; then a completeness critic).
- Owner decision 2026-10-27T21:08:28Z: merge fe48b81 as-is and carry every finding to
  M6 (`m5-merge-approval-record-20261027T210828Z.md`). M6 must change its plan to take
  the page items, which are outside its planned scope.
- Classification: CONFIRMED = both verifiers confirmed; DISPUTED = one confirmed, one
  refuted. Severity is the finder's; verifier severities are listed.
- Result: no blocking or major issue confirmed. 14 minor findings confirmed by both
  verifiers (R1, R2, R4, R6-R11, R13-R15, R25, R26); R10, R13 and R14 are regressions
  from the ADR 0039 fixes. Fix status of D1-D42: D12, D13, D15, D19 and D27 are
  partially fixed (residuals R4, R8 and R9); D42 was refuted earlier (no change);
  every other D item is fixed.
- Full review output (session scratchpad, may be cleaned):
  /private/tmp/claude-501/-Users-changgu-PycharmProjects-CSCI599-AgenticAI-Assignments--claude-worktrees-assignment-2-review-cfc9a2/a84f4120-f44d-4c55-b824-6444bce59312/scratchpad/m5-fe48b81/final-review.json; probes under /private/tmp/claude-501/-Users-changgu-PycharmProjects-CSCI599-AgenticAI-Assignments--claude-worktrees-assignment-2-review-cfc9a2/a84f4120-f44d-4c55-b824-6444bce59312/scratchpad/m5-fe48b81/probes/.

## R1. D25 fallback is not idempotent and deletes ordinary text; each token passes the redactor three times, so a URL followed by fullwidth U+FF1AU+FF1FU+FF03U+FF20U+FF0F becomes '/[redacted][redacted][redacted]' and the next URL in the sentence is erased

- Dimension: sec-redaction; severity: minor; verifiers: confirmed/minor, confirmed/minor; CONFIRMED.
- Where: `src/telemetry/redaction.py:77`. Home: M6 (SEC-03).
- Failure scenario: A Chinese or Japanese answer, Tavily snippet, citation, supervisor subtask or fallback answer contains a bare-host URL directly followed by fullwidth U+FF1A U+FF1F U+FF03 U+FF20 or U+FF0F with no space. For example a model writes 'U+5B98U+7F51U+FF1Ahttps://www.python.orgU+FF0CU+6587U+6863U+FF1Ahttps://docs.python.org/3/' in one stream chunk; the doubles do this, and providers that stream large chunks do too. The page then shows 'https:/[redacted][redacted][redacted]' in place of the docs link, which looks like a leaked-secret marker. Graders working in English will not hit this.
- Suggested fix: In the fallback, end the URL at the first character after '://' that NFKC-normalizes to one of '/?#@:' and give back the rest of the match unchanged. Drop only a real ASCII '?'/'#' tail, and do not append '/[redacted]' when nothing was removed. The secret-value and _CREDENTIAL_ASSIGNMENT passes still run over the whole string, so configured keys stay covered. Add tests that text(text(x)) == text(x) for the fullwidth cases, and that the page text for the two-URL Chinese sentence keeps both URLs.

## R2. Re-redacting cut pieces splits an assignment marker: a hard cut inside 'api_key=[redacted]' shows 'api_key=[redacted]redacted]' (no leak, cosmetic)

- Dimension: sec-redaction; severity: minor; verifiers: confirmed/minor, confirmed/minor; CONFIRMED.
- Where: `src/graph/finalize.py:180`. Home: M6 (SEC-03).
- Failure scenario: The fallback or one long model chunk contains a whitespace-free run of 4,000 or more characters with an api_key=, secret= or access_token= assignment exactly at a piece boundary. The page then shows a stray 'redacted]'. This is very unlikely.
- Suggested fix: After `scrub`, stream the pieces without a second redaction. For example, mark scrubbed token items so that Tracer.stream and sse.encode skip `text` for them, or make the assignment pattern ignore a value that starts with '[redacted' or '['.

## R3. token_pieces docstring still promises that no credential-like string is cut in two

- Dimension: sec-redaction; severity: nit; verifiers: confirmed/nit, confirmed/nit; CONFIRMED.
- Where: `src/graph/finalize.py:165`. Home: M6 (SEC-03).
- Failure scenario: A future caller trusts the docstring and passes unscrubbed text to token_pieces, which brings D16/D23 back.
- Suggested fix: Reword it to say the cut prefers whitespace, but a hard cut can split any token, so callers must scrub before cutting (as _stream_text does).

## R4. D12 residual: after a failed state_load read, a turn that saved nothing is still shown as 'saved 2 messages' (routing card) with the previous turn's checkpoint

- Dimension: gate-state; severity: minor; verifiers: confirmed/minor, confirmed/minor; CONFIRMED.
- Where: `assignment2/src/graph/runner.py:77`. Home: M6 (state).
- Failure scenario: A store with a transient read error followed by write errors (an M6 Firestore outage). The routing card says the turn saved 2 messages, but nothing from this turn was stored. M5's in-process BoundedMemorySaver cannot fail this way, hence minor.
- Suggested fix: When state_load is unavailable, compare state_save with something else. For example, record the checkpoint ID LangGraph reports in the first 'values' chunk, or report state_save as 'unknown' when `before` is None after a failed load. In renderRouting, word 'ok' as 'holds N messages', to match the trace row the D12 fix already relabelled.

## R5. A slow store (read > 2 s) is reported as 'Conversation memory could not be read (TimeoutError)' on every turn, while the turn loads and saves memory normally

- Dimension: gate-state; severity: minor; verifiers: confirmed/minor, refuted/none; DISPUTED.
- Where: `assignment2/src/graph/runner.py:68`. Home: M6 (state).
- Failure scenario: With a remote checkpointer whose reads sometimes take more than 2 s (M6 Firestore, cold gRPC channel), every turn tells the user memory could not be read and the routing card shows load/save unavailable. Meanwhile the answer uses the earlier conversation, and the docs say such a turn would fail. Not reachable with M5's in-process saver.
- Suggested fix: Distinguish a timed-out read-back from a failed one. Emit status 'slow' or 'not_checked' with error_kind TimeoutError and render it as 'Conversation memory was not checked in time', or bound the read-back by the time left before the deadline. Then correct the api-and-frontend.md sentence.

## R6. A hanging checkpointer write still turns a fully answered turn into turn_timeout at deadline + 20 s with no state_save (pre-existing); the D10 comment says a stalled store cannot do this

- Dimension: gate-state; severity: minor; verifiers: confirmed/minor, confirmed/nit; CONFIRMED.
- Where: `assignment2/src/graph/runner.py:45`. Home: M6 (state).
- Failure scenario: A remote store whose write stalls (M6). The user sees the whole answer, waits 260 s by default with only keep-alives, and then gets a timeout error on an answered turn. That is the same symptom D10 fixed for reads. M5's in-process saver cannot hang.
- Suggested fix: Narrow the comment and ADR 0039 to 'read-backs'. In M6, bound the checkpointer writes (a saver-side timeout), so a stalled put becomes a reported state_save failure rather than an outer-limit timeout.

## R7. Stop during a Tavily tool call over a stateful MCP session loses the cancellation: the Research Agent starts a new model call after the disconnect and runs it to completion (pre-existing, outside the delta)

- Dimension: gate-state; severity: minor; verifiers: confirmed/minor, confirmed/minor; CONFIRMED.
- Where: `assignment2/src/agents/agent.py:423`. Home: M6 (cancel/fault matrix).
- Failure scenario: If hosted Tavily issues MCP session IDs (unverified here), a grader who presses Stop during a web search triggers one more paid Research Agent LLM call that nobody reads. The session stays busy for that call (the page retry covers up to 5 s). A call longer than 5 s keeps running after the session is released, alongside the grader's next same-session turn.
- Suggested fix: In the agent tool loop, check the task's own cancellation after awaiting a child, e.g. `if (task := asyncio.current_task()) and task.cancelling(): raise asyncio.CancelledError`, or use asyncio.TaskGroup so a cancel is never absorbed by a child. Add a stateful-MCP disconnect test that asserts no model call starts after the client leaves.

## R8. A failed read-only copy is still left behind: copytree copies the source's read-only directory modes, so _remove_copy's rmtree(ignore_errors=True) fails without any error, and the cause is still reported as 'Error'

- Dimension: store-health; severity: minor; verifiers: confirmed/minor, confirmed/minor; CONFIRMED.
- Where: `assignment2/src/rag/store.py:99`. Home: M6, M7 (read-only image).
- Failure scenario: The index is read-only (another user's files, a read-only mount, or an image without COPY --chown) and the temp dir cannot hold 254 MiB (a small tmpfs or a nearly full disk). The first open leaves about 85 MB in TMPDIR, and a normal shutdown or atexit does not remove it. rm -rf cannot remove it either without a chmod first. On Cloud Run /tmp is memory, so the leftover stays as instance memory. /health still gives only 'Error', not ENOSPC or EFBIG. No crash; once per process instead of once per request.
- Suggested fix: Do not carry directory modes or flags into the copy. Walk the source yourself (os.makedirs(..., mode=0o700) plus shutil.copyfile per file). That also surfaces the raw OSError with its errno, and the chmod walk is no longer needed. Or make _remove_copy chmod u+w and clear st_flags before rmtree, e.g. rmtree(holder, onexc=...). When a shutil.Error is raised, report the errno of its first entry. Replace the fake-copytree test with a real copytree of a chmod a-w source under RLIMIT_FSIZE, and assert that the holder is gone.

## R9. The warm-up probe query cannot detect a truncated HNSW data file, and one successful search clears last_query_error while most searches fail

- Dimension: store-health; severity: minor; verifiers: confirmed/minor, confirmed/minor; CONFIRMED.
- Where: `assignment2/src/api/app.py:275`. Home: M6 (health).
- Failure scenario: An index image or copy with a cut-short data_level0.bin, the original finding 9/D15 scenario. /health reports vector_index ok after start-up. Each failed corpus question degrades it, but the first lucky search sets it back to ok while about 90% of retrievals still fail. A grader who checks /health after any successful search sees a healthy index. Searches degrade without a crash.
- Suggested fix: In the warm-up, also read the last stored vector (offset=count-1, limit=1, include=['embeddings']), or compare data_level0.bin's size with count times the element size. At query time, keep the failure sticky: stay degraded until N consecutive successes, or report the failure count or ratio of recent searches, instead of clearing on one success.

## R10. Regression: mkdtemp now runs outside the try, so a missing or unwritable temp dir raises a raw OSError that is neither wrapped in IndexUnavailable nor remembered, and /health loses the explanation

- Dimension: store-health; severity: minor; verifiers: confirmed/minor, confirmed/minor; CONFIRMED.
- Where: `assignment2/src/rag/store.py:96`. Home: M6, M7 (read-only image).
- Failure scenario: A grader runs the app in a read-only container, the A1 deduction case: the index is not writable and no temp dir is usable. /health and /api/chunks say only 'FileNotFoundError', with nothing about the index being read-only or the copy failing. Each later request runs mkdtemp again instead of reusing the remembered failure. Corpus search is unavailable in both versions.
- Suggested fix: Set holder = None before the try and move the mkdtemp call inside it. In the except branch, remove holder only if it was set. The failure is then remembered with its errno name (EACCES/ENOENT) and reported as IndexUnavailable.

## R11. An empty or whitespace search query from the model marks a healthy vector index degraded in /health

- Dimension: store-health; severity: minor; verifiers: confirmed/minor, confirmed/minor; CONFIRMED.
- Where: `assignment2/src/agents/tools.py:209`. Home: M6 (health).
- Failure scenario: A model calls search_corpus with an empty query and a PEP filter, a plausible way to fetch 'PEP 8'. /health then reports the vector index, and overall status, degraded on a healthy index until another corpus search succeeds. The model is also told that the corpus is unavailable, which was already the case before this change.
- Suggested fix: Reject a blank query at the tool boundary (strip, then min_length=1), so it returns a validation error and does not touch last_query_error. Or record last_query_error only for infrastructure errors (Chroma errors, IndexUnavailable, IndexMismatch, embeddings API errors) and not for query-validation ValueErrors.

## R12. Docs do not describe the new warm-up probe, last_query_error, or the removal of the copy at shutdown

- Dimension: store-health; severity: nit; verifiers: confirmed/nit, confirmed/nit; CONFIRMED.
- Where: `assignment2/docs/sections/api-and-frontend.md:98`. Home: M6 docs.
- Failure scenario: A reader of the API docs cannot tell what warmup_check 'probe query ok' or last_query_error mean, or that a failed copy keeps the index unavailable until restart.
- Suggested fix: Add a sentence each to sections 4 and 5: the probe query, last_query_error (it shows the latest failed search and clears on success), the failure that is remembered until restart, and that the copy is removed at lifespan shutdown and at a normal exit, but not after SIGKILL.

## R13. Bold closer accepts '**' after whitespace: lines with bare *args/**kwargs now bold the wrong span and can break a real bold (regression from the D9 fix)

- Dimension: render; severity: minor; verifiers: confirmed/minor, confirmed/minor; CONFIRMED.
- Where: `assignment2/static/app.js:219`. Home: M6 plan change: page.
- Failure scenario: A grader asks about PEP 3102, 448, 570 or 692. The model writes *args/**kwargs without backticks, plus a bold term or a second **kwargs on the same line. The page bolds 'kwargs and *args; see ', drops the asterisks of **kwargs, and shows 'PEP 3102**' raw. That is the visible-raw-Markdown symptom finding 4 and D9 were meant to remove.
- Suggested fix: Require the closer not to follow whitespace, as CommonMark's right-flanking rule does: `...{1,2000}?)(?<!\s)\*\*`. Checked on a probe copy (probes/render/patched/app.js, compare_patched.out): 0 regressions against 1e604de on the 59 cases, 'Use **kwargs ... **PEP 3102**' renders as in CommonMark, nested_emphasis_probe still shows no raw asterisks, and redos_all's worst case at 100k is 18.9 ms. Add these lines to test_page_render.py.

## R14. Markdown-link URLs now use the bare-URL character class, so links with an apostrophe, quote, angle bracket or square bracket, or longer than 2,048 units, fall back to raw '[text](' (regression from 1e604de)

- Dimension: render; severity: minor; verifiers: confirmed/minor, confirmed/minor; CONFIRMED.
- Where: `assignment2/static/app.js:214`. Home: M6 plan change: page.
- Failure scenario: A web-search answer links a Wikipedia or other page whose path contains an apostrophe, for example Moore's_law. The page then shows raw '[Moore's law](' and a link to the wrong page (.../wiki/Moore) followed by the rest of the URL as text.
- Suggested fix: Give the link alternative its own URL class that keeps only whitespace, brackets and parentheses out, for example `LINK_URL_CHARS = "[^\\s()\\[\\]]"` with the same balanced-parenthesis group and {1,2048} bound. Checked on a probe copy (probes/render/patched/app2.js): the apostrophe, quote and angle cases render as links, redos_all's worst case at 100k is 18.5 ms, and 1,500 fuzz units show no superlinear case. safeUrl still filters every href.

## R15. An indented fence that follows a sub-list at the outer item's indentation is attached to the last inner item

- Dimension: render; severity: minor; verifiers: confirmed/minor, confirmed/minor; CONFIRMED.
- Where: `assignment2/static/app.js:346`. Home: M6 plan change: page.
- Failure scenario: A setup answer lists platform sub-bullets under a step and then gives the step's code block at the step's own indentation. The code appears nested under the last sub-bullet, one level too deep. This is cosmetic only: nothing is lost and the numbering is right.
- Suggested fix: Before attaching, pop the open lists whose marker indent is at least fenceIndent (while lists.length > 1 and the top list's indent >= fenceIndent), then attach to the remaining last item. The reported D7 case (fence indent 6 under a sub-list at 3) is unaffected.

## R16. During the Stop-then-409 retries the cold-start wake notice appears after 4 s and says Cloud Run may be starting an instance

- Dimension: render; severity: nit; verifiers: confirmed/nit, confirmed/nit; CONFIRMED.
- Where: `assignment2/static/app.js:1015`. Home: M6 plan change: page.
- Failure scenario: After Stop on a web-search turn whose cancel cleanup takes 4 to 5 s (ADR 0039's 5 s bound), the next question shows a cold-start explanation that is wrong, beside a status line that contradicts it.
- Suggested fix: Mark the first byte (call firstByte()) when the first 409 response arrives, or skip the wake notice while the stop-retry loop is running.

## R17. Scanner review dates the first recorder-run commit with findings one commit too late (2c02813 instead of 28832e7)

- Dimension: records-gitleaks; severity: nit; verifiers: confirmed/nit, confirmed/nit; CONFIRMED.
- Where: `assignment2/planning/evidence/m5-scanner-review-20261027.json:7`. Home: M6 correction record.
- Failure scenario: A reader auditing how the 246 findings got in, or whether the pre-commit routine works, concludes that 28832e7 went through the routine and passed its staged scan. That contradicts the 10 findings it introduced.
- Suggested fix: Add a superseding correction record (do not edit the hashed evidence) saying the helper-made commits start at 28832e7.

## R18. Offline checks v3 gives the wrong reason for the single skip in the 793c8e3 intermediate run

- Dimension: records-gitleaks; severity: nit; verifiers: confirmed/nit, confirmed/nit; CONFIRMED.
- Where: `assignment2/planning/evidence/m5-offline-checks-v3-20261027.json:44`. Home: M6 correction record.
- Failure scenario: A reader takes this to mean some index-dependent test does not run without an index. No such skip exists. The counts are correct; only the parenthetical is wrong.
- Suggested fix: In the next correction record, give the skip as the ignore-policy mirror test, as the export lines of the same report already do.

## R19. Draft PR comment commit counts are rev-list counts, not the counts Gitleaks prints

- Dimension: records-gitleaks; severity: nit; verifiers: confirmed/nit, refuted/none; DISPUTED.
- Where: `/Users/changgu/Library/Application Support/Claude/side-session-notes/local_bacf90de-a09c-4012-8289-2aca1802898c/m5-pr-comment-draft-fe48b81.md:70`. Home: PR comment (handled at posting).
- Failure scenario: A reviewer comparing the PR comment with the Gitleaks output sees different commit counts and may suspect a different range was scanned.
- Suggested fix: Label the figures as `git rev-list` counts, or quote Gitleaks' 'commits scanned' numbers (159 and 273).

## R20. Draft PR comment gives run 3's 44.9 s as the time for runs 2 and 3

- Dimension: records-gitleaks; severity: nit; verifiers: confirmed/nit, confirmed/nit; CONFIRMED.
- Where: `/Users/changgu/Library/Application Support/Claude/side-session-notes/local_bacf90de-a09c-4012-8289-2aca1802898c/m5-pr-comment-draft-fe48b81.md:94`. Home: PR comment (handled at posting).
- Failure scenario: The M6 latency input misstates run 2's turn time. This is wording only.
- Suggested fix: Write '(answer status partial; 47.0 s in run 2, 44.9 s in run 3)'.

## R21. A2 allowlist path regex accepts any */planning/events/ directory, not only Assignment 2 recorder events

- Dimension: records-gitleaks; severity: nit; verifiers: confirmed/nit, refuted/none; DISPUTED.
- Where: `assignment2/.gitleaks.toml:31`. Home: next .gitleaks.toml change / M10.
- Failure scenario: No secret exposure. The comment ('only in recorder event files') and ADR 0037 ('the file must be a recorder event') read narrower than the regex. The A2 history scan uses `-- assignment2`, so this has no practical effect today.
- Suggested fix: Anchor the path to `^(assignment2/)?planning/events/[0-9]{20}-[0-9a-f]{12}\.json$` the next time the config changes. The change needs its own reviewed record.

## R22. ADR 0038 risk statement omits manual dispatch and overstates which root changes trigger the A1 workflow

- Dimension: records-gitleaks; severity: nit; verifiers: confirmed/nit, confirmed/nit; CONFIRMED.
- Where: `assignment2/planning/decisions/0038-full-history-gitleaks-baseline.md:29`. Home: M10 open item wording.
- Failure scenario: The open M10 item underestimates exposure: anyone with write access can run the A1 workflow manually at any time, and it will show 'leaks found: 246'. Not every root change triggers it.
- Suggested fix: In M10's open item, say the workflow also runs on workflow_dispatch and on the four listed root paths.

## R23. T-MCP-04 (M5 part) with an invalid Tavily key: /health reports Tavily ok and the whole service ok after warm-up

- Dimension: exit-criteria; severity: blocking; verifiers: confirmed/minor, refuted/nit; DISPUTED.
- Where: `src/api/app.py:313`. Home: M6 TEST_PLAN wording (owner decision ADR 0036 row 31 stands).
- Failure scenario: Start the app with a revoked or mistyped Tavily key. /health answers 200 with status "ok" and Tavily "available", and the page badge reads "Service OK". Only after a user's first web question fails with a notice does /health turn degraded. Through the live Tavily server, the M5 check "uvicorn main:app starts and /health returns 200 degraded ... with an invalid key" fails.
- Suggested fix: Pick one with the owner, since a real key check can cost Tavily credits. (a) In the background warm-up, verify the key with a check that spends no credit if Tavily offers one, and mark tavily_mcp degraded (auth) when it fails. (b) Otherwise restate the M5 part to match ADR 0029: the bad key is detected on the first tool call, and /health is degraded from then on. In both cases, add an app-level test (uvicorn main:app plus the fake server in payload_401 mode) that records the actual /health readings before and after the first web turn, and correct the T-MCP-04 line in the M5 evidence and the PR comment.

## R24. Live answers stream only in a short window at the end of each turn; a greeting arrived in 2 token frames

- Dimension: exit-criteria; severity: minor; verifiers: confirmed/minor, refuted/none; DISPUTED.
- Where: `planning/evidence/m5-live-browser-run3-20261027.json:1`. Home: M6/M8 latency and T-UI-06 definition.
- Failure scenario: A grader asks the first example question on the deployed app and waits about 14 s, watching trace rows and the 'Research Agent is working...' status. The answer then appears in about 0.6 s, which can read as 'delivered only after generation completes' (the rubric's partial-credit trap). The live T-UI-06 check in M8 could also record a 2-frame answer as not 'several token frames'.
- Suggested fix: Before M8, define 'well before' and 'several' in T-UI-06 (for example, a minimum stream window and frame count on a non-greeting answer). Raise with the owner whether to stream visible progress text while agents work (for example, each agent's result text into the answer area or the routing box as it completes), so the visible answer starts earlier.

## R25. After Stop or a dropped connection, the Citations panel promises sources 'when it finishes', which never happens

- Dimension: exit-criteria; severity: minor; verifiers: confirmed/minor, confirmed/minor; CONFIRMED.
- Where: `static/app.js:702`. Home: M6 plan change: page.
- Failure scenario: A grader presses Stop, then looks at the Citations panel. It says sources will appear when the answer finishes, but the turn is already marked stopped and nothing will arrive.
- Suggested fix: Branch on the turn outcome: for a stopped or failed turn without a done frame, show 'This answer was stopped before its sources were sent.' or 'The connection closed before the sources were sent.' Optionally show marker chips without a citation target as inert.

## R26. After a graph crash, the routing box contradicts itself (an agent and a hop listed above '0 hops | 0 routed LLM calls')

- Dimension: exit-criteria; severity: minor; verifiers: confirmed/minor, confirmed/minor; CONFIRMED.
- Where: `static/app.js:721`. Home: M6 plan change: page.
- Failure scenario: After any graph exception, a grader reads one routing box that names a Research Agent hop and a routed LLM call, and then states 0 hops and 0 routed calls.
- Suggested fix: On the error path, compute hops and llm_calls_routed from the tracer's agent_route and llm_route events (as providers already is). Label routed-but-not-started agents as 'routed to', not 'invoked', when no node_start followed.

## R27. /index.html returns 404 while /static/index.html redirects to the page

- Dimension: exit-criteria; severity: minor; verifiers: confirmed/minor, refuted/none; DISPUTED.
- Where: `src/api/app.py:410`. Home: M6 plan change: routes (optional).
- Failure scenario: A grader or TA types <service-url>/index.html and gets a JSON 404 {"detail":"Not Found"} instead of the chat page.
- Suggested fix: Add `GET/HEAD /index.html` returning a 307 to `./` (any letter case), as for /static/index.html.

## R28. The health panel shows the raw key 'frontend' among plain-language component names

- Dimension: exit-criteria; severity: nit; verifiers: confirmed/nit, confirmed/nit; CONFIRMED.
- Where: `static/app.js:1107`. Home: M6 plan change: page.
- Failure scenario: In the health panel, one row reads 'ok frontend' next to 'Agent graph' and 'Corpus vector index'.
- Suggested fix: Add `frontend: "Chat page files"` (and a name for the 'dependencies' fallback key) to HEALTH_NAMES.

## R29. The routing-box memory line says 'saved N messages' for the total held, while the trace row says 'holds N'

- Dimension: exit-criteria; severity: nit; verifiers: confirmed/nit, confirmed/nit; CONFIRMED.
- Where: `static/app.js:788`. Home: M6 plan change: page.
- Failure scenario: On a second turn, a grader reads 'saved 4 messages' and takes it to mean the turn saved 4 messages, not that memory holds 4.
- Suggested fix: Use the trace wording: 'memory now holds 4 messages' (or 'saved 2 new; holds 4' from the load and save counts).

## C1. New doc guarantee 'a credential can never be split across two frames' is false for text a model streams: each model chunk is scrubbed on its own

- Dimension: critic; severity: nit; verifiers: n/a; CRITIC (not separately verified).
- Where: `assignment2/docs/sections/api-and-frontend.md:86`. Home: M6 docs (SEC-03 wording).
- Failure scenario: A model echoes a configured key, or a URL whose credential query parameter it saw in tool output, across two of its own stream chunks. Each token frame passes the redactor, and the page joins them into the full credential. A grader reading Section 3 is told this cannot happen. Reaching it requires the secret to already be in the model's context.
- Suggested fix: Scope the sentence to texts the app cuts itself: 'text the app splits into pieces is scrubbed whole first; a model's own stream chunks are scrubbed one by one'. Or hold back a tail of the longest secret's length (and any open URL) in the finalize stream filter before emitting, and scrub across chunk boundaries.

## C2. Test network guard still lets socket.gethostbyname lookups and UDP sendto through, though its docstring says every non-loopback lookup is refused

- Dimension: critic; severity: nit; verifiers: n/a; CRITIC (not separately verified).
- Where: `assignment2/tests/app/conftest.py:3`. Home: M6 tests.
- Failure scenario: A test runs in a shell that has LangSmith tracing variables set, or a future dependency resolves with gethostbyname or plain UDP. That test then sends a real DNS query, despite the guard's promise that no test reaches the network.
- Suggested fix: Also patch socket.gethostbyname and gethostbyname_ex, and socket.socket.sendto and sendmsg, for non-loopback targets in the same fixture. Or narrow the docstring to getaddrinfo and connect.
