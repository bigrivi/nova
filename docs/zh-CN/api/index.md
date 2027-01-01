# 服务端 API

Nova 服务端是一个在 `nova/server/app.py` 里创建的 FastAPI 应用，用 `nova serve` 启动。
它默认监听 `127.0.0.1:51789`（`server.port` 可改），和 TUI、前端、桌面外壳共用同一套
Python 运行时。TUI、`nova web` 和桌面端不各起一个后端：它们共用跑在 `server.port` 上的
那一个，地址记在 `~/.nova/server.json`，先起的那个留着它，其余附着。下面所有路径都相对
该主机。

本页走一遍客户端承载一次对话所需的接口：会话、文件系统、模型、对话、Agent 和记忆。服务端还暴露了更多——定时任务、后台任务、git、权限、项目、MCP 服务、事件、语音、检查点、fork 与 compact——权威列表见 `nova/server/routers/`。把本页当作讲解，而不是目录。

开发时的 Base URL：

```text
http://127.0.0.1:51789
```

## 约定

* 除非另有说明，请求和响应体都是 JSON。
* 错误使用标准 HTTP 状态码，载荷为 `{"detail": "..."}`。
* 分页或列表响应把条目包在一个 `items` 数组里。
* 会话、Agent 和记忆的标识符是不透明字符串。

## 健康检查与前端

### `GET /health`

存活检查。始终可用。

```json
{
  "status": "ok",
  "service": "nova",
  "mode": "server"
}
```

### `GET /`

当 `NOVA_FRONTEND_DIST` 指向一个存在的目录时，托管构建好的前端。该目录用 FastAPI 的
`app.frontend()` 注册，所以 `/api/*` 路径操作始终优先，浏览器导航到缺失的路径会回退到
`index.html` 以支持客户端路由。缺失的资源（JS、CSS、图片）仍然返回 `404`。没有前端构建
产物时，该路由返回一个 JSON 占位：

```json
{
  "service": "nova",
  "mode": "server"
}
```

## 会话

### `GET /api/sessions`

列出会话。可选查询参数 `agent_key`，用来筛选单个 Agent。

响应（`SessionListResponse`）：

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

返回某个会话的用户可见历史（`MessageListResponse`）。被压缩或隐藏的消息被排除。

每条 `MessageRecord`：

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

### `GET /api/sessions/{session_id}/context`

返回某个会话的 token 用量。这和压缩系统用的是同一个估算，在可用时锚定提供方的
`tokens_input` 计数。

可选查询参数：`provider`、`model`。省略时，服务端从会话的 Agent 解析它们，再回退到第一个
配置的提供方和模型。

响应：

```json
{
  "used": 48210,
  "limit": 102400,
  "percent": 47,
  "message_count": 64
}
```

* `used`：当前上下文中的估算 token 数。
* `limit`：压缩阈值 `model_max_tokens - reserve`，不是原始窗口。`reserve` 是
  `output_reserve_tokens + summary_reserve_tokens`，上限为窗口的一半。用阈值意味着
  `percent` 在压缩触发的那一刻正好到 100，而不会提前停下；当携带的前缀加上增长越过阈值
  时，它可以超过 100。
* `percent`：`used / limit * 100`。
* `message_count`：会话中的原始消息数。

### `PATCH /api/sessions/{session_id}`

重命名会话。

请求（`RenameSessionRequest`）：

```json
{
  "title": "New title"
}
```

约束：`1 <= title.length <= 200`。返回 `SessionActionResponse`：

```json
{
  "status": "renamed",
  "session_id": "01H..."
}
```

会话不存在时返回 404。

### `PUT /api/sessions/{session_id}/workspace`

设置或清除会话级工作区目录。传 `null` 或空字符串来清除。

请求（`UpdateSessionWorkspaceRequest`）：

```json
{
  "workspace_dir": "/Users/you/project-a"
}
```

服务端会规范化路径（展开 `~`、解析符号链接）。响应：

```json
{
  "status": "workspace_updated",
  "session_id": "01H..."
}
```

会话不存在时返回 404。

### `DELETE /api/sessions/{session_id}`

删除会话。可选查询参数 `delete_memories`（布尔，默认 `false`）会同时移除关联到该会话的
记忆。

