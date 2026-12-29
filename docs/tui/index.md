# The Terminal UI

The TUI is Nova's primary surface. It is a real terminal application — not a chat
wrapper around a CLI — built with Bun, React, and OpenTUI, and it talks to the same
Python core the web UI and the desktop app use.

It streams the agent's output as it happens: prose, reasoning, every tool call with
its result, and inline diffs. Slash commands open full screens inside the terminal
(sessions, models, memory, permissions, MCP, tasks, loops), so nothing needs a
browser and nothing needs a second window.

<p align="center">
  <img src="https://raw.githubusercontent.com/bigrivi/nova/main/assets/nova-tui-demo.gif"
       width="820" alt="Three turns in the Nova TUI: it explains the repository's
       architecture, recalls a stored preference, and asks for approval before
       running a bash subshell">
</p>

## What you see

| Area | What lives there |
|------|------------------|
| Banner | Version, model, provider, workspace, and the command hint. Replaces the launch mark once the first message is sent |
| Transcript | Your messages, the agent's reply, collapsible reasoning (`Thought (259ms)`), and a block per tool call with its output |
| Composer | Multi-line input, `@` file completion, `/` command menu, and image attachments |
| Status bar | Model · provider · reasoning effort · permission mode, the context meter, and the workspace with its git branch |

Tool calls are the thing to watch: each one renders as `Ran <command>`, `Explored: N
searches`, `Read <path>`, and so on, with the output attached underneath and long
output folded behind `+N lines (ctrl+o to expand)`. A call that is still running shows
a spinner, and a call the turn cannot finish is settled with an error rather than left
spinning.

## Starting the TUI

The TUI spawns the Python backend (`nova serve`) itself, so there is no separate
server step:

```bash
nova              # the terminal client is what a bare `nova` opens
nova tui          # the same, named
```

A bare `nova` opens this client when it is attached to a terminal, and starts
the HTTP backend when it is not (a container entrypoint, a CI job). When running
directly from a source checkout, `./nova-tui` is also available.

