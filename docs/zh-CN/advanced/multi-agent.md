# 多 Agent

Nova 通过 `delegate_to_agent` 工具支持子 Agent。主 Agent 可以把任务委派给专门的子
Agent，每个子 Agent 有自己的配置、技能和记忆。

Agent 不再存数据库。唯一事实来源是磁盘上的 Markdown 文件：
`<scope>/<key>/IDENTITY.md`（YAML frontmatter 加正文，正文即人格），旁边可放可选的
`SOUL.md`、`USER.md`、`MEMORY.md`。

## 工作原理 {#how-it-works}

1. 主 Agent 发现某个任务适合交给专门的 Agent
2. 它带着任务描述调用 `delegate_to_agent`
3. 一个子 Agent 用自己那套 Agent 配置被拉起
4. 子 Agent 独立处理这个任务
5. 结果返回给主 Agent

没有父子表，也没有硬性的归属校验。主 Agent 能用哪些子 Agent 由它自身的提示词决定
（`IDENTITY.md` 或项目 `AGENTS.md`）。Nova 会从目录注入一份 `Available Sub-Agents`
名单到提示词里——即所有 `mode: subagent` 且未 `hidden` 的 Agent。
`delegate_to_agent` 只校验目标在目录中存在且 `mode == "subagent"`，再加上下面的硬限制。
提示词层面的授权是给模型的指引，不是安全边界。

无论提示词怎么说，下面这些硬限制永远生效：

- 嵌套深度有上限（`MAX_SPAWN_DEPTH = 3`）。
- 子 Agent 拿不到委派工具（`delegate_to_agent`、`message_subagent`）、MCP 工具，
  以及记忆/学习工具（`session_search`、`code_mode`）。
- 插件工具（和钩子）默认对子 Agent 隐藏，除非插件用 `sub_agent_visible=True` 显式放行。

## 作用域与优先级 {#scopes}

定义按三层作用域解析，从低到高。同 key 时高层整体替换低层。

| 作用域 | 位置 | 说明 |
|-------|------|------|
| `builtin` | `nova/agents/`（随包发布） | 自带 `main` 和 `plan`。可信层，不做威胁筛查。 |
| `user` | `$NOVA_HOME/agents/`（默认 `~/.nova/agents/`） | 你的个人 Agent；可通过 API 写入。 |
| `project` | `<workspace 或其祖先>/.nova/agents/` | 从会话工作区向上发现到 git 根目录（含）——没有 git 则到文件系统根，越近越优先。只对该工作区生效；把 `.nova/agents/` 随仓库提交即可与团队共享。project 作用域不能覆盖保留键 `main`/`plan`。 |

user 层可以覆盖 builtin 的 key（包括 `main`/`plan`）：创建你自己的
`<key>/IDENTITY.md` 即可。没有 frontmatter 的裸文件若覆盖 builtin key，会继承 builtin
的元数据（mode、posture 等）。

## Agent 配置 {#agent-configuration}

每份定义是 `<scope>/<key>/IDENTITY.md`：YAML frontmatter，正文即人格。旁边可选文件：
`SOUL.md`（性格）、`USER.md`（用户画像）、`MEMORY.md`（长期记忆）。

| 字段 | 含义 |
|-------|---------|
| `name` | 显示名（默认取 key）。 |
| `description` | 一句话摘要，用于名单和选择器。 |
| `mode` | `primary`（可作为主 Agent 切换）或 `subagent`（可被委派）。无 frontmatter 的裸文件默认为 `subagent`，但覆盖 builtin key 的裸文件例外，会继承 builtin 元数据。 |
| `model` | 模型，格式 `provider/model`；为空则跟随路由。 |
| `provider` | 提供方 key；为空则跟随路由。 |
| `reasoning_effort` | 该 Agent 的默认推理等级。 |
| `tools` | 精确工具白名单；未设置时由 posture 预设决定。 |
| `disallowedTools` | 从生效工具集中移除的工具。 |
| `permission` | 旧的 permission 块，会以失败安全方式折叠进 `posture`：某个写类工具必须被显式授予 `full` 才能写，否则 Agent 解析为 `read_only`。 |
| `posture` | `full` 或 `read_only`。`read_only` 不会提供会改东西的工具（`write`、`edit`、`shell`、`code_run`）。 |
| `hidden` | 为 true 时不进入注入提示词的子 Agent 名单。 |
| `workspace_dir` | 覆盖身份/工作区目录：人格文件从那里读，会话未设工作区时它就是该 Agent 的工作区。 |

