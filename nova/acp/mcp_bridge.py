"""Convert ACP client MCP server declarations to Nova MCP configs."""

from __future__ import annotations

import logging
from typing import Any

log = logging.getLogger(__name__)


def convert_mcp_servers(servers: list[Any] | None) -> dict[str, dict]:
    """Convert ACP MCP server entries into Nova MCP config dicts.

    Supported transports are stdio and streamable HTTP POST. SSE and
    ACP-managed servers are skipped with a warning because Nova's MCP client
    does not implement those transports.

    Args:
        servers: ACP MCP server models from a session request.

    Returns:
        Mapping of server name to Nova MCP config.
    """
    configs: dict[str, dict] = {}
    for server in servers or []:
        name = str(getattr(server, "name", "") or "").strip()
        if not name:
            log.warning("ACP MCP server entry has no name; skipping")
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
            if server_type == "sse":
                log.warning(
                    "ACP MCP server '%s' uses SSE transport, which Nova does not support; skipping",
                    name,
                )
                continue
            config = {"url": str(server.url)}
            header_items = getattr(server, "headers", None) or []
            headers = {
                str(item.name): str(item.value)
                for item in header_items
                if getattr(item, "name", "")
            }
            if headers:
                config["headers"] = headers
            configs[name] = config
            continue
        log.warning(
            "ACP MCP server '%s' uses an unsupported transport; skipping",
            name,
        )
    return configs
