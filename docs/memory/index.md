# Memory System

Nova remembers across sessions. It stores structured memories in a local SQLite
database and uses them to provide context in future conversations.

## Scopes

Memories are scoped to control where they apply:

- **`user`** -- personal preferences, facts about you. Available across all
  projects and sessions.
- **`project`** -- project-specific context. Available when working on the same
  project.
- **`session`** -- single-session context. Only available during the current
  session.
- **`agent`** -- tied to one agent's own workspace, so a delegated sub-agent
  does not read the parent's private context.

## Memory Types

- `fact` -- factual information
- `preference` -- your preferences and habits
- `decision` -- decisions made and their rationale
- `context` -- situational context

## How It Works

The agent decides when to save or recall memories based on the conversation.
You can also ask Nova to remember or forget things explicitly:

```text
Remember that I prefer using VS Code for Python development
What do you know about me?
```

## Automatic Memory Review

Every N turns, Nova reviews the conversation and automatically extracts
important information as memories. This happens in the background without
interrupting your workflow.

## Learning Loop (opt-in)

Nova can optionally learn from experience across sessions. When enabled
(`learning.enabled: true` in `config.json`), it runs a background loop that:

- **Indexes sessions** for full-text search (FTS5), so Nova can recall what
  was discussed in past conversations.
- **Nudges** the agent to persist durable facts every N turns.
- **Extracts skills** after sufficiently complex tasks, reusing or improving
  existing skills rather than creating duplicates.
- **Builds a user model** that deepens across sessions and is injected into
  the system prompt.

The loop is off by default except session search. It never blocks the main
turn: all work runs in the background and failures are isolated.

## Project Instructions and `@path` Imports

Separate from stored memories, Nova loads project instruction files into the
system prompt: at most one of `AGENTS.override.md`, `AGENTS.md`, or `CLAUDE.md`
per directory (in that precedence), from the git root down to the workspace,
after a global file from `$NOVA_HOME`. Project files are screened for prompt
injection shapes and the merged block is capped at 32 KiB, trimming broader
(root) files first so the most specific one survives.

An instruction file can pull in other files with an `@path` token (at the start
of a line or after whitespace, ending at the next whitespace):

```markdown
@docs/shared-conventions.md
```

Relative paths resolve against the file containing the token, `~/` expands to
your home directory, and absolute paths are used as-is. Imports expand
recursively up to five levels, each wrapped in a `# Imported from <path>`
heading. Tokens inside fenced or inline code are left alone, and a missing or
unreadable target keeps the original `@path` text. A single imported file over
64 KiB is skipped (the token stays verbatim). Expanded content is screened for
threats before it reaches the prompt, exactly like the file that imported it;
a hit drops that file's whole block and is recorded as flagged.

In the TUI, `/init` creates a starter `AGENTS.md` (tech stack, common commands,
conventions, off limits) in the workspace root. If any instruction file already
exists there, `/init` names it and writes nothing.

## Configuration

Memory review runs every `memory_review_interval` turns (default 10, on
`AgentConfig`). The count comes from the conversation itself, so it survives the
agent being rebuilt for each request. The interval is not exposed in
`config.json`.
The learning loop is configured via the `learning` block in `config.json`
(see [Settings](../configuration/settings.md)).

## Session Scratchpad

Each session has a scratchpad: a throwaway directory outside the workspace
(system temp by default, or `$NOVA_SCRATCHPAD_BASE/<session_id>`), shared
with the session's sub-agents and advertised to the model in the system
prompt. Shell commands also see it as `$NOVA_SCRATCHPAD`. Writes there need
no approval — it is Nova-managed space, and the credential check still
applies — so it is the place for throwaway scripts and intermediate files.
Durable deliverables belong in the project, not the scratchpad. The
directory is deleted when the session is deleted, leftovers older than 30
days are swept opportunistically, and compaction summaries carry a manifest
of its contents so files can be found again after the history is folded.
Forking a session copies the scratchpad to the fork (best-effort: the fork
is kept even if the copy fails). The whole scratchpad can be turned off with
`"scratchpad": {"enabled": false}` in `config.json` — no directory is
created, nothing is advertised to the model, and compaction summaries carry
no manifest, though deleting a session still removes any directory left
from before. `"warn_bytes"` (default 1,000,000,000, 0 disables) only logs a
warning when a scratchpad grows past it; it is not a hard limit, because
shell writes bypass tool-level caps anyway.
