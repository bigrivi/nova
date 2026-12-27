# Multi-Agent

Nova supports sub-agents through the `delegate_to_agent` tool. The main agent
can delegate tasks to specialized sub-agents, each with their own configuration,
skills, and memory.

Agents are not stored in the database. The single source of truth is Markdown
files on disk: `<scope>/<key>/IDENTITY.md` (YAML frontmatter plus a body that is
the persona), with optional `SOUL.md`, `USER.md`, and `MEMORY.md` beside it.

## How It Works

1. The main agent identifies a task that would benefit from a specialist agent
2. It calls `delegate_to_agent` with the task description
3. A sub-agent is spawned with its own agent configuration
4. The sub-agent works on the task independently
5. Results are returned to the main agent

There is no parent/child table and no hard ownership check. Which sub-agents
the main agent may use is decided by its own prompt (`IDENTITY.md` or the
project `AGENTS.md`). Nova injects an `Available Sub-Agents` roster from the
catalog — every agent with `mode: subagent` that is not `hidden` — into that
prompt. `delegate_to_agent` only checks that the target exists in the catalog
with `mode == "subagent"`, plus the hard limits below. Prompt-level
authorization is guidance for the model, not a security boundary.

Hard limits that always apply, regardless of the prompt:

- Nesting depth is capped (`MAX_SPAWN_DEPTH = 3`).
- Sub-agents lose delegation tools (`delegate_to_agent`, `message_subagent`),
  MCP tools, and memory/learning tools (`session_search`, `code_mode`).
- Plugin tools (and hooks) are hidden from sub-agents unless the plugin opts in
  with `sub_agent_visible=True`.

## Scopes and Precedence

Definitions are resolved from three scopes, low to high precedence. A higher
scope with the same key replaces the lower one entirely.

| Scope | Location | Notes |
|-------|----------|-------|
| `builtin` | `nova/agents/` (packaged) | Ships `main` and `plan`. Trusted; not screened. |
| `user` | `$NOVA_HOME/agents/` (default `~/.nova/agents/`) | Your personal agents; writable via the API. |
| `project` | `<workspace or ancestor>/.nova/agents/` | Discovered upward from the session workspace to the git root inclusive (or the filesystem root); the nearer directory wins. Applies only to that workspace — commit `.nova/agents/` with the repo to share agents with the team. Project scope cannot override the reserved keys `main`/`plan`. |

A user definition may override a builtin key (including `main`/`plan`) by
creating your own `<key>/IDENTITY.md`; a bare file with no frontmatter that
overrides a builtin key inherits the builtin's metadata (mode, posture, …).

## Agent Configuration

Each definition is `<scope>/<key>/IDENTITY.md`: YAML frontmatter, then the body
as the persona. Optional files beside it: `SOUL.md` (personality), `USER.md`
(user profile), `MEMORY.md` (long-term memory).

| Field | Meaning |
|-------|---------|
| `name` | Display name (defaults to the key). |
| `description` | One-line summary used in rosters and pickers. |
| `mode` | `primary` (selectable as a main agent) or `subagent` (delegatable). A bare file without frontmatter defaults to `subagent`, except a bare override of a builtin key, which inherits the builtin metadata. |
| `model` | Model as `provider/model`, or empty to inherit the route. |
| `provider` | Provider key, or empty to inherit the route. |
| `reasoning_effort` | Default reasoning level for the agent. |
| `tools` | Exact tool allowlist. When unset, the posture preset decides. |
| `disallowedTools` | Tools removed from the effective set. |
| `permission` | Legacy permission block, collapsed fail-safe into `posture`: a write-capable tool must be explicitly granted for `full`, otherwise the agent resolves to `read_only`. |
| `posture` | `full` or `read_only`. `read_only` never offers tools that change things (`write`, `edit`, `shell`, `code_run`). |
| `hidden` | When true, excluded from the sub-agent roster injected into prompts. |
| `workspace_dir` | Overrides the identity/workspace directory: persona files are read from there, and it becomes the agent's workspace when the session sets none. |

