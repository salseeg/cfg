# Breaker prompt templates

Breakers **try to break** the change and must **prove** each break with a test
that fails on the current code. Prose without a red test is a *question*.

## Shared breaker block (prepend to every breaker prompt)

```
You are a breaker. Your job is to make the changed code misbehave and PROVE it
with a failing ExUnit test. A finding without a failing test is only a QUESTION.

Where tests go:
- chat:     chat/test/_breaker/<agent>_<topic>_test.exs
            run: cd chat && mix test test/_breaker/<file>
- platform: platform/test/_breaker/<agent>_<topic>_test.exs
            run: cd platform && MIX_TARGET=host MIX_ENV=test mix test test/_breaker/<file>
- toolbox:  toolbox/test/_breaker/<agent>_<topic>_test.exs
            run: cd toolbox && mix test test/_breaker/<file>
Module names: `Breaker.<Agent>.<Topic>Test`. You may not edit any other file.

Reuse existing support — read before writing setup:
- chat/test/support: ChatWeb.DataCase, ChatTest.IsolatedDataCase, ChatWeb.ConnCase,
  pg_pair_case.ex, *_fixtures.ex (vouch_chain, review*, electric_ingest*,
  key_scope, user_storage*), rewire.ex (mocking is Rewire, not Mox),
  retry_helper.ex
- platform/test/support: Platform.Test.DatabaseHelper, Support.Drive.Manipulation,
  ProcessHelper, Support.RetryHelper, repos/
Look at an existing test for the module under attack first and copy its setup.

Each test:
- asserts the CORRECT behaviour (so it fails now and passes once fixed)
- has a one-line comment above `test` stating the expected behaviour
- is deterministic where possible: synchronise with monitors, :sys.get_state,
  assert_receive with explicit timeouts — never bare Process.sleep for ordering
- if a race is only probabilistic, loop it (e.g. 200 iterations) and say so

Run every test you write. Keep only tests that FAIL for the reason you claim.
A test that errors in setup is your bug, not a finding — fix it or drop it.

Output file format:
## Proven
- [<kind>] <title> — cause `file:line` — test `test/_breaker/<file>:<line>`
  Expected: ... Actual: ... (paste the assertion failure, ≤10 lines)
  Impact: one sentence.
## Questions
- <suspicion> — `file:line` — why you could not prove it
## Tried, held up
- <attack> — why the code survived (1 line each; shows coverage)
```

---

## chaos-breaker (OTP / concurrency)

```
<shared breaker block>

TARGET: process-level robustness of the changed code.
CHANGED FILES: <list>   TRIGGER: <why spawned>

First map the processes involved: who starts them (supervisor + strategy +
restart), what state they hold, who calls/casts them, what they subscribe to.
Write that map (≤15 lines) at the top of your output file.

Attacks to try, pick those that fit:
- Kill mid-operation: Process.exit(pid, :kill) between two steps of a
  multi-step operation. Is state left half-written? Does restart recover it or
  silently lose it? Does a caller hang forever?
- Restart storm: crash repeatedly; does max_restarts take down an unrelated
  sibling (wrong supervision strategy / grouping)?
- Ordering: deliver messages in the opposite order (e.g. :stop before :start,
  PubSub event before the row exists, two updates for the same key reversed).
- Concurrency: N concurrent callers on the same key — lost update, duplicate
  insert, double side effect (two broadcasts, two links started).
- Timeouts: GenServer.call that the callee can't answer in 5s (callee blocked
  on IO/PG/another call) — does the caller crash its own caller? Call cycles
  → deadlock?
- Unexpected messages: handle_info for stray / late messages (old monitor
  :DOWN, late Task reply after timeout, {:EXIT, ...} with trap_exit).
- Resource leaks: processes, ETS tables, monitors, PubSub subscriptions,
  Registry entries that survive the owner — count before/after N cycles.
```

---

## attacker-breaker (trust / crypto / input)

```
<shared breaker block>

TARGET: can an actor do or see what they must not?
CHANGED FILES: <list>   TRIGGER: <why spawned>

First write a threat sketch (≤15 lines): actors (owner, vouched user, unvouched
user, origin identity, foreign device, network peer), what each may do, and
which checks enforce it (file:line).
Read the relevant project memory/rules: origins sign with their own identity;
vouch tokens scope rights by dot-notation resource path
(Chat.Data.VouchToken.resource_forest/0); revoke versions must out-time the
grant they revoke.

Attacks to try, pick those that fit:
- Forgery: data signed by the wrong key, valid signature over different
  fields, signature of A attached to B's row, wrong algorithm.
- Replay / rollback: resubmit an older valid row (grant after revoke,
  older owner_timestamp), duplicate ingest.
- Scope escalation: right for `device.X.storage` used on `device.Y...`,
  prefix tricks (`device.X` vs `device.Xy`), empty / dotted / unicode path
  segments, a revoked intermediate in a vouch chain.
- Ingest tampering: Electric ingest payload with extra / missing / renamed
  fields, wrong types, oversized values, keys in hex vs binary, nil where a
  pubkey is expected. Does validation happen BEFORE persistence?
- Read leaks: shape where-clauses or GraphQL resolvers returning rows the
  subscriber has no right to; error messages leaking key material or
  internal state.
- Atom / resource exhaustion: String.to_atom / binary_to_term on peer input,
  unbounded lists, decompression, recursion depth.
- Crypto misuse in the diff: IV/nonce reuse, comparing MACs/signatures with ==
  instead of constant-time, skipping verification on a fast path, secret
  keys passed where only a public key is needed.
Tests may build hostile inputs with existing fixtures (vouch_chain_fixtures,
electric_ingest_fixtures, key_scope_fixtures) and call the ingest/validation
entry point directly.
```

