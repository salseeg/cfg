---
name: gh-process-prs
description: First line of PR review, before the user's own, one PR per run. Takes a PR made by /gh-implement-issues from self-review to `to_merge` — fact-checks the self-review findings, posts the decisions as thread replies for the implementer, verifies later fixes in the code, gives the user the PR URL for their review, labels `to_merge` on their word. Between steps it watches the PR and continues by itself. Writes only PR comments, resolved threads and that label, never code. Use when the user says "process PRs" or "process PR 1080", asks to go through self-reviews or PR comments, asks "are the comments addressed?", what to review next, or to mark a PR to merge.
argument-hint: "[PR# | --spec slug]"
allowed-tools: Bash, Read, Write, AskUserQuestion, Skill, TaskStop
---

# Process a PR

The first line of PR review; the user is the second. `/gh-implement-issues` opens PRs, posts a self-review on each and fixes feedback. This skill does the reviewing in between:

```
triage ──► (implementer) ──► recheck ──► owner ──► cleared
                 ▲              │ not fixed  │ owner's comments
                 └──────────────┴────────────┘
```

The phase is read from GitHub (markers, thread state, labels), so nothing is kept between runs: run it again any time and it continues where each PR stands. Within a run nobody has to restart it: whenever the PR waits for someone else, a background watch wakes this session for the next step (see **Watch**).

**One PR per run.** Read, report on, ask about and comment on that PR only, and don't start the next one when it is done. The rest of the stack matters only for merge order.

**It writes three things only: PR comments, the resolved state of settled threads (`$P resolve`), and the `to_merge` label.** No code, spec or doc edits, no commits, pushes or branch switches, no resolving a thread that isn't settled, no issues, no merging, and no starting an implementer (no fork, no `/gh-implement-issues`). A wanted change, even a wording fix in a spec, becomes a comment. Scratch files go to the scratchpad.

**Two decisions are the owner's:** what to do with each finding (before anything is posted), and `to_merge`.

Talk to the user in their language. Everything on GitHub is in English.

## Script

`P=~/.claude/skills/gh-process-prs/scripts/prs.py`. Run it from the monorepo root or a sub-repo (`status` looks at every sub-repo); for the other commands `cd` into the PR's repo or pass `--repo`. It imports helpers and markers from `gh-implement-issues/scripts`.

| Command | Does |
|---|---|
| `$P status [PR …] [--spec S] [--brief]` | Phase and open threads per PR, bottom of the stack first. JSON, or a table with `--brief`. Without PR numbers: the user's own open PRs with a self-review or `in_review`. |
| `$P post <pr> --file F [--dry-run]` | Posts replies, the answer to "Outside the diff" findings and new inline comments. Refuses if the head moved since the review. File format: `$P --help`. |
| `$P verify <pr> --thread ID --body "…"` | Comments in the thread that the fix is right. Settles the thread; the implementer ignores the comment. |
| `$P resolve <pr>` | Resolves every settled thread (verified, or answered with `no_action`), so the user sees only what is open. Reopens a resolved thread the user wrote in afterwards: the implementer doesn't see resolved ones. |
| `$P clear <pr>` | Adds `to_merge`. Refuses while a thread is unsettled, CI failed or there is a conflict. |
| `$P wait <pr> --phase P` | Read-only, polls every 90 s (1 API point each). Blocks until the PR leaves phase `P` (`implement` or `owner`), the owner comments, or it is merged or closed; then prints one JSON line with `why` and the new `phase`. Always in the background. |

## Procedure

**Pick the PR.**
- Number or URL given → that one.
- Otherwise run `$P status [--spec S] --brief` and take the first row, top down, whose phase needs a reviewer: `no_review`, `triage`, `recheck` or `owner`. Skip `implement` and `cleared`. Say in one line which PR you took and why, and go on without asking.
- Nothing to take → show the table, say what the PRs wait for, and stop.

Then `$P status <pr> > $SP/pr-<pr>.json` (`SP` = scratchpad; add `--repo` when the number exists in several repos) and do the section for its phase. If that moves it to another reviewer phase, continue with the same PR. When it waits for the implementer or for the user's review, start the watch and end the turn.

### no_review

The self-review is missing. Do step C.8 "Self-review" of `~/.claude/skills/gh-implement-issues/SKILL.md` for the PR (`code-review high <pr>`, then `review.py`), then treat it as `triage`. Only its findings are wanted: nothing gets fixed.

### triage — fact-check, then decide

**1. Read.** The PR's own diff (`gh pr diff <n>`), its issue's acceptance criteria, and the spec as the PR branch has it. Read files at the PR's version: `git fetch -q origin`, then `git show <head_sha>:<path>`. Other sessions share this working copy, so never use `FETCH_HEAD` and never check out.

**2. Fact-check every finding** with state `triage`, plus the `outside` ones. The self-review is a claim, not a fact. For each:
- Follow the failure scenario through the code as it is at the head now. Can the input really get there? Is it already guarded, or fixed by a later commit?
- When it rests on how a dependency behaves, read `deps/<lib>`. When it is cheap to reproduce outside the working copy (`elixir -e`, a small script), do it.
- Compare with the spec: is it a bug, or what the spec says? Is the hole in the spec itself?
- Judge the recommendation separately from the finding. It may be too weak, too wide, or miss a neighbouring case.

Verdict: **confirmed**, **partly** (say which part), **refuted**, **already fixed** (which commit), each with the `file:line` that proves it. Say what you only read and did not run.

Report what the self-review missed as separate new findings, held to the same proof. For a deeper look at a risky PR suggest `/bp-review <pr>`; don't start it yourself.

