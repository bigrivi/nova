# 编排档位

一个开关切换所有 Agent 的模型档位。`orchestration_profiles` 是 `~/.nova/config.json`
的顶层块（见[设置](settings.md)），把每个 agent key 映射到一条 `provider/model`
路由。改一个 `active` 名字就能把整个系统切到另一档——例如日常用便宜的 `fast` 档、
硬任务切强档——而不用逐个改 Agent 的定义文件。

## 配置结构

```json
"orchestration_profiles": {
  "active": "fast",
  "extends": {"fast": "base"},
  "profiles": {
    "base": {"*": "openai/gpt-4o", "fixer": "openai/gpt-4o"},
    "fast": {"fixer": "anthropic/claude@high"}
  }
}
```

| 键 | 含义 |
|-----|---------|
| `active` | 当前生效的档位名。 |
| `profiles` | 档位名到"agent key → 路由"映射的对象。 |
| `extends` | 可选，档位名到父档位名的映射（见下）。 |

路由值的格式是 `"provider/model"`，可带可选的 `@<effort>` 后缀，例如
`"anthropic/claude@high"` 或 `"openai/gpt-4o@low"`。provider 别名和模型名指向同一
文件 `providers` 下的条目，声明方式见[模型提供方](providers.md)。

## 路由优先级

解析逻辑在 `nova/app/runtime.py:resolve_route`。对每个 agent，第一个给出模型的来源
生效：

1. 显式请求路由：请求上成对的 `provider`/`model`，且与会话钉住的路由**不同**。
2. 会话钉住的模型——模型选择器写入的那个。
3. **active 档位**里该 agent key 的路由（或 `"*"` 通配）。
4. Agent 定义的模型（`IDENTITY.md` frontmatter；见 `PATCH /api/agents/{key}`）。
5. 默认提供方。

主代理有一条细化规则：请求若只是**回显**会话钉住的路由——TUI 每轮都会把模型
选择器里存的路由再发一遍——那不算本轮的显式选择，此时档位优先于会话钉选
（顺序变为档位 > 会话钉选 > 定义）。请求没有成对路由时同理（`provider` 或
`model` 任一为空就不算一条路由），档位优先于会话钉选。只有请求显式要求与钉住
路由**不同**的路由时，才会盖过档位、只对本轮生效。所以档位会覆盖 Agent 定义的
默认模型，也会覆盖被它回显的会话钉选，但盖不过一条显式且不同的请求路由。
子代理的优先级不变：档位 > 定义 > 从主代理继承的路由。

## 规划/执行分工 { #planning-implementation-split }

用一个档位把规划代理路由到强模型高 effort、主代理路由到快速模型：

```json
"orchestration_profiles": {
  "active": "base",
  "profiles": {
    "base": {"plan": "prov/strong@high", "main": "prov2/fast"}
  }
}
```

生效条件：会话本轮没有显式且不同的路由时，包括 TUI 的常见情形——每轮聊天请求
都会重发会话钉住的 `provider`/`model`。请求若显式指定了不同路由，该轮仍以请求
为准（见上文「路由优先级」）。

恢复语义随之变化：对已有档位条目的代理，恢复的会话将跟随档位，而不是它首次
运行时钉住的模型。没有档位条目的代理仍保持会话钉住的模型不变。

## `@effort` 档位

`@<effort>` 后缀设置该路由下 agent 默认的 `reasoning_effort`：`@high` 要更深的
推理，`@low` 要更便宜的一次通过。优先级同上：请求的显式值或会话钉选优先于档位
的 effort。如果解析出的模型不支持这个 effort 等级，effort 会被丢弃，请求照常
发出，不报错。

## `extends`

档位可以通过 `extends` 映射继承另一个档位的路由：`{"fast": "base"}` 表示 `fast`
从 `base` 的路由起步再覆盖（`{**base, **child}`），所以只用写差异部分。支持多层
链——一个档位可以继承本身也有继承的档位——子档位永远优先于祖先。

出现环（直接或经链条回到自身）时，回退到该档位自己的路由并打一条警告，不会无限
递归。

## 通配符

档位里的 `"*"` 键是兜底：没有精确匹配该 agent key 的条目时走 `"*"` 的路由。精确
条目永远优先于 `"*"`。

## CLI

```bash
nova profiles list      # 显示 active 档位，以及各档位的 agent→provider/model 映射
nova profiles use fast  # 把 config.json 里 orchestration_profiles.active 改成 "fast"，其余键不动
```

`use` 只改写 `active` 字段；所有档位定义保持原样。

## 何时生效

路由在**构建会话**时解析，所以切换 active 档位（或改档位内容）对**新开会话**
生效；对有档位条目的代理也对**恢复的会话**生效——它们跟随档位，而不是启动时
钉住的模型（见[规划/执行分工](#planning-implementation-split)）。没有档位条目
的代理保持启动时的模型不变，和 prompt 冻结是一致的。

## 不是提供方预设

[模型提供方](providers.md#presets)里的"预设"（preset）是另一回事：它是内置或从
目录派生的连接模板，只在连接表单里填 base URL 和 wire 类型。编排档位不碰任何
连接细节——它只决定每个 agent 和哪个已配好的 `provider/model` 说话。
