# 脚本 Hooks

脚本 hooks 让你用任意脚本拦截 agent 行为，无需编写 Python 插件。
一个 hook 就是在四个事件点之一被 Nova 执行的命令（`nova/hooks/runner.py`）。
默认关闭，在 `config.json` 里配置；文件布局见[设置](settings.md)。

## 事件 {#events}

| 事件 | 触发时机 | 能做什么 |
|------|----------|----------|
| `PreToolUse` | 工具调用前，审批弹窗之前 | 拒绝调用，或补充上下文 |
| `PostToolUse` | 工具结果返回后 | 给结果加注（永远不能拒绝） |
| `Stop` | 一轮结束时 | 给下一轮留一句话 |
| `SessionStart` | 新会话启动时 | 记录会话开场上下文 |

`PreToolUse` 跑在 `before_execute` 里，所以拒绝先于权限层
（`shell.block/allow/ask/disable`、`tools.allow/ask/deny`）生效。
`PostToolUse` 跑在 `postprocess` 里，只能替换内容：即使退出码是 2 也只是
告警，永远不会阻断。

`Stop` hook 只观察不裁决。它的上下文存在按 session 索引的槽位里，由下一轮
的尾部 notes 取走一次；它不会自己开启新一轮，所以话痨 hook 也造不成循环。

## 配置 {#config}

```json
{
  "hooks": {
    "enabled": false,
    "events": {
      "PreToolUse": [{ "command": "/usr/local/bin/nova-guard", "timeout": 30 }],
      "Stop": [{ "command": "python3 ~/.nova/hooks/stop_review.py" }]
    }
  }
}
```

`enabled` 默认 `false`：写下一条命令就是信任它，这种信任必须显式给出。
每个条目是一条命令行加可选的 `timeout` 秒数（默认 30，`PostToolUse` 例外，
见下文）。未知事件名会被忽略并告警。

## 协议 {#protocol}

每条命令从 stdin 收到一个 JSON 对象：

```json
{
  "event": "PreToolUse",
  "session_id": "abc123",
  "tool_name": "shell",
  "tool_args": { "command": "rm -rf /tmp/x" }
}
```

`PostToolUse` 会多出 `"tool_result"`（截断到 20000 字符）；
`Stop` 则携带 `"messages_tail"` 而不是工具字段。hook 从 stdout 用 JSON 回答：

```json
{ "context": "给模型的额外事实" }
```

```json
{ "deny": "模型应该读到的拒绝原因" }
```

只读取 `"deny"` 和 `"context"`。其他一切——普通打印、日志、空输出、
非法 JSON——都会被忽略，调用继续执行。

## 退出码 {#exit-codes}

- `0`：放行，`"context"` 会被收集给模型。
- `2`：拒绝，仅 `PreToolUse` 有效。`"deny"`（或 stderr，或默认值）成为
  拒绝原因。在其他事件里它只是告警。
- 其他值：告警并放行，绝不 fail-closed。一个坏掉的脚本不能锁死 Nova。

## 超时 {#timeouts}

超时的 hook 会被抛弃，调用继续，且超时记为 error 日志。`PostToolUse`
跑在同步的 `postprocess` 阶段，每一秒都会阻塞所有会话的事件循环，所以
无论配置写多少，它的单命令超时上限都是 5 秒。

## 为什么只读 $NOVA_HOME {#user-level-only}

hook 命令只来自 `$NOVA_HOME/config.json`。项目目录是 agent 刚写过代码的
地方，如果每次工具调用都自动执行那里的 hook，一次 prompt 注入就会变成
代码执行。在有信任模型之前，项目级 hooks 故意不实现。

## 示例 {#examples}

拦截常用临时目录之外的 `rm -rf /`（`~/.nova/hooks/guard.py`）：

```python
import json
import sys

event = json.load(sys.stdin)
if event["event"] == "PreToolUse" and event["tool_name"] == "shell":
    cmd = event["tool_args"].get("command", "")
    if "rm -rf /" in cmd and "/tmp" not in cmd and "~" not in cmd:
        print(json.dumps({"deny": "Refusing recursive delete outside temp dirs"}))
        sys.exit(2)
print(json.dumps({}))
```

本轮提到 TODO 就提醒下一轮确认（`~/.nova/hooks/stop_review.py`）：

```python
import json
import sys

event = json.load(sys.stdin)
tail = event.get("messages_tail", [])
text = " ".join(str(m.get("content", "")) for m in tail[-5:])
if "TODO" in text or "todo" in text:
    print(json.dumps({"context": "Open todos were mentioned this turn. "
                                 "Confirm them explicitly next turn instead "
                                 "of assuming they are done."}))
else:
    print(json.dumps({}))
```

配置：

```json
{
  "hooks": {
    "enabled": true,
    "events": {
      "PreToolUse": [{ "command": "python3 ~/.nova/hooks/guard.py" }],
      "Stop": [{ "command": "python3 ~/.nova/hooks/stop_review.py" }]
    }
  }
}
```