删除路径还会取消该会话任何进行中或 detached 的运行：存在时对已注册的 Agent 调用
`terminate()`，注销请求注册表槽位，并丢弃该会话的 SSE 重放缓冲。`delete_memories` 标志
只控制记忆清理，其余部分照旧。

响应：

```json
{
  "status": "deleted",
  "session_id": "01H..."
}
```

会话不存在时返回 404。

## 文件系统

### `GET /api/fs/list`

为工作区选择器浏览本地文件系统。可选查询参数 `path`；省略时，服务端列出一个合理的默认值。

响应（`DirectoryListing`）：

```json
{
  "path": "/Users/you/project",
  "parent": "/Users/you",
  "entries": [
    { "name": "src", "path": "/Users/you/project/src" }
  ]
}
```

错误：路径缺失或不是目录返回 `404`，权限错误返回 `403`。

## 模型与提供方

### `GET /api/models`

列出所有已配置提供方下的每个模型。

响应（`ModelListResponse`）：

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

`id` 是 `provider_key:model_key`。模型配置里设了 `tools` 或 `toolCalling` 时，`tools` 为
true。

### `GET /api/providers`

列出已配置的提供方。

响应（`ProviderListResponse`）：

```json
{
  "items": [
    { "key": "ollama", "name": "Ollama (local)", "type": "ollama" }
  ]
}
```

### `POST /api/config/providers`

新增一个提供方并持久化到 `~/.nova/config.json`。

请求（`ProviderCreateRequest`）：

```json
{
  "key": "openai",
  "type": "openai-compatible",
  "name": "OpenAI",
  "base_url": "https://api.openai.com/v1",
  "api_key": "sk-..."
}
```

* `key`：你在 `agent_key:provider` 引用里使用的别名。
* `type`：`ollama`、`openai-compatible`、`openai-response`、`anthropic` 之一。
* `name`、`base_url`、`api_key`：可选，允许空字符串。

成功时返回刷新后的 `ModelListResponse`。校验错误返回 `400`。

### `POST /api/config/models`

给一个已有的提供方添加模型。

请求（`ModelCreateRequest`）：

```json
{
  "provider": "ollama",
  "model": "my-model",
  "label": "My Model",
  "tools": true
}
```

* `label`：显示名，默认为模型键。
* `tools`：模型是否能调用工具（默认 `true`）。

返回刷新后的 `ModelListResponse`。校验错误（未知提供方、结构非法）返回 `400`。

## 聊天

### `POST /api/chat`

非流式聊天。发一条消息，把 Agent 循环跑到结束，返回最终响应。

请求（`ChatRequest`）：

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

* `session_id`：省略或传 `null` 会创建一个新会话。响应里会带上新的 id。
* `provider`、`model`：可选覆盖，否则用 Agent 配置的模型。
* `agent_key`：默认 `main`。
* `workspace_dir`：按请求的工作区覆盖，规范化方式同工作区端点。
* `attachments`：`AttachmentData` 对象数组，带 `id`、`type`（`image` 或 `document`）、
  `name`、`content_type` 和 `content` 部分。图片以 base64 data URL 发送，文档以文本部分
  前置到提示词里。

响应（`ChatResponse`）：

```json
{
  "session_id": "01H...",
  "status": "completed",
  "message": "Done."
}
```

`status` 是 `completed`、`cancelled`、`input_required`、`error` 之一。

### `POST /api/chat/stream`

基于 Server-Sent Events 的流式聊天，兼容 Vercel AI SDK UI message stream。

响应头：

```text
Content-Type: text/event-stream
Cache-Control: no-cache
Connection: keep-alive
x-vercel-ai-ui-message-stream: v1
```

每个事件是一条带 JSON 载荷的 SSE `data:` 行，以一个空行结束。流以 `data: [DONE]` 结束。

帧示例：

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

请求体和 `POST /api/chat` 是同一个 `ChatRequest`。

服务端发出的 AI SDK UI message part（来自 `nova/server/ai_sdk_stream.py`）：

