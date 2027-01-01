"""Explicit placeholders for ACP Agent methods Nova does not implement."""

from __future__ import annotations

from typing import Any

from acp import RequestError
from acp.schema import AuthenticateResponse, LogoutResponse

from nova.acp.base import AcpAgentBase


class UnsupportedMixin(AcpAgentBase):
    """Declare unimplemented Agent protocol methods and fail explicitly."""

    async def authenticate(
        self, method_id: str, **kwargs: Any
    ) -> AuthenticateResponse | None:
        """Report that Nova does not expose ACP authentication methods."""
        del method_id, kwargs
        raise RequestError.method_not_found("authenticate")

    async def logout(self, **kwargs: Any) -> LogoutResponse:
        """Report that ACP logout is not implemented."""
        del kwargs
        raise RequestError.method_not_found("logout")

    async def notify_mcp(
        self,
        server_id: str,
        request_id: str,
        method: str,
        params: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        """Ignore unsupported MCP-over-ACP notifications."""
        del server_id, request_id, method, params, kwargs

    async def ext_method(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        """Report that unknown ACP extension requests are not implemented."""
        del params
        raise RequestError.method_not_found(f"_{method}")

    async def ext_notification(self, method: str, params: dict[str, Any]) -> None:
        """Ignore unknown ACP extension notifications."""
        del method, params
