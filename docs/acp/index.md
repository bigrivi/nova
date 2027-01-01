# ACP Agent

Nova can run as an **Agent Client Protocol (ACP) Agent** over JSON-RPC stdio.
ACP lets editors and IDEs drive Nova with a standard client, without Nova
having to ship a separate plugin for every editor.

The implementation lives in `nova/acp/`; `nova acp` is a stdio process, not an
HTTP server. Nova keeps using its normal agent loop, tools, persistence,
provider configuration, permissions, memory, and skills.

## Quick start

Make sure Nova already has a usable provider/model (see
[Providers & Models](../configuration/providers.md)). Then start the agent
from a terminal:

```bash
nova acp
```

The process waits for JSON-RPC frames on stdin and writes protocol frames to
stdout. Logs go to Nova's log file (`~/.nova/logs/nova.log`), not stdout.

Useful flags:

| Flag | Meaning |
|---|---|
| `--agent KEY` | Nova agent key to use for new sessions (default `main`) |
| `--provider NAME` | Override the provider for ACP sessions |
| `--model NAME` | Override the model for ACP sessions |
| `--effort LEVEL` | Override reasoning effort for ACP sessions |

`python -m nova.acp` is equivalent to `nova acp` and accepts the same flags.

Model selection can also be changed per session at runtime through the ACP
`configOptions` (`model` and `reasoning_effort`) instead of restarting the
process.

## Using Nova with VS Code ACP Client

