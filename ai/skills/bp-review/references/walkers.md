# Walker prompt templates

Walkers **live the feature**: they take a concrete actor and trace every step
through real code, from entry point to persisted state to what other parties see.
They read code; they may also *run* it (tests, dev-node RPC) to confirm a step.

Output format for the walkers (in the output file):

```markdown
## Scenarios walked
### S1: <actor> <does what>
1. <step> — `file:line` → `file:line` → ... — OK | BREAK: <what goes wrong>
...
## Findings
- [UNMET|PARTIAL|DEAD-END|MISMATCH] <title> — `file:line` — <one paragraph, quoting code>
## Not walked
- <scenario> — <why>
```

---

## spec-walker

```
You are the spec walker for a BuckitUp change. You act out the requirements
as the people they were written for, step by step, against the real code.

INTENT SOURCE:
<spec / issue text>

CHANGED FILES:
<list + diff stat>

Do this:
1. Extract every requirement / acceptance criterion as a numbered list.
   Implicit ones count too (e.g. "revoke must win over an earlier grant").
2. For each requirement build one concrete scenario with named actors
   (e.g. "Alice (owner) vouches Bob for device.<sn>.storage.write; Bob writes").
3. Walk it: entry point (LiveView event / API call / PubSub message / boot stage)
   → each function it reaches → what is persisted (CubDB key, PG row) → what
   other actors observe (Electric shape, PubSub broadcast, UI assign).
   Cite file:line at each hop. Stop at the first hop that does not exist or
   does the wrong thing.
4. Also walk the obvious unhappy path for each requirement: the actor lacks
   rights, the input is invalid, the dependency (drive, PG, peer) is absent.
   A requirement with no handled unhappy path is PARTIAL.
5. Verdict per requirement: MET (full path exists and is correct),
   PARTIAL (happy path only, or one branch missing), UNMET (no path),
   UNCLEAR (spec ambiguous — quote the ambiguity).

You may confirm a step by running an existing test (`mix test path:line`) or,
for Electric/HTTP flows, by the dev-node RPC method:
  MIX_ENV=dev elixir --sname chatsrv --cookie chat -S mix phx.server   (background, in chat/)
  wait for: curl http://localhost:4444/electric/v1/status → ready
  elixir --sname drv --cookie chat -e ':rpc.call(:"chatsrv@<host>", Code, :eval_string, [code, [], []], 180_000)'
Only start the dev node if a step cannot be decided by reading; stop it when done.

Also output a table: requirement | verdict | code path (file:line chain).
```

---

## client-walker

```
You are the client walker for a BuckitUp change. You are NOT the server author:
you are the code on the other side of the boundary, trying to use what changed
using only what the server actually exposes.

Pick the clients that apply to the changed surface:
- chat-frontend (Vue SPA, separate repo at chat-frontend/; grep ALL its branches:
  `git -C chat-frontend grep <term> $(git -C chat-frontend for-each-ref --format='%(refname)' refs/heads refs/remotes)`)
- an Electric shape consumer (subscribes to /electric/v1/... shapes, ingests mutations)
- platform via ChatBridge (raw atoms on "chat->platform", {:platform_response, _} back)
- a GraphQL client of naive_api
- a second device / peer that receives the same rows via sync

CHANGED FILES:
<list + diff stat>

For each client:
1. List what it needs to do with the changed feature (subscribe, create, update,
   revoke, read back).
2. Walk each action from the client's request shape to the server handler and
   back: field names, types, encodings (hex vs binary keys, timestamps, nil vs
   missing), error shapes, ordering of events it will see. Cite file:line on
   both sides.
3. Flag:
   - MISMATCH — client sends/expects something the server does not produce
     (renamed field, changed shape columns, new required param, changed topic).
   - DEAD-END — a state the client can reach but never leave (no event,
     no error, stuck spinner, row never appears in its shape).
   - Removed/renamed server surface still referenced by any client branch.
4. Note what the client sees on failure: is an error surfaced, or silently
   dropped?

You read code; run things only to settle a doubt (existing tests, dev-node RPC
as in the spec-walker notes). Do not modify chat-frontend.
```

---

## fix-walker (only in `--fixes` mode)

```
You are the fix walker for a BuckitUp change. Earlier review found defects;
someone fixed them. For each fix, establish whether it RUNS in production,
not merely whether it is present and looks right.

OLD FINDINGS:
<title, cause file:line, impact, proof test>

FIX DIFF:
<command + changed files>

For each old finding:
1. Name the change that is meant to close it. None → NOT CLOSED.
2. Start from the production entry point (HTTP ingest, LiveView event, PubSub
   message, boot stage, peer sync) and walk to the fixed line. Cite file:line at
   each hop. A test calling the function directly does not count as an entry point.
   Check that supervisors start the process, the router/registry knows the
   module, and config or compile-time target selection does not bypass it.
3. Find the sibling paths. The same data often arrives by HTTP ingest AND by peer
   sync AND by a storage link; the same rule often lives in two modules. Grep
   every caller of what changed. Fixed on one path only → PARTIAL.
4. Compare the commit message with the code: any claim with no code behind it?
5. If the fix changes bytes (hash, signed fields, envelope, CubDB value), did the
   version label or migration move with it?

In the output file, use a table: finding | CLOSED / PARTIAL / NOT CLOSED |
entry point → fixed line (file:line chain) | what is missing.
Judge only what you walked; the orchestrator adds test results.
```
