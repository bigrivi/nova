# SWE-bench pilot scaffolding

Run Nova unattended on a single task's working copy to completion and keep the
`git diff`. All scoring (FAIL_TO_PASS / PASS_TO_PASS, patch application, log
parsing) happens in the external official SWE-bench harness; this directory
does no scoring and is not wired into GitHub Actions.

| File | Purpose |
|---|---|
| `permissions.example.json` | Permission template for an isolated `NOVA_HOME` (`mode: acceptEdits` + narrowed `shell.allow`) |
| `config.example.json` | Snippet of the pilot `config.json` `compaction` block: enlarged snip thresholds (not product defaults, no secrets) |
| `run_task.sh` | Single-task wrapper: temporary `NOVA_HOME` + wall-clock timeout + `nova run` |
| `Dockerfile` | Nova container image (isolated from running directly on the host) |
| `Dockerfile.dockerignore` | Build-context trimming beside the Dockerfile (BuildKit reads it via the `-f` path) |

## Prerequisites

- **The working copy is prepared externally**: a clean copy of the target repo
  at its baseline commit (a separate directory or worktree is recommended);
  the harness supplies the prompt. Nova edits that copy in place, and the
  harness afterwards takes its `git diff` as the predicted patch.
- **Model credentials**: the caller supplies a `config.json` path holding
  provider credentials, passed via `SOURCE_CONFIG`. The script only copies it
  into a temporary `NOVA_HOME` (0600); it embeds no secrets, never echoes the
  contents, and deletes the whole directory when the task ends (`KEEP_TMP=1`
  excepted for debugging).
