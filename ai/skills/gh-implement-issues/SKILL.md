---
description: Pick up unblocked GitHub issues and implement them, one PR per issue. Works through the dependency tree created by /gh-spec-to-issues, creating branches and PRs. Detects the GitHub repo from git remotes.
allowed-tools: Bash, Read, Write, Edit, Agent, AskUserQuestion, WebFetch, Skill
---

# Implement Issues

Pick up unblocked issues from a spec's dependency tree and implement them, creating one PR per issue. Uses a fork to keep the main context lean — all heavy implementation work happens in the fork, and only a summary returns.

## Input

The user may provide:
- A spec label (e.g., `spec:vouch-expiry`) — find all issues with that label
- Specific issue numbers (e.g., `#101, #103`)
- Nothing — find all `ready` + `go` issues in the current project's GitHub repo

## Repo detection

Derive the GitHub `OWNER/REPO` from the current working directory's git remote:

```bash
gh repo view --json nameWithOwner --jq '.nameWithOwner'
```

If the project is a monorepo with multiple sub-directories that have their own git remotes, detect each sub-repo the same way from within its directory. Issues are tracked in whichever repo they belong to — the issue URL or `gh issue view` output includes the repo.

Store the detected `OWNER/REPO` as `ISSUES_REPO` — this is used in all `gh` commands below.

## Procedure (Coordinator)

The coordinator runs in the main context. It is lightweight — no file reads, no test runs, no git operations beyond what's listed here.

### 1. Load session journal

Check the scratchpad directory for a journal from a prior run:

```
<scratchpad>/gh-implement-journal.md
```

If it exists, read it. It contains a summary from the previous run (issues implemented, PRs created, issues unblocked). This is the fork's starting context.

### 2. Fork the implementation work

Launch a single fork (`subagent_type: "fork"`) with a directive to execute one implementation cycle. The fork inherits full context including these instructions.

The fork directive must include:
- The detected `ISSUES_REPO`
- The journal content (quote it verbatim if it exists, or say "No prior journal — fresh start")
- The user's input (spec label, issue numbers, or "find all ready+go issues")
- The instruction: **"Execute one implementation cycle per the Fork Instructions below. End with the journal summary in the exact format specified."**

Wait for the fork to complete.

### 3. Write journal

Take the fork's summary and overwrite `<scratchpad>/gh-implement-journal.md` with it. Always overwrite, never append — the journal holds only the latest run's state.

### 4. Loop or stop

If the fork's summary shows work was done (anything new this cycle in **Merged**, **Completed**, **Feedback addressed**, or **Closed** — merging and closing can unblock downstream work), loop back to **step 2** — launch a new fork with the updated journal. This continues until a cycle produces no new work.

Stop when:
- The fork found nothing implementable (no `ready` + `go` issues, no PR feedback)
- The fork added nothing new to **Merged**, **Completed**, **Feedback addressed**, or **Closed**

On stop, go to **step 5**.

### 5. Final review report

After the last cycle, gather fresh state (read-only `gh` calls only) and print a review report for the user. This replaces dumping the raw journal.

```bash
gh pr list -R "$ISSUES_REPO" --author "@me" --state open \
  --json number,title,url,headRefName,baseRefName,labels,reviewDecision,isDraft,updatedAt
gh issue list -R "$ISSUES_REPO" --label "ready" --state open \
  --json number,title,url,labels,body
```

Filter issues to those **without** `go`. Use the journal to note which PRs got feedback fixes this session.

Print exactly this shape:

```markdown
# Review report — <ISSUES_REPO>

## PRs to review (in this order)
1. [#<pr> — <title>](<url>) — closes #<issue> — <base: main | stacked on #<pr-below>> — <new | feedback addressed | CHANGES_REQUESTED still pending>
2. ...

## Issues awaiting `go` (in this order)
1. [#<num> — <title>](<url>) — layer:<N> — <unblocks #a, #b | stacked on PR #x>
2. ...

## Merged this session
- #<pr> — <title>

## Notes
- <anything needing attention: PRs waiting for CI to merge, merge conflicts, sync conflicts, stuck stacks, stacks paused on cross-repo merges (name the PR to merge), gh-stack missing, ...>
```

**PR order:**
1. PRs with addressed feedback first (reviewer already has context)
2. Then by stack: bottom layer before the layers above it (merge order is bottom-up)
3. Then lower `layer:N` of the linked issue first
4. Then the PR whose issue unblocks the most downstream issues
5. Tie → oldest first

