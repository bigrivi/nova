"""Session-scoped MCP servers supplied by an ACP client."""

from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import dataclass

from nova.mcp.manager import MCPManager


@dataclass
class _SessionMCP:
    configs: dict[str, dict]
    manager: MCPManager


_sessions: dict[str, _SessionMCP] = {}


def session_mcp_configs(session_id: str) -> dict[str, dict] | None:
    """Return the MCP server configs registered for one session."""
    entry = _sessions.get(session_id)
    return dict(entry.configs) if entry is not None else None


def session_mcp_fingerprint(session_id: str) -> str:
    """Return a stable fingerprint for a session's MCP server configs."""
    entry = _sessions.get(session_id)
    if entry is None:
        return ""
    payload = json.dumps(entry.configs, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def get_session_mcp_manager(session_id: str) -> MCPManager | None:
    """Return the MCP manager owned by one session, if any."""
    entry = _sessions.get(session_id)
    return entry.manager if entry is not None else None


async def replace_session_mcp_servers(
    session_id: str,
    configs: dict[str, dict] | None,
) -> None:
    """Replace a session's MCP servers and close the previous manager."""
    old = _sessions.pop(session_id, None)
    if old is not None:
        await old.manager.shutdown()
    if configs:
        copied = copy.deepcopy(configs)
        _sessions[session_id] = _SessionMCP(
            configs=copied,
            manager=MCPManager(server_configs=copied),
        )
    if old is not None or configs:
        _invalidate_registry_cache()


async def remove_session_mcp_servers(session_id: str) -> None:
    """Shut down and forget a session's MCP servers."""
    old = _sessions.pop(session_id, None)
    if old is not None:
        await old.manager.shutdown()
        _invalidate_registry_cache()


async def shutdown_session_mcp_servers() -> None:
    """Shut down every session-scoped MCP manager."""
    entries = list(_sessions.values())
    _sessions.clear()
    for entry in entries:
        await entry.manager.shutdown()
    if entries:
        _invalidate_registry_cache()


def _invalidate_registry_cache() -> None:
    from nova.app import runtime

    runtime.clear_tool_registry_cache()
