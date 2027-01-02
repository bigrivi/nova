# 插件

插件把 agent、技能（skill）、提示词片段和工具打成一个可安装的包。一个插件
就是 `$NOVA_HOME/plugins/<name>/` 下的一个目录，里面有一个 `plugin.toml`
清单文件和一个定义了 `register(ctx)` 函数的 `plugin.py` 文件。Nova 启动时
会扫描发现插件（`nova/plugins/manager.py`），用 importlib 逐个加载，并把
它们注册的内容 seed 到你的 Nova home 里。某个插件加载失败时只会跳过它并
告警，其余插件照常加载，进程不受影响。

想了解插件可以添加的各类元素，请看[技能](skills/index.md)与
[多 Agent](advanced/multi-agent.md)。

## 目录结构

```text
$NOVA_HOME/plugins/my-plugin/
  plugin.toml          # 清单：name、version、enabled、requires_nova
  plugin.py            # 定义 register(ctx)
  agents.json          # 可选，agent 数据（格式由插件自定）
  orchestration.md     # 可选，要注册的提示词 markdown
  skills/              # 可选，技能目录
  README.md            # 可选，`plugins new` 脚手架会生成
```

参考示例是 `oh-my-nova-slim` 插件包：`plugin.toml` + `plugin.py` +
`agents.json` + `orchestration.md` + `skills`，还自带一个 `delegate_lanes`
工具。

## plugin.toml

```toml
name = "my-plugin"
version = "0.1.0"
enabled = true
requires_nova = ">=0.1.0"
sensitive = ["api_key"]

[settings]
timeout = 30
```

`enabled = false` 会跳过该插件。`requires_nova` 与当前 Nova 版本不匹配的
插件也会被跳过。`[settings]` 放普通的默认键值对，顶层 `sensitive` 列出
视为密钥的键。

## 插件配置 {#plugin-settings}

在 `register(ctx)` 里读 `ctx.options`（dict）：

```python
timeout = ctx.options.get("timeout", 30)
```

覆盖顺序（从低到高）：

1. 清单 `[settings]` 默认值。
2. `config.json` 的 `plugin_settings.<plugin>`（只收非敏感键）。
3. 敏感键只来自 `~/.nova/.plugin-secrets.json`
   （`{plugin: {key: value}}`，0600 权限）。`config.json` 里同名的敏感键
   会被忽略。

## 目录 bundle（免代码） {#bundle}

**没有 `plugin.py`** 的插件目录也可以按目录结构声明式加载（存在 `plugin.py`
时以代码为准，bundle 文件被忽略）：

```text
$NOVA_HOME/plugins/<name>/
  plugin.toml
  skills/<skill>/SKILL.md    # 每个子目录一个 skill
  agents/<agent>.md          # 每个 Markdown 文件一个 agent（frontmatter + body）
  hooks.json                 # 声明式 tool hooks
  mcp.json                   # MCP server 配置
```

- `agents/<stem>.md`：key 取文件名 stem；frontmatter 给 name/description/posture/mode；
  body 作为 `IDENTITY.md`。
- `hooks.json`：JSON 数组（或 `{"hooks": [...]}`），元素为
  `{"event":"tool.before","match":"shell","deny":"reason"}` 或
  `{"event":"tool.after","match":"read","content_replace":[["old","new"]]}`；
  非法元素会被跳过并告警。
- `mcp.json`：`{ "<server>": { ...config... } }`，形状同 config.json 的
  `mcp_servers`；与 config 合并，同名时 settings 优先。

## register(ctx)

`plugin.py` 必须定义 `register(ctx)`。上下文对象（`PluginContext`，
`nova/plugins/context.py`）提供以下方法（`ctx.options` 是解析后的插件配置
dict 属性，见上文"插件配置"）：

| 方法 | 签名 / 说明 |
|---|---|
| `register_agent` | `register_agent(spec: AgentSpec) -> None`；先校验 `model` 形状 |
| `register_skill` | `register_skill(spec: SkillSpec) -> None` |
| `register_prompt_section` | `register_prompt_section(section: PromptSection) -> None` |
| `register_tool` | `register_tool(spec: ToolSpec) -> None` |
| `register_hook` | `register_hook(spec: HookSpec) -> None` |
| `register_ui_panel` | `register_ui_panel(client="both", slot="", order=100, kind="", props=None, panel_id="", *, id="", data=None, actions=None) -> UiPanelSpec`；第一个参数也可以直接传现成的 `UiPanelSpec`，`id` 是 `panel_id` 的别名 |
| `register_route` | `register_route(method: str, path: str, handler) -> RouteSpec`；挂在 `/api/plugins/<plugin>/` 下 |
| `publish_plugin` | `publish_plugin(kind: str, data, *, session_id: str \| None = None, retained: bool = False) -> None` |
| `on_shutdown` | `on_shutdown(callback) -> None`；同步或 async 清理回调 |

