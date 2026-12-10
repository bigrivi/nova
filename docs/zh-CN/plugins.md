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
```

`enabled = false` 会跳过该插件。`requires_nova` 与当前 Nova 版本不匹配的
插件也会被跳过。

## register(ctx)

`plugin.py` 必须定义 `register(ctx)`。上下文对象（`PluginContext`，
`nova/plugins/context.py`）提供四个方法：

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
        parents=["main"],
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
  `tools=None | list, identity_md, parents=[])`
- `SkillSpec(name, source_dir=None, skill_md="")`
- `PromptSection(slot="after_identity", markdown, order)`
- `ToolSpec(name, description, func, params_schema=None, read_only=False,`
  `timeout=None, requires_approval=False)`

## 命名空间与可见性

插件工具注册为 `plugin__<plugin>__<tool>`，例如
`plugin__my_plugin__delegate_lanes`。它永远不会占用内置工具或 MCP 工具的
名字：坏掉的声明会被逐个跳过，执行抛异常的工具会被包成 `ToolResult` 错误
返回给 agent，不会导致崩溃。

插件贡献的内容只对主 agent 可见：

- Agent 经 `ConfigService.save_agent` + `agent_parents` 写入配置，身份文件
  落在 `$NOVA_HOME/agents/<key>/IDENTITY.md`。用户已有的内容永远不会被
  覆盖，只补不存在的行。
- 提示词片段进主 agent system prompt 的 `## Orchestration` 下。
- 插件工具只有主 agent 可见，子 agent 看不到。子 agent 的工具机制请看
  [多 Agent](advanced/multi-agent.md)。

放行配方：在 `read_only` posture 下，插件工具默认会被 `allowed_tools`
裁掉。要让某个 agent 调用它，就在该 agent 的 `tools` 里显式列出完整命名：

```json
{
  "tools": ["plugin__my_plugin__delegate_lanes"]
}
```

## 生命周期与缓存

seed 结果会记在 sidecar 文件 `$NOVA_HOME/plugins/.seeded/<name>.json`
里，卸载时按这份记录回滚。

需要知道的缓存行为：

- 缓存键（`registry_cache_key`）包含 `plugin_marker`，由 `plugin.toml` 与
  `plugin.py` 的 mtime 构成，改任一文件都会使 registry 缓存失效。
- `reload_plugins` 会清 registry 缓存。
- 提示词按 session 冻结：装/改插件后需要新开会话才能生效。

## 安全模型

插件是 in-process 运行，没有沙箱、没有签名校验、也没有 marketplace。
安装插件即表示信任它的代码，如同信任你自己的代码。整体的安全保证与边界
请看[安全模型](advanced/security.md)。

## CLI 用法

```bash
nova plugins list                          # 列出已安装插件
nova plugins install <dir|zip|git-url>     # 把目录复制进 $NOVA_HOME/plugins/<name>/
nova plugins install <dir|zip|git-url> --force
nova plugins remove <name>                 # 按 sidecar 回滚 seed 的内容
nova plugins remove <name> --keep-db
nova plugins reload                        # 校验插件可加载（运行中的 server 仍需重启）
```

`install` 把给定目录复制到 `$NOVA_HOME/plugins/<name>/`。`remove` 按
sidecar 回滚该插件 seed 的 agent 配置行与 `agents/<key>/` 目录，传入
`--keep-db` 则保留。`reload` 只校验插件能否加载，不会热替换运行中的
server，那边改完要重启 server 才生效。

## 卸载与 sidecar

sidecar（`$NOVA_HOME/plugins/.seeded/<name>.json`）记录了 `remove` 要撤销
的内容：agent 配置行与 seed 出来的 `agents/<key>/` 目录。用户自己后改的
东西归用户所有——seed 从不覆盖已有内容，卸载也只收回插件当初加的东西。

## 限制与未做项（v1）

v1 明确不做：

- 不开放 `register_executor`：插件不能替换 agent 执行器。
- 插件不能改写内置工具。
- 插件工具不进 Code Mode guest catalog。
- 无沙箱、无签名、无 marketplace。
- 插件工具只主 agent 可见（子 agent 看不到）。
- `read_only` posture 下，插件工具须在 agent 的 `tools` 里用完整名
  `plugin__<plugin>__<tool>` 显式放行。
