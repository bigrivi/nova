# Server API

The Nova server is a FastAPI app created in `nova/server/app.py` and started with `nova serve`. It listens on `127.0.0.1:51789` by default and shares the same Python runtime as the TUI, frontend, and desktop shell. All paths below are relative to that host.

The TUI, `nova web` and the desktop app do not start servers of their own: they share one background backend on `server.port` (default `51789`), which records its address in `~/.nova/server.json`. The first client to start it keeps it running; the rest join it, and `nova serve` is the same server on the same port.

This page walks through the routes a client needs to carry a conversation: sessions, filesystem, models, chat, agents, and memories. The server exposes more — schedules, tasks, git, permissions, projects, MCP servers, events, speech, checkpoints, fork and compact — and `nova/server/routers/` is the authoritative list. Treat this page as the walkthrough, not the catalogue.

Base URL in development:

```text
http://127.0.0.1:51789
```

## Conventions

* JSON request and response bodies unless noted otherwise.
* Errors use standard HTTP status codes with a `{"detail": "..."}` payload.
* Paginated or list responses wrap items in an `items` array.
* Session, agent, and memory identifiers are opaque strings.

## Health and Frontend

### `GET /health`

Liveness check. Always available.

```json
{
  "status": "ok",
  "service": "nova",
  "mode": "server"
}
```

### `GET /`

Serves the built frontend when `NOVA_FRONTEND_DIST` points at an existing directory. The directory is registered with FastAPI's `app.frontend()`, so `/api/*` path operations always take priority, and a missing browser navigation path falls back to `index.html` for client-side routing. Missing assets (JS, CSS, images) still return `404`. When no frontend build is present, the route returns a JSON stub:

```json
{
  "service": "nova",
  "mode": "server"
}
```

## Sessions

### `GET /api/sessions`

List sessions. Optional query parameter `agent_key` filters to a single agent.

Response (`SessionListResponse`):

```json
{
  "items": [
    {
      "id": "01H...",
      "title": "Fix login bug",
      "updated_at": 1715000000000,
      "agent_key": "main",
      "workspace_dir": "/Users/you/project"
    }
  ]
}
```

### `GET /api/sessions/{session_id}/messages`

Returns the user-visible history for a session (`MessageListResponse`). Compacted or hidden messages are excluded.

Each `MessageRecord`:

```json
{
  "id": "msg_...",
  "session_id": "01H...",
  "role": "user | assistant | tool",
  "content": "hello",
  "tool_call_id": null,
  "tool_calls": [],
  "time_created": 1715000000000,
  "images": null,
  "reasoning_content": null,
  "reasoning_elapsed_ms": null,
  "group_id": null
}
```

### `GET /api/sessions/{session_id}/export`

Download the whole user-visible history as a file. Query parameter `format` is `md` (default) or `jsonl`; anything else is `400`, an unknown session is `404`. Markdown starts with `# {title}` and one `## {Role}` section per message (text only, images as `[image]`, each message capped at 8000 characters); JSONL emits one `{"role", "content", "time_created"}` object per line. The response carries `Content-Disposition: attachment; filename="{slug}.md|jsonl"`.

### `GET /api/sessions/{session_id}/context`

Returns token usage for a session. This is the same estimate the compaction system uses, anchored on the provider's `tokens_input` accounting when available.

Optional query parameters: `provider`, `model`. If omitted, the server resolves them from the session's agent, then falls back to the first configured provider and model.

Response:

```json
{
  "used": 48210,
  "limit": 102400,
  "percent": 47,
  "message_count": 64
}
```

* `used`: estimated tokens in the current context.
* `limit`: the compaction threshold, `model_max_tokens - reserve`, not the raw window. `reserve` is `output_reserve_tokens + summary_reserve_tokens`, capped at half the window. Using the threshold means `percent` reaches 100 at the point compaction fires rather than falling short; it can exceed 100 when the carried prefix plus growth crosses the threshold.
* `percent`: `used / limit * 100`.
* `message_count`: raw message count in the session.

### `PATCH /api/sessions/{session_id}`

Rename a session.

Request (`RenameSessionRequest`):

```json
{
  "title": "New title"
}
```

Constraints: `1 <= title.length <= 200`. Returns `SessionActionResponse`:

```json
{
  "status": "renamed",
  "session_id": "01H..."
}
```

404 if the session does not exist.

### `PUT /api/sessions/{session_id}/workspace`

