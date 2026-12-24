# 循环 Loops

循环是会话内、计时驱动的重复提示。每次唤醒都是该会话里的一次真实 agent
轮次——对着同一段会话历史跑的无头轮次——所以它的输出像任何其他轮次一样实时
出现在对话里。循环不同于[目标模式](goal.md)：目标模式靠独立评审确认目标
达成后才停，而循环靠计时器唤醒、靠下面的条件停。它也不同于 Web 的定时
任务：定时任务是全局的 cron/间隔/单次任务，而循环属于单个会话（每会话至多
一个）。

## 用法 {#usage}

```
/loop [interval] [<prompt>] [--times N] [--later] [--forever] [--until <condition>] [--until-cmd <command>]
/loop status
/loop pause | resume | stop
```

示例：

```
/loop 2m poll CI --times 30
/loop 5m watch the queue --until queue depth reaches zero
/loop 30m check the inbox and flag anything urgent --forever
/loop poll CI
/loop 2m 检查本地健康接口 --until-cmd "curl -sf http://127.0.0.1:8080/health"
/loop
/loop 15m
```

- 间隔写法有 `30s`、`5m`、`2h`、`1d`、`1h30m`、`90sec`、`10min`、
  `1.5h`、`2hours`、`2 days`；前面可以加 `every`，后面也可以接
  `every <duration>`。最小间隔由 `loops.min_interval_seconds` 决定
  （默认 30 秒）。
- 默认首轮立刻执行；`--later` 让首轮等一个间隔（自节奏时等 floor）。
- flags 可以放在 prompt 前后。`--until <condition>` 与
  `--until-cmd <command>` 各取一段文本（直到下一个 flag 或行尾），顺序
  任意，值不能为空；值里含类 flag 文本时用引号括起来。
