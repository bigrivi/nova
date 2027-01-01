"""MCP-over-ACP transport for client-provided MCP servers.

ACP's ``mcp/message`` binding is stateless MCP 2026-07-28: each operation
carries its own protocol metadata and no ``initialize`` handshake is sent on
the wire. Nova's portable ``McpClient`` expects an ``initialize`` call, so this
transport answers it locally and exposes every real operation through the ACP
request envelope.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any

from acp import RequestError
from novakit.mcp.transport import McpError, McpTransport

from nova.version import __version__

log = logging.getLogger(__name__)

MCP_OVER_ACP_VERSION = "2026-07-28"

_connections: dict[str, Any] = {}


def register_acp_connection(session_id: str, connection: Any) -> None:
    """Associate an ACP connection with one active session ID."""
    _connections[session_id] = connection


def unregister_acp_connection(session_id: str) -> None:
    """Forget the ACP connection for a closed or deleted session."""
    _connections.pop(session_id, None)


def get_acp_connection(session_id: str) -> Any | None:
    """Return the ACP connection registered for a session, if any."""
    return _connections.get(session_id)


def shutdown_acp_connections() -> None:
    """Drop every ACP connection registration at process shutdown."""
    _connections.clear()


class AcpMcpTransport(McpTransport):
    """Transport an MCP server through ACP ``mcp/message`` requests."""

    def __init__(
        self,
        connection: Any,
        server_id: str,
        *,
        session_id: str | None = None,
        timeout: int = 120,
    ) -> None:
        """Create a transport bound to one ACP-provided MCP server.

        Args:
            connection: Agent-side ACP connection exposing ``mcp_message``.
            server_id: Opaque ID declared by the client.
            session_id: Session whose tool work issues these requests.
            timeout: Seconds to wait for each request.
        """
        self._connection = connection
        self._server_id = server_id
        self._session_id = session_id
        self._timeout = timeout
        self._closed = False

    async def connect(self) -> None:
        """Reset the transport; MCP-over-ACP has no connection handshake."""
        self._closed = False

    def _inner_params(self, params: dict[str, Any] | None) -> dict[str, Any]:
        inner = dict(params or {})
        existing = inner.get("_meta")
        metadata = dict(existing) if isinstance(existing, dict) else {}
        metadata.setdefault(
            "io.modelcontextprotocol/protocolVersion", MCP_OVER_ACP_VERSION
        )
        metadata.setdefault("io.modelcontextprotocol/clientCapabilities", {})
        metadata.setdefault(
            "io.modelcontextprotocol/clientInfo",
            {"name": "nova", "version": __version__},
        )
        inner["_meta"] = metadata
        return inner

    async def send_request(self, method: str, params: dict | None = None) -> dict:
        """Send one stateless MCP request through the ACP connection."""
        if self._closed:
            raise ConnectionError("MCP-over-ACP transport is closed")
        if method == "initialize":
            return {
                "protocolVersion": MCP_OVER_ACP_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "acp-mcp", "version": __version__},
            }
        request_id = f"mcp-{uuid.uuid4().hex}"
        try:
            response = await asyncio.wait_for(
                self._connection.mcp_message(
                    server_id=self._server_id,
                    request_id=request_id,
                    method=method,
                    params=self._inner_params(params),
                    session_id=self._session_id,
                ),
                timeout=self._timeout,
            )
        except TimeoutError as error:
            raise McpError(-32603, "MCP-over-ACP request timed out") from error
        except RequestError as error:
            raise McpError(error.code, str(error), error.data) from error
        result = getattr(response, "result", None)
        if hasattr(response, "result"):
            if isinstance(result, dict):
                if result.get("resultType") == "input_required":
                    raise McpError(
                        -32603,
                        "MCP-over-ACP input_required results are not supported",
                    )
                return result
            if result is None:
                return {}
            return {"result": result}
        carrier_error = getattr(response, "error", None)
        if carrier_error is None:
            raise McpError(-32603, "Invalid MCP-over-ACP response carrier")
        raise McpError(
            int(getattr(carrier_error, "code", -32603)),
            str(getattr(carrier_error, "message", str(carrier_error))),
            getattr(carrier_error, "data", None),
        )

    async def send_notification(self, method: str, params: dict | None = None) -> None:
        """Accept only the legacy client handshake notification locally."""
        del params
        if method == "notifications/initialized":
            return
        log.debug("MCP-over-ACP ignored outbound notification: %s", method)

    async def close(self) -> None:
        """Mark the transport closed."""
        self._closed = True
