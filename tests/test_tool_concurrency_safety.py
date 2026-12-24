"""Nova's parallel-tool safety: path locks and non-concurrent-safe tools."""

from __future__ import annotations

import asyncio

import pytest
from novakit.tools.registry import Tool, ToolRegistry

from nova.agent.toolset import _SERIAL_TOOL_NAMES, apply_concurrency_policy
from nova.plugins.context import ToolSpec
from nova.tools import ask_user, code_run, delegate_to_agent, edit, read, shell, write
from nova.tools.file_locks import path_lock


def test_tools_declare_concurrency_policy() -> None:
    for func in (shell, code_run, delegate_to_agent, ask_user):
        assert func.__novakit_tool__["concurrent_safe"] is False  # type: ignore[attr-defined]
    for func in (edit, write):
        assert func.__novakit_tool__["concurrent_safe"] is True  # type: ignore[attr-defined]


def test_path_lock_is_shared_per_resolved_path(tmp_path) -> None:
    target = tmp_path / "file.txt"
    assert path_lock(target) is path_lock(tmp_path / "." / "file.txt")
    assert path_lock(target) is not path_lock(tmp_path / "other.txt")


@pytest.mark.asyncio
async def test_write_waits_for_same_path_lock(tmp_path) -> None:
    target = tmp_path / "file.txt"
    target.write_text("before\n", encoding="utf-8")
    await read(filePath=str(target))
    lock = path_lock(target)
    await lock.acquire()
    task = asyncio.create_task(write(content="after\n", filePath=str(target)))
    await asyncio.sleep(0.02)
    assert not task.done()
    lock.release()
    result = await asyncio.wait_for(task, timeout=2.0)
    assert result.success is True
    assert target.read_text(encoding="utf-8") == "after\n"


@pytest.mark.asyncio
async def test_edit_waits_for_same_path_lock(tmp_path) -> None:
    target = tmp_path / "file.txt"
    target.write_text("alpha\n", encoding="utf-8")
    lock = path_lock(target)
    await lock.acquire()
    task = asyncio.create_task(
        edit(
            filePath=str(target),
            oldString="alpha",
            newString="beta",
        )
    )
    await asyncio.sleep(0.02)
    assert not task.done()
    lock.release()
    result = await asyncio.wait_for(task, timeout=2.0)
    assert result.success is True
    assert target.read_text(encoding="utf-8") == "beta\n"


def _tool(name: str, *, concurrent_safe: bool = True, from_mcp: bool = False) -> Tool:
    async def _noop() -> None:
        return None

    return Tool(
        name=name,
        description="test tool",
        func=_noop,
        concurrent_safe=concurrent_safe,
        from_mcp=from_mcp,
    )


def test_stamp_serializes_listed_and_mcp_tools_only() -> None:
    registry = ToolRegistry()
    tools = {
        name: _tool(name)
        for name in ("shell", "code_mode", "delegate_to_agent", "edit", "read")
    }
    tools["mcp_tool"] = _tool("mcp_tool", from_mcp=True)
    registry.tools.update(tools)

    apply_concurrency_policy(registry)

    for name in ("shell", "code_mode", "delegate_to_agent", "mcp_tool"):
        assert registry.get(name).concurrent_safe is False, name
    assert registry.get("edit").concurrent_safe is True
    assert registry.get("read").concurrent_safe is True
    # Every decorator-serial tool is on the stamp list, so registration
    # paths that drop the flag still end up serial.
    for name in ("shell", "code_run", "delegate_to_agent", "ask_user"):
        assert name in _SERIAL_TOOL_NAMES


def test_plugin_tool_spec_defaults_to_serial() -> None:
    async def _noop() -> None:
        return None

    spec = ToolSpec(name="p", description="d", func=_noop)
    assert spec.concurrent_safe is False
