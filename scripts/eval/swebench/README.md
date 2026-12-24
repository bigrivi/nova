# SWE-bench 试点脚手架

把 Nova 在无人值守下针对单个任务的工作副本跑完并留 `git diff`。
判分（FAIL_TO_PASS / PASS_TO_PASS、补丁应用、日志解析）全部在外部
正式 SWE-bench harness，本目录不做任何判分、也不接入 GitHub Actions。

| 文件 | 作用 |
|---|---|
| `permissions.example.json` | 隔离 `NOVA_HOME` 的权限模板（`mode: acceptEdits` + 收窄的 `shell.allow`） |
| `config.example.json` | 试点 `config.json` 的 `compaction` 块片段：调大的 snip 阈值（非产品默认，无密钥） |
| `run_task.sh` | 单任务 wrapper：临时 `NOVA_HOME` + 墙钟超时 + `nova run` |
| `Dockerfile` | Nova 本体容器镜像（隔离宿主机直跑） |
| `Dockerfile.dockerignore` | Dockerfile 同目录的构建上下文裁剪（BuildKit 依 `-f` 路径读取） |

## 前置

- **工作副本由外部准备**：目标仓库在基线提交上的干净副本（建议独立
  目录或 worktree），提示词由 harness 给出。Nova 原地编辑该副本，
  harness 事后在其中取 `git diff` 作为预测补丁。
- **模型凭据**：调用方自备一份含 provider 凭据的 `config.json` 路径，
  经 `SOURCE_CONFIG` 传入。脚本只把它拷入临时 `NOVA_HOME`（0600），
  不内置密钥、不回显内容、任务结束整目录删除（`KEEP_TMP=1` 调试时例外）。
- **工具**：本机直跑需要 `nova` 在 PATH 上、`timeout`（GNU coreutils；
  macOS 自带 `/usr/bin/timeout` 亦可）；容器跑用下方 Dockerfile 镜像
  （镜像内已装 `coreutils`/`git`/`bash`）。

## 三件套用法

```bash
# 1) 容器（构建上下文为仓库根）：
docker build -f scripts/eval/swebench/Dockerfile -t nova-swebench:pilot .
docker run --rm -v "$PWD/<workcopy>:/work/<repo>" \
  -v "$PWD/<config.json>:/run/config.json:ro" \
  nova-swebench:pilot   # 默认冒烟入口 import nova 自检
# 真实单任务在容器内发（wrapper 已随镜像入 /opt/swebench/）：
#   SOURCE_CONFIG=/run/config.json PROVIDER=<p> MODEL=<m> \
#     /opt/swebench/run_task.sh /work/<repo> "<prompt>"

# 2) 单任务（host 或容器内均可）：
SOURCE_CONFIG=/path/to/config.json PROVIDER=<p> MODEL=<m> WALL_SECONDS=1800 \
  scripts/eval/swebench/run_task.sh <workspace> <prompt...>
# 提示词可改走文件：PROMPT_FILE=task.txt run_task.sh <workspace>

# 3) 不真跑模型、只看拼装结果：
DRY_RUN=1 SOURCE_CONFIG=... PROVIDER=<p> MODEL=<m> \
  scripts/eval/swebench/run_task.sh <workspace> <prompt...>
```

`run_task.sh` 每次新建临时 `NOVA_HOME`，拷入模板 `permissions.json`
与调用方的 `config.json`，以该目录为 `NOVA_HOME` 环境变量运行：

```text
timeout --foreground <WALL_SECONDS> nova run --workspace <repo> \
  --permission-mode acceptEdits [--provider <p>] [--model <m>] <prompt>
```

## 权限面说明

`permissions.json` 的真实 schema（`nova/tools/permissions.py`、
`nova/tools/shell/policy.py`，`tests/test_shell_policy.py` 钉死）：

- 位置：`$NOVA_HOME/permissions.json`（`NOVA_HOME` 未设时 `~/.nova`）。
- `mode`：`ask` | `dontAsk` | `acceptEdits`，无法识别回退 `ask`。
- `shell.allow`：字符串前缀规则，**大小写不敏感、锚定命令开头逐子命令
  匹配**（复合命令 `a && b` 逐条判定，`*` 是唯一通配符，其余字符按
  字面）；判定顺序为 block → allow → workspace scope → ask → 未识别放行。
  注意 `allow` 在 `block` 之下：任何条目都放行不了 hardline（如 `rm -rf /`）。
- `tools` 块：per-tool effect（`allow`/`ask`/`deny`），本模板留空 = 全放行
  （未设即 allow），凭据路径仍由内置规则单独拦截。

本模板的 `shell.allow` 收窄到试点实际需要的面，每条只覆盖一类命令：

| 前缀 | 理由 |
|---|---|
| `pytest` / `pytest *` | 单文件/单用例测试命令（裸跑与带参两种形态） |
| `python -m pytest` / `python -m pytest *` | 同上，经模块方式调用 |
| `python3 -m pytest` / `python3 -m pytest *` | 同上，SWE 环境镜像里解释器多为 `python3` |
| `git status` / `git status *` | 只读：看工作区状态 |
| `git diff` / `git diff *` | 只读：自查改动、收尾留 diff |
| `python -c *` / `python3 -c *` | 小探针：复现/验证片段 |

