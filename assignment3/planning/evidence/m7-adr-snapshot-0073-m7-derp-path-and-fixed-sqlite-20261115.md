# ADR 0073: M7 Runtime Findings - Tailscale over DERP, a Fixed SQLite, the Version Stamp, the Deadline Store

- Captured at (UTC): 2026-11-15T08:20:00Z
- Status: accepted. Agent proposals adopted under the owner's general approval
  of 2026-11-15 (ADR 0072). The owner did not state any point below in words.
- Relevant milestone: M7.
- Source: the first deployed runs of 2026-11-15 (build and instance logs);
  ADR 0070.
- Decision ID: ADR-0073.

## Context

The first instance (image `sha256:bb9db4cc...`, boot `edc684fa2855`) answered
on its public URL, but three facts appeared that the offline tests could not
show.

1. A local turn never reached the laptop. The router sent the request through
   the SOCKS5 listener of tailscaled; after 60 s it timed out and failed over
   to the cloud model (logged `simple_task_local_unavailable`). The laptop's
   Ollama log shows the 20-second health probes from the instance and no model
   request; the laptop had received only about 17 KB from the node in total.
   tailscaled on the instance used a direct UDP path (path size 1360) and
   logged "netcheck reported send error, rebinding" every 20 to 25 s. Small
   packets passed; the large request did not. With `TS_DEBUG_ALWAYS_USE_DERP`
   set on the instance (a test update at 08:11Z), the same turn reached
   Ollama and was served by `gemma4-a3:e2b-mlx` in 5.3 s, and two warm local
   turns took 3.2 s and 3.1 s end to end through the public URL.
2. Hermes warns at run time that the image's SQLite 3.46.1 (Debian trixie)
   has the upstream WAL-reset corruption bug; Hermes' own image builds SQLite
   3.53.4 for that reason.
3. Without its `.git` directory Hermes reported its version as "unknown".
4. A turn "remember ... is due on Friday" was answered with the deadline tools
   of the custom skill, which keep their store at
   `$HERMES_HOME/deadline-radar/deadlines.json`. That path is not in the
   snapshot set (ADR 0050), so every deadline would be lost at each restart,
   the planned restarts of the window included.

## Decision

1. tailscaled on the instance relays through DERP only
   (`TS_DEBUG_ALWAYS_USE_DERP=true`, set by the supervisor for tailscaled;
   `A3_TAILSCALE_FORCE_DERP=0` turns it off). The path to the laptop stays
   Tailscale, encrypted end to end; DERP carries it over TLS on TCP.
2. The image builds SQLite 3.53.4 from source with the version, checksum and
   options of the Hermes image and links it in front of the system library;
   the build fails if the linked version still has the bug.
3. The image writes Hermes' own install stamp (`scripts/write_install_stamp.py`,
   as its Docker build does), so `hermes --version` names v0.22.7 and the
   commit; the smoke test fails without that version line.

4. The supervisor sets the skill's own setting `DEADLINE_RADAR_FILE` to
   `$HERMES_HOME/plugin-data/deadline-radar/deadlines.json` for every helper, so
   the store is under `plugin-data/`, which the snapshot set already holds; the
   state sync code is not changed.

## Alternatives

- Point 1: lower the MTU of the userspace network instead: not chosen; the
  cause of the drops is not proven to be the packet size alone (the rebinds
  are a second suspect), and DERP removes both. Leave the direct path: not
  chosen; every local turn failed over to the cloud.
- Point 2: keep the system SQLite and accept the warning: not chosen; the
  state databases are what the persistence checks rely on.

## Consequences

- Grading risk: low. The local route works again; the video and the M8 checks
  depend on it. A reader may ask why the path is relayed; the README says so.
- Technical risk, point 1: the local path depends on Tailscale's DERP servers
  (region lax, about 4 ms from the instance) and on their bandwidth limits;
  local turns are small. Point 2: one more build stage (a source download,
  checked by SHA-256). Point 3: none.
- The first turn after a restart took about 56 s before it reached the router
  while Hermes opened its databases; later turns took about 3 s. This is
  recorded for the latency checks of M8 and not changed here.
