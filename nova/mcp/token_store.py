"""OAuth token storage for MCP servers, kept apart from server config.

Tokens land in ``<nova_home>/mcp-tokens.json``: a server config says how to
reach a server, the store says which token currently answers it, and the two
split so a refreshed token -- which rotates often -- never rewrites the user's
config file. The file holds bearer tokens, so it is written 0600 through the
same atomic writer the config uses.

Reads fail open, writes do not. A missing or malformed store reads as empty --
a broken token file must not stop Nova starting, only cost the server its
token -- while a failed write raises OSError for the caller to handle, because
silently dropping the token a refresh just minted would repeat the refresh on
every connect. Token values never appear in a log line: only the server name
and its state do.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from nova.settings import nova_home
from nova.settings.storage import _write_json

log = logging.getLogger(__name__)

TOKENS_NAME = "mcp-tokens.json"

#: A token this close to expiry counts as expired: a connect that starts now
#: and authenticates a beat later must not present a token that dies mid-flight.
EXPIRY_BUFFER_MS = 60_000


def tokens_path() -> Path:
    """The token store file: ``<nova_home>/mcp-tokens.json``.

    Returns:
        The path every function here reads and writes.
    """
    return nova_home() / TOKENS_NAME


@dataclass(frozen=True)
class TokenRecord:
    """One server's stored OAuth tokens.

    ``expires_at`` is epoch milliseconds, or None when the issuer gave no
    lifetime -- such a token counts as valid until a server rejects it.
    ``client_secret`` and ``token_endpoint`` are the values Phase 3 records
    alongside the tokens; storing them here lets a refresh answer even when
    the server config no longer carries them.
    """

    access_token: str = ""
    refresh_token: str = ""
    expires_at: int | None = None
    token_type: str = "Bearer"
    client_secret: str = ""
    token_endpoint: str = ""

    def to_payload(self) -> dict[str, Any]:
        """The JSON object stored under this server's name.

        Empty optional fields are omitted rather than written as blanks, so the
        file only ever says what is actually stored.

        Returns:
            The payload for ``mcp-tokens.json``.
        """
        payload: dict[str, Any] = {"access_token": self.access_token}
        if self.refresh_token:
            payload["refresh_token"] = self.refresh_token
        if self.expires_at is not None:
            payload["expires_at"] = self.expires_at
        if self.token_type:
            payload["token_type"] = self.token_type
        if self.client_secret:
            payload["client_secret"] = self.client_secret
        if self.token_endpoint:
            payload["token_endpoint"] = self.token_endpoint
        return payload


def _now_ms() -> int:
    """Current time as epoch milliseconds, the unit ``expires_at`` uses."""
    return int(time.time() * 1000)


def is_valid(record: TokenRecord, now_ms: int | None = None) -> bool:
    """Whether *record* can still be presented, buffer included.

    A token with no ``expires_at`` counts as valid: nothing said it dies, and
    the server rejecting it is the only evidence against it.

    Args:
        record: The stored token to judge.
        now_ms: Epoch milliseconds to judge against; defaults to now.

    Returns:
        True when ``expires_at`` is unset or more than the buffer away.
    """
    if record.expires_at is None:
        return True
    return record.expires_at > (now_ms if now_ms is not None else _now_ms()) + (
        EXPIRY_BUFFER_MS
    )


def _record_from_payload(payload: dict[str, Any]) -> TokenRecord:
    """One record, coercing whatever a hand-edited store file may hold."""
    expires_raw = payload.get("expires_at")
    expires_at: int | None = None
    if expires_raw is not None:
        try:
            expires_at = int(expires_raw)
        except (TypeError, ValueError):
            expires_at = None
    return TokenRecord(
        access_token=str(payload.get("access_token") or ""),
        refresh_token=str(payload.get("refresh_token") or ""),
        expires_at=expires_at,
        token_type=str(payload.get("token_type") or "Bearer"),
        client_secret=str(payload.get("client_secret") or ""),
        token_endpoint=str(payload.get("token_endpoint") or ""),
    )


def load_tokens() -> dict[str, TokenRecord]:
    """Every stored token by server name, failing open on a broken file.

    A missing file is simply "no tokens yet"; a malformed one is logged and
    read as empty, so a corrupt store degrades to unauthenticated connects
    rather than a startup failure.

    Returns:
        ``{server_name: TokenRecord}`` for the usable entries.
    """
    path = tokens_path()
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return {}
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        log.warning("ignoring MCP tokens at %s: invalid JSON: %s", path, exc)
        return {}
    if not isinstance(payload, dict):
        log.warning("ignoring MCP tokens at %s: not a JSON object", path)
        return {}
    tokens: dict[str, TokenRecord] = {}
    for name, entry in payload.items():
        if not isinstance(entry, dict):
            log.warning("ignoring MCP token for %r: entry must be an object", name)
            continue
        tokens[str(name)] = _record_from_payload(entry)
    return tokens


def _write_tokens(tokens: dict[str, TokenRecord]) -> None:
    """Replace the store file atomically, keeping it 0600.

    Raises:
        OSError: When the write or the rename fails; the caller decides what a
            lost token write means, this function never hides it.
    """
    _write_json(tokens_path(), {name: rec.to_payload() for name, rec in tokens.items()})


def get_token(server: str) -> TokenRecord | None:
    """The stored token for *server*, or None when there is none.

    Args:
        server: The MCP server name, its key in the store.

    Returns:
        The record, or None if the server has no entry.
    """
    return load_tokens().get(server)


def put_token(server: str, record: TokenRecord) -> None:
    """Store *record* for *server*, replacing any previous entry.

    Args:
        server: The MCP server name, its key in the store.
        record: The token to keep.

    Raises:
        OSError: When the store cannot be written.
    """
    tokens = load_tokens()
    tokens[server] = record
    _write_tokens(tokens)


def delete_token(server: str) -> bool:
    """Remove *server*'s token. Idempotent: a missing entry is not an error.

    Args:
        server: The MCP server name, its key in the store.

    Returns:
        True when an entry was removed, False when there was none.

    Raises:
        OSError: When removing an existing entry cannot be written.
    """
    tokens = load_tokens()
    if server not in tokens:
        return False
    del tokens[server]
    _write_tokens(tokens)
    return True


def token_status(server: str, now_ms: int | None = None) -> dict[str, Any]:
    """One server's token state for display: none, valid, or expired.

    "Valid" includes the safety buffer -- a token inside it already reads as
    expired, because presenting it is how a connect ends up half-authenticated.
    A token with no ``expires_at`` reads as valid until a server rejects it.

    Args:
        server: The MCP server name, its key in the store.
        now_ms: Epoch milliseconds to judge against; defaults to now.

    Returns:
        ``{"state": ..., "expires_at": epoch_ms_or_None}``.
    """
    record = get_token(server)
    if record is None:
        return {"state": "none", "expires_at": None}
    state = "valid" if is_valid(record, now_ms) else "expired"
    return {"state": state, "expires_at": record.expires_at}
