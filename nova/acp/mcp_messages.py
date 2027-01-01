"""Inbound MCP-over-ACP notification handling."""

from __future__ import annotations

import logging
from typing import Any

from nova.acp.base import AcpAgentBase

log = logging.getLogger(__name__)


class AcpMcpMixin(AcpAgentBase):
    """Accept request-scoped MCP-over-ACP notifications from the client."""

    async def notify_mcp(
        self,
        server_id: str,
        request_id: str,
        method: str,
        params: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        """Record an inbound notification without dispatching it elsewhere."""
        del params, kwargs
        log.debug(
            "ACP MCP notification server=%s request=%s method=%s",
            server_id,
            request_id,
            method,
        )
