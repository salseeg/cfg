---
name: bp-review
description: "Scenario-and-attack review of a BuckitUp change: walker agents live through the feature as its users, breaker agents try to break it and must prove each break with a failing ExUnit test. Use when the user says \"bp-review\", asks to walk through / stress / break a feature, wants fixes from an earlier review re-checked, or wants a review deeper than a diff read of chat/, platform/ or toolbox/ changes."
argument-hint: "[spec-path | #issue | PR#] [--base <ref>] [--fixes <range>] [--walkers spec,client] [--breakers chaos,attacker,storage,compat] [--no-audit] [--no-check]"
---

# /bp-review

Review a change by **living it** (walkers) and **breaking it** (breakers).
This complements `/code-review` (bugs in the diff) and `as-me` (style): do not
re-report what those catch.

**Iron rules**

1. Source code is **read-only**. Agents write only to `test/_breaker/` and to the review dir.
   Code is altered only in a disposable copy inside the review dir (`scripts/scratch_copy.sh`).
2. A breaker finding counts only with a **failing test** (or a reproducing RPC script). No red test → it is a *question*, not a finding.
3. A walker finding cites the **code path** (`file:line` chain) for every step it judges.
4. The orchestrator (you) does no analysis itself — it scopes, spawns, verifies, reports.

## Step 1 — Scope

