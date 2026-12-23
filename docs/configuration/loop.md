# Loops

A loop is a timer-driven, repeating prompt inside one session. Each wake-up
runs a real agent turn in that session — a headless turn against the same
session history — so its output streams into the conversation like any other
turn. A loop is not [Goal Mode](goal.md): a goal keeps working until an
independent judge confirms the objective is met, while a loop wakes on a
timer and stops on the conditions below. It is also not a Web schedule:
schedules are global cron/interval/once jobs, while a loop belongs to one
session (at most one per session).

## Usage {#usage}

```
/loop [interval] <prompt> [--times N] [--later] [--forever] [--until <condition>]
/loop [status]
/loop pause | resume | stop
```

Examples:

```
/loop 2m poll CI --times 30
/loop 5m watch the queue --until queue depth reaches zero
/loop 30m check the inbox and flag anything urgent --forever
/loop poll CI
```

- The interval accepts `30s`, `5m`, `2h`, `1d`, `1h30m`, `90sec`,
  `10min`, `1.5h`, `2hours`, and `2 days`. A leading `every` or a trailing
  `every <duration>` is allowed. The shortest interval is
  `loops.min_interval_seconds` (default 30 seconds).
- The first tick runs immediately by default; `--later` waits one interval
  before the first tick (the self-paced floor when there is no interval).
- Flags may come before or after the prompt, except `--until <condition>`,
  which consumes the rest of the line — put it last, or quote the whole
  value.
- With no interval the loop is self-paced (see below): `/loop poll CI`.

`/loop` with no arguments (or `/loop status`) shows the loop's detail.
`pause` stops future wake-ups without interrupting a turn already running;
`resume` re-arms it immediately. `stop` deletes the loop at once and
interrupts a loop wake-up turn currently running in the session. Starting a
new `/loop` replaces the session's previous loop.

## Stop conditions {#stop-conditions}

- **The model says so.** If a reply ends with `LOOP_COMPLETE` alone on its
  own line, the loop completes.
- **`--times N`.** The loop completes after the Nth tick.
- **`--until <condition>`.** After each tick a judge checks the condition:
  satisfied completes the loop; impossible pauses it with a reason; bad
  judge output (or three failures in a row) pauses it with a note to check
  the judge configuration. A single judge failure fails open — the loop
  continues.
- **`max_ticks` (default 100).** Reaching it ends the loop as exhausted.
  `--forever` removes this cap (and the 30-day expiry below); `--times N`
  can still cap a `--forever` loop.
- **Lifetime.** After `loops.max_lifetime_days` (default 30; `0` disables
  it) the loop ends as expired. `--forever` sets no tick cap and
  `expires_at=None`, so it genuinely runs until stopped or completed.
- **Manual control.** `/loop stop`, `/loop pause`, and session deletion end
  or remove the loop (see [Storage](#storage)). Explicitly interrupting a
  running loop wake-up turn (the interrupt/Esc action, not a message you
  send) pauses the loop instead of rescheduling it; `/loop resume` picks it
  back up. A message you send yourself does not pause the loop — it just
  runs first and the loop continues afterwards.

Without `LOOP_COMPLETE`, `--until`, `--times`, or a cap, a loop cannot know
it is done — `LOOP_COMPLETE` and `--until` are the two ways to say "the
task is finished, stop on its own".

## Self-paced {#self-paced}

With no interval, each tick ends with an auxiliary judge (reusing
`goals.judge_provider` / `goals.judge_model`, falling back to the session's
own model when empty) choosing the next delay between 60s and 900s. If the
reply is the same as the previous one (by digest), the delay backs off
exponentially — doubling each time, capped at
`self_paced_ceiling_seconds`. A changed reply resets the backoff.

## When it fires {#timing}

A loop fires only while its session is idle. If the session has an active
goal, the loop yields. If the session is busy when a tick comes due (for
example, your own turn is running), the tick is not consumed; it retries at
the next tick. Your messages always take priority, and missed ticks are
never made up.

Wake-up turns run with origin `headless` under the default permission mode
(not `dontAsk`) — the same as goal continuation rounds. While someone is
watching, the approval dialog appears as usual (180s to answer); with nobody
watching it is refused after 60s.

## Storage and restarts {#storage}

Loops persist in the shared scheduling engine (`scheduled_jobs` table,
`kind=loop`; one per session). An active loop is re-armed after a process
restart, including a loop that was mid-turn when the process died — it is
rescheduled rather than lost. Deleting the session cleans up its loop.

## Visibility and control {#visibility}

- **TUI.** The status bar shows a badge while a loop is active, such as
  `loop 5m 3/100` (or `loop self 3/100` when self-paced); a paused loop
  shows `loop paused`. Finished loops do not stay resident. `/loop status`
  shows the detail, and each wake-up appears in the transcript as an
  ordinary turn whose first line carries a `[loop 3/100 · every 5m]` marker
  above the prompt.
- **Web.** The Schedules management dialog has a Loops section listing every
  session's loop — status, ticks, next run, and pause/resume/stop actions.
  Active and paused loops show pause/resume/stop; finished loops
  (complete, exhausted, expired) show a clear action that deletes the row.
  The Schedules list itself now holds only the global cron/interval/once
  jobs.

The TUI no longer has a `/schedules` command or full-screen schedules
screen; cross-session loop overview and schedule management live on the
Web. The `/api/schedules` API remains for the Web.

## Configuration {#configuration}

In `config.json`, under the `loops` block (all keys optional):

```json
{"loops": {"min_interval_seconds": 30, "max_ticks": 100, "max_lifetime_days": 30,
           "self_paced_floor_seconds": 60, "self_paced_ceiling_seconds": 900}}
```

| Key | Default | Meaning |
|-----|---------|---------|
| `min_interval_seconds` | 30 | Shortest allowed interval |
| `max_ticks` | 100 | Ticks before the loop ends as exhausted (`--forever` lifts it) |
| `max_lifetime_days` | 30 | Days before the loop ends as expired (`0` disables; `--forever` lifts it) |
| `self_paced_floor_seconds` | 60 | Shortest self-paced delay, and the first-tick wait with `--later` |
| `self_paced_ceiling_seconds` | 900 | Longest self-paced delay; also caps the backoff |

Loop judging reuses `goals.judge_provider` / `goals.judge_model`; there is
no separate loops judge setting.

## Loop, goal, schedules {#comparison}

| | `/loop` | `/goal` | Web schedules |
|---|---------|---------|---------------|
| Trigger | Timer (fixed interval, or a judge-chosen delay when self-paced) | Judge verdict after each turn | Cron expression, interval, or once |
| Scope | One loop per session | One goal per session | Global jobs |
| How it ends | `LOOP_COMPLETE`, `--until` judge, `--times`, tick/lifetime caps, or manual stop | Judge confirms the objective with evidence | Runs until paused or deleted |
| Best for | Polling CI, watching a queue, periodic inbox checks | Multi-round work with a checkable finish line | Recurring unattended jobs across sessions |

See [Goal Mode](goal.md) for the judge-driven case and the
[TUI](../tui/index.md) for where loops appear in the terminal.
