"""Legacy MCP SSE transport: event stream plus HTTP POST endpoint."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any
from urllib.parse import urljoin

import aiohttp
from novakit.mcp.transport import McpError, McpTransport

log = logging.getLogger(__name__)


class SseTransport(McpTransport):
    """Talk MCP over a server-sent event stream and a POST endpoint.

    The server answers GET with ``text/event-stream`` and sends an ``endpoint``
    event naming the URL that accepts JSON-RPC messages. Requests are POSTed
    there and their responses arrive as ``message`` events on the stream.
    """

    def __init__(
        self,
        url: str,
        headers: dict[str, str] | None = None,
        timeout: int = 120,
    ) -> None:
        """Create a transport bound to one SSE endpoint.

        Args:
            url: SSE endpoint URL.
            headers: HTTP headers sent on both the stream and POST requests.
            timeout: Seconds to wait for requests and endpoint discovery.
        """
        self._url = url
        self._headers = headers or {}
        self._timeout = timeout
        self._session: aiohttp.ClientSession | None = None
        self._response: aiohttp.ClientResponse | None = None
        self._reader_task: asyncio.Task[None] | None = None
        self._endpoint: str | None = None
        self._endpoint_ready: asyncio.Event | None = None
        self._pending: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self._request_id = 0
        self._closed = False
        self._stream_error: BaseException | None = None

    def _next_id(self) -> str:
        self._request_id += 1
        return str(self._request_id)

    def _fail_pending(self, error: BaseException) -> None:
        while self._pending:
            _, future = self._pending.popitem()
            if not future.done():
                future.set_exception(error)

    async def connect(self) -> None:
        """Open the event stream and wait for the POST endpoint event.

        Raises:
            RuntimeError: When the server rejects the stream or omits the endpoint.
        """
        self._closed = False
        self._stream_error = None
        self._endpoint_ready = asyncio.Event()
        self._session = aiohttp.ClientSession()
        headers = {
            "Accept": "text/event-stream",
            "Cache-Control": "no-cache",
            **self._headers,
        }
        try:
            self._response = await self._session.get(
                self._url,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=None, sock_connect=self._timeout),
            )
            if self._response.status >= 400:
                body = await self._response.text()
                raise RuntimeError(
                    f"MCP SSE endpoint returned HTTP {self._response.status}: "
                    f"{body[:200]}"
                )
        except Exception:
            await self.close()
            raise
        self._reader_task = asyncio.create_task(self._read_stream())
        try:
            await asyncio.wait_for(self._endpoint_ready.wait(), timeout=self._timeout)
        except TimeoutError:
            await self.close()
            raise RuntimeError("MCP SSE stream did not provide an endpoint") from None
        if self._stream_error is not None:
            error = self._stream_error
            await self.close()
            raise RuntimeError("MCP SSE stream closed before endpoint") from error
        if self._endpoint is None:
            await self.close()
            raise RuntimeError("MCP SSE endpoint event was empty")

    async def _read_stream(self) -> None:
        assert self._response is not None
        event_name = ""
        data_lines: list[str] = []
        try:
            while not self._closed:
                raw = await self._response.content.readline()
                if not raw:
                    break
                line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                if not line:
                    if data_lines:
                        await self._dispatch(
                            event_name or "message", "\n".join(data_lines)
                        )
                    event_name = ""
                    data_lines = []
                    continue
                if line.startswith(":"):
                    continue
                field, separator, value = line.partition(":")
                if separator and value.startswith(" "):
                    value = value[1:]
                if field == "event":
                    event_name = value
                elif field == "data":
                    data_lines.append(value)
            if not self._closed:
                self._fail_pending(ConnectionError("MCP SSE stream closed"))
        except asyncio.CancelledError:
            raise
        except Exception as error:
            if not self._closed:
                self._stream_error = error
                self._fail_pending(ConnectionError(f"MCP SSE stream failed: {error}"))
        finally:
            if self._endpoint_ready is not None and not self._endpoint_ready.is_set():
                if self._stream_error is None:
                    self._stream_error = ConnectionError(
                        "MCP SSE stream closed before endpoint"
                    )
                self._endpoint_ready.set()

    async def _dispatch(self, event_name: str, data: str) -> None:
        if event_name == "endpoint":
            endpoint = data.strip()
            if endpoint:
                self._endpoint = urljoin(self._url, endpoint)
                if self._endpoint_ready is not None:
                    self._endpoint_ready.set()
            return
        if event_name != "message":
            return
        try:
            message = json.loads(data)
        except json.JSONDecodeError:
            log.debug("MCP SSE ignored malformed message event")
            return
        if not isinstance(message, dict):
            return
        request_id = message.get("id")
        if "method" in message and request_id is not None:
            await self._answer_server_request(message)
            return
        if request_id is None:
            log.debug("MCP SSE notification: %s", message.get("method", message))
            return
        future = self._pending.pop(str(request_id), None)
        if future is None:
            log.debug("MCP SSE response for unknown request %s", request_id)
            return
        if not future.done():
            future.set_result(message)

    async def _answer_server_request(self, message: dict[str, Any]) -> None:
        method = message.get("method")
        if method == "ping":
            payload: dict[str, Any] = {
                "jsonrpc": "2.0",
                "id": message.get("id"),
                "result": {},
            }
        else:
            payload = {
                "jsonrpc": "2.0",
                "id": message.get("id"),
                "error": {"code": -32601, "message": f"Method not found: {method}"},
            }
        try:
            await self._post(payload)
        except (OSError, RuntimeError) as error:
            log.debug("MCP SSE reply to server request failed: %s", error)

    async def _post(self, payload: dict[str, Any]) -> None:
        if self._session is None or self._endpoint is None:
            raise RuntimeError("MCP SSE transport is not connected")
        headers = {"Content-Type": "application/json", **self._headers}
        timeout = aiohttp.ClientTimeout(total=self._timeout)
        async with self._session.post(
            self._endpoint, json=payload, headers=headers, timeout=timeout
        ) as response:
            if response.status >= 400:
                body = await response.text()
                raise RuntimeError(
                    f"MCP SSE POST failed with HTTP {response.status}: {body[:200]}"
                )
            await response.read()

    async def send_request(self, method: str, params: dict | None = None) -> dict:
        """Send one JSON-RPC request and wait for its SSE response."""
        if self._closed:
            raise ConnectionError("MCP SSE transport is closed")
        request_id = self._next_id()
        payload = {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": method,
            "params": params or {},
        }
        future: asyncio.Future[dict[str, Any]] = (
            asyncio.get_running_loop().create_future()
        )
        self._pending[request_id] = future
        try:
            await self._post(payload)
            message = await asyncio.wait_for(future, timeout=self._timeout)
        finally:
            self._pending.pop(request_id, None)
        if "error" in message:
            error = message["error"]
            raise McpError(
                error.get("code", 0),
                error.get("message", str(error)),
                error.get("data"),
            )
        return message.get("result", {})

    async def send_notification(self, method: str, params: dict | None = None) -> None:
        """Send one JSON-RPC notification to the POST endpoint."""
        payload = {
            "jsonrpc": "2.0",
            "method": method,
            "params": params or {},
        }
        await self._post(payload)

    async def close(self) -> None:
        """Close the event stream, session and all pending requests."""
        self._closed = True
        endpoint_ready = self._endpoint_ready
        self._fail_pending(ConnectionError("MCP SSE transport closed"))
        if self._reader_task is not None:
            self._reader_task.cancel()
            try:
                await self._reader_task
            except (asyncio.CancelledError, Exception):
                pass
            self._reader_task = None
        if self._response is not None:
            self._response.close()
            self._response = None
        if self._session is not None:
            await self._session.close()
            self._session = None
        self._endpoint = None
        if endpoint_ready is not None and not endpoint_ready.is_set():
            endpoint_ready.set()
