"""Explicit placeholders for ACP Agent methods Nova does not implement."""

from __future__ import annotations

from typing import Any

from acp import RequestError

from nova.acp.base import AcpAgentBase


class UnsupportedMixin(AcpAgentBase):
    """Declare unimplemented Agent protocol methods and fail explicitly."""

    async def ext_method(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        """Report that unknown ACP extension requests are not implemented."""
        del params
        raise RequestError.method_not_found(f"_{method}")

    async def ext_notification(self, method: str, params: dict[str, Any]) -> None:
        """Ignore unknown ACP extension notifications."""
        del method, params