- **Tools**: running directly on the host needs `nova` on PATH and `timeout`
  (GNU coreutils; macOS's built-in `/usr/bin/timeout` also works); the
  container route uses the Dockerfile image below (with `coreutils`/`git`/`bash`
  already installed).

## Usage: the three steps

```bash
# 1) Container (build context = repo root):
docker build -f scripts/eval/swebench/Dockerfile -t nova-swebench:pilot .
docker run --rm -v "$PWD/<workcopy>:/work/<repo>" \
  -v "$PWD/<config.json>:/run/config.json:ro" \
  nova-swebench:pilot   # default smoke entrypoint: import nova self-check
# Run a real single task inside the container (the wrapper ships in /opt/swebench/):
#   SOURCE_CONFIG=/run/config.json PROVIDER=<p> MODEL=<m> \
#     /opt/swebench/run_task.sh /work/<repo> "<prompt>"

# 2) Single task (on the host or in a container):
SOURCE_CONFIG=/path/to/config.json PROVIDER=<p> MODEL=<m> WALL_SECONDS=1800 \
  scripts/eval/swebench/run_task.sh <workspace> <prompt...>
# The prompt can also come from a file: PROMPT_FILE=task.txt run_task.sh <workspace>

# 3) Assemble only, without actually running the model:
DRY_RUN=1 SOURCE_CONFIG=... PROVIDER=<p> MODEL=<m> \
  scripts/eval/swebench/run_task.sh <workspace> <prompt...>
```

Each `run_task.sh` invocation creates a fresh temporary `NOVA_HOME`, copies in
the template `permissions.json` and the caller's `config.json`, and runs with
that directory as the `NOVA_HOME` environment variable:

```text
timeout --foreground <WALL_SECONDS> nova run --workspace <repo> \
  --permission-mode acceptEdits [--provider <p>] [--model <m>] <prompt>
```

## Permission surface

The real schema of `permissions.json` (`nova/tools/permissions.py`,
`nova/tools/shell/policy.py`, pinned by `tests/test_shell_policy.py`):

- Location: `$NOVA_HOME/permissions.json` (`~/.nova` when `NOVA_HOME` is unset).
- `mode`: `ask` | `dontAsk` | `acceptEdits`; unrecognized values fall back to `ask`.
- `shell.allow`: string-prefix rules, **case-insensitive and anchored at the
  start of the command, matched per subcommand** (a compound command `a && b`
  is judged subcommand by subcommand; `*` is the only wildcard, everything
  else is literal). Evaluation order is block -> allow -> workspace scope ->
  ask -> allow for anything unrecognized. Note that `allow` sits *below*
  `block`: no entry can allow a hardline command (such as `rm -rf /`).
- `tools` block: per-tool effect (`allow`/`ask`/`deny`); leaving this template
  empty means allow-all (unset = allow), while credential paths are still
  intercepted separately by built-in rules.

This template narrows `shell.allow` to what the pilot actually needs, one
entry per command class:

| Prefix | Rationale |
|---|---|
| `pytest` / `pytest *` | Single-file / single-case test commands (bare and with arguments) |
| `python -m pytest` / `python -m pytest *` | Same, invoked as a module |
| `python3 -m pytest` / `python3 -m pytest *` | Same; in SWE environment images the interpreter is usually `python3` |
| `git status` / `git status *` | Read-only: inspect workspace state |
| `git diff` / `git diff *` | Read-only: review changes, leave a diff at the end |
| `python -c *` / `python3 -c *` | Small probes: reproduction / verification snippets |

High-risk prefixes such as `rm`, `curl`, `chmod`, and `git push` are
deliberately **not** pre-approved: they still go through the built-in
ask/block rules. But note this is not a whitelist posture — **a command
matched by no rule at all is allowed by default** (`curl -s https://...` measured
`allow`; see the verification output below). The pre-approval list exists so
that commands flagged by built-in rules but genuinely needed by the pilot do
not need a human confirmation; it does not cage everything else. The real hard
stops are the block rules and the credential rules.

Mode semantics (unattended): `acceptEdits` only downgrades asks of the kind
"the change provably stays inside the workspace"; credential rules (`.env`,
`~/.ssh`, etc.) and hardlines are never downgraded; any other ask is refused
rather than blocking forever in a headless run. Examples that are still
refused: touching credential paths, commands hitting `block`, writes outside
the workspace, and unapproved commands hitting an ask rule (such as
`chmod 777 f`, `git push --force`). A refused tool call makes the agent take
another path or report failure; it never hangs the whole turn.

## Pilot compaction configuration (`config.example.json`)

This file is only a `compaction` block **snippet**, not a complete
`config.json`: merge its `compaction` block into the caller's own
`config.json` (snippet keys win on conflict, other blocks untouched, no
secrets anywhere), then pass it to `run_task.sh` via `SOURCE_CONFIG`. Every
key belongs to `CompactionSettings` in `nova/settings/models.py:323`,
read via `_parse_compaction_config` (`nova/settings/parsers.py:480`) into
`Settings.compaction` (`nova/settings/settings.py:127`):

| Key | Product default | Pilot suggestion | Key-name source |
|---|---|---|---|
| `snip_max_chars` | 2000 | **12000** | `nova/settings/models.py:334`, parsed at `nova/settings/parsers.py:488` |
| `snip_tool_output_token_budget` | 50000 | **120000** | `nova/settings/models.py:335`, parsed at `nova/settings/parsers.py:489` |
| `snip_preserve_last_n_messages` | 12 | **24** | `nova/settings/models.py:338`, parsed at `nova/settings/parsers.py:492` (alias `snip_preserve_last_n_turns`, `:494`) |
| `provider` / `model` | `""` | `""` (placeholder) | `nova/settings/models.py:330`, parsed at `nova/settings/parsers.py:484` |

Rationale: the default 2000 characters truncates a pytest failure output
mid-stream, and the error details in the middle are lost right after the
Layer 1 snip, leaving the agent to rerun commands and hope. The pilot raises
the per-tool-result truncation line to 12000 characters, the total
verbatim budget for recent tool outputs to 120000 tokens, and the number of
recent messages kept verbatim from 12 to 24, so multi-turn error/stack
details survive in context longer.

Cost (a trade-off to accept knowingly): keeping more raises context usage —
Layer 2 summarization triggers later, each turn carries more history, and
token cost grows linearly with task turns; on long tasks what it squeezes is
the room available for "the next round of test output". These thresholds are
**pilot values fixed in the template, not product defaults**, effective only
in the isolated pilot `NOVA_HOME`; do not write them back to the resident
environment. If the model window is smaller than ~256k, lower
`snip_tool_output_token_budget` to roughly half the window.

In the `compaction` block, `provider`/`model` route the summarization model:
an empty string means summarize via the agent's own route
(`nova/settings/models.py:330`). The template keeps them empty (placeholder); fill
in a real alias only when a small model should summarize. The pilot agent's
own provider/model still go through `PROVIDER`/`MODEL` in `run_task.sh` and
are unrelated.

Measured: the template was verified through the real parsing functions in
`nova/settings/`, producing `snip_max_chars: default=2000 -> pilot=12000`,
`snip_tool_output_token_budget: default=50000 -> pilot=120000`,
`snip_preserve_last_n_messages: default=12 -> pilot=24`, and `PARSE_OK`;
`python -m json.tool` confirms it is valid JSON.

## Exit code table

| Code | Meaning |
|---|---|
| 0 | The agent turn ended normally (whether it fixed anything is scored by the external harness) |
| 124 | Wall clock expired and `timeout` killed the turn (no `--preserve-status`, so it is distinguishable from failure) |
| 1 | `nova run` failed (error/cancelled frame), or this script's pre-flight checks failed |
| 2 | The turn stopped needing a human (input/approval-required frame — the permission surface refused a critical call) |
| 64 | Usage error: missing workspace/prompt, or `SOURCE_CONFIG` unreadable |
| 127 | `timeout` or the nova executable not found on PATH |
| Other non-zero | Passed through from `nova run` unchanged (e.g. 130 interruption) |

## Deviations from the current implementation (recorded as-is; resolve before the pilot)

1. **`--config` is not a path argument.** The current CLI's
   `nova run --config` accepts repeatable `KEY=VALUE` overrides
   (`nova/__main__.py`, `nova/cli/console.py`); passing `<tmp>/config.json`
   to it would be rejected as a setting name. The correct way to deliver
   credentials is the `config.json` inside the `NOVA_HOME` directory, which
   is what this script does; the `--config <tmp NOVA_HOME>/config.json`
   spelling in the task description was therefore not copied verbatim.
2. **`--permission-mode` has not landed yet.** This scaffolding passes
   `--permission-mode acceptEdits` with the exact spelling of the parallel
   lane, but the current `__main__.py` has no such parameter, and
   `nova run` in `nova/cli/console.py` hardcodes this turn's mode to
   `dontAsk` (overriding the `mode` in `permissions.json`). Until that lane
   lands, a real run exits with code 2 on the unknown argument; once it
   lands, no script change is needed. Confirm this dependency is satisfied
   before starting the pilot.
3. **Bare-prefix boundaries.** An entry like `pytest` with no trailing space
   is an anchored prefix, not a word match, so it also hits same-prefix
   executable names like `pytestxyz`; built-in ask rules hardly target such
   names, so the residual risk is low, and when narrowing you may keep only
   the `*` forms (bare `pytest` is allowed by default anyway).

## Verification commands and measured output

The permission template must be verified through the repo's parsing code
(`load_permission_mode` + `load_rule_set`, i.e. `nova/tools/permissions.py`
and `nova/tools/shell/policy.py`):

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

Measured output (2026-12-24, local `.venv`):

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

Static / fabricated verification of the script and image (no real model runs):

```bash
bash -n scripts/eval/swebench/run_task.sh   # this run: passed (no output)
DRY_RUN=1 SOURCE_CONFIG=<config.json> PROVIDER=p MODEL=m \
  scripts/eval/swebench/run_task.sh <ws> fix the bug
# Measured assembly: timeout --foreground 1800 <nova> run --workspace <ws> \
#   --permission-mode acceptEdits --provider p --model m fix\ the\ bug
```

Exit-code pass-through was also verified locally with a fake `nova`
executable (fake process exit 7 -> wrapper exit 7), the wall-clock timeout
(`WALL_SECONDS=1` against a fake process sleeping 5 -> 124), and exit 64 when
`SOURCE_CONFIG` is missing — all matching the table above. The Dockerfile's
`docker build` could not run on this machine because the daemon was not
running (`docker info` and `docker build` both failed to connect to
`/var/run/docker.sock`), so only static checks were done; the in-image smoke
entrypoint `python -c "import nova.__main__; print(nova.__version__)"` was
verified runnable as the same expression in this machine's `.venv` (prints
the version, exit 0). Build the image for real once in an environment with a
daemon before starting the pilot.