- 没有 interval 时是自节奏（见下文）：`/loop poll CI`。
- 完全不给 prompt 时——裸 `/loop`、只给 interval（如 `/loop 15m`）或只给
  flags——启动默认任务的 loop（见[默认任务](#default-task)），不再显示
  状态。

`/loop status` 显示 loop 的详情（裸 `/loop` 不再显示）。`pause` 停掉后续
唤醒，但不会打断正在跑的那一轮；`resume` 立即重新排期。`stop` 立即删除
loop，若该会话正有一轮 loop 唤醒在跑，会打断它。又写一条新的 `/loop`
会替换该会话的旧 loop。

## 停止条件 {#stop-conditions}

- **模型自己说。** 回复末尾单独一行输出 `LOOP_COMPLETE`，loop 即完成。
- **`--times N`。** 第 N 轮结束后 complete。
- **`--until <condition>`。** 每轮之后由辅助 judge 判断条件：满足则
  complete；判为不可能则 paused 并附原因；judge 输出坏（或连续 3 次失败）
  则 paused 并提示检查 judge 配置；单次失败 fail-open，继续跑。
- **`--until-cmd <shell command>`。** 确定性停止检查（也可经 API 以
  `until_command` 字段设置）。每轮唤醒轮结束后，在会话 workspace（session
  的 `workspace_dir`，否则当前目录）用 shell 执行该命令，默认超时 300
  秒，超时视为未满足；退出码 0 即满足。与 `--until` 同时给时是 AND
  关系：先跑命令——退出 0 且没有 `--until` 时直接 complete；退出 0 且有
  `--until` 时再请 judge 判定条件；非 0 或超时则本轮不判 judge、也不
  complete，直接排下一轮。用途是把不稳定的 LLM 判定换成确定检查，如
  `--until-cmd "curl -sf http://127.0.0.1:8080/health"` 或
  `--until-cmd "test -f done.txt"`。唤醒文本里会带
  `End condition command: <cmd>`。
- **`max_ticks`（默认 100）。** 达到后以 exhausted 结束。`--forever`
  解除这个上限（同时豁免下面的 30 天过期）；给 `--forever` 的 loop 加
  `--times N` 仍可封顶。
- **存活期。** 超过 `loops.max_lifetime_days`（默认 30 天，`0` 表示关闭）
  后以 expired 结束。`--forever` 让 tick 上限无限且 `expires_at=None`，
  真正一直跑到被停或完成为止。
- **手动控制。** `/loop stop`、`/loop pause` 与会话删除都会结束或移除
  loop（见[存储](#storage)）。显式打断正在跑的 loop 唤醒轮（打断/Esc 动作，
  而不是你自己发消息）会把 loop 置为 paused 而不是排下一轮，`/loop resume`
  可恢复；你自己发消息不会暂停 loop——它只是先执行，之后 loop 照常继续。

没有 `LOOP_COMPLETE`、`--until`、`--until-cmd`、`--times` 或任何上限时，
loop 不会自己知道目标完成了——`LOOP_COMPLETE`、`--until` 与
`--until-cmd` 是"任务做完了、自动停"这件事的说法。

## 自节奏 {#self-paced}

没有 interval 时，每轮结束时由一个辅助 judge（复用
`goals.judge_provider` / `goals.judge_model`，为空时用会话自己的模型）
在 60s–900s 之间选下次延迟。若本轮回复与上轮相同（按 digest 比较），
延迟指数退避：每次翻倍，封顶 `self_paced_ceiling_seconds`；回复变了就
重置退避。

## 默认任务 {#default-task}

不带 prompt 的 `/loop`——裸 `/loop`、只给 interval（如 `/loop 15m`）或只给
flags——启动默认任务的 loop（自节奏或按给定 interval），不再显示状态；
查看详情用 `/loop status`。带了 typed prompt 的 `/loop 5m poll CI` 永远
按 typed prompt 执行，从不读 `loop.md`。

默认任务每次唤醒时现读文件（不缓存）：先看
`<session workspace>/.nova/loop.md`，否则 `<NOVA_HOME>/loop.md`（默认
`~/.nova/loop.md`），都没有时用内置维护任务。空白/空文件与读取失败都
忽略；内容截取前 25000 字节。每次迭代都会重新读，编辑下一轮即生效。

内置默认任务的语义：先续做当前会话里未完成的工作；否则检查当前分支的
review 意见、失败的检查或冲突（能处理的就处理）；若都没事，对已经在
范围内的工作做一次有限的质量检查。它不开始无关工作，也不为破坏性/外部
操作扩大权限。

Loop JSON 的 `prompt` 为空串表示默认任务；`/loop status` 与 TUI 显示
`prompt: (default task)`，Web 显示 `（默认任务）`。

## 什么时候触发 {#timing}

loop 只在会话空闲时触发。会话有 active goal 时，loop 让路。到期时会话正
忙（比如你自己的回合在跑）不消耗 tick，下一 tick 重试。你的消息永远
优先；错过的 tick 不会补跑。

唤醒轮的 origin 是 `headless`，权限模式为默认模式（不是 `dontAsk`）——
与 goal 续跑相同。有人看着时审批照常弹出（180 秒内应答）；无人观看时
60 秒后拒绝。

## 存储与重启 {#storage}

loop 持久化在统一调度引擎里（`scheduled_jobs` 表，`kind=loop`，一个会话
至多一个）。进程重启后 active loop 恢复排期；崩溃时正处在一轮中途的
loop 会被重新排期，而不是丢失。删除会话会一并清理它的 loop。

## 查看与控制 {#visibility}

- **TUI。** 状态栏在 loop 活跃时显示徽标，如 `loop 5m 3/100`（自节奏时是
  `loop self 3/100`）；暂停显示 `loop paused`。终态不常驻。`/loop status`
  显示详情；每轮唤醒作为会话内普通对话轮可见，首行带
  `[loop 3/100 · every 5m]` 标记和 prompt。
- **Web。** Schedules 管理对话框新增 Loops 区块，列出所有会话的 loop
  （状态、ticks、下一次运行，以及 pause/resume/stop 动作）。活动/暂停的
  loop 有 pause/resume/stop；终态（complete、exhausted、expired）有清除
  动作，点击删除该行。Schedules 列表本身只剩全局的 cron/间隔/单次任务。

TUI 的 `/schedules` 命令与全屏管理界面已经移除；跨会话的 loop 总览与
schedules 管理都放在 Web。`/api/schedules` API 保留给 Web 使用。

## 配置 {#configuration}

`config.json` 的 `loops` 块（所有键都可选，默认值如下）：

```json
{"loops": {"min_interval_seconds": 30, "max_ticks": 100, "max_lifetime_days": 30,
           "self_paced_floor_seconds": 60, "self_paced_ceiling_seconds": 900}}
```

| 键 | 默认值 | 说明 |
|-----|---------|---------|
| `min_interval_seconds` | 30 | 允许的最短间隔 |
| `max_ticks` | 100 | 达到后以 exhausted 结束（`--forever` 解除） |
| `max_lifetime_days` | 30 | 达到后以 expired 结束（`0` 关闭；`--forever` 解除） |
| `self_paced_floor_seconds` | 60 | 自节奏最短延迟；也是 `--later` 时首轮的等待 |
| `self_paced_ceiling_seconds` | 900 | 自节奏最长延迟；同时是退避封顶 |

loop 的 judge 复用 `goals.judge_provider` / `goals.judge_model`，不另设
loops 专用 judge。

## loop、goal、schedules 对比 {#comparison}

| | `/loop` | `/goal` | Web 定时任务 |
|---|---------|---------|---------------|
| 触发 | 计时器（固定间隔，或自节奏时由 judge 选延迟） | 每轮后由 judge 判定 | cron 表达式、间隔或单次 |
| 作用域 | 每会话一个 loop | 每会话一个 goal | 全局任务 |
| 结束方式 | `LOOP_COMPLETE`、`--until` judge、`--until-cmd` 确定性检查、`--times`、tick/存活上限或手动停 | judge 用证据确认目标达成 | 跑到被暂停或删除为止 |
| 适合场景 | 轮询 CI、盯队列、定期查收件箱 | 有明确终点的多轮活 | 跨会话的周期性无人值守任务 |

judge 驱动的场景见[目标模式](goal.md)，loop 在终端里怎么看见见
[TUI](../tui/index.md)。
