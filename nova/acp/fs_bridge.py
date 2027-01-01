"""ACP Client file system bridge for Nova's read/edit/write tools."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from acp import Client, RequestError

from nova.tools.client_fs import ClientFileSystemError


def client_fs_capabilities(client_capabilities: Any) -> tuple[bool, bool]:
    """Read the client's file-system capabilities.

    Args:
        client_capabilities: ACP ``ClientCapabilities`` model or raw dict.

    Returns:
        ``(read_text_file, write_text_file)`` support flags.
    """
    fs = (
        client_capabilities.get("fs")
        if isinstance(client_capabilities, dict)
        else getattr(client_capabilities, "fs", None)
    )
    if fs is None:
        return False, False
    return (
        _fs_flag(fs, "read_text_file", "readTextFile"),
        _fs_flag(fs, "write_text_file", "writeTextFile"),
    )


def _fs_flag(fs: object, snake: str, camel: str) -> bool:
    if isinstance(fs, dict):
        return bool(fs.get(camel) or fs.get(snake))
    return bool(getattr(fs, snake, False))


class AcpClientFileSystem:
    """Expose one ACP session's ``fs/*`` callbacks to Nova file tools."""

    def __init__(
        self,
        conn: Client,
        session_id: str,
        *,
        can_read: bool,
        can_write: bool,
    ) -> None:
        self._conn = conn
        self._session_id = session_id
        self.can_read = can_read
        self.can_write = can_write

    async def read_text_file(self, path: Path) -> str:
        """Read a complete text file through the ACP client."""
        if not self.can_read:
            raise ClientFileSystemError("Client file reads are not enabled")
        try:
            response = await self._conn.read_text_file(
                session_id=self._session_id,
                path=str(path),
            )
        except RequestError as error:
            if error.code == -32002:
                raise FileNotFoundError(str(path)) from error
            raise ClientFileSystemError(str(error)) from error
        return response.content

    async def write_text_file(self, path: Path, content: str) -> None:
        """Write a text file through the ACP client."""
        if not self.can_write:
            raise ClientFileSystemError("Client file writes are not enabled")
        try:
            await self._conn.write_text_file(
                session_id=self._session_id,
                path=str(path),
                content=content,
            )
        except RequestError as error:
            raise ClientFileSystemError(str(error)) from error
