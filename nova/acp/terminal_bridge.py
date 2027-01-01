"""ACP Client terminal bridge for Nova's shell executor."""

from __future__ import annotations

from typing import Any

from acp import Client, RequestError
from acp.schema import EnvVariable

from nova.tools.client_terminal import (
    ClientTerminalError,
    TerminalExit,
    TerminalSnapshot,
)


def client_terminal_capability(client_capabilities: Any) -> bool:
    """Return whether the client advertised terminal callback support."""
    if isinstance(client_capabilities, dict):
        return bool(client_capabilities.get("terminal"))
    return bool(getattr(client_capabilities, "terminal", False))


class AcpClientTerminal:
    """Expose ACP ``terminal/*`` callbacks to Nova's shell executor."""

    def __init__(self, conn: Client, session_id: str, *, can_terminal: bool) -> None:
        self._conn = conn
        self._session_id = session_id
        self.can_terminal = can_terminal

    async def create_terminal(
        self,
        command: str,
        args: list[str],
        *,
        cwd: str,
        env: dict[str, str] | None,
    ) -> str:
        """Create a terminal through ``terminal/create``."""
        if not self.can_terminal:
            raise ClientTerminalError("Client terminal support is not enabled")
        env_vars = (
            [EnvVariable(name=name, value=value) for name, value in env.items()]
            if env
            else None
        )
        try:
            response = await self._conn.create_terminal(
                session_id=self._session_id,
                command=command,
                args=args,
                env=env_vars,
                cwd=cwd,
            )
        except RequestError as error:
            raise ClientTerminalError(str(error)) from error
        return response.terminal_id

    async def terminal_output(self, terminal_id: str) -> TerminalSnapshot:
        """Read cumulative output through ``terminal/output``."""
        try:
            response = await self._conn.terminal_output(
                session_id=self._session_id,
                terminal_id=terminal_id,
            )
        except RequestError as error:
            raise ClientTerminalError(str(error)) from error
        return TerminalSnapshot(
            output=response.output,
            truncated=bool(response.truncated),
        )

    async def wait_for_terminal_exit(self, terminal_id: str) -> TerminalExit:
        """Wait for exit through ``terminal/wait_for_exit``."""
        try:
            response = await self._conn.wait_for_terminal_exit(
                session_id=self._session_id,
                terminal_id=terminal_id,
            )
        except RequestError as error:
            raise ClientTerminalError(str(error)) from error
        return TerminalExit(
            exit_code=response.exit_code,
            signal=response.signal,
        )

    async def kill_terminal(self, terminal_id: str) -> None:
        """Send ``terminal/kill``."""
        try:
            await self._conn.kill_terminal(
                session_id=self._session_id,
                terminal_id=terminal_id,
            )
        except RequestError as error:
            raise ClientTerminalError(str(error)) from error

    async def release_terminal(self, terminal_id: str) -> None:
        """Send ``terminal/release``."""
        try:
            await self._conn.release_terminal(
                session_id=self._session_id,
                terminal_id=terminal_id,
            )
        except RequestError as error:
            raise ClientTerminalError(str(error)) from error
