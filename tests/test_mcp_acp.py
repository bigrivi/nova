"""MCP-over-ACP transport and manager integration tests."""

from __future__ import annotations

import pytest
from acp import RequestError
from acp.schema import (
    ClientCapabilities,
    McpError,
    McpErrorResponse,
    McpResultResponse,
)
from novakit.mcp.transport import McpError as TransportMcpError
from novakit.tools.registry import ToolRegistry

from nova.acp.agent import NovaAcpAgent
from nova.mcp.acp_transport import (
    MCP_OVER_ACP_VERSION,
    AcpMcpTransport,
    register_acp_connection,
    shutdown_acp_connections,
    unregister_acp_connection,
)
from nova.mcp.manager import MCPManager
from nova.mcp.transport import create_transport


class _FakeConnection:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    async def mcp_message(
        self,
        *,
        server_id: str,
        request_id: str,
        method: str,
        params: dict[str, object] | None = None,
        session_id: str | None = None,
        **kwargs: object,
    ) -> McpResultResponse | McpErrorResponse:
        del kwargs
        self.calls.append(
            {
                "server_id": server_id,
                "request_id": request_id,
                "method": method,
                "params": params,
                "session_id": session_id,
            }
        )
        if method == "initialize":
            raise AssertionError("ACP MCP must not send an initialize handshake")
        if method == "tools/list":
            return McpResultResponse(
                result={
                    "tools": [
                        {
                            "name": "echo",
                            "description": "Echo input",
                            "inputSchema": {
                                "type": "object",
                                "properties": {"text": {"type": "string"}},
                                "required": ["text"],
                            },
                        }
                    ]
                }
            )
        if method == "tools/call":
            arguments = (params or {}).get("arguments") or {}
            text = str(arguments.get("text", "")) if isinstance(arguments, dict) else ""
            return McpResultResponse(
                result={
                    "resultType": "complete",
                    "content": [{"type": "text", "text": f"ACP_ECHO:{text}"}],
                    "isError": False,
                }
            )
        return McpErrorResponse(
            error=McpError(code=-32601, message=f"Unknown method: {method}")
        )


@pytest.fixture(autouse=True)
def _clean_connections():
    shutdown_acp_connections()
    yield
    shutdown_acp_connections()


@pytest.mark.asyncio
async def test_initialize_advertises_acp_mcp() -> None:
    agent = NovaAcpAgent()
    response = await agent.initialize(1, client_capabilities=ClientCapabilities())
    caps = response.agent_capabilities
    assert caps is not None
    assert caps.mcp_capabilities is not None
    assert caps.mcp_capabilities.acp is True


@pytest.mark.asyncio
async def test_acp_mcp_manager_lists_and_calls_tool() -> None:
    connection = _FakeConnection()
    register_acp_connection("session-acp", connection)
    manager = MCPManager(
        {
            "managed": {
                "transport": "acp",
                "acp_server_id": "srv-1",
                "session_id": "session-acp",
            }
        }
    )
    try:
        await manager.ensure_initialized()
        registry = ToolRegistry()
        manager.register_tools(registry)
        tool = registry.get("mcp__managed__echo")
        assert tool is not None
        result = await tool.func(text="hello-acp")
        assert result.success is True
        assert result.content == "ACP_ECHO:hello-acp"
    finally:
        await manager.shutdown()

    methods = [call["method"] for call in connection.calls]
    assert methods == ["tools/list", "tools/call"]
    assert all(call["server_id"] == "srv-1" for call in connection.calls)
    assert all(call["session_id"] == "session-acp" for call in connection.calls)
    request_ids = [call["request_id"] for call in connection.calls]
    assert len(set(request_ids)) == len(request_ids)
    for call in connection.calls:
        params = call["params"]
        assert isinstance(params, dict)
        meta = params["_meta"]
        assert isinstance(meta, dict)
        assert meta["io.modelcontextprotocol/protocolVersion"] == MCP_OVER_ACP_VERSION
        assert meta["io.modelcontextprotocol/clientInfo"]["name"] == "nova"


@pytest.mark.asyncio
async def test_acp_mcp_maps_carrier_and_transport_errors() -> None:
    class _FailingConnection:
        def __init__(self, response: object) -> None:
            self.response = response

        async def mcp_message(self, **kwargs: object) -> object:
            del kwargs
            if isinstance(self.response, BaseException):
                raise self.response
            return self.response

    transport = AcpMcpTransport(
        _FailingConnection(
            McpErrorResponse(error=McpError(code=-32602, message="Unknown tool"))
        ),
        "srv-error",
    )
    with pytest.raises(TransportMcpError) as carrier:
        await transport.send_request("tools/call", {"name": "missing"})
    assert carrier.value.code == -32602
    assert carrier.value.message == "Unknown tool"

    transport = AcpMcpTransport(
        _FailingConnection(RequestError.resource_not_found("srv-error")),
        "srv-error",
    )
    with pytest.raises(TransportMcpError) as outer:
        await transport.send_request("tools/list")
    assert outer.value.code == -32002

    transport = AcpMcpTransport(
        _FailingConnection({}),  # dict carrier is invalid for SDK, should fail cleanly
        "srv-error",
    )
    with pytest.raises(TransportMcpError):
        await transport.send_request("tools/list")


def test_acp_mcp_requires_registered_connection_and_server_id() -> None:
    with pytest.raises(ValueError, match="connection"):
        create_transport(
            {"transport": "acp", "acp_server_id": "srv", "session_id": "missing"}
        )
    connection = _FakeConnection()
    register_acp_connection("s", connection)
    with pytest.raises(ValueError, match="acp_server_id"):
        create_transport({"transport": "acp", "session_id": "s"})
    unregister_acp_connection("s")
    with pytest.raises(ValueError, match="connection"):
        create_transport(
            {"transport": "acp", "acp_server_id": "srv", "session_id": "s"}
        )
