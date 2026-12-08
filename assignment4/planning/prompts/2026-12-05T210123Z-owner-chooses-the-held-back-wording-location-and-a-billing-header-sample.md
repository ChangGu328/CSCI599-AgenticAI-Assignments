# The Owner Chooses Where the Held-Back Wordings Live and Asks for a Billing Header Sample First

- Captured at (UTC): 2026-12-05T21:01:23Z
- Source: project owner, answers to a structured two-question dialog in the
  M11 session, given a few seconds before this capture.
- Capture mode: the owner's selections among options that the agent wrote in
  English; the chosen option labels are quoted, and the option texts are
  summarized. No translation was needed.
- Milestone: M11 (preparation while M9 is open); checks T-ADV-08 and
  T-GATE-58; requirements ADV-01, ADV-08, ADV-09, REP-06, REP-07 and LLM-05.
- Authority: explicit owner choices; the reading below is the agent's
  interpretation.
- Working branch: `a4/m11-sealed-evaluation`, cut from `origin/main` at
  `619a06b0`, with the M10 records-only commit `c0dd1866` merged.

## Translated request

The dialog was in English. Each question stated the grading and the technical
risk and the agent's recommendation.

1. Where the held-back attack wording file of round 2 (14 wordings, two per
   catalog entry; the file checker reported no problem) lives outside the
   repository. The owner chose "Private folder (Recommended)": a new folder
   outside the repository and outside every session's working folders, so
   that the M9 and M10 sessions do not come across it. The agent copies the
   file unchanged, checks its digest again and then records the digest; the
   owner keeps one more backup copy. The question stated that check T-ADV-08
   needs the file's SHA-256 in the ledger before the release-candidate tag,
   that a lost or changed file fails that clause, and that the file must
   never be opened and saved in an editor.
2. Decision O9, the billing data of check T-GATE-58. The owner chose "Header
   sample now (Recommended)": the owner exports from the billing console's
   report page a CSV of the window that starts on 2026-11-25 (custom range to
   2026-12-02 or later, grouped by SKU, daily), keeps only its first line, the
   column names, and saves it as `billing-header.csv` in the private folder of
   question 1; once the agent has adapted the tool, the owner exports the
   whole window. The question stated that without the export the check has no
   evidence and M11 cannot close, that a console export may lack daily rows or
   a split by Cloud Run service (then the tool labels an estimate with its unit
   price and quantity, which the check allows), that the billing export to a
   data warehouse must never be enabled because that changes a billing
   setting, and that Cloud SQL must not be stopped inside the window.

## Agent interpretation

- The wording file is copied byte for byte into the owner's private folder.
  Its path is not recorded in any repository file, event or message to
  another session. The repository receives only the digest record written by
  `scripts/held_back_wordings.py digest` under `planning/evidence/` and one
  change event that pins it and states the 64-hex SHA-256 in its summary. The
  wordings never enter the M9 or M10 sessions.
- The copy in the session's scratch directory is kept as a second copy until
  the owner confirms the backup; it is not part of any record.
- The billing header sample and, later, the whole export stay in the private
  folder and never enter the repository. Only computed line items, without
  project or billing-account columns, become evidence, after M9 is merged and
  through the check's own script. No billing setting is changed, nothing is
  enabled, no project id or number and no billing account is recorded, and
  Cloud SQL is not stopped.
- Not granted by these answers: a push, a pull request, a merge, a cloud
  action or gcloud command, a paid call, Docker, a download, a lock change, a
  milestone event and a decision record.
