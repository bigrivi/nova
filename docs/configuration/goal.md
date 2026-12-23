# Goal Mode

Goal mode lets the agent keep working across turns until an independent review
confirms the objective is met.

## Usage {#usage}

Set a goal from the TUI:

```
/goal Migrate the auth module to the new session API
```

`/goal <objective>` sends your text as an ordinary chat message: it opens
(or reuses) the draft session like any other message and runs as a normal
user turn. The server stores the text as the session's active goal before the
turn runs, so the reviewer guidance is in context from the first round. The
goal itself is just this turn's stop condition: at the end of the round the
review below either stops or asks for another round.

While a goal is active the status bar shows a compact badge (`goal 3/50`).
Other forms:

- `/goal` — show the current goal: status, rounds used of the cap, and why.
- `/goal pause` — stop pursuing it for now; the badge reads `goal paused`.
- `/goal resume` — pick a paused goal back up.
- `/goal clear` — drop the goal entirely.

The same operations exist over HTTP, for scripts and for the other surfaces:

```bash
# Read
curl http://127.0.0.1:51789/api/sessions/<id>/goal

# Set / pause / resume / clear
curl -X POST http://127.0.0.1:51789/api/sessions/<id>/goal \
  -H 'Content-Type: application/json' \
  -d '{"action": "set", "objective": "Migrate the auth module", "max_rounds": 50}'
```

`action` is one of `set`, `pause`, `resume`, `clear`, `gate_add`,
`gate_remove`, `gate_clear`, `wait`, `unwait`. `objective` is required
for `set` (max 4000 characters) and ignored otherwise; `set` also accepts
`token_budget` (positive integer, null for unlimited), `gates` (a list of
shell commands, see below), and `contract` (an object with the five contract
fields, see below; unknown fields are a 400). At most 10 gates, each at most
2000 characters. The response is `{"goal": <Goal|null>}`. Setting a goal
while one is already active replaces it.

When `config.json` sets a `goals.max_token_budget` ceiling, a missing
`token_budget` becomes the ceiling and a larger request is clamped down
to it.

Gate and wait actions share the same endpoint:

```bash
curl -X POST http://127.0.0.1:51789/api/sessions/<id>/goal \
  -H 'Content-Type: application/json' \
  -d '{"action": "gate_add", "gate": "pytest -q"}'

# gate_remove needs {"action": "gate_remove", "gate_index": 0}; gate_clear
# needs {"action": "gate_clear"}. Wait on a process, a duration, or lift it:
# {"action": "wait", "wait_pid": 12345}
# {"action": "wait", "wait_seconds": 600}
# {"action": "unwait"}
```

`wait` needs an active goal (409 otherwise) plus a pid or a duration
(400 when neither is given); a pid that is already gone is a 400.
`gate_add` and `gate_clear` need a goal set, `gate_remove` with a bad
index is a 409, and `unwait` with no barrier in place is a 409.

`set` only stores the goal and arms the loop; it starts no turn by itself.
To start working, send a normal chat message — a client asking for a goal
turn posts `POST /api/chat/stream` with the objective as `message` and
`metadata: {"goal": true}`, which stores and arms exactly like `set` and then
runs the turn. `resume` stores the resumed state and starts one continuation
turn; `pause` and `clear` stop the loop.

A missing session is a 404. Setting without an objective (or over 4000
characters) is a 400. Pausing with no active goal, resuming with no paused
goal, and clearing with no goal at all are 409s — the TUI shows the message
as-is.

## Status and budgets {#status}

A goal is in one of six states: `active`, `paused`, `complete`, `blocked`,
`usage_limited`, or `budget_limited`. `resume` works from `paused`,
`blocked`, `budget_limited`, and `usage_limited`; resuming any other state
is a 409. A manual resume resets the spend — rounds restart at 1 and
`tokens_used` goes back to zero — while an automatic resume after a
cleared blocker keeps both (see below).

Spend is tallied per round as non-cached input plus output: cached prompt
tokens are subtracted, everything else counts. The round that crosses
`token_budget` parks the goal as `budget_limited`.

## How the review judges {#review}

After each round, an independent review checks the work against the objective.
It trusts evidence only: files changed, tests passing, commands succeeding.
The assistant saying it is done counts as a claim, not evidence. When the
evidence is inconclusive, the verdict is `continue` — the goal keeps going
rather than stopping on a maybe. This review is the goal's stop condition:
every ordinary turn on the session ends with it while the goal stays active,
and `done` stops the loop.

The reviewer runs on its own route when configured. In `config.json`:

```json
{ "goals": { "judge_provider": "magpie", "judge_model": "auto/glm-5.3-flash", "max_token_budget": 200000 } }
```

Empty `judge_provider`/`judge_model` keeps the session's own model.
`max_token_budget: 0` means unlimited; above zero it caps every goal
budget (a missing budget becomes the cap, a larger request is clamped).

Reviewer failures are counted separately from stalls: three straight
unparsable verdicts pause the goal, and five straight transport failures —
or a single quota/429 refusal — park it as `usage_limited`.

## Gates {#gates}

