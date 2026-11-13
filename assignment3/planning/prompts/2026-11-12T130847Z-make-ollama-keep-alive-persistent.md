# Owner Approval: Make the Ollama Keep-Alive Persistent

- Captured at (UTC): 2026-11-12T13:08:47Z
- Source: project owner, current conversation user message (a reply button
  answering the agent's question "Make the 60-minute keep-alive persistent
  across restarts with a login item?").
- Capture mode: faithful English translation from Chinese, made by the
  coordinating agent.
- Relevant milestones: M1 (T-ROUTE-15, T-ROUTE-20), M8, M9.
- Authority: owner approval of a persistent setting on the owner's laptop.
- Working branch: `a3/m1-m3-owner-decisions`.

## Translated message

"Make it persistent."

## What was done

- Context: the laptop restarted at 2026-11-12T08:32Z. After the restart the
  keep-alive value set with `launchctl setenv` was gone and Ollama was not
  running. The agent set the value again and started Ollama before this
  approval, on the strength of the earlier approval of the same value.
- A per-user launch agent with the label `local.a3.ollama-keepalive` was
  added under the user's `Library/LaunchAgents` directory. At each login it
  runs `launchctl setenv OLLAMA_KEEP_ALIVE 60m`. It was loaded at once:
  1 run, and `launchctl getenv OLLAMA_KEEP_ALIVE` prints 60m.
- To remove it: `launchctl bootout gui/<uid>/local.a3.ollama-keepalive` and
  delete the plist file.

## Limits

- Not yet verified across a real restart. The value reaches Ollama only if
  the Ollama application starts after the launch agent has run. Ollama did
  not start by itself after the restart of 2026-11-12, so today it is started
  by hand, after login. If Ollama is later made a login item, the order is
  not guaranteed and the setting must be checked in the server log.
- This is a laptop setting, not a tracked repository file. The open T-ROUTE-11
  clause (local requests set a long keep-alive) is not decided by it: whether
  the mechanism is this laptop setting or a request field is still the
  owner's choice.
