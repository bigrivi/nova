"""Nova compatibility exports for portable MCP transports.

Owns the Nova side of header preparation: ``{env:}``/``{file:}`` secret
references resolve here, and so does OAuth -- a stored token is injected as
``Authorization`` and an expired one refreshed before the config reaches
novakit. Token values never reach a log line, only server names and states.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import aiohttp
from novakit.mcp.transport import (
    HttpTransport,
    McpError,
    McpTransport,
    StdioTransport,
)
from novakit.mcp.transport import (
    create_transport as _create_transport,
)

from nova.mcp.acp_transport import AcpMcpTransport, get_acp_connection
from nova.mcp.sse_transport import SseTransport
from nova.mcp.token_store import TokenRecord, get_token, is_valid, put_token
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


async def _post_token_request(
    url: str, form: dict[str, str], timeout: int = 30
) -> tuple[int, dict[str, Any]]:
    """POST one form-encoded OAuth token request; tests monkeypatch this.

    Args:
        url: The token endpoint.
        form: The form fields (grant parameters), sent url-encoded.
        timeout: Seconds to wait for the endpoint.

    Returns:
        ``(http_status, parsed_json)``; an unparsable or non-object body
        parses as ``{}``, which the caller treats as a failed refresh.
    """
    client_timeout = aiohttp.ClientTimeout(total=timeout)
    async with (
        aiohttp.ClientSession(timeout=client_timeout) as session,
        session.post(
            url, data=form, headers={"Accept": "application/json"}
        ) as response,
    ):
        try:
            payload = await response.json(content_type=None)
        except ValueError:
            payload = {}
        return response.status, payload if isinstance(payload, dict) else {}


#: One lock per server, keyed with the loop that minted it: a refresh rotates
#: the refresh token, so two concurrent refreshes racing would spend the same
#: grant twice and the loser would invalidate the winner's new token. The loop
#: tag matters because a lock minted on a closed loop (a test's, say) raises
#: when awaited on a new one; a mismatched entry is simply replaced.
_refresh_locks: dict[str, tuple[asyncio.AbstractEventLoop, asyncio.Lock]] = {}


def _refresh_lock(server_name: str) -> asyncio.Lock:
    """The refresh lock for *server_name* on the running loop."""
    loop = asyncio.get_running_loop()
    entry = _refresh_locks.get(server_name)
    if entry is None or entry[0] is not loop:
        lock = asyncio.Lock()
        _refresh_locks[server_name] = (loop, lock)
        return lock
    return entry[1]


def _oauth_block(config: dict[str, Any]) -> dict[str, Any]:
    """The config's ``oauth`` sub-dict, or ``{}`` when it has none."""
    oauth = config.get("oauth")
    return oauth if isinstance(oauth, dict) else {}


def _inject(headers: dict[str, str], record: TokenRecord) -> dict[str, str]:
    """*headers* plus the record's Authorization, replacing any existing one.

    The scheme word is the record's ``token_type`` verbatim ("Bearer" by
    default, "DPoP" when the issuer said so): the issuer chose the spelling,
    Nova only presents it.
    """
    injected = {
        key: value for key, value in headers.items() if key.lower() != "authorization"
    }
    injected["Authorization"] = f"{record.token_type or 'Bearer'} {record.access_token}"
    return injected


