"""MCP Code Mode default: helper, registration, schema, cache identity."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from novakit.tools.registry import ToolRegistry

from nova.app.runtime import build_mcp_codemode_marker, registry_cache_key
from nova.mcp.manager import MCPManager, effective_mcp_codemode, init_mcp_servers


def _dummy_schema(name: str) -> dict:
    return {
        "name": name,
        "description": f"{name} tool",
        "inputSchema": {"type": "object", "properties": {}},
    }


class TestEffectiveMcpCodemode:
    def test_master_off_forces_direct_even_when_opted_in(self) -> None:
        assert effective_mcp_codemode({"codemode": True}, False) is False

    def test_master_off_with_missing_flag_is_direct(self) -> None:
        assert effective_mcp_codemode({}, False) is False

    def test_master_on_defaults_to_codemode(self) -> None:
        assert effective_mcp_codemode({}, True) is True

    def test_master_on_explicit_true_rides_along(self) -> None:
        assert effective_mcp_codemode({"codemode": True}, True) is True

    def test_master_on_explicit_false_stays_direct(self) -> None:
        assert effective_mcp_codemode({"codemode": False}, True) is False

    @pytest.mark.parametrize("raw", ["yes", 1, 0, None, "false"])
    def test_master_on_illegal_value_follows_default(self, raw: Any) -> None:
        assert effective_mcp_codemode({"codemode": raw}, True) is True

    def test_master_on_missing_config_follows_default(self) -> None:
        assert effective_mcp_codemode(None, True) is True


def _settings_double(mcp_servers: dict, *, code_mode_enabled: bool) -> SimpleNamespace:
    return SimpleNamespace(
        mcp_servers=mcp_servers,
        code_mode=SimpleNamespace(enabled=code_mode_enabled),
        mcp_prefix_tool_names=True,
        mcp_non_prefixed_servers=[],
    )


def _fake_create_transport() -> AsyncMock:
    """An async transport factory whose transport connects instantly."""
    factory = AsyncMock()
    factory.return_value.connect = AsyncMock()
    return factory


class TestInitMcpServersCodemode:
    @pytest.mark.asyncio
    async def test_opted_out_server_registers_direct_tool(self) -> None:
        registry = ToolRegistry()
        configs = {"svr": {"command": "x", "codemode": False}}
        settings = _settings_double(configs, code_mode_enabled=True)
        with (
            patch("nova.mcp.manager.McpClient") as mock_client,
            patch("nova.mcp.manager.create_transport_async", _fake_create_transport()),
            patch("nova.mcp.manager.get_settings", return_value=settings),
        ):
            instance = mock_client.return_value
            instance.initialize = AsyncMock()
            instance.list_tools = AsyncMock(return_value=[_dummy_schema("tool-a")])
            await init_mcp_servers(configs, registry)

        tool = registry.get("tool-a")
        assert tool is not None
        assert tool.from_mcp is True
        assert tool.codemode is False

    @pytest.mark.asyncio
    async def test_master_off_forces_direct_despite_opt_in(self) -> None:
        registry = ToolRegistry()
        configs = {"svr": {"command": "x", "codemode": True}}
        settings = _settings_double(configs, code_mode_enabled=False)
        with (
            patch("nova.mcp.manager.McpClient") as mock_client,
            patch("nova.mcp.manager.create_transport_async", _fake_create_transport()),
            patch("nova.mcp.manager.get_settings", return_value=settings),
        ):
            instance = mock_client.return_value
            instance.initialize = AsyncMock()
            instance.list_tools = AsyncMock(return_value=[_dummy_schema("tool-a")])
            await init_mcp_servers(configs, registry)

        tool = registry.get("tool-a")
        assert tool is not None
        assert tool.codemode is False

    @pytest.mark.asyncio
    async def test_master_on_defaults_to_codemode(self) -> None:
        registry = ToolRegistry()
        configs = {"svr": {"command": "x"}}
        settings = _settings_double(configs, code_mode_enabled=True)
        with (
            patch("nova.mcp.manager.McpClient") as mock_client,
            patch("nova.mcp.manager.create_transport_async", _fake_create_transport()),
            patch("nova.mcp.manager.get_settings", return_value=settings),
        ):
            instance = mock_client.return_value
            instance.initialize = AsyncMock()
            instance.list_tools = AsyncMock(return_value=[_dummy_schema("tool-a")])
            await init_mcp_servers(configs, registry)

        tool = registry.get("tool-a")
        assert tool is not None
        assert tool.codemode is True


def _manager_with_server(
    server_name: str, tools: list[dict], failures: dict[str, str] | None = None
) -> MCPManager:
    """A connected manager with one fake server, bypassing transports."""
    manager = MCPManager()
    client = SimpleNamespace(name=server_name, _tools=tools)
    manager._mcp_clients = [client]  # type: ignore[list-item]
    manager._initialized = True
    manager._failures = dict(failures or {})
    manager._plan = manager._build_plan()
    return manager


class TestManagerRegisterToolsCodemode:
    def test_opted_out_server_registers_direct_namespaced_tool(self) -> None:
        settings = _settings_double(
            {"svr": {"command": "x", "codemode": False}}, code_mode_enabled=True
        )
        manager = _manager_with_server("svr", [_dummy_schema("do")])
        registry = ToolRegistry()
        with patch("nova.mcp.manager.get_settings", return_value=settings):
            manager._plan = manager._build_plan()
            manager.register_tools(registry)

        tool = registry.get("mcp__svr__do")
        assert tool is not None
        assert tool.codemode is False

    def test_default_server_registers_codemode_tool(self) -> None:
        settings = _settings_double({"svr": {"command": "x"}}, code_mode_enabled=True)
        manager = _manager_with_server("svr", [_dummy_schema("do")])
        registry = ToolRegistry()
        with patch("nova.mcp.manager.get_settings", return_value=settings):
            manager._plan = manager._build_plan()
            manager.register_tools(registry)

        tool = registry.get("mcp__svr__do")
        assert tool is not None
        assert tool.codemode is True

    def test_master_off_registers_direct_even_when_opted_in(self) -> None:
        settings = _settings_double(
            {"svr": {"command": "x", "codemode": True}}, code_mode_enabled=False
        )
        manager = _manager_with_server("svr", [_dummy_schema("do")])
        registry = ToolRegistry()
        with patch("nova.mcp.manager.get_settings", return_value=settings):
            manager._plan = manager._build_plan()
            manager.register_tools(registry)

        tool = registry.get("mcp__svr__do")
        assert tool is not None
        assert tool.codemode is False


class TestCodemodeGuestAndSchema:
    def _registry_with_codemode_mcp(self) -> ToolRegistry:
        registry = ToolRegistry()
        registry.register_direct(
            "mcp__svr__do",
            "does it",
            lambda **k: "ok",
            {"type": "object", "properties": {}},
            from_mcp=True,
            codemode=True,
        )
        return registry

    def test_codemode_mcp_reaches_the_guest_without_a_rule(self) -> None:
        from nova.code_mode.service import code_mode_tool_names
        from nova.tools.tool_policy import ToolPolicy

        registry = self._registry_with_codemode_mcp()

        assert "mcp__svr__do" in code_mode_tool_names(registry, ToolPolicy())

    def test_get_schema_hides_codemode_mcp(self) -> None:
        """Direct-call schema must not offer what only the guest may run."""
        registry = self._registry_with_codemode_mcp()

        names = [schema["function"]["name"] for schema in registry.get_schema()]

        assert "mcp__svr__do" not in names

    def test_get_schema_keeps_direct_mcp(self) -> None:
        """An opted-out server's tool stays a normal direct-call tool."""
        registry = ToolRegistry()
        registry.register_direct(
            "mcp__svr__plain",
            "does it directly",
            lambda **k: "ok",
            {"type": "object", "properties": {}},
            from_mcp=True,
            codemode=False,
        )

        names = [schema["function"]["name"] for schema in registry.get_schema()]

        assert "mcp__svr__plain" in names


