# ADR 0070: M7 Deployment Design - Image, Supervisor, Web UI, Secrets, Restart Switch

- Captured at (UTC): 2026-11-15T07:02:00Z
- Status: accepted. Agent proposal adopted under the owner's general approval
  of 2026-11-15 ("adopt all of your recommendations as decisions"; ADR 0072).
  The owner did not state any point below in words.
- Relevant milestone: M7 (built and checked); M8 (drilled).
- Source: `planning/prompts/2026-11-15T062624Z-owner-pre-approves-all-m7-operations.md`;
  ADRs 0011, 0012, 0018, 0034 item D7, 0041, 0043, 0050, 0060; the M1 cloud
  spike (`planning/evidence/m1-cloud-tailscale-spike-20261111.json`).
- Decision ID: ADR-0070.

## Context

M7 turns the parts built in M2 to M6 into one Cloud Run instance. Every
component exists as a separately tested program (router, broker, operator
endpoint, state sync, two plugins); nothing starts them together, nothing
reads a secret on the instance, there is no web UI, and the restart cadence
of ADR 0018 has no mechanism. The M1 spike measured that an in-container exit
under restart policy `always` brings the container back in 13 to 19 s, while
an external stop and start took about 100 s and once left the instance
stopped.

## Decision

1. Image. `assignment3/Dockerfile`, built from the `assignment3/` directory
   alone. Base `python:3.14.7-slim-trixie` pinned by digest; Hermes Agent
   cloned at tag `v0.22.7` and checked to be commit
   `b200f5bc60e31588ba2cb60e288029c4a54ba5fa`, installed with
   `uv sync --frozen --extra messaging --no-dev` (uv 0.12.18 from its image,
   pinned by digest); `tailscaled` and `tailscale` copied from the official
   image `tailscale/tailscale:v1.104.7`, pinned by digest; the assignment's
   own code, profile and Hermes baseline copied in. The image runs as the
   non-root user `a3` (uid 10001). The custom skill is installed at build time
   from the public tap in a new, empty Hermes home, and the install transcript
   is printed into the build log and kept in the image.
2. Start supervisor, `src/a3_supervisor` (standard library only), is the
   container entrypoint. It starts the web UI first, so that the page and
   `/health` answer from the first seconds, then: the isolation report and
   the version line; the secrets; `python -m a3_state restore`; `seed`; the
   Hermes home (config, plugins, skill, sign-in seed of point 6); the sync
   daemon; `tailscaled` and `tailscale up`; the router; the broker; job
   registration with `register --print-run-now-env`, whose last line becomes
   `A3_RUN_NOW_JOBS` of the operator endpoint; the operator endpoint; and the
   Hermes gateway. It never exits because a dependency failed. A helper that
   dies is restarted with a growing wait; after 5 restarts in 10 minutes it is
   left down and reported in `/health` (no restart loop). It exits only on
   SIGTERM (gateway first, then the other helpers, the sync daemon's final
   snapshot bounded by 30 s, `tailscaled` last) or for a planned restart
   (point 7).
3. Gateway start alignment (ADR 0034 item D7 option B). The supervisor starts
   `hermes gateway run` in the first seconds of a minute, so the in-process
   scheduler ticks a few seconds after each minute; it logs the start second.
   This adds up to 60 s to a boot.
4. Hermes home. `HERMES_HOME=/var/lib/a3/hermes` on container disk and
   `A3_STATE_RUNTIME_DIR=/var/lib/a3/state` for the gateway, the sync daemon
   and every `a3_state` command; `src` on the gateway's `PYTHONPATH`. At every
   boot the supervisor writes `config.yaml` from the security baseline of
   `a3_assistant/hermes_config.py` plus the deployment keys (provider
   `openai-codex` through the router by `HERMES_CODEX_BASE_URL`, the model
   names, `agent.reasoning_effort: low`, no title generation) and copies both
   plugins and the installed skill from the image. None of these is in a
   snapshot, so the image is their only source.
5. Secrets. Read at run time by the supervisor from Secret Manager, with the
   instance's metadata token, never through instance configuration, so that a
   missing secret disables one feature and never stops the start. Names:
   `csci599-a3-api-server-key`, `csci599-a3-operator-key`,
   `csci599-a3-telegram-bot-token`, `csci599-a3-tavily-api-key`,
   `csci599-a3-google-oauth-client`, `csci599-a3-google-token`,
   `csci599-a3-chatgpt-auth`, `csci599-a3-tailscale-authkey` (the owner copies
   the value of the M1 secret into it) and `csci599-a3-owner-settings` (the
   numeric Telegram ids and the send allowlist: not secret, but personal, so
   they stay out of the repository and the instance description). They are
   read again every 300 s. The Google client and token are written for the
   broker into a private runtime directory (mode 600) and rewritten when a new
   version appears, so a re-authorization reaches the broker without a
   restart; the broker already re-reads the files at call time. The broker key
   is a new random value at each boot, given to the broker and the plugin
   only. Every loaded value is masked in every log line that the supervisor
   forwards.
6. ChatGPT sign-in for the instance (owner gate of M7). The owner signs in on
   the laptop with `hermes auth add openai-codex` in a new, empty Hermes home:
   a separate sign-in and a separate token chain from the laptop's own. The
   resulting `auth.json` is added as a version of `csci599-a3-chatgpt-auth`
   and the temporary home is deleted. The supervisor writes it into the home
   only when the restore answered and installed no `auth.json`; it never
   overwrites a restored file and never seeds while the bucket did not
   answer, because a refresh token is single-use and an older copy can break
   the chain. After the first refresh the bucket snapshot is the source.