**Issue order** (lacking `go`):
1. Lower `layer:N` first
2. Issues that would unblock the most downstream work
3. Issues whose dependency PR is high in the PR review list (so they can be stacked right away)

Omit empty sections; if both lists are empty, say so in one line.

---

## Fork Instructions

These steps are executed by the fork, not the coordinator. The fork does all heavy work: git, file editing, tests, GitHub API calls. End with a structured summary.

`ISSUES_REPO` below refers to the `OWNER/REPO` passed by the coordinator.

### Step -2. Merge cleared PRs

Before anything else, land what is ready: read `~/.claude/skills/gh-merge-stack/SKILL.md` and follow it. It never waits for CI. It has `disable-model-invocation`, so read the file and follow it; don't call it through the Skill tool. It picks open PRs based on trunk that carry `to_merge` (own) or an approval (others'), merges them one by one, and stops at pending CI. The next cycle picks that PR up.

List merged PRs under **Merged** in the journal. A PR stopped on `CI pending` goes in **Notes** as "merge queued: #N". A PR stopped on a conflict goes in **Notes** as "merge paused: #N conflicts", and that stack doesn't grow this cycle.

### Step -1. Close issues whose PRs are merged

PRs into a non-default base (e.g. a long-lived feature branch) don't auto-close issues via `Closes #N`, so do it here — before checking PR feedback.

```bash
# Open issues this workflow touched
gh issue list -R "$ISSUES_REPO" --state open --label "in-progress" --json number,title
gh issue list -R "$ISSUES_REPO" --state open --label "in_review"   --json number,title
# Recently merged PRs
gh pr list -R "$ISSUES_REPO" --state merged --limit 100 \
  --json number,url,headRefName,baseRefName,body,mergedAt
```

Match each open issue to a merged PR by any of: the journal's **Completed** entry, branch name `^<issue>-`, or `Closes …#<issue>` in the PR body.

Close the issue only when the PR merged into a branch that is **not** the head of another open PR (i.e. the default branch or a long-lived base). A stacked PR merged into the layer below it hasn't landed yet — leave that issue open.

```bash
gh issue close <num> -R "$ISSUES_REPO" -c "Closed by merged PR #<pr> (into \`<base>\`)."
gh issue edit <num> -R "$ISSUES_REPO" --remove-label "in-progress" --remove-label "in_review"
```

List closed issues in the journal under **Closed**.

### Step 0. Check for PR feedback

Before picking up new work, check open PRs by the current user for unaddressed review feedback:

```bash
gh pr list -R "$ISSUES_REPO" --author "@me" --state open --json number,title,headRefName,url
```

If the project spans multiple repos (monorepo with sub-repos that have different remotes), check each.

For each open PR, check if there are review comments newer than the last commit:

```bash
LAST_COMMIT_DATE=$(gh pr view <number> -R "$ISSUES_REPO" --json commits --jq '.commits[-1].committedDate')
gh api "repos/$ISSUES_REPO/pulls/<number>/comments" --jq "[.[] | select(.updated_at > \"$LAST_COMMIT_DATE\")] | length"
gh api "repos/$ISSUES_REPO/pulls/<number>/reviews" --jq "[.[] | select(.submitted_at > \"$LAST_COMMIT_DATE\" and .state != \"APPROVED\" and .state != \"PENDING\")] | length"
```

If there is unaddressed feedback:

1. Switch to that branch, pull latest (for a stacked PR: `gh stack checkout <pr-number>`)
2. Read the feedback (inline comments + review body)
3. Fix each point. If the fixes touch `*.ex` / `*.exs` files, run the **style pass** (`as-me` skill on the changed files; see Step 5). Run the project's lint/format/test commands.
4. Commit as a new commit (never amend), push. If the fix changes the shape of the change, refresh the PR's **Illustration** section. If the branch is part of a stack, propagate the fix to the layers above:
   ```bash
   gh stack rebase --upstack   # on conflict: resolve, git add, gh stack rebase --continue
   gh stack push
   ```
5. Make sure the PR (and its issue) still carry `in_review` (see Step 8)
6. Return to the default branch

### Step 0.25. Check CI of earlier PRs

Right after the feedback check, look at CI of the open PRs this workflow created (journal **Completed**, or `in_review` PRs by `@me`). CI is never awaited inside a cycle (Step 8), so this is where failures get caught:

```bash
gh pr checks <number> -R "$ISSUES_REPO"   # per open PR; skip ones still pending
```

