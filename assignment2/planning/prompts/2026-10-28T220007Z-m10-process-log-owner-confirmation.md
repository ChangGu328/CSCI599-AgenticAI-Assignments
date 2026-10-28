# Owner Confirmation: Commit the Drafted PROCESS_LOG.md Verbatim

- Captured at (UTC): 2026-10-28T22:00:07.262Z, the time of the owner's reply in the
  coordinating session.
- Source: the project owner, directly in the coordinating session.
- Capture mode: the owner chose a reply written in English; this record quotes it.
- Relevant milestone: M10 (handout Section 5.5, requirement SUB-08, check T-DOC-06).
- Follows: `m10-release-ttl-monitoring-processlog-record-20261028T215305Z.md`,
  question 4. In that record the owner asked the coordinator to draft the file.

## What the owner reviewed

The coordinator showed the owner the full text of the draft in the coordinating
session. The draft was written from repository records only:
- 292 words in the four required sections, counted with
  `scripts/package_source.py`'s `process_log_words` at M10 head 5115b85;
- ASCII only;
- no skeleton markers.

The same text is in the coordinator's notes folder as `PROCESS_LOG-owner-confirmed.md`,
with SHA-256 915037aec39c2f03263156861af451c75163096f1c2123042b13f9ab1d05f3f5.

## The owner's reply

"The PROCESS_LOG draft is fine; have M10 commit it verbatim."

## Effect

- M10 copies `PROCESS_LOG-owner-confirmed.md` byte for byte to
  `assignment2/PROCESS_LOG.md`.
- It checks that the SHA-256 is unchanged, commits the file, and builds the final ZIP
  from that commit.
- The text is the owner's adopted process log. The coordinator drafted it at the
  owner's request (record of 21:53:05Z).

## Why this record is outside the repository

The coordinator does not commit. M10 commits this record unchanged, in the same commit
as the process log or just before it.