## Residual risks

- Deviations 1 and 2 above are hard prerequisites for the pilot, especially
  deviation 2: the scaffolding is unusable until that lane lands, and the
  hardcoded `dontAsk` means that even if the unknown-argument error were
  bypassed, `acceptEdits` downgrades would not take effect (unapproved asks
  are all refused, which may block legitimate in-workspace mutations).
- The permission surface is not a whitelist: commands matching no rule are
  allowed by default (including bare `curl`); if the pilot environment
  requires zero network trust, isolate at the container network layer
  instead — this directory provides no such isolation.
- Pre-approving `python -c *` equals pre-approving arbitrary code execution;
  this opening is kept for reproduction probes and is acceptable only in a
  throwaway working copy plus a container/isolated environment. Do not carry
  it into the resident environment.
- The base image `python:3.12-slim` is not aligned with each target repo's
  official environment: test dependencies (system libraries, interpreter
  versions) differ per repo and must be verified repo by repo before real
  runs; pip resolves from `pyproject.toml` without locking `uv.lock`, so
  build reproducibility is weaker than a lockfile route.
- `run_task.sh` cleanup only `rm -rf`s directories created by this script's
  own `mktemp` (with a prefix assertion); the temporary directory holds a
  credential copy — delete it yourself after debugging with `KEEP_TMP=1`.
