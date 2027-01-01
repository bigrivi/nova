# ACP Agent

Nova 可以作为 **Agent Client Protocol（ACP）Agent** 通过 JSON-RPC stdio 运行。
ACP 让编辑器和 IDE 用统一客户端驱动 Nova，而不必为每个编辑器单独实现一套插件。

实现位于 `nova/acp/`。`nova acp` 是一个 stdio 进程，不是 HTTP 服务；它继续复用
Nova 的 Agent 循环、工具、持久化、provider 配置、权限、记忆和技能。

## 快速开始 {#quick-start}

先确认 Nova 已经配置好可用的 provider 和模型（见[模型提供方](../configuration/providers.md)），
然后在终端启动：

```bash
nova acp
```

进程从 stdin 读取 JSON-RPC 帧，向 stdout 写协议帧。日志写入 Nova 日志文件
（`~/.nova/logs/nova.log`），不会污染 stdout。

常用参数：

| 参数 | 含义 |
|---|---|
| `--agent KEY` | 新会话使用的 Nova Agent key，默认 `main` |
| `--provider NAME` | 覆盖 ACP 会话使用的 provider |
| `--model NAME` | 覆盖 ACP 会话使用的模型 |
| `--effort LEVEL` | 覆盖 ACP 会话的推理强度 |

`python -m nova.acp` 等价于 `nova acp`，接受相同参数。

模型也可以在运行时通过 ACP 的 `configOptions`（`model` 与 `reasoning_effort`）按会话切换，
不必重启进程。

## 搭配 VS Code 插件 ACP Client {#vscode}

