# ADR 0071: M7 Re-Decisions - Broker User, Secret Count, Memory Plugin Approval

- Captured at (UTC): 2026-11-15T07:05:00Z
- Status: accepted. Agent proposals adopted under the owner's general approval
  of 2026-11-15 (ADR 0072). The owner did not state any point below in words.
- Relevant milestone: M7.
- Source: `planning/prompts/2026-11-15T062624Z-owner-pre-approves-all-m7-operations.md`;
  ADR 0024 point O4, ADR 0048 point 4, ADR 0051, ADR 0023 item D2.
- Decision ID: ADR-0071.

## Context

Three earlier records leave M7 a commitment that the deployment of ADR 0070
cannot keep as written, or a question that M7 has to settle.

## Decision

1. Broker user (re-decides ADR 0048 point 4, which said the gap "a process
   that holds the broker key and states the owner identity can send" is
   closed at M7 by a second OS user for the broker). The broker runs as the
   same non-root user as the agent. Cloud Run starts the container with
   no-new-privileges (seen in M1: `NoNewPrivs 1`) and the image runs as a
   non-root user (T-SEC-09), so no process in it can switch to another user:
   that needs root or a set-user-id helper, and no-new-privileges disables
   the latter. What M7 builds instead: the broker key is a new random value
   at each boot, known only to the broker and the plugin; the Google client
   and token files are in a private runtime directory with mode 600, outside
   the Hermes home and outside every snapshot; the agent has no terminal,
   file, code or browser tool to read them (T-SEC-07). The gap of ADR 0048
   point 4 stays open as a residual risk and is listed as such in the
   security audit (M10).
2. Secrets in Secret Manager (closes ADR 0024 point O4 as it proposed). The
   Tavily key is kept in Secret Manager. The NVIDIA key is not created while
   the second cloud model is not built (ADR 0023 item D2); nothing in the
   image would read it. T-SEC-10 is judged on the credentials of the expiry
   ledger that the deployed build reads: 7 of 7 (ChatGPT sign-in state of the
   instance, Tailscale auth key, Google OAuth client, Google token, Telegram
   production bot token, API server key, Tavily key). The operator key of the
   run-now endpoint is a further Secret Manager entry, added to the ledger as
   a credential row; it is read the same way.
3. Memory source plugin (completes the installation that ADR 0051 left to
   M7). `a3_memory` becomes the second approved plugin of the security
   baseline, and its toolset `a3_memory` (one read-only tool,
   `memory_sources`) is approved on every platform row. The isolation check
   keeps refusing every other plugin.

4. The static scan of T-SEC-18 (`tests/security/test_only_send_path.py`, M4)
   is extended to the two M7 packages, `a3_supervisor` and `a3_web`, which are
   service code and are held to the same tables. Every new entry carries its
   reason: the modules each file may use, the attributes, the hosts (the
   Secret Manager endpoint, the web UI listen address, the Unix socket host of
   tailscaled) and the file names that look like hosts. One rule changes: a
   service file may start programs when it is listed in
   `SERVICE_PROGRAM_STARTERS`, and exactly one is, `src/a3_supervisor/children.py`,
   which starts the instance's helper processes from fixed command lists. The
   mail-program check applies to it as to the developer tools. The detector
   tests that used `os.killpg` as an unlisted attribute now use `os.nice`,
   because the supervisor lists `os.killpg` to stop a helper's process group.

## Alternatives

- Point 1: run the container as root and drop each helper to its own user:
  not chosen; it breaks the non-root measure of the security design and
  T-SEC-09. A second container in the instance for the broker: not chosen;
  the containers of one instance share its network namespace and the broker
  is reached over loopback anyway, so the gain is small and the instance
  layout becomes a new M7 risk.
- Point 2: create an NVIDIA secret now with no reader: not chosen; it would
  count as a read-at-run-time credential that is never read.
- Point 3: leave `a3_memory` out of the deployment: not chosen; the deployed
  part of T-MEM-07 (M8) needs it.

## Consequences

- Grading risk: point 1 keeps a disclosed gap in the email-send isolation; a
  grader reading the security audit sees a same-user broker. Point 2 changes
  how the count of T-SEC-10 is read; the NIM fallback stays unbuilt and its
  fault-matrix cells (F03, F04, F06) answer through the local model or a
  clear message instead.
- Technical risk: low for points 1 to 3. Point 3 adds one read-only tool to
  every platform.
- Grading risk, point 4: the M4 evidence of T-SEC-18 was produced before the
  supervisor existed; the extended scan is the evidence from M7 on. A reader
  may see a security check widened. The widening is one named file with its
  reason, and the check that no starter names a mail program still runs.
  Technical risk, point 4: the supervisor can start any program its command
  lists name; a test override of the lists is read from the instance
  configuration, which only the deployer can set.