| `type` | 用途 |
|--------|---------|
| `start` | 新的 assistant 消息，携带 `messageId` |
| `start-step` / `finish-step` | 多轮运行内部的轮次边界 |
| `text-start` / `text-delta` / `text-end` | 流式文本，按 `id` 分组 |
| `reasoning-start` / `reasoning-delta` / `reasoning-end` | 模型推理 / 思考。`reasoning-end` 可能带 `elapsedMs` |
| `tool-input-start` / `tool-input-delta` / `tool-input-available` | 宣布工具调用、流式参数文本，以及解析后的 `input`；均带 `toolCallId`，start/available 还带 `toolName` |
| `tool-input-error` | 参数文本结束但无法解析；带 `toolCallId`、`toolName`、`input`、`errorText` |
| `tool-output-available` | 工具结果，带 `toolCallId` 和 `output` |
| `tool-output-error` | 工具执行失败，带 `toolCallId` 和 `errorText` |
| `tool-output-denied` | 审批或策略拒绝，工具未执行；带 `toolCallId` |
| `tool-approval-request` / `tool-approval-response` | 标准 AI SDK 审批帧，与 `data-nova-approval-*` 并存 |
| `data-nova-session` | 新建会话的 id，`{"sessionId": "..."}` |
| `data-nova-approval-required` | 需要 shell 或工具审批。携带 `sessionId`、`requestId`、`command`、`description`、`toolName`、`toolCallId`、`rememberable`、`family`、`target`、`scriptScoped`、`dangerous` 和 `workspace`。`rememberable: false` 表示客户端不能提供「记住」；`target` 是工具即将触碰的精确路径（shell 命令为空）；`scriptScoped: true` 表示记住只覆盖按钮上方那段行内脚本；`dangerous: true` 表示 shell 内置危险层触发（仅展示）；`workspace` 是路径被判定的工作区，没有活动工作区时为空 |
| `data-nova-heartbeat` | 等待审批期间的心跳 |
| `data-nova-tool-error` | 工具失败详情，`{"toolName","toolCallId","message"}` |
| `data-nova-context` | 上下文用量 `{"used","limit","percent"}` |
| `data-nova-compaction-start` / `data-nova-compaction-end` | 压缩生命周期，start 携带 `message_count` 和 `token_count` |
| `data-nova-input-required` | Agent 通过 `ask_user` 向用户提问 |
| `error` | 终止性错误，`{"errorText": "..."}` |
| `abort` | 运行被中断 |
| `finish` | 正常完成 |
| `[DONE]` | 流终止符 |

工具调用的参数一旦在流中完整，就会立即执行，不必等待整段模型响应结束；独立工具可以并发执行
（例如针对不同文件的并行 `edit`），而 `concurrent_safe=False` 的工具（如 `shell`）会与其他调用串行。
工具结果按声明顺序在 assistant 消息之后落库，但 `tool-output-available` 帧会实时发出，可能出现在后续
`text-delta` 或 `finish-step` 之前。

前端和 TUI 直接消费这个流。如果你要写自定义客户端，遇到 `data-nova-approval-required`
时调用 `POST /api/chat/approve`，并把 `data: [DONE]` 当作流的结束。

### `POST /api/chat/interrupt`

中断某个会话的活动运行。对 `active` 和 `detached`（客户端断开但仍在运行）槽位都有效。

请求（`InterruptRequest`）：

```json
{
  "session_id": "01H..."
}
```

响应（`InterruptResponse`）：

```json
{
  "session_id": "01H...",
  "interrupted": true
}
```

如果该会话没有找到活动运行，`interrupted` 为 `false`。成功时槽位被注销（之后对该会话的
`POST /api/chat/stream` 会开启新一轮，而不是返回 `409`），一个 `abort` 帧被追加到重放缓冲，
缓冲被标记为完成。

### `POST /api/chat/approve`

解决一个待处理的 shell 审批。这个端点在 API 其他文档里没有记录，它是
`data-nova-approval-required` SSE 事件的对应端。

* 查询参数：`session_id`（字符串，拥有该审批的会话）。
* 请求体（`ApproveRequest`）：

```json
{
  "request_id": "apr_...",
  "approved": true,
  "remember": false
}
```

* `request_id`：审批 SSE 事件里的 `requestId`。
* `approved`：该命令是否可以运行。
* `remember`：为 `true` 时，决定会为该会话保留，相同的命令不再弹窗。

