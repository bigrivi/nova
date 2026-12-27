# 工具总览

Nova 自带 30 个内置工具。调用哪个工具由模型根据你的请求决定。你不需要手动指定它们 ——
说出你要什么，剩下的 Nova 自己处理。

接上 MCP 服务后，运行时还会增加更多工具。子 Agent 既拿不到 MCP 工具，也拿不到
`delegate_to_agent`。

## 文件操作

| 工具 | 说明 |
|------|------|
| [read](file-operations.md) | 读取文件内容（含 ipynb/pdf/docx/xlsx/pptx 提取） |
| [write](file-operations.md) | 创建或覆盖文件 |
| [edit](file-operations.md) | 精确字符串匹配编辑 |
| [glob](file-operations.md) | 按文件名模式查找文件 |
| [grep](file-operations.md) | 用正则搜索文件内容 |

## Shell 与代码

| 工具 | 说明 |
|------|------|
| [shell](shell.md) | 执行 shell 命令 |
| [code_run](code-execution.md) | 执行 Python 代码 |

## 网页

| 工具 | 说明 |
|------|------|
| [web_search](web.md) | 搜索网页 |
| [web_fetch](web.md) | 抓取并提取网页内容 |
| [browser_use](web.md) | 完整浏览器自动化（点击、输入、导航、截图） |

## 记忆

| 工具 | 说明 |
|------|------|
| [save_memory](../memory/index.md) | 保存结构化记忆 |
| [search_memory](../memory/index.md) | 检索已存记忆 |
| [list_memories](../memory/index.md) | 列出记忆 |
| [delete_memory](../memory/index.md) | 删除记忆 |
| `session_search` | 搜索历史会话（学习闭环，默认开启） |

## 交互

| 工具 | 说明 |
|------|------|
| [ask_user](ask-user.md) | 向你提问 |
| [todo_write](todo.md) | 管理任务列表 |
| `read_image` | 把图片读成 base64，并提取文字 |

## 技能

| 工具 | 说明 |
|------|------|
| [list_skills](../skills/index.md) | 列出可用技能 |
| [load_skill](../skills/index.md) | 加载完整技能内容 |
| [install_skill](../skills/index.md) | 从 ClawHub 安装技能 |

## 委派

| 工具 | 说明 |
|------|------|
| [delegate_to_agent](../advanced/multi-agent.md) | 把任务委派给子 Agent |
| `subagent_status` | 查看正在运行的委派任务 |
| `message_subagent` | 向仍在运行的子代理追加指令 |

## 后台任务

| 工具 | 说明 |
|------|------|
| `background_task_list` | 列出后台任务 |
| `background_task_status` | 查看任务当前状态 |
| `background_task_logs` | 读取任务输出 |
| `background_task_cancel` | 停止任务 |

## Worktree（托管工作区） {#worktrees}

Nova 在 `~/.nova/worktrees/<仓库slug>-<哈希>/<名称>` 下托管 git worktree
（分支名 `worktree-<名称>`；名称中的 `/` 是命名空间，落盘与分支名压成 `+`）。
基点默认 `fresh`：先 best-effort 执行 `git fetch origin`，再从 `origin/HEAD`
解析的默认分支建分支，解析失败回退本地 `HEAD`；在 `config.json` 里设置
`worktree.base_ref: "head"` 可切换为本地 `HEAD`，`worktree.base_dir` 可移动托管根目录。

- `enter_worktree(name?)` 把当前会话的 workspace 切入托管 worktree，后续工具以新根为准；
  `exit_worktree(action="keep")` 恢复原 workspace 并保留 worktree，`action="remove"` 删除之。
  删除是 fail-closed：工作区脏、有新提交超出进入时的基线、或状态不可验证时一律拒绝，
  除非 `discard_changes=true`。基线记录在内存中，服务端重启后 `exit_worktree` 会拒绝并需手动恢复。
  两个工具仅顶层会话可用（read-only 姿态与子代理均不可见）。
- `nova -w [name]` 以启动目录为仓库准备 worktree 并在其中启动 TUI；`serve`/`run` 模式下拒绝此参数。
- TUI `/worktree [list] | create <name> | remove <name>` 列出 worktree 并删除干净的；
  `create` 只打印 `nova -w <name>` 命令，因为 TUI 的 workspace 是进程级、无法页内切换。
- 仓库根 `.worktreeinclude` 每行一个 fnmatch pattern；命中的且被 gitignore 忽略的文件
  （如 `.env`）会以相同相对路径复制进新 worktree，已跟踪文件不复制。
