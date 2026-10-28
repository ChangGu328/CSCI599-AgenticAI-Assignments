# ADR 0053: The Image Runs python:3.13-slim at Python 3.13.18; AGENTS.md Names Both Runtimes

- Captured at (UTC): 2026-10-27T22:19:17.111875+00:00
- Status: accepted by explicit owner decision in this session.
- Relevant milestone: M7. Requirement DEP-10; checks T-CON-01, T-CON-02.
- Source: [owner decision](../prompts/2026-10-27T221917Z-m7-base-image-python-3-13-18.md).
- Confirms: [ADR 0051](0051-m7-container-image-design.md) decision 1 (it was a
  recommendation awaiting the owner). Amends, in part: the Python sentence in
  `AGENTS.md` ("Use Python 3.13.15 (the handout's `python:3.13-slim`) ...") and
  ADR 0007's single-interpreter statement, for the container only. The native
  toolchain of ADR 0007 is unchanged.

## Decision

1. Both Dockerfile stages stay on `python:3.13-slim` pinned by the index digest
   `sha256:b3575dcf816cdacc5292df77a6e3e59b8941631078373a045efa2ac1e9c5c3b2`
   (Python 3.13.18, Debian trixie, built 2026-10-26).
2. Local development keeps Python 3.13.15 and uv 0.12.18 (`.python-version`,
   ADR 0007); uv 0.12.18 cannot install a newer 3.13.
3. `AGENTS.md` now says so: 3.13.15 with uv 0.12.18 locally, and the
   digest-pinned handout tag in the image, with the application suite also run
   inside the image.
4. The digest is re-resolved at the post-M6 gate build (ADR 0050). If
   `python:3.13-slim` has moved by then, keeping or moving the pin is a new
   decision with its own record; the gate never silently follows the tag.

## Facts checked when this ADR was written

- python.org's 3.13.18 page (dated 2026-10-25, read 2026-10-27): an expedited
  security release. The `ssl` module now blocks the compromised eMudhra
  intermediate CA keys. It also updates the bundled Expat to 2.9.0
  (CVE-2026-77214, CVE-2026-102633), rejects tarfile links that replace the
  destination (CVE-2026-114583), and fixes a `tempfile.TemporaryDirectory`
  cleanup race. 3.13 is security-fixes only.
- python.org's 3.13.16 page lists eight CVE fixes, among them CVE-2026-19553 in
  `SSLContext.wrap_bio()`, which asyncio's client TLS uses (ADR 0051).

## Risks

- **Patch mismatch.** The native suites run on 3.13.15 and the image on 3.13.18.
  Mitigation: `verify_container.py suite` runs the application pytest suite
  inside a throwaway image built FROM the image under test, on the image's own
  interpreter and packages.
- **A new release.** 3.13.18 is two days old. Its notes list only security fixes,
  but a fresh release has had less field use. Mitigation: the same in-image suite,
  plus every container scenario, runs on it before the gate passes.
- **Grading.** None found: the handout names `python:3.13-slim`, which this is.

## Alternatives considered

- `python:3.13.15-slim` (`sha256:7c61056e...cd3b`): exact parity with the native
  checks; not chosen by the owner because it lacks the security fixes above.