**3. Recommend one action per finding:**
- **fix** — what to change, where, and which test.
- **keep** — why it is acceptable. A rare edge case that fails safely is a good reason.
- **separate issue** — only when it really doesn't fit. First try to plan it into this PR. Search open issues for a duplicate before proposing a new one.

**4. Show it and wait.** The PR's title, `changes_url`, one line on what it does, then a table: `#`, `file:line`, the problem in plain words, verdict, recommendation. Number the findings, so the user can answer "1 ok, 4 keep, 6 elaborate".

Under the table put **Needs your decision**: only the findings with a real choice (behaviour, spec change, scope, security against availability). For each: what happens to whom and when, without code names; the options with what each costs; the one you recommend. The user should not have to ask "elaborate".

End by asking whether to post everything as recommended, with exceptions by number. If the user questions one, look again and answer honestly: they may be right that nothing needs doing.

**5. Post** what was decided. Write `$SP/post-<pr>.json` with `head` = the `head_sha` you reviewed, then `$P post`. If the head moved, re-read what changed first.
- A reply is an **instruction to someone who has not seen this conversation**: the change, the files and functions, the tests, what must stay as it is. For a finding that needs design, write the whole plan, checked against the spec.
- **keep**, **refuted**, **already fixed**: reply with the reason and `"no_action": true`. That settles the thread, and the implementer skips it.
- **Outside the diff**: one `outside` body answering each of those findings.
- A new finding starts with `**[important]**` or `**[nit]**` and has a failure scenario and a recommendation.
- **separate issue**: give the user a ready title and body in the session; they decide who files it. In the thread, reply that it is out of this PR's scope, with `"no_action": true`.

### implement — not yours

The PR waits for the implementer. List what it waits for (replies, failed CI, conflict) and tell the user to run `/gh-implement-issues` in the implementer session. Start the watch with `--phase implement` and end the turn. When the fixes are pushed and answered, it wakes this session and you go on with `recheck`.

If a fix touches a file auto mode protects (`config/prod.exs`), say so by file name: the user has to allow it in the implementer session, approval in a GitHub comment doesn't count there.

### recheck — verify in the code

"Fixed in …" is a claim too. Re-read the PR at its new head; after a rebase the SHA in the reply may be gone, so check the code and not the commit. For each `recheck` thread, and each comment in `answered`:

- Is what the **owner's reply** asked for there, all of it, and reachable from the real call path?
- Would the new test fail without the fix? A `refute` that can never fail, or a race test without a race, doesn't count.
- Did the fix break something else, or leave the spec or docs behind?
- If the implementer did it differently, judge that on its merits. They may be right.

| Result | Do |
|---|---|
| **done** | `$P verify`, saying in one line what was checked |
| **partly / not done** | leave it open; draft a reply with exactly what is missing |
| **new problem from the fix** | draft a new inline comment; say if it blocks the merge |

Report a table: finding → what was done → test → result. Include CI, and say if you ran no tests. `verify` comments need no OK; new replies and comments do, as in triage. After those the PR waits for the implementer again: do the `implement` section.

If the same thread fails twice, stop looping: show the user both attempts and ask.

### owner — the user's own review

First `$P resolve <pr>`: the user gets the PR with every solved thread resolved. It must report nothing under `unsettled`; otherwise the PR isn't ready for them.

Then give the full URL on its own line (`changes_url`), then:
- what the PR does, in one or two lines;
- where to look: the 2–4 places that carry the risk or a decision made above;
- CI, conflicts, and which PR has to merge before it.

Then start the watch with `--phase owner` and end the turn. While the user reads:
- They ask about the code → answer from the PR's version, briefly.
- They want something changed → draft a comment and post it after their OK. The PR goes back to `implement`.
- They commented on GitHub themselves → the watch wakes you and `status` shows it as `implement`. Run `$P resolve <pr>`, which reopens a resolved thread they wrote in. A question among those comments is for you: answer it here first.

### Mark to merge

Only when the user says so for this PR ("ok", "mark it", "to merge"). A clean recheck is not consent.

`$P clear <pr>`. If it refuses, report why and don't work around it. If the repo has no `to_merge` label, say so; never create labels.

Don't merge. The next `/gh-implement-issues` run merges cleared PRs bottom-up. Name any lower PR in the stack, or PR in another repo, that must go first.

## Watch

One watch per PR, started as the last thing in the turn, after everything is posted:

`$P wait <pr> --phase <implement|owner> --repo <repo>` with Bash `run_in_background: true`. It exits when there is something to do, and that wakes the session. Don't poll, `sleep` or read its output meanwhile. Tell the user in one line what is being watched, and that it lasts as long as this session stays open.

**When it wakes you:** run `$P status <pr>` afresh and do the section for the phase it shows, starting with one line on what happened ("#1080: fixes are pushed, rechecking").

| `why` | Do |
|---|---|
| phase changed | that phase's section |
| new owner comment | a question → answer it here; otherwise note it. Watch again with the current phase |
| merged or closed | say so, end the run |
| exit with an error | show it, start the watch once more; if it fails again, tell the user |

- **A wake-up is not the user speaking.** It gives no consent: findings, new replies and `to_merge` still wait for their word. Show the table and end the turn, without a watch, while a decision is pending.
- **Before you post or label anything on a watched PR, stop the watch** (`TaskStop` with its task id), or your own comment wakes you. Start a new one afterwards if the PR still waits.
- Only this run's PR is watched. When it is cleared, merged or closed, or the user stops or moves to another PR, stop the watch.

## End of a run

The run ends when the PR is `cleared`, merged or closed, or the user stops it. Finish with the PR's URL, its phase now, and the one thing needed next: from the user, or from the implementer. When a turn ends with a watch running, give the same, plus what is watched. Add one line naming the next PR that needs a reviewer, for the next run.
