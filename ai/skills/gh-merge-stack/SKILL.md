---
description: Merge cleared PRs into trunk one by one — pick open PRs based on trunk that carry the `to_merge` label (own) or an approving review (others'), merge the first with a "+ <PR title>" merge commit, repeat. Stacks unroll by themselves since GitHub retargets the next layer to trunk after each merge. Optional arg narrows to one stack (PR number/URL, branch).
allowed-tools: Bash, Read
disable-model-invocation: true
---

# Merge Stack

Merge what is cleared, bottom-up, without walking stacks: only a PR whose base **is trunk** can merge, so filter those, merge the first, then look again. After a merge the repo deletes the branch and GitHub retargets the next stack layer to trunk, and that layer shows up in the next query.

Invoking this skill is the user's authorization to merge the cleared PRs. The label or approval is the per-PR consent, so don't ask again per PR. **Don't create labels.** If `to_merge` doesn't exist, nothing is cleared.

## Input

- Nothing: all cleared PRs in the current repo
- PR number/URL or branch: only that PR's stack (merging stops when the next candidate isn't from this stack)
- `--dry-run`: print candidates, merge nothing

Never waits for CI: a candidate with pending checks ends the run (`CI pending`); run the skill again later.

A URL in the input names the repo. `cd` into the matching monorepo sub-repo (`chat/`, `platform/`, …).

## Repo conventions

`Buckitup-chat/chat`: squash disabled, `delete_branch_on_merge: true`, required checks `lint` + `test` with `strict: true`.

- **Merge commit, never squash/rebase.** Lower layers keep their SHAs inside upper branches.
- **Message:** subject `+ <PR title>`, body `<PR title>`.
- **Strict checks:** the next PR is behind trunk after each merge, so it needs a rebase, a push and fresh CI. For GitHub stacks GitHub does the rebase itself.

## Working method (verified 2026-11-28, chat #939 → `5c3ee356`)

```bash
cd chat
# 1. candidate: base == main + to_merge (mine) / approved (others')
gh pr list --state open --base main --author @me --label to_merge --json number,title,mergeStateStatus
# 2. required checks: one look
gh pr checks 939 --required                  # lint pass, test pass
# 3. merge through the async API (gh pr merge → "part of a stack ... asynchronous merge REST API")
TITLE=$(gh pr view 939 --json title --jq .title); HEAD=$(gh pr view 939 --json headRefOid --jq .headRefOid)
gh api -X PUT repos/Buckitup-chat/chat/pulls/939/merge-async \
  -f merge_method=merge -f merge_action=direct_merge \
  -f "commit_title=+ $TITLE" -f "commit_message=$TITLE" -f sha="$HEAD"
#    → 202 {"status":"pending","details":{"uuid":"be21…"}}
gh api repos/Buckitup-chat/chat/pulls/939/merge-async/<uuid>
#    → {"status":"merged","details":{"sha":"5c3ee356…"}}   (within ~5 s)
# 4. labels off
gh pr edit 939 --remove-label to_merge --remove-label in_review
```

Result on `main`: `5c3ee356 (parents 0028db1e 832c773b) + [test] split: dialog tests` / body `[test] split: dialog tests`.

What GitHub did on its own: the branch was deleted, the next layer #941 was retargeted to `main` **and rebased onto it** (already contained `origin/main`), and its CI started. #941 then showed `mergeStateStatus: BLOCKED` with checks `pending`. Treat that as `CI pending` and stop. It is not a failure, and nothing local is needed.

## Procedure

### 1. Candidates

```bash
REPO=$(gh repo view --json nameWithOwner --jq .nameWithOwner)
TRUNK=$(gh repo view --json defaultBranchRef --jq .defaultBranchRef.name)
F='number,title,author,headRefName,headRefOid,isDraft,reviewDecision,mergeStateStatus'
{ gh pr list -R "$REPO" --state open --base "$TRUNK" --author @me --label to_merge --json "$F"
  gh pr list -R "$REPO" --state open --base "$TRUNK" --search "review:approved -author:@me" --json "$F"
} | jq -s 'add | map(select(.isDraft|not) | select(.reviewDecision != "CHANGES_REQUESTED")) | sort_by(.number)'
```

For a stack-restricted run, keep only PRs in that stack: follow `baseRefName` / `gh pr list --base <head>` from the given PR (API only).

No candidates → report and stop. `--dry-run` → print them and stop.

Take the **first** candidate (lowest number).

