"""OAuth discovery and the PKCE authorization-code flow for remote MCP.

Discovery follows RFC 9728 (the ``WWW-Authenticate`` challenge on the MCP
endpoint points at protected-resource metadata, which names the authorization
server) with the RFC 8414 ``oauth-authorization-server`` well-known document
as the direct fallback. OpenID Connect discovery is deliberately not probed:
MCP requires OAuth 2.1, not OIDC, so ``openid-configuration`` would add a
look-alike document that many issuers publish without it being the MCP
authorization server.

The authorization-code dance itself is short-lived state: ``start`` mints a
PKCE verifier and a random ``state``, the browser goes to the issuer, and the
issuer redirects back to our callback with ``code`` + ``state``. Pending
entries live in memory for ten minutes; a restart loses them, which costs the
user one click on Auth again, never a token. Neither verifier, state, nor any
token value is ever logged.
"""

from __future__ import annotations

import base64
import hashlib
import logging
import re
import secrets
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlencode, urlsplit

import aiohttp

from nova.mcp.scopes import _is_secret_reference
from nova.mcp.token_store import TokenRecord
from nova.mcp.transport import _resolve_value

log = logging.getLogger(__name__)

PENDING_TTL_SECONDS = 600

_RESOURCE_METADATA = re.compile(r'resource_metadata="([^"]+)"')

#: One unauthenticated GET of a discovery document: ``(status, json, headers)``
#: with header names lower-cased. Tests monkeypatch this seam.
HttpGetJson = Callable[[str], Awaitable[tuple[int, dict[str, Any], dict[str, str]]]]
#: One form POST to a token endpoint: ``(status, json)``. Defaults to the
#: transport layer's poster, the same seam refresh already crosses.
HttpPostForm = Callable[[str, dict[str, str]], Awaitable[tuple[int, dict[str, Any]]]]


class OAuthDiscoveryError(RuntimeError):
    """No usable authorization/token endpoint could be found for a server."""


class OAuthExchangeError(RuntimeError):
    """The token endpoint answered without an access token."""


@dataclass(frozen=True)
class OAuthDiscovery:
    """The endpoints a server's authorization server advertises.

    ``resource_url`` is the MCP server URL when discovery arrived via
    protected-resource metadata (RFC 9728); the authorization request then
    carries it as the RFC 8707 ``resource`` parameter, which many MCP
    authorization servers require. Empty for a directly probed issuer.
    """

    authorization_endpoint: str = ""
    token_endpoint: str = ""
    registration_endpoint: str = ""
    scopes_supported: list[str] = field(default_factory=list)
    resource_url: str = ""


async def _http_get_json(
    url: str,
) -> tuple[int, dict[str, Any], dict[str, str]]:
    """GET *url* unauthenticated and parse JSON; tests monkeypatch this.

    Args:
        url: The document to fetch (a challenge, metadata, or well-known).

    Returns:
        ``(status, parsed_json, headers)`` with header names lower-cased; an
        unparsable or non-object body parses as ``{}``.
    """
    timeout = aiohttp.ClientTimeout(total=10)
    async with (
        aiohttp.ClientSession(timeout=timeout) as session,
        session.get(url, headers={"Accept": "application/json"}) as response,
    ):
        try:
            payload = await response.json(content_type=None)
        except ValueError:
            payload = {}
        headers = {
            str(key).lower(): str(value) for key, value in response.headers.items()
        }
        return response.status, payload if isinstance(payload, dict) else {}, headers


def _origin_of(url: str) -> str:
    """``scheme://host`` of *url* -- where a well-known document lives."""
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


async def _fetch_well_known(
    issuer: str, http_get: HttpGetJson
) -> dict[str, Any] | None:
    """The authorization-server metadata at *issuer*, or None when absent."""
    try:
        status, payload, _headers = await http_get(
            f"{issuer.rstrip('/')}/.well-known/oauth-authorization-server"
        )
    except Exception as exc:  # a dead host is a discovery miss, not a crash
        log.warning("OAuth well-known lookup failed: %s", type(exc).__name__)
        return None
    if status != 200 or not payload:
        return None
    return payload


def _endpoints_of(metadata: dict[str, Any]) -> OAuthDiscovery:
    """The endpoints one metadata document names, ignoring anything else."""
    scopes = metadata.get("scopes_supported")
    return OAuthDiscovery(
        authorization_endpoint=str(metadata.get("authorization_endpoint") or ""),
        token_endpoint=str(metadata.get("token_endpoint") or ""),
        registration_endpoint=str(metadata.get("registration_endpoint") or ""),
        scopes_supported=([str(s) for s in scopes] if isinstance(scopes, list) else []),
    )


