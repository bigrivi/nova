# 目标模式

目标模式让 agent 跨轮持续工作，直到独立评审确认目标达成。

## 怎么用 {#usage}

在 TUI 里设定目标：

```
/goal 把 auth 模块迁移到新的 session API
```

`/goal <objective>` 把你的输入当作一条普通消息发出去：和别的消息一样打开（或复用）draft 会话、跑一轮普通的用户回合。服务端在开跑前把这段文本存成该会话的 active goal，所以评审指引从第一轮就在上下文里。目标本身只是这一轮的停止条件：每轮结束时下面的评审判一次，`done` 就停，`continue` 就带着评审意见再跑一轮。

目标激活期间，状态栏会显示一个紧凑徽标（`goal 3/50`）。其他形式：

- `/goal` —— 显示当前目标：状态、已用轮数/轮数上限，以及原因。
- `/goal pause` —— 暂时停下来；徽标变为 `goal paused`。
- `/goal resume` —— 把暂停的目标捡回来继续。
- `/goal clear` —— 彻底去掉目标。

同样的操作也有 HTTP 入口，供脚本和其他界面调用：

```bash
# 读取
curl http://127.0.0.1:51789/api/sessions/<id>/goal

# 设定 / 暂停 / 恢复 / 清除
curl -X POST http://127.0.0.1:51789/api/sessions/<id>/goal \
  -H 'Content-Type: application/json' \
  -d '{"action": "set", "objective": "迁移 auth 模块", "max_rounds": 50}'
```

`action` 是 `set`、`pause`、`resume`、`clear`、`gate_add`、
`gate_remove`、`gate_clear`、`wait`、`unwait` 之一。`set` 必须带
`objective`（最长 4000 字符），其他动作忽略它；`set` 还接受
`token_budget`（正整数，null 表示不限）、`gates`（shell 命令列表，见下）、
`contract`（五个 contract 字段的对象，见下；未知字段返回 400）。最多 10
个 gate，每个最长 2000 字符。响应都是 `{"goal": <Goal|null>}`。已有目标时
再 `set` 会直接替换。

`config.json` 里配了 `goals.max_token_budget` 上限时：没传
`token_budget` 就取上限值，传得比上限大就被 clamp 到上限。

gate 与 wait 共用同一个端点：

```bash
curl -X POST http://127.0.0.1:51789/api/sessions/<id>/goal \
  -H 'Content-Type: application/json' \
  -d '{"action": "gate_add", "gate": "pytest -q"}'

# gate_remove 需要 {"action": "gate_remove", "gate_index": 0}；gate_clear
# 需要 {"action": "gate_clear"}。等一个进程、等一段时间，或提前解除：
# {"action": "wait", "wait_pid": 12345}
# {"action": "wait", "wait_seconds": 600}
# {"action": "unwait"}
```

`wait` 需要 active 目标（否则 409），且必须给 pid 或时长（都不给是
400）；pid 已经不存在也是 400。`gate_add`/`gate_clear` 需要已设定目标，
`gate_remove` 下标越界是 409，没有屏障时 `unwait` 是 409。

`set` 只存状态并 arm 循环，自己不起任何轮次；想开工就发一条普通消息——需要
目标回合的客户端用 `POST /api/chat/stream` 发送 `message` 为目标原文、
`metadata: {"goal": true}`，效果与 `set` 再跑一轮完全一样。`resume` 会存状态
并起一轮续跑；`pause` 和 `clear` 让循环停下来。

会话不存在返回 404。`set` 缺 objective 或超过 4000 字符返回 400。没有 active
目标却 `pause`、没有 paused 目标却 `resume`、没有任何目标却 `clear`，返回
409——TUI 会把服务端的消息原文显示出来。

## 状态与预算 {#status}

目标有六种状态：`active`、`paused`、`complete`、`blocked`、
`usage_limited`、`budget_limited`。`resume` 只能从 `paused`、`blocked`、
`budget_limited`、`usage_limited` 恢复，其他状态下调用返回 409。手动
resume 重置花费——轮数从 1 重新起算，`tokens_used` 清零；而 blocker
清除后的自动恢复则保留两者（见下）。

花费按轮统计：非缓存 input 加上 output，缓存命中的 prompt token 会扣除，
其余都计入。超 `token_budget` 的那一轮把目标置为 `budget_limited`。

## 评审怎么判 {#review}

每一轮之后，独立评审拿着目标检查实际产出。它只信证据：改了哪些文件、测试
是否通过、命令是否跑成功。助手自己说“做完了”只是一个断言，不是证据。证据
不足以定论时，判 `continue`——宁可继续做，也不凭一个“也许”停下来。这个评审
就是目标的停止条件：目标 active 期间，会话的每一轮普通回合结束时都会判一次，
`done` 才停。

评审可以跑在独立的便宜路线上。在 `config.json` 里配置：

```json
{ "goals": { "judge_provider": "magpie", "judge_model": "auto/glm-5.3-flash", "max_token_budget": 200000 } }
```

`judge_provider`/`judge_model` 为空时沿用会话自己的模型。
`max_token_budget: 0` 表示不限；大于 0 时给所有目标预算封顶（没传预算就
取该值，传大了被 clamp 下来）。

评审自身的失败和停滞分开计数：连续 3 次 verdict 解析不出来，目标暂停；
连续 5 次传输失败——或一次配额/429 拒绝——目标置为 `usage_limited`。