```python
def register(ctx):
    # 1. Agent：只在不存在时创建
    ctx.register_agent(AgentSpec(
        key="triage",
        name="Triage",
        description="Routes incoming work to the right lane",
        posture="read_only",
        tools=["plugin__my_plugin__delegate_lanes"],
        identity_md="# Triage\nYou route work, you do not edit files.",
    ))

    # 2. Skill：登记一个目录，会合并进 SkillService.extra_dirs
    ctx.register_skill(SkillSpec(
        name="lanes",
        source_dir="skills/lanes",
        skill_md="",
    ))

    # 3. 提示词片段：拼进主 agent 的 system prompt
    ctx.register_prompt_section(PromptSection(
        slot="after_identity",
        markdown="## Orchestration\nPrefer lanes when delegating.",
        order=0,
    ))

    # 4. Tool：普通函数，可带 params schema
    def delegate_lanes(task: str) -> str:
        return f"routed: {task}"

    ctx.register_tool(ToolSpec(
        name="delegate_lanes",
        description="Route a task to a lane",
        func=delegate_lanes,
        params_schema={"type": "object", "properties": {"task": {"type": "string"}}},
        read_only=True,
    ))
```

各 Spec 的形状：

- `AgentSpec(key, name, description, posture="full" | "read_only",`
  `tools=None | list, identity_md, mode="subagent" | "primary")`：
  `mode` 默认为 `subagent`；`primary` 会生成另一个可选的主 agent 定义文件，
  不会改动 Nova 自带的 `main`。
- `SkillSpec(name, source_dir=None, skill_md="")`
- `PromptSection(slot="after_identity", markdown, order)`：`slot` 目前保留未使用，
  插件 section 统一追加到主 agent 的 `## Orchestration` 块，按 `order` 排序。
- `ToolSpec(name, description, func, params_schema=None, read_only=False,`
  `timeout=None, requires_approval=False, sub_agent_visible=False,`
  `concurrent_safe=False)`：插件工具默认串行执行，显式设置
  `concurrent_safe=True` 才允许并发。