async def discover(
    server_url: str,
    config_oauth: dict[str, Any],
    http_get: HttpGetJson | None = None,
) -> OAuthDiscovery:
    """Find a server's authorization endpoints, config first, then the wire.

    Explicitly configured endpoints win and are never re-probed: when the
    config already names both, no request is made at all. Otherwise the probe
    order is (a) the ``WWW-Authenticate`` challenge on *server_url* itself,
    (d) the protected-resource metadata it points at, whose first
    ``authorization_servers`` entry is then asked for its well-known document,
    and (b) that well-known document on *server_url*'s own origin. Only the
    missing pieces are filled from whichever probe answers.

    Args:
        server_url: The configured MCP endpoint URL.
        config_oauth: The server's ``oauth`` config block (may be empty).
        http_get: The GET seam; tests inject a fake.

    Returns:
        The merged discovery: config values where set, probed ones elsewhere.

    Raises:
        OAuthDiscoveryError: When neither config nor probes yield both the
            authorization and token endpoints.
    """
    # Resolved at call time so tests can monkeypatch the module seam.
    get_json = http_get if http_get is not None else _http_get_json
    configured = _endpoints_of(config_oauth)
    discovered = OAuthDiscovery()
    if not (configured.authorization_endpoint and configured.token_endpoint):
        metadata: dict[str, Any] | None = None
        issuer = ""
        resource_url = ""
        try:
            kind, payload, headers = await get_json(server_url)
            del kind, payload
            match = _RESOURCE_METADATA.search(headers.get("www-authenticate", ""))
        except Exception as exc:  # a dead host is a discovery miss, not a crash
            log.warning("OAuth challenge lookup failed: %s", type(exc).__name__)
            match = None
        if match is not None:
            try:
                status, resource_meta, _headers = await get_json(match.group(1))
            except Exception as exc:
                log.warning(
                    "OAuth resource metadata lookup failed: %s", type(exc).__name__
                )
                resource_meta, status = {}, 0
            servers = (
                resource_meta.get("authorization_servers") if status == 200 else None
            )
            if isinstance(servers, list) and servers:
                issuer = str(servers[0] or "")
                resource_url = server_url
        if issuer:
            metadata = await _fetch_well_known(issuer, get_json)
        if metadata is None:
            metadata = await _fetch_well_known(_origin_of(server_url), get_json)
            resource_url = ""
        if metadata is not None:
            found = _endpoints_of(metadata)
            discovered = OAuthDiscovery(
                authorization_endpoint=found.authorization_endpoint,
                token_endpoint=found.token_endpoint,
                registration_endpoint=found.registration_endpoint,
                scopes_supported=found.scopes_supported,
                resource_url=resource_url,
            )

    merged = OAuthDiscovery(
        authorization_endpoint=(
            configured.authorization_endpoint or discovered.authorization_endpoint
        ),
        token_endpoint=configured.token_endpoint or discovered.token_endpoint,
        registration_endpoint=(
            configured.registration_endpoint or discovered.registration_endpoint
        ),
        scopes_supported=configured.scopes_supported or discovered.scopes_supported,
        resource_url=discovered.resource_url,
    )
    if not (merged.authorization_endpoint and merged.token_endpoint):
        raise OAuthDiscoveryError(
            f"Could not discover OAuth endpoints for {server_url}. "
            "Set oauth.authorization_endpoint and oauth.token_endpoint in the "
            "MCP server configuration, or check the server URL."
        )
    return merged


# ── PKCE pending state ────────────────────────────────────────────────


@dataclass
class PendingAuth:
    """One authorization attempt awaiting its browser redirect back.

    ``client_secret`` is the *configured* value (usually an ``{env:}`` /
    ``{file:}`` reference); it is resolved only at exchange time and only a
    resolved reference is persisted beside the token it helped mint.
    """

    server_name: str
    verifier: str
    client_id: str
    token_endpoint: str
    redirect_uri: str
    created_at: float
    scopes: list[str] = field(default_factory=list)
    client_secret: str = ""


_pending: dict[str, PendingAuth] = {}


def _prune_pending(now: float | None = None) -> None:
    """Drop attempts older than the TTL; called before every pending access."""
    cutoff = (time.time() if now is None else now) - PENDING_TTL_SECONDS
    expired = [state for state, entry in _pending.items() if entry.created_at < cutoff]
    for state in expired:
        del _pending[state]