审批请求是会话绑定的：服务端在每次审批上记录所属的 `session_id`
（`ApprovalManager.pre_request(..., session_id=...)`，可通过
`ApprovalManager.get_session_id_for_request(request_id)` 读取），而
`POST /api/chat/approve` 只在 `request_id` 属于 `session_id` 查询值时才解决。跨会话解决
（或未知 / 已被消费的 `request_id`）返回 `404`。

响应：

```json
{
  "status": "resolved",
  "approved": true
}
```

错误：审批请求 id 未知、已被消费，或属于另一个会话时返回 `404`。

流程：

```text
client -> POST /api/chat/stream  （开启一个需要审批的轮次）
server -> data: {"type":"data-nova-approval-required","data":{"requestId":"apr_...","command":"rm -rf /tmp/..."}}
client -> POST /api/chat/approve?session_id=01H...  {"request_id":"apr_...","approved":true}
server -> 恢复工具执行，流继续发 tool-output-available / text-delta / finish
```

### 并行会话 + SSE 恢复契约

不同会话并发流式；同一个会话绝不会同时跑两轮。

* D1 —— 会话级互斥（`409`）：`POST /api/chat/stream` 为每个 `session_id` 保留一个槽位。
  同一会话的槽位处于 `active` 或 `detached` 时，第二次 `POST` 被拒，返回
  `409 {"detail": "Session is busy: ..."}`。不同会话相互独立，绝不互相阻塞。
* D2 —— 进行中重放范围：每个会话把它的进行中帧存在一个会话级 deque 里（上限 500 帧）。
  用落在保留窗口内的游标重连，会精确重放它之后的帧（`resync=false`，无缺口）。未知游标
  （未来序号、已被淘汰的序号、负数）会以 `resync=true` 重放整个进行中缓冲（通过响应头
  `x-nova-stream-resync: true` 告知），这样客户端重置到重放前缀，而不是假设连续性。
* D3 —— 恢复键（`resume_from_seq` / `id:` / `last_seq`）：`ChatRequest` 的
  `resume_from_seq` 字段是重放游标（在此帧序号之后恢复；`null` 开启新一轮）。每个被缓冲的
  SSE 帧前面都有一行 `id: <sequence>`；JSON 载荷逐字节相同。
  `GET /api/chat/stream/status?session_id=...` 报告
  `{"status": "active | detached | done", "last_seq": <int>}`（未知会话流返回 `404`），
  其中 `last_seq` 是该会话最新的已缓冲序号。
* D4 —— 分离并继续：HTTP 客户端在流中途断开时，服务端把槽位停放为 `detached`，运行继续。
  用 `POST /api/chat/stream {"session_id": "...", "resume_from_seq": <last seen>}` 重连会
  重放错过的帧，然后在运行进行中时实时续传。`POST /api/chat/interrupt` 中止 `active` 和
  `detached` 两种运行；`DELETE /api/sessions/{session_id}` 终止运行、注销槽位并丢弃重放
  缓冲。

边界（全部固定，API 上没有调优旋钮）：

| 资源 | 上限 |
|----------|-------|
| 会话级重放 deque | 500 帧（`StreamBuffer.MAX_FRAMES`） |
| 每连接实时续传订阅队列 | 100 帧（`CONNECTION_QUEUE_MAXSIZE`），溢出即丢，绝不阻塞生产者 |
| 槽位空闲 TTL | 30 分钟（`RequestRegistry.IDLE_TTL`）；流缓冲空闲 TTL 也是 30 分钟 |
| 终止（`done`）槽位 TTL | 10 分钟（`RequestRegistry.TERMINAL_TTL`） |
| 回收器 tick | 60 秒（`RequestRegistry.REAP_INTERVAL`，由应用 lifespan 启动/停止） |
| 全局槽位上限 | 1000 个会话（`RequestRegistry.MAX_SLOTS`），LRU 淘汰，终止槽位优先 |

### `GET /api/chat/stream/status`

不打开 SSE 连接，轮询某个会话的流状态。

```text
GET /api/chat/stream/status?session_id=01H...
```

响应：

```json
{
  "status": "active",
  "last_seq": 42
}
```

* `status`：`active`、`detached` 或 `done`。
* `last_seq`：该会话最新的已缓冲 SSE 序号（作为 `resume_from_seq` 传回的 `id:` 游标）。

未知会话流（没有槽位也没有缓冲帧）返回 `404`。

