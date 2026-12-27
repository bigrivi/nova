# Tool Overview

Nova ships with 30 built-in tools. The LLM decides which tools to call based on
your request. You don't need to invoke them manually -- just describe what you
want, and Nova handles the rest.

Connected MCP servers add more tools at runtime. Sub-agents receive neither MCP
tools nor `delegate_to_agent`.

## File Operations

| Tool | Description |
|------|-------------|
| [read](file-operations.md) | Read file contents, incl. ipynb/pdf/docx/xlsx/pptx extraction |
| [write](file-operations.md) | Create or overwrite files |
| [edit](file-operations.md) | Precise string-match editing |
| [glob](file-operations.md) | Find files by name pattern |
| [grep](file-operations.md) | Search file contents by regex |

## Shell & Code

| Tool | Description |
|------|-------------|
| [shell](shell.md) | Execute shell commands |
| [code_run](code-execution.md) | Execute Python code |

## Web

| Tool | Description |
|------|-------------|
| [web_search](web.md) | Search the web |
| [web_fetch](web.md) | Fetch and extract web page content |
| [browser_use](web.md) | Full browser automation (click, type, navigate, screenshot) |

## Memory

| Tool | Description |
|------|-------------|
| [save_memory](../memory/index.md) | Save structured memories |
| [search_memory](../memory/index.md) | Search stored memories |
| [list_memories](../memory/index.md) | List memories |
| [delete_memory](../memory/index.md) | Delete memories |
| `session_search` | Search past conversations (learning loop, on by default) |

## Interaction

| Tool | Description |
|------|-------------|
| [ask_user](ask-user.md) | Ask you questions |
| [todo_write](todo.md) | Manage task lists |
| `read_image` | Read images as base64 plus extracted text |

## Skills

| Tool | Description |
|------|-------------|
| [list_skills](../skills/index.md) | List available skills |
| [load_skill](../skills/index.md) | Load full skill content |
| [install_skill](../skills/index.md) | Install skills from ClawHub |

## Delegation

| Tool | Description |
|------|-------------|
| [delegate_to_agent](../advanced/multi-agent.md) | Delegate tasks to sub-agents |
| `subagent_status` | Check on a running delegated task |
| `message_subagent` | Send a follow-up instruction to a running sub-agent |

## Background Tasks

| Tool | Description |
|------|-------------|
| `background_task_list` | List background tasks |
| `background_task_status` | Check a task's current state |
| `background_task_logs` | Read a task's output |
| `background_task_cancel` | Stop a task |

## Worktrees {#worktrees}

Nova manages git worktrees under `~/.nova/worktrees/<repo-slug>-<hash>/<name>`
(branch `worktree-<name>`; a `/` in the name is a namespace and flattens to
`+`). The base ref defaults to `fresh` — a best-effort `git fetch origin`,
then the branch `origin/HEAD` points at, falling back to local `HEAD` — and
`worktree.base_ref: "head"` in `config.json` switches to the local `HEAD`.
An optional `worktree.base_dir` in the config moves the managed root.

- `enter_worktree(name?)` moves the current session's workspace into a
  managed worktree so later tools run there; `exit_worktree(action="keep")`
  moves back and keeps the worktree, while `action="remove"` deletes it.
  Removal is fail-closed: it refuses dirty worktrees, new commits beyond
  the entry baseline, or an unverifiable state unless `discard_changes=true`.
  The baseline is kept in memory, so after a server restart `exit_worktree`
  refuses and the workspace must be restored manually. Both tools are
  primary-agent only (no read-only posture, no sub-agents).
- `nova -w [name]` prepares a worktree from the launch directory and
  starts the TUI rooted in it; it is rejected for `serve`/`run` modes.
- TUI `/worktree [list] | create <name> | remove <name>` lists worktrees
  and removes clean ones; `create` only prints the `nova -w <name>` command
  because the TUI workspace is process-level and cannot switch in-page.
- A repo-root `.worktreeinclude` file lists one fnmatch pattern per line;
  matching files that git ignores (e.g. `.env`) are copied into new
  worktrees at the same relative path. Tracked files are never copied.
