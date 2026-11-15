# Owner Instruction: Keep the 48-Hour Window Running; Finish the Remaining Work of the Assignment

- Captured at (UTC): 2026-11-15T18:17:21Z
- Message time: arrived while the agent was checking the window, between the
  clock readings 2026-11-15T18:04:26Z and 18:14:56Z.
- Source: project owner, typed directly in the session that holds the M7
  branch.
- Capture mode: faithful English translation from Chinese, made by the agent.
- Relevant milestones: M7, M8, M9, M10.
- Authority: owner instruction. It adds to the general pre-approval of all
  operations of this work and the adoption of every agent recommendation
  (`planning/prompts/2026-11-15T085814Z-owner-window-first-and-no-rerun.md`).
- Working branch at capture: `a3/m7-deploy`.
- Preceding message in the same exchange (status only, not captured as a
  decision): the owner asked whether the 48-hour window was running normally.

## Translated message

"Keep the 48-hour window running, help me finish the wrap-up work of this
assignment, and continue with the other parts that are still not finished."

## Agent interpretation

1. The window started at 2026-11-15T09:20:57Z keeps running unchanged. No
   production change (image, code that enters the image, instance
   configuration, installed skill content, cron definitions, persona files,
   secret versions, IAM) until regrades close; only the operations that
   `../AGENTS.md` allows during the window.
2. "Remaining work" is the rest of the milestone plan: finishing M7 (the CI
   run on the pull request, the M7 mark, the merge), M8 (deployed acceptance
   on the frozen build, using the M8 preparation already on branch
   `a3/m8-deployed-acceptance`), M9 (window end, evidence export within 60
   minutes, reconciliation, incident list, performance comparison report)
   and M10 (documentation, security audit, Process Log facts, final rubric
   audit, ZIP, release manifest).
3. Work that would change production (fault drills that change a secret or
   an IAM binding or stop the instance, the stop-and-start restart drill)
   does not run during the window; it waits for the window end and the
   owner's go, as the window rules and ADR 0075 point 5 say.
4. Owner-only actions stay the owner's: recording the video, the Process Log
   prose, the Brightspace upload and its Comments field, account, secret and
   OAuth actions, and planting the synthetic seed mail from the second test
   sender. The agent prepares each of them and says what is needed and when.
5. Under the general pre-approval, the agent may make the root-level change
   that the M7 CI run needs (the CI workflow), on its own branch, and merge
   pull requests after their checks pass. This is an agent interpretation of
   the general approval, recorded as such in the decision record.