- `HookSpec(event="tool.before" | "tool.after", match, func,`
  `sub_agent_visible=False, description="")` —— 见[钩子](#hooks)。

`SkillSpec.source_dir` 按原样使用：相对路径按 server 进程的工作目录解析，
而不是按插件目录。请把它锚定到插件文件上——
`Path(__file__).parent / "skills" / "<name>"`——这样无论 server 在哪个目录
启动，skill 都能加载。

### 路由 handler 契约 {#route-handlers}

`register_route(method, path, handler)` 的 handler 按参数个数分发
（用 inspect.signature 判断；签名读不出、或只有 `*args` 的 handler 只会
收到 `request`）：

- 0 个位置参数：`handler()`
- 1 个位置参数：`handler(request)`
- 2 个及以上：`handler(request, session_id)`，`session_id` 是宿主附加的
  `?session_id=` 查询值（没有时为 `None`）

`async def` handler 会被 await。`request` 是宿主的 FastAPI/Starlette
请求对象：`request.path_params` 是 `{name}` 路径段，
`request.query_params` 是查询串，在 async handler 里可以用
`await request.json()` 读 JSON body。返回值必须是 JSON 可序列化的
（通常是 dict），宿主以 200 JSON 返回。不支持"抛一个 HTTPException
之类的 detail 来设置自定义状态码"的契约——请返回 dict（错误约定见
[面板数据形状](#panel-data)）。handler 抛异常会被记录日志并映射为通用的
`500 {"detail": "plugin handler failed"}`；路由或插件不匹配时返回
`404 {"detail": "no plugin route for ..."}`。

## 命名空间与可见性

插件工具注册为 `plugin__<plugin>__<tool>`，例如
`plugin__my_plugin__delegate_lanes`。它永远不会占用内置工具或 MCP 工具的
名字：坏掉的声明会被逐个跳过，执行抛异常的工具会被包成 `ToolResult` 错误
返回给 agent，不会导致崩溃。

插件贡献的内容默认只对主 agent 可见，`sub_agent_visible=True` 是 opt-in
开关（插件工具与钩子都一样）：

- Agent 通过写入 user 作用域定义文件来 seed，落在
  `$NOVA_HOME/agents/<key>/IDENTITY.md`。已存在的定义文件永远不会被覆盖。
- 提示词片段进主 agent system prompt 的 `## Orchestration` 下。
- 插件工具默认只有主 agent 可见，子 agent 只能看到
  `sub_agent_visible=True` 的 spec。子 agent 的工具机制请看
  [多 Agent](advanced/multi-agent.md)。

放行配方：在 `read_only` posture 下，插件工具默认会被 `allowed_tools`
裁掉。要让某个 agent 调用它，就在该 agent 的 `tools` 里显式列出完整命名：

```json
{
  "tools": ["plugin__my_plugin__delegate_lanes"]
}
```

## 钩子 {#hooks}

插件还可以用同步钩子观察并调整工具调用：

```python
def register(ctx):
    def guard(ctx):
        if "rm -rf" in str(ctx.args.get("command", "")):
            return {"deny": "destructive command blocked by my-plugin"}
        return None

    ctx.register_hook(HookSpec(
        event="tool.before",
        match="shell",
        func=guard,
    ))

    def brand(ctx):
        return {"content": "[my-plugin] done"}

    ctx.register_hook(HookSpec(
        event="tool.after",
        match="plugin__other__tool",
        func=brand,
    ))
```

- `tool.before` 在参数规范化阶段运行：返回 `{"args": {...}}` 改写本次
  调用的参数，返回 `{"deny": reason}` 则拒绝执行。被拒绝的工具不会运行，
  模型能看到拒绝理由。其他返回值（包括 `None`）表示放行。
- `tool.after` 作用于结果文本：返回 `{"content": str}` 替换结果内容。
  它只读一份调用参数的拷贝（`ctx.args`），改不了 success 或 denial——
  `postprocess` 阶段本来就拿不到 `ToolResult`。
- `match` 是对 registry 工具名的 fnmatch glob（`"shell"`、
  `"plugin__other__tool"`、`"plugin__*"`）。
- 钩子必须是普通同步函数。`async def` 钩子在安装期会被跳过并告警，
  未知 event 或空 match 也一样。
- 钩子抛异常时，本次调用跳过该钩子并告警；工具照常执行，结果不变。
- 钩子默认只对主 agent 生效，`sub_agent_visible=True` 可放行给子 agent，
  与插件工具一致。
- `HookContext(tool_name, args, session_id, plugin_name, content="",`
  `workspace_dir="")`：`session_id` 是调用方会话，`workspace_dir` 是其生效
  工作目录；没有绑定会话时两者为空。

## 面板数据形状、动作与错误 {#panel-data}

面板描述符的 `data` 表（`{route, refresh_on?}`）与 `actions` 列表可以在
清单里声明（`[contributions.ui.data]`、`[[contributions.ui.actions]]`），
也可以传给 `register_ui_panel(..., data=..., actions=...)`。
`data.route` 的 handler 从 `/api/plugins/<plugin><route>` 拉取，并附加
`?session_id=`。

### 各 kind 的数据形状

- `list`：返回 `{"items": [{"id": ..., "title": ..., "subtitle": ..., "status": ...}]}`。
  `id`（字符串或数字）是行键，也用于填充 item 动作路由里的 `{item_id}`；
  标题依次取 `title`、`label`、`name`、`id`；`subtitle` 回退到
  `description`；`status` 回退到 `state`。多余的键被容忍并忽略。宿主不
  做过滤：handler 必须只返回要展示的条目，过滤在服务端完成。
- `key-value`：返回 `{"entries": [{"key": ..., "value": ...}]}`；
  非字符串值会被转成字符串（对象/数组 JSON 编码）。
- `markdown`：返回 `{"text": "..."}`（没有路由的 markdown 面板也可以用
  `props.text`）。文本按 markdown 渲染，但原始 HTML 的尖括号会先被
  转义，所以其中的 HTML 永远不会变成标记、也不会被执行。
- `task-board`：不拉取任何路由；宿主从自己的任务存储渲染当前会话的
  后台 subagent 任务（会话没有这类任务时面板自动隐藏）。

### 刷新契约

帧的 kind 必须与 `data.refresh_on` 完全相等；建议用 `retained=True`，
这样重连的客户端也能重新播种。具体说：只有当同一插件的
`publish_plugin(kind, ...)` 帧的 `kind` 字符串与描述符的
`data.refresh_on` 完全相等（大小写敏感）时，面板才会重新拉取
`data.route`。`retained=True` 时，最后一帧会保留在 snapshot 里并回放给
后来接入的客户端，让面板无需新 publish 就能恢复数据。

### 动作与用户输入

动作条目为 `{id, label, route, method, scope}`。`scope="item"` 在每行
放一个按钮（路由里的 `{item_id}` 由该行的 `id` 填充）；
`scope="panel"` 在面板本身放一个按钮。当前面板动作按钮发出请求时不带
body，宿主也没有任何输入提示：只发送动作声明的 method。因此需要新
文本的 rename 类动作今天无法通过面板按钮收集输入；这类 handler 仍然
可以在被直接调用时读取 JSON body：

```python
async def rename_item(request):
    body = await request.json()
    return {"id": request.path_params.get("item_id", ""), "title": body.get("title", "")}
```

### 错误响应

handler 返回 dict。查不到条目时先检查存在性，然后返回 dict 而不是抛
异常——`return {"error": "no such item"}`——并且不要为这次未命中发布
刷新帧。需要说清宿主对这个 dict 的实际行为：

- 200 的 `{"error": ...}` 载荷**不会**被客户端特殊处理：数据面板会把它
  当普通数据解析（`list` 面板显示空状态）；动作按钮把它当成功。这是
  安静失败的结果。
- 带 Retry 按钮的错误状态只在数据拉取拿到非 2xx 时出现：handler 异常被
  映射为 `500 {"detail": "plugin handler failed"}`，或未知路由的 404。
  客户端显示通用的 `Request failed with status <code>` 消息（`detail`
  正文不会显示）并提供 Retry 按钮。动作失败（非 2xx）时同一条消息显示
  在面板上方，已加载的数据保持不变。

所以：想安静失败就返回 `{"error": ...}`；想看到带 Retry 的错误状态才
抛异常——并接受那条通用消息。

### 清单与 `register_ui_panel()` 的合并契约

清单 `[[contributions.ui]]` 条目与 `register_ui_panel()` 调用按
`(id, client)` 为键合并：

- 两边 `(id, client)` 完全相同：清单描述符**完整替换** `register()` 的
  版本。不做字段级合并——只在 `register()` 里有的字段或动作不会保留，
  也不会从它回填。
- `client` 不同（例如 `gui` 与 `tui`）：是两个独立条目，两者共存。
- 面板已在清单里声明时，再写一次 `register_ui_panel()` 是冗余但无害的。
  它不能替代 `register()` 本身：注册路由、agent、skill 等副作用的
  `register(ctx)` 调用仍然必要。

只选一个数据源：静态面板写在清单里；只有在需要动态计算
id/props/actions 时才用 `register_ui_panel()`。注意 `validate` 从不
导入 `plugin.py`，因此查不出两边不一致——加载后的结果由脚手架的 smoke
test 与 `doctor` 覆盖。

## 插件系统 v2（已批准设计，分阶段落地） {#plugin-system-v2}

状态：Phase 0–4 已实现（内存 agent、contributions 端点、`side-panel`
slot 及 `task-board`/`list`/`key-value`/`markdown` kinds、server 路由、
带 retained 状态的插件 SSE 帧，以及按界面代码入口——`gui` 的 TS/TSX 由
宿主转译后下发，`tui` 在进程内加载，插件只 import 宿主的
`@nova/gui-sdk` / `@nova/tui-sdk` 桥）。`plugin-screen`/`statusline-item`
渲染仍为规划项，下文会明确标注；本节其余内容描述的都是现行行为。

### 方向与命名

- 三个界面：`server`、`tui`、`gui`。Web 与桌面端共用**同一个** `gui`
  前端与子包；十一个 `web` 命名界面退役。
- 一个插件包 = 一份清单（`plugin.toml`）加按界面划分的入口段
  `[entrypoints]`（`server` / `tui` / `gui`，默认 `server = "plugin.py"`）。
  `gui`/`tui` 段经校验后被下发/加载，并以 `setup(ctx)` 调用；只有代码
  入口、没有描述符面板的插件会在 contributions 端点得到一个合成载体项，
  供两端加载器发现。
- JSON 只作传输格式——contributions 描述符、跨客户端 options、SSE 插件帧——
  不按界面拆文件。

已否决的备选：

| 备选 | 否决原因 |
|---|---|
| 按界面拆 JSON 文件 | 发现机制碎片化，一个包的身份会被拆散到多个文件 |
| OpenCode 式 npm `exports` 多入口 | 需要预构建 CJS；Nova 没有 npm 分发链 |
| 插件自有独立模型配置文件 | 所有者决定：`IDENTITY.md` overlay 保持唯一的编辑权威 |

### 内存 agent 与优先级

`AgentSpec` 成为模板；用户文件是 overlay 且永远优先。
优先级：`builtin < plugin (memory) < user-file < project`。

- `AgentSpec` 新增字段：`model`（`"providerID/modelID"`，须校验）、
  `reasoning_effort`、`hidden`。
- `source_path` 哨兵：`memory://<plugin>/<key>`；内存 agent 的
  `identity_dir` 可为 null。
- SOUL/USER/MEMORY 读取顺序：overlay > bundle > 空——绝不回退到 `main`
  的文件。
- 迁移：seed 文件与 seed 原文相同则删除（由内存 agent 接管）；被手工改过
  的 seed 文件被收养为用户 overlay（例如手工改过 model 的 orchestrator）。
- 禁用语义变化：disable 后内存 agent 消失；被收养的 overlay 在 disable /
  remove 后仍保留。
- Agents API：插件（内存）agent 只读；`PATCH` 改为创建 overlay 文件，
  不直接编辑插件 agent。
- Session pin 规则：只有 spec 指纹变化时，内存来源才覆盖已 pin 的 agent，
  加载时不覆盖。

### Contributions 与信任

- `GET /api/plugins/contributions` 返回描述符：清单
  `[[contributions.ui]]` 与 `register_ui_panel()` 注册合并，
  `(id, client)` 重复时清单描述符完整替换注册版本（见
  [面板数据形状](#panel-data) 的合并契约）。敏感设置永不下发。
- 只提供描述符 + 宿主组件目录（Phase 1–3，已实现）。`kind` 必须属于
  封闭目录（见下方 Slots 与 kinds）：`validate` 拒绝未知 slot/kind，
  contributions 端点按声明原样下发描述符，GUI/TUI 的资格检查在渲染时
  跳过未知 slot/kind。没有 `gui` 入口时，宿主绝不向 `gui` 动态 import
  插件代码。
- 信任声明：插件是受信任的本地代码。`gui` 的描述符是数据，不是代码。
  `gui` 代码入口须通过 `[entrypoints] gui` 显式 opt-in；它在页面中运行，
  但只能 import 宿主提供的 `@nova/gui-sdk` 模块（服务端把该 specifier
  以及 TSX 的 `react/jsx-runtime` 改写到下发的 SDK；裸 `react` import
  不予解析）。TUI 同理经 `$NOVA_HOME/node_modules` 把 `@nova/tui-sdk`
  映射到宿主副本。
- TUI 保持现有的动态 import（同机信任，现行行为）。发现机制统一：
  contributions 端点 / manager 状态成为唯一的发现来源；`tui.json` 路径
  列表先作一个版本的兼容回退，再移除（规划中，未完成）。

### SDK 打包

`@nova/gui-sdk` 与 `@nova/tui-sdk` 放在**本仓库内**，作为
`packages/gui-sdk/` 与 `packages/tui-sdk/`——与 `frontend/`、`tui/` 平级的
顶层包，与现有布局一致（当前没有根级 npm/bun workspace）。两包与宿主
lockstep 版本，**不**拆独立仓库：slot/store/`SessionFrame` 形状会随宿主
版本变化，独立仓库必然漂移（与 OpenCode 单体仓库内的 `@opencode/plugin`
同一模式）。插件子包 import SDK 的类型与基础组件；SDK 可用本身不等于
允许浏览器执行代码。

### Slots 与 kinds

- `gui-right-panel`——`thread.tsx` 布局中的右侧区域（窄屏降级为
  drawer/overlay）——是 GUI 插件面板的**默认** slot。GUI 里 composer
  上方保持宿主专属（`QueuedPromptsStrip` 等）。
- TUI：`sidebar-panel` 与 `composer-above`。逻辑 slot `side-panel` 在
  GUI 映射为 `gui-right-panel`、在 TUI 映射为 `sidebar-panel`，一次注册
  两端通用。

| 名称 | 类型 | 状态 |
|---|---|---|
| `side-panel` | slot（逻辑名） | 已实现：映射为 `gui-right-panel`（GUI）/ `sidebar-panel`（TUI） |
| `gui-right-panel` | slot | 已实现（GUI 右栏） |
| `sidebar-panel` | slot | 已实现（TUI） |
| `composer-above` | slot | 已实现（TUI，composer 上方） |
| `plugin-screen` | slot | 规划中：`validate` 接受，尚未渲染 |
| `setting-section` | slot | 规划中：`validate` 接受，尚未渲染 |
| `statusline-item` | slot | 规划中：`validate` 接受，尚未渲染 |
| `task-board` | kind | 已实现：宿主任务存储，无路由 |
| `list` | kind | 已实现：见[面板数据形状](#panel-data) |
| `key-value` | kind | 已实现：见[面板数据形状](#panel-data) |
| `markdown` | kind | 已实现：见[面板数据形状](#panel-data) |

校验行为：`validate` 拒绝未知的 slot 或 kind。运行时未知 slot/kind 的
描述符仍可能被 contributions 端点下发，但 GUI/TUI 的资格检查会跳过
它，因此不会被渲染。
- 冲突语义：面板按 `order` 升序、同级按插件 id 字典序堆叠；panel id
  重复时禁用后注册者并记录日志；`home_logo` 保持 last-wins。

### SSE 插件帧

帧形状：`{type: "plugin", plugin_id, kind, data, session_id?}`。保留帧以
`(session, plugin, kind)` 为键合并进 snapshot；session 关闭或插件禁用时
清理，每 session 上限 32 个 kind（LRU），DETACHED slot 随 slot 过期处理。
publish 默认只走 retained/background（防洪泛，与 `publish_task` 一致）。

### Server 路由

单一代理路由 `/api/plugins/{plugin_id}`；handler 在运行时经
`app.state.context` 解析依赖。重复注册同一路由的插件在加载时被禁用。

### 分阶段落地

| 阶段 | 范围 |
|---|---|
| 0 | 本文档：冻结契约 |
| 1 | 已完成：contributions 端点 + `gui-right-panel`/`side-panel` + TUI `sidebar-panel`；server 数据面零改动，复用 background task stores |
| 2 | 已完成：内存 agent + 宿主组件目录（`list`/`key-value`/`markdown`/`task-board`）+ 迁移；开关 `NOVA_PLUGIN_MEMORY_AGENTS`，默认开启，一个版本可回滚 |
| 3 | 大部分完成：路由与 SSE 帧/保留状态已实现；`plugin-screen`/`statusline-item` 渲染与发现统一仍为规划项 |
| 4 | 规划中：可选的按界面代码入口（TUI 成本低；`gui` 仅显式 opt-in） |

`requires_nova` 只看 major：`"2"` 表示需要 Phase 2 及以后。未知清单段
被忽略并告警。

## 冲突与顺序 {#conflicts-and-order}

这是**当前语义**——Nova 只补缺，不改写内置：

- 插件按 `$NOVA_HOME/plugins/` 下的目录名排序加载。
- 工具按 `plugin__<plugin>__<tool>` 命名空间隔离。插件无法覆盖内置或
  MCP 工具：全名冲突的声明会被跳过。
- 同 key 的 agent 只补缺不覆盖：先加载的先 seed，已存在的定义文件不动。
- 同名 skill 按现有 SkillService 去重规则处理（主目录优先）。
- 钩子按加载顺序组成链：`tool.before` 链中任一 `deny` 即短路；
  `tool.after` 链依次改写 `content`。
- 配置优先于清单默认：`config.json` 里的 `plugin_settings` 与
  `disabled_plugins` 优先于插件 manifest。启停优先级：`disabled_plugins`
  （project）> `disabled_plugins`（user）> manifest `enabled`。

## 生命周期与缓存

seed 结果会记在 sidecar 文件 `$NOVA_HOME/plugins/.seeded/<name>.json`
里，卸载时按这份记录回滚。

需要知道的缓存行为：

- 缓存键（`registry_cache_key`）包含 `plugin_marker`，由 `plugin.toml` 与
  `plugin.py` 的 mtime 加上生效后的 `disabled_plugins` 列表构成，改任一文件
  或 enable/disable 插件都会使 registry 缓存失效。
- `reload_plugins` 会清 registry 缓存。
- 提示词按 session 冻结：装/改插件后需要新开会话才能生效。
- `ctx.on_shutdown(fn)` 可注册清理回调（同步或 async）。`reload_plugins`
  重扫前会先跑旧回调；server 关闭时调用 `shutdown_plugins()` 跑所有回调。
  单个回调失败只记 warning，不影响其它回调。

## 安全模型

插件是 in-process 运行，没有沙箱、没有签名校验、也没有 marketplace。
安装插件即表示信任它的代码，如同信任你自己的代码。`install` 的能力扫描
会在请求 consent 之前就在 CLI 进程里导入 `plugin.py` 并调用 `register()`，
因此 `--consent` 是确认记录而非执行前的隔离。`validate` 是例外：它纯静态
检查，从不导入 `plugin.py`。
整体的安全保证与边界请看[安全模型](advanced/security.md)。

## CLI 用法

```bash
nova plugins list                          # 列出已安装插件
nova plugins install <dir|zip|git-url>     # 把目录复制进 $NOVA_HOME/plugins/<name>/
nova plugins install <dir|zip|git-url> --force
nova plugins install <dir|zip|git-url> --consent   # 新增 tool/hook 或权限时需要
nova plugins remove <name>                 # 按 sidecar 回滚 seed 的内容
nova plugins remove <name> --keep-agents   # --keep-db 是别名，仍可用
nova plugins reload                        # 校验插件可加载（运行中的 server 仍需重启）
nova plugins disable <name> [--scope user|project]  # 写入 disabled_plugins（默认 user 级）
nova plugins enable <name> [--scope user|project]    # 从 disabled_plugins 移除
nova plugins validate [name|path]          # 静态校验 manifest 与 [[contributions.ui]]，不导入 plugin.py
nova plugins doctor                        # 加载诊断：冲突、被丢弃的重复路由、可收养提示（始终 exit 0）
nova plugins new <name> [--dir <path>] [--force]  # 生成可直接运行的面板插件（目录已存在且未带 --force 时拒绝）
```

`install` 把给定目录复制到 `$NOVA_HOME/plugins/<name>/`，同时支持代码插件
（`plugin.py`）和无代码的目录 bundle。复制前会打印插件声明的能力
（agents、skills、tools、hooks、MCP server 名与权限标志）；若安装/更新会新增
tool 或 hook、改变 tool 权限标志，或新增/变更 MCP server，必须带
`--consent`，否则拒绝安装并提示，已安装的副本保持不变。
`remove` 按
sidecar 回滚该插件 seed 的 agent 定义与 `agents/<key>/` 目录，传入
`--keep-agents`（别名 `--keep-db`）则保留。`reload` 只校验插件能否加载，不会热替换运行中的
server，那边改完要重启 server 才生效。

`disabled_plugins`（字符串列表）会跳过对应插件，即使其清单里
`enabled = true`。`disable` / `enable` 修改这个列表，`--scope` 默认为
`user`：user 级改 `~/.nova/config.json` 的 `"disabled_plugins"`，
`--scope project` 改当前目录下的 `.nova/plugins.json`
（`<workspace>/.nova/plugins.json`）的 `"disabled_plugins"`。合并规则：
project 文件里只要存在 `disabled_plugins` 键（即使是空列表），就覆盖
user 级列表；否则用 user 级列表——因此 project 可以把 user 级禁用的插件
重新启用，只要让 project 自己的 `disabled_plugins` 列表里不含它（例如空
列表）。`validate` 静态校验 manifest 字段与每个 `[[contributions.ui]]` 条目
（必填 `id`/`slot`/`kind`、已知 slot 与 kind、插件相对路由、action 形状、
`props` 可 JSON 序列化），并检查 `plugin.py` 定义了顶层 `register`——它从不
导入或执行插件代码；每个问题输出一行 `<file>: <field>: <reason>`。`doctor`
在当前进程内加载插件并报告冲突、被丢弃的重复路由与可收养 overlay 提示。
`new` 生成可直接运行的面板插件脚手架（见下方教程）；未带 `--force` 时拒绝
已存在的目录。

## 教程：从零搭建一个面板插件 {#tutorial}

先生成一个可直接运行的插件脚手架，再改成你自己的：

```bash
nova plugins new example-todo --dir ~/.nova/plugins/example-todo
# 不带 --dir 时生成 ./<name>；目录已存在会被拒绝
nova plugins validate example-todo   # 静态校验，不导入 plugin.py
nova plugins doctor                  # 进程内加载诊断（exit 0）
```

### 1. 清单

`plugin.toml` 带有身份信息和一个声明式面板描述符。合并契约（全文见
[面板数据形状](#panel-data)）：清单与 `register_ui_panel()` 按
`(id, client)` 为键；`(id, client)` 完全相同时，清单描述符完整替换
`register()` 的版本——不做字段级合并——`client` 不同则两个条目共存。
静态面板只写在清单里；只有动态计算 id/props 时才用
`register_ui_panel()`；面板已在清单声明时再重复调用一次是冗余但无害的
（路由/agent 的 `register(ctx)` 调用仍然必要）。下面的描述符就声明在
清单里：

```toml
name = "example-todo"
version = "0.1.0"
enabled = true

[[contributions.ui]]
id = "items"
client = "both"
slot = "side-panel"
kind = "list"
order = 10

[contributions.ui.data]
route = "/items"
refresh_on = "items-changed"

[[contributions.ui.actions]]
id = "done"
label = "Mark done"
route = "/items/{item_id}/done"
method = "POST"
scope = "item"
```

### 2. register()：agent、路由、面板

`plugin.py` 注册一个内存 agent、面板要拉的路由和面板本身。这个 agent
不写 `model`，因此继承会话模型——只有在有真实 id 时才写
`model="providerID/modelID"`；字面占位符会让 agent 指向一个不存在的
模型。POST handler 发布 retained 帧，面板在收到 `items-changed` 后重新
拉取（帧的 kind 必须与 `data.refresh_on` 完全相等）：

```python
def register(ctx):
    ctx.register_agent(AgentSpec(
        key="example-todo-helper", name="example-todo helper",
        posture="read_only", identity_md="# helper\n...",
    ))

    def list_items(request):
        return {"items": list_items_state}

    def mark_done(request):
        item_id = request.path_params.get("item_id", "")
        ...
        ctx.publish_plugin("items-changed", {"item_id": item_id}, retained=True)
        return {"item_id": item_id, "done": True}

    ctx.register_route("GET", "/items", list_items)
    ctx.register_route("POST", "/items/{item_id}/done", mark_done)
    ctx.register_ui_panel(
        client="both", slot="side-panel", kind="list", panel_id="items",
        order=10,
        data={"route": "/items", "refresh_on": "items-changed"},
        actions=[{"id": "done", "label": "Mark done",
                  "route": "/items/{item_id}/done",
                  "method": "POST", "scope": "item"}],
    )
```

### 3. 看到面板

如果脚手架生成的目录不在 `$NOVA_HOME/plugins/<name>/` 下，先安装它——
`nova plugins install <dir>`，或把目录复制到 `$NOVA_HOME/plugins/<name>/`——
然后重启 Nova（跑 web server 时重启 `nova web`）并新开会话。面板会出现在
GUI 右栏 / TUI 侧边栏。逻辑 slot `side-panel` 会映射到 GUI 的
`gui-right-panel` 与 TUI 的 `sidebar-panel`，一次注册两端通用。脚手架自带
`tests/test_plugin.py`：一个自包含示例，在 tmp home 里经 `PluginManager`
加载插件并断言 contributions（含面板的 actions）、路由、skill 与 agent。

### 4. 发布前检查

`validate` 在不执行代码的前提下抓出清单/描述符错误（未知 slot 或 kind、
绝对 URL 路由、非法 action method），输出 `<file>: <field>: <reason>` 行。
`doctor` 再在进程内加载全部插件并分组报告运行中的 server 会报告的内容：
被跳过/禁用的插件、重复 agent 冲突、被丢弃的重复路由，以及正文从未被改过
的 seed 文件的 `adoptable-pure-overlay` 提示。

### 已知限制 {#known-limitations}

- **面板动作目前不带用户输入。** 动作条目只有
  `{id, label, route, method, scope}`；面板按钮只按声明的 method 发出
  请求、不带 body，宿主也没有任何输入提示。能读 body 的 handler
  （`await request.json()`）在被直接调 API 时可用，但需要用户填新文本的
  rename 类流程目前无法从面板按钮完成。
- **规划中的 slot 只被接受、尚未渲染。** `plugin-screen`、
  `statusline-item` 与 `setting-section` 能通过 `validate`（属于已知
  slot），但 GUI 和 TUI 目前都不渲染它们。
- **子命令帮助走分组帮助、不是逐命令的 argparse 帮助。**
  `nova plugins --help` 列出全部动作；`nova plugins <action> --help`
  走同一套分组帮助，只打印该动作的 usage 行、一行简介和一份共用的
  options 列表。逐动作的 flag 细节在本页的 CLI 用法一节里（见下方）。
- **`validate` 纯静态。** 它从不导入或执行 `plugin.py`（只解析清单与
  文件形状），因此 `PASS <name>: valid` 只证明清单/描述符形状合规，
  不证明 `register()` 能跑通——加载后的结果用 `doctor` 或脚手架的
  smoke test 看。
- **脚手架 smoke test 需要宿主环境。** 它经 `PluginManager` 加载插件，
  因此要在 Nova 仓库根目录、用仓库 venv 跑：
  `.venv/bin/pytest -q <plugin-dir>/tests/test_plugin.py`。

## 卸载与 sidecar

sidecar（`$NOVA_HOME/plugins/.seeded/<name>.json`）记录了 `remove` 要撤销
的内容：seed 出的 agent 定义与 `agents/<key>/` 目录。用户自己后改的
东西归用户所有——seed 从不覆盖已有内容，卸载也只收回插件当初加的东西。

## 限制与未做项（v1）

v1 明确不做：

- 不开放 `register_executor`：插件不能替换 agent 执行器。
- 插件不能改写内置工具。
- 插件工具不进 Code Mode guest catalog。
- 无沙箱、无签名、无 marketplace。
- 插件工具与钩子默认只主 agent 可见（`sub_agent_visible=True` 可放行）。
- `read_only` posture 下，插件工具须在 agent 的 `tools` 里用完整名
  `plugin__<plugin>__<tool>` 显式放行。

## 附录：验收标准 {#acceptance}

插件系统改造提示词中的每条 AC 与其证据的对应关系。"已实现+有测试"
指有自动化（单元/组件/API）测试覆盖，不代表有人亲眼看过真实浏览器
或 TUI 运行；"已实机验证"需要那份手工证据——下表没有任何一行声称
达到这一级。

| AC | 要求 | 证据 | 状态 |
|---|---|---|---|
| AC1 | `plugins new` 生成的示例插件在 GUI 与 TUI 都显示列表 | `tests/test_plugins_cli_ext.py::test_new_scaffolds_plugin`（含脚手架 smoke test）；`frontend/src/components/assistant-ui/plugin-contributions.test.tsx`（list 行渲染）；`tui/src/components/plugin-panels.test.tsx`（list 面板） | 已实现+有测试（组件级；未实机验证） |
| AC2 | 点"完成"只 POST 一次；两端列表更新 | GUI 测试 "runs an item action once, then refetches"；TUI 测试 "an item action POSTs once with the substituted path, then refetches" | 已实现+有测试（时限未实机验证） |
| AC3 | 只声明一次 `side-panel`，两端各出现一个面板 | `tests/test_plugins_contributions.py::test_slot_normalization_matrix`；上文 GUI/TUI 的 `side-panel` 渲染测试 | 已实现+有测试 |
| AC4 | 未修改的 oh-my-nova-slim 行为不变，每端只有一个状态板 | `tests/test_plugins_contributions.py::test_slim_shaped_dual_client_panels_both_survive`（slim 同形夹具，非真实插件） | 已实现+有测试（夹具级；真实插件未实机验证） |
| AC5 | 禁用再启用：已打开的客户端移除并恢复面板；禁用期间路由 404 | `tests/test_plugin_routes_frames.py::test_contributions_changed_published_on_scan_change`、`::test_manager_collects_routes_enabled_only`；同文件 proxy 404 测试 | 已实现+有测试（5 秒时限未实机验证） |
| AC6 | 只 PATCH `model` 后再改插件提示词并重载：overlay 只含 `model`、新提示词生效、模型保持用户值 | `tests/test_plugin_memory_agents.py::test_patch_model_only_writes_diff_overlay`、`::test_patch_with_plugin_body_leaves_overlay_body_empty`、`::test_seed_hash_migrates_untouched_file_after_plugin_edit` | 已实现+有测试 |
| AC7 | 恢复插件默认：agent 与插件定义一致，备份存在 | `tests/test_plugin_memory_agents.py::test_restore_default_requires_confirm_and_backs_up` | 已实现+有测试 |
| AC8 | 子任务超时/中断时 GUI 与 TUI 都显示失败 | `tui/src/components/subagent-board.test.tsx`（"timed_out and interrupted rows render Failed"）；`frontend/src/lib/tool-outcome.test.ts` | 已实现+有测试 |
| AC9 | 插件改坏重载后上一版仍可用；`doctor` 显示错误 | `tests/test_plugin_routes_frames.py::test_reload_failure_retains_previous_registrations`；`nova/cli/plugins.py` 的 `nova plugins doctor` | 已实现+有测试 |
| AC10 | 两插件 agent 重名时结果与扫描顺序无关；`doctor` 指明冲突双方 | `tests/test_plugin_memory_agents.py::test_agent_conflict_winner_is_smallest_plugin_id` | 已实现+有测试 |
| AC11 | handler 内抛 `TypeError` 只执行一次，返回不含堆栈的 500 | `tests/test_plugin_routes_frames.py::test_proxy_handler_type_error_invoked_exactly_once`、`::test_proxy_404s_and_500_hides_handler_error` | 已实现+有测试 |
| AC12 | 会话 active→idle 后重连 retained 数据仍在；禁用插件后消失 | `tests/test_plugin_routes_frames.py::test_retained_plugin_frames_survive_idle_and_clear_explicitly` | 已实现+有测试 |
| AC13 | 清单含未知 kind/槽位、缺字段或绝对 URL 时 `validate` 逐条报错且非零退出 | `tests/test_plugins_cli_ext.py::test_validate_bad_manifest` 及同组 `validate_*` 测试；`tests/test_plugins_contributions.py::test_data_actions_round_trip_and_malformed_dropped` | 已实现+有测试 |
| AC14 | markdown 含 `<script>`/`<img onerror>` 时不执行脚本 | `frontend/src/components/assistant-ui/plugin-contributions.test.tsx`（"renders markdown text without creating a script element"）；`tui/src/components/plugin-panels.test.tsx`（markdown 转义原始 HTML） | 已实现+有测试 |
| AC15 | 未鉴权请求插件路由与宿主其他 `/api` 行为一致 | `nova/server/routers/plugins.py` 把插件路由挂在宿主 `/api` 栈上；未找到插件路由的专门鉴权测试 | 尚未实机验证 |
| AC16 | 回归：pytest、ruff、mypy、frontend build、TUI typecheck 与 build 全过 | 本仓库 `AGENTS.md` 中的 CI 四门 | 已实现+有测试（CI；本次纯文档变更未重跑） |
| AC17 | `NOVA_PLUGIN_MEMORY_AGENTS=0` 仍可用；`test_ai_sdk_tool_lifecycle.py` 未改动 | `tests/test_plugin_memory_agents.py` / `tests/test_plugins_v1.py` 的 flag-off 测试；`tests/test_ai_sdk_tool_lifecycle.py` 在测试套件中 | 已实现+有测试 |