## Agent

Agent 定义是 Markdown 文件，不再是数据库行（见[多 Agent](../advanced/multi-agent.md)）。
每个响应条目都带 `source`（`builtin` | `user` | `project`）、`hidden`、
`editable_fields`（builtin/project 的 Agent 为 `[]`）和 `parents: []`——旧的父子表已
删除，`PUT /api/agents/{key}/parents` 端点也不再存在。

### `GET /api/agents`

列出所有 Agent。可选查询参数 `workspace_dir` 选择解析时用的 project 作用域
（project Agent 从该目录向上发现）。

响应：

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

获取单个 Agent。可选 `workspace_dir` 查询参数，同上。key 不存在时返回 `404`。

### `POST /api/agents`

通过写入 user 级定义文件（`$NOVA_HOME/agents/<key>/IDENTITY.md`）创建一个新 Agent。

查询参数：`scope`（默认 `user` | `project`）与 `workspace_dir`。带
`?scope=project&workspace_dir=<ws>` 时写入该工作区的 project 作用域
（`<git 根或 ws>/.nova/agents/<key>/`）；project 作用域不带 `workspace_dir`
返回 `400`，`scope` 非法同样返回 `400`。注意查询参数 `workspace_dir`（写入
目标）与下方请求体的 `workspace_dir` 字段（Agent 的 frontmatter 工作区覆盖）
相互独立。project 定义通过 `PATCH`/`DELETE` 仍只读（`403`）。

请求（`AgentCreateRequest`）：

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

* `key`：`3-32` 个字符，只允许小写字母、数字和连字符（`^[a-z0-9-]{3,32}$`）。
* `name` 必填；`model`/`provider` 可留空以跟随路由。
* `reasoning_effort`、`tools`、`workspace_dir`、`posture`（`full` | `read_only`）、
  `mode`（`primary` | `subagent`）、`hidden`：可选。

key 形状非法返回 `400`，key 已存在返回 `409`。

### `POST /api/agents/import`

把一份 Markdown Agent 定义导入为 user 级文件。正文即 `IDENTITY.md` 内容
（frontmatter 加人格）；Markdown 里已声明 key 时 `key` 可省略。定义不合法
返回 `400`，key 已存在返回 `409`。

查询参数：`scope`（默认 `user` | `project`）与 `workspace_dir`。带
`?scope=project&workspace_dir=<ws>` 时导入到 project 作用域；冲突仅按
project 作用域判定（已有 project 文件返回 `409`，覆盖同名 user key 则允许），
返回的 Agent 带 `source: "project"`。project 作用域不带 `workspace_dir`
返回 `400`。对应的命令行是
`nova agent-import --scope project --workspace . file.md`。

请求：

```json
{
  "content": "---\nname: Researcher\nmode: subagent\n---\nYou research.",
  "key": "researcher"
}
```

### `DELETE /api/agents/{key}`

删除一个 Agent 的 user 定义目录。可选 `workspace_dir` 查询参数，同上。`main` 与其他
builtin Agent 不能删除（`400`）；只存在于 project 作用域的 Agent 在这里只读
（`403`）。key 不存在时返回 `404`。

响应：

```json
{
  "status": "deleted",
  "key": "researcher"
}
```

### `PATCH /api/agents/{key}`

更新 Agent 定义 frontmatter 的 `model`、`provider` 及可选的 `reasoning_effort`。
仅限 user 作用域：builtin 与 project 的 Agent 返回 `403`。可选 `workspace_dir`
查询参数，同上。

请求：

```json
{
  "model": "my-model",
  "provider": "ollama",
  "reasoning_effort": "high"
}
```

`model` 和 `provider` 都必填（否则 `400`）。Agent 不存在时返回 `404`。
返回更新后的 Agent 对象。

## 记忆

### `GET /api/memories`

列出记忆。可选查询参数 `session_id`：提供时返回关联到该会话的记忆；省略时返回跨所有
作用域的最多 50 条记忆。

响应（`MemoryListResponse`）：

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

`scope` 是 `user`、`project`、`session`、`agent` 或 `all`（仅作筛选）之一。`memory_type`
是 `fact`、`preference`、`decision`、`context` 之一。

### `DELETE /api/memories/{memory_id}`

