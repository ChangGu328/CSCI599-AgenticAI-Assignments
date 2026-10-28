# Coordinator Answer: Reuse M8's Live Records; No Live Traffic Until M8 Is Done

- Captured at (UTC): 2026-10-28T10:29:49+00:00
- Source: the coordinating Claude Code session, as a cross-session message to this
  session, answering its question of about 10:28Z on which M8 records M9b may reuse.
- Capture mode: paraphrase of the coordinator's English message, with quotes.
- Relevant milestone: M9 (part M9b). Checks T-EVAL-02, T-EVAL-03, T-EVAL-04,
  T-ROUTE-04.

## Answer (paraphrase)

- M8's records are committed on the local, unpushed branch `a2/m8-cloud-run` (head
  a333c30 at the time). Read them with `git show a2/m8-cloud-run:<path>`. "Do not
  merge that branch into a2/m9-evaluation." Cite the records by path; after M8's PR
  merges, main is merged and the paths resolve. None of the files named contains
  suite texts.
- Deployment identity (under `planning/evidence/`):
  `m8-batch-b-deploy-record-20261028.json` (URL
  `https://csci599-a2-ir4mkrsy5a-wl.a.run.app`, revision `csci599-a2-00001-jbk`,
  image digest `sha256:4bed118e...`, source commit 8016915, Cloud Build 2e7daa65);
  `m8-freeze-20261028.json` (frozen tree 182b214 with per-file hashes and tree
  digests, and the judge identity); `m8-live-smoke-settings-20261028.json` (T-DEP-02:
  2 GiB, CPU not throttled, startup boost, min 0, max 3, concurrency 10, timeout
  300 s, gen2). A later revision will exist because the durable group redeploys;
  take each run's revision from its own report. The usage limit is 120 turns per
  hour per client (not 60); `/health` reported 120 and USD 5.0 per instance at
  10:20Z.
- T-LIVE-06 (cold start) has not run yet: M8's last group, three samples with
  16-minute idle waits. Its path follows when committed.
- Per-turn data: `m8-live-smoke-settings-20261028.json` (USD 0.21) and
  `m8-live-full-20261028.json` (all passed, USD 1.23, including 10 concurrent
  streams); each has a `turns` array with first_text_seconds, usage, cost_usd, and
  rag_retrieval entries. The durable report and the suite B report come later. The
  suite B report contains the suite texts; it may be read only after M8 has
  committed it after its single run, "not before".
- Live traffic: "the service is NOT free. Send no traffic until I tell you M8 is
  done." Any request could void a cold sample or move the shared per-instance spend
  meter. After M8 is done, prefer reusing M8's records; if a gap still needs paid
  live turns, send the coordinator the turn list and a USD cap first; paid runs need
  the owner's approval.
- Unchanged: no push, PR, or merge (they go to the owner when M9 is complete); the
  RAGAS disclose-or-rerun question is asked then too.

## Effect on the work

- This session reads only the named M8 files, by `git show`, and does not merge
  `a2/m8-cloud-run`. It sends no request to the live service.
- M9b sections are built from M8's per-turn records first. Cold-start numbers wait
  for T-LIVE-06; T-ROUTE-04 over the live held-out runs waits for the suite B
  report, read only after its committed single run.
- The owner's reading recorded at 10:24Z stands: the M9a RAGAS run is not rerun
  unless the owner decides otherwise when asked.
