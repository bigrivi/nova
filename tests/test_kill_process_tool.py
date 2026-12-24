"""Tests for kill_process: by task_id, pid, or listening port."""

from __future__ import annotations

import asyncio
import json
import os
import signal

import pytest
from novakit.tools.registry import ToolRegistry

import nova.tools.background_task_tools as task_module
import nova.tools.kill_process_tool as kill_module
from nova.tools.kill_process_tool import kill_process


def _payload(result) -> dict:
    return json.loads(result.content)


@pytest.fixture
def fast_poll(monkeypatch: pytest.MonkeyPatch):
    """Shrink the TERM/KILL grace windows so fake sequences stay quick."""
    monkeypatch.setattr(kill_module, "_TERM_GRACE_SECONDS", 0.02)
    monkeypatch.setattr(kill_module, "_KILL_GRACE_SECONDS", 0.02)
    monkeypatch.setattr(kill_module, "_POLL_INTERVAL_SECONDS", 0.01)


class _FakeAlive:
    """Programmable alive sequence; the last value repeats when spent."""

    def __init__(self, sequence: list[bool]) -> None:
        self._sequence = sequence
        self.calls = 0

    def __call__(self, pid: int) -> bool:
        value = self._sequence[min(self.calls, len(self._sequence) - 1)]
        self.calls += 1
        return value


def _install_fakes(monkeypatch, alive) -> list[int]:
    sent: list[int] = []
    monkeypatch.setattr(kill_module, "_pid_alive", alive)
    monkeypatch.setattr(kill_module, "_send_signal", lambda pid, sig: sent.append(sig))
    return sent


# -- selector / argument validation -------------------------------------------


@pytest.mark.asyncio
async def test_requires_exactly_one_selector() -> None:
    for kwargs in (
        {},
        {"task_id": "t1", "pid": 123},
        {"pid": 123, "port": 8080},
        {"task_id": "t1", "pid": 123, "port": 8080},
    ):
        result = await kill_process(**kwargs, session_id="s1")
        assert result.success is False, kwargs
        assert "exactly one" in result.content
        assert "task_id" in result.content


@pytest.mark.asyncio
async def test_pid_validation() -> None:
    for pid in (0, -3, True, 1.5, "123"):
        result = await kill_process(pid=pid, session_id="s1")
        assert result.success is False, pid


@pytest.mark.asyncio
async def test_port_validation() -> None:
    for port in (0, -1, 65536, True, 8.5):
        result = await kill_process(port=port, session_id="s1")
        assert result.success is False, port


# -- pid flow -------------------------------------------------------------------


@pytest.mark.asyncio
async def test_dead_pid_sends_no_signal(fast_poll, monkeypatch) -> None:
    sent = _install_fakes(monkeypatch, _FakeAlive([False]))
    result = await kill_process(pid=4242, session_id="s1")
    assert result.success is False
    assert sent == []
    data = _payload(result)
    assert data["signal"] is None
    assert "not running" in data["error"]


@pytest.mark.asyncio
async def test_sigterm_death_reports_sigterm(fast_poll, monkeypatch) -> None:
    sent = _install_fakes(monkeypatch, _FakeAlive([True, False]))
    result = await kill_process(pid=4242, session_id="s1")
    assert result.success is True
    assert sent == [signal.SIGTERM]
    data = _payload(result)
    assert data["signal"] == "SIGTERM"
    assert data["tracked"] is False


@pytest.mark.asyncio
async def test_sigkill_after_term_survives(fast_poll, monkeypatch) -> None:
    # Grace 0.02 / interval 0.01 -> 2 poll probes + final check per wait:
    # initial + 3 TERM probes all alive, then dead on the first KILL probe.
    sent = _install_fakes(monkeypatch, _FakeAlive([True, True, True, True, False]))
    result = await kill_process(pid=4242, session_id="s1")
    assert result.success is True
    assert sent == [signal.SIGTERM, signal.SIGKILL]
    assert _payload(result)["signal"] == "SIGKILL"


@pytest.mark.asyncio
async def test_surviving_sigkill_is_not_reported_as_success(
    fast_poll, monkeypatch
) -> None:
    sent = _install_fakes(monkeypatch, _FakeAlive([True]))
    result = await kill_process(pid=4242, session_id="s1")
    assert result.success is False
    assert sent == [signal.SIGTERM, signal.SIGKILL]
    data = _payload(result)
    assert "still running" in data["error"]


