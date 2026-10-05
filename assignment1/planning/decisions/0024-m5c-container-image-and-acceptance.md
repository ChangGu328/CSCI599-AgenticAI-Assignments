# ADR 0024: M5C Container Image and Local Container Acceptance

- Status: accepted agent implementation choices within the owner's instruction to
  start M5C. M5C is not complete until the acceptance below passes.
- Owner prompt: [start M5C](../prompts/2026-10-02T083258Z-start-m5c.md).
- Decision snapshot: [container decision](../evidence/m5c-container-decision-20261002.json).
- Branch: `a1/m5c-containerization` from `origin/main` `bfea37a`.
- Requirements: DEPLOY-02, DEPLOY-03, OWNER-10, OWNER-11, T-CONTAINER-01/02/03.
- Follows [ADR 0009](0009-container-after-local-development.md) and the deployment rules
  of [ADR 0021](0021-cloud-run-readiness-and-integration-health.md) and
  [ADR 0023](0023-pre-m5c-runtime-hardening.md).

## Context

M5 and the pre-M5C hardening are complete. The handout asks for a multi-stage build,
a non-root final user, and a slim Python base. Its sample Dockerfile installs Python
packages into `/root/.local` and a distribution `nodejs`, but neither fits this
project:
- the non-root runtime user cannot read `/root`;
- the gateway requires exactly Node v24.21.0;
- the project locks dependencies with uv and npm.

Local verification runs on Docker Desktop for linux/arm64; Cloud Run in M6 runs
linux/amd64.

## Decision

1. **Stages.** The `Dockerfile` in the assignment root has three build stages and a
   runtime stage. All bases are pinned by multi-architecture index digest:
   - `ghcr.io/astral-sh/uv:0.12.18` supplies only the `uv` binary;
   - `python:3.13.15-slim` runs `uv sync --locked --no-dev` into `/app/.venv` with
     precompiled bytecode and no Python download;
   - `node:24.21.0-slim` runs `npm ci --ignore-scripts --omit=dev`;
   - the runtime is the same `python:3.13.15-slim` digest, plus only the official
     `node` binary copied from the Node stage. It has no npm, no `npx`, and no
     compiler, so startup cannot download packages.
2. **Contents.** The runtime copies only what it needs:
   - `main.py`, `app/`, `data/`, `.node-version`, and `.python-version`;
   - the virtual environment and production `node_modules`.

   Tests, planning records, scripts, and `.env` are not copied, and the existing
   `.dockerignore` remains as a second guard.
3. **Identity.** The runtime runs as numeric user and group `10001`. Application files
   stay root-owned and read-only to that user; temporary runtime data goes to `/tmp`.
4. **Configuration.** The image sets:
   - `HOST=0.0.0.0` and `A1_LOG_DESTINATION=stdout`, so local `docker run` behaves like
     Cloud Run; settings from the environment still win;
   - `PYTHONUNBUFFERED=1` and `PYTHONDONTWRITEBYTECODE=1`;
   - `EXPOSE 8080` and an exec-form `CMD ["python", "main.py"]`, so Python receives
     `SIGTERM` directly.

   `PORT` comes from the platform. The image defines no Docker `HEALTHCHECK`, because
   Cloud Run uses its own probes on `/health`.
5. **Credentials.** They are never baked into the image. Local runs pass only named
   variables (`-e OPENAI_API_KEY -e TAVILY_API_KEY`, values from the caller's
   environment). Do not pass the whole `.env` with `--env-file`: its `HOST=127.0.0.1`
   would bind loopback. How credentials reach Cloud Run remains an M6 decision.
6. **Acceptance.** `scripts/verify_m5.py` gains container modes that reuse the native
   case plan and grading. This keeps strict typing without changing the frozen
   `pyproject.toml`. Each run builds no image; it records the image ID, size,
   architecture, and base digests.
   - **Static image checks:** non-root identity; exact Node and Python versions;
     required files present; excluded files and development packages absent; no
     npm or `npx`; application files not writable; `/root` unreadable.
   - **Secret scan:** the exported image filesystem contains neither `.env` nor the
     configured key values.
   - **Startup without downloads:** with `--network none` and the local servers only,
     both stdio MCP servers start (T-CONTAINER-03).
   - **Remote outage:** with an invalid Tavily credential, `/health` returns HTTP 200
     `degraded`.
   - **Full run:** the image runs with a read-only root filesystem, a `/tmp` tmpfs,
     dropped capabilities, `no-new-privileges`, 1 GiB memory, one CPU, and
     `PORT=9090` (T-CONTAINER-01). It must pass:
     - readiness with all three integrations;
     - the seven invalid requests, with zero usage;
     - the ten native chats (no-tool, Filesystem, Tavily, the weather chain, memory
       recall, isolation, and prior-question recall), correlated with stdout
       telemetry;
     - non-root MCP child processes;
     - graceful `SIGTERM` shutdown with exit code 0.
   - **Smoke mode:** runs the checks above without paid calls, for the emulated
     linux/amd64 build.
7. **CI contract.** An offline contract mode checks the `Dockerfile` and
   `.dockerignore` without Docker:
   - multi-stage build;
   - pinned digests;
   - numeric non-root user;
   - exec-form command;
   - no credential variables;
   - required ignore rules.

   CI runs this mode.

## Alternatives

- The handout's `pip install --user` and `/root/.local` hand-off: rejected because
  the non-root user cannot read `/root`, and it bypasses the lockfile.
- Debian `nodejs` or NodeSource packages: rejected, because the version differs and
  the gateway refuses to start.
- Copying the whole build context with `COPY . .`: rejected, because it would ship
  tests, planning records, and scripts.
- A separate container verifier module: rejected, because it would require editing
  the frozen `pyproject.toml` to keep strict typing.
- Running behavior grading through the M4 evaluator: rejected. It runs in-process
  and cannot target a container. The native M5 case plan covers semantic, chained,
  and memory behavior over real HTTP.

## Consequences

- The released image must be rebuilt for linux/amd64 in M6, and the Dockerfile is
  architecture-neutral.
- Local and Cloud Run logs both go to stdout.
- The M4 grounding grader still runs natively against the same frozen runtime; the
  container run repeats the M5 behavior checks.

## Revision: init process and readiness (same work unit)

The first container acceptance attempts found two problems (see the
[init decision](../evidence/m5c-init-decision-20261002.json)):
- With Python as PID 1, a `SIGTERM` that arrives before uvicorn installs its handlers
  is ignored, and the container is killed after the grace period.
- The readiness loop treated the connection that Docker Desktop's forwarder accepts
  and drops before the service listens as fatal.

The image now:
- installs Debian `tini` 0.19.0 in a separate init stage from the same pinned base;
- copies only the static binary;
- runs `ENTRYPOINT ["/usr/bin/tini", "--"]` with the unchanged command, so every
  `SIGTERM` reaches Python.

The runtime stage still has no package manager. The contract and process checks
expect `tini` as PID 1. Smoke mode adds an early-`SIGTERM` check. Readiness treats any
transport error as not ready within its existing bound. Editing `main.py` instead
was rejected, because it is a frozen runtime file.