def create_pending(
    server_name: str,
    *,
    client_id: str,
    client_secret: str,
    token_endpoint: str,
    redirect_uri: str,
    scopes: list[str],
) -> tuple[str, PendingAuth]:
    """Mint a PKCE verifier and state, stash the attempt, return both.

    Args:
        server_name: The MCP server being authorized.
        client_id: The OAuth client id from config.
        client_secret: The configured secret (a reference, usually).
        token_endpoint: Where the code will be exchanged.
        redirect_uri: Our callback URL, sent to the issuer and echoed back.
        scopes: The scopes to request (config's, else discovery's).

    Returns:
        ``(state, pending)``; the state goes to the issuer, the pending stays.
    """
    _prune_pending()
    verifier = secrets.token_urlsafe(64)[:96]
    state = secrets.token_urlsafe(32)
    pending = PendingAuth(
        server_name=server_name,
        verifier=verifier,
        client_id=client_id,
        token_endpoint=token_endpoint,
        redirect_uri=redirect_uri,
        created_at=time.time(),
        scopes=list(scopes),
        client_secret=client_secret,
    )
    _pending[state] = pending
    return state, pending


def take_pending(state: str) -> PendingAuth | None:
    """Pop the attempt for *state* (one-shot), or None when unknown/expired."""
    _prune_pending()
    return _pending.pop(state, None)


def _code_challenge(verifier: str) -> str:
    """The S256 challenge for *verifier*: base64url of its SHA-256, unpadded."""
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def build_authorization_url(
    discovery: OAuthDiscovery, pending: PendingAuth, state: str
) -> str:
    """The issuer URL the browser is sent to, PKCE and state included.

    Scopes come from the pending attempt (config's, else discovery's) and are
    omitted entirely when neither named any. When discovery arrived via
    protected-resource metadata the MCP server URL rides along as the RFC 8707
    ``resource`` parameter.

    Args:
        discovery: The authorization server's endpoints.
        pending: The stashed attempt carrying verifier and client id.
        state: The random state minted alongside *pending*.
    """
    params: dict[str, str] = {
        "response_type": "code",
        "client_id": pending.client_id,
        "redirect_uri": pending.redirect_uri,
        "code_challenge": _code_challenge(pending.verifier),
        "code_challenge_method": "S256",
        "state": state,
    }
    scopes = pending.scopes or discovery.scopes_supported
    if scopes:
        params["scope"] = " ".join(scopes)
    if discovery.resource_url:
        params["resource"] = discovery.resource_url
    return f"{discovery.authorization_endpoint}?{urlencode(params)}"


async def exchange_code(
    pending: PendingAuth,
    code: str,
    http_post: HttpPostForm | None = None,
) -> TokenRecord:
    """Trade an authorization *code* for tokens at the pending endpoint.

    A response without ``access_token`` is a failure however it reads
    otherwise: storing it would present an empty bearer on the next connect.

    Args:
        pending: The attempt this code answers.
        code: The authorization code from the issuer's redirect.
        http_post: The POST seam; defaults to the transport layer's poster.

    Returns:
        The token record to store for ``pending.server_name``.

    Raises:
        OAuthExchangeError: When the endpoint answers without an access token.
    """
    form: dict[str, str] = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": pending.redirect_uri,
        "client_id": pending.client_id,
        "code_verifier": pending.verifier,
    }
    resolved_secret = (
        _resolve_value(pending.client_secret) if pending.client_secret else ""
    )
    if resolved_secret:
        form["client_secret"] = resolved_secret
    # Resolved at call time so tests can monkeypatch transport's seam.
    if http_post is None:
        from nova.mcp.transport import _post_token_request

        http_post = _post_token_request
    post = http_post
    try:
        status, payload = await post(pending.token_endpoint, form)
    except Exception as exc:
        raise OAuthExchangeError(
            f"Token exchange for '{pending.server_name}' failed ({type(exc).__name__})."
        ) from exc
    access_token = str(payload.get("access_token") or "")
    if status != 200 or not access_token:
        raise OAuthExchangeError(
            f"Token exchange for '{pending.server_name}' failed with "
            f"HTTP {status}: the issuer returned no access token."
        )
    expires_at: int | None = None
    expires_in = payload.get("expires_in")
    if isinstance(expires_in, (int, float)):
        expires_at = int(time.time() * 1000) + int(expires_in) * 1000
    return TokenRecord(
        access_token=access_token,
        refresh_token=str(payload.get("refresh_token") or ""),
        expires_at=expires_at,
        token_type=str(payload.get("token_type") or "Bearer"),
        # Only a resolved reference is persisted: a literal secret in a config
        # file was already Nova's to read at connect time, but a token record
        # must not become a second home for a credential nobody referenced.
        client_secret=(
            resolved_secret if _is_secret_reference(pending.client_secret) else ""
        ),
        token_endpoint=pending.token_endpoint,
    )
