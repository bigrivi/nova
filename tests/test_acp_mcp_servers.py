"""ACP mcpServers conversion and session-scoped MCP manager tests."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from acp.schema import (
    AcpMcpServer,
    EnvVariable,
    HttpHeader,
    HttpMcpServer,
    McpServerStdio,
    SseMcpServer,
)
from novakit.tools.registry import ToolRegistry

from nova.acp.mcp_bridge import convert_mcp_servers
from nova.app.runtime import registry_cache_key
from nova.mcp.session import (
    get_session_mcp_manager,
    remove_session_mcp_servers,
    replace_session_mcp_servers,
    session_mcp_fingerprint,
)
from nova.settings import get_settings


def test_convert_mcp_servers_stdio_and_http() -> None:
    servers = [
        McpServerStdio(
            name="local",
            command="python3",
            args=["server.py"],
            env=[EnvVariable(name="TOKEN", value="abc")],
        ),
        HttpMcpServer(
            name="remote",
            url="https://example.test/mcp",
            headers=[HttpHeader(name="X-Key", value="v")],
        ),
        SseMcpServer(
            name="legacy",
            url="https://example.test/sse",
            headers=[],
        ),
        AcpMcpServer(name="managed", server_id="srv-1"),
    ]

    configs = convert_mcp_servers(servers)

    assert configs == {
        "local": {
            "command": "python3",
            "args": ["server.py"],
            "env": {"TOKEN": "abc"},
        },
        "remote": {
            "url": "https://example.test/mcp",
            "headers": {"X-Key": "v"},
        },
        "legacy": {
            "url": "https://example.test/sse",
            "transport": "sse",
        },
        "managed": {
            "transport": "acp",
            "acp_server_id": "srv-1",
        },
    }


@pytest.mark.asyncio
async def test_session_mcp_manager_connects_and_unregisters(
    monkeypatch, tmp_path: Path, mcp_server_path: str
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    (home / "config.json").write_text(
        json.dumps({"providers": {}, "mcp_servers": {}}),
        encoding="utf-8",
    )
    monkeypatch.setenv("NOVA_HOME", str(home))
    get_settings.cache_clear()

    configs = {
        "acpdemo": {"command": sys.executable, "args": [mcp_server_path]},
    }
    await replace_session_mcp_servers("session-1", configs)
    manager = get_session_mcp_manager("session-1")
    assert manager is not None
    assert session_mcp_fingerprint("session-1") != ""
    try:
        await manager.ensure_initialized()
        registry = ToolRegistry()
        manager.register_tools(registry)
        tool = registry.get("mcp__acpdemo__echo")
        assert tool is not None
        assert tool.from_mcp is True
        result = await tool.func(text="hello session mcp")
        assert result.success
        assert result.content == "hello session mcp"
    finally:
        await remove_session_mcp_servers("session-1")

    assert get_session_mcp_manager("session-1") is None
    assert session_mcp_fingerprint("session-1") == ""


def test_session_mcp_marker_changes_registry_key() -> None:
    base = registry_cache_key("main", "model", False, "", "ask")
    marked = registry_cache_key(
        "main",
        "model",
        False,
        "",
        "ask",
        session_mcp_marker="session-1:abc",
    )
    assert base != marked