7. Planned restarts (ADR 0018), in the cloud. The switch is the object
   `control/restart-cadence.json` in the state bucket, a JSON object with
   `enabled`, `interval_minutes` (default 180) and `offset_minutes` (default
   37). The owner writes it with `gcloud storage cp`; the supervisor only
   reads it, once a minute, and a missing or unreadable object means paused.
   While it is enabled the supervisor restarts the container cleanly at the
   fixed UTC slots `offset + k * interval` (00:37, 03:37, ... UTC by default;
   the nearest slots to the 08:00 and 18:00 Pacific jobs are 07:37 and 16:37
   Pacific, so a restart of a few minutes ends before either job): a
   `planned_restart` line, the shutdown of point 2 with its final snapshot,
   exit status 0, and restart policy `always` brings it back. The cadence
   needs neither the laptop nor a redeploy, and the object is outside the
   image and the instance configuration. Its state is in `/health`.
8. Web UI, `src/a3_web` (adapted from the instructor's `web_ui.py`, with the
   attribution line). It listens on `0.0.0.0:$PORT` and serves the chat page
   at `/`; `/health` from the supervisor's status (HTTP 200 whenever the web
   UI runs, with one entry per dependency and `chat.available`); `/v1/*`
   proxied to the Hermes API server on `127.0.0.1:8081` after its own check of
   the bearer key (no key or a wrong key gets HTTP 401 even while Hermes is
   down; a missing server key gets HTTP 503 and the page says chat is
   unavailable); and `/operator/run-now` proxied to the operator endpoint on
   loopback, which keeps its own key and rules. Other Hermes paths (`/api/*`,
   such as job creation) are not proxied.
9. Instance. `gcloud beta run instances deploy csci599-a3` in `us-west2`,
   1 vCPU and 1 GiB, port 8080, restart policy `always`, `--public` (no IAM
   check; chat needs the API server key), runtime identity
   `csci599-a3-runtime`, a startup probe on `/health`, the state bucket attached read-only at
   `/mnt/a3-evidence` with `--clear-volumes` before `--add-volume`, label
   `app=csci599-a3`, the image by digest. Only `gcloud beta run instances`
   commands; never a service.
10. Identities and build. Runtime: a new `csci599-a3-runtime` with object
    user on the state bucket, secret accessor on each secret above and log
    writer. The M1 account `a3-agent` is not used: its name breaks the
    `csci599-a3` naming rule and equals the example account name of the
    instructor scripts, which the T-INT-01 identifier scan refuses; it and the
    M1 secret `a3-tailscale-authkey` are left in place and listed for removal
    with the owner's approval. Build:
    a new `csci599-a3-build` with repository writer on `csci599-a3`, object
    viewer on a new staging bucket `csci599-a3-build-<project number>` and
    log writer; Cloud Build runs as it with logs in Cloud Logging only.
    `deploy/deploy.sh` does setup, build, deploy and a value-free verify, and
    prints the same plan with `DRY_RUN=1`. The owner adds the secret values
    with `deploy/owner-secrets.sh`; agents create only the empty secrets.
11. Tailscale. `tailscaled --tun=userspace-networking
    --socks5-server=127.0.0.1:1055` with its state file under `/var/lib/a3`
    added to the snapshots by `A3_STATE_EXTRA_FILES`, so the node name
    `csci599-a3` survives restarts; no `--http-proxy-listen`. The router
    reaches the laptop through `socks5h://127.0.0.1:1055`; cloud calls stay
    direct.

## Alternatives

- Restart switch as a Cloud Scheduler job that calls the instance restart
  API: not chosen; it needs another API, a job identity with run-admin
  rights and an OAuth target, and an external restart was slower (about
  100 s) and once left the instance stopped in M1.
- Restart switch read from the laptop: rejected by the task; the window
  would depend on the laptop.
- Secrets as instance environment variables (`--set-secrets`): not chosen; a
  missing or disabled version can stop the start (ADR 0012, A-13) and a new
  version needs a redeploy.
- Hermes' own Dockerfile as the base: not chosen; it brings a browser, a
  desktop stack and supervision for features this deployment disables, which
  costs memory on a 1 GiB instance.
- Proxy every path like the instructor script: not chosen; `/api/jobs` would
  let any holder of the grader key create or run cron jobs.

## Consequences

- Grading risk: the restarts every three hours are visible in the 48-hour
  window; each one is logged with its save, restore and resumed jobs, and the
  README states the rule (ADR 0018). The switch must be paused before the
  video. A grader who opens the URL during a restart gap (about 15 to 75 s
  with the alignment) sees an error page; the slot times are fixed and
  published.
- Grading risk: the cloud sign-in is made on the laptop and moved through
  Secret Manager. It is a separate sign-in, but a reader who expects the
  sign-in to be typed on the instance may question it; the README says how
  it was done.
- Technical risk: the supervisor, the web UI and the boot order are new code,
  tested offline with fakes before they run on the instance. Cloud Run
  instances are a preview product; restart policy behaviour, local disk
  after a restart and the CPU budget are measured in M7, not known.
- Technical risk: a boot whose restore cannot read the bucket starts without
  the cloud sign-in (point 6) and with the snapshot writer blocked (ADR 0050);
  `/health` shows both.
- Cost: the instance runs around the clock from M7 until regrades close; the
  estimate is reported before the first cloud action (cost rule).
