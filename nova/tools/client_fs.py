"""Optional host filesystem bridge used by file tools under ACP."""

from __future__ import annotations

from contextvars import ContextVar, Token
from pathlib import Path
from typing import Protocol


class ClientFileSystemError(Exception):
    """A host filesystem callback failed for a reason other than a missing file."""


class ClientFileSystem(Protocol):
    """Host-side text file access exposed to file tools for one turn."""

    can_read: bool
    can_write: bool

    async def read_text_file(self, path: Path) -> str:
        """Read a complete text file from the host."""
        ...

    async def write_text_file(self, path: Path, content: str) -> None:
        """Replace a text file on the host."""
        ...


_active_client_fs: ContextVar[ClientFileSystem | None] = ContextVar(
    "active_client_fs", default=None
)


def set_active_client_fs(
    filesystem: ClientFileSystem | None,
) -> Token[ClientFileSystem | None]:
    """Install a host filesystem bridge for the current task context."""
    return _active_client_fs.set(filesystem)


def reset_active_client_fs(token: Token[ClientFileSystem | None]) -> None:
    """Restore the previous host filesystem bridge."""
    _active_client_fs.reset(token)


def active_client_fs() -> ClientFileSystem | None:
    """Return the host filesystem bridge active in this task, if any."""
    return _active_client_fs.get()