class TestMcpCodemodeCacheMarker:
    def test_marker_covers_a_server_flag_flip(self) -> None:
        on = _settings_double({"svr": {"codemode": True}}, code_mode_enabled=True)
        off = _settings_double({"svr": {"codemode": False}}, code_mode_enabled=True)

        assert build_mcp_codemode_marker(on) != build_mcp_codemode_marker(off)

    def test_marker_covers_the_master_switch(self) -> None:
        on = _settings_double({"svr": {"codemode": True}}, code_mode_enabled=True)
        off = _settings_double({"svr": {"codemode": True}}, code_mode_enabled=False)

        assert build_mcp_codemode_marker(on) != build_mcp_codemode_marker(off)

    def test_marker_is_stable_under_key_order(self) -> None:
        first = _settings_double(
            {"aaa": {"codemode": True}, "zzz": {"codemode": False}},
            code_mode_enabled=True,
        )
        second = _settings_double(
            {"zzz": {"codemode": False}, "aaa": {"codemode": True}},
            code_mode_enabled=True,
        )

        assert build_mcp_codemode_marker(first) == build_mcp_codemode_marker(second)

    def test_empty_servers_have_an_empty_marker(self) -> None:
        assert (
            build_mcp_codemode_marker(_settings_double({}, code_mode_enabled=True))
            == ""
        )

    def test_registry_cache_key_covers_the_marker(self) -> None:
        base = {
            "agent_key": "main",
            "model": "m",
            "is_sub_agent": False,
            "posture_marker": "",
            "permission_mode": "ask",
        }

        assert registry_cache_key(**base, mcp_codemode_marker="svr=1") != (
            registry_cache_key(**base, mcp_codemode_marker="svr=0")
        )
        assert registry_cache_key(**base, mcp_codemode_marker="svr=1") == (
            registry_cache_key(**base, mcp_codemode_marker="svr=1")
        )