Set or clear the per-session workspace directory. Pass `null` or an empty string to clear it.

Request (`UpdateSessionWorkspaceRequest`):

```json
{
  "workspace_dir": "/Users/you/project-a"
}
```

The server normalizes the path (expands `~`, resolves symlinks). Response:

```json
{
  "status": "workspace_updated",
  "session_id": "01H..."
}
```

404 if the session does not exist.

### `DELETE /api/sessions/{session_id}`

Delete a session. Optional query parameter `delete_memories` (boolean, default `false`) also removes memories linked to that session.

The delete path also cancels any in-flight or detached run for the session: it calls `terminate()` on the registered agent when present, unregisters the request-registry slot, and discards the per-session SSE replay buffer. The `delete_memories` flag only controls memory cleanup and is otherwise preserved.

Response:

```json
{
  "status": "deleted",
  "session_id": "01H..."
}
```

404 if the session does not exist.

## Filesystem

### `GET /api/fs/list`

Browse the local filesystem for the workspace picker. Optional query parameter `path`; when omitted, the server lists a sensible default.

Response (`DirectoryListing`):

```json
{
  "path": "/Users/you/project",
  "parent": "/Users/you",
  "entries": [
    { "name": "src", "path": "/Users/you/project/src" }
  ]
}
```

Errors: `404` for missing or non-directory paths, `403` for permission errors.

## Models and Providers

### `GET /api/models`

List every model across all configured providers.

Response (`ModelListResponse`):

```json
{
  "items": [
    {
      "id": "ollama:my-model",
      "provider": "ollama",
      "provider_name": "Ollama (local)",
      "model": "my-model",
      "label": "my-model",
      "tools": true
    }
  ]
}
```

`id` is `provider_key:model_key`. `tools` is true when `tools` or `toolCalling` is set in the model config.

### `GET /api/providers`

List configured providers.

Response (`ProviderListResponse`):

```json
{
  "items": [
    { "key": "ollama", "name": "Ollama (local)", "type": "ollama" }
  ]
}
```

### `POST /api/config/providers`

Add a new provider and persist it to `~/.nova/config.json`.

Request (`ProviderCreateRequest`):

```json
{
  "key": "openai",
  "type": "openai-compatible",
  "name": "OpenAI",
  "base_url": "https://api.openai.com/v1",
  "api_key": "sk-..."
}
```

* `key`: alias you will use in `agent_key:provider` references.
* `type`: one of `ollama`, `openai-compatible`, `openai-response`, `anthropic`.
* `name`, `base_url`, `api_key`: optional, empty string is allowed.

Returns the refreshed `ModelListResponse` on success. `400` on validation error.

### `POST /api/config/models`

Add a model to an existing provider.

Request (`ModelCreateRequest`):

```json
{
  "provider": "ollama",
  "model": "my-model",
  "label": "My Model",
  "tools": true
}
```

* `label`: display name, defaults to the model key.
* `tools`: whether the model can call tools (default `true`).

Returns the refreshed `ModelListResponse`. `400` on validation error (unknown provider, invalid shape).

## Chat

### `POST /api/chat`

Non-streaming chat. Sends a message, runs the agent loop to completion, and returns the final response.

Request (`ChatRequest`):

```json
{
  "session_id": "01H...",
  "message": "hello",
  "provider": "ollama",
  "model": "my-model",
  "agent_key": "main",
  "workspace_dir": "/Users/you/project",
  "metadata": {},
  "attachments": []
}
```

* `session_id`: omit or pass `null` to create a new session. The response will contain the new id.
* `provider`, `model`: optional overrides, otherwise the agent's configured model is used.
* `agent_key`: defaults to `main`.
* `workspace_dir`: per-request workspace override, normalized like the workspace endpoint.
* `attachments`: array of `AttachmentData` objects with `id`, `type` (`image` or `document`), `name`, `content_type`, and `content` parts. Images are sent as base64 data URLs, documents as text parts prepended to the prompt.

Response (`ChatResponse`):

```json
{
  "session_id": "01H...",
  "status": "completed",
  "message": "Done."
}
```

`status` is one of `completed`, `cancelled`, `input_required`, `error`.

### `POST /api/chat/stream`

Streaming chat over Server-Sent Events, compatible with the Vercel AI SDK UI message stream.

Headers on the response:

```text
Content-Type: text/event-stream
Cache-Control: no-cache
Connection: keep-alive
x-vercel-ai-ui-message-stream: v1
```

