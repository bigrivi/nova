"""Nova compatibility exports for portable MCP transports."""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

from novakit.mcp.transport import (
    HttpTransport,
    McpError,
    McpTransport,
    StdioTransport,
)
from novakit.mcp.transport import (
    create_transport as _create_transport,
)

from nova.settings import get_settings, nova_home, resolve_secret

log = logging.getLogger(__name__)

_FILE_REFERENCE = re.compile(r"^\{file:(.+)\}$")


def _read_secret_file(raw_path: str) -> str:
    """Read a ``{file:path}`` secret reference.

    Args:
        raw_path: The path text inside the braces, before expansion.

    Returns:
        The stripped file content, or ``""`` when the file is missing.

    Raises:
        ValueError: When the path exists but cannot be read as UTF-8 text.
    """
    candidate = Path(raw_path.strip()).expanduser()
    if not candidate.is_absolute():
        settings = get_settings()
        base = (
            settings.config_path.parent
            if settings.config_path is not None
            else nova_home()
        )
        candidate = base / candidate
    try:
        return candidate.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        log.warning("MCP secret file not found: %s", candidate)
        return ""
    except UnicodeError:
        raise ValueError(f"MCP secret file is not valid UTF-8: {candidate}") from None
    except OSError:
        raise ValueError(f"MCP secret file read failed: {candidate}") from None


def _resolve_value(value: object) -> str:
    """Resolve one secret mapping value.

    Args:
        value: The configured value; only a whole-value ``{env:NAME}`` or
            ``{file:path}`` reference is expanded.

    Returns:
        The resolved string.
    """
    text = str(value or "")
    match = _FILE_REFERENCE.match(text.strip())
    if match is None:
        return resolve_secret(value)
    return _read_secret_file(match.group(1))


def _resolve_mapping(mapping: dict[str, Any]) -> dict[str, str]:
    """Resolve every value of a secret mapping without mutating it.

    Args:
        mapping: The configured ``env`` or ``headers`` mapping.

    Returns:
        A new mapping with all references resolved.
    """
    return {str(key): _resolve_value(item) for key, item in mapping.items()}


def create_transport(config: dict[str, Any]) -> McpTransport:
    """Create a transport, resolving whole-value secret references.

    Only stdio ``env`` and HTTP ``headers`` values are resolved; anything
    else passes through untouched, and the input mapping is never mutated.

    Args:
        config: The MCP server config.

    Returns:
        The transport built from the resolved config.
    """
    resolved = dict(config)
    env = config.get("env")
    if "command" in config and isinstance(env, dict):
        resolved["env"] = _resolve_mapping(env)
    if (
        "command" in config
        and "inherit_env" not in resolved
        and "env_allow" not in resolved
    ):
        # Preserve Nova's historical behavior across the novakit 0.2
        # env-policy flip: Nova servers ran with the full parent environment
        # plus their per-server env on top. Pinned explicitly unless the
        # server opts out with its own inherit_env/env_allow; the explicit
        # env dict still overrides on top, so the two never double-write.
        resolved["inherit_env"] = True
    headers = config.get("headers")
    if "url" in config and isinstance(headers, dict):
        resolved["headers"] = _resolve_mapping(headers)
    return _create_transport(resolved)


__all__ = [
    "HttpTransport",
    "McpError",
    "McpTransport",
    "StdioTransport",
    "create_transport",
]
