"""Client filesystem bridge tests for Nova's read/edit/write tools."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

import pytest
from acp import RequestError
from acp.schema import (
    ClientCapabilities,
    FileSystemCapabilities,
)

from nova.acp.agent import NovaAcpAgent
from nova.acp.fs_bridge import AcpClientFileSystem, client_fs_capabilities
from nova.tools.client_fs import (
    ClientFileSystemError,
    reset_active_client_fs,
    set_active_client_fs,
)
from nova.tools.edit import edit as edit_tool
from nova.tools.file_ledger import clear_for_tests
from nova.tools.read import read as read_tool
from nova.tools.write import write as write_tool


@dataclass
class FakeClientFS:
    files: dict[Path, str] = field(default_factory=dict)
    can_read: bool = True
    can_write: bool = True
    reads: list[Path] = field(default_factory=list)
    writes: list[Path] = field(default_factory=list)

    async def read_text_file(self, path: Path) -> str:
        self.reads.append(path)
        if path not in self.files:
            raise FileNotFoundError(str(path))
        return self.files[path]

    async def write_text_file(self, path: Path, content: str) -> None:
        self.writes.append(path)
        self.files[path] = content


@asynccontextmanager
async def _active(fs: FakeClientFS) -> AsyncIterator[None]:
    token = set_active_client_fs(fs)
    try:
        yield
    finally:
        reset_active_client_fs(token)


@pytest.fixture(autouse=True)
def _clean_ledger():
    clear_for_tests()
    yield
    clear_for_tests()


@pytest.mark.asyncio
async def test_read_tool_uses_client_fs_and_window(tmp_path: Path) -> None:
    target = tmp_path / "remote.txt"
    fs = FakeClientFS(files={target: "alpha\nbeta\ngamma\n"})

    async with _active(fs):
        full = await read_tool(filePath=str(target))
        window = await read_tool(filePath=str(target), offset=2, limit=1)

    assert full.success
    assert "alpha" in full.content and "gamma" in full.content
    assert window.success
    assert "beta" in window.content
    assert "alpha" not in window.content
    assert fs.reads == [target, target]


@pytest.mark.asyncio
async def test_read_tool_reports_missing_client_file(tmp_path: Path) -> None:
    target = tmp_path / "missing.txt"
    fs = FakeClientFS()

    async with _active(fs):
        result = await read_tool(filePath=str(target))

    assert not result.success
    assert "File not found" in result.content


@pytest.mark.asyncio
async def test_edit_tool_reads_and_writes_through_client_fs(tmp_path: Path) -> None:
    target = tmp_path / "remote.txt"
    fs = FakeClientFS(files={target: "alpha\nbeta\n"})

    async with _active(fs):
        result = await edit_tool(
            filePath=str(target),
            oldString="beta",
            newString="gamma",
        )

    assert result.success, result.content
    assert fs.files[target] == "alpha\ngamma\n"
    assert fs.reads == [target]
    assert fs.writes == [target]
    assert not target.exists()


@pytest.mark.asyncio
async def test_write_tool_creates_file_through_client_fs(tmp_path: Path) -> None:
    target = tmp_path / "new" / "remote.txt"
    fs = FakeClientFS()

    async with _active(fs):
        result = await write_tool(content="fresh\n", filePath=str(target))

    assert result.success, result.content
    assert fs.files[target] == "fresh\n"
    assert fs.writes == [target]
    assert not target.exists()


@pytest.mark.asyncio
async def test_client_fs_error_is_returned_as_tool_failure(tmp_path: Path) -> None:
    class FailingFS(FakeClientFS):
        async def read_text_file(self, path: Path) -> str:
            del path
            raise ClientFileSystemError("host unavailable")

    target = tmp_path / "remote.txt"
    async with _active(FailingFS()):
        result = await read_tool(filePath=str(target))

    assert not result.success
    assert "host unavailable" in result.content


@pytest.mark.asyncio
async def test_acp_bridge_maps_resource_not_found_to_file_not_found() -> None:
    class Conn:
        async def read_text_file(self, session_id: str, path: str) -> SimpleNamespace:
            del session_id
            raise RequestError.resource_not_found(path)

    bridge = AcpClientFileSystem(
        Conn(),  # type: ignore[arg-type]
        "s1",
        can_read=True,
        can_write=True,
    )
    with pytest.raises(FileNotFoundError):
        await bridge.read_text_file(Path("/missing.txt"))


def test_client_fs_capabilities_parse_model_and_dict() -> None:
    caps = ClientCapabilities(
        fs=FileSystemCapabilities(read_text_file=True, write_text_file=False)
    )
    assert client_fs_capabilities(caps) == (True, False)
    assert client_fs_capabilities(
        {"fs": {"readTextFile": False, "writeTextFile": True}}
    ) == (False, True)
    assert client_fs_capabilities(None) == (False, False)


@pytest.mark.asyncio
async def test_initialize_ignores_client_fs_and_terminal_capabilities() -> None:
    agent = NovaAcpAgent()
    response = await agent.initialize(
        1,
        client_capabilities={
            "fs": {"readTextFile": True, "writeTextFile": True},
            "terminal": True,
        },
    )
    session_caps = response.agent_capabilities.session_capabilities
    assert session_caps is not None
    assert session_caps.resume is not None
    assert agent._client_fs_read is False
    assert agent._client_fs_write is False
    assert agent._client_terminal is False