For each PR with a failed check:
1. Read the failed job log (`gh run view <run-id> --log-failed`)
2. Failure unrelated to the PR's diff and plausibly flaky (passes locally) → rerun the failed job (`gh run rerun <run-id> --failed`), note the test as a flaky candidate in the journal — don't wait for the rerun
3. Otherwise check out the branch (`gh stack checkout <pr>` for a stack layer), fix, commit as a new commit, push (`gh stack rebase --upstack` + `gh stack push` for a stack), and list it under **Feedback addressed** ("CI fix: …")

Pending checks are left alone — the next cycle looks again.

### Step 0.5. Sync stacks

If `gh stack` is available (see **Stacking** below), bring local stacks up to date with merges that happened since the last run:

```bash
gh stack view --json            # list tracked stacks; repeat per stack via gh stack checkout
gh stack sync --prune           # fetch, rebase onto trunk, retarget PRs whose base merged, drop merged branches
```

If `sync` stops on a conflict, resolve it like a rebase conflict, run the project's tests, and note it in the journal.

### Step 1. Find implementable issues

The goal is **one linear PR stack per spec (per target directory)**, grown layer by layer: all `go` issues of layer N, then all `go` issues of layer N+1, and so on — each new PR goes on top of the current stack top. The `go` label is the only brake: the stack grows as far as `go` allows and stops at the first candidate without it.

```bash
# All open issues of the spec (or of the repo when no spec was given)
gh issue list -R "$ISSUES_REPO" --label "spec:<slug>" --state open --json number,title,labels,body
```

First refresh labels: any `blocked` issue whose dependencies are all **merged/closed or already in the spec's stack** (see **Stacking**) → remove `blocked`, add `ready` (plus `stacked` if any of those dependencies is an unmerged stack layer).

