"""Deployment-supplied per-call HTTP headers for MCP servers.

A deployment may install a provider that contributes extra headers for an
individual tool call. The caller merges them over the server's configured
headers for that call only; nothing is persisted here.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol, runtime_checkable


class McpHeaderError(RuntimeError):
    """Raised when usable headers cannot be produced for a call.

    The message is shown to the model as the tool call's failure content.
    """


@runtime_checkable
class McpHeaderProvider(Protocol):
    """Supplies extra HTTP headers for one MCP tool call."""

    async def headers_for(
        self, server_name: str, config: Mapping[str, Any]
    ) -> Mapping[str, str] | None:
        """Return extra headers to merge into this call's HTTP headers.

        Args:
            server_name: The MCP server being called.
            config: That server's configuration mapping.

        Returns:
            Extra headers, or ``None``/``{}`` for no override.

        Raises:
            McpHeaderError: When usable headers cannot be produced.
        """
        ...


_provider: McpHeaderProvider | None = None


def set_header_provider(provider: McpHeaderProvider | None) -> None:
    """Install the per-call header provider, or ``None`` to clear it.

    Args:
        provider: Provider to use for subsequent MCP tool calls.
    """
    global _provider
    _provider = provider


def get_header_provider() -> McpHeaderProvider | None:
    """Return the installed per-call header provider, if any."""
    return _provider


__all__ = [
    "McpHeaderError",
    "McpHeaderProvider",
    "get_header_provider",
    "set_header_provider",
]