Each event is an SSE `data:` line with a JSON payload and a blank line terminator. The stream ends with `data: [DONE]`.

Example framing:

```text
data: {"type":"start","messageId":"msg_abc"}\n
\n
data: {"type":"start-step"}\n
\n
data: {"type":"text-start","id":"text_xyz"}\n
\n
data: {"type":"text-delta","id":"text_xyz","delta":"hello"}\n
\n
data: {"type":"text-end","id":"text_xyz"}\n
\n
data: {"type":"finish-step"}\n
\n
data: {"type":"finish"}\n
\n
data: [DONE]\n
\n
```

Request body is the same `ChatRequest` as `POST /api/chat`.

AI SDK UI message parts emitted by the server (from `nova/server/ai_sdk_stream.py`):

| `type` | Purpose |
|--------|---------|
| `start` | New assistant message, carries `messageId` |
| `start-step` / `finish-step` | Turn boundaries inside a multi-turn run |
| `text-start` / `text-delta` / `text-end` | Streaming text, grouped by `id` |
| `reasoning-start` / `reasoning-delta` / `reasoning-end` | Model reasoning / thinking. `reasoning-end` may include `elapsedMs` |
| `tool-input-start` / `tool-input-delta` / `tool-input-available` | Tool call announced, its argument text streamed, then the parsed `input`; each carries `toolCallId`, and start/available carry `toolName` |
| `tool-input-error` | Argument text ended but could not be decoded; carries `toolCallId`, `toolName`, `input`, `errorText` |
| `tool-output-available` | Tool result, with `toolCallId` and `output` |
| `tool-output-error` | Tool execution failed, with `toolCallId` and `errorText` |
| `tool-output-denied` | Tool never ran because approval or policy refused it, with `toolCallId` |
| `tool-approval-request` / `tool-approval-response` | Standard AI SDK approval pair, in addition to `data-nova-approval-*` |
| `data-nova-session` | Session id for a newly created session, `{"sessionId": "..."}` |
| `data-nova-approval-required` | Shell or tool approval needed. Carries `sessionId`, `requestId`, `command`, `description`, `toolName`, `toolCallId`, `rememberable`, `family`, `target`, `scriptScoped`, `dangerous`, and `workspace`. `rememberable: false` means the client must not offer to remember it; `target` is the exact path the tool is about to touch (empty for a shell command); `scriptScoped: true` means remembering covers only the inline script above the buttons; `dangerous: true` means the shell's built-in danger layer fired (display only); `workspace` is the directory the path was judged against, empty when none is active |
| `data-nova-heartbeat` | Keepalive while waiting for approval |
| `data-nova-tool-error` | Tool failure detail, `{"toolName","toolCallId","message"}` |
| `data-nova-context` | Context usage `{"used","limit","percent"}` |
| `data-nova-compaction-start` / `data-nova-compaction-end` | Compaction lifecycle, start carries `message_count` and `token_count` |
| `data-nova-input-required` | Agent asked the user a question via `ask_user` |
| `error` | Terminal error, `{"errorText": "..."}` |
| `abort` | Run was interrupted |
| `finish` | Normal completion |
| `[DONE]` | Stream terminator |

Complete tool calls execute as soon as their arguments finish streaming, while the rest of the model response may still be arriving. Independent calls can overlap (for example parallel `edit` calls on different files), while `concurrent_safe=False` tools such as `shell` serialize with other calls. A file's tool results are persisted after the assistant message in declaration order, but `tool-output-available` frames are emitted live and may appear before later `text-delta` frames or `finish-step`.

The frontend and TUI consume this stream directly. If you build a custom client, handle `data-nova-approval-required` by calling `POST /api/chat/approve`, and treat `data: [DONE]` as the end of the stream.

### `POST /api/chat/interrupt`

Interrupt the active run for a session. Works on both `active` and `detached` (client-disconnected, still-running) slots.

Request (`InterruptRequest`):

```json
{
  "session_id": "01H..."
}
```

Response (`InterruptResponse`):

```json
{
  "session_id": "01H...",
  "interrupted": true
}
```

`interrupted` is `false` if no active run was found for that session. On success the slot is unregistered (a later `POST /api/chat/stream` on the session starts a new turn instead of `409`), an `abort` frame is appended to the replay buffer, and the buffer is marked done.

### `POST /api/chat/approve`

Resolve a pending shell approval. This endpoint is currently undocumented elsewhere in the API surface and is the counterpart to the `data-nova-approval-required` SSE event.