明确**不**预批 `rm`、`curl`、`chmod`、`git push` 等高危前缀：它们仍走
内置 ask/block 规则。但注意这不是白名单姿态——**未被任何规则命中的命令
默认放行**（`curl -s https://…` 实测即 `allow`，见下方校验输出）。
预批列表的作用是让“被内置规则标记、但试点确实需要”的命令免人工确认，
不是把其余命令关进笼子；真正的硬拦截只有 block 规则与凭据规则。

模式语义（无人值守下）：`acceptEdits` 只把“改动可证明留在 workspace 内”
这类 ask 降级放行，凭据类规则（`.env`、`~/.ssh` 等）与 hardline 永不降级；
其余 ask 在无头运行时被拒绝而非挂起等人。仍会被拒的情形举例：触碰凭据
路径、命中 block 的命令、workspace 外写入、以及未被预批又命中 ask 规则的
命令（如 `chmod 777 f`、`git push --force`）。被拒的工具调用由 agent 换
路径或报告失败，不会卡死整轮。

## 试点 compaction 配置（`config.example.json`）

本文件只是一个 `compaction` 块**片段**，不是完整 `config.json`：把它的
`compaction` 块合并进调用方自备的 `config.json`（同名键以片段为准、其余
块不动、无任何密钥），再经 `SOURCE_CONFIG` 传入 `run_task.sh`。所有键都归属
`settings.py` 的 `CompactionSettings`（`nova/settings.py:327`），经
`_parse_compaction_config`（`nova/settings.py:1031`）读入
`Settings.compaction`（`nova/settings.py:1271`）：

| 键 | 产品默认 | 试点建议值 | 键名来源 |
|---|---|---|---|
| `snip_max_chars` | 2000 | **12000** | `nova/settings.py:338`，解析 `:1042` |
| `snip_tool_output_token_budget` | 50000 | **120000** | `nova/settings.py:339`，解析 `:1043` |
| `snip_preserve_last_n_messages` | 12 | **24** | `nova/settings.py:342`，解析 `:1046`（别名 `snip_preserve_last_n_turns`，`:1048`） |
| `provider` / `model` | `""` | `""`（占位） | `nova/settings.py:334`，解析 `:1038` |

理由：默认 2000 字符会把一条 pytest 失败输出拦腰截断，中段报错细节在
Layer 1 snip 后即丢，agent 只能重跑命令碰运气。试点把单条工具结果截断线
放宽到 12000 字符、最近工具输出的原文总预算放宽到 120000 token、原文保留
的最近消息由 12 条翻倍到 24 条，让跨多轮的报错/栈段在上下文里活得更久。

代价（权衡，须知情）：保留越多，上下文占用越高——Layer 2 摘要触发得更晚、
每轮携带的历史更长、token 成本随任务轮次线性上升；长任务里它挤压的是
“新一轮测试输出”的可用空间。以上阈值是**在模板中固定的试点值，非产品
默认**，只对隔离的试点 `NOVA_HOME` 生效，不要回写常驻环境。模型窗口若
小于约 256k，`snip_tool_output_token_budget` 应下调到窗口的一半左右。

`provider`/`model` 在 `compaction` 块里是摘要模型的路由：空串表示用
agent 自己的路由摘要（`nova/settings.py:330`）。模板保持空串（占位），
需要小模型做摘要时才填真实别名；试点 agent 本身的 provider/model 仍走
`run_task.sh` 的 `PROVIDER`/`MODEL`，与此无关。

实测：模板经 `nova/settings.py` 的真实解析函数验证，输出
`snip_max_chars: default=2000 -> pilot=12000`、
`snip_tool_output_token_budget: default=50000 -> pilot=120000`、
`snip_preserve_last_n_messages: default=12 -> pilot=24`，`PARSE_OK`；
`python -m json.tool` 校验合法。

## 退出码表

| 码 | 语义 |
|---|---|
| 0 | agent 本轮正常结束（他是否改对由外部 harness 判分） |
| 124 | 墙钟到期被 `timeout` 终止（未用 `--preserve-status`，故可与失败区分） |
| 1 | `nova run` 失败（error/cancelled 帧）或本脚本前置检查失败 |
| 2 | 本轮停在需要人类处（input/approval-required 帧，即权限面拒绝了关键调用） |
| 64 | 用法错误：缺 workspace/prompt 或 `SOURCE_CONFIG` 不可读 |
| 127 | PATH 上找不到 `timeout` 或 nova 可执行文件 |
| 其他非零 | `nova run` 原样透传（如 130 中断） |

## 与现行实现的偏差（如实记录，试点前须处理）

