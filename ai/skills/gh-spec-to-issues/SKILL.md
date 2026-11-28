---
description: Split a spec into GitHub issues with a dependency tree. Takes a spec (file path, URL, or inline) and creates issues with dependency labels and cross-references. Detects the GitHub repo from git remotes.
allowed-tools: Bash, Read, Write, Edit, WebFetch, WebSearch, Agent, AskUserQuestion
---

# Spec → Issues

Decompose a spec into GitHub issues with a dependency tree. Each issue becomes one PR later (via `/gh-implement-issues`).

## Repo detection

Derive the GitHub `OWNER/REPO` from the current working directory's git remote:

```bash
gh repo view --json nameWithOwner --jq '.nameWithOwner'
```

Store as `ISSUES_REPO` — used in all `gh` commands below.

If the project is a monorepo with sub-directories that have their own git remotes, detect each and note which sub-repos exist. Issues are created in `ISSUES_REPO` by default; the user can override if issues should go elsewhere.

## Input

The user provides a spec as one of:
- A file path (e.g., `incoming/feature-x.md`)
- A URL
- Inline text in the conversation
- A reference to a document already discussed

If ambiguous, ask which spec to use.

## Procedure

### 1. Understand the spec

Read the full spec. Identify:
- The goal / user-facing outcome
- Distinct functional pieces
- Technical constraints or risks
- Which parts of the project are affected (sub-projects, directories, modules)

**Ground the spec in the code.** For each affected area, locate the actual modules, functions, and files before decomposing:
- If `graphify-out/graph.json` exists, run `graphify query "<area or concept>"` (and `graphify path "<A>" "<B>"` for cross-area links) first
- Then read the key modules it points to — enough to know what exists, what must change, and what depends on it

While exploring, also collect **what can be leveraged**: existing functions, helpers, behaviours, schemas, components, test fixtures, libraries already in deps, and established patterns (a similar feature implemented elsewhere to mirror). These feed each ticket's **Technical notes**.

Every ticket's **Scope** must name concrete modules/functions/files found this way, not abstract components. Hidden coupling discovered here (shared schemas, sync endpoints consumed by other repos, cross-project calls) becomes explicit dependencies in step 3.

### 2. Decompose into tickets

Split the spec into the **smallest independently-deliverable** units that:
- Can be implemented and reviewed in isolation
- Have a clear "done" definition
- Map to one PR each

**Splitting heuristics:**
- One module/component = one ticket (unless trivially small)
- Schema/migration changes separate from feature code that uses them
- Backend vs. frontend when they can land independently
- Test infrastructure (helpers, fixtures) separate if reused by multiple tickets
- Refactoring prerequisites separate from the feature that needs them

**Each ticket gets:**
- A concise title (`[subproject] action: subject` — e.g., `[api] add: token expiry field`). Use `[subproject]` prefix when the project has distinct sub-projects; omit for single-repo projects.
- A body with:
  - **Context**: one sentence linking back to the spec/goal
  - **Scope**: what to implement (be specific — modules, functions, files)
  - **Technical notes**: what to leverage to achieve the goal — existing modules/functions to call or extend (`Module.fun/arity` with file path), patterns or prior implementations to mirror, libraries already in deps, test helpers/fixtures to reuse, and gotchas found in the code (invariants, coupling, ordering constraints). Each note says *what* to use and *why/how* it helps. No speculative code — point to what exists.
  - **Acceptance criteria**: concrete checkable items
  - **Out of scope**: what NOT to do (prevents scope creep)
  - **Depends on**: `#<issue-number>` references (added after creation, see step 3)

### 3. Build the dependency tree

Classify each ticket's relationship to others:

- **Independent** — can start immediately, no prerequisites
- **Depends on X** — needs X merged first (schema before feature, lib before consumer)

Arrange into layers:
```
Layer 0 (no deps):  #10, #11, #12     ← can all start in parallel
Layer 1 (deps L0):  #13 → #10, #14 → #11
Layer 2 (deps L1):  #15 → #13, #14
```

### 4. Create diagrams

For each ticket (and for the overall plan), create diagrams that show **what changes and how it connects**. GitHub renders Mermaid natively in issue bodies.

**What to diagram (pick what fits each ticket):**
- **Data flow** — how data moves through new/modified modules
- **Schema changes** — new tables, fields, relations (ER diagram)
- **Component tree** — UI component hierarchy changes
- **Sequence** — interaction between processes, services, or user ↔ system
- **State machine** — if the ticket introduces state transitions
- **Before/after** — side-by-side showing what the change replaces

**Per-ticket**: include 1-2 diagrams in the issue body that make the scope visually unambiguous. Focus on the boundaries — what this ticket touches vs. what it doesn't.

**Overall plan**: include a dependency graph in the plan review (step 5) showing all tickets and their relationships.