* Query parameter: `session_id` (string, session that owns the approval).
* Body (`ApproveRequest`):

```json
{
  "request_id": "apr_...",
  "approved": true,
  "remember": false
}
```

* `request_id`: the `requestId` from the approval SSE event.
* `approved`: whether the command may run.
* `remember`: when `true`, the decision is kept for the session so identical commands do not prompt again.

Approval requests are session-bound: the server records the owning `session_id` on every approval (`ApprovalManager.pre_request(..., session_id=...)`, readable via `ApprovalManager.get_session_id_for_request(request_id)`) and `POST /api/chat/approve` only resolves when `request_id` belongs to the `session_id` query value. A cross-session resolve (or an unknown / already-consumed `request_id`) answers `404`.

Responses:

```json
{
  "status": "resolved",
  "approved": true
}
```

Errors: `404` if the approval request id is unknown, already consumed, or belongs to a different session.

Flow:

```text
client -> POST /api/chat/stream  (starts a turn that needs approval)
server -> data: {"type":"data-nova-approval-required","data":{"requestId":"apr_...","command":"rm -rf /tmp/..."}}
client -> POST /api/chat/approve?session_id=01H...  {"request_id":"apr_...","approved":true}
server -> resumes tool execution, stream continues with tool-output-available / text-delta / finish
```

### Parallel sessions + SSE resume contract

Different sessions stream concurrently; the same session never runs two turns at once.

* D1 — per-session mutual exclusion (`409`): `POST /api/chat/stream` reserves one slot per `session_id`. A second `POST` for the same session while its slot is `active` or `detached` is refused with `409 {"detail": "Session is busy: ..."}`. Different sessions are independent and never block each other.
* D2 — in-flight replay scope: each session keeps its in-flight frames in a per-session deque (bound: 500 frames). Reconnecting with a cursor inside the retained window replays exactly the frames after it (`resync=false`, gapless). An unknown cursor (future sequence, evicted sequence, negative) replays the full in-flight buffer with `resync=true` (signalled via the `x-nova-stream-resync: true` response header) so the client resets to the replayed prefix instead of assuming continuity.
* D3 — resume keys (`resume_from_seq` / `id:` / `last_seq`): the `ChatRequest` field `resume_from_seq` is the replay cursor (frame sequence to resume after; `null` starts a new turn). Every buffered SSE frame is prefixed with an `id: <sequence>` line; the JSON payload is byte-identical. `GET /api/chat/stream/status?session_id=...` reports `{"status": "active | detached | done", "last_seq": <int>}` (`404` for an unknown session stream), where `last_seq` is the latest buffered sequence for the session.
* D4 — detach-and-continue: when the HTTP client disconnects mid-stream, the server parks the slot as `detached` and the run keeps going. Reconnecting with `POST /api/chat/stream {"session_id": "...", "resume_from_seq": <last seen>}` replays missed frames and then live-tails while the run is in flight. `POST /api/chat/interrupt` aborts both `active` and `detached` runs; `DELETE /api/sessions/{session_id}` terminates the run, unregisters the slot, and discards the replay buffer.

Bounds (all fixed, no tuning knobs on the API):

| Resource | Bound |
|----------|-------|
| Per-session replay deque | 500 frames (`StreamBuffer.MAX_FRAMES`) |
| Per-connection live-tail subscriber queue | 100 frames (`CONNECTION_QUEUE_MAXSIZE`), overflow drops, never blocks the producer |
| Slot idle TTL | 30 min (`RequestRegistry.IDLE_TTL`); stream-buffer idle TTL is also 30 min |
| Terminal (`done`) slot TTL | 10 min (`RequestRegistry.TERMINAL_TTL`) |
| Reaper tick | 60 s (`RequestRegistry.REAP_INTERVAL`, started/stopped by the app lifespan) |
| Global slot cap | 1000 sessions (`RequestRegistry.MAX_SLOTS`), LRU eviction, terminal slots first |

### `GET /api/chat/stream/status`

Poll the stream state for a session without opening the SSE connection.

```text
GET /api/chat/stream/status?session_id=01H...
```

Response:

```json
{
  "status": "active",
  "last_seq": 42
}
```

* `status`: `active`, `detached`, or `done`.
* `last_seq`: latest buffered SSE sequence for the session (`id:` cursor to pass back as `resume_from_seq`).

