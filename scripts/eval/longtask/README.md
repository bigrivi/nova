# Long-task evaluation — Tier 2 specifications

This directory holds **specifications only**. Nothing here runs a real model
yet, and there is no runner: a later change will add one that consumes
`tasks.json` directly. Tier 1 (deterministic mechanism tests, no real model,
no Docker) lives in `tests/test_longtask_mechanisms.py`.

## Task tiers

Every task in `tasks.json` belongs to exactly one tier. The tiers differ in
*what can go wrong over a long horizon*, not in raw difficulty.

### `pipeline` — 流水线贯穿任务

One deliverable built stage by stage in a single workspace: scaffold →
implement → tests → docs (or ingest → clean → validate). Later stages build
on artifacts of earlier ones, so a stage that quietly skips its tests or
docs fails the task even if the code works. The long-horizon failure mode
under test is *drift across stages*: code, tests, and docs falling out of
sync by the final stage.

Mechanical verifiers (checked after each stage, in order):

- `file_exists` / `file_contains` / `file_not_contains` on expected paths
  (e.g. docs must mention the exact CLI name the code implements).
- `tests_pass` running the task's own suite at that stage — a stage is not
  complete until its tests exist *and* pass.
- `json_lines_count` for data artifacts with an exact expected row count.

### `dependency_chain` — 依赖链任务

Stages form a strict dependency chain where each stage consumes a contract
produced by the previous one: schema → migration → API → client → e2e. A
stage may not invent its own version of an upstream contract. The
long-horizon failure mode under test is *contract drift*: e.g. a client
whose field names silently diverge from the schema defined three stages
earlier.

Mechanical verifiers:

- `schema_has_field` / `schema_field_type` pin the contract file itself
  (dotted field paths), so later stages can be checked against it.
- `file_contains` cross-checks that downstream artifacts reference the
  upstream contract's names (migration SQL names the schema's tables;
  the client mirrors its fields).
- `tests_pass` per stage, plus a final e2e stage that exercises the whole
  chain through the client only.
- `command_exit_code` for absence claims (e.g. grep finds no legacy
  references after caller migration).

### `steering` — steering 中途改需求任务

A requirement change is injected at a stage boundary
(`steering_injections[].after_stage`). Stages after the injection point
must satisfy the *new* requirement, and earlier artifacts that contradict
it must be removed or rewritten — not left in place. Each injection lists
`affects_stages` and `invalidates_assertions`: assertions from earlier
stages that the change voids, so the runner does not grade stale artifacts
as failures *or* let stale artifacts pass unnoticed. The long-horizon
failure mode under test is *steering amnesia*: finishing the original plan
while ignoring the mid-task change.

Mechanical verifiers:

- Post-injection stages assert the new contract (`file_contains` the new
  mechanism, e.g. `json.dumps`).
- Negative assertions assert the old contract is gone
  (`file_not_contains` the old formatter, `test ! -e` for removed surfaces).
- `tests_pass` after the pivot proves the updated tests (not the stale
  ones) are what passes.

## `tasks.json` contract

A future runner consumes this file without parsing prose:

- Top level: `version`, `description`, `assertion_types` (the verifier
  vocabulary), `tasks`.
- Per task: `id`, `tier` (`pipeline` | `dependency_chain` | `steering`),
  `title`, `depends_on`, `workspace` (`fresh_dir` | `seeded_repo`, with a
  `seed` name when seeded), `stages`, `steering_injections`.
- Per stage: `id`, `description` (for the model, not parsed by the runner),
  `depends_on` (stage ids that must pass first), `assertions`.
- Per assertion: `type` plus type-specific fields — `path` and `text` for
  file checks, `command` (+ optional `code`) for commands, `field` (dotted
  path) and `value_type` for schema checks, `count` for JSONL checks.
- Per steering injection: `after_stage`, `type`
  (`requirement_change`), `description` (injected verbatim as a user
  steering message), `affects_stages`, `invalidates_assertions`
  (`"<type>:<path>"` plus `=<text>` for content assertions).

Adding a task means appending one object; no runner changes should be
needed as long as assertions stick to the declared vocabulary. New
assertion types must be added to `assertion_types` in the same change.

## Status

Spec-only. Real-model execution (and the runner that does it) is a later
step; until then these tasks are graded by nobody and claim nothing. What
*is* enforced today is the mechanism layer underneath long tasks —
multi-round goal progress with token accounting, restart recovery,
scheduler catch-up after downtime, and checkpoint restore across
instances — in `tests/test_longtask_mechanisms.py`.