## 门禁 {#gates}

每个 gate 是一条 shell 命令，在评审之前、于会话的 workspace 目录里执行。
通过的 gate 不花评审调用；失败的 gate 让本轮跳过评审，其 exit code 与输出
尾巴（最多 3000 字符）成为下一轮的提示。

gate 默认超时 300 秒、最多重试 3 次。通过则尝试计数清零；达到重试上限的
那次失败会暂停目标，并在 reason 里点名那条命令，修的时候直接从它下手。
手动 `resume` 也会重置每条 gate 的尝试计数。

## 完成契约 {#contract}

契约用五个可选字段定义终点——`outcome`、`verification`、`constraints`、
`boundaries`、`stop_when`——随目标一起进入评审与续跑提示。契约非空时，
`done` 要求 `verification` 标准有具体证据支撑；违反 constraints 就不算 done。

两种写法。HTTP `set` 时直接传：

```bash
curl -X POST http://127.0.0.1:51789/api/sessions/<id>/goal \
  -H 'Content-Type: application/json' \
  -d '{"action": "set", "objective": "迁移 auth 模块",
       "contract": {"verification": "pytest -q 通过"}}'
```

或在目标消息里写 `label: value` 内联行：

```
迁移 auth 模块
verification: pytest -q 通过
scope: 仅限 src/auth
```

`verify`、`verified by` 都是 `verification`；`preserve` 是 `constraints`；
`scope` 是 `boundaries`；`stop when`、`blocked` 是 `stop_when`。匹配不分
大小写。匹配上的行从目标里剥离——剩下的才是 headline 目标；其他
`word: ...` 行仍是目标正文的一部分。

## 阻塞、等待与恢复 {#recovery}

- **需要你拍板。** 评审只在“只有你能解决的卡点”（决定、凭据、手动步骤）
  时判 `needs_user`。目标置为 `blocked`，循环约在 2、5、10 分钟后自动派
  验证轮复查。每次检查只探 blocker 本身，其 token 计入预算。若检查发现
  blocker 已清除，目标自动恢复且保留轮数与花费；3 次都没清除就保持
  `blocked`，等你手动 `resume`。目标处于 blocked 时你发来的回复也算数：
  你的消息会交评审判断，若阻塞已清除，目标自动恢复并保留轮数与花费。
  普通的 `blocked` verdict 只暂停、不带自动复查。
- **等待。** `wait` 把目标挂到一个进程（`wait_pid`，需手动或评审指定）、
  另一个会话的后台工作（仅评审 verdict 可指定）或定时器（`wait_seconds`）
  后面。进程退出、会话空闲或时间到，屏障解除、循环自己继续。进程/会话
  屏障 30 分钟过期后目标转 paused，不会无限等。评审给出 `wait` 却既没指定
  进程、也没指定会话、也没给时长时不会挂起——直接以 paused 暂停并写明原因。
  `unwait` 提前解除屏障并立即续跑。
- **审批要有人看。** 续跑轮是无人值守的：有人看着时审批弹窗照常，需要审批
  的工具会弹出来等你；没人应答的审批会被拒绝——无人观看 60 秒拒绝，有人
  看着 180 秒无应答也会拒绝。被拒的工具可能把目标拖进 `blocked` 或
  `paused`。需要你拍板的操作请在旁边盯着，或先手动做完再 `resume`。

## 什么时候会停 {#stops}

- **轮数用完。** 默认 50 轮，`max_rounds` 可改。上限管的是花费，不是野心：
  需要更多轮的目标应该先拆小。
- **连续 3 轮没有进展。** 停滞是数出来的，不是感觉出来的：verdict reason
  重复，或连续几轮没有实质工具调用（记账类工具不算），累计 3 次就暂停。
- **预算超了。** 每次续跑之前都会检查上限——评审判 `continue`、gate 失败、
  评审失联都一样，循环失败绕不过去。花费超过 `token_budget` 的那一轮，目标
  置为 `budget_limited`；`resume` 会重置花费再试。
- **某个 gate 重试耗尽。** 同一条 gate 连续失败 3 次，目标暂停并在 reason
  里点名那条命令，修的时候直接从它下手。
- **评审失联。** verdict 连续 3 次解析不出来，目标暂停；连续 5 次传输失败
  或遇到配额拒绝，目标置为 `usage_limited`。
- **等待超时。** 进程/会话屏障挂了 30 分钟还没解除，目标转 paused，不会
  无限等下去。
- **需要你拍板。** 只有你能解决的卡点把目标置为 `blocked`；`needs_user`
  还额外带上面的 2/5/10 分钟自动复查。
- **你发消息抢占。** 你一说话，循环就让路：你的输入优先。
- **进程重启后自动暂停。** 目标是运行时状态，不是承诺。重启后所有还没停的
  目标都以暂停态回来并附原因，需要手动 resume，不会在你背后悄悄继续跑。

## 什么时候不该用 {#not-for}

- **目标没法用证据检验。** “做得好看一点”没有评审能跑的检查；要么改写成
  可观察的样子，要么别用目标模式。
- **一轮就能做完。** 有直接答案的问题不需要在外面套个循环。目标模式适合
  需要好几轮“尝试—检查—修正”的活。
- **只是想定时查一下。** 定时轮询（CI、队列、收件箱）没有需要 judge 用证据
  确认的终点时，改用 [`/loop`](loop.md)。
