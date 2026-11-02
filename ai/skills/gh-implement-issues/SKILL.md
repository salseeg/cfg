---
description: Pick up unblocked GitHub issues and implement them, one PR per issue. Works through the dependency tree created by /gh-spec-to-issues, creating branches and PRs. Detects the GitHub repo from git remotes.
allowed-tools: Bash, Read, Write, Edit, Agent, AskUserQuestion, WebFetch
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

If the fork's summary shows work was done (any section in **Completed** or **Feedback addressed** is non-empty), loop back to **step 2** — launch a new fork with the updated journal. This continues until a cycle produces no new work.

Stop when:
- The fork found nothing implementable (no `ready` + `go` issues, no PR feedback)
- The fork's **Completed** and **Feedback addressed** sections are both empty

On stop, print the final journal as the output.

---

## Fork Instructions

These steps are executed by the fork, not the coordinator. The fork does all heavy work: git, file editing, tests, GitHub API calls. End with a structured summary.

`ISSUES_REPO` below refers to the `OWNER/REPO` passed by the coordinator.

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
3. Fix each point. Run the project's lint/format/test commands.
4. Commit as a new commit (never amend), push. If the branch is part of a stack, propagate the fix to the layers above:
   ```bash
   gh stack rebase --upstack   # on conflict: resolve, git add, gh stack rebase --continue
   gh stack push
   ```
5. Return to the default branch

### Step 0.5. Sync stacks

If `gh stack` is available (see **Stacking** below), bring local stacks up to date with merges that happened since the last run:

```bash
gh stack view --json            # list tracked stacks; repeat per stack via gh stack checkout
gh stack sync --prune           # fetch, rebase onto trunk, retarget PRs whose base merged, drop merged branches
```

If `sync` stops on a conflict, resolve it like a rebase conflict, run the project's tests, and note it in the journal.

### Step 1. Find implementable issues

```bash
# By spec label — requires both `ready` and `go`
gh issue list -R "$ISSUES_REPO" --label "spec:<slug>" --label "ready" --label "go" --state open --json number,title,labels,body

# Or all approved issues
gh issue list -R "$ISSUES_REPO" --label "ready" --label "go" --state open --json number,title,labels,body
```

If no `ready` + `go` issues exist, check if any `blocked` issues have become unblocked — dependencies merged, or **stackable** (see **Stacking**). For unblocked ones: remove `blocked`, add `ready` (plus `stacked` if stackable). They still need `go` from the user.

If nothing is implementable, skip to the summary.

### Step 2. Pick the next issue

Priority:
1. Lower layer number first
2. Prefer issues that unblock the most downstream work
3. User-specified issue numbers override priority

Skip issues already marked as completed in the journal from the coordinator.

Read the full issue body:
```bash
gh issue view <number> -R "$ISSUES_REPO"
```

### Step 3. Determine target directory

If the issue title has a bracketed prefix like `[subproject]`, use that as the working directory. Otherwise, use the repo root. Verify the directory exists and has a git remote before proceeding.

### Step 4. Create a branch

Re-check the issue's `Depends on:` list. If every dependency is closed/merged, branch from the default branch:

```bash
cd <target-dir>/
DEFAULT_BRANCH=$(gh repo view -R "$ISSUES_REPO" --json defaultBranchRef --jq '.defaultBranchRef.name')
git checkout "$DEFAULT_BRANCH"
git pull origin "$DEFAULT_BRANCH"
git checkout -b <issue-number>-<short-slug>
```

If some dependencies are still open PRs and the issue is stackable, add a layer on top of the stack instead:

```bash
cd <target-dir>/
gh stack checkout <top-dep-pr-number>   # adopts remote stack locally if needed; puts you on the top branch
gh stack rebase                         # make sure the stack is current with trunk
gh stack add <issue-number>-<short-slug>
```

If the dependency PR is not yet part of a stack (it was created as a plain PR), turn it into one first: `gh stack init <dep-branch>` (adopts the existing branch), then `gh stack add`.

### Step 5. Implement

Follow the issue's scope and acceptance criteria:
- Read the relevant `CLAUDE.md` and `STYLE.md` for the target directory if they exist
- If `graphify-out/graph.json` exists, run `graphify query` before exploring unfamiliar code
- Follow any file-length limits or style rules defined in project instructions

Verify each acceptance criterion using the project's own toolchain:
- Run the project's test command against relevant files
- Run the project's format/lint checks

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

Put `Stacked on #<dep-pr>` in the PR's **Dependencies** section and state that it must merge after that PR.

**Plain branch:**

```bash
gh pr create -R "$ISSUES_REPO" \
  --title "<issue title>" \
  --body "$(cat <<'EOF'
## Summary
<what this PR does, 1-3 bullets>

Closes <ISSUES_REPO>#<issue-number>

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

### Step 8. Update issue labels

```bash
gh issue edit <number> -R "$ISSUES_REPO" --remove-label "ready" --add-label "in-progress"
```

### Step 9. Unblock downstream

Check blocked issues whose dependencies are all closed/merged:
```bash
gh issue list -R "$ISSUES_REPO" --label "blocked" --state open --json number,body
```

Also check blocked issues whose remaining open dependencies are now stackable (typically: the issue just implemented was their only open dependency).

For unblocked ones: remove `blocked`, add `ready` (and `stacked` if stackable rather than merged). They still need `go`.

### Fork output

The fork's final message MUST be a structured summary in this exact format — nothing else:

```markdown
# Implement Issues — Session Journal
Repo: <ISSUES_REPO>
Updated: <timestamp>

## Completed
- #<num> — <title> — PR: <url> — <status: open|merged> — <stacked on #<dep-pr> | base: <default-branch>>

## Stacks
- <bottom-branch> → … → <top-branch> (PRs #a → #b → #c)

## Feedback addressed
- #<num> — <summary of changes>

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

Layered issues (`layer:N` depends on `layer:N-1`) don't have to wait for the lower PR to merge: the next layer can be built on top of the unmerged branch as a stacked PR, using the official `gh stack` extension (`github/gh-stack`).

**Availability:** `gh stack --version` succeeds. If the extension is not installed, don't install it — fall back to the classic flow (wait for merge) and add a note to the journal suggesting `gh extension install github/gh-stack`.

**An issue is stackable when all of these hold:**
- Every dependency is either merged/closed, or has an open PR in the **same repo and same target directory**
- All open dependency PRs lie on **one** stack, and the top branch of that stack is one of them (adding on top won't drag unrelated changes into the new PR)
- No open dependency PR has `CHANGES_REQUESTED` review state — don't build on a layer that is about to change shape

Not stackable → stays `blocked` until merges make it stackable or fully unblocked. Typical cases:
- **Fan-out** (`#103` and `#104` both depend on `#101`): the first one picked stacks on `#101`; the sibling waits, because `#101`'s stack top is now `#103`
- **Fan-in** (`#105` depends on `#103` and `#104` in different stacks): waits until all but one chain is merged

**Merging** is the user's call. Point them at `gh stack merge` (merges bottom-up, retargeting the rest) — never merge from the fork.

---

## Rules

- **One PR per issue. No exceptions.**
- **One issue per fork.** The fork implements exactly one issue (plus any PR feedback), then returns.
- **Don't over-implement.** Stick to the issue's scope.
- **Check before push.** Run the project's format, lint, and test commands.
- When addressing PR feedback, create a new commit (never amend). Rebasing upper stack layers via `gh stack rebase` is fine.
- **Never stack across repos or target directories.** A stack lives in one git repo.
- **Never merge PRs.** Stack or not, merging stays with the user.
