# Keeping the local model loaded (laptop setting)

ADR 0034 item D6, option B. The router sends no keep-alive field; the laptop
sets how long Ollama keeps the model loaded.

## Why the setting is on the laptop

- With the Ollama default the model unloads 5 minutes after the last request.
  A request that arrives later pays a cold load (measured at 48.09 s on
  2026-11-12).
- A request field was tested first, on 2026-11-13, on the laptop itself
  against Ollama 0.40.16 and the model `gemma4-a3:e2b-mlx`. Four small
  `POST /v1/responses` calls were sent: without the field, with
  `"keep_alive": "45m"`, with `"keep_alive": 1800`, and without the field
  again. All four returned HTTP 200. The expiry reported by Ollama was 3599 s
  after every one of them, and `ollama ps` showed `59 minutes from now`: the
  server value of 60 minutes, not 45 or 30. The field is accepted and
  ignored on that endpoint. Record:
  `planning/evidence/m2-adr0034-keep-alive-field-20261113.json`.
- So the proxy sends no such field (a unit test asserts it), and the value is
  set by the environment variable `OLLAMA_KEEP_ALIVE` of the Ollama server.

## Install

Run on the laptop, from the assignment directory. The owner does this; no
check in this repository runs these commands.

1. Copy the template to the launch-agent folder of the user:

   ```sh
   cp laptop/local.a3.ollama-keepalive.plist.template "$HOME/Library/LaunchAgents/local.a3.ollama-keepalive.plist"
   ```

2. Set the value for the current login session too, so that no logout is
   needed. This is the same command the agent runs at login:

   ```sh
   /bin/launchctl setenv OLLAMA_KEEP_ALIVE 60m
   ```

3. Quit Ollama and open it again. Ollama reads the variable when it starts; a
   running server keeps the value it started with.

The agent runs at every later login because of `RunAtLoad`.

## Check

```sh
launchctl getenv OLLAMA_KEEP_ALIVE
curl -sS http://127.0.0.1:11434/v1/responses -H 'Content-Type: application/json' -d '{"model":"gemma4-a3:e2b-mlx","input":"Say ready.","stream":false}'
ollama ps
```

Expected: the first command prints `60m`; the second returns a JSON reply
whose `status` is `completed`; the UNTIL column of the third shows about 59
minutes for the model. An UNTIL of 4 minutes means Ollama started without the
variable: quit it, open it again, and repeat the check.

## Reboot check (owed; T-ROUTE-20, M8 part)

Restart the laptop, log in, and do nothing else by hand. Then run the three
commands of the Check section and save their output with the UTC time. The
check passes when `launchctl getenv OLLAMA_KEEP_ALIVE` prints `60m` and
`ollama ps` right after the one local request shows UNTIL above 50 minutes.
Record also whether Ollama had to be restarted by hand to get there.

## Limits

- The setting works only when Ollama starts after the launch agent has run.
  macOS does not guarantee the order of login items and launch agents. If
  Ollama starts first it uses the 5-minute default until it is restarted.
- The setting is not verified across a restart of the laptop. The 60-minute
  value was observed on a running session only (32 of 32 samples over 31
  minutes on 2026-11-12, and the expiry values above on 2026-11-13).
- The Install steps were written for this file and were not run from it. The
  template was not compared with the agent that is installed on the laptop.
- 60 minutes of idle time still unloads the model. The warm-up request in
  `README.md` loads it again.
- The field test covers `/v1/responses` of Ollama 0.40.16 only. Another
  Ollama version or another endpoint may behave differently.
