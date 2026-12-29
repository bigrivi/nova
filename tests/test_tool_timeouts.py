"""Built-in tools carry execution timeouts; MCP tools get their own bound."""

from __future__ import annotations

import asyncio
import tempfile
from collections.abc import Awaitable, Callable
from pathlib import Path

import pytest
from novakit.agent.tool_executor import ToolCallExecutor
from novakit.agent.tool_guardrails import ToolGuardrails
from novakit.llm import FakerLLMProvider, ToolCall, ToolResult
from novakit.session import InMemorySession
from novakit.tools.registry import ToolRegistry

from nova.agent.toolset import ToolsetBuilder
from nova.mcp.manager import _register_mcp_tool
from nova.skills.service import SkillService
from nova.tools.approval import get_approval_manager


async def _build_full_registry() -> ToolRegistry:
    registry = ToolRegistry()
    with tempfile.TemporaryDirectory() as tmp:
        builder = ToolsetBuilder(
            registry=registry,
            skill_service=SkillService(skills_dir=Path(tmp) / "skills"),
            approval=get_approval_manager(),
            is_sub_agent=False,
        )
        await builder.build()
    return registry


@pytest.mark.asyncio
async def test_builtin_tools_have_default_and_override_timeouts() -> None:
    registry = await _build_full_registry()

    def timeout_of(name: str) -> float | None:
        tool = registry.get(name)
        assert tool is not None, f"{name} not registered"
        return tool.timeout_seconds

    for name in ("grep", "glob", "read", "write", "edit"):
        assert timeout_of(name) == 120.0, name
    assert timeout_of("ask_user") is None
    for name in ("shell", "sleep", "background_task_output", "code_run"):
        assert timeout_of(name) == 620.0, name
    assert timeout_of("browser_use") == 360.0
    for name in ("describe_image", "web_fetch"):
        assert timeout_of(name) == 180.0, name


@pytest.mark.asyncio
async def test_executor_enforces_timeout_seconds() -> None:
    async def slow() -> ToolResult:
        await asyncio.sleep(1)
        return ToolResult(success=True, content="done")

    async def nested(**kwargs: object) -> ToolResult:
        return ToolResult(success=False, content="no nested call expected")

    registry = ToolRegistry()
    registry.register_direct(
        name="slow",
        description="sleeps",
        func=slow,
        params_schema={"type": "object", "properties": {}},
        timeout=0.05,
    )
    executor = ToolCallExecutor(
        registry=registry,
        guardrails=ToolGuardrails(),
        session=InMemorySession(),
        llm=FakerLLMProvider(seed=1),
        model="fake",
        provider="test",
        tool_schemas=None,
        invoke_nested=nested,
    )

    result = await executor.execute(ToolCall(id="1", name="slow", arguments="{}"), {})

    assert not result.success
    assert "timed out" in result.content


@pytest.mark.asyncio
async def test_mcp_tool_registration_sets_timeout() -> None:
    async def remote(**kwargs: object) -> ToolResult:
        return ToolResult(success=True, content="ok")

    func: Callable[..., Awaitable[ToolResult]] = remote
    registry = ToolRegistry()
    _register_mcp_tool(
        registry,
        name="mcp__srv__tool",
        description="remote",
        func=func,
        params_schema={"type": "object", "properties": {}},
        codemode=False,
    )

    tool = registry.get("mcp__srv__tool")
    assert tool is not None
    assert tool.timeout_seconds == 180.0
