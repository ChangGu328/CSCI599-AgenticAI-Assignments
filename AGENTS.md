# Repository instructions

- Keep this individual coursework repository private. Do not share source with other students.
- Write all repository content, code comments, commit messages, and deliverables in English. Chinese conversation with the owner is permitted.
- Work within the relevant assignment directory. Read its local `AGENTS.md` before editing it.
- Every assignment must be independently runnable and deliverable. Never require a parent file, parent virtual environment, root-level import, or Git checkout for normal assignment commands.
- Assignment 1 has complete local instructions in `assignment1/AGENTS.md`; preserve that independence.
- Protect existing files. Do not add credentials, private keys, raw sensitive logs, virtual environments, or dependency directories to Git.
- Distinguish plans from verified work. Record actual changes and validation in the assignment's planning directory. Do not fabricate evidence or personal learning narratives.
- Automatically preserve material user prompts and decisions during every agent work unit, without waiting for another reminder. Follow the assignment-local capture policy; save reviewed English records and corresponding events before acting on new material instructions and before handing off or ending the work unit.
- Use small reviewable commits. Run the assignment-local checks before committing. Do not force-push or rewrite published history.
- Before each new stage/milestone or distinct requirement, create a fresh, clearly named non-main branch and perform all related development there, including documentation and prompt/decision records. Verify the current branch before edits and commits.
- Never commit development work on main or run any Git push that updates a remote `refs/heads/main`, including `HEAD:main`, a locally created merge commit, or an implicit/multi-ref push. Push only the explicit working branch. Update remote main only through a reviewed GitHub pull-request merge after local checks and exact-commit CI pass; refresh local main by fetching and fast-forwarding from origin/main. Missing server-side branch protection is not an exception.
- Prefer agent-assisted coding and automation for scoped, reviewable work. Delegate independent tasks with non-overlapping file ownership when useful, then inspect and validate the combined result.
- Follow the assignment's safety workflow. Verify both the working tree and staged content, preserve essential sanitized evidence, and scan Git history before pushing. Private visibility does not make credentials safe to commit.
- Assignment 2 has complete local instructions in `assignment2/AGENTS.md`; preserve that independence. Assignment 2 commits touch only `assignment2/` unless the owner approves a root change on its own branch. By owner decision, Assignment 2 has no CI; its PRs merge after the assignment-local checks in `assignment2/AGENTS.md` pass on the exact PR head.
- Assignment 3 has complete local instructions in `assignment3/AGENTS.md`; preserve that independence. Assignment 3 commits touch only `assignment3/` unless the owner approves a root change on its own branch. By owner decision, Assignment 3 uses CI: its PRs merge after the `Assignment 3 offline verification` workflow passes on the exact PR head. That workflow has no credentials; live checks run locally in their milestones.
- The Assignment 3 rubric offers credit for a custom skill published to a public repository. If the owner chooses it, that skill alone may be published, in a separate new repository with fresh history, and only with the owner's explicit approval at the time of publication. Everything else stays private.
- Assignment 4 requirements are unknown. Do not invent its design or implement shared runtime abstractions in anticipation of it.
