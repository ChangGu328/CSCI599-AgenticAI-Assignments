# Owner Decisions: Push and Pull Request, ADR 0054, Account Confirmations

- Captured at (UTC): 2026-11-14T05:04:06Z
- Source: project owner, M5 session; answers chosen from options the agent
  offered in one question sheet of 4 questions.
- Capture mode: the questions and options were written by the agent in
  Chinese; the text below is a faithful English translation of each chosen
  option. The owner typed no free text.
- Relevant milestones: M5; T-DOC-03, T-SEC-14, T-MEM-05, ROUTE-30.
- Authority: owner decision.
- Working branch: `a3/m5-memory`.

## Questions and chosen answers

1. Question: M5 needs one CI run on the pull-request head (T-DOC-03). Push
   the branch `a3/m5-memory` (19 unpushed commits, secret scan clean) and
   open a pull request? No merge; the merge is asked separately.
   Answer: "Push and open a pull request."
2. Question: accept ADR 0054, which carries the clauses that cannot be met
   inside M5 forward unchanged to M6, M7, M8 and M10 and marks M5 "complete
   with carried clauses" after CI passes? (125 clauses, 38 met, 87 open.)
   Answer: "Accept ADR 0054."
3. Question: which of these statements are true? (several may be chosen)
   Chosen, all four:
   - "No personal or university mailbox or calendar is connected": the
     assistant is connected only to the class test Gmail and Calendar
     account.
   - "The test mailbox holds no real correspondence": the test mailbox and
     calendar hold only synthetic data, no real exchange with a real person.
   - "Both Telegram bots are dedicated": the development bot and the
     production bot were created for this course only and are used for it
     only.
   - "The laptop can run Gemma 4 E2B": no hardware-accommodation note is
     needed (ROUTE-30).
4. Question: which kind is the Telegram user account that talks to the bot?
   Answer: "An existing personal account, recorded as an exception." The
   option stated the grading risk: it is not a dedicated account.

## Agent interpretation

- Approved: push of the one branch `a3/m5-memory` and one pull request. Not
  approved: a merge, any push to main.
- ADR 0054 is accepted as written, including its point 5 (4 scan
  exceptions). The mark follows a passed CI run on the pull-request head.
- The four statements of answer 3 are owner attestations. No agent verified
  them. The statement on the bots does not say which bot is production.
- Still open after these answers: the ChatGPT sign-in against SEC-45, the
  GitHub account name in evidence files, the Tailscale tailnet, the shared
  Google Cloud project, the Tavily and NVIDIA keys, and whether the invented
  profile names collide with a real person.
