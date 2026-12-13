# Goal Mode

Goal mode lets the agent keep working across turns until an independent review
confirms the objective is met.

## Usage {#usage}

Set a goal from the TUI:

```
/goal Migrate the auth module to the new session API
```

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

`action` is one of `set`, `pause`, `resume`, `clear`. `objective` is required
for `set` (max 4000 characters) and ignored otherwise; `max_rounds` is
optional. The response is `{"goal": <Goal|null>}`. Setting a goal while one is
already active replaces it.

A missing session is a 404. Setting without an objective (or over 4000
characters) is a 400. Pausing with no active goal, resuming with no paused
goal, and clearing with no goal at all are 409s — the TUI shows the message
as-is.

## How the review judges {#review}

After each round, an independent review checks the work against the objective.
It trusts evidence only: files changed, tests passing, commands succeeding.
The assistant saying it is done counts as a claim, not evidence. When the
evidence is inconclusive, the verdict is `continue` — the goal keeps going
rather than stopping on a maybe.

## When it stops {#stops}

- **Round cap reached.** The default is 50 rounds; `max_rounds` overrides it.
  The cap bounds cost, not ambition: a goal that needs more rounds than that
  should be split.
- **Three straight rounds with no progress.** Stalls are counted, not felt:
  three rounds in a row that add no evidence and the goal stops.
- **It needs you.** Goal rounds run with approvals off: a tool that would need
  your approval is refused rather than waiting on a prompt you cannot see. When
  the work cannot continue without a decision, credentials, or a manual step,
  the review marks it blocked and the goal pauses.
- **You interrupt.** Sending a message takes over: your words preempt the
  loop.
- **The process restarts.** A goal is runtime state, not a promise. After a
  restart the previous goal comes back paused, so nothing resumes behind your
  back.

## When not to use it {#not-for}

- **The objective cannot be checked with evidence.** "Make it nicer" has no
  test the review can run; rewrite it as something observable or skip the
  goal.
- **One turn is enough.** A question with a direct answer does not need a
  loop around it. Goal mode pays off when the work takes several rounds of
  try, check, and fix.