按 id 删除一条记忆。

响应（`MemoryActionResponse`）：

```json
{
  "status": "deleted",
  "memory_id": "mem_..."
}
```

记忆不存在时返回 `404`。

## ACP Agent（`nova acp`）

完整用法、VS Code ACP Client 配置和协议覆盖见 [ACP Agent](../acp/index.md)。

Nova 也可以作为 **Agent Client Protocol** Agent 通过 JSON-RPC stdio 运行，而不只是 HTTP：

```bash
nova acp [--agent KEY] [--provider NAME] [--model NAME]
# 等价：python -m nova.acp ...
```

- `initialize` 协商 ACP v1；`session/new` 创建绑定到客户端 `cwd` 的 Nova 会话；`session/prompt` 运行一轮 Nova 并向客户端流式发送 ACP `session/update`（消息块、思考块、工具调用及 edit diff）。支持文本、图片和嵌入式文本资源 prompt 内容块。
- `session/request_permission` 桥接到 Nova 审批（allow once/always、reject）；`session/cancel` 中断当前轮次；Nova 权限模式映射为 ACP modes（`ask`、`acceptEdits`、`dontAsk`）；`configOptions` 通过 `session/set_config_option` 暴露并可切换 Nova 模型。
- 客户端声明支持时，`ask_user` 使用 ACP form elicitation 收集答案并自动进入下一轮 Nova turn；不支持时以文本展示问题。
- 客户端声明 `fs.readTextFile` / `fs.writeTextFile` 时，Nova 的 `read`、`edit`、`write` 工具通过 `fs/read_text_file`、`fs/write_text_file` 回调访问文件；否则使用本地 workspace。
- 客户端声明 `terminal` 时，Nova 的 `shell` 工具通过 `terminal/create` 启动命令、`terminal/output` 轮询输出、`terminal/wait_for_exit` 等待退出，并在取消或完成后调用 `terminal/kill` 与 `terminal/release`。
- `session/new` / `load` / `resume` / `fork` 传入的 ACP `mcpServers` 按会话注册，支持 stdio、HTTP、SSE 与 ACP-managed `mcp/message` 传输；工具命名为 `mcp__<server>__<tool>`，在 close/delete 时清理。ACP-managed 服务器使用带逐请求元数据的无状态 MCP 2026-07-28 请求，不在协议层发送 `initialize` 握手。
- ACP `systemPrompt` 支持 `append` 与 `override` 模式（仅文本内容块），按会话生效，变更时清除冻结的系统提示缓存。
- ACP `additionalDirectories` 按会话注册为额外的允许根目录，参与文件工具与 shell 的工作区边界判断，并通过 `sessionCapabilities.additionalDirectories` 声明。
- `session/load` 与 `resume` 在返回前通过 `session/update` 回放持久化的用户/助手消息、图片、思考过程与工具调用；`list`、`close` 复用已持久化会话。日志写入 Nova 日志文件，不污染 stdout。
- `session/status` 对本连接已加载的会话返回 `open`，对仅持久化的会话返回 `saved`。`session/archive` 取消活跃工作、关闭运行时状态并标记归档；`session/unarchive` 仅清除标记而不加载会话。`session/list` 支持 `archived=exclude|include|only` 并在每条记录上返回 `archived`；归档会话在解除归档前拒绝 load/resume。
- ACP `auth/status` 已声明并返回 `not_required`；`quota/status` 已声明并返回空配额快照（Nova 没有 provider 配额数据源）。`auth.logout` 已声明；`logout` 为幂等空操作并保持 `not_required`，`authenticate` 因 Nova 不声明任何认证方式而以 `-32602` 拒绝未声明的 method ID。
- ACP `providers/list`、`providers/set`、`providers/disable` 暴露已配置的 Nova provider，支持进程内路由覆盖（`apiType`、`baseUrl`、完整 headers），并对之后构建的 LLM 生效，不把 headers 或覆盖持久化到磁盘。支持的 apiType 为 `anthropic`、`openai`、`openai-response`、`ollama`；禁用未知 provider 是成功的空操作。
- 配置了转录 provider 时支持 Prompt 音频块：Nova 通过已配置的转录端点转写 base64 音频并把文本加入 prompt；`promptCapabilities.audio` 反映当前是否配置了转录。
