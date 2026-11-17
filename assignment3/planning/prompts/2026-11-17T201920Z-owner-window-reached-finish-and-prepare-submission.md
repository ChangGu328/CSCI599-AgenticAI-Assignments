# Owner Instruction: The Window Has Been Reached; Finish the Remaining Work and Prepare the Submission

- Captured at (UTC): 2026-11-17T20:19:20Z
- Message time: the first owner message after the scheduled window-end run
  (log line "reconcile exit 0 at 2026-11-17T09:26:11Z"); it arrived before the
  clock reading 2026-11-17T20:15:03Z.
- Source: project owner, typed directly in the session that holds the M9
  branch.
- Capture mode: faithful English translation from Chinese, made by the agent.
- Relevant milestones: M8, M9, M10.
- Authority: owner instruction. It adds to the general pre-approval of all
  operations of this work and the adoption of every agent recommendation
  (`planning/prompts/2026-11-15T085814Z-owner-window-first-and-no-rerun.md`;
  `planning/prompts/2026-11-15T181721Z-owner-keep-window-and-finish-remaining-work.md`).
- Working branch at capture: `a3/m9-window-and-report`.

## Translated message

"The 48-hour run window has been reached. Complete the follow-up work and
prepare to submit the assignment."

## Agent interpretation

1. The window is over: the scheduled local run recorded the end at
   2026-11-17T09:25:05Z (48 h 4 min 8 s after the start), started the export
   at 09:25:09Z and reconciled at 09:26:11Z with every rule passing. The agent
   reviews and commits those three evidence files.
2. Next, by ADR 0078 points 4 and 5: pause the restart switch (an allowed
   operation, already due after the export started), remove the one-shot
   scheduled job, then the work after the window in the recorded order: the
   held-out runs, the grader tasks in both laptop states, GT-24, the restart
   and fault drills with restore (ADR 0081 Q20 (b)), the run-now triggers,
   the timed video dry run, the freeze record, the M9 performance comparison
   report and incident list, the M10 documents, the final rubric audit, the
   ZIP and the release manifest.
3. "Prepare to submit" means the agent prepares everything up to the upload.
   The owner keeps the owner-only steps: the video, the Process Log prose,
   every sign-in and secret entry, mail from a second test sender, the
   Brightspace upload and its Comments field. When to submit stays the
   owner's decision.
4. No production change (image, code that enters the image, instance
   configuration, installed skill content, cron definitions, persona files)
   is made; a defect found after the window is disclosed, not fixed. Drills
   that stop the instance or touch a secret version or an IAM binding restore
   every step and leave the instance as frozen for grading.