VS Code does not currently have built-in ACP support; the community extension
[`formulahendry/vscode-acp`](https://github.com/formulahendry/vscode-acp)
(Marketplace name **ACP Client**) is the most direct client to use with Nova.

### 1. Install the extension

Install **ACP Client** from the VS Code Marketplace, or install a VSIX build
from the project's releases.

### 2. Configure Nova

Open `Settings (JSON)` and add an entry under `acp.agents`. Use the `nova`
command from your shell PATH:

```json
{
  "acp.agents": {
    "Nova": {
      "command": "nova",
      "args": ["acp"],
      "env": {}
    }
  },
  "acp.autoApprovePermissions": "ask",
  "acp.defaultWorkingDirectory": ""
}
```

Use `nova` when the VS Code extension host inherits the same PATH as your
shell. If a GUI-launched VS Code cannot find `nova`, run `which nova` in your
terminal and put that absolute path in `command` instead.

To pin a provider/model in the ACP command:

```json
{
  "acp.agents": {
    "Nova": {
      "command": "nova",
      "args": [
        "acp",
        "--provider",
        "your-provider",
        "--model",
        "your-model"
      ],
      "env": {}
    }
  }
}
```

If Nova needs a proxy or a non-default home directory, add `env`:

```json
{
  "acp.agents": {
    "Nova": {
      "command": "nova",
      "args": ["acp"],
      "env": {
        "http_proxy": "http://127.0.0.1:7890",
        "https_proxy": "http://127.0.0.1:7890",
        "HTTP_PROXY": "http://127.0.0.1:7890",
        "HTTPS_PROXY": "http://127.0.0.1:7890",
        "NOVA_HOME": "/path/to/your/.nova"
      }
    }
  }
}
```

You can also add the agent through the Command Palette command
`ACP: Add Agent Configuration`:

1. Agent name: `Nova`
2. Command: `nova`
3. Arguments (space-separated): `acp` (or `acp --provider ... --model ...`)

The interactive wizard does not prompt for `env`; add environment variables in
`settings.json` afterwards if needed.

### 3. Open and use the chat panel

From the Command Palette:

- `ACP: Open Chat Panel`
- `ACP: Connect to Agent` and select `Nova`
- `ACP: Restart Agent` after changing the agent configuration

The open workspace folder becomes the session's working directory. Leave
`acp.defaultWorkingDirectory` empty to use the current workspace, or set it to
an absolute path to pin all sessions to one directory.

Keep `acp.autoApprovePermissions` at `"ask"` unless you intentionally want all
shell and file permissions approved automatically. The extension can also
show ACP protocol traffic (`acp.logTraffic` is enabled by default) for
debugging.

### 4. Switching models and reasoning effort in the extension

Nova advertises session configuration options through ACP:

- **Model** — values are `provider:model`, for example
  `your-provider:your-model`; the extension displays Nova's configured
  provider and model names.
- **Reasoning effort** — shown when the selected model supports reasoning
  levels (`default`, `low`, `medium`, `high`, and so on).

Changing either option calls `session/set_config_option` and affects subsequent
turns in that session. The available models come from Nova's own configured and
discovered providers, not from the extension.

### 5. Troubleshooting

- No models or no response: check that the command is executable from the
  extension host, then open `ACP Client` logs and `ACP: Show Protocol Traffic`.
- Provider authentication/proxy errors: test with the same provider in the
  Nova TUI, and add proxy variables to `acp.agents.Nova.env` if VS Code was
  launched outside your shell.
- Permission prompts: keep the extension in `ask` mode; every Nova shell/tool
  approval is bridged through ACP `session/request_permission`.
- Workspace errors: confirm the workspace is trusted and that the session `cwd`
  is the intended project directory.

## Implemented ACP protocol

Nova implements ACP v1 over stdio (`use_unstable_protocol=True` so draft
methods are enabled). The Agent side implements the following methods.

### Handshake, auth, providers and quota

- `initialize` — negotiates protocol v1 and advertises capabilities.
- `auth/status` — returns `not_required` (Nova authenticates through its own
  provider configuration).
- `authenticate` — rejects unadvertised method IDs with `-32602`; Nova
  advertises no auth methods.
- `logout` — advertised as a no-op/logout capability and succeeds while
  keeping `auth/status` at `not_required`.
- `quota/status` — returns an empty pool list because Nova has no provider
  quota source.
- `providers/list`, `providers/set`, `providers/disable` — list configured
  Nova providers and apply process-scoped routing overrides (`apiType`,
  `baseUrl`, full headers) to later LLM builds. Overrides are never persisted
  to disk. Supported api types are `anthropic`, `openai`, `openai-response`
  and `ollama`.
- `ext_method` / `ext_notification` — unknown extension requests return
  `-32601`; extension notifications are ignored.

### Sessions

- `session/new` — creates a persisted Nova session bound to `cwd`.
- `session/load` — loads a persisted session and replays history through
  `session/update`; archived sessions must be unarchived first.
- `session/resume` — resumes a persisted session (same replay behavior).
- `session/list` — lists persisted root sessions; supports
  `archived=exclude|include|only` and always reports `archived` on each entry.
- `session/options` — returns modes and model/effort options before creation.
- `session/delete` — deletes a persisted Nova session and cleans session
  state.
- `session/fork` — forks a session, inheriting ACP settings such as model,
  mode, additional directories, system prompt and MCP servers unless overridden.
- `session/close` — cancels active work and releases session-scoped state.
- `session/set_title` — renames a persisted session.
- `session/status` — returns `open` when loaded on this ACP connection and
  `saved` for persisted-only sessions.
- `session/archive` / `session/unarchive` — cancel/closes active state and
  persist or clear the archived flag; unarchive never loads the session.
- `session/set_mode` — switches Nova permission mode:
  `ask`, `acceptEdits`, or `dontAsk`.
- `session/set_config_option` — switches session `model` or
  `reasoning_effort` and broadcasts updated config options.
- `session/cancel` — cancels the active prompt turn and interrupts Nova work.
- `additionalDirectories` — per-session extra roots used by prompt context,
  file tools, shell boundary checks, and Code Mode path guards.
- `systemPrompt` — supports `append` and `override` modes with text content
  blocks; changes invalidate Nova's frozen prompt cache for that session.

### Prompts and streaming updates

`session/prompt` accepts text, image, audio, embedded text resource, and
resource-link blocks:

- Text blocks are passed to Nova directly.
- Image blocks are attached to the turn as image data.
- Embedded text resources and resource links become text in the prompt.
- Audio blocks are transcribed through Nova's configured transcription provider
  and the transcript is appended to the prompt. `promptCapabilities.audio` is
  `true` only when transcription is configured.

Nova streams standard `session/update` notifications for:

- assistant message chunks (`agent_message_chunk`)
- reasoning/thought chunks (`agent_thought_chunk`)
- tool call starts/progress and edit diffs (`tool_call`, `tool_call_update`)
- plan updates
- available slash commands
- current mode and config option updates

`ask_user` is bridged to ACP form elicitation when the client advertises form
support; otherwise Nova sends the questions as text and accepts the answer in
the next prompt. `session/request_permission` is bridged to Nova approvals
with `allow_once`, `allow_always`, and `reject_once` options.

### Client filesystem and terminal capabilities

Nova currently **ignores** client-advertised `fs.readTextFile`,
`fs.writeTextFile`, and `terminal` capabilities during `initialize`. Nova's
`read`, `edit`, `write`, and `shell` tools always run locally in the Nova
process and workspace.

This is deliberate: Nova already owns a stable local shell and file toolkit,
while client-side `fs/*` / `terminal/*` handlers vary across clients (for
example, some join shell arguments unsafely or mis-map missing-file errors).
Keeping execution local avoids making Nova tool reliability depend on the
client extension implementation.

### MCP servers

`session/new`, `session/load`, `session/resume`, and `session/fork` accept ACP
`mcpServers` entries for the session only:

- stdio (`McpServerStdio`)
- streamable HTTP (`HttpMcpServer`)
- SSE (`SseMcpServer`)
- ACP-managed `AcpMcpServer` over `mcp/message`

ACP-managed servers use stateless MCP 2026-07-28 requests with per-request
metadata and no wire-level `initialize` handshake. Tools are namespaced as
`mcp__<server>__<tool>` and cleaned up on close/delete. MCP server definitions
registered by the client are not written to Nova's user config.

### Background tasks and sub-agent auto-wake

Detached background work (sub-agents, background shell commands, `code_run`) is
tracked by Nova's shared background task runtime. When a task finishes, Nova
wakes the owning parent session with a coalesced headless turn containing the
task result.

For an open ACP session, updates from that auto-woken turn are forwarded as
ordinary `session/update` notifications even after the original
`session/prompt` returned `end_turn`; keep the ACP connection open to receive
them. A new user prompt preempts an in-flight headless wake turn, and queued
wakes wait until the session is free.

- Tool approvals during a background turn are sent through
  `session/request_permission` as usual.
- `ask_user` during a background turn is rendered as text rather than opening
  an elicitation follow-up loop; reply with a new prompt to continue.
- Closing, deleting, or archiving a session cancels its active turn and drops
  adapter-side background state; queued wakes for sessions no longer open on
  the ACP connection are skipped.
- ACP does not emit `subagent_update` or child-session progress frames; only
  the parent session's wake turn is streamed.

### Known boundaries

- Nova speaks ACP over stdio only; ACP remote/HTTP transports are not built in.
- MCP-over-ACP supports Nova's tool request flow; advanced MRTR
  `input_required` results are rejected and provider progress/subscription
  notifications are accepted but not dispatched to a subscription consumer.
- Provider overrides from `providers/set` are process-scoped and disappear when
  the ACP process exits.
- `session/list` currently returns the matching sessions without cursor-based
  pagination.
- Client-advertised `fs` and `terminal` callbacks are currently ignored; Nova
  always uses its local file tools and shell.
