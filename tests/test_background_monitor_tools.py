"""Tests for background_task_output, the monitor tools, and sleep."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta

import pytest
from novakit.tools.registry import ToolRegistry

import nova.tools.background_task_tools as output_module
import nova.tools.monitor_tools as monitor_module
import nova.tools.sleep_tool as sleep_module
from nova.tasks.manager import BackgroundTaskManager
from nova.tasks.models import TaskExecutionContext, TaskExecutionResult
from nova.tools.background_task_tools import background_task_output
from nova.tools.monitor_tools import monitor_command, monitor_events
from nova.tools.sleep_tool import _seconds_until, sleep


def _payload(result) -> dict:
    return json.loads(result.content)


async def _shutdown(mgr: BackgroundTaskManager) -> None:
    await mgr.shutdown()


@pytest.fixture
def use_manager(monkeypatch: pytest.MonkeyPatch, make_executor):
    """Install a fresh manager behind both tool modules."""

    async def _run(executor_fn, kind="shell"):
        mgr = BackgroundTaskManager()
        mgr.register_executor(make_executor(kind, executor_fn))
        monkeypatch.setattr(output_module, "get_background_task_manager", lambda: mgr)
        monkeypatch.setattr(monitor_module, "get_background_task_manager", lambda: mgr)
        return mgr

    return _run


def _executor_fn(body):
    async def run(
        arguments: Mapping[str, object], context: TaskExecutionContext
    ) -> TaskExecutionResult:
        return await body(arguments, context)

    return run


# -- background_task_output -------------------------------------------------


@pytest.mark.asyncio
async def test_output_immediate_for_finished_task(use_manager) -> None:
    async def body(arguments, context):
        context.write_output("hello world")
        return TaskExecutionResult(success=True, exit_code=0)

    mgr = await use_manager(_executor_fn(body))
    task = mgr.submit(
        "shell",
        {"command": "x"},
        session_id="s1",
        label="t",
        timeout_seconds=5,
        background=True,
    )
    await mgr.wait(task.task_id, "s1", timeout=2)

    result = await background_task_output(task.task_id, session_id="s1")
    assert result.success is True
    data = _payload(result)
    assert data["waited"] == "immediate"
    assert data["status"] == "succeeded"
    assert data["exit_code"] == 0
    assert data["output"] == "hello world"
    await _shutdown(mgr)


@pytest.mark.asyncio
async def test_output_wait_exit_blocks_until_finished(use_manager) -> None:
    async def body(arguments, context):
        await asyncio.sleep(0.15)
        context.write_output("done")
        return TaskExecutionResult(success=True, exit_code=0)

    mgr = await use_manager(_executor_fn(body))
    task = mgr.submit(
        "shell",
        {"command": "x"},
        session_id="s1",
        label="t",
        timeout_seconds=5,
        background=True,
    )

    result = await background_task_output(
        task.task_id, wait="exit", timeout_ms=5000, session_id="s1"
    )
    data = _payload(result)
    assert result.success is True
    assert data["waited"] == "exit"
    assert data["status"] == "succeeded"
    assert data["output"] == "done"
    await _shutdown(mgr)


@pytest.mark.asyncio
async def test_output_wait_output_returns_on_growth(use_manager) -> None:
    release = asyncio.Event()

    async def body(arguments, context):
        context.write_output("part1")
        await asyncio.sleep(0.2)
        context.write_output("part2")
        await release.wait()
        return TaskExecutionResult(success=True)

    mgr = await use_manager(_executor_fn(body))
    task = mgr.submit(
        "shell",
        {"command": "x"},
        session_id="s1",
        label="t",
        timeout_seconds=30,
        background=True,
    )
    await asyncio.sleep(0.05)  # first chunk already out

    result = await background_task_output(
        task.task_id, wait="output", timeout_ms=5000, session_id="s1"
    )
    data = _payload(result)
    assert data["waited"] == "output"
    assert data["status"] == "running"
    assert "part2" in data["output"]
    release.set()
    await _shutdown(mgr)


@pytest.mark.asyncio
async def test_output_timeout_is_reported_not_an_error(use_manager) -> None:
    release = asyncio.Event()

    async def body(arguments, context):
        await release.wait()
        return TaskExecutionResult(success=True)

    mgr = await use_manager(_executor_fn(body))
    task = mgr.submit(
        "shell",
        {"command": "x"},
        session_id="s1",
        label="t",
        timeout_seconds=30,
        background=True,
    )

    result = await background_task_output(
        task.task_id, wait="exit", timeout_ms=60, session_id="s1"
    )
    assert result.success is True
    data = _payload(result)
    assert data["waited"] == "timeout"
    assert data["status"] == "running"

    result = await background_task_output(
        task.task_id, wait="output", timeout_ms=80, session_id="s1"
    )
    assert _payload(result)["waited"] == "timeout"
    release.set()
    await _shutdown(mgr)


@pytest.mark.asyncio
async def test_output_unknown_task_points_at_list(use_manager) -> None:
    async def body(arguments, context):
        return TaskExecutionResult(success=True)

    mgr = await use_manager(_executor_fn(body))
    result = await background_task_output("nope", session_id="s1")
    assert result.success is False
    assert "background_task_list" in result.content

    result = await background_task_output("nope", wait="sideways", session_id="s1")
    assert result.success is False
    await _shutdown(mgr)


@pytest.mark.asyncio
async def test_output_offset_slice_and_clamps(use_manager) -> None:
    async def body(arguments, context):
        context.write_output("0123456789")
        return TaskExecutionResult(success=True, exit_code=0)

    mgr = await use_manager(_executor_fn(body))
    task = mgr.submit(
        "shell",
        {"command": "x"},
        session_id="s1",
        label="t",
        timeout_seconds=5,
        background=True,
    )
    await mgr.wait(task.task_id, "s1", timeout=2)

    result = await background_task_output(
        task.task_id, offset=3, max_chars=4, session_id="s1"
    )
    assert _payload(result)["output"] == "3456"

    result = await background_task_output(task.task_id, offset=999, session_id="s1")
    assert _payload(result)["output"] == ""

    result = await background_task_output(task.task_id, max_chars=0, session_id="s1")
    assert _payload(result)["output"] == "0"  # clamped up to 1 char

    result = await background_task_output(
        task.task_id, max_chars=10**9, session_id="s1"
    )
    assert _payload(result)["output"] == "0123456789"
    await _shutdown(mgr)


@pytest.mark.asyncio
async def test_output_respects_session_ownership(use_manager) -> None:
    async def body(arguments, context):
        return TaskExecutionResult(success=True)

    mgr = await use_manager(_executor_fn(body))
    task = mgr.submit(
        "shell",
        {"command": "x"},
        session_id="s1",
        label="t",
        timeout_seconds=5,
        background=True,
    )
    result = await background_task_output(task.task_id, session_id="other")
    assert result.success is False
    assert "background_task_list" in result.content
    await _shutdown(mgr)


# -- monitor_command / monitor_events ---------------------------------------


@pytest.mark.asyncio
async def test_monitor_command_submits_shell_background_task(
    use_manager, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict = {}
    release = asyncio.Event()

    async def body(arguments, context):
        seen.update(arguments)
        if arguments.get("monitor"):
            context.set_metadata("monitor", True)
        await release.wait()
        return TaskExecutionResult(success=True)

    mgr = await use_manager(_executor_fn(body))
    submits: list[dict] = []
    real_submit = mgr.submit

    def spy_submit(kind, arguments, **kwargs):
        submits.append({"kind": kind, "arguments": dict(arguments), **kwargs})
        return real_submit(kind, arguments, **kwargs)

    monkeypatch.setattr(mgr, "submit", spy_submit)
    wakes: list[tuple[str, str]] = []

    async def fake_wake(session_id: str, text: str) -> bool:
        wakes.append((session_id, text))
        return True

    monkeypatch.setattr(monitor_module, "_wake_session", fake_wake)

    result = await monitor_command(
        "echo hi",
        description="greet",
        check_after_ms=60,
        max_duration_ms=1500,
        session_id="s1",
    )
    assert result.success is True
    data = _payload(result)
    assert data["kind"] == "monitor"
    assert data["check_after_ms"] == 60
    assert data["task_id"]

    assert len(submits) == 1
    submitted = submits[0]
    assert submitted["kind"] == "shell"
    assert submitted["arguments"]["command"] == "echo hi"
    assert submitted["arguments"]["monitor"] is True
    assert submitted["background"] is True
    assert submitted["label"] == "greet"
    assert submitted["session_id"] == "s1"
    assert submitted["timeout_seconds"] == 2  # ceil(1500ms / 1000)

    await asyncio.sleep(0.15)
    assert len(wakes) == 1
    wake_session, wake_text = wakes[0]
    assert wake_session == "s1"
    assert data["task_id"] in wake_text
    assert "background_task_output" in wake_text
    assert "monitor_events" in wake_text

    task = mgr.get(data["task_id"], "s1")
    assert task is not None
    assert task.metadata.get("monitor") is True

    release.set()
    await _shutdown(mgr)


@pytest.mark.asyncio
async def test_monitor_wake_text_excludes_output_and_skips_finished(
    use_manager, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def body(arguments, context):
        context.write_output("SECRET-OUTPUT")
        await asyncio.sleep(0.3)
        return TaskExecutionResult(success=True)

    mgr = await use_manager(_executor_fn(body))
    wakes: list[str] = []

    async def fake_wake(session_id: str, text: str) -> bool:
        wakes.append(text)
        return True

    monkeypatch.setattr(monitor_module, "_wake_session", fake_wake)

    result = await monitor_command("run", check_after_ms=60, session_id="s1")
    assert "SECRET-OUTPUT" not in _payload(result).get("output", "")
    await asyncio.sleep(0.15)
    assert len(wakes) == 1
    assert "SECRET-OUTPUT" not in wakes[0]
    await _shutdown(mgr)

    # Task already terminal before the check fires -> no wake.
    async def quick(arguments, context):
        return TaskExecutionResult(success=True, exit_code=0)

    mgr2 = await use_manager(_executor_fn(quick))
    result = await monitor_command("run", check_after_ms=80, session_id="s1")
    task_id = _payload(result)["task_id"]
    await mgr2.wait(task_id, "s1", timeout=2)
    await asyncio.sleep(0.15)
    assert len(wakes) == 1  # unchanged: completion wake covers this case
    await _shutdown(mgr2)


@pytest.mark.asyncio
async def test_monitor_command_validation_and_timeout_clamp(
    use_manager, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def body(arguments, context):
        await asyncio.Event().wait()
        return TaskExecutionResult(success=True)

    mgr = await use_manager(_executor_fn(body))

    async def fake_wake(session_id: str, text: str) -> bool:
        return True

    monkeypatch.setattr(monitor_module, "_wake_session", fake_wake)

    result = await monitor_command("   ", session_id="s1")
    assert result.success is False

    result = await monitor_command(
        "sleep 9999", check_after_ms=-5, max_duration_ms=10**12, session_id="s1"
    )
    assert result.success is True
    data = _payload(result)
    assert data["check_after_ms"] == 0
    task = mgr.get(data["task_id"], "s1")
    assert task is not None
    assert task.timeout_seconds == 86400
    await mgr.cancel(task.task_id, "s1")
    await _shutdown(mgr)


@pytest.mark.asyncio
async def test_monitor_events_reads_delta(use_manager) -> None:
    release = asyncio.Event()

    async def body(arguments, context):
        context.write_output("0123456789")
        await release.wait()
        return TaskExecutionResult(success=True)

    mgr = await use_manager(_executor_fn(body))
    result = await monitor_command("run", check_after_ms=60000, session_id="s1")
    task_id = _payload(result)["task_id"]
    await asyncio.sleep(0.05)

    events = await monitor_events(task_id, offset=3, max_chars=4, session_id="s1")
    assert events.success is True
    assert _payload(events)["output"] == "3456"

    events = await monitor_events(task_id, session_id="s1")
    assert _payload(events)["output"] == "0123456789"

    missing = await monitor_events("nope", session_id="s1")
    assert missing.success is False
    assert "background_task_list" in missing.content
    release.set()
    await _shutdown(mgr)


@pytest.mark.asyncio
async def test_monitor_command_real_shell_sets_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from nova.tasks.executors.shell import ShellExecutor

    mgr = BackgroundTaskManager()
    mgr.register_executor(ShellExecutor())
    monkeypatch.setattr(output_module, "get_background_task_manager", lambda: mgr)
    monkeypatch.setattr(monitor_module, "get_background_task_manager", lambda: mgr)

    async def fake_wake(session_id: str, text: str) -> bool:
        return True

    monkeypatch.setattr(monitor_module, "_wake_session", fake_wake)

    result = await monitor_command("printf hi", check_after_ms=60000, session_id="s1")
    assert result.success is True
    task_id = _payload(result)["task_id"]
    completed = await mgr.wait(task_id, "s1", timeout=5)
    assert completed is not None
    assert completed.status == "succeeded"
    assert completed.metadata.get("monitor") is True
    await _shutdown(mgr)


# -- sleep --------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sleep_seconds_elapses() -> None:
    result = await sleep(seconds=0.05, session_id="s1")
    assert result.success is True
    data = _payload(result)
    assert data["slept_seconds"] >= 0.04
    assert data["remaining_seconds"] == 0
    assert data["woke_by"] == "elapsed"


@pytest.mark.asyncio
async def test_sleep_rejects_bad_argument_combinations() -> None:
    assert (await sleep(seconds=1, until="10:00", session_id="s1")).success is False
    assert (await sleep(session_id="s1")).success is False
    assert (await sleep(seconds=-1, session_id="s1")).success is False
    assert (await sleep(until="not-a-time", session_id="s1")).success is False


def test_seconds_until_next_occurrence() -> None:
    now = datetime(2026, 1, 1, 10, 0, 0, tzinfo=UTC)
    assert _seconds_until("11:30", now) == 5400
    assert _seconds_until("10:00:30", now) == 30
    assert _seconds_until("09:00", now) == 23 * 3600  # past -> tomorrow
    assert _seconds_until("10:00", now) == 24 * 3600  # exactly now -> tomorrow
    assert _seconds_until("2026-01-01T12:00:00", now) == 7200
    assert _seconds_until("2026-01-01T09:00:00", now) == 0  # ISO past is due
    with pytest.raises(ValueError):
        _seconds_until("25:99", now)
    with pytest.raises(ValueError):
        _seconds_until("garbage", now)


@pytest.mark.asyncio
async def test_sleep_cap_reports_remaining(monkeypatch: pytest.MonkeyPatch) -> None:
    assert sleep_module.MAX_SLEEP_SECONDS == 600
    monkeypatch.setattr(sleep_module, "MAX_SLEEP_SECONDS", 0.05)
    result = await sleep(seconds=0.12, session_id="s1")
    data = _payload(result)
    assert data["woke_by"] == "capped"
    assert data["slept_seconds"] >= 0.04
    assert 0.05 < data["remaining_seconds"] < 0.08


@pytest.mark.asyncio
async def test_sleep_wakes_on_queued_input(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = {"n": 0}

    def fake_has_queued(session_id: str) -> bool:
        calls["n"] += 1
        return calls["n"] >= 3

    monkeypatch.setattr(sleep_module, "_has_queued_input", fake_has_queued)
    result = await sleep(seconds=30, wake_on_input=True, session_id="s1")
    data = _payload(result)
    assert data["woke_by"] == "input"
    assert data["slept_seconds"] < 30
    assert data["remaining_seconds"] > 0


@pytest.mark.asyncio
async def test_sleep_until_end_to_end() -> None:
    target = (
        (datetime.now().astimezone() + timedelta(seconds=2))
        .replace(microsecond=0)
        .strftime("%H:%M:%S")
    )
    result = await sleep(until=target, wake_on_input=False, session_id="s1")
    data = _payload(result)
    assert data["woke_by"] == "elapsed"
    assert 1.0 <= data["slept_seconds"] < 2.5
    assert data["remaining_seconds"] == 0


# -- registration -------------------------------------------------------------


def test_new_tools_register() -> None:
    from nova import tools as tools_module

    registry = ToolRegistry()
    for name in (
        "background_task_output",
        "monitor_command",
        "monitor_events",
        "sleep",
    ):
        registry.register(getattr(tools_module, name), name=name)
        assert registry.get(name) is not None, name

    schemas = {
        schema["function"]["name"]: schema["function"]
        for schema in registry.get_schema()
    }
    assert "wait" in schemas["background_task_output"]["parameters"]["properties"]
    assert "until" in schemas["sleep"]["parameters"]["properties"]