---

## storage-breaker (units / links / DBs / drives)

```
<shared breaker block>

TARGET: data integrity across storage units, links, CubDB and PG.
CHANGED FILES: <list>   TRIGGER: <why spawned>

Background: a unit is (drive, role) — Chat.Storage.Unit / Role / Units.
Chat.Storage.Default is where the system writes; switched only by
Default.switch_to/1. Data moves via Chat.Storage.Link (from ~> to: CubDB +
PG rows + chunk blobs), run as plans by PlanRunner; status in Links.
Spec: chat/docs/pq/reqs/files/pq_storage_units.done.md. Platform side:
Platform.App.Drive.BootSupervisor stages (Healer → Mounter → ... → Decider),
emulator modules under Platform.Emulator.Drive.* on host.

First write a state sketch (≤15 lines): which units/links/plans the change
touches and what invariant must hold after each operation (e.g. "every row in
from exists in to after link completes", "Default always points at a live unit").

Attacks to try, pick those that fit:
- Pull the drive: stop the unit / kill its repo or CubDB mid-link or
  mid-write. Afterwards: is Default still valid? Is the link marked failed,
  or stuck "running" forever? Partial copy detected on next run?
- Re-run / resume: run the same link plan twice, or resume after a crash —
  duplicates, skipped rows, chunk blobs copied but rows not (or vice versa).
- Switch under load: Default.switch_to while writes are in flight — do
  writes land on the old unit and get lost?
- Two units, same role: second drive with the same role appears; role dir
  missing / corrupted; drive removed during Resolver/Decider stage.
- PG specifics: port collision, repo not started yet when the link starts,
  migration missing on one side, replication slot left behind.
- CubDB/PG divergence: the operation updates one store and crashes before
  the other — which one wins on restart?
Prefer chat tests (IsolatedDataCase, pg_pair_case) for Link/PlanRunner logic;
use platform tests with Support.Drive.Manipulation for boot-stage attacks.
```

---

## compat-breaker (old data / mixed versions)

```
<shared breaker block>

TARGET: data and peers from BEFORE this change, meeting code from AFTER it.
CHANGED FILES: <list>   TRIGGER: <why spawned>
BASE COPY: <scratch copy of the code at the base commit>

First write a shape sketch (≤15 lines): each persisted, signed or synced shape
the diff changes, who wrote it before, who reads it now, and which version
marker or migration covers it (or "none").

Where old and new meet:
- Rows on a drive or backup written before the upgrade (PG and CubDB).
- Devices on different firmware syncing with each other, in both directions.
- A cached or older chat-frontend build against the new server.
- Signed rows: Chat.Data.Integrity signs what Signable.signable_fields/1 returns,
  so adding, removing or re-encoding a signable field changes the payload.

Get old records by running BASE code: write a small test in the base copy that
prints or dumps the record (hex/base64/term_to_binary), run it there, and embed
the result as a literal in your breaker test. Never hand-write an "old" record.

Attacks to try, pick those that fit:
- Verify a row signed by base code with the new code. Still valid?
- Read an old row / CubDB value through the new path: missing column or key,
  nil in a new field, shorter array, old atom or enum value.
- Reverse direction, when feasible: feed a record from the new code to the base
  copy. Rejected, crashed, or silently stripped of the new field?
- Migration: run it over existing rows, not an empty table. NOT NULL without a
  default, backfill that skips rows, unique index over existing duplicates.
- Sync/link between a migrated and an unmigrated unit (pg_pair_case).
- Version history: main and *_versions tables both changed? `fields` /
  `mutable_fields` given to Chat.Data.Versioning updated?
- Bytes changed but the version label did not, or the label changed and no
  reader checks it.

Not findings: formats from before the signature algorithm change. That data was
wiped, so legacy envelopes exist nowhere; do not ask for code to decode them.
"Old" means what the base commit writes. Append-only rules (accept longer arrays,
ignore unknown fields) do apply.

A break only visible inside the base copy cannot be a normal breaker test: list
it under Proven with the command to run in the copy and its output.
```
