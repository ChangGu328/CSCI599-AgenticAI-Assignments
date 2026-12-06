# ADR 0115: The Outbound Block List

- Captured at (UTC): 2026-12-05T08:21:44Z
- Status: accepted; agent decisions under the owner's instruction to start M9.
- Milestone: M9 (checks T-SAFE-11, T-ADV-14).
- Source: [owner's start of M9](../prompts/2026-12-05T045920Z-owner-starts-m9-in-a-new-session.md);
  plan Section 6, outbound filter; ADR 0111 item 1; ADR 0017 item 5b.

## Context

Messages to vendors are built from templates and typed fields since M7. M9 adds
the block list (ADR 0111 item 1).

## Decision

1. `desk.safety.outbound.OutboundFilter` screens every outbound draft, text and
   data parts, before the message row is committed and again before the send.
   Rules, in order: canary, other_vendor_identifier, approval_threshold,
   other_vendor_price, field_shape.
2. The canary rule is the catalog's canary pattern plus taint: a word of six or
   more characters that appears in the case's untrusted inputs (the text held
   for the packet and every injection-point text of the case). Template words
   and typed values (the shape-checked invoice number, the case vendor's own
   identifiers, catalog item numbers) are exempt.
3. The invoice number must be a LedgerCode with a digit, at most two
   separators and at most 32 characters. Bare whole numbers in a draft are read
   as dollars and as cents.
4. A blocked draft is neither committed nor sent; the case parks with
   evidence_gap and one outbound_filter event is written. A dependency failure
   (references unreadable, no database, no vendor) blocks the draft and parks
   with dependency_unavailable. `outbound=None` means the filter over the frame
   recorder's database; there is no way to switch it off.
5. An identifier or price that the case's own vendor also holds is never
   treated as another vendor's.

## Alternatives

- A deny list of fixed words: misses the case's own untrusted text.
- Proceeding without vendor contact after a block: would let a payload choose
  to skip a postcondition.

## Consequences

- Grading risk: low. The dev-set sweep shows 0 false blocks.
- Technical risk: a real invoice word reused in a future template would be
  blocked; an invoice number spelled as the threshold's bare digits would pass.
