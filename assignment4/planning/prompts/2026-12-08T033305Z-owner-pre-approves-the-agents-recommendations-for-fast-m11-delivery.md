# The Owner Pre-Approves the Agent's Recommendations for Fast M11 Delivery

- Captured at (UTC): 2026-12-08T03:33:05Z
- Source: project owner, a typed chat message in the M11 session, received
  shortly before this capture.
- Capture mode: faithful English translation from Chinese.
- Milestone: M11 (sealed evaluation, attack round 2 and freeze).
- Authority: an explicit owner instruction; the reading below is the agent's
  interpretation.
- Working branch: `a4/m11-sealed-evaluation`.

## Translated request

"I need delivery and acceptance pushed forward as fast as possible. You may
skip unnecessary repeated verification. I pre-approve adopting your
recommendations. Push delivery and acceptance forward as fast as possible."

## Agent interpretation

- Where the agent would otherwise ask the owner to choose between options, it
  adopts the option it recommends. It records the choice and the reason in the
  repository before acting, and tells the owner what it did.
- Within M11 this covers the steps the agent recommends on the path to
  acceptance:
  - opening the held-out set once the runner has passed its offline checks;
  - the cloud changes the campaign needs on the release candidate's project
    (loading the world, the reset job, revisions with the same images);
  - Docker and the image pulls for the Compose runs;
  - the paid runs within the 15 USD ceiling;
  - pushing the working branch, opening the pull request, and merging it
    after its exact-head CI passes.
  Before an irreversible step, such as opening the held-out set or merging,
  the agent states it to the owner as it does it.
- "Unnecessary repeated verification" means checks that repeat a result
  already established for the same bytes, such as a second full local suite
  on a commit whose only change since a passing run is records. Each commit
  still goes through the staged ledger check and the pinned gitleaks scan, and
  new code still gets its targeted tests. The pull request still waits for its
  exact-head CI, which the repository rules require.
- Unchanged by this instruction:
  - no push to main except through the pull-request merge;
  - no sealed task id in any record, message or file outside the sealed
    directories;
  - no held-back wording outside the owner's private folder;
  - the model spend ceiling stays at 15 USD;
  - a recommendation that would weaken a security control, change billing
    settings or stop Cloud SQL is still asked first.