`404` for an unknown session stream (no slot and no buffered frames).

## Agents

Agent definitions are Markdown files, not database rows (see
[Multi-Agent](../advanced/multi-agent.md)). Every response item carries `source`
(`builtin` | `user` | `project`), `hidden`, `editable_fields` (`[]` for
builtin/project agents), and `parents: []` — the old parent table is gone, and
there is no `PUT /api/agents/{key}/parents` endpoint anymore.

### `GET /api/agents`

List all agents. Optional query parameter `workspace_dir` selects the project
scope to resolve against (project agents are discovered upward from it).

Response:

```json
{
  "items": [
    {
      "key": "main",
      "name": "Nova",
      "description": "...",
      "model": "my-model",
      "provider": "ollama",
      "reasoning_effort": null,
      "tools": null,
      "posture": "full",
      "mode": "primary",
      "hidden": false,
      "workspace_dir": null,
      "source": "builtin",
      "parents": [],
      "editable_fields": []
    }
  ]
}
```

### `GET /api/agents/{key}`

Fetch a single agent. Optional `workspace_dir` query parameter, as above.
`404` if the key does not exist.

### `POST /api/agents`

Create a new agent by writing a user-level definition file
(`$NOVA_HOME/agents/<key>/IDENTITY.md`).

Query parameters: `scope` (`user` default | `project`) and `workspace_dir`.
With `?scope=project&workspace_dir=<ws>` the definition is written to the
project scope of that workspace (`<git-root or ws>/.nova/agents/<key>/`);
project scope without `workspace_dir` returns `400`, as does an invalid
`scope`. Note the query `workspace_dir` (the write target) is separate from
the body's `workspace_dir` field below (the agent's frontmatter workspace
override). Project definitions remain read-only via `PATCH`/`DELETE` (`403`).

Request (`AgentCreateRequest`):

```json
{
  "key": "researcher",
  "name": "Researcher",
  "description": "Helps with research",
  "model": "my-model",
  "provider": "ollama",
  "reasoning_effort": null,
  "tools": null,
  "workspace_dir": null,
  "posture": "full",
  "mode": "primary",
  "hidden": false
}
```

* `key`: `3-32` chars, lowercase letters, digits, and hyphens only (`^[a-z0-9-]{3,32}$`).
* `name` is required; `model`/`provider` may be left empty to inherit the route.
* `reasoning_effort`, `tools`, `workspace_dir`, `posture` (`full` | `read_only`),
  `mode` (`primary` | `subagent`), `hidden`: optional.

`400` on bad key shape, `409` if the key already exists.

### `POST /api/agents/import`

Import a Markdown agent definition as a user-level file. The body is the
`IDENTITY.md` content (frontmatter plus persona); `key` is optional when the
Markdown names one. `400` on an invalid definition, `409` if the key already
exists.

Query parameters: `scope` (`user` default | `project`) and `workspace_dir`.
With `?scope=project&workspace_dir=<ws>` the import writes to project scope;
conflicts are checked against the project scope only (`409` on an existing
project file, while shadowing a user key is allowed), and the returned agent
carries `source: "project"`. Project scope without `workspace_dir` returns
`400`. The CLI equivalent is
`nova agent-import --scope project --workspace . file.md`.

Request:

```json
{
  "content": "---\nname: Researcher\nmode: subagent\n---\nYou research.",
  "key": "researcher"
}
```

### `DELETE /api/agents/{key}`

Delete an agent's user definition directory. Optional `workspace_dir` query
parameter, as above. The `main` agent and other builtin agents cannot be
deleted (`400`); an agent that exists only in project scope is read-only here
(`403`). `404` if the key does not exist.

Response:

```json
{
  "status": "deleted",
  "key": "researcher"
}
```

### `PATCH /api/agents/{key}`

Update `model`, `provider`, and optionally `reasoning_effort` in an agent's
definition frontmatter. User scope only: builtin and project agents return
`403`. Optional `workspace_dir` query parameter, as above.

Request:

```json
{
  "model": "my-model",
  "provider": "ollama",
  "reasoning_effort": "high"
}
```

`model` and `provider` are required (`400` otherwise). `404` if the agent does
not exist. Returns the updated agent object.

## Memories

### `GET /api/memories`

List memories. Optional query parameter `session_id`: when provided, returns memories linked to that session. When omitted, returns up to 50 memories across all scopes.

Response (`MemoryListResponse`):