@pytest.mark.asyncio
async def test_permission_error_is_reported_not_faked(fast_poll, monkeypatch) -> None:
    monkeypatch.setattr(kill_module, "_pid_alive", _FakeAlive([True]))

    def deny(pid: int, sig: int) -> None:
        raise PermissionError("Operation not permitted")

    monkeypatch.setattr(kill_module, "_send_signal", deny)
    result = await kill_process(pid=4242, session_id="s1")
    assert result.success is False
    assert "Permission denied" in _payload(result)["error"]


# -- port flow ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_port_with_no_listener_fails(monkeypatch) -> None:
    monkeypatch.setattr(kill_module, "_pids_on_port", lambda port: [])
    result = await kill_process(port=18099, session_id="s1")
    assert result.success is False
    assert "18099" in result.content
    assert "listening" in result.content


@pytest.mark.asyncio
async def test_port_without_lsof_fails_explicitly(monkeypatch) -> None:
    def missing(port: int) -> list[int]:
        raise RuntimeError("lsof not found on PATH")

    monkeypatch.setattr(kill_module, "_pids_on_port", missing)
    result = await kill_process(port=18099, session_id="s1")
    assert result.success is False
    assert "lsof" in result.content


@pytest.mark.asyncio
async def test_port_single_pid_success(fast_poll, monkeypatch) -> None:
    monkeypatch.setattr(kill_module, "_pids_on_port", lambda port: [4242])
    sent = _install_fakes(monkeypatch, _FakeAlive([True, False]))
    result = await kill_process(port=18099, session_id="s1")
    assert result.success is True
    assert sent == [signal.SIGTERM]
    data = _payload(result)
    assert data["port"] == 18099
    assert data["results"][0]["pid"] == 4242
    assert data["results"][0]["signal"] == "SIGTERM"


@pytest.mark.asyncio
async def test_port_multiple_pids_one_survivor_fails_overall(
    fast_poll, monkeypatch
) -> None:
    monkeypatch.setattr(kill_module, "_pids_on_port", lambda port: [111, 222])
    sequences = {111: _FakeAlive([True, False]), 222: _FakeAlive([True])}
    monkeypatch.setattr(kill_module, "_pid_alive", lambda pid: sequences[pid](pid))
    sent: list[tuple[int, int]] = []
    monkeypatch.setattr(
        kill_module, "_send_signal", lambda pid, sig: sent.append((pid, sig))
    )
    result = await kill_process(port=18099, session_id="s1")
    assert result.success is False
    data = _payload(result)
    assert data["results"][0]["pid"] == 111
    assert data["results"][0]["success"] is True
    assert data["results"][1]["pid"] == 222
    assert data["results"][1]["success"] is False
    assert (222, signal.SIGKILL) in sent


# -- task_id flow ---------------------------------------------------------------


@pytest.mark.asyncio
async def test_task_id_delegates_to_manager_cancel(monkeypatch) -> None:
    calls: list[tuple[str, str]] = []

    class FakeManager:
        async def cancel(self, task_id: str, session_id: str) -> bool:
            calls.append((task_id, session_id))
            return True

    monkeypatch.setattr(
        task_module, "get_background_task_manager", lambda: FakeManager()
    )
    result = await kill_process(task_id="task-9", session_id="s1")
    assert result.success is True
    assert calls == [("task-9", "s1")]
    assert _payload(result) == {"task_id": "task-9", "status": "cancelled"}


# -- real process smoke ---------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.skipif(os.name != "posix", reason="pid signals are POSIX-only here")
async def test_real_sleep_process_dies() -> None:
    proc = await asyncio.create_subprocess_exec("sleep", "30")
    try:
        result = await kill_process(pid=proc.pid, session_id="s1")
        assert result.success is True
        data = _payload(result)
        assert data["pid"] == proc.pid
        assert data["signal"] in ("SIGTERM", "SIGKILL")
        assert await asyncio.wait_for(proc.wait(), timeout=5) is not None
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()


# -- registration ---------------------------------------------------------------


def test_kill_process_registers_with_three_optional_selectors() -> None:
    from nova import tools as tools_module

    registry = ToolRegistry()
    registry.register(tools_module.kill_process, name="kill_process")
    schema = registry.get_schema()[0]["function"]
    assert set(schema["parameters"]["properties"]) == {"task_id", "pid", "port"}
    assert not schema["parameters"].get("required")


def test_kill_process_is_serial() -> None:
    from nova.agent.toolset import _SERIAL_TOOL_NAMES

    assert "kill_process" in _SERIAL_TOOL_NAMES
