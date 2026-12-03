---
name: air-spawn
description: Open a new terminal Claude session (tab) in the JetBrains Air plugin with a given task. Use when the user wants a new Air/Claude tab, wants to hand a task to a parallel session, split work across Air sessions, or says "air spawn".
allowed-tools: Bash
---

# Spawn a terminal Claude session in JetBrains Air

Air (WebStorm/IntelliJ plugin) serves a local launch socket; `scripts/air-new` talks to it and
starts a **terminal** Claude session in the IDE project that contains the current directory.

## Run

```bash
~/.claude/skills/air-spawn/scripts/air-new [-t title] [-m model] [-e effort] [-C dir] "prompt"
echo "long prompt" | ~/.claude/skills/air-spawn/scripts/air-new -t "Title"
~/.claude/skills/air-spawn/scripts/air-new -targets     # agents, model ids, efforts
```

- Success prints `{"status":"accepted","sessionId":"local:…"}`; anything else exits 1 with the IDE's
  `code`/`message`/`hint` — read the hint, it says what to fix.
- First run builds `bin/air-new` from `src/` with `go` (also rebuilds when `src/` changes).

## Steps

1. Work out the task(s). Each spawned session starts **cold**: write a self-contained prompt
   (goal, relevant paths, constraints, what "done" looks like). For several tasks, spawn one per task.
2. Give each a short `-t` title. Pass `-m`/`-e` only if the user asked for a model/effort
   (ids from `-targets`, e.g. `opus`, `sonnet`; efforts `low…max`).
3. Prefer piping the prompt via stdin (quoted heredoc) for anything multi-line.
4. Report one line per spawned session: title + sessionId.

## Gotchas

- A prompt is **required**. Without one Air opens a UI-surface draft, not a terminal session.
- Never pass an existing file path as an argument (e.g. as the whole prompt): Air then won't apply
  the stored permanent grant and asks again. Mention paths inside the prompt text instead.
- Air asks the user to **Allow** each new build of the binary once (grant is keyed by binary hash).
  If the call blocks, the dialog is waiting in the IDE — tell the user.
- The socket is Air's internal API (`intellij.air.frontend.localLaunch`, protocol local-peer v2,
  methods `hosts`/`targets`/`launch`/`watch`/`focus`); an Air update may change it.