Both commands preserve the directory where you launched Nova as the default
workspace for the session. `nova tui` resolves the OpenTUI client from the
installed Nova checkout, so it can be run from any directory after an
editable install (`uv sync`). The TUI needs [bun](https://bun.sh).

`nova tui` prefers the bundled client at `tui/dist/index.js` and falls back to
the TypeScript source at `tui/src/index.tsx` when the bundle is absent. Build
the bundle from the checkout with:

```bash
cd tui && bun install && bun run build
```

The server port defaults to `51789` and can be set with `server.port` in `~/.nova/config.json`. The TUI reads the same file, so both sides always agree.

## In-Chat Commands

| Command | Description |
|---------|-------------|
| `/new` | Start a new session |
| `/help` | Show all commands and keyboard shortcuts |
| `/sessions` | Browse, load and delete sessions (ctrl+d twice) |
| `/rename <name>` | Rename the current session |
| `/export [md\|jsonl] [path]` | Export this session to a markdown or JSONL file (defaults to the workspace root) |
| `/clear` | Clear the screen |
| `/connect` | Connect a provider and discover its models |
| `/models` | Show available models |
| `/variants` | Browse and switch reasoning effort levels |
| `/themes` | Browse and switch UI themes |
| `/statusline [on\|off\|reset\|list]` | Show or change which items the status bar displays |
| `/permissions` | Show the permission mode and the rules in force |
| `/rewind` | Undo a turn's file changes and drop the turns after it |
| `/tasks` | Show and cancel background tasks |
| `/regenerate` | Answer the last question again, replacing the last answer |
| `/loop` | Repeat a prompt in this session on a timer: `/loop 5m poll CI`, `/loop stop` |
| `/compact` | Summarise the history now to free context |
| `/fork` | Copy this conversation into a new session and switch to it |
| `/diff` | Show what this session changed in git |
| `/review` | Ask the model to review the uncommitted diff |
| `/pr-comments` | Show review and discussion comments on this branch's pull request |
| `/btw <question>` | Ask a side question about this conversation; the answer stays off the record |
| `/commit` | Commit this session's changes after showing the message |
| `/mcp` | Show MCP servers and the tools they loaded |
| `/memory` | Show and delete stored memories |
| `/init` | Create a starter `AGENTS.md` in the workspace root (never overwrites) |
| `/agents`, `/create-agent`, `/delete-agent` | Manage agents |
| `/quit`, `/q`, `/exit` | Exit the app |

Pasting more than 300 characters of plain text into the composer collapses it
to a `[Text#N]` token that expands again on send (`NOVA_COLLAPSE_PASTE=0`
turns this off).

`/connect` is where a provider comes from. Pick a preset — or paste a custom
OpenAI-compatible endpoint — and the same step saves it and discovers its models,
so a session that never leaves the terminal does not have to edit `config.json`.
A check mark marks the vendors Nova holds a key for. Choosing one opens its panel
instead of failing on a duplicate: `⏎` replaces the key, `ctrl+d` disconnects —
which also drops the key from `credentials.json` and the models it contributed. Discovered ids are cached in
`$NOVA_HOME/models.json` rather than written into config, and a known vendor's key
goes to `$NOVA_HOME/credentials.json`: config stays the record of what you chose.

If the provider cannot be reached, it is still saved and the toast says why the
catalogue is missing.

### Custom commands

Drop a Markdown file under `.nova/commands/` in the workspace (project) or
`$NOVA_HOME/commands/` (user); the filename becomes the command name, so
`commit.md` is `/commit`. The body is a prompt template: `$ARGUMENTS` is the
whole argument string, `$1`, `$2`… are quote-aware positional arguments,
`${2:-main}` supplies a default, and `${@:2}` splices from a position.
Subdirectories only organise files. A builtin of the same name wins and the
custom copy stays out of the menu; a project file wins over a user file.
Changes are picked up on the next TUI start.

### Skills as commands

Installed skills also appear in the `/` menu: a skill under `$NOVA_HOME/skills`
(usually `~/.nova/skills`) or the workspace's `.nova/skills` — either as a
`<id>/SKILL.md` directory or a flat `<id>.md` file — shows up as `/<id>`.
Picking one sends its `SKILL.md` body (frontmatter removed) as your prompt,
with the same `$1` / `$ARGUMENTS` expansion as custom commands; when the body
has no placeholder, typed arguments are appended as `Arguments: …`. Project
skills win over user skills of the same id. Builtin and custom commands win
over skills, so a shadowed skill is listed as `[skill · shadowed]` and can
only be forced through `/skill:<id>`.

## Status bar

Which items the two-row status bar shows — and in what order — is configured
in the `statusline` section of `~/.nova/tui.json` (`$NOVA_HOME/tui.json`):

```json
{
  "statusline": {
    "enabled": true,
    "items": ["agent", "model", "provider", "reasoning", "mode",
              "subagents", "goal", "loop", "context",
              "cwd", "branch", "shortcuts"]
  }
}
```

The order above is the default. Items are grouped: `agent` through `version`
sit on the upper-left row, `context` on the upper right, `cwd` and `branch`
on the lower left, and `shortcuts` on the lower right; within a group they
follow the order you list them. The status dot at the far left is not
configurable and always shows. An item with nothing to say (no reasoning
effort, no goal, no branch, zero subagents) is skipped, and on a narrow
terminal some items still drop out by width as before.

| Item | What it shows |
|------|---------------|
| `agent` | Active agent name (`main` for the default agent) |
| `model` | Current model |
| `provider` | Provider name |
| `reasoning` | Reasoning effort, when one is set |
| `mode` | Permission mode |
| `subagents` | Running subagent count (clickable) |
| `goal` | Goal badge, when a goal is in progress |
| `loop` | Loop badge, when a loop is running or paused |
| `context` | Context usage meter (upper right) |
| `cwd` | Workspace path (lower left) |
| `branch` | Git branch (lower left) |
| `session` | Current session title — off by default; a draft tab shows the first eight characters of its session id |
| `version` | `v<version>` — off by default; only shown when launched through `nova tui`, which supplies the version |
| `shortcuts` | Keyboard hints (lower right) |

`enabled: false` hides the whole bar. An explicit empty `items` array hides
every item (the status dot remains). Unknown ids are ignored and duplicates
removed. `/statusline` shows the current setting, `/statusline off` and
`/statusline on` toggle the bar, and `/statusline reset` removes the
`statusline` section so the defaults apply again; these take effect
immediately and preserve the rest of `tui.json` (including `plugin`).
Editing `tui.json` by hand applies on the next TUI start, like plugin
changes.

## Composer

| Key | Action |
|-----|--------|
| `Enter` | Send |
| `Shift+Enter` | New line |
| `Up` / `Down` | Recall earlier prompts (single-line input only) |
| `Tab` | Accept the highlighted suggestion |
| `Shift+Tab` | Cycle the permission mode: `ask` → `auto-edit` → `no prompts` |
| `Esc` | Interrupt the running turn, close a panel, or leave a subagent view |
| `Ctrl+O` | Expand or collapse tool output, exploration groups, and reasoning |
| `Ctrl+B` | Toggle the session sidebar (full-screen on narrow terminals; Esc closes it) |
| `Ctrl+T` / `Ctrl+W` | New chat tab / close the current tab |
| `Ctrl+Tab` or `Alt+Up/Down` | Switch between chat tabs |
| `Ctrl+1..9` | Jump to a chat tab |

`/help` lists every command and shortcut from inside the TUI. Each chat tab
keeps its own unsent composer draft, restored when switching tabs. Prompt
history and drafts are kept per workspace under `$NOVA_HOME/tui-history.json`
and `$NOVA_HOME/tui-drafts.json` (owner-only files), so they survive a restart;
image payloads stay in memory and are reloaded from their path on restore.

While a turn is streaming, `Enter` steers the message into the running turn:
it shows above the composer and is delivered at the next step boundary, so the
model picks up the new direction without finishing the old plan. If delivery
fails the message falls back to the local queue and sends when the turn ends.
Click a pending bubble to delete or copy it.

Sub-agents run in their own sessions. While one is running, the status bar
shows `↓ n subagents`; click it (or press `↓` on an empty composer) to open
the subagent panel, then `Enter` on a row to view that child's transcript in
the same tab. The composer is hidden there — the child view is read-only —
and `Esc` (or the breadcrumb) climbs back to the parent session.

The permission mode is per turn and lasts for the session: it is sent with each
request, so the backend rebuilds the agent for that mode instead of restarting,
and a fresh launch returns to whatever `permissions.json` says. The mode is
shown in the status bar — right of the model name, and red once prompts are off,
because a forgotten `no prompts` turns a refusal into what looks like a broken
tool. `/permissions` shows the rules that mode is applied to.

Type `@` to complete a path under the workspace; the model receives the path and
reads the file with its own tools, so file permissions still apply. Type `/` to
filter the command list.

## Approval

A command the policy cannot prove safe stops the turn and asks, in the transcript
rather than in a modal:

```text
Needs to run the following command
bash -c 'echo one; echo two'
[y] Approve   [a] Approve & Remember   [n] Reject
```

`y` (or Enter) approves this run. `a` remembers a grant for commands of the same kind
for the rest of the session. `n` (or Esc) refuses, and the refusal reaches the model
as a tool error, so the turn keeps going instead of hanging on a spinner.
When an approval is flagged as dangerous, the dialog starts focused on Reject:
move with `←`/`→` and confirm with Enter, or press Esc to reject. Queued
approvals for the same session show how many more are waiting (`1 of N`) and
name the calls behind the current one.

What gets asked is decided by the parser, not by a string match: read-only commands
run without a prompt, and `bash -c` is asked because its payload is data as far as
static analysis is concerned. The rule set is in [Shell](../tools/shell.md).

## Version

```bash
nova -v          # nova 1.0.2
nova --version   # same
```

The number comes from `nova.__version__`, which is also what `pyproject.toml`
reads, so the installed package and the CLI cannot disagree.

## One-Shot and Session Commands

These run without the TUI and without a listening server:

```bash
nova run "explain the build failure" --json      # one turn, JSON on stdout
nova run "now fix it" --session <id>             # continue an existing session
nova sessions                                    # list sessions
nova delete <id>                                 # delete a session and its history
nova rewind <session>                            # list the turn's rewind points
nova rewind <session> --to <checkpoint>          # roll the files and chat back
```

`nova run` uses the `dontAsk` permission mode: a tool that would wait for
approval is refused instead, so an unattended run never hangs. Exit codes are
`0` completed, `1` error or cancellation, `2` the turn needs a human (a question
or an approval), and `130` interrupted. Add `--workspace <dir>` to point the
tools at a directory other than the current one. Add `--max-turns <n>` to cap
one request's agent loop (maps to `AgentConfig.max_iterations`, default 100):
a run that hits the cap ends as an error (exit `1`).

Three more flags shape a scripted run. `--output-format text|json|ndjson`
(default `text`) selects streamed text, the same single JSON object `--json`
emits, or NDJSON: one JSON object per line for every stream part, then a final
`{"type":"result","subtype":...,"status":...,"message":...,"sessionId":...,"durationMs":...,"exitCode":...}`
line (`subtype` is `success` only on completion; `input_required` and
`approval_required` are `error` there and exit `2`). When `--output-format
ndjson` and `--json` are given together, `ndjson` wins. `--config
key=value` (repeatable) overrides a setting for this run only — dotted paths
drilled by current value type, e.g. `goals.max_token_budget=1000`,
`loops.min_interval_seconds=5`, `vision.enabled=true`; nothing is written back
to `config.json`, and an unknown key or ill-typed value exits `1` before
anything runs. `--effort <level>` forwards a reasoning level to the model
(provider-specific levels; the backend drops or rejects ones the model does
not accept).

## Diff, MCP and Memory

`/diff` shows the working tree against `HEAD` for the session's workspace:
branch, ahead/behind, and a scrollable unified diff. It is read-only and runs on
the backend, so it costs no turn and no approval; a diff over the size cap comes
back truncated and says so. Untracked files never appear in a diff — check the
file list in the same panel.

`/mcp` lists every configured server with the three states worth telling apart:
*failed* (with the connection error), *not loaded yet*, and *connected but
offering no tools*. Opening one shows the tool names the agent can actually call
and, in red, the tools the server advertised but the agent was denied. `d`
removes a server and reloads the rest. Credential values are never sent to the
client — only the key names.

`/memory` lists what the agent stored, grouped by scope, with the body and tags
in the detail view. `d` deletes one entry. Deletion is final: nothing restores a
memory except the agent writing it again.

## Commit and Review

`/commit` stages only the files **this session** changed — the paths its
checkpoints recorded that git still reports as changed. Work you edited by hand
in the same tree is left alone; the panel shows the exact file list before
anything is staged, and `y` is what commits. The message is generated from the
diff (Conventional Commits, English) and shown first, so a bad message costs a
cancel rather than a revert.

`/review` sends the uncommitted diff to the model once and prints findings as
`path:line — problem — why`. It reads and reports only: it never edits files and
never stages anything. Both commands use the session's own provider and model.

Neither command pushes, amends, or bypasses hooks.

## Fork

`/fork` copies the whole conversation into a new session and switches you into
the copy; the original keeps every message and stays where it was. Nothing on
disk is duplicated — only the messages are. The copy records the session it came
from and the last message it copied, so the sessions list shows it nested under
its origin with a `from <title>` header, and a later `/rewind` on the copy still
knows where the branch began.

The source must be idle: forking while a turn streams is refused, because the
copy would be of a history that is still being written.

```bash
nova fork <session> --title "try redis"      # copy everything
nova fork <session> --from <message-id>      # copy up to that message
```

## Images

Dropping an image into the composer attaches it: the composer shows a chip, and
the message carries both the picture (as a data URL) and its path.

The path is not decoration. A model that cannot see pictures — or a gateway
that drops them — still gets a file it can open with its own tools, so the
question gets answered either way.

## Regenerate

`/regenerate` re-runs the last question. The user message stays; the answer that
followed it is **replaced**, not appended to — the server drops the old answer and
the transcript bubble is reset so the new one lands in the same place.

- The last message is an answer: it is replaced in place.
- The last message is a question that has not been answered yet: a new answer is
  appended after it.
- There is no user message in the session: the command says so instead of
  failing, which is what the server would answer with.

The provider, model, reasoning effort and permission mode are the session's own,
so a regenerated answer runs under the same settings as the one it replaces.

## Loops

`/loop` repeats a prompt in the current session on a timer — each wake-up is
a real turn in this conversation. See [Loops](../configuration/loop.md) for
the syntax, stop conditions, and configuration. Global schedules (cron,
interval, once) are managed from the Web UI's Schedules dialog, which also
lists every session's loop; the TUI has no `/schedules` screen.

## Background Tasks

`/tasks` lists what the agent started and left running, running first. `Enter`
opens the task's bounded output tail; `c` cancels it while it is still queued or
running. The list refreshes every two seconds while the screen is open, and keeps
showing the last good list if a refresh fails.

## Compaction

`/compact` runs the same summarisation that fires at the context threshold, on
demand: it ignores the token threshold but still refuses when the history cannot
be split safely, so a forced run on a nearly empty session reports
"Nothing to compact". The turn must not be streaming. When it succeeds, the
transcript and the context meter reload from the backend.

## Rewind
Every turn that overwrites a file through `write` or `edit` records the file's
previous contents under `~/.nova/checkpoints/<session>/<turn>/`. `/rewind` (or
`nova rewind`) lists those turns and puts the files back.

What it does and does not undo:

- Files changed by `write` and `edit` are restored; files the turn created are
  deleted.
- A file you edited after the agent wrote it is left alone and reported as
  `changed-since`. `nova rewind --to <id> --force` overwrites it anyway.
- Shell commands, `code_run` and MCP tools are **not** rolled back. They can
  change anything, and undoing `npm install` or `git commit` is usually not what
  a user means by "undo".
- The conversation from that turn on is dropped with it; `--files-only` keeps the
  chat. The mode is refused while a turn is streaming.

## Server Mode

Start the HTTP backend:

```bash
nova serve
nova serve --provider ollama --model gemma4:26b
```

The server runs on `http://127.0.0.1:51789` by default.

## Frontend Mode

Start backend, then Vite dev server:

```bash
# Terminal 1
nova serve

# Terminal 2
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173` in your browser.

## Building the client

`bun run build` externalizes `@opentui/*` and `react` and leaves them in
`node_modules`, so `node_modules` and the `tui/assets/` tree-sitter grammar
must remain next to `dist/`. Run `nova tui` from the same checkout to keep
them in place.

Two reasons for the external list:

- `@opentui/core` declares eight platform packages as `optionalDependencies`
  guarded by `os`/`cpu`, so only the current platform's binary is installed.
  Its runtime deliberately does `await import("@opentui/core-<platform>")` for
  every platform as string literals; a plain `bun build` statically resolves
  all of them and fails on the missing ones.
- `react` must be a singleton. `@opentui/react` and `react-reconciler` load
  React from `node_modules` at runtime, so inlining a second React copy into
  the bundle makes hooks fail with `resolveDispatcher() is null`.

## Theming

Themes live in `tui/src/themes/*.ts`; `tui/src/themes/types.ts` is the contract
and documents every token. Tokens are grouped by job, and a group pairs a
surface with the foreground drawn on it:

| Group | Use |
| --- | --- |
| `background.base` / `background.panel` / `background.raised` | Canvas, the docked chrome that sits beside it, and the raised step for panels and bubbles |
| `text.base` / `text.muted` / `text.faint` | Body copy, secondary copy at AA contrast, decoration (placeholders) |
| `primary.base` / `primary.foreground` / `primary.muted` | Selection fill, text on that fill, the accent used as text |
| `border.base` | Hairlines and dividers |
| `feedback.success` / `.error` / `.running` | Status text and glyphs |
| `markdown.*`, `syntax.*`, `diff.*` | Content roles, one token per markdown/syntax/diff element |

Three rules keep the palette honest:

- `text.muted` and `primary.muted` stay at 4.5:1 against their surface;
  `text.faint` is the only token allowed below that.
- `background.raised` has to differ from `background.base` by at least 1.3:1,
  otherwise a borderless panel is invisible.
- `background.panel` sits strictly between the canvas and `raised`, so a docked
  column never competes with the content it sits beside.
- Components never blend colours to express a state. Semantic values are
  written down in the theme; `themes/fx/dim.ts` is the one exception, and it
  only dims the transcript behind a modal.

The preference is stored in `$NOVA_HOME/tui-theme.json` (see `/theme` in the
chat). Adding a theme means copying a file and filling every token — the type
system enforces completeness, and `bun run test` checks contrast, token usage
and that every token a component asks for exists in every theme.