1. **`--config` 不是路径参数。** 现行 CLI 的 `nova run --config` 接受
   可重复的 `KEY=VALUE` 覆盖（`nova/__main__.py`、`nova/cli/console.py`），
   把 `<tmp>/config.json` 传给它会被当设置名拒绝。凭据的正确投递方式是
   `NOVA_HOME` 目录里的 `config.json`，本脚本即如此；故任务描述里
   `--config <tmp NOVA_HOME>/config.json` 的拼法未照抄。
2. **`--permission-mode` 尚未落地。** 本脚手架按并行 lane 的确切拼写
   `--permission-mode acceptEdits` 传参，但当前 `__main__.py` 无此参数，
   且 `nova run` 在 `nova/cli/console.py` 把本轮模式硬编码为 `dontAsk`
   （覆盖 `permissions.json` 的 `mode`）。该 lane 合入前真实运行会因未知
   参数以码 2 退出；合入后无需改脚本。试点启动前须确认此依赖已满足。
3. **裸前缀的边界。** `pytest` 这类无尾随空格的条目是锚定前缀而非词匹配，
   也会命中 `pytestxyz` 之类同前缀可执行名；内置 ask 规则基本不以这类名
   为目标，残余风险低，收窄时可改只保留带 `*` 的形态（裸 `pytest` 本就会
   被默认放行）。

## 校验命令与实测输出

权限模板必须经仓库解析代码验证（`load_permission_mode` +
`load_rule_set`，即 `nova/tools/permissions.py` 与
`nova/tools/shell/policy.py`）：

```bash
.venv/bin/python - <<'PY'
from nova.tools.permissions import load_permission_mode
from nova.tools.shell.policy import load_rule_set
p = "scripts/eval/swebench/permissions.example.json"
print("mode:", load_permission_mode(p))
rules = load_rule_set(p)
for cmd in ["pytest", "pytest tests/test_x.py -q", "python -m pytest tests/", "python3 -m pytest -q",
            "git status --porcelain", "git diff --stat HEAD", "python3 -c 'print(1)'",
            "rm -rf /", "chmod 777 f", "curl -s https://example.com", "git push --force"]:
    d = rules.classify(cmd)
    print(f"{d.effect:6} approval={d.needs_approval} {cmd}")
PY
```

实测输出（2026-12-24，本机 `.venv`）：

```text
mode: acceptEdits
allow  approval=False pytest
allow  approval=False pytest tests/test_x.py -q
allow  approval=False python -m pytest tests/
allow  approval=False python3 -m pytest -q
allow  approval=False git status --porcelain
allow  approval=False git diff --stat HEAD
allow  approval=False python3 -c 'print(1)'
block  approval=False rm -rf /
ask    approval=True chmod 777 f
allow  approval=False curl -s https://example.com
ask    approval=True git push --force
```

脚本与镜像的静态/伪造验证（不真跑模型）：

```bash
bash -n scripts/eval/swebench/run_task.sh   # 本次实测：通过（无输出）
DRY_RUN=1 SOURCE_CONFIG=<config.json> PROVIDER=p MODEL=m \
  scripts/eval/swebench/run_task.sh <ws> fix the bug
# 实测拼装：timeout --foreground 1800 <nova> run --workspace <ws> \
#   --permission-mode acceptEdits --provider p --model m fix\ the\ bug
```

本机另以假 `nova` 可执行文件验证了退出码透传（假进程退出 7 → wrapper
退出 7）、墙钟超时（`WALL_SECONDS=1` 对 sleep 5 的假进程 → 124）与
缺 `SOURCE_CONFIG` 时以 64 退出，均与上表一致。Dockerfile 的
`docker build` 本机因 daemon 未运行未能构建（`docker info` 与
`docker build` 均报连接 `/var/run/docker.sock` 失败），仅做静态检查；
镜像内冒烟入口 `python -c "import nova.__main__; print(nova.__version__)"`
已在本机 `.venv` 以同一表达式验证可运行（输出版本号、退出 0）。
试点启动前须在有 daemon 的环境真构建一次。

## 残余风险

- 上述偏差 1、2 是试点硬前置，尤其第 2 条：lane 未合入前脚手架不可用，
  且 `dontAsk` 硬编码意味着即便绕过参数报错，`acceptEdits` 的降级放行
  也不会生效（未预批的 ask 一律拒绝，可能误伤合法的 workspace 内变异）。
- 权限面不是白名单：未命中规则的命令默认放行（含裸 `curl`）；试点环境
  若要求网络侧零信任，需在容器网络层另行隔离，本目录不提供。
- `python -c *` 预批等于预批任意代码执行；这是为复现探针保留的口，
  仅在一次性工作副本 + 容器/隔离环境中可接受，勿带入常驻环境。
- 基础镜像 `python:3.12-slim` 未按目标仓库官方环境对齐：不同仓库的测试
  依赖（系统库、解释器版本）须在真跑前逐仓验证；pip 按 `pyproject.toml`
  解析，不锁 `uv.lock`，构建可复现性弱于锁文件路线。
- `run_task.sh` 的清理仅对本脚本 `mktemp` 的目录做 `rm -rf`（带前缀断言）；
  临时目录含凭据副本，`KEEP_TMP=1` 调试后须自行删除。