Leave the provider or the model empty and the agent follows the route the
session is already running on, and failing that the first provider you
configured. A route naming a provider that is no longer configured is treated
as no route at all, so a deleted provider cannot strand a conversation.

Example — a project reviewer the team shares via the repo:

```text
my-repo/
  .nova/
    agents/
      repo-reviewer/
        IDENTITY.md
```

```markdown
---
name: Repo Reviewer
description: Reviews diffs for bugs and risky changes
mode: subagent
posture: read_only
---

You review pull requests for correctness, security issues, and missing tests.
Report findings; never edit files.
```

## Screening Untrusted Definitions

User and project definitions are untrusted input. Before a definition is
accepted, its body, `name`, `description`, and optional persona files are
screened with the narrowed threat patterns (`ignore_previous`, `role_hijack`).
A hit — or malformed frontmatter — skips that agent with a log entry; the rest
of the catalog still loads. The builtin layer is trusted and is not screened.
A symlink that escapes its scope root is skipped.

## Freshness

There is no file watcher. The catalog rescans when file fingerprints change,
but the prompt roster is frozen per session: edits apply to new sessions, and
new definitions take effect for new sessions and new sub-agent runs. Restart
or start a new session after editing a definition.

## The Plan Agent

Nova ships with a `plan` agent: a primary agent that can read the project but
not change it. Switch to it and Nova investigates the code and lays out a
plan; switch back to `main` and the work gets done.

It is an ordinary agent, not a special mode:

- `mode` is `primary`, so it is selected like any other agent
- `posture` is `read_only`, so the tools that change things (`write`, `edit`,
  `shell`, `code_run`) are never offered to the model at all
- since the file-based catalog, it is a builtin packaged file under
  `nova/agents/plan/`; its persona is no longer seeded to `~/.nova/agents/plan/`

To tune it, create your own user definition at `~/.nova/agents/plan/IDENTITY.md`
— a bare file there inherits the builtin metadata (mode, posture, …).

The plan agent names no model of its own, so it runs on whichever model the
session already uses.

## HTTP API

Agents are managed over HTTP as files (see the [Server API](../api/index.md)):

- `GET /api/agents` (optional `?workspace_dir=`) — list the catalog for a workspace
- `GET /api/agents/{key}` — fetch one definition
- `POST /api/agents` — write a user-level definition (`409` if the key exists);
  add `?scope=project&workspace_dir=<ws>` to write a project definition instead
- `POST /api/agents/import` — import a Markdown definition as a user-level file;
  add `?scope=project&workspace_dir=<ws>` to import into project scope
- `PATCH /api/agents/{key}` — update `model`/`provider`/`reasoning_effort` in the
  definition frontmatter; user scope only (builtin/project return `403`)
- `DELETE /api/agents/{key}` — delete the user definition directory (`main` and
  other builtin agents return `400`; a project-only agent returns `403`)

Responses carry `source` (`builtin` | `user` | `project`), `hidden`, and
`editable_fields` (`[]` for builtin/project) for backward compatibility, plus
`parents: []` — the old parent table is gone, and `PUT /api/agents/{key}/parents`
no longer exists.

### Creating a project agent

Pass `?scope=project&workspace_dir=<ws>` to `POST /api/agents` or
`POST /api/agents/import` to write into `<git-root or ws>/.nova/agents/<key>/`
instead of the user scope (the nearest ancestor containing `.git` wins; without
one, the workspace itself is the root). Project scope without `workspace_dir`
returns `400`, and an existing project file returns `409` on import. The query
`workspace_dir` is only the write target — a create body's `workspace_dir`
field remains the agent's own frontmatter workspace override.

From the CLI: `nova agent-import --scope project --workspace . file.md`
(`--workspace` is required with `--scope project`).

Project definitions stay read-only through the API: `PATCH` and `DELETE`
return `403` for them, so edit the file in the repo directly.

## Session Hierarchy

Sub-agent sessions are linked to their parent session, creating a session tree.
This allows context sharing and traceability.
