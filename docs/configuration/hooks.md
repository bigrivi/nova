# Script Hooks

Script hooks let your own scripts intercept agent behaviour without writing
Python plugins. A hook is an arbitrary command Nova executes at one of four
events (`nova/hooks/runner.py`). They are off by default and configured in
`config.json`; see [Settings](settings.md) for the file layout.

## Events {#events}

| Event | When it runs | What it can do |
|-------|--------------|----------------|
| `PreToolUse` | Before a tool call, before any approval prompt | Deny the call, or add context |
| `PostToolUse` | After a tool result arrives | Annotate the result (never deny) |
| `Stop` | When a turn ends | Leave a note for the next turn |
| `SessionStart` | When a new session starts | Log context for the session opening |

`PreToolUse` runs inside `before_execute`, so a denial lands before the
permission layer (`shell.block/allow/ask/disable`, `tools.allow/ask/deny`)
ever sees the call. `PostToolUse` runs in `postprocess`, which can only
replace content: even an exit code of 2 is a warning there, never a block.

`Stop` hooks observe rather than decide. Their context is stored in a
per-session slot and consumed once by the next turn's trailing notes; it
never starts a new round by itself, so a chatty hook cannot loop.

## Configuration {#config}

```json
{
  "hooks": {
    "enabled": false,
    "events": {
      "PreToolUse": [{ "command": "/usr/local/bin/nova-guard", "timeout": 30 }],
      "Stop": [{ "command": "python3 ~/.nova/hooks/stop_review.py" }]
    }
  }
}
```

`enabled` defaults to `false`: naming a command is trusting it, and that
trust must be explicit. Each entry names a command line plus an optional
`timeout` in seconds (default 30, except `PostToolUse` — see below).
Unknown event names are ignored with a warning.

## Protocol {#protocol}

Each command receives one JSON object on stdin:

```json
{
  "event": "PreToolUse",
  "session_id": "abc123",
  "tool_name": "shell",
  "tool_args": { "command": "rm -rf /tmp/x" }
}
```

`PostToolUse` adds `"tool_result"` (truncated to 20000 characters);
`Stop` adds `"messages_tail"` instead of tool fields. The hook answers with
JSON on stdout:

```json
{ "context": "extra fact for the model" }
```

```json
{ "deny": "reason the model should read" }
```

Only `"deny"` and `"context"` are read. Anything else — prose, logging,
an empty body, invalid JSON — is ignored and the call proceeds.

## Exit codes {#exit-codes}

- `0`: allow. `"context"` is collected for the model.
- `2`: deny, `PreToolUse` only. `"deny"` (or stderr, or a default) becomes
  the rejection reason. Outside `PreToolUse` it is a warning.
- Anything else: warn and allow, never fail-closed. One broken script must
  not lock Nova.

## Timeouts {#timeouts}

A hook that runs past its timeout is abandoned and the call proceeds; the
timeout is logged as an error. `PostToolUse` runs in the synchronous
`postprocess` phase, where every second blocks the event loop for all
sessions, so its per-command timeout is capped at 5 seconds regardless of
what the config says.

## Why only $NOVA_HOME {#user-level-only}

Hook commands come only from `$NOVA_HOME/config.json`. A project directory
is code the agent may just have written, and executing hooks from it on
every tool call would turn a prompt injection into code execution. Until
there is a trust model for that, project-level hooks stay unimplemented on
purpose.

## Examples {#examples}

Block `rm -rf /` outside well-known temp dirs (`~/.nova/hooks/guard.py`):

```python
import json
import sys

event = json.load(sys.stdin)
if event["event"] == "PreToolUse" and event["tool_name"] == "shell":
    cmd = event["tool_args"].get("command", "")
    if "rm -rf /" in cmd and "/tmp" not in cmd and "~" not in cmd:
        print(json.dumps({"deny": "Refusing recursive delete outside temp dirs"}))
        sys.exit(2)
print(json.dumps({}))
```

Nudge the next turn when todos are left open (`~/.nova/hooks/stop_review.py`):

```python
import json
import sys

event = json.load(sys.stdin)
tail = event.get("messages_tail", [])
text = " ".join(str(m.get("content", "")) for m in tail[-5:])
if "TODO" in text or "todo" in text:
    print(json.dumps({"context": "Open todos were mentioned this turn. "
                                 "Confirm them explicitly next turn instead "
                                 "of assuming they are done."}))
else:
    print(json.dumps({}))
```

with:

```json
{
  "hooks": {
    "enabled": true,
    "events": {
      "PreToolUse": [{ "command": "python3 ~/.nova/hooks/guard.py" }],
      "Stop": [{ "command": "python3 ~/.nova/hooks/stop_review.py" }]
    }
  }
}
```
