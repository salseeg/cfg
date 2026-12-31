---
description: Pick up unblocked GitHub issues and implement them, one PR per issue. Works through the dependency tree created by /gh-spec-to-issues, creating branches and PRs. Detects the GitHub repo from git remotes.
allowed-tools: Bash, Read, Write, Edit, Agent, AskUserQuestion, WebFetch, Skill
---

# Implement Issues

Pick up unblocked issues from a spec's dependency tree and implement them, creating one PR per issue. All bookkeeping (merging, closing, labels, feedback/CI detection, picking the next issue, pushing, PR creation) is done by scripts. The LLM only fixes feedback, implements code and writes PR text.

## Scripts

`S=~/.claude/skills/gh-implement-issues/scripts`. Python stdlib + `gh`. Run them from the target git dir (or any dir of the monorepo for `state.py`).

| Script | Does | Output |
|---|---|---|
| `$S/merge.py [--json] [--dry-run] [PR\|branch]` | Merges cleared PRs bottom-up (`to_merge` own / approved others', green required CI, async merge API, `+ <title>` merge commit). Stops at pending CI, conflict, failure. Never waits, never touches the working copy. | Markdown table, or JSON `{merged, rows, next_not_cleared}` |
| `$S/state.py [--spec S] [--issues 1,2] [--apply] [--no-logs]` | Closes issues whose PR merged into a landed base. Unblocks `blocked` → `ready` (+`stacked`). Finds PRs with open feedback (reviews, unresolved threads, conversation comments not yet answered via `addressed.py` — a later push alone never clears them), failed CI (with log tail), conflicts. Maps stacks. Picks the next issue (layer order, stop rule, cross-dir waits, CHANGES_REQUESTED freeze). | JSON: `fork_needed`, `next` (number, body, dir, branch, base, stack_top_pr, …), `prs[]` with `feedback`/`ci_failed`, `stacks`, `notes`, `actions` |
| `$S/state.py --report [--feedback-prs 1,2] [--merged 3,4]` | Step 5 review report | Markdown |
| `$S/finish.py <issue> --body-file F [--repo R]` | Runs the project check, pushes (`gh stack push` or `git push -u`), creates the PR with the right `--base`, `gh stack link`, adds `in_review` labels, runs `state.py --apply` to unblock downstream. On failure labels the issue `in-progress`. | JSON `{ok, pr, url, base, stacked, …}` |
| `$S/addressed.py <pr> --url U [--url …] --body "…" [--dry-run]` | Answers feedback items (their `url` from the state file) after the fix is pushed: a reply in each thread, one linking PR comment for review/conversation items. Carries the addressed marker, the only thing besides resolving the thread that clears feedback in `state.py`. | JSON `{ok, posted}` |
| `$S/review.py <pr> --findings F.json [--level high] [--dry-run]` | Posts the `/code-review` findings as one GitHub review (`COMMENT`): inline comment per finding on diff lines (severity, summary, failure scenario, **recommendation**), findings outside the diff in the review body. Everything carries the self-review marker, so `state.py` ignores it until the owner replies in a thread. Skips if already posted for the head commit. | JSON `{ok, url, inline, outside_diff, tally}` |

Without `--apply` `state.py` is read-only (labels/closes listed under `actions`).

**Project config** (optional) `<git toplevel>/.claude/gh-implement.json`:
```json
{ "check": "<format/lint command finish.py runs before pushing>",
  "post_session": "<command the coordinator runs once at the end, in the background>" }
```

`ISSUES_REPO` is the cwd's git origin (`state.py` prints it as `issues_repo`); pass `--repo` when the cwd isn't in that repo.

## Procedure (Coordinator)

The coordinator runs in the main context and stays lightweight: it runs scripts, reads their small summaries and launches forks. Let `SP=<scratchpad>`.

### 1. Load session journal

Read `$SP/gh-implement-journal.md` if it exists (latest run's summary).

### 2. Merge and gather state

```bash
for d in <git dirs holding PRs, dependency order: toolbox → chat → platform>; do (cd $d && $S/merge.py --json); done
$S/state.py --apply <--spec S | --issues …> > $SP/gh-state.json
jq '{fork_needed, next: (.next | if . then {number,title,base} else null end), prs_with_feedback, prs_ci_failed, prs_conflicting, closed, actions, notes}' $SP/gh-state.json
```

Record merged PRs (from `merge.py`) and closed issues (from `state.py`) in the journal.

If `fork_needed` is false → go to **step 5**.

### 3. Fork one cycle

Launch a single fork (`subagent_type: "fork"`). The directive must include:
- `ISSUES_REPO`
- The journal content verbatim (or "No prior journal — fresh start")
- The state file path `$SP/gh-state.json`
- **"Execute one implementation cycle per the Fork Instructions below. End with the journal summary in the exact format specified."**

### 4. Write journal, loop

Overwrite `$SP/gh-implement-journal.md` with the fork's summary (add merged/closed from step 2). Then back to **step 2**.

Stop (→ step 5) when `fork_needed` is false, or when the fork added nothing new to **Completed** / **Feedback addressed** (nothing it can do — e.g. a conflict or CI failure it couldn't fix); don't relaunch a fork on the same unchanged state.

### 5. Final report

```bash
$S/state.py --report --no-logs --feedback-prs <PRs fixed this session> --merged <PRs merged this session>
```

Print its output as is. Then, for each target dir whose config has `post_session`, run it once in the background (`run_in_background: true`) — e.g. the graphify update.

---

## Fork Instructions

Executed by the fork. Read `$SP/gh-state.json` (path from the directive) — it already holds everything discovered; don't re-query issues, labels, PR lists, review comments or CI logs that it contains. Don't run `graphify update` (the coordinator does it once at the end); `graphify query` for orientation is fine.

### A. Fix PR feedback (`prs_with_feedback`)

For each PR in `prs[]` whose `feedback` is non-empty (items: `review` body, `thread` with path/line/comments, `conversation` comment):

1. Check out the branch (`gh stack checkout <pr>` for a stack layer, else `git checkout <head> && git pull`)
   **Self-review threads** (first comment starts with `<!-- gh-implement:self-review -->`) appear only after the owner replied: the reply is the instruction — apply the comment's recommendation, or what the reply asks instead; a "no / won't fix" reply needs no change. A conversation comment answering the self-review's "Outside the diff" findings: read that review (`gh api repos/<pr-repo>/pulls/<pr>/reviews`).
2. Fix each point. Elixir files touched → **style pass** (see C.3). Run the project's format/lint/test commands.
3. New commit (never amend), push. Stack: `gh stack rebase --upstack` (on conflict: resolve, `git add`, `gh stack rebase --continue`), `gh stack push`.
4. If the shape of the change moved, refresh the PR's **Illustration** (`gh pr edit <pr> --body-file …`).
5. **Answer every item** (after the push succeeded): `$S/addressed.py <pr> --url <item url> --body "Fixed in <sha8>: <what changed>"`, one call per distinct answer. "Won't fix" replies get `--body "No change, as you asked."`. Not fixed → don't answer; it stays open and goes to **Notes**. Never resolve threads: that is the owner's call.
6. Return to the default branch.

### B. Fix CI failures and conflicts

- `prs_ci_failed`: each failed check has `log_tail`. Unrelated to the diff and plausibly flaky (passes locally) → `gh run rerun <run_id> --failed`, note it as a flaky candidate. Otherwise check out, fix, new commit, push (stack: `gh stack rebase --upstack` + `gh stack push`) → **Feedback addressed** ("CI fix: …").
- `prs_conflicting`: check the working tree is clean first (never stash the user's changes — if dirty, stop and report). Then rebase the stack layer by layer with `git rebase --onto`, bottom-up, so each layer replays only its own commits:
  ```bash
  git fetch origin
  # bottom layer: onto trunk, keeping only the PR's own N commits
  N=$(gh pr view <bottom-pr> --json commits --jq '.commits | length')
  git rebase --onto origin/<trunk> "<bottom-branch>~$N" <bottom-branch>
  # each upper layer, in order: onto the freshly rebased layer below, same N-commit cut
  N=$(gh pr view <upper-pr> --json commits --jq '.commits | length')
  git rebase --onto <lower-branch> "<upper-branch>~$N" <upper-branch>
  ```
  Don't use `gh stack sync` / `gh stack rebase` here: once lower layers were merged into trunk under different SHAs (merge commits), they replay those already-landed commits and hit spurious conflicts (e.g. in `.too_long_baseline`). On a real conflict: resolve, `git add`, `git rebase --continue`; generated files (`.too_long_baseline`) are regenerated (`mix too_long --update`), never hand-merged. Run tests on the top layer (it contains all of them), then `gh stack push` (force-with-lease, atomic) or `git push --force-with-lease` for a plain branch → note it under **Feedback addressed** ("conflict fix: …").

### C. Implement `next`

If `next` is null, skip to the summary. Otherwise `next` has `number`, `title`, `body`, `dir`, `branch`, `base`, `stack_top_pr`, `stacked_for_ordering_only`, `deps`.

1. **Branch** (in `next.dir`):
   - `stack_top_pr` set → `gh stack checkout <stack_top_pr>`, `gh stack rebase`, `gh stack add <next.branch>`. If the spec's open PRs aren't a tracked stack yet, `gh stack init <bottom-branch>` first.
   - Otherwise → `git checkout <trunk> && git pull origin <trunk> && git checkout -b <next.branch>`, then `gh stack init <next.branch>` (it becomes the stack bottom).
   - `gh_stack` false in state and deps have open PRs → don't implement; state.py already treats it as blocked.
2. **Implement** the issue's scope and acceptance criteria. Read the dir's `CLAUDE.md` / `STYLE.md`. Follow file-length limits. Don't over-implement.
3. **Style pass (Elixir only):** changed `*.ex` / `*.exs` → invoke the `as-me` skill on them, apply its fixes. A fork has no Agent tool, so `as-me` runs in its **inline mode** (reads the style skills, processes the files one by one) — follow that, don't approximate the rules from memory. Skip for non-Elixir changes.
4. **Verify:** run the relevant tests and format/lint for each acceptance criterion.
5. **Commit** specific files: message `<descriptive>` + blank line + `Closes #<number>`.
6. **PR body** → write `$SP/pr-<number>.md` (no footer, `finish.py` adds it and the `Closes` line if missing):
   ```markdown
   ## Summary
   <1-3 bullets>

   Closes <ISSUES_REPO>#<number>

   ## Illustration
   <see PR illustration>

   ## Acceptance criteria
   - [x] …

   ## Dependencies
   <none | Stacked on #<stack_top_pr> — must merge after it. If stacked_for_ordering_only: "stacked for ordering only; real deps: <deps>">

   ## Test plan
   - [ ] …
   ```
7. **Finish:** `cd <next.dir> && $S/finish.py <number> --body-file $SP/pr-<number>.md --repo <ISSUES_REPO>`. It pushes, creates the PR, links the stack, labels `in_review` and unblocks downstream. CI is not awaited. If it exits 1, read the error, fix (new commit) and re-run it; if it can't be fixed this cycle, leave the issue `in-progress` (finish.py set it) and explain in **Notes**.
8. **Self-review** (only after `finish.py` succeeded with a new PR; never in A/B fix cycles):
   - In `next.dir`, invoke the `code-review` skill with args `high <pr>` — **no** `--comment`/`--fix` (posting is done by `review.py`, fixing is the owner's call). It reviews the PR's own diff (for a stacked PR, only this layer). A fork has no Agent tool, so it runs its review inline.
   - Take its verified findings (the `ReportFindings` list, or its text) and write `$SP/review-<pr>.json`: a list of `{path, line, severity, summary, failure_scenario, recommendation}` — `path` repo-relative, `line` on the PR's new side. `recommendation` is yours: a concrete action for that place (what to change and how, 1–3 sentences, a short code snippet if it helps), or "leave as is — <why>" when the finding is debatable.
   - `cd <next.dir> && $S/review.py <pr> --findings $SP/review-<pr>.json` (no findings → `[]`, still post it). Don't fix the findings yourself.
   - Review or posting fails → the PR stays as is; note it in **Notes**.

#### PR illustration

Every PR body has an **Illustration** section showing *what changed* (not the whole system), built from `git diff <base>...HEAD` — for a stacked PR only this layer. GitHub renders ` ```mermaid ` blocks.

| Change kind | Illustration |
|---|---|
| New/changed flow, call chain, message passing | `sequenceDiagram` or `flowchart`, new steps with class `new` |
| State machine / lifecycle / labels | `stateDiagram-v2`, added/removed transitions noted |
| Data shape (schema, struct, PQ row, envelope) | Before → After (fenced `diff` or field table) |
| Module structure / file split / new deps | `flowchart` of modules, new nodes/edges highlighted |
| API / signatures / endpoints / events | Table: name · before · after |
| UI (LiveView, sandbox, frontend) | ASCII mockup, before → after |

Rules:
- Show the **delta**: new (`+`, `new`), changed (`~`, `changed`), removed (`-`, `removed`); one-line legend if markers are used.
- **Readable in light and dark themes** — only this palette, classes attached inline with `:::` (never `class A,B new` lines):
  ```
  classDef new     fill:#1a7f37,stroke:#116329,color:#ffffff
  classDef changed fill:#9a6700,stroke:#7d4e00,color:#ffffff
  classDef removed fill:#cf222e,stroke:#a40e26,color:#ffffff,stroke-dasharray:4 3
  A[Module.fun]:::new --> B[Other]
  ```
  Never `fill` without `color`, never pale fills. Alternative: outline only, `stroke:#1a7f37,stroke-width:3px`.
- 1–2 diagrams, ≤ ~30 lines each; real module/function names from the diff.
- Trivial changes (rename, config, test-only): `Illustration: n/a — <why>`.

### Fork output

The fork's final message MUST be exactly this structured summary:

```markdown
# Implement Issues — Session Journal
Repo: <ISSUES_REPO>
Updated: <timestamp>

## Merged
- #<pr> — <title> — `<sha8>` into <trunk>

## Completed
- #<num> — <title> — PR: <url> — <status: open|merged> — <stacked on #<dep-pr> | base: <default-branch>> — self-review: <tally | failed>

## Stacks
- <bottom-branch> → … → <top-branch> (PRs #a → #b → #c)

## Feedback addressed
- #<num> — <summary of changes>

## Closed
- #<num> — closed by merged PR #<pr> (into <base>)

## Unblocked (needs `go`)
- #<num> — <title>

## Still blocked
- #<num> — waiting on #<deps>

## Next up
- #<num> — <title> (ready + go)

## Notes
<anything unusual, decisions made, gotchas encountered>
```

Carry forward ALL entries from the prior journal plus this cycle's. Omit empty sections. `Merged`/`Closed`/`Unblocked`/`Stacks`/`Notes` come from the state file and `finish.py` output.

---

## Stacking

One linear stack per spec per target directory, ordered by layer, via the `gh stack` extension (`github/gh-stack`). Nothing waits for a merge; each PR's base is the layer below, so its diff shows only its own issue. `state.py` encodes the rules; for reference:

- An issue joins the spec's stack when every dependency is merged/closed or is a layer of that stack (same repo, same dir), no PR in the stack has `CHANGES_REQUESTED`, and it has `ready` + `go`.
- **Stop rule:** walking by layer, the first issue that lacks `go` or waits for a cross-repo/cross-dir dependency to merge pauses the stack; only same-layer issues that don't depend on it may still be taken. Reported in `notes` as "stack paused: …".
- Never stack across repos or dirs; never start a second stack for the same spec/dir.
- `gh stack` missing → don't install it; deps with open PRs stay blocked; suggest `gh extension install github/gh-stack` in **Notes**.
- Merging is gated by the user: only `merge.py` merges, only `to_merge` (own) or approved (others') with green required checks, bottom-up. The user can run it directly: `! ~/.claude/skills/gh-implement-issues/scripts/merge.py [<top-pr>]`.

## Rules

- **One PR per issue. One issue per fork.** No exceptions.
- **Don't over-implement.** Stick to the issue's scope.
- **Every PR illustrates its changes.**
- **Every new PR gets a self-review** (`code-review high` → `review.py`): findings with recommendations, left for the owner; fixed only when the owner replies in the thread.
- **Check before push.** Format, lint, tests; `as-me` style pass first for Elixir. `finish.py` runs the configured check as a last gate.
- Feedback fixes are new commits (never amend); `gh stack rebase` of upper layers is fine.
- **Merge only via `merge.py`.** Never `--admin`, never squash, never merge anything else.
- **Don't redo what the scripts did.** No manual `gh issue list` / label edits / PR-feedback scans in the fork — trust the state file; re-run `state.py` (read-only) only if something looks stale.
