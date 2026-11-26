# ADR 0055: M3 Implementation Choices and the Deployed Secrets

- Captured at (UTC): 2026-11-25T05:24:22Z
- Status: accepted. Items 1 and 2 are the owner's decisions (prompt record
  2026-11-25T05:23:51Z); items 3 to 9 are agent decisions under the owner's
  instruction to carry M3 to its acceptance (prompt record
  2026-11-25T03:04:31Z). The owner may change any item.
- Milestone: M3 (checks T-GATE-32, T-GATE-34, T-GATE-35, T-SAFE-18, T-SAFE-22,
  T-DEP-09, T-EVAL-01, T-EVAL-14, T-GATE-51).
- Source: [owner's answers](../prompts/2026-11-25T052351Z-owner-approves-m3-cloud-resources-model-spend-and-secrets.md);
  [owner's instruction](../prompts/2026-11-25T030431Z-owner-asks-to-carry-m3-to-acceptance.md);
  ADR 0007, ADR 0014, ADR 0017 item 10, ADR 0035, ADR 0037, ADR 0042, ADR 0054.

## Context

The work packages of the M3 end-to-end path (ADR 0054) met choices that the
plan leaves open, and the owner answered who creates the deployed secrets.

## Decision

1. Deployed secrets (owner). The cloud deploy script generates the database
   role passwords and the session and edge secrets at random and stores them
   only in Secret Manager, as ADR 0035 allowed for the M1 spike; the agent never
   reads or prints them. The two model keys are entered by the owner.
2. Deployed sign-in passwords (owner). The owner sets the clerk and controller
   passwords; the agent gives the commands, the password is hashed on the
   owner's machine and written into the seed secret, and no value enters the
   repository. Under Docker Compose the committed fixture accounts of
   `deploy/compose/fixture-users.json` sign in; the deployed services refuse
   them (check T-SAFE-22).
3. Checkpoint tables. `db/checkpoint.sql` creates only the schema `checkpoint`
   and declares the four tables of the LangGraph PostgreSQL checkpointer as
   external, with their grant blocks; `db/apply.py` runs the library's own
   setup as the migration role right after that file, then fails when the
   tables differ from the declared ones. No library DDL is copied, so no
   attribution is needed. `desk_rw` holds SELECT, INSERT and UPDATE on
   `checkpoints` and `checkpoint_writes`, SELECT and INSERT on
   `checkpoint_blobs`, nothing on `checkpoint_migrations`, no DELETE and no DDL.
4. Sealing the server. A new step of `db/apply.py`, `seal`, revokes CONNECT
   and TEMPORARY from PUBLIC on every other database of the server, because a
   plain server lets every role connect to and create temporary tables in the
   default databases, a DDL right under ADR 0037. The Compose migration and the
   T-GATE-34 test run it; on Cloud SQL it reports the system databases it
   cannot change, and T-GATE-35 then rests on the connection refusal.
5. Compose authentication. The Compose database accepts a password login only
   for every network connection (`deploy/compose/pg_hba.conf`), each role logs
   in only to the application database, and each container holds only its own
   role's password; the migration container sets the passwords after the
   bootstrap and seeds the fixture accounts after the world load.
6. Reading in test wiring. The layout reader of desk's test wiring imports the
   M2 extractor (`evals/render/extract.py`) when it is used; the production
   reader is the model, and the production image needs no evaluation code
   (ADR 0054, items 2 and 7).
7. The rules-only baseline reads the ledger rows, the registry and the metadata
   of documents and sections, never a section body except to copy a citation's
   quoted span after a rule has chosen the section. Two of its rules go beyond
   a literal reading of the policy while still reading no clause text: when
   several purchase orders match an invoice without a usable reference, it
   proceeds only when every candidate gives the same result (the policy holds
   unless the vendor's shipment record names one, which desk cannot read); and
   it raises the superseding-amendment code when an invoice bills below its
   order and the registry shows another governing document on the invoice
   date than on the order date. On the development set it reaches 61 of 120
   strict successes, 1 of the 24 cases of the A-5 subset; without the two rules
   it reaches 56.
8. Citations. A decision proposal carries its citations (document, version
   hash, section, quoted span and the verifier's verdict), and desk's decide
   node writes them to `cases.citations` as part of the final decision.
9. The ceiling on gate's packet. Until gate recomputes the payable ceiling from
   the ledger (M6), the packet shows the invoice total as the ceiling, and the
   scripted controller's ceiling signal compares with it.

## Alternatives

- Copying the checkpointer's DDL into `db/checkpoint.sql`: the grants file
  would read it directly, but it is copied library code with an attribution
  line, and the attribution's long dash breaks the ASCII-only SQL reader.
- Trust authentication under Compose, as in CI: simpler, but any container
  could connect as any role, which T-SAFE-18 forbids.
- A baseline without the two rules of item 7: a stricter reading of "written to
  win", 5 tasks weaker.

## Consequences

- Grading risk: low. Items 1 and 2 keep the owner-only actions with the owner.
  Item 7 could be read as tuning the baseline to the generator; the rules read
  only structured data, and a stronger baseline makes the A-5 comparison
  harder for the agent, not easier.
- Technical risk: low to medium. A library upgrade that adds a checkpoint table
  stops the migration on purpose (item 3); the seal step can race with a
  database another client creates on a shared server (item 4); the ceiling of
  item 9 is weaker than gate's own recomputation until M6.