provider 或 model 留空时，这个 Agent 会跟着会话当前使用的路由走；会话也没有路由时，
就用你配置的第一个提供方。指向一个已经不存在的提供方的路由会被当作"没有路由"，
所以删掉一个提供方不会把会话卡死。

示例——随仓库与团队共享的项目审查员：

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

## 不可信定义的筛查 {#screening}

user 和 project 定义都是不可信输入。定义被接受前，其正文、`name`、`description` 以及
可选的人格文件会用收窄后的威胁模式（`ignore_previous`、`role_hijack`）筛查。命中或
frontmatter 损坏时，该 Agent 被跳过并记日志，目录其余部分照常加载。builtin 层可信，
不做筛查。逃出作用域根目录的符号链接也会被跳过。

## 新鲜度 {#freshness}

没有文件监听。文件指纹变化时目录会重扫，但提示词名单按会话冻结：编辑对新会话生效，
新定义对新会话和新的子 Agent 运行生效。改完定义请新开会话。

## Plan Agent {#plan-agent}

Nova 自带一个 `plan` Agent：它是主 Agent，只能读项目、不能改项目。切到它，Nova 负责
调研代码并给出计划；切回 `main`，再动手实现。

它就是一个普通 Agent，不是特殊模式：

- `mode` 是 `primary`，和其他 Agent 一样可以切换过去
- `posture` 是 `read_only`，所以会改东西的工具（`write`、`edit`、`shell`、`code_run`）
  根本不会出现在模型可见的工具列表里
- 改用文件目录后，它是 `nova/agents/plan/` 下的 builtin 打包文件；人格不再 seed 到
  `~/.nova/agents/plan/`

想调它，就在 `~/.nova/agents/plan/IDENTITY.md` 建你自己的 user 定义——裸文件会继承
builtin 元数据（mode、posture 等）。

plan Agent 不指定自己的模型，它跑在会话当前使用的那个模型上。

## HTTP API {#http-api}

Agent 通过 HTTP 按文件管理（见[服务端 API](../api/index.md)）：

- `GET /api/agents`（可选 `?workspace_dir=`）——列出某工作区的目录
- `GET /api/agents/{key}`——获取一份定义
- `POST /api/agents`——写入 user 级定义（key 已存在返回 `409`）；加
  `?scope=project&workspace_dir=<ws>` 则写入 project 定义
- `POST /api/agents/import`——把 Markdown 定义导入为 user 级文件；加
  `?scope=project&workspace_dir=<ws>` 则导入到 project 作用域
- `PATCH /api/agents/{key}`——更新定义 frontmatter 的 `model`/`provider`/`reasoning_effort`；
  仅 user 作用域（builtin/project 返回 `403`）
- `DELETE /api/agents/{key}`——删除 user 定义目录（`main` 与其他 builtin 返回 `400`；
  仅 project 存在的 Agent 返回 `403`）

响应带 `source`（`builtin` | `user` | `project`）、`hidden` 和 `editable_fields`
（builtin/project 为 `[]`），并保留 `parents: []` 兼容旧客户端——旧的父子表已删除，
`PUT /api/agents/{key}/parents` 不再存在。

### 创建 project Agent {#creating-a-project-agent}

给 `POST /api/agents` 或 `POST /api/agents/import` 带上
`?scope=project&workspace_dir=<ws>`，即可写到
`<git 根或 ws>/.nova/agents/<key>/` 而不是 user 作用域（取最近的含 `.git`
的祖先；没有则用工作区本身）。project 作用域不带 `workspace_dir` 返回 `400`，
导入时与已有 project 文件冲突返回 `409`。查询参数 `workspace_dir` 只是写入
目标；创建请求体里的 `workspace_dir` 字段仍是该 Agent 自己的 frontmatter
工作区覆盖。

命令行：`nova agent-import --scope project --workspace . file.md`
（`--scope project` 时 `--workspace` 必填）。

project 定义通过 API 仍只读：`PATCH` 与 `DELETE` 对其返回 `403`，请直接
编辑仓库里的文件。

## 会话层级 {#session-hierarchy}

子 Agent 的会话会关联到它的父会话，形成一棵会话树。这样可以共享上下文，也便于追溯。
