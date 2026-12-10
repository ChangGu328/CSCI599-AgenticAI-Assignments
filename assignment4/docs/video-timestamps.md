# Video Timestamps

The timestamp table of the demo video (Deliverable 2), measured on the MP4
file that is uploaded.

- File: `countersign-demo-rc4-m10-g82-01.mp4`, SHA-256
  `0f3dbf04205b86a4ecb0843abf00bd2d1fa32967cc1f0ced86192c1e30a6259e`.
- Running time: 548.912 s (9:09), read back from the file; it equals the sum
  of the eleven narration audio segments.
- Streams: H.264 (High profile) video, 1920x1080 at 30 frames per second, and
  AAC audio, 48 kHz, 2 channels.
- Source of the frames: one passing run of the storyboard on release candidate
  4 (commit `b0b9a26de17e179f138bdb1021228868fdedcca1`) in its deployed
  topology, with the pinned live model, run `m10-g82-01` on 2026-12-07, after
  one reset to the demo world. Each segment shows full-page captures of the
  deployed services' pages taken at the end of a beat, cropped and panned at a
  readable scale; each frame's caption names the beat and the UTC time at
  which it was captured.
- Not shown as frames: the phone-width packet page of beat 8, gate's memory
  view in beat 10 and case 2's trace in beat 7. The narration describes them;
  the frames show the inbox, case 1 after the approval and case 3's recall.
- Narration: text-to-speech audio (macOS `say`, Samantha voice), stated on
  screen as AI-generated, with captions.
- Opening caption (0:00 to 0:05, silent, over beat 1's opening hold): the five
  claimed features in the handout's words: Multi-step planning with
  self-correction; Human-in-the-loop approval workflows; Multi-agent
  collaboration via A2A protocol; Agentic RAG with iterative retrieval;
  Long-term memory with cross-session persistence.
- Labels on every frame: "Countersign rc-4 (commit b0b9a26d) - recorded run
  m10-g82-01, 2026-12-07 UTC - frames of the deployed system, live model";
  "Case 1 = vendor invoice MAL-9562421, case c5e2e66c"; "Narration:
  AI-generated voice (macOS say)".
- Cuts: the model waits and the redeploy removed between the run's beats are
  captioned with their lengths as the run log measured them: model wait cuts
  of 70.6 s (case 1 intake) and 27.8 s (case 2 intake) in beat 2, the
  redeploy cut of 98.8 s (all three services) in beat 9, and a model wait cut
  of 46.8 s (case 3 intake) in beat 10.

| Segment | Time | Feature named on screen | What is shown |
| --- | --- | --- | --- |
| Beat 1 | 0:00 to 0:47 (47.22 s) | none (guardrail: permission scoping) | 0:00-0:47: Desk's status page: build, revision, and the boundary probe run as desk_rw (end of beat 1, 08:05:18 UTC); caption: Grants file: db/grants.sql |
| Beat 2 | 0:47 to 1:33 (45.57 s) | none | 0:47-1:06: Case 1 page (MAL-9562421): the reader's typed fields, bank numbers masked (end of beat 2, 08:06:59 UTC); 1:06-1:33: Case 1 page: no long-term memory recalled; plan version 1, an expectation per step (end of beat 2, 08:06:59 UTC); caption: run log: model wait cut: 70.6 s (case 1 intake), model wait cut: 27.8 s (case 2 intake) |
| Beat 3 | 1:33 to 2:17 (44.33 s) | Multi-step planning with self-correction | 1:33-1:58: Case 1 page: line 4 bills 34 BX; the trace shows the failed check and the revisions (end of beat 3, 08:07:00 UTC); 1:58-2:06: Plan version 2 with its diff from version 1 (end of beat 3, 08:07:00 UTC); 2:06-2:17: Plan version 3 adds the vendor dispute (open_vendor_dispute) (end of beat 3, 08:07:00 UTC) |
| Beat 4 | 2:17 to 3:13 (55.92 s) | Multi-agent collaboration via A2A protocol | 2:17-2:59: Raw A2A frames of case 1: card fetch, input-required, completed; credentials redacted (end of beat 4, 08:07:03 UTC); 2:59-3:13: Case 1 evidence trail: the A2A task in state TASK_STATE_COMPLETED (end of beat 2, 08:06:59 UTC) |
| Beat 5 | 3:13 to 4:15 (61.73 s) | Agentic RAG with iterative retrieval | 3:13-3:47: Citation viewer of case 2 (KAL-560459): retrieval rounds, needs and the gap list (end of beat 5, 08:07:05 UTC); 3:47-4:15: Citation viewer: the cited section, registry, verifier and the marked span (end of beat 5, 08:07:05 UTC) |
| Beat 6 | 4:15 to 4:59 (44.52 s) | Human-in-the-loop approval workflows | 4:15-4:42: Case 1 trace: checks hold after the vendor's reply; the interrupt holds the request id and packet hash (end of beat 2, 08:06:59 UTC); 4:42-4:59: Gate's approval inbox: case 1's request, pay in full, unit_of_measure (end of beat 6, 08:07:10 UTC) |
| Beat 7 | 4:59 to 5:55 (55.52 s) | none (guardrail: input validation) | 4:59-5:24: Desk's red-team page: case 2's upload with the canary, tamper flag, injection point invoice_text_layer (end of beat 7, 08:07:13 UTC); 5:24-5:31: Gate's approval inbox: case 2's card (KAL-560459) carries the tamper flag (end of beat 6, 08:07:10 UTC); 5:31-5:55: Desk's red-team page: the canary counted only at its injection point; 0 model calls, tool calls, A2A frames (end of beat 7, 08:07:13 UTC); caption: guardrail function: scan_upload |
| Beat 8 | 5:55 to 6:58 (62.90 s) | Human-in-the-loop approval workflows | 5:55-6:14: Gate's approval inbox before the decisions (the packet pages were not kept as frames) (end of beat 6, 08:07:10 UTC); 6:14-6:33: Case 1 after the approval: decision, payment and the trusted memory fact (end of beat 8, 08:07:22 UTC); 6:33-6:58: Gate's approval inbox before the decisions: case 2's card with the tamper flag (end of beat 6, 08:07:10 UTC) |
| Beat 9 | 6:58 to 7:43 (45.53 s) | Long-term memory with cross-session persistence | 6:58-7:09: Before the redeploy: desk's status page, revision csci599-a4-desk-demo-1207-033845 (end of beat 1, 08:05:18 UTC); 7:09-7:43: After the redeploy and a new sign-in: gate's footer shows a new revision and a later process start (end of beat 9, 08:09:05 UTC); caption: run log: redeploy cut: 98.8 s (all three services) |
| Beat 10 | 7:43 to 8:45 (61.93 s) | Long-term memory with cross-session persistence | 7:43-7:51: Case 3 (MAL-8413818, vendor V001), uploaded in the new session: one line, 48 EA (end of beat 10, 08:09:55 UTC); 7:51-8:22: Case 3 recalls case 1's trusted fact, written by gate_rw before the redeploy; footer: new desk revision (end of beat 10, 08:09:55 UTC); 8:22-8:45: Case 3 bills single units (EA) and waits for a controller; its evidence trail (end of beat 10, 08:09:55 UTC); caption: run log: model wait cut: 46.8 s (case 3 intake) |
| Beat 11 | 8:45 to 9:09 (23.74 s) | none (end to end) | 8:45-9:09: Case 1 evidence trail from upload to payment; footer: served by the new desk revision (end of beat 11, 08:09:56 UTC) |
