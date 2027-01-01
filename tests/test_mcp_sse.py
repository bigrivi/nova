"""MCP SSE transport, factory and manager integration tests."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

import pytest
import pytest_asyncio
from aiohttp import web
from novakit.tools.registry import ToolRegistry

from nova.mcp.manager import MCPManager
from nova.mcp.sse_transport import SseTransport
from nova.mcp.transport import create_transport

_QUEUE_KEY = web.AppKey("queue", asyncio.Queue)
_POSTED_KEY = web.AppKey("posted", list)


async def _sse_handler(request: web.Request) -> web.StreamResponse:
    if request.headers.get("Authorization") != "Bearer test":
        raise web.HTTPUnauthorized()
    response = web.StreamResponse(
        headers={"Content-Type": "text/event-stream", "Cache-Control": "no-cache"}
    )
    await response.prepare(request)
    queue: asyncio.Queue[dict[str, Any]] = request.app[_QUEUE_KEY]
    await response.write(b"event: endpoint\ndata: /messages?session=1\n\n")
    try:
        while True:
            try:
                message = await asyncio.wait_for(queue.get(), timeout=0.2)
            except TimeoutError:
                await response.write(b": keepalive\n\n")
                continue
            await response.write(
                f"event: message\ndata: {json.dumps(message)}\n\n".encode()
            )
    except (asyncio.CancelledError, ConnectionError):
        return response


async def _messages_handler(request: web.Request) -> web.Response:
    if request.headers.get("Authorization") != "Bearer test":
        raise web.HTTPUnauthorized()
    payload = await request.json()
    request.app[_POSTED_KEY].append(payload)
    request_id = payload.get("id")
    method = payload.get("method")
    if request_id is None:
        return web.Response(status=202)
    params = payload.get("params") or {}
    if method == "initialize":
        result: dict[str, Any] = {
            "protocolVersion": "2025-03-26",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "sse-test", "version": "1.0.0"},
        }
    elif method == "tools/list":
        result = {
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
    elif method == "tools/call":
        arguments = params.get("arguments") or {}
        text = str(arguments.get("text", ""))
        result = {"content": [{"type": "text", "text": f"ECHO:{text}"}]}
    else:
        request.app[_QUEUE_KEY].put_nowait(
            {
                "jsonrpc": "2.0",
                "id": request_id,
                "error": {"code": -32601, "message": f"Unknown method: {method}"},
            }
        )
        return web.Response(status=202)
    request.app[_QUEUE_KEY].put_nowait(
        {"jsonrpc": "2.0", "id": request_id, "result": result}
    )
    return web.Response(status=202)


@pytest_asyncio.fixture
async def sse_server() -> AsyncIterator[tuple[str, web.Application]]:
    app = web.Application()
    app[_QUEUE_KEY] = asyncio.Queue()
    app[_POSTED_KEY] = []
    app.router.add_get("/sse", _sse_handler)
    app.router.add_post("/messages", _messages_handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = runner.addresses[0][1]
    try:
        yield f"http://127.0.0.1:{port}/sse", app
    finally:
        await runner.cleanup()


def test_create_transport_builds_sse() -> None:
    transport = create_transport(
        {
            "url": "http://127.0.0.1:1234/sse",
            "transport": "sse",
            "headers": {"Authorization": "Bearer test"},
        }
    )
    assert isinstance(transport, SseTransport)
    with pytest.raises(ValueError):
        create_transport({"transport": "sse"})


@pytest.mark.asyncio
async def test_sse_transport_round_trip(sse_server) -> None:
    url, app = sse_server
    transport = create_transport(
        {
            "url": url,
            "transport": "sse",
            "headers": {"Authorization": "Bearer test"},
            "timeout": 5,
        }
    )
    assert isinstance(transport, SseTransport)
    await transport.connect()
    try:
        result = await transport.send_request("tools/list")
        assert result["tools"][0]["name"] == "echo"
        await transport.send_notification("notifications/initialized")
    finally:
        await transport.close()
    assert any(
        item.get("method") == "notifications/initialized" for item in app[_POSTED_KEY]
    )


@pytest.mark.asyncio
async def test_sse_manager_registers_and_calls_tool(sse_server) -> None:
    url, _app = sse_server
    manager = MCPManager(
        {
            "sse_demo": {
                "url": url,
                "transport": "sse",
                "headers": {"Authorization": "Bearer test"},
                "timeout": 5,
            }
        }
    )
    try:
        await manager.ensure_initialized()
        registry = ToolRegistry()
        manager.register_tools(registry)
        tool = registry.get("mcp__sse_demo__echo")
        assert tool is not None
        result = await tool.func(text="hello-sse")
        assert result.success is True
        assert result.content == "ECHO:hello-sse"
    finally:
        await manager.shutdown()
