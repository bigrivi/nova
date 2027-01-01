"""ACP Client terminal bridge tests for the shell executor."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

import pytest

from nova.tasks.executors.shell import ShellExecutor
from nova.tasks.models import TaskExecutionResult
from nova.tools.client_terminal import (
    ClientTerminal,
    TerminalExit,
    TerminalSnapshot,
    reset_active_client_terminal,
    set_active_client_terminal,
)


@dataclass
class FakeContext:
    output: str = ""
    metadata: dict[str, object] = field(default_factory=dict)

    def write_output(self, text: str) -> None:
        self.output += text

    def update_progress(
        self, progress: float | None, message: str | None = None
    ) -> None:
        del progress, message

    def set_metadata(self, key: str, value: object) -> None:
        self.metadata[key] = value


@dataclass
class FakeTerminal:
    exit_code: int | None = 0
    signal: str | None = None
    output: str = "hello\n"
    can_terminal: bool = True
    events: list[str] = field(default_factory=list)
    created: tuple[str, list[str], str, dict[str, str] | None] | None = None
    wait_forever: bool = False
    kill_event: asyncio.Event = field(default_factory=asyncio.Event)
    created_event: asyncio.Event = field(default_factory=asyncio.Event)

    async def create_terminal(
        self,
        command: str,
        args: list[str],
        *,
        cwd: str,
        env: dict[str, str] | None,
    ) -> str:
        self.events.append("create")
        self.created = (command, args, cwd, env)
        self.created_event.set()
        return "term-1"

    async def terminal_output(self, terminal_id: str) -> TerminalSnapshot:
        self.events.append(f"output:{terminal_id}")
        return TerminalSnapshot(output=self.output)

    async def wait_for_terminal_exit(self, terminal_id: str) -> TerminalExit:
        self.events.append(f"wait:{terminal_id}")
        if self.wait_forever:
            await self.kill_event.wait()
        else:
            await asyncio.sleep(0.01)
        return TerminalExit(exit_code=self.exit_code, signal=self.signal)

    async def kill_terminal(self, terminal_id: str) -> None:
        self.events.append(f"kill:{terminal_id}")
        self.kill_event.set()

    async def release_terminal(self, terminal_id: str) -> None:
        self.events.append(f"release:{terminal_id}")


def _terminal(terminal: FakeTerminal) -> ClientTerminal:
    return terminal


@pytest.mark.asyncio
async def test_shell_executor_uses_client_terminal() -> None:
    terminal = _terminal(FakeTerminal(output="hello\n"))
    context = FakeContext()
    token = set_active_client_terminal(terminal)
    try:
        result = await ShellExecutor().execute({"command": "echo hi"}, context)
    finally:
        reset_active_client_terminal(token)

    assert result.success
    assert result.exit_code == 0
    assert context.output == "hello\n"
    assert terminal.created is not None
    command, args, _cwd, _env = terminal.created
    assert command
    assert args[-2:] == ["-c", "echo hi"]
    assert "create" in terminal.events
    assert any(event.startswith("output:") for event in terminal.events)
    assert any(event.startswith("wait:") for event in terminal.events)
    assert "release:term-1" in terminal.events


@pytest.mark.asyncio
async def test_shell_executor_reports_client_terminal_exit_code() -> None:
    terminal = _terminal(FakeTerminal(exit_code=7, output="failed\n"))
    context = FakeContext()
    token = set_active_client_terminal(terminal)
    try:
        result: TaskExecutionResult = await ShellExecutor().execute(
            {"command": "false"}, context
        )
    finally:
        reset_active_client_terminal(token)

    assert not result.success
    assert result.exit_code == 7
    assert result.error is not None and "code 7" in result.error
    assert "release:term-1" in terminal.events


@pytest.mark.asyncio
async def test_cancelled_shell_kills_and_releases_client_terminal() -> None:
    terminal = _terminal(FakeTerminal(wait_forever=True))
    context = FakeContext()
    token = set_active_client_terminal(terminal)
    try:
        task = asyncio.create_task(
            ShellExecutor().execute({"command": "sleep 10"}, context)
        )
        await asyncio.wait_for(terminal.created_event.wait(), timeout=1.0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        reset_active_client_terminal(token)

    assert "kill:term-1" in terminal.events
    assert "release:term-1" in terminal.events


@pytest.mark.asyncio
async def test_client_terminal_create_failure_returns_error() -> None:
    class FailingTerminal(FakeTerminal):
        async def create_terminal(
            self,
            command: str,
            args: list[str],
            *,
            cwd: str,
            env: dict[str, str] | None,
        ) -> str:
            del command, args, cwd, env
            raise RuntimeError("terminal service unavailable")

    context = FakeContext()
    token = set_active_client_terminal(_terminal(FailingTerminal()))
    try:
        result = await ShellExecutor().execute({"command": "echo hi"}, context)
    finally:
        reset_active_client_terminal(token)

    assert not result.success
    assert result.error is not None
    assert "terminal service unavailable" in result.error