VS Code 目前没有内置 ACP 支持，最直接的方式是使用社区扩展
[`formulahendry/vscode-acp`](https://github.com/formulahendry/vscode-acp)
（Marketplace 名称为 **ACP Client**）。

### 1. 安装扩展

从 VS Code Marketplace 安装 **ACP Client**，或从项目 Release 安装 VSIX。

### 2. 配置 Nova

打开 `Settings (JSON)`，在 `acp.agents` 下添加一项，直接使用 shell PATH 里的 `nova` 命令：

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

如果 VS Code 扩展进程能继承和终端相同的 PATH，直接用 `"command": "nova"` 即可。如果从图形界面
启动的 VS Code 找不到 `nova`，先在终端执行 `which nova` 查到路径，再把该绝对路径填进
`command`。

要在启动命令里固定 provider/model：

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

如果 Nova 需要代理或自定义配置目录，补充 `env`：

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

也可以通过命令面板执行 `ACP: Add Agent Configuration` 交互式添加：

1. Agent name：`Nova`
2. Command：`nova`
3. Arguments (space-separated)：`acp`（或 `acp --provider ... --model ...`）

交互向导不会询问 `env`；需要环境变量时，完成后再到 `settings.json` 里补上。

### 3. 打开并使用聊天面板 {#vscode-usage}

在命令面板中执行：

- `ACP: Open Chat Panel`
- `ACP: Connect to Agent`，选择 `Nova`
- 修改 Agent 配置后执行 `ACP: Restart Agent`

当前打开的 workspace 文件夹会成为会话工作目录。保持 `acp.defaultWorkingDirectory` 为空即可
使用当前 workspace；也可以填绝对路径把所有会话固定到一个目录。

除非你明确希望自动批准所有 shell 和文件操作，否则保持 `acp.autoApprovePermissions` 为
`"ask"`。扩展默认开启 `acp.logTraffic`，也可以在输出面板查看 ACP 协议流量，便于排查问题。

### 4. 在插件内切换模型和推理强度 {#vscode-model-switch}

Nova 通过 ACP 暴露会话级配置项：

- **Model**：值为 `provider:model`，例如 `your-provider:your-model`；插件显示 Nova
  配置的 provider 和模型名称。
- **Reasoning effort**：当前模型声明了推理强度级别时显示（`default`、`low`、`medium`、
  `high` 等）。

切换任意选项会调用 `session/set_config_option`，并影响当前会话的后续轮次。可选模型来自
Nova 自己已配置/已发现的 provider，而不是由插件提供。

### 5. 排查问题 {#vscode-troubleshooting}

- 没有模型或没有回复：先在终端确认命令可执行，然后查看 `ACP Client` 日志与
  `ACP: Show Protocol Traffic`。
- Provider 鉴权或代理错误：先在 Nova TUI 里用同一 provider 验证；如果 VS Code 不是从终端
  启动的，把代理变量加入 `acp.agents.Nova.env`。
- 权限弹窗：保持扩展的 `ask` 模式；Nova 的 shell/工具审批通过 ACP
  `session/request_permission` 桥接。
- Workspace 报错：确认 workspace 处于可信模式，并确认会话 `cwd` 指向正确的项目目录。

## 已实现的 ACP 协议 {#protocol}

Nova 实现 ACP v1 stdio 协议（启用 `use_unstable_protocol=True` 以支持草案方法）。Agent 侧
已实现以下方法。

### 握手、认证、Provider 与配额 {#protocol-control}

- `initialize`：协商 ACP v1 并声明能力。
- `auth/status`：返回 `not_required`（Nova 通过自己的 provider 配置完成鉴权）。
- `authenticate`：因不声明认证方式，对未声明的 method ID 返回 `-32602`。
- `logout`：已声明 logout 能力；调用成功并保持 `auth/status` 为 `not_required`。
- `quota/status`：返回空配额池列表（Nova 没有 provider 配额数据源）。
- `providers/list`、`providers/set`、`providers/disable`：列出已配置的 Nova provider，
  并应用进程内路由覆盖（`apiType`、`baseUrl`、完整 headers）到之后构建的 LLM；覆盖不会写入
  磁盘。支持的 apiType 为 `anthropic`、`openai`、`openai-response`、`ollama`。
- `ext_method` / `ext_notification`：未知扩展请求返回 `-32601`，扩展通知忽略。

### 会话 {#protocol-session}

- `session/new`：创建绑定到 `cwd` 的持久化 Nova 会话。
- `session/load`：加载持久化会话并回放历史 `session/update`；归档会话需要先 unarchive。
- `session/resume`：恢复持久化会话（同样回放历史）。
- `session/list`：列出持久化根会话；支持 `archived=exclude|include|only`，每条记录都返回
  `archived`。
- `session/options`：创建会话前返回 modes 与 model/effort 选项。
- `session/delete`：删除持久化 Nova 会话并清理会话状态。
- `session/fork`：复制会话，并默认继承 model、mode、附加目录、系统提示与 MCP 服务器等设置。
- `session/close`：取消活跃工作并释放会话级状态。
- `session/set_title`：重命名持久化会话。
- `session/status`：本 ACP 连接中已加载的会话返回 `open`，仅持久化的返回 `saved`。
- `session/archive` / `session/unarchive`：取消/关闭活跃状态并持久化或清除归档标记；
  unarchive 从不加载会话。
- `session/set_mode`：切换 Nova 权限模式：`ask`、`acceptEdits`、`dontAsk`。
- `session/set_config_option`：切换会话 `model` 或 `reasoning_effort` 并广播配置更新。
- `session/cancel`：取消当前 prompt 轮次并中断 Nova 工作。
- `additionalDirectories`：按会话注册额外允许根目录，作用于提示词上下文、文件工具、
  shell 边界检查和 Code Mode 路径保护。
- `systemPrompt`：支持 `append` 和 `override` 模式（仅文本内容块）；变更时清除该会话冻结的
  系统提示缓存。

### Prompt 与流式更新 {#protocol-prompt}

`session/prompt` 支持文本、图片、音频、嵌入式文本资源和 resource link 内容块：

- 文本块直接进入 Nova prompt。
- 图片块作为本轮附件传入。
- 嵌入式文本资源和 resource link 转成 prompt 文本。
- 音频块通过 Nova 配置的转录 provider 转写，转写文本追加到 prompt。只有配置了转录时
  `promptCapabilities.audio` 才为 `true`。

Nova 通过标准 `session/update` 流式返回：

- 助手消息块（`agent_message_chunk`）
- 推理/思考块（`agent_thought_chunk`）
- 工具调用开始/进度与 edit diff（`tool_call`、`tool_call_update`）
- plan 更新
- 可用 slash command
- 当前 mode 与 config option 更新

`ask_user` 在客户端声明支持 form elicitation 时通过 ACP elicitation 交互，否则把问题作为
文本返回，并在下一次 prompt 里接收答案。`session/request_permission` 桥接到 Nova 审批，
支持 `allow_once`、`allow_always`、`reject_once`。

### 客户端文件系统与终端能力 {#protocol-client-callbacks}

Nova 目前在 `initialize` 时会**忽略**客户端声明的 `fs.readTextFile`、
`fs.writeTextFile` 与 `terminal` 能力。Nova 的 `read`、`edit`、`write` 和 `shell`
工具始终在 Nova 进程和本地 workspace 中执行。

这是有意为之：Nova 自身已有稳定的本地 shell 和文件工具，而不同客户端的
`fs/*` / `terminal/*` 回调实现差异较大（例如部分客户端会错误拼接 shell 参数，
或把“文件不存在”错误映射成内部错误）。保持本地执行可以避免 Nova 的工具可靠性依赖
客户端扩展的实现。

### MCP 服务器 {#protocol-mcp}

`session/new`、`session/load`、`session/resume`、`session/fork` 接受仅作用于该会话的 ACP
`mcpServers` 条目：

- stdio（`McpServerStdio`）
- streamable HTTP（`HttpMcpServer`）
- SSE（`SseMcpServer`）
- ACP-managed `AcpMcpServer`（通过 `mcp/message`）

ACP-managed 服务器使用带逐请求元数据的无状态 MCP 2026-07-28 请求，不在协议层发送
`initialize` 握手。工具命名为 `mcp__<server>__<tool>`，在 close/delete 时清理。客户端注册的
MCP 定义不会写入 Nova 用户配置。

### 后台任务与子 Agent 自动唤醒 {#protocol-auto-wake}

分离运行的后台任务（子 Agent、后台 shell 命令、`code_run`）由 Nova 共享的后台任务运行时
统一跟踪。任务结束后，Nova 会向所属父会话注入合并后的 headless 唤醒轮次，并把任务结果带回
父会话。

对于仍处于打开状态的 ACP 会话，即使最初的 `session/prompt` 已经返回 `end_turn`，自动唤醒
轮次中的更新仍会通过普通 `session/update` 通知推送给客户端；保持 ACP 连接打开即可接收。
用户在后台唤醒 turn 执行期间发送新 prompt 时，用户 prompt 会抢占该 headless turn；排队中的
唤醒会等待会话空闲并合并处理。

- 后台 turn 中的工具审批仍通过 `session/request_permission` 发送。
- 后台 turn 中的 `ask_user` 会以文本形式显示，不会进入 elicitation 追问循环；用户可再发送
  一条 prompt 继续会话。
- 会话关闭、删除或归档时会取消其活跃 turn，并清理 ACP 适配层中的后台状态；不再处于当前
  ACP 连接打开状态的会话，其排队唤醒会被跳过。
- ACP 暂不发送 `subagent_update` 或子会话过程更新，只转发父会话自动唤醒轮次的更新。

### 已知边界 {#protocol-boundaries}

- Nova 只实现 ACP stdio 传输，不内置 ACP remote/HTTP 传输。
- MCP-over-ACP 支持 Nova 的工具请求流程；高级 MRTR `input_required` 结果目前显式拒绝，
  provider progress/subscription 通知可以接收但不分发给订阅消费者。
- `providers/set` 的路由覆盖为进程级，ACP 进程退出后消失。
- `session/list` 当前返回匹配会话，不提供 cursor 分页。
- 当前会忽略客户端声明的 `fs` / `terminal` 回调能力；Nova 始终使用本地文件工具和 shell。
