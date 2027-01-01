"""Convert ACP client MCP server declarations to Nova MCP configs."""

from __future__ import annotations

import logging
from typing import Any

log = logging.getLogger(__name__)


def convert_mcp_servers(
    servers: list[Any] | None, session_id: str | None = None
) -> dict[str, dict]:
    """Convert ACP MCP server entries into Nova MCP config dicts.

    Supported transports are stdio, streamable HTTP POST, SSE and
    ACP-managed servers.

    Args:
        servers: ACP MCP server models from a session request.
        session_id: Active ACP session ID attached to ACP-managed servers.

    Returns:
        Mapping of server name to Nova MCP config.
    """
    configs: dict[str, dict] = {}
    for server in servers or []:
        name = str(getattr(server, "name", "") or "").strip()
        if not name:
            log.warning("ACP MCP server entry has no name; skipping")
            continue
        if hasattr(server, "server_id"):
            managed_config: dict[str, Any] = {
                "transport": "acp",
                "acp_server_id": str(server.server_id),
            }
            if session_id:
                managed_config["session_id"] = session_id
            configs[name] = managed_config
            continue
        if hasattr(server, "command"):
            config: dict[str, Any] = {
                "command": str(server.command),
                "args": [str(item) for item in (getattr(server, "args", None) or [])],
            }
            env_items = getattr(server, "env", None) or []
            env = {
                str(item.name): str(item.value)
                for item in env_items
                if getattr(item, "name", "")
            }
            if env:
                config["env"] = env
            configs[name] = config
            continue
        if hasattr(server, "url"):
            server_type = str(getattr(server, "type", "http") or "http")
            remote_config: dict[str, Any] = {"url": str(server.url)}
            if server_type == "sse":
                remote_config["transport"] = "sse"
            header_items = getattr(server, "headers", None) or []
            headers = {
                str(item.name): str(item.value)
                for item in header_items
                if getattr(item, "name", "")
            }
            if headers:
                remote_config["headers"] = headers
            configs[name] = remote_config
            continue
        log.warning(
            "ACP MCP server '%s' uses an unsupported transport; skipping",
            name,
        )
    return configs