### 2. Make it mergeable

**Never touch the local working copy.** No checkout, no fetch, no local rebase, no push. Everything below is GitHub API. The working tree can be dirty or on any branch.

Decide by `mergeStateStatus` from step 1:

- `CLEAN` / `UNSTABLE` / `HAS_HOOKS` → go to step 3.
- `BLOCKED` → usually required checks are pending. Go to step 3, which stops with `CI pending`.
- `BEHIND` → let GitHub rebase it onto trunk (that also restarts CI), then stop with `CI pending`:
  ```bash
  gh pr update-branch <n> -R "$REPO" --rebase
  ```
  This is safe for stacks: lower layers landed as merge commits with their original SHAs, so only the PR's own commits are replayed.
  Error (conflict) → stop and report. Never resolve conflicts here.
- `DIRTY` → conflicts with trunk; stop and report.
- `UNKNOWN` → GitHub is still computing; re-read once after ~5 s.

For GitHub stack layers this is mostly moot. Right after the merge below, GitHub retargets **and** rebases the next layer itself and starts its CI.

### 3. Checks green

```bash
gh pr checks <n> -R "$REPO" --required    # one look, no --watch
```

- Pending → stop with `CI pending`.
- **`test` skipped on a code PR → don't merge.** CI skips `lint`/`test` on upper stack layers (base ≠ main), and skipped counts as passing. If a retarget raced the rebase push, a PR based on `main` can look green untested. Check the head SHA's check-runs:
  ```bash
  gh api "repos/$REPO/commits/$HEAD/check-runs" --jq '.check_runs[] | select(.name=="test") | .conclusion'
  ```
  `skipped` and the PR touches anything outside `docs/` → re-trigger CI: `gh pr update-branch <n> --rebase` if `BEHIND`, otherwise `gh pr close <n> && gh pr reopen <n>` (fires `reopened`). Then stop with `CI pending`.
- Red and plausibly flaky (unrelated to the diff) → `gh run rerun <run-id> --failed`, stop with `CI rerun`.
- Red otherwise → stop, report `gh run view <run-id> --log-failed | tail -50`.

### 4. Merge

PRs in a GitHub stack refuse `gh pr merge` ("must be merged using the asynchronous merge REST API"), so always use the async endpoint:

```bash
TITLE=$(gh pr view <n> -R "$REPO" --json title --jq .title)
HEAD=$(gh pr view <n> -R "$REPO" --json headRefOid --jq .headRefOid)
UUID=$(gh api -X PUT "repos/$REPO/pulls/<n>/merge-async" \
  -f merge_method=merge -f merge_action=direct_merge \
  -f "commit_title=+ $TITLE" -f "commit_message=$TITLE" -f sha="$HEAD" --jq .details.uuid)
# poll until status != pending (usually a few seconds); "merged" → .details.sha is the merge commit
gh api "repos/$REPO/pulls/<n>/merge-async/$UUID" --jq '"\(.status) \(.details.sha // .details.message)"'
gh pr edit <n> -R "$REPO" --remove-label to_merge --remove-label in_review 2>/dev/null || true
```

- 202 → poll. 409 → a merge is already enqueued; poll the UUID it returns. 400/422 or `failed` → stop and report `details.message`.
- Never `bypass_rules`, never `merge_method` other than `merge`, never `merge_action=merge_queue`.

Trunk is not the default branch → `Closes #N` doesn't fire, so close the issues by hand (`closingIssuesReferences`, `gh issue close <num> -c "Closed by merged PR #<n> (into \`$TRUNK\`)."`).

### 5. Repeat

Wait about 5 s so the retarget lands, then go back to **1**. Stop when no candidates remain or a stop condition hits.

### Report

```markdown
# Merged into <trunk> — <REPO>
| PR | Title | Result |
|---|---|---|
| #A | … | merged `<sha8>` |
| #B | … | stopped — CI pending / CI failed / conflict |
Next not cleared: #C (no `to_merge` / not approved)   ← the open PR now based on trunk, if any
```

## Rules

- Only PRs based on trunk, only with `to_merge` (own) or approval (others'), only with green required checks.
- One merge commit per PR, `+ <title>` / `<title>`.
- Never create labels, never edit code, never bypass protection.
- Never touch the local working copy. GitHub API only (`gh pr …`, `gh api …`).
- Cross-repo work goes one repo at a time in dependency order: `toolbox` → `chat` → `platform`.
