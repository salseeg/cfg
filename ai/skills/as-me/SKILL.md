---
name: as-me
description: Review and improve changed Elixir files to match the user's coding style. Use when the user says "as me", "review as me", "fix as me", "clean up like I would", or wants changed files checked against their personal Elixir conventions. Accepts optional paths or a git range. Runs test-writing rules on *_test.exs files and Elixir code style (elixir, elixir-functions, elixir-module) on *.ex files.
argument-hint: "[paths | git range]"
---

# As-Me: Apply Personal Code Style to Changes

Bring changed Elixir code to the user's conventions. Style only: behaviour stays the same. The rules live in the skills listed under *Rules*; this file only says what to check, how to split the work and how to verify it.

## 1. Select files

- **Paths given** → those files. Their scope is their diff against the base; a file with no diff is in scope whole.
- **Git range given** → files changed in that range.
- **Nothing given** → everything the current branch changes: committed, staged, unstaged and untracked. In a monorepo, run this in each sub-project that is its own git repo:

```bash
cd "$(git rev-parse --show-toplevel)"
base=$(git merge-base origin/HEAD HEAD)   # stacked branch: use the parent branch instead of origin/HEAD
{
  git diff -M --name-status --diff-filter=ACMR "$base" | awk -F'\t' '$1 != "R100" {print $NF}'
  git ls-files --others --exclude-standard
} | grep -E '(\.ex|_test\.exs)$' | sort -u
```

`R100` is a pure rename: moved code is not changed code, leave it alone.

| File | Rules |
|---|---|
| `*_test.exs` | me-test-writing |
| `*.ex` (including `test/support/`) | elixir, elixir-functions, elixir-module |
| other `*.exs` (`mix.exs`, config, `.formatter.exs`, `test_helper.exs`, migrations) | skip |

No files left → say so and stop.

## 2. Scope of edits

- Edit only functions, tests and module-level parts that the diff touches (`git diff -M "$base" -- <file>`). A new or untracked file is in scope whole.
- Violations in untouched code are reported, not fixed.
- No behaviour changes: same return values, errors, side effects and public API. If a rule can only be met by changing behaviour, report it.
- Code that already follows the rules stays as it is. No edits for the sake of editing.

**When rules conflict:** the skills below win, then the project's `STYLE.md`, then the surrounding code. A project's `CLAUDE.md` may override the skills explicitly (e.g. the line limit).

## 3. Apply

Before the first edit, copy the selected files to a temporary directory, keeping their relative paths. They may hold uncommitted work, so git cannot restore them.

**Up to 5 files, or no Agent tool (fork, subagent) → inline.** Read the needed skills once, then go file by file: read, check against the full rules, edit. Don't load all files up front, and don't approximate the rules from memory.

**More than 5 files → subagents, at most 5 in parallel.** Group files by namespace, keeping a module and its test together. Each prompt contains:

- its file list, and the base or range to diff against
- the paths of the skill files for its file types and of the project's `STYLE.md`, to be read first
- section 2 of this file, verbatim
- "Edit only the files in your list. Don't create, move or delete files, and don't run mix. Return cross-file changes as proposals."
- the report format from section 5

**Cross-file changes** are splitting a module, moving a helper to `test/support/`, or renaming something used in other files. Subagents only propose them. After all subagents finish, the main agent merges duplicate proposals and applies them one at a time, updating every caller. Apply only those the diff calls for; report the rest.

## 4. Verify

In each affected project, using its own commands from `CLAUDE.md` (e.g. platform needs `MIX_TARGET=host`):

1. `mix format` on the edited files only
2. `mix compile --warnings-as-errors`
3. `mix credo --strict` on the edited files, if the project has credo
4. the edited test files, plus the tests of the edited modules

If something fails, check whether it also failed before the pass. Caused by the pass → fix it, or undo that edit using the copy from step 3; never `git checkout` / `git restore`, which would drop the user's uncommitted work. Not caused by the pass → leave it and report it. A check that cannot run is reported as not run.

Don't stage or commit.

## 5. Report

- **Changed:** `file:line` — rule — what changed
- **Noticed, not changed:** `file:line` — rule — why it was left (untouched code, behaviour change, cross-file)
- **Checks:** result of each check, and whether the pass ran inline or with subagents

## Rules

Always read the current files; don't restate their rules in prompts.

- **me-test-writing**: `~/.claude/skills/me-test-writing/SKILL.md`
- **elixir**: `~/.claude/skills/elixir/SKILL.md`
- **elixir-functions**: `~/.claude/skills/elixir-functions/SKILL.md` (finish with its *Review checklist*)
- **elixir-module**: `~/.claude/skills/elixir-module/SKILL.md`