Each gate is a shell command, run in the session's workspace directory
before the reviewer is consulted. A passing gate costs no reviewer call;
a failing gate skips the review for that round, and its exit code plus the
tail of its output (capped at 3000 characters) become the next round's
prompt.

Gates use a 300-second timeout and 3 retries. A pass clears the attempt
count; the attempt that reaches the retry limit pauses the goal and names
the command in the reason, so the fix starts at the failing check. A manual
`resume` also resets every gate's attempt count.

## Completion contract {#contract}

A contract names the finish line in five optional fields — `outcome`,
`verification`, `constraints`, `boundaries`, `stop_when` — and travels
with the goal into both the reviewer and the continuation prompts. While a
contract is present, `done` requires the `verification` criterion to hold
with concrete evidence, and a violated constraint means not done.

Two ways to attach one. Over HTTP, pass it on `set`:

```bash
curl -X POST http://127.0.0.1:51789/api/sessions/<id>/goal \
  -H 'Content-Type: application/json' \
  -d '{"action": "set", "objective": "Migrate the auth module",
       "contract": {"verification": "pytest -q passes"}}'
```

Or write `label: value` lines inside the goal message itself:

```
Migrate the auth module
verification: pytest -q passes
scope: src/auth only
```

`verify` and `verified by` also mean `verification`; `preserve` means
`constraints`; `scope` means `boundaries`; `stop when` and `blocked` mean
`stop_when`. Matching is case-insensitive. A matching line is stripped out
of the objective — what remains is the headline goal — while any other
`word: ...` line stays part of the objective.

## Blockers, waits, and recovery {#recovery}

- **It needs you.** The reviewer answers `needs_user` only for a blocker
  that only you can clear: a decision, credentials, or a manual step. The
  goal parks as `blocked`, and the loop schedules verification rounds
  after about 2, 5, and 10 minutes. Each check only probes the blocker and
  its tokens count toward the budget. If a check shows the blocker gone,
  the goal resumes automatically, keeping its rounds and spend; after three
  misses it stays `blocked` for you to `resume` by hand. A reply you send
  while the goal is blocked also counts: your message is shown to the
  reviewer, and if the blocker is cleared the goal resumes with its rounds
  and spend kept. A plain `blocked` verdict parks with no automatic
  rechecks.
- **Waiting.** `wait` parks the goal behind a process (`wait_pid`), another
  session's background work (reviewer verdicts only), or a timer
  (`wait_seconds`). The barrier lifts when the process exits, the session
  goes idle, or the timer fires, and the loop continues on its own.
  Process/session barriers expire after 30 minutes and pause the goal
  instead of waiting forever. A reviewer `wait` that names no process, no
  session, and no duration is not parked at all — it pauses the goal with a
  note instead. `unwait` lifts the barrier early and resumes immediately.
- **Approvals need a watcher.** Continuation rounds run unattended: a tool
  that needs approval pops the dialog while someone is watching, but an
  approval nobody answers is refused — after 60 seconds with nobody
  watching (180 seconds even with someone watching). A refused tool can
  stall the goal into `blocked` or `paused`. Work that needs your call:
  stay nearby, or do it yourself first and `resume` after.

## When it stops {#stops}

- **Round cap reached.** The default is 50 rounds; `max_rounds` overrides it.
  The cap bounds cost, not ambition: a goal that needs more rounds than that
  should be split.
- **Three straight rounds with no progress.** Stalls are counted, not felt:
  the same verdict reason repeating, or rounds running with no real tool
  calls (bookkeeping tools don't count), three in a row — and the goal
  pauses as not making progress.
- **Token budget crossed.** The cap is checked before every continuation —
  a reviewer `continue`, a failed gate, or an unreachable reviewer — so a
  looping failure cannot bypass it. The round whose spend passes
  `token_budget` parks the goal as `budget_limited`; `resume` resets the
  spend and tries again.
- **A gate exhausted its retries.** Three straight failures of one gate
  pause the goal and name the command, so the fix starts at the failing
  check.
- **The reviewer is unreachable.** Three straight unparsable verdicts
  pause the goal; five straight transport failures, or a quota refusal,
  park it as `usage_limited`.
- **A wait ran out.** A process/session barrier older than 30 minutes
  pauses the goal instead of waiting forever.
- **It needs you.** A step only you can take parks the goal as `blocked`;
  `needs_user` verdicts additionally get the automatic 2/5/10-minute
  rechecks above.
- **You interrupt.** Sending a message takes over: your words preempt the
  loop.
- **The process restarts.** A goal is runtime state, not a promise. After a
  restart every still-active goal comes back paused with a note, and needs
  a manual resume — nothing resumes behind your back.

## When not to use it {#not-for}

- **The objective cannot be checked with evidence.** "Make it nicer" has no
  test the review can run; rewrite it as something observable or skip the
  goal.
- **One turn is enough.** A question with a direct answer does not need a
  loop around it. Goal mode pays off when the work takes several rounds of
  try, check, and fix.
- **You just want it checked periodically.** For timer-driven polling (CI,
  a queue, an inbox) with no judge-verified finish line, use
  [`/loop`](loop.md) instead.
