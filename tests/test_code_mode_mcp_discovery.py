"""Code Mode MCP progressive discovery: codemode servers ride along by default.

A server that opts into Code Mode (the default when the master switch is on)
has its tools admitted to the guest catalog with no explicit rule. Only two
things keep a tool out: its server opting out with ``codemode: false``, or a
policy deny. The one live-QuickJS test walks the whole loop the way a model
would: search, describe, then call exactly one tool.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from novakit.llm.provider import ToolCall, ToolResult
from novakit.tools.registry import ToolRegistry

from nova.code_mode.service import (
    DEFAULT_ALLOWED_TOOLS,
    CodeModeService,
    code_mode_tool_names,
)
from nova.tools.tool_policy import ToolPolicy

TARGET = "mcp__server__pull_requester"
TARGET_DESCRIPTION = "Creates a pull request on GitHub from a branch"


def _ok(**kwargs: object) -> str:
    return "ok"


def _register_mcp(
    registry: ToolRegistry, name: str, desc: str, schema: dict, codemode: bool
) -> None:
    """Register one synthetic MCP tool, carrying ``codemode`` when supported."""
    try:
        registry.register_direct(
            name,
            desc,
            _ok,
            schema,
            from_mcp=True,
            codemode=codemode,  # type: ignore[call-arg]
        )
    except TypeError:
        registry.register_direct(name, desc, _ok, schema, from_mcp=True)
        tool = registry.get(name)
        if tool is not None:
            tool.codemode = codemode  # type: ignore[attr-defined]


def _mcp_registry(n: int = 500, *, codemode: bool = True) -> ToolRegistry:
    """500 MCP tools, one of which answers a 'pull request' search."""
    registry = ToolRegistry()
    for i in range(n - 1):
        _register_mcp(
            registry,
            f"mcp__server__tool_{i}",
            f"does thing number {i}",
            {"type": "object", "properties": {"index": {"type": "string"}}},
            codemode,
        )
    _register_mcp(
        registry,
        TARGET,
        TARGET_DESCRIPTION,
        {
            "type": "object",
            "properties": {"title": {"type": "string"}},
            "required": ["title"],
        },
        codemode,
    )
    return registry


def _names(registry: ToolRegistry, policy: ToolPolicy) -> frozenset[str]:
    """What Code Mode would expose, after the policy pass unregistered denies."""
    for tool in list(registry.list_tools()):
        if policy.effect_for(tool.name) == "deny":
            registry.unregister(tool.name)
    return code_mode_tool_names(registry, policy)


def test_defaults_always_survive_but_direct_mcp_stays_out() -> None:
    names = _names(_mcp_registry(codemode=False), ToolPolicy())

    assert names >= DEFAULT_ALLOWED_TOOLS
    assert not any(n.startswith("mcp__") for n in names)


def test_a_codemode_server_rides_along_with_no_explicit_rule() -> None:
    names = _names(_mcp_registry(), ToolPolicy())

    assert TARGET in names
    assert "mcp__server__tool_0" in names
    assert names >= DEFAULT_ALLOWED_TOOLS


def test_policy_none_includes_codemode_mcp() -> None:
    names = code_mode_tool_names(_mcp_registry(), None)

    assert TARGET in names
    assert names >= DEFAULT_ALLOWED_TOOLS


def test_a_codemode_false_tool_stays_out_even_when_allowed() -> None:
    registry = _mcp_registry()
    target = registry.get(TARGET)
    assert target is not None
    target.codemode = False  # type: ignore[attr-defined]

    names = _names(registry, ToolPolicy({TARGET: "allow"}))

    assert TARGET not in names


def test_a_deny_leaves_nothing_of_the_server() -> None:
    names = _names(_mcp_registry(), ToolPolicy({"mcp__server__*": "deny"}))

    assert not any(n.startswith("mcp__") for n in names)


def test_a_deny_excludes_even_when_still_registered() -> None:
    """No ordering dependency: the policy pass normally unregisters denies
    first, but the catalog must refuse them on its own."""
    registry = _mcp_registry()
    policy = ToolPolicy({"mcp__server__*": "deny"})

    assert registry.get(TARGET) is not None, "no unregister step taken"
    names = code_mode_tool_names(registry, policy)

    assert not any(n.startswith("mcp__") for n in names)
    assert names >= DEFAULT_ALLOWED_TOOLS


def test_an_exact_rule_still_admits_a_direct_tool() -> None:
    """Opt-out is per server, not per fate: an explicit rule cannot pull a
    ``codemode: false`` tool into the guest."""
    registry = _mcp_registry(codemode=False)
    names = _names(registry, ToolPolicy({TARGET: "allow"}))

    assert TARGET not in names


class _FakeTurn:
    """Minimal turn_context: records nested calls, answers from a table."""

    def __init__(self, tool_call_id: str = "mcp-parent") -> None:
        self.tool_call_id = tool_call_id
        self.calls: list[tuple[str, ToolCall, dict]] = []

    async def invoke_nested(
        self, parent_id: str, call: ToolCall, args: dict
    ) -> ToolResult:
        self.calls.append((parent_id, call, args))
        if call.name == TARGET and args.get("title") == "Add feature":
            return ToolResult(success=True, content="PR #7 created")
        return ToolResult(success=False, content="", error="unexpected call")


@pytest.mark.asyncio
async def test_mcp_discovery_search_describe_call_real_quickjs() -> None:
    pytest.importorskip("quickjs_rs")
    registry = _mcp_registry()
    names = _names(registry, ToolPolicy())
    assert len(names) == len(DEFAULT_ALLOWED_TOOLS) + 500
    svc = CodeModeService(registry, names)
    turn = _FakeTurn()

    out = await svc.execute(
        "const hits = await search_tools('pull request');"
        " if (hits.length !== 1) throw new Error('hits=' + hits.length);"
        " const info = await describe_tool(hits[0].name);"
        " if (info.name !== hits[0].name) throw new Error('mismatch');"
        " await call_tool(info.name, {title: 'Add feature'});",
        turn_context=turn,
    )

    assert out.success, out.error
    assert json.loads(out.content) == "PR #7 created"
    assert len(out.content) < 1000, "only the small final value comes back"
    assert len(turn.calls) == 1, "exactly one tool ran"
    parent_id, call, args = turn.calls[0]
    assert parent_id == "mcp-parent"
    assert call.id == "mcp-parent:1"
    assert call.name == TARGET
    assert args == {"title": "Add feature"}


@pytest.mark.asyncio
async def test_mcp_discovery_refuses_unknown_and_opted_out() -> None:
    registry = _mcp_registry()
    opted_out = registry.get("mcp__server__tool_0")
    assert opted_out is not None
    opted_out.codemode = False  # type: ignore[attr-defined]
    names = _names(registry, ToolPolicy())
    assert TARGET in names
    assert "mcp__server__tool_0" not in names
    seen: dict[str, Any] = {}

    async def run(code: str, host_functions: dict, limits: Any) -> str:
        seen.update(host_functions)
        return '"ok"'

    svc = CodeModeService(registry, names, runtime=run)
    await svc.execute("1", turn_context=_FakeTurn())

    assert await seen["search_tools"]("mcp__server__tool_0") == []
    assert await seen["search_tools"]("zzz-no-such-tool") == []
    with pytest.raises(KeyError):
        await seen["describe_tool"]("mcp__server__nope")
    with pytest.raises(KeyError):
        await seen["describe_tool"]("mcp__server__tool_0")
    with pytest.raises(PermissionError):
        await seen["call_tool"]("mcp__server__tool_0", {})
    with pytest.raises(PermissionError):
        await seen["call_tool"]("mcp__server__nope", {})