async def _refresh(
    server_name: str, config: dict[str, Any], record: TokenRecord
) -> TokenRecord | None:
    """Trade *record*'s refresh token for a new one, and store the result.

    The endpoint comes from the record first -- Phase 3 stores the issuer's
    discovered endpoint beside the token -- falling back to the server config,
    so either home alone is enough. The client secret resolves through the
    same ``{env:}``/``{file:}`` references as headers, then falls back to a
    secret stored with the record.

    Returns:
        The new record, or None (logged, server name and status only) when
        the refresh failed for any reason.
    """
    oauth = _oauth_block(config)
    endpoint = record.token_endpoint or str(oauth.get("token_endpoint") or "")
    if not endpoint or not record.refresh_token:
        log.warning(
            "MCP server '%s' token expired and cannot be refreshed", server_name
        )
        return None
    form: dict[str, str] = {
        "grant_type": "refresh_token",
        "refresh_token": record.refresh_token,
    }
    client_id = str(oauth.get("client_id") or "")
    if client_id:
        form["client_id"] = client_id
    secret = (
        _resolve_value(oauth.get("client_secret")) if oauth.get("client_secret") else ""
    )
    secret = secret or record.client_secret
    if secret:
        form["client_secret"] = secret
    try:
        status, payload = await _post_token_request(endpoint, form)
    except Exception as exc:  # a failed refresh is a state, not a crash
        log.warning(
            "MCP server '%s' token refresh failed: %s", server_name, type(exc).__name__
        )
        return None
    access_token = str(payload.get("access_token") or "")
    if status != 200 or not access_token:
        log.warning(
            "MCP server '%s' token refresh failed with HTTP %s", server_name, status
        )
        return None
    expires_at: int | None = record.expires_at
    expires_in = payload.get("expires_in")
    if isinstance(expires_in, (int, float)):
        expires_at = int(time.time() * 1000) + int(expires_in) * 1000
    refreshed = TokenRecord(
        access_token=access_token,
        refresh_token=str(payload.get("refresh_token") or record.refresh_token),
        expires_at=expires_at,
        token_type=str(payload.get("token_type") or record.token_type or "Bearer"),
        client_secret=secret or record.client_secret,
        token_endpoint=endpoint,
    )
    try:
        put_token(server_name, refreshed)
    except OSError:
        log.warning("MCP server '%s' refreshed token was not stored", server_name)
        return None
    return refreshed


async def resolved_headers(server_name: str, config: dict[str, Any]) -> dict[str, str]:
    """The config's headers with secrets resolved and a live token injected.

    Resolution matches what ``create_transport`` always did to ``headers``;
    on top of it, the server's stored token is presented when still valid,
    refreshed when expired and a refresh grant is available. No token, an
    empty server name, or a token that cannot be refreshed leaves the headers
    as resolved -- the connect then fails (or not) on its own merits, never on
    a token Nova chose to present stale.

    Args:
        server_name: The server whose token store entry applies; ``""``
            means no store lookup at all.
        config: The MCP server config, its ``headers`` resolved here.

    Returns:
        A new headers mapping; *config* is never mutated.
    """
    headers_raw = config.get("headers")
    headers = _resolve_mapping(headers_raw) if isinstance(headers_raw, dict) else {}
    if not server_name:
        return headers
    record = get_token(server_name)
    if record is None or not record.access_token:
        return headers
    if is_valid(record):
        return _inject(headers, record)
    if not record.refresh_token:
        log.warning(
            "MCP server '%s' token expired and cannot be refreshed", server_name
        )
        return headers
    async with _refresh_lock(server_name):
        # Re-read under the lock: a concurrent refresh may already have
        # stored a live token, and spending the old refresh grant again
        # would rotate it away from under that winner.
        current = get_token(server_name)
        if current is None or not current.access_token:
            return headers
        if is_valid(current):
            return _inject(headers, current)
        refreshed = await _refresh(server_name, config, current)
        return _inject(headers, refreshed) if refreshed else headers


def _resolve_config(
    config: dict[str, Any], headers: dict[str, str] | None = None
) -> dict[str, Any]:
    """The config with env/headers secret references resolved, input intact."""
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
    if "url" in config:
        if headers is not None:
            resolved["headers"] = headers
        elif isinstance(config.get("headers"), dict):
            resolved["headers"] = _resolve_mapping(config["headers"])
    return resolved