```json
{
  "items": [
    {
      "id": "mem_...",
      "key": "project-conventions",
      "scope": "project",
      "memory_type": "fact",
      "summary": "Uses Bun for the TUI",
      "content": "The TUI uses Bun and OpenTUI...",
      "tags": ["tui"],
      "session_id": null,
      "created_at": 1715000000000,
      "updated_at": 1715000000000
    }
  ]
}
```

`scope` is one of `user`, `project`, `session`, `agent`, or `all` (filter only). `memory_type` is one of `fact`, `preference`, `decision`, `context`.

### `DELETE /api/memories/{memory_id}`

Delete a memory by id.

Response (`MemoryActionResponse`):

```json
{
  "status": "deleted",
  "memory_id": "mem_..."
}
```

`404` if the memory does not exist.

## ACP Agent (`nova acp`)

See [ACP Agent](../acp/index.md) for the full setup guide, VS Code ACP Client
configuration, and complete protocol coverage.

Nova can also run as an **Agent Client Protocol** agent over JSON-RPC stdio
instead of HTTP:

```bash
nova acp [--agent KEY] [--provider NAME] [--model NAME]
# equivalent: python -m nova.acp ...
```

- `initialize` negotiates ACP v1; `session/new` creates a Nova session bound to the client's `cwd`; `session/prompt` runs a Nova turn and streams ACP `session/update` notifications (message chunks, thought chunks, tool calls with edit diffs). Text, image and embedded text-resource prompt blocks are supported.
- `session/request_permission` is bridged to Nova approvals (allow once/always, reject); `session/cancel` interrupts the turn; Nova permission modes map to ACP modes (`ask`, `acceptEdits`, `dontAsk`); `configOptions` exposes Nova's selectable models via `session/set_config_option`.
- `ask_user` uses ACP form elicitation when the client advertises it and feeds the answers into a follow-up Nova turn; clients without elicitation get the questions as text.
- When the client advertises `fs.readTextFile` / `fs.writeTextFile`, Nova's `read`, `edit` and `write` tools call the client's `fs/read_text_file` and `fs/write_text_file` callbacks; otherwise they use the local workspace.
- When the client advertises `terminal`, Nova's `shell` tool runs through `terminal/create`, polls `terminal/output`, waits with `terminal/wait_for_exit`, and calls `terminal/kill` + `terminal/release` on cancel or completion.
- ACP `mcpServers` passed to `session/new` / `load` / `resume` / `fork` are registered for that session only over stdio, HTTP, SSE or ACP-managed `mcp/message`; tools are namespaced as `mcp__<server>__<tool>` and cleaned up on close/delete. ACP-managed servers use stateless MCP 2026-07-28 requests with per-request metadata and no wire-level `initialize` handshake.
- ACP `systemPrompt` supports `append` and `override` modes (text blocks only), applied per session and invalidating the frozen prompt cache on change.
- ACP `additionalDirectories` are registered per session as extra allowed roots for file tools and shell workspace-bound checks, and advertised via `sessionCapabilities.additionalDirectories`.
- `session/load` and `resume` replay persisted user/assistant messages, images, thoughts and tool calls via `session/update` before returning; `list` and `close` reuse persisted Nova sessions. Logs go to the Nova log file, not stdout.
- `session/status` reports `open` for sessions loaded on this ACP connection and `saved` for persisted-only sessions. `session/archive` cancels active work, closes runtime state, and marks the session archived; `session/unarchive` clears the flag without loading it. `session/list` supports `archived=exclude|include|only` and reports `archived` on every session; loading an archived session is rejected until it is unarchived.
- ACP `auth/status` is advertised and reports `not_required`; `quota/status` is advertised and returns an empty pool snapshot because Nova has no provider quota source. `auth.logout` is advertised; `logout` is a no-op preserving `not_required`, while `authenticate` rejects unadvertised method IDs with `-32602` because Nova advertises no auth methods.
- ACP `providers/list`, `providers/set` and `providers/disable` expose configured Nova providers, apply process-scoped routing overrides (`apiType`, `baseUrl`, full headers) to subsequent LLM builds, and never persist headers or overrides to disk. Supported api types are `anthropic`, `openai`, `openai-response` and `ollama`; disabling an unknown provider is a no-op.
- Prompt audio blocks are supported when a transcription provider is configured: Nova transcribes the base64 audio through the configured transcription endpoint and appends the transcript to the prompt. `promptCapabilities.audio` reflects whether transcription is configured.