1. Pick the **base** per affected sub-repo (`chat/`, `platform/`, `toolbox/`, `chat-frontend/`), first match wins:
   `--base <ref>` (in the repos that have that ref) → the PR's own base
   (`gh pr view [<n>] --json baseRefName,headRefOid`, given PR# or the current branch's PR) → `origin/main`.
   Use the remote ref (`origin/<name>`) after `git fetch --quiet origin`; a local `main` may be stale.
2. **Check the range before spending on it**: `scripts/scope.sh <repo> <base>`.
   It prints the commit count, the commits, and remote branches forking closer to the tip.
   Many commits unrelated to the task, or a closer base such as `storage_unit` or
   a stacked PR's parent → the range is probably wrong. Ask which one is meant,
   with the counts. Unattended: take the narrowest range that matches the task and
   say so at the top of the report.
3. Changed files:
   - PR# given → `gh pr diff <n> --name-only` in the repo that owns it. Agents read
     the local tree, so if local `HEAD` is not the PR's `headRefOid`, stop and ask
     for a checkout; don't switch the user's branch yourself.
   - otherwise → `git diff --name-only <base>...HEAD` plus uncommitted (`git diff --name-only HEAD`)
   Save a short diff summary (files + `--stat` + the exact diff command) to pass to agents.
4. Find the **intent source**, first match wins:
   explicit spec path → `#issue` (`gh issue view -R Buckitup-chat/chat`) → issue number in branch name or commit subjects → a `chat/docs/pq/reqs/**` file touched by the diff → none.
5. Review dir: `/tmp/claude-$(id -u)/bp-review/<branch>/` (`mkdir -p`).
   If it already holds a `review.md`, move that round's `*.md` to `round-<n>/` first.

With `--fixes <range>`, read **Fixes mode** below before going on.

## Step 2 — Deterministic gate (skip with `--no-check`)

Run `make check` in each changed Elixir sub-repo (`chat/`; `platform/`; `mix compile --warnings-as-errors && mix format --check-formatted` in `toolbox/`).
Failures go into the report as-is under **Gate**; agents must not re-report anything the gate covers.
If compile fails, stop: breakers can't run tests against broken code.

## Step 3 — Pick agents

Walkers (1–2), breakers (2–3) and the test-auditor. Max 6 agents total. Explicit flags override the table.

| Agent | Spawn when | Model |
|---|---|---|
| **spec-walker** | an intent source was found | sonnet |
| **client-walker** | diff touches an external surface: Electric shapes / ingest (`electric_live/`, `phoenix_sync`, shape endpoints), `naive_api/`, controllers/router, ChatBridge topics, anything `chat-frontend` calls | sonnet |
| **chaos-breaker** | diff touches processes: `GenServer`, `Supervisor`, `Task`, `Agent`, `Registry`, PubSub subscribers, `handle_info`, timeouts | opus |
| **attacker-breaker** | diff touches trust: `lib/enigma*`, `VouchToken`, signatures, auth/session, ingest validation, resource paths, `String.to_atom`, user-supplied params | opus |
| **storage-breaker** | diff touches `Chat.Storage.*`, `Chat.Db`, CubDB, PG repos/migrations, `platform/` drive boot / link plans | opus |
| **compat-breaker** | diff changes a persisted, signed or synced shape: PG migrations and schemas, `signable_fields`, hashes, content envelopes, CubDB keys/values, shape columns, ingest fields, ChatBridge messages | opus |
| **test-auditor** | diff adds or changes `*_test.exs` (skip with `--no-audit`) | sonnet |

More than three breakers match → keep the three whose failure would cost most, name the rest under **Not checked**.
If no breaker matches, spawn the single most relevant one anyway (default: chaos-breaker).
If no walker matches, spawn client-walker over the changed public functions.

Prompt templates: `references/walkers.md`, `references/breakers.md`, `references/auditor.md`.

## Step 4 — Prepare the breaker sandbox

For each sub-repo a breaker will target:

```bash
mkdir -p <repo>/test/_breaker
grep -qx '/test/_breaker/' <repo>/.git/info/exclude 2>/dev/null || echo '/test/_breaker/' >> <repo>/.git/info/exclude
```

Breakers share `_build/test` and the test DBs (`priv/test_db`, PG sandbox), so
every breaker test run must be serialised per repo — put this in each breaker prompt:
`flock <review-dir>/<repo>-test.lock mix test ...`
(platform: `flock <review-dir>/platform-test.lock env MIX_TARGET=host MIX_ENV=test mix test ...`).

(`.git/info/exclude` is local — nothing gets committed.) In the monorepo root the
sub-repo `.git` may be a file or dir; resolve with `git -C <repo> rev-parse --git-path info/exclude`.

**Scratch copies** (test-auditor, compat-breaker): run
`scripts/scratch_copy.sh <repo> <review-dir>/scratch/<agent> [ref]` and give the
agent the printed path; it copies what is there now, so run it before any breaker
writes tests. The copy has its own `_build` and CubDB but shares the PG test
DBs, so tests in it take the same `flock`. The first run recompiles the app.
It is its own one-commit git repo, unrelated to the real one: `git diff` shows
the mutations, `git restore <file>` undoes them. It borrows the originals' `deps`
through a symlink: never edit through it or run `mix deps.*` in a copy.

## Step 5 — Spawn

Spawn **all agents in one message**, `run_in_background: true`, `subagent_type: general-purpose`, model per table.
Every prompt gets:

- the agent's template from references, filled in
- diff summary + changed file list, intent source text (walkers) or trigger reason (breakers)
- the relevant CLAUDE.md paths (root + sub-repo + nearest to changed files) — "read them first"
- output file: `<review-dir>/<agent>.md`
- the **common block**:

```
Source files are READ-ONLY. You may create/edit files only under test/_breaker/,
your output file, and your scratch copy if you were given one. Never run git commands that change state (inside your scratch copy you may).
Budget: ~20 turns. By turn ~12 write your output file with what you have; overwrite later.
Your reply to me: ≤200 words. The output file is the real result.
Before stating any claim about code, re-read it now and quote file:line — never from memory.
If unsure how a dependency behaves, read deps/<lib>/lib/ before claiming.
Skip anything `make check`, credo, dialyzer or the compiler would catch; skip style.
```

## Step 6 — Verify

Wait for every agent. For each output file:

- **Breaker findings**: run every listed test yourself:
  `cd chat && mix test test/_breaker/<file>:<line>` / `cd platform && MIX_TARGET=host MIX_ENV=test mix test test/_breaker/<file>:<line>`.
  - fails for the stated reason → **PROVEN**
  - passes / fails for an unrelated reason (setup error, wrong assertion) → downgrade to **QUESTION**, note why
  - flaky (re-run 3×, mixed) → **PROVEN (flaky)** — races often look like this; keep it
- **Walker findings**: re-read each cited `file:line`. Citation does not match → drop. UNMET/PARTIAL with a correct path → keep.
- **Test-auditor findings**: for each HOLLOW verdict, repeat the listed mutation in the
  scratch copy and run the test. Still green → keep. Red → drop. Restore the file after each.
- **Compat findings**: also confirm the old record really came from base code, not hand-written.
- Missing output file → parse the agent's reply, mark section `⚠ extracted from reply`.
- Dedupe: same root cause from two agents → keep one, note both sources (raises confidence).

## Step 7 — Report

Write `<review-dir>/review.md` and show it. Order:

1. **Gate** — `make check` failures (if any)
2. **Proven breaks** — title, `file:line` of the cause, failing test path, one-line why it matters
3. **Requirements coverage** — spec-walker table: requirement → MET / PARTIAL / UNMET / UNCLEAR → code path
4. **Walker findings** — dead ends, missing handlers, contract mismatches
5. **Hollow tests** — test, the mutation it survived, what it should assert
6. **Questions** — unproven suspicions, briefly
7. **Not checked** — agents skipped and why

Open the report with the reviewed range: base, tip, commit count, uncommitted or not.

If the `ReportFindings` tool is available, also report findings 2, 4 and 5 through it
(category `breaker-<kind>` / `walker-<kind>` / `hollow-test`; verdict CONFIRMED for proven
breaks and re-run mutations, PLAUSIBLE for walker findings).

Then **stop**. Do not fix anything. Offer:
- promote chosen breaker tests into the real suite (move out of `test/_breaker/`, apply `me-test-writing`)
- fix the proven breaks
- delete `test/_breaker/` leftovers and `<review-dir>/scratch/`
  (keep the breaker tests if a `--fixes` run will follow: it re-runs them)

## Fixes mode (`--fixes <range>`)

Checks a round of fixes instead of the whole branch: repeating the full review
re-derives what is known and misses what the fixes broke. `<range>` is the fix
commits (`abc123..HEAD`; a single commit means `<sha>^..<sha>`) or `uncommitted`.
It replaces the base from Step 1, so skip the closer-base check.

1. **Load the previous round**: `review.md` in the review dir or its latest
   `round-<n>/`. None there → ask for the list of findings, or take it from the
   PR review threads. Without a list, only step 4 below can be done; say so.
2. **Re-run the old proofs**: every breaker test from that report. Green is
   necessary, not sufficient. Red → NOT CLOSED, no agent needed. Test gone → look
   for its promoted version in the real suite; none → note it.
3. **Reachability**: spawn `fix-walker` (references/walkers.md) in place of the
   other walkers, with the old findings and the fix diff.
4. **Regressions**: spawn 1–2 breakers picked by the Step 3 table from the *fix
   diff only*, told that this is a fix, what it was meant to close, and to attack
   the fix itself and every other caller of what it touched.
5. **Test-auditor** on the tests the fixes added or changed.

Gate, sandbox, verification and the read-only rules apply as usual. The report
replaces sections 2–4 with:

- **Old findings** — finding → CLOSED / PARTIAL / NOT CLOSED → evidence. CLOSED needs all
  three: old proof green, fix reachable from production, a regression test that is not hollow
  (no regression test → PARTIAL, saying that is all that is missing).
- **New defects from the fixes** — full severity, never discounted for being new.

If an old finding reappears after being CLOSED in an earlier round, or the fixes opened more
than they closed, say so first: that points at the design, and a person should
decide before another round.