Use Mermaid fenced blocks in issue bodies:
````markdown
```mermaid
graph TD
  A[Module] -->|has| B[new field]
  B --> C[validation check]
```
````

**Colors — must be readable in light and dark themes.** GitHub renders Mermaid in the viewer's theme (dark mode turns label text light gray), so a pale fill without a text color becomes unreadable. When highlighting nodes, use only this palette — saturated mid-tone fills with explicit white text — and attach classes inline with `:::` (not `class A,B new` lines, which can create phantom nodes):
```
classDef new     fill:#1a7f37,stroke:#116329,color:#ffffff
classDef changed fill:#9a6700,stroke:#7d4e00,color:#ffffff
classDef removed fill:#cf222e,stroke:#a40e26,color:#ffffff,stroke-dasharray:4 3
A[Module]:::new --> B[existing]
```
Never set `fill` without `color`; never use pale fills (`#d4f8d4`-like). Alternative that needs no text color: outline only, `stroke:#1a7f37,stroke-width:3px`. Unstyled nodes are fine — the theme handles them.

Keep diagrams compact — they clarify scope, not replace the text description.

### 5. Present the plan for review

Before creating any issues, present the decomposition to the user:

```markdown
## Spec: <title>

### Dependency graph
```mermaid
graph TD
  T1["#1 title"] --> T3["#3 title"]
  T2["#2 title"] --> T3
  T3 --> T5["#5 title"]
```

### Tickets (<count>)
1. **<title>** — <one-line scope> [independent]
   > diagram: <brief description of what the per-ticket diagram will show>
   > leverage: <key existing modules/patterns/helpers to build on>
2. **<title>** — <one-line scope> [depends on: 1]
   > diagram: <brief description>
   > leverage: <key existing modules/patterns/helpers>
...
```

Ask the user to confirm, adjust grouping, or re-split before proceeding.

### 6. Create issues on GitHub

Create in dependency order (Layer 0 first) so that `Depends on: #N` references are available for later layers.

```bash
gh issue create -R "$ISSUES_REPO" \
  --title "<title>" \
  --label "<labels>" \
  --body "$(cat <<'EOF'
## Context
<link to spec or one-sentence summary>

## Overview
```mermaid
<diagram showing what this ticket changes — data flow, schema, component tree, sequence, or before/after>
```

## Scope
<what to implement>

## Technical notes
- **Leverage** `<Module.fun/arity>` (`path/to/file.ex`) — <what it gives and how to use it here>
- **Mirror** <existing feature/pattern> in `path/to/file.ex` — <what to copy structurally>
- **Reuse** <test helper / fixture / dep library> — <for what>
- **Watch out**: <invariant, coupling, or ordering constraint found in the code>

## Acceptance criteria
- [ ] criterion 1
- [ ] criterion 2

## Out of scope
- <what not to do>

## Dependencies
Depends on: <none | #N, #M>
Blocked by: <none | list>
EOF
)"
```

**Labels to apply:**
- `spec:<spec-slug>` — groups all issues from this spec (create label if needed)
- `layer:0` / `layer:1` / `layer:2` — implementation order
- `ready` — for Layer 0 tickets (no blockers, awaiting user review)
- `blocked` — for tickets with unmerged dependencies
- Additional labels as appropriate for the project (e.g., sub-project names)

> **Note:** Do NOT add the `go` label. The user reviews each issue and adds `go` manually to approve it for implementation. `/gh-implement-issues` only picks up issues that have both `ready` and `go`.

### 7. Cross-reference

After all issues are created:
1. Update each issue's "Dependencies" section with actual issue numbers
2. Add `Blocked by #X` lines so they're visible in the issue list
3. Comment on each Layer 0 issue: `Ready to implement. Part of spec: <spec-name>`

### 8. Output summary

Print the final tree with issue numbers and links:

```
Spec: <name> — <N> issues created in <ISSUES_REPO>

Layer 0 (ready — add `go` label to approve for implementation):
  #101 [subproject] add: token expiry field
  #102 [subproject] add: expiry check in validation

Layer 1 (blocked):
  #103 [subproject] add: expiry UI in dialog → depends on #101
  #104 [subproject] add: expiry sync handling → depends on #101

Layer 2 (blocked):
  #105 [subproject] add: auto-renewal flow → depends on #103, #104
```

Remind the user: review each issue and add the `go` label when satisfied with scope and criteria.

## Notes

- Keep tickets focused. If explaining the scope takes more than a paragraph, the ticket is too big — split further.
- Prefer many small tickets over few large ones. Small PRs review faster.
- The user reviews this decomposition before issues are created. Don't rush to `gh issue create`.
- If the spec is vague on a point, flag it as a question in the plan rather than guessing.
