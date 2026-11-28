---
name: test-writing
description: Rules for writing readable, maintainable Elixir tests — test-case size, assertions, helper placement, the helper escalation ladder (where shared test code lives), and the ladder for keeping every test file under the 300-line limit. Use whenever writing, refactoring or splitting *_test.exs files or test/support modules, or when `make check` / `too_long` flags a test file.
---

# Readability rules

1. A test case is up to 30–40 lines and readable by humans. If it grows past that, extract setup into helpers.
2. Simple beats clever. Use language constructs (`setup`, `describe`, pattern matching, `for` over genuinely same-shaped cases) before abstractions.
3. Extract repeated code into helper functions.
4. Helper names are descriptive — they read like sentences at the call site (`insert_vouched_user(ctx)`, `review_with_password(origin, "pw")`).
5. Keep **all** `assert`/`refute` calls in the test body, so a reader sees what is checked and a failure points at the test. Helpers do setup, getting, or comparison — never the assertion itself:
   - Helper returns a value → test asserts on it: `review = insert_review!(origin); assert review.status == :active`.
   - Helper does matching → return a boolean via `match?/2` and assert at the call site: `assert forbidden?(conn)`.
   - Bang helpers (`!`) may pattern-match internally and crash loudly, but every check the test cares about still has a visible `assert`/`refute`.
6. Keep comments minimal — Elixir code is mostly self-explanatory. Prefer descriptive names and language constructs over comments. Acceptable: section separators (`# Helpers`) and short notes capturing something non-obvious (a race, an off-by-one, a structural constraint) for a future reader or LLM. Where a construct fits (`@doc` / `@moduledoc`), use it instead of a comment.

# 300-line limit

Every file under `test/` — `*_test.exs` **and** `test/support/*.ex` — stays under 300 lines (`make check` runs `too_long` over them). Meet the limit by moving code to the right home, never by compressing it: the *No Compressing to Fit* rules of the **elixir-module** skill apply to tests too (no dropping `@moduledoc`, merging lines, one-lining `do` blocks, inlining named helpers, removing blank lines).

# Helper placement

Before writing a helper, check `test/support/` and sibling tests (`ls test/support`, grep the name/domain) — reuse what exists, and if it will be reused, put it in its right home from the start.

Inside a test file:
- Used by one test → private function right after that test.
- Used across a `describe` block → at the end of that `describe`.
- Used across the whole file → at the end of the file.
- Used across multiple files → climb the ladder below.

## Helper escalation ladder

| Duplication | Home | Example |
|---|---|---|
| Shared by split siblings or 2+ test files, **builds/inserts data** | `test/support/<domain>_fixtures.ex` → `Chat.Test.<Domain>Fixtures` | `review_fixtures.ex`, `review_bot_fixtures.ex`, `review_gate_fixtures.ex` |
| Shared by 2+ test files, **flows/setup** (sessions, trust mode, conn requests, waits) | `test/support/<domain>_helpers.ex` → `Chat.Test.<Domain>Helpers` | `read_gate_helpers.ex` |
| LiveView driving shared across LV tests | `ChatWeb.LiveTestHelpers` — or a new `live_test_helpers/<area>.ex` sibling; never grow the module past the limit | `live_test_helpers.ex` |
| Replacement module for Rewire | `test/support/mocks/<area>/<name>_mock.ex` | `mocks/network_synchronisation/electric/peer_sync_mock.ex` |
| Generic, domain-free (retry, random data, utils) | existing generic modules | `retry_helper.ex`, `fake_data.ex`, `utils/utils.ex` |
| Setup **every** test of a kind needs (sandbox, DB, conn) | case module | `ChatWeb.DataCase`, `ChatWeb.ConnCase`, `ChatTest.IsolatedDataCase`, `Chat.Test.PgPairCase` |
| Large payloads, test vectors, binary files | data file read by path | `test/fixtures/pq_conformance_vectors.json`, `test/support/fixtures/files/` |

Rules for the shared homes:
- Import explicitly in the test, with `only:` when you need a few functions: `import Chat.Test.ReviewFixtures, only: [insert_user_card: 1]`. Don't push domain helpers into case modules — case modules hold only what every test of that kind needs.
- Support modules obey the 300-line limit too. When one grows, split it by subdomain into sibling modules (`review_fixtures` → `review_bot_fixtures` / `review_gate_fixtures`), not by compressing.
- Mock with Rewire, not Mox/Hammox. In chat use `import Support.Rewire` (drop-in for `import Rewire` with collision-free module names).
- Other projects follow the same shape: platform uses `Platform.Test.*` under `platform/test/support/` (`database_helper.ex`, `process_helper.ex`, `drive/`, `mocks/`). Toolbox has no `test/support/` yet — add it (and `elixirc_paths(:test)`) the first time a helper is shared between files.

# Splitting a test file over the limit

Try each step in order; stop as soon as every file is under 300 lines.

1. **Lift duplication within the file** — repeated setup across tests/describes → `setup` blocks or named setup functions (`setup [:create_origin, :create_reviewer]`); repeated arrange/act code → file-level helpers.
2. **Move shared helpers out** — helpers that sibling files also need (or duplicate) climb the helper ladder. Often this alone is enough.
3. **Split by aspect into sibling files** — one file per `describe` group / concern, next to the original, named `<subject>_<aspect>_test.exs` with module `<Subject><Aspect>Test` (e.g. `electric_controller_review_test.exs`, `electric_controller_write_gate_test.exs`, `electric_controller_candidate_ingest_test.exs`). Each sibling stands alone: own `use` case, own `setup`, own `async:` choice. Keep the original `<subject>_test.exs` for the core behaviour.
4. **Siblings share setup** → that setup moves to a `<domain>_fixtures.ex` / `<domain>_helpers.ex` support module (step 2 of the ladder), not copied into each sibling.

Never split one test case across files or move assertions into support modules to get under the limit.

# Anti-patterns

- Duplicating setup across `describe` blocks or split siblings instead of lifting it.
- Reimplementing something already in `test/support/`.
- Creating a new `*_fixtures.ex` / `*_helpers.ex` for a one-file helper — keep it private first.
- Growing a support module past the limit instead of splitting it by subdomain.
- Asserting inside helpers.