An issue is a **candidate** when it has `ready` + `go`, is not yet implemented (no PR, not in the journal's **Completed**), and every dependency is merged/closed or already in the spec's stack.

If no candidate exists, skip to the summary.

### Step 2. Pick the next issue

Walk the spec's issues in this order and take the first candidate:
1. Lowest `layer:N` first — finish every `go` issue of layer N before touching N+1
2. Within a layer, prefer issues that unblock the most downstream work
3. Tie → lowest issue number

User-specified issue numbers restrict the set but keep this order.

**Stop rule:** the stack stops at the next issue in that order (lowest layer that still has unimplemented issues) when either:
- it lacks `go`, or
- it has a **cross-repo / cross-directory dependency whose PR is not merged yet** — the stack waits until that other repo's work has landed, so both sides are merged before anything builds on them

Do not jump over the stopping issue to a higher layer. Issues in the same layer that are candidates and don't depend on it may still be taken. Note the reason in the journal under **Notes** ("stack paused: #N needs `go`" / "stack paused: #N waits for <repo>#M to merge").

Read the full issue body:
```bash
gh issue view <number> -R "$ISSUES_REPO"
```

### Step 3. Determine target directory

If the issue title has a bracketed prefix like `[subproject]`, use that as the working directory. Otherwise, use the repo root. Verify the directory exists and has a git remote before proceeding.

### Step 4. Create a branch

Find the spec's stack in this target directory (journal **Stacks**, or `gh stack view --json`).

**If the spec's stack exists and has unmerged layers and `gh stack` is available — always add on top of its top branch**, whether or not this issue depends on the top layer (siblings and independent issues of the spec go into the same linear stack). Never wait for a merge, never start a second stack for the same spec/directory.

1. If the spec's open PRs are not yet a stack (created as plain PRs), initialize from the bottom one first:
   ```bash
   gh stack init <bottom-branch>   # adopts the existing branch as the bottom of a new stack
   ```
2. Add the new branch on top:
   ```bash
   cd <target-dir>/
   gh stack checkout <top-pr-number>   # adopts remote stack locally if needed; puts you on the top branch
   gh stack rebase                     # make sure the stack is current with trunk
   gh stack add <issue-number>-<short-slug>
   ```

**If the spec has no stack yet in this directory** (first issue, or everything below already merged), branch from the default branch — this branch becomes the stack's bottom (`gh stack init <branch>` after creating it):

```bash
cd <target-dir>/
DEFAULT_BRANCH=$(gh repo view -R "$ISSUES_REPO" --json defaultBranchRef --jq '.defaultBranchRef.name')
git checkout "$DEFAULT_BRANCH"
git pull origin "$DEFAULT_BRANCH"
git checkout -b <issue-number>-<short-slug>
```

**If `gh stack` is not available** and dependencies have open PRs, the issue stays `blocked` until those PRs merge.

### Step 5. Implement

Follow the issue's scope and acceptance criteria:
- Read the relevant `CLAUDE.md` and `STYLE.md` for the target directory if they exist
- If `graphify-out/graph.json` exists, run `graphify query` before exploring unfamiliar code
- Follow any file-length limits or style rules defined in project instructions

Verify each acceptance criterion using the project's own toolchain:
- Run the project's test command against relevant files
- Run the project's format/lint checks

**Style pass (Elixir only):** if the change touches `*.ex` / `*.exs` files, invoke the `as-me` skill (via the Skill tool) on the changed files. It applies the user's personal conventions: `elixir`, `elixir-functions` and `elixir-module` for `*.ex`, and `test-writing` for `*.exs`. Apply its fixes, then re-run the relevant tests and format/lint checks. Skip this pass for non-Elixir changes (e.g. `chat-frontend/` Vue/JS).

### Step 6. Commit and push

```bash
# Run project-specific checks (format, lint, tests) before committing
git add <specific-files>
git commit -m "$(cat <<'EOF'
<descriptive message>

Closes #<issue-number>

EOF
)"
git push -u origin <branch-name>
```

For a stacked branch use `gh stack push` instead of `git push` — it pushes all layers atomically.

### Step 7. Create PR

**Stacked branch:** create the PR with the regular `gh pr create` below, but pass `--base <branch-of-layer-below>` so reviewers see only this layer's diff. Then link it into the stack:

```bash
gh stack link <dep-pr-number> <this-branch>   # or: gh stack submit --auto, then gh pr edit to set title/body
```

Put `Stacked on #<pr-below>` in the PR's **Dependencies** section and state that it must merge after that PR. If the layer below is not one of the issue's real dependencies (sibling or independent issue of the same spec), say so: "stacked for ordering only; real deps: #…".

**Plain branch:**

```bash
gh pr create -R "$ISSUES_REPO" \
  --title "<issue title>" \
  --body "$(cat <<'EOF'
## Summary
<what this PR does, 1-3 bullets>

Closes <ISSUES_REPO>#<issue-number>

## Illustration
<diagram(s) of what this PR changes — see "PR illustration" below>

## Acceptance criteria
- [x] criterion 1
- [x] criterion 2

## Dependencies
<which PRs must merge before this one, if any>

## Test plan
- [ ] <how to verify>

🤖 Generated with [Claude Code](https://claude.com/claude-code)
EOF
)"
```

#### PR illustration

Every PR body has an **Illustration** section: it shows the reviewer *what changed*, not the whole system. Build it from the actual diff (`git diff <base>...HEAD`). For a stacked PR, cover only this layer.

Pick the form or forms that fit the change. GitHub renders ` ```mermaid ` blocks in PR bodies:

| Change kind | Illustration |
|---|---|
| New/changed flow, call chain, message passing | `mermaid` `sequenceDiagram` or `flowchart`, new steps marked with the `new` class (palette below) |
| State machine / lifecycle / labels | `mermaid` `stateDiagram-v2` with added/removed transitions noted |
| Data shape (schema, struct, PQ row, message envelope) | Before → After block (fenced `diff` or two-column table of fields) |
| Module structure / file split / new deps | `mermaid` `flowchart` of modules, new nodes/edges highlighted |
| API / function signatures / endpoints / events | Table: name · before · after |
| UI (LiveView, sandbox, frontend) | ASCII mockup of the changed area, before → after |

Rules:
- Show the **delta**: mark what is new (`+`, `new` class), changed (`~`, `changed` class) or removed (`-`, `removed` class); add a one-line legend if markers are used.
- **Readable in light and dark themes.** GitHub renders Mermaid in the viewer's theme (dark mode turns label text light gray), so a pale fill without a text color becomes unreadable. Use only this palette — saturated mid-tone fills with explicit white text — and attach classes inline with `:::` (not `class A,B new` lines, which can create phantom nodes):
  ```
  classDef new     fill:#1a7f37,stroke:#116329,color:#ffffff
  classDef changed fill:#9a6700,stroke:#7d4e00,color:#ffffff
  classDef removed fill:#cf222e,stroke:#a40e26,color:#ffffff,stroke-dasharray:4 3
  A[Module.fun]:::new --> B[Other]
  ```
  Never set `fill` without `color`; never use pale fills (`#d4f8d4`-like). Alternative that needs no text color: outline only, `stroke:#1a7f37,stroke-width:3px`.
- Keep it small: 1–2 diagrams, about 30 lines each at most. Name real modules/functions from the diff, never invented ones.
- Trivial changes (rename, config tweak, a test-only PR) get one sentence instead: `Illustration: n/a — <why>`.
- When feedback fixes (Step 0) change the shape of the change, update the section with `gh pr edit <pr> --body-file …`.

### Step 8. Mark ready for review

Once the PR is pushed and the local checks/tests pass, mark it — and its issue — `in_review`. **Don't wait for CI** on the PR you just created: finish the cycle and note "CI pending" in the journal; the next cycle's Step 0.25 catches failures. Create the label once if it doesn't exist:

```bash
gh label create in_review -R "$ISSUES_REPO" --color FBCA04 --description "PR ready for owner review" 2>/dev/null || true
gh pr edit <pr-number> -R "$ISSUES_REPO" --add-label "in_review"
gh issue edit <number> -R "$ISSUES_REPO" --remove-label "ready" --remove-label "in-progress" --add-label "in_review"
```

If local checks fail and the PR can't be finished this cycle, label the issue `in-progress` instead (no `in_review` on the PR) and explain in the journal **Notes**.

### Step 9. Unblock downstream

Check blocked issues whose dependencies are all closed/merged:
```bash
gh issue list -R "$ISSUES_REPO" --label "blocked" --state open --json number,body
```

Also check blocked issues whose remaining open dependencies are all in the spec's stack now (typically: the issue just implemented was their last open dependency).

For unblocked ones: remove `blocked`, add `ready` (and `stacked` if stackable rather than merged). They still need `go`.

### Fork output

The fork's final message MUST be a structured summary in this exact format — nothing else:

```markdown
# Implement Issues — Session Journal
Repo: <ISSUES_REPO>
Updated: <timestamp>

## Merged
- #<pr> — <title> — `<sha8>` into <trunk>

## Completed
- #<num> — <title> — PR: <url> — <status: open|merged> — <stacked on #<dep-pr> | base: <default-branch>>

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

Include ALL issues from the prior journal (carried forward) plus anything new from this cycle. Omit empty sections.

---

## Stacking

A spec is implemented as **one linear stack per target directory**, ordered by layer: all layer-N PRs, then layer N+1 on top, and so on, using the official `gh stack` extension (`github/gh-stack`). Nothing waits for a merge; each PR's diff (base = layer below) shows only its own issue.

Example — `#101` (L1), `#102` (L1), `#103` and `#104` (L2, both depend on `#101`), `#105` (L3, depends on `#103`+`#104`), all with `go`:

```
main ← #101 ← #102 ← #103 ← #104 ← #105
```

**Availability:** `gh stack --version` succeeds. If the extension is not installed, don't install it — fall back to the classic flow (wait for merge) and add a note to the journal suggesting `gh extension install github/gh-stack`.

**An issue can join the spec's stack when all of these hold:**
- Every dependency is merged/closed, or is already a layer of the spec's stack in the **same repo and same target directory**
- No PR in the stack has `CHANGES_REQUESTED` review state — Step 0 fixes feedback first; until then don't grow a stack that is about to change shape
- It has `go` (and so does everything the stop rule in Step 2 requires before it)

Fan-out and fan-in inside the spec are fine: siblings simply follow each other in the stack, and an issue with several dependencies comes after all of them.

Stays `blocked` only when:
- A dependency is in a **different repo or target directory** and not merged yet (stacks can't cross repos) — this also **pauses the whole stack** at that issue (Step 2 stop rule)
- A dependency lacks `go` and so isn't implemented yet
- `gh stack` is not available

**Merging** is gated by the user: Step -2 merges only PRs labelled `to_merge` (own) or approved (others') with green CI, following `gh-merge-stack` (bottom-up, one `+ <title>` merge commit per PR). The user can also run `/gh-merge-stack <top-pr>` directly.

---

## Rules

- **One PR per issue. No exceptions.**
- **One issue per fork.** The fork implements exactly one issue (plus any PR feedback), then returns.
- **Don't over-implement.** Stick to the issue's scope.
- **Every PR illustrates its changes.** It has an Illustration section built from the actual diff (see **PR illustration**).
- **Check before push.** Run the project's format, lint, and test commands. For Elixir changes, run the `as-me` style pass before them.
- When addressing PR feedback, create a new commit (never amend). Rebasing upper stack layers via `gh stack rebase` is fine.
- **Never stack across repos or target directories.** A stack lives in one git repo.
- **One stack per spec per target directory.** Grow it layer by layer; never start a parallel stack for the same spec.
- **Merge only cleared PRs.** Only via Step -2: `to_merge` label (own) or approval (others'), green required checks, bottom-up. Never `--admin`, never squash, never merge anything else.
