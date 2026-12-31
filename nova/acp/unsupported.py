"""Explicit placeholders for ACP Agent methods Nova does not implement."""

from __future__ import annotations

from typing import Any

from acp import RequestError
from acp.schema import (
    ArchiveSessionResponse,
    AuthenticateResponse,
    DisableProviderResponse,
    ListProvidersResponse,
    LogoutResponse,
    QuotaStatusResponse,
    SessionStatusResponse,
    SetProviderResponse,
    UnarchiveSessionResponse,
)

from nova.acp.base import AcpAgentBase


class UnsupportedMixin(AcpAgentBase):
    """Declare unimplemented Agent protocol methods and fail explicitly."""

    async def authenticate(
        self, method_id: str, **kwargs: Any
    ) -> AuthenticateResponse | None:
        """Report that Nova does not expose ACP authentication methods."""
        del method_id, kwargs
        raise RequestError.method_not_found("authenticate")

    async def archive_session(
        self, session_id: str, **kwargs: Any
    ) -> ArchiveSessionResponse:
        """Report that session archiving is not implemented."""
        del session_id, kwargs
        raise RequestError.method_not_found("session/archive")

    async def unarchive_session(
        self, session_id: str, **kwargs: Any
    ) -> UnarchiveSessionResponse:
        """Report that session unarchiving is not implemented."""
        del session_id, kwargs
        raise RequestError.method_not_found("session/unarchive")

    async def session_status(
        self, session_id: str, **kwargs: Any
    ) -> SessionStatusResponse:
        """Report that session status reporting is not implemented."""
        del session_id, kwargs
        raise RequestError.method_not_found("session/status")

    async def quota_status(self, **kwargs: Any) -> QuotaStatusResponse:
        """Report that quota status reporting is not implemented."""
        del kwargs
        raise RequestError.method_not_found("quota/status")

    async def list_providers(self, **kwargs: Any) -> ListProvidersResponse:
        """Report that ACP provider listing is not implemented."""
        del kwargs
        raise RequestError.method_not_found("providers/list")

    async def set_provider(
        self,
        provider_id: str,
        api_type: str,
        base_url: str,
        headers: dict[str, str] | None = None,
        **kwargs: Any,
    ) -> SetProviderResponse:
        """Report that ACP provider configuration is not implemented."""
        del provider_id, api_type, base_url, headers, kwargs
        raise RequestError.method_not_found("providers/set")

    async def disable_provider(
        self, provider_id: str, **kwargs: Any
    ) -> DisableProviderResponse:
        """Report that ACP provider disabling is not implemented."""
        del provider_id, kwargs
        raise RequestError.method_not_found("providers/disable")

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
