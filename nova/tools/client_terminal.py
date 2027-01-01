"""Optional ACP client terminal bridge for Nova's shell executor."""

from __future__ import annotations

from contextvars import ContextVar, Token
from dataclasses import dataclass
from typing import Protocol


class ClientTerminalError(Exception):
    """A host terminal callback failed."""


@dataclass(frozen=True)
class TerminalSnapshot:
    """Incremental terminal output snapshot returned by the host."""

    output: str
    truncated: bool = False


@dataclass(frozen=True)
class TerminalExit:
    """Host process exit information."""

    exit_code: int | None = None
    signal: str | None = None


class ClientTerminal(Protocol):
    """Host terminal operations available to the shell executor."""

    can_terminal: bool

    async def create_terminal(
        self,
        command: str,
        args: list[str],
        *,
        cwd: str,
        env: dict[str, str] | None,
    ) -> str:
        """Create a terminal and return its ACP terminal id."""
        ...

    async def terminal_output(self, terminal_id: str) -> TerminalSnapshot:
        """Read the cumulative output captured for a terminal."""
        ...

    async def wait_for_terminal_exit(self, terminal_id: str) -> TerminalExit:
        """Wait for a terminal process to exit."""
        ...

    async def kill_terminal(self, terminal_id: str) -> None:
        """Kill a running terminal process."""
        ...

    async def release_terminal(self, terminal_id: str) -> None:
        """Release a terminal after use."""
        ...


_active_client_terminal: ContextVar[ClientTerminal | None] = ContextVar(
    "active_client_terminal", default=None
)


def set_active_client_terminal(
    terminal: ClientTerminal | None,
) -> Token[ClientTerminal | None]:
    """Install a host terminal bridge for the current task context."""
    return _active_client_terminal.set(terminal)


def reset_active_client_terminal(token: Token[ClientTerminal | None]) -> None:
    """Restore the previous host terminal bridge."""
    _active_client_terminal.reset(token)


def active_client_terminal() -> ClientTerminal | None:
    """Return the host terminal bridge active in this task, if any."""
    return _active_client_terminal.get()
