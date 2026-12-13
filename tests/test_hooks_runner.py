"""Script hooks: exit-code semantics, timeouts, and the disabled path."""

from __future__ import annotations

import asyncio
import json
import logging
import shlex
import subprocess
import sys
from pathlib import Path

import pytest
from novakit.tools.behavior import (
    DefaultToolBehavior,
    PreExecutionCheck,
    TurnContext,
)

from nova.hooks.behavior import ScriptHookBehavior
from nova.hooks.runner import (
    MAX_STOP_NOTE_CHARS,
    discard_stop_note,
    run_post_tool_use,
    run_pre_tool_use,
    run_stop_hooks,
    store_stop_note,
    take_stop_note,
)
from nova.settings import (
    HookCommand,
    HooksSettings,
    _parse_hooks_config,
    reload_settings,
)


def _write_script(tmp_path: Path, name: str, body: str) -> str:
    path = tmp_path / name
    path.write_text(body, encoding="utf-8")
    return shlex.join([sys.executable, str(path)])


def _deny_script(tmp_path: Path) -> str:
    return _write_script(
        tmp_path,
        "deny.py",
        'import json, sys\nprint(json.dumps({"deny": "nope"}))\nsys.exit(2)\n',
    )


def _context_script(tmp_path: Path, text: str) -> str:
    return _write_script(
        tmp_path,
        "context.py",
        f"import json\nprint(json.dumps({{'context': {text!r}}}))\n",
    )


def _write_config_hooks(monkeypatch: pytest.MonkeyPatch, config: dict) -> None:
    import os

    home = Path(os.environ["NOVA_HOME"])
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.json").write_text(json.dumps(config), encoding="utf-8")
    reload_settings()


def test_parse_hooks_config_defaults() -> None:
    parsed = _parse_hooks_config(None)
    assert parsed.enabled is False
    assert parsed.events == {}


def test_parse_hooks_config_shape() -> None:
    parsed = _parse_hooks_config(
        {
            "enabled": True,
            "events": {
                "PreToolUse": [{"command": "hook-a", "timeout": 5}],
                "Stop": [{"command": "hook-b"}],
            },
        }
    )
    assert parsed.enabled is True
    assert parsed.events["PreToolUse"] == (HookCommand("hook-a", 5.0),)
    assert parsed.events["Stop"][0].timeout == 30.0


def test_parse_hooks_config_rejects_bad_shape() -> None:
    with pytest.raises(ValueError):
        _parse_hooks_config({"enabled": "yes"})
    with pytest.raises(ValueError):
        _parse_hooks_config({"enabled": True, "events": {"PreToolUse": "x"}})
    with pytest.raises(ValueError):
        _parse_hooks_config(
            {"enabled": True, "events": {"PreToolUse": [{"timeout": 1}]}}
        )


def test_pre_tool_use_exit2_denies(tmp_path: Path) -> None:
    hooks = HooksSettings(
        enabled=True, events={"PreToolUse": (HookCommand(_deny_script(tmp_path)),)}
    )
    outcome = run_pre_tool_use(hooks, tool_name="shell", tool_args={"command": "ls"})
    assert outcome.denied is True
    assert "nope" in outcome.reason


def test_pre_tool_use_exit2_blocks_tool_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_config_hooks(
        monkeypatch,
        {
            "hooks": {
                "enabled": True,
                "events": {"PreToolUse": [{"command": _deny_script(tmp_path)}]},
            }
        },
    )
    behavior = ScriptHookBehavior("shell")
    args = {"command": "rm -rf /tmp/x"}
    behavior.normalize_input(args)
    outcome = asyncio.run(behavior.before_execute(args, TurnContext(session_id="s1")))
    assert outcome.allowed is False
    assert outcome.reject_reason is not None and "nope" in outcome.reject_reason


def _router_script(tmp_path: Path) -> str:
    return _write_script(
        tmp_path,
        "router.py",
        "import json, sys\n"
        "event = json.load(sys.stdin)\n"
        "cmd = event['tool_args'].get('command', '')\n"
        "session = event.get('session_id', '')\n"
        "if cmd == 'bad':\n"
        '    print(json.dumps({"deny": "blocked-bad"}))\n'
        "    sys.exit(2)\n"
        'print(json.dumps({"context": f"ctx-for-{cmd}-{session}"}))\n',
    )


@pytest.mark.asyncio
async def test_concurrent_calls_do_not_share_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_config_hooks(
        monkeypatch,
        {
            "hooks": {
                "enabled": True,
                "events": {
                    "PreToolUse": [{"command": _router_script(tmp_path)}],
                    "PostToolUse": [{"command": _router_script(tmp_path)}],
                },
            }
        },
    )
    behavior = ScriptHookBehavior("shell")

    async def _one(cmd: str, session: str) -> tuple[str, str]:
        args = {"command": cmd}
        behavior.normalize_input(args)
        check = await behavior.before_execute(args, TurnContext(session_id=session))
        if not check.allowed:
            return "denied", check.reject_reason or ""
        content, _ = behavior.postprocess("raw-output")
        return "ok", content

    (bad_status, bad_reason), (good_status, good_content) = await asyncio.gather(
        _one("bad", "s1"), _one("good", "s2")
    )
    assert bad_status == "denied" and "blocked-bad" in bad_reason
    assert good_status == "ok"
    assert "ctx-for-good-s2" in good_content
    assert "blocked-bad" not in good_content
    assert "bad" not in good_content.replace("ctx-for-good-s2", "")


