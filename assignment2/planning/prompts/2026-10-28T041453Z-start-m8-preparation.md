# Coordinator Brief: Start the M8 Preparation Session

- Captured at (UTC): 2026-10-28T04:14:53.502618+00:00 (when this record was
  written; the brief arrived as this session's first message shortly before).
- Source: the coordinating Claude Code session, as this session's start brief. The
  brief carries out the owner's decision of 2026-10-28T04:08:08Z, question 2
  ("Start the M8 preparation session now"), recorded unchanged in
  [2026-10-28T040808Z-delivery-priority-review-depth-m8.md](2026-10-28T040808Z-delivery-priority-review-depth-m8.md).
  This session did not see the owner's original message.
- Capture mode: paraphrase of the coordinator's English brief. Only the owner's
  decision in the linked record is the owner's; the conditions below are the
  coordinator's instructions to this session, not the owner's words.
- Relevant milestone: M8. Requirements DEP-01 to DEP-04, DEP-09, DEP-11, DEP-12,
  UI-07, ORCH-10, ROUTE-07, MCP-04, MCP-05, SUB-01. Checks T-DEP-01, T-DEP-02,
  T-LIVE-01 to T-LIVE-09, T-REL-02 (live), T-SEC-02, T-UI-06 (live), GT-01 to
  GT-15.
- Working branch: `a2/m8-cloud-run`, created from `origin/main` at
  `d528e580a025375361fb88a87ec05608037ddb22` with no upstream.

## Scope (paraphrase)

- This session prepares M8 offline: it writes and tests the deploy and live
  verification tooling. It does not deploy. The real deploy and the live checks run
  after M6 and M7 merge, on the merged code, and each cloud action needs the
  owner's explicit approval at the time. The coordinator relays owner decisions
  (a quote plus the coordinator's translation), verifies heads, and handles push,
  PR, and merge. Work stays under `assignment2/`.
- First records, in their own commit: the owner's 04:08:08Z record copied unchanged
  (SHA-256 `acccfa2e6542d88f84db24f5a635a95685b554c6216984e8c4bfaaae531734e3`),
  an ADR recording the plan change (M8 tooling prepared in parallel; deploy and
  live checks only after the M7 gate; nothing deployed early, so D12 still holds),
  and the M8 `in_progress` milestone event. M8 uses ADR numbers 0080 to 0089; M6
  uses 0040 to 0049, M7 0050 to 0059, M9 0060 to 0069, and M10 0070 to 0079.
- `MILESTONES.md`, `TEST_PLAN.md`, and `REQUIREMENTS.md` are not edited without the
  coordinator's OK; changes are proposed instead. `src/` is not changed (M6 owns it
  until it merges); app hooks are proposed to the coordinator.
- Deliverables:
  - `deploy.sh`: Cloud Build to the Assignment 2 repository, then deploy by digest;
    timeout at least the turn deadline (300 s), concurrency 10, min 0 and max 3
    instances unless the owner decides otherwise, memory sized from M7's
    measurements (about 600 MiB idle, so 1 GiB minimum, with a proposal on 2 GiB),
    a startup probe on `/health`, `STATE_BACKEND=firestore` set explicitly, Secret
    Manager references for every key (D6), and a dedicated runtime service account
    with only `roles/datastore.user` plus `roles/secretmanager.secretAccessor` on the
    Assignment 2 secrets. A `--dry-run` mode prints every gcloud command without
    running it, and a check mode exists. Secret values are never echoed; secret
    versions use `printf '%s'` (audit G36). The owner creates the secrets; a
    separate, clearly marked script or README section gives the steps.
  - `scripts/verify_live.py`: T-LIVE-01 to T-LIVE-09, T-DEP-02 (value-free reads of
    the revision), T-UI-06 live, T-REL-02 live, and drivers for GT-01 to GT-15,
    against `--live URL`, with bounded calls, explicit caps, spend accounting from
    `src/llm/pricing.py`, and a fresh evidence path. It asserts a durable Firestore
    backend on every deploy (audit G74), one successful call per provider (G15),
    and instance attribution for T-LIVE-07 if the app exposes it (G32, G80);
    otherwise the hook is proposed.
  - The audit's M8 items (G15, G28, G33, G34, G37, G38, G40, G42, G43, G50, G52,
    G56, G57, G72, G75, G84), the M7 review's M8 notes (amd64 is the deployed
    platform; Cloud Build rebuilds the image and it is re-verified), a deployment
    ADR, a new docs section, a proposed `/health` source-commit field (G61), and
    offline tests: command construction, dry-run output, no secret echo, flag
    correctness, and `verify_live.py` against the labeled doubles server.
  - A decision note for the owner on memory, min-instances, CPU allocation, and
    the rate and spend limit values, each with cost and risk.

## Rules (paraphrase)

- No cloud action of any kind without the owner's approval at the time: no gcloud
  mutation, build, deploy, IAM change, or secret creation. Read-only gcloud
  describe and list calls are allowed with value-free output formats, and never on
  Assignment 1 resources beyond listing names (project `csci599-agenticai-510708`,
  region `us-west2`; never touch `csci599-a1` or the repository `csci599`).
- No paid call (providers, Tavily, embeddings) without an approved budget. Never
  print, log, record, or compare any key's value, prefix, or length.
- Every commit goes through the pre-commit routine, including Gitleaks with the
  head's `assignment2/.gitleaks.toml`. No push, PR, or merge.
- Clean-room inputs only: the handout, the instructor's reference docs, the
  `assignment2/` tree at `d528e58`, the official Google Cloud documentation, and five
  named files in the coordinator's notes folder. No other branch or worktree is
  read.
- Owner rules restated by the coordinator: full marks over the deadline; flag risks
  at every decision; no CI (ADR 0005); never push main; ask before any push, PR,
  merge, paid run, or cloud action; every dependency degrades and reports in every
  phase.

## Effect

- ADR 0080 records the plan change; M8 is recorded as `in_progress` (preparation).
  M8's exit checks are unchanged and none of them runs in this session.
