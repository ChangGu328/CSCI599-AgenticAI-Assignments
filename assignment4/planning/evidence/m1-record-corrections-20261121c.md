# Corrections to Earlier M1 Records, Fourth Note

- Recorded at (UTC): 2026-11-21T08:37:29Z
- Written after an independent re-check of the M1 cloud evidence, before the
  evidence and ADR 0037 were pinned.

The records named below are immutable. This file states what each of them
rendered inaccurately, and where the correction lives. Nothing here changes a
decision.

1. The prompt record
   `planning/prompts/2026-11-21T070731Z-owner-accepts-the-redefinition-of-the-a4-ddl-right-condition.md`
   (event `20261121T070809359901Z-prompt-77b1cdac9d`), section "Translated
   request", translates the agent's Chinese closing message. Two of its
   sentences render one Chinese verb as "narrowed". That verb means
   "loosened": made easier to pass. In plain English "narrowed" can read as
   "made stricter", so the record softens the grading risk that the owner was
   shown. The same message used that verb for rule 2's "not weakened". One
   modal is also rendered too strongly: "reduces" stands for "can lessen". The
   faithful renderings of the two sentences:
   - "Grading risk medium: a literal reader will see that the condition was
     loosened after a failure; your making the decision can lessen that."
   - "Grading risk: no one can say that the condition was loosened, but M1 has
     a waived check, and a waiver is not a pass."

   The owner's own words, "Accept redefinition", are recorded verbatim and
   correctly, and the owner's decision is unchanged. ADR 0037 uses rule 2's
   word: the condition is weakened.
2. The message of commit 892c584 says that the first DDL-right gate let the
   CONNECT privilege stand in for a connection. That gate selected the
   databases by the catalog flag `datallowconn` and counted CREATE and
   TEMPORARY on every one of them, whatever `desk_rw`'s own CONNECT privilege.
   The correct description is in ADR 0037 (Context) and, since commit 2fc9769,
   in the spike's READMEs.