def _build_transport(config: dict[str, Any]) -> McpTransport:
    """Build the transport matching an explicit transport marker or URL shape."""
    if config.get("transport") == "acp":
        session_id = str(config.get("session_id") or "")
        connection = get_acp_connection(session_id)
        if connection is None:
            raise ValueError("ACP MCP server requires an active ACP connection")
        server_id = str(config.get("acp_server_id") or "")
        if not server_id:
            raise ValueError("ACP MCP server config requires 'acp_server_id'")
        return AcpMcpTransport(
            connection,
            server_id,
            session_id=session_id or None,
            timeout=int(config.get("timeout", 120)),
        )
    if config.get("transport") == "sse":
        if "url" not in config:
            raise ValueError("MCP SSE config requires 'url'")
        return SseTransport(
            url=str(config["url"]),
            headers=config.get("headers"),
            timeout=int(config.get("timeout", 120)),
        )
    return _create_transport(config)


def create_transport(config: dict[str, Any], server_name: str = "") -> McpTransport:
    """Create a transport, resolving whole-value secret references.

    Only stdio ``env`` and HTTP ``headers`` values are resolved; anything
    else passes through untouched, and the input mapping is never mutated.
    With a *server_name*, a still-valid stored token is also injected as
    ``Authorization`` -- the synchronous path cannot refresh an expired one
    (that needs a network call), so async callers use
    :func:`create_transport_async`, which the manager and the probe do.

    Args:
        config: The MCP server config.
        server_name: Whose stored token to inject; ``""`` injects nothing.

    Returns:
        The transport built from the resolved config.
    """
    resolved = _resolve_config(config)
    if server_name and "url" in config:
        record = get_token(server_name)
        if record is not None and record.access_token and is_valid(record):
            current = resolved.get("headers")
            base = dict(current) if isinstance(current, dict) else {}
            resolved["headers"] = _inject(base, record)
    return _build_transport(resolved)


async def create_transport_async(
    config: dict[str, Any], server_name: str = ""
) -> McpTransport:
    """Create a transport, refreshing an expired token first when needed.

    The async twin of :func:`create_transport`: identical resolution, plus
    :func:`resolved_headers` -- so an expired token with a refresh grant is
    traded in (once, under the per-server lock) before the connect, instead
    of presenting a dead token and letting the server's 401 say why.

    Args:
        config: The MCP server config.
        server_name: Whose stored token applies; ``""`` resolves headers only.

    Returns:
        The transport built from the resolved config.
    """
    headers = await resolved_headers(server_name, config) if "url" in config else None
    return _build_transport(_resolve_config(config, headers))


async def create_transport_for_call(
    config: dict[str, Any],
    server_name: str,
    extra_headers: Mapping[str, str] | None = None,
) -> McpTransport:
    """Create a transport for one call, merging *extra_headers* over the base.

    With no extra headers this delegates exactly to
    :func:`create_transport_async`. Otherwise the base headers come from
    :func:`resolved_headers` (static config headers resolved, stored token
    injected/refreshed as usual) and each extra header replaces any base
    header of the same name, case-insensitively; other base keys are kept.

    Args:
        config: The MCP server config.
        server_name: Whose stored token applies; ``""`` resolves headers only.
        extra_headers: Per-call headers to merge over the base ones.

    Returns:
        The transport built from the merged config.
    """
    if not extra_headers:
        return await create_transport_async(config, server_name)
    base = await resolved_headers(server_name, config)
    extra_lowers = {key.lower() for key in extra_headers}
    merged = {
        key: value for key, value in base.items() if key.lower() not in extra_lowers
    }
    merged.update(extra_headers)
    return _build_transport(_resolve_config(config, merged))


__all__ = [
    "AcpMcpTransport",
    "HttpTransport",
    "McpError",
    "McpTransport",
    "SseTransport",
    "StdioTransport",
    "create_transport",
    "create_transport_async",
    "create_transport_for_call",
    "resolved_headers",
]