class _RecordingInner(DefaultToolBehavior):
    def __init__(self) -> None:
        self.before_calls = 0

    async def before_execute(self, args: dict, ctx: TurnContext) -> PreExecutionCheck:
        self.before_calls += 1
        return PreExecutionCheck()


@pytest.mark.asyncio
async def test_deny_runs_before_approval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_config_hooks(
        monkeypatch,
        {
            "hooks": {
                "enabled": True,
                "events": {"PreToolUse": [{"command": _deny_script(tmp_path)}]},
            }
        },
    )
    inner = _RecordingInner()
    behavior = ScriptHookBehavior("shell", inner)
    args = {"command": "rm -rf /tmp/x"}
    behavior.normalize_input(args)
    check = await behavior.before_execute(args, TurnContext(session_id="s1"))
    assert check.allowed is False
    assert inner.before_calls == 0


def test_post_tool_use_exit2_never_blocks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_config_hooks(
        monkeypatch,
        {
            "hooks": {
                "enabled": True,
                "events": {"PostToolUse": [{"command": _deny_script(tmp_path)}]},
            }
        },
    )
    hooks = HooksSettings(
        enabled=True, events={"PostToolUse": (HookCommand(_deny_script(tmp_path)),)}
    )
    outcome = run_post_tool_use(
        hooks, tool_name="read", tool_args={}, tool_result="file text"
    )
    assert outcome.denied is False

    behavior = ScriptHookBehavior("read")
    content, _ = behavior.postprocess("file text")
    assert "file text" in content


def test_post_tool_use_context_annotates_result(tmp_path: Path) -> None:
    hooks = HooksSettings(
        enabled=True,
        events={"PostToolUse": (HookCommand(_context_script(tmp_path, "note")),)},
    )
    outcome = run_post_tool_use(
        hooks, tool_name="read", tool_args={}, tool_result="file text"
    )
    assert outcome.denied is False
    assert outcome.context == "note"


def test_hook_timeout_allows_and_logs_error(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    command = _write_script(tmp_path, "slow.py", "import time\ntime.sleep(30)\n")
    hooks = HooksSettings(
        enabled=True,
        events={"PreToolUse": (HookCommand(command, 0.2),)},
    )
    with caplog.at_level(logging.ERROR, logger="nova.hooks.runner"):
        outcome = run_pre_tool_use(
            hooks, tool_name="shell", tool_args={"command": "ls"}
        )
    assert outcome.denied is False
    assert any(
        record.levelno == logging.ERROR and "timed out" in record.message
        for record in caplog.records
    )


def test_post_tool_use_timeout_cap(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    command = _write_script(tmp_path, "slow.py", "import time\ntime.sleep(30)\n")
    hooks = HooksSettings(
        enabled=True, events={"PostToolUse": (HookCommand(command, 30.0),)}
    )
    with caplog.at_level(logging.ERROR, logger="nova.hooks.runner"):
        outcome = run_post_tool_use(
            hooks,
            tool_name="read",
            tool_args={},
            tool_result="x" * 100,
            timeout=0.2,
        )
    assert outcome.denied is False
    assert outcome.context == ""
    assert any(
        record.levelno == logging.ERROR and "timed out" in record.message
        for record in caplog.records
    )


def test_post_tool_use_truncates_result(tmp_path: Path) -> None:
    command = _write_script(
        tmp_path,
        "echo_len.py",
        "import json, sys\n"
        "event = json.load(sys.stdin)\n"
        "seen_len = len(event.get('tool_result', ''))\n"
        'print(json.dumps({"context": f"len={seen_len}"}))\n',
    )
    hooks = HooksSettings(enabled=True, events={"PostToolUse": (HookCommand(command),)})
    outcome = run_post_tool_use(
        hooks, tool_name="read", tool_args={}, tool_result="x" * 30000
    )
    assert outcome.context == "len=20000"


def test_disabled_hooks_spawn_no_subprocess(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _boom(*args: object, **kwargs: object) -> object:
        raise AssertionError("subprocess must not run when hooks are off")

    monkeypatch.setattr(subprocess, "run", _boom)
    hooks = HooksSettings(enabled=False)
    assert run_pre_tool_use(hooks, tool_name="shell", tool_args={}).denied is False
    assert (
        run_post_tool_use(hooks, tool_name="read", tool_args={}, tool_result="x").denied
        is False
    )


@pytest.mark.asyncio
async def test_stop_context_is_readable(tmp_path: Path) -> None:
    command = _write_script(
        tmp_path,
        "stop.py",
        "import json, sys\n"
        "event = json.load(sys.stdin)\n"
        "assert event['event'] == 'Stop'\n"
        'print(json.dumps({"context": "stop-note"}))\n',
    )
    hooks = HooksSettings(enabled=True, events={"Stop": (HookCommand(command),)})
    context = await run_stop_hooks(hooks, session_id="s1")
    assert context == "stop-note"


@pytest.mark.asyncio
async def test_stop_disabled_returns_empty() -> None:
    assert await run_stop_hooks(HooksSettings(enabled=False)) == ""


def test_stop_note_consumed_once() -> None:
    store_stop_note("s-once", "note")
    assert take_stop_note("s-once") == "note"
    assert take_stop_note("s-once") == ""
    store_stop_note("", "no-session")
    store_stop_note("s-empty", "   ")
    assert take_stop_note("s-empty") == ""


def test_stop_note_truncates_and_discards() -> None:
    store_stop_note("s-long", "x" * (MAX_STOP_NOTE_CHARS + 100))
    assert len(take_stop_note("s-long")) == MAX_STOP_NOTE_CHARS
    store_stop_note("s-gone", "note")
    discard_stop_note("s-gone")
    assert take_stop_note("s-gone") == ""
