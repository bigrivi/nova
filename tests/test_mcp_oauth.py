"""MCP OAuth Phase 3: discovery, PKCE pending state, start/callback routes.

HTTP is faked at the two seams the flow crosses -- ``_http_get_json`` for
discovery documents and transport's ``_post_token_request`` for the code
exchange -- so no test reaches the network. The store lives under the tmp
``NOVA_HOME`` the conftest installs.
"""

from __future__ import annotations

import base64
import hashlib
import json
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest

from nova.mcp import oauth as oauth_module
from nova.mcp import transport as transport_module
from nova.mcp.oauth import (
    OAuthDiscovery,
    OAuthDiscoveryError,
    OAuthExchangeError,
    PendingAuth,
    _code_challenge,
    _prune_pending,
    build_authorization_url,
    create_pending,
    discover,
    exchange_code,
    take_pending,
)
from nova.mcp.oauth import (
    _pending as _PENDING_STORE,
)
from nova.mcp.token_store import get_token

SERVER_URL = "https://example.com/mcp"
WELL_KNOWN = {
    "authorization_endpoint": "https://issuer.example/authorize",
    "token_endpoint": "https://issuer.example/token",
    "registration_endpoint": "https://issuer.example/register",
    "scopes_supported": ["read", "write"],
}


def _make_pending(**overrides: Any) -> PendingAuth:
    base: dict[str, Any] = {
        "server_name": "srv",
        "verifier": "test-verifier",
        "client_id": "cid",
        "token_endpoint": "https://issuer.example/token",
        "redirect_uri": "http://localhost:8000/api/config/mcp/auth/callback",
        "created_at": time.time(),
        "scopes": ["read"],
        "client_secret": "",
    }
    base.update(overrides)
    return PendingAuth(**base)


# ── discovery ─────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_discover_config_complete_makes_no_request() -> None:
    calls: list[str] = []

    async def fake_get(url: str):
        calls.append(url)
        return 404, {}, {}

    found = await discover(
        SERVER_URL,
        {
            "authorization_endpoint": "https://cfg.example/authorize",
            "token_endpoint": "https://cfg.example/token",
        },
        http_get=fake_get,
    )
    assert calls == []
    assert found.authorization_endpoint == "https://cfg.example/authorize"
    assert found.token_endpoint == "https://cfg.example/token"


@pytest.mark.asyncio
async def test_discover_via_www_authenticate_resource_metadata() -> None:
    async def fake_get(url: str):
        if url == SERVER_URL:
            return (
                401,
                {},
                {
                    "www-authenticate": (
                        'Bearer resource_metadata="https://example.com/meta"'
                    )
                },
            )
        if url == "https://example.com/meta":
            return 200, {"authorization_servers": ["https://issuer.example"]}, {}
        if url == "https://issuer.example/.well-known/oauth-authorization-server":
            return 200, dict(WELL_KNOWN), {}
        return 404, {}, {}

    found = await discover(SERVER_URL, {}, http_get=fake_get)
    assert found.authorization_endpoint == WELL_KNOWN["authorization_endpoint"]
    assert found.token_endpoint == WELL_KNOWN["token_endpoint"]
    assert found.registration_endpoint == WELL_KNOWN["registration_endpoint"]
    assert found.scopes_supported == ["read", "write"]
    assert found.resource_url == SERVER_URL


@pytest.mark.asyncio
async def test_discover_via_well_known_on_origin() -> None:
    async def fake_get(url: str):
        if url == "https://example.com/.well-known/oauth-authorization-server":
            return 200, dict(WELL_KNOWN), {}
        return 401, {}, {}

    found = await discover(SERVER_URL, {}, http_get=fake_get)
    assert found.authorization_endpoint == WELL_KNOWN["authorization_endpoint"]
    assert found.resource_url == ""


@pytest.mark.asyncio
async def test_discover_partial_config_only_probes_missing() -> None:
    seen: list[str] = []

    async def fake_get(url: str):
        seen.append(url)
        if url.endswith("/.well-known/oauth-authorization-server"):
            return 200, dict(WELL_KNOWN), {}
        return 401, {}, {}

    found = await discover(
        SERVER_URL,
        {"token_endpoint": "https://cfg.example/token"},
        http_get=fake_get,
    )
    # The configured token endpoint wins; only the authorization one is probed.
    assert found.token_endpoint == "https://cfg.example/token"
    assert found.authorization_endpoint == WELL_KNOWN["authorization_endpoint"]


@pytest.mark.asyncio
async def test_discover_all_paths_fail_raises_readable_error() -> None:
    async def fake_get(url: str):
        return 404, {}, {}

    with pytest.raises(OAuthDiscoveryError, match="authorization_endpoint"):
        await discover(SERVER_URL, {}, http_get=fake_get)


# ── PKCE / pending ────────────────────────────────────────────────────


def test_code_challenge_is_s256_of_verifier() -> None:
    verifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
    # RFC 7636 appendix B vector.
    assert _code_challenge(verifier) == "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"


def test_pending_state_unique_and_expiry_pruned() -> None:
    _PENDING_STORE.clear()
    state_a, _first = create_pending(
        "srv",
        client_id="cid",
        client_secret="",
        token_endpoint="https://issuer.example/token",
        redirect_uri="http://x/cb",
        scopes=[],
    )
    state_b, _second = create_pending(
        "srv",
        client_id="cid",
        client_secret="",
        token_endpoint="https://issuer.example/token",
        redirect_uri="http://x/cb",
        scopes=[],
    )
    assert state_a != state_b
    _PENDING_STORE[state_a].created_at = time.time() - 601
    _prune_pending()
    assert state_a not in _PENDING_STORE
    assert state_b in _PENDING_STORE
    assert take_pending(state_b) is not None
    assert take_pending(state_b) is None


def test_build_authorization_url_params() -> None:
    discovery = OAuthDiscovery(
        authorization_endpoint="https://issuer.example/authorize",
        token_endpoint="https://issuer.example/token",
        scopes_supported=["read", "write"],
        resource_url=SERVER_URL,
    )
    pending = _make_pending(scopes=["read"])
    url = build_authorization_url(discovery, pending, "state-123")
    query = parse_qs(urlparse(url).query)
    assert url.startswith("https://issuer.example/authorize?")
    assert query["response_type"] == ["code"]
    assert query["client_id"] == ["cid"]
    assert query["code_challenge"] == [_code_challenge("test-verifier")]
    assert query["code_challenge_method"] == ["S256"]
    assert query["state"] == ["state-123"]
    assert query["scope"] == ["read"]
    assert query["resource"] == [SERVER_URL]


def test_build_authorization_url_falls_back_to_discovery_scopes() -> None:
    discovery = OAuthDiscovery(
        authorization_endpoint="https://issuer.example/authorize",
        scopes_supported=["read", "write"],
    )
    url = build_authorization_url(discovery, _make_pending(scopes=[]), "s")
    assert parse_qs(urlparse(url).query)["scope"] == ["read write"]


# ── exchange ──────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_exchange_stores_resolved_reference_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MCP_OAUTH_SECRET", "resolved-secret")
    seen: dict[str, str] = {}

    async def fake_post(url: str, form: dict[str, str], timeout: int = 30):
        seen.update(form)
        return 200, {
            "access_token": "access-9",
            "refresh_token": "refresh-9",
            "expires_in": 3600,
            "token_type": "Bearer",
        }

    record = await exchange_code(
        _make_pending(client_secret="{env:MCP_OAUTH_SECRET}"),
        "code-1",
        http_post=fake_post,
    )
    assert seen["grant_type"] == "authorization_code"
    assert seen["code"] == "code-1"
    assert seen["code_verifier"] == "test-verifier"
    assert seen["client_secret"] == "resolved-secret"
    assert record.access_token == "access-9"
    assert record.client_secret == "resolved-secret"
    assert record.token_endpoint == "https://issuer.example/token"
    assert record.expires_at is not None
    assert record.expires_at > int(time.time() * 1000)


@pytest.mark.asyncio
async def test_exchange_without_access_token_fails() -> None:
    async def fake_post(url: str, form: dict[str, str], timeout: int = 30):
        return 400, {"error": "invalid_grant"}

    with pytest.raises(OAuthExchangeError):
        await exchange_code(_make_pending(), "code-1", http_post=fake_post)


# ── routes ────────────────────────────────────────────────────────────


def _api_setup(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, payload: dict[str, Any]
):
    from nova.server.app import create_app
    from nova.settings import get_settings

    home = tmp_path / "home"
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.json").write_text(
        json.dumps({"providers": {}, "mcp_servers": payload}), encoding="utf-8"
    )
    monkeypatch.setenv("NOVA_HOME", str(home))
    get_settings.cache_clear()
    _PENDING_STORE.clear()
    reloads: list[bool] = []

    async def fake_reload() -> None:
        reloads.append(True)

    monkeypatch.setattr("nova.app.runtime.reload_mcp_servers", fake_reload)
    from fastapi.testclient import TestClient

    client = TestClient(create_app(settings=get_settings()))
    return client, reloads


def _http_payload() -> dict[str, Any]:
    return {
        "srv": {
            "url": SERVER_URL,
            "oauth": {
                "client_id": "cid",
                "authorization_endpoint": "https://issuer.example/authorize",
                "token_endpoint": "https://issuer.example/token",
                "scopes": ["read"],
            },
        }
    }


def test_start_unknown_server_404(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    client, _reloads = _api_setup(monkeypatch, tmp_path, _http_payload())
    response = client.post("/api/config/mcp/auth/start", json={"name": "nope"})
    assert response.status_code == 404


def test_start_stdio_server_400(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    client, _reloads = _api_setup(
        monkeypatch, tmp_path, {"local": {"command": "npx", "args": ["-y", "x"]}}
    )
    response = client.post("/api/config/mcp/auth/start", json={"name": "local"})
    assert response.status_code == 400
    assert "OAuth" in response.json()["detail"]


def test_start_success_url_carries_state_and_challenge(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    client, _reloads = _api_setup(monkeypatch, tmp_path, _http_payload())
    response = client.post("/api/config/mcp/auth/start", json={"name": "srv"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["expires_in"] == 600
    query = parse_qs(urlparse(body["authorization_url"]).query)
    assert query["state"]
    assert query["code_challenge"]
    assert query["code_challenge_method"] == ["S256"]
    assert query["scope"] == ["read"]
    assert query["redirect_uri"][0].endswith("/api/config/mcp/auth/callback")


def test_start_discovery_failure_is_400_with_guidance(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    client, _reloads = _api_setup(monkeypatch, tmp_path, {"srv": {"url": SERVER_URL}})

    async def failing_get(url: str):
        return 404, {}, {}

    monkeypatch.setattr(oauth_module, "_http_get_json", failing_get)
    response = client.post("/api/config/mcp/auth/start", json={"name": "srv"})
    assert response.status_code == 400
    assert "authorization_endpoint" in response.json()["detail"]


def test_callback_exchanges_stores_and_reloads(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    client, reloads = _api_setup(monkeypatch, tmp_path, _http_payload())
    started = client.post("/api/config/mcp/auth/start", json={"name": "srv"})
    state = parse_qs(urlparse(started.json()["authorization_url"]).query)["state"][0]
    seen_forms: list[dict[str, str]] = []

    async def fake_post(url: str, form: dict[str, str], timeout: int = 30):
        seen_forms.append(dict(form))
        return 200, {
            "access_token": "access-cb",
            "refresh_token": "refresh-cb",
            "expires_in": 3600,
        }

    monkeypatch.setattr(transport_module, "_post_token_request", fake_post)
    response = client.get(
        "/api/config/mcp/auth/callback", params={"code": "code-42", "state": state}
    )
    assert response.status_code == 200, response.text
    assert "Authorization complete, you can close this tab" in response.text
    assert seen_forms[0]["code"] == "code-42"
    assert seen_forms[0]["code_verifier"]
    stored = get_token("srv")
    assert stored is not None
    assert stored.access_token == "access-cb"
    assert stored.token_endpoint == "https://issuer.example/token"
    assert reloads == [True]
    # One-shot: the same redirect cannot be replayed.
    assert state not in _PENDING_STORE


def test_callback_failures_store_nothing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    client, reloads = _api_setup(monkeypatch, tmp_path, _http_payload())

    async def fake_post(url: str, form: dict[str, str], timeout: int = 30):
        return 200, {"access_token": "should-not-store"}

    monkeypatch.setattr(transport_module, "_post_token_request", fake_post)

    # Unknown state.
    response = client.get(
        "/api/config/mcp/auth/callback", params={"code": "c", "state": "bogus"}
    )
    assert response.status_code == 400

    # Issuer refusal (error parameter is escaped, never reflected raw).
    response = client.get(
        "/api/config/mcp/auth/callback",
        params={"error": "<script>alert(1)</script>", "state": "whatever"},
    )
    assert response.status_code == 400
    assert "<script>alert(1)</script>" not in response.text

    # Missing code and expired state, each against a real pending attempt.
    for params in (
        {"state": None},
        {"code": "c", "state": "expired"},
    ):
        started = client.post("/api/config/mcp/auth/start", json={"name": "srv"})
        state = parse_qs(urlparse(started.json()["authorization_url"]).query)["state"][
            0
        ]
        if params["state"] is None:
            response = client.get(
                "/api/config/mcp/auth/callback", params={"state": state}
            )
        else:
            _PENDING_STORE[state].created_at = time.time() - 601
            response = client.get(
                "/api/config/mcp/auth/callback",
                params={"code": "c", "state": state},
            )
        assert response.status_code == 400

    assert get_token("srv") is None
    assert reloads == []


def test_callback_token_endpoint_without_access_token_stores_nothing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    client, reloads = _api_setup(monkeypatch, tmp_path, _http_payload())
    started = client.post("/api/config/mcp/auth/start", json={"name": "srv"})
    state = parse_qs(urlparse(started.json()["authorization_url"]).query)["state"][0]

    async def fake_post(url: str, form: dict[str, str], timeout: int = 30):
        return 400, {"error": "invalid_grant"}

    monkeypatch.setattr(transport_module, "_post_token_request", fake_post)
    response = client.get(
        "/api/config/mcp/auth/callback", params={"code": "c", "state": state}
    )
    assert response.status_code == 400
    assert get_token("srv") is None
    assert reloads == []


def test_challenge_for_known_verifier_matches_rfc7636() -> None:
    # The pending a start route mints carries a verifier whose challenge the
    # authorization URL must present; recompute it independently here.
    _PENDING_STORE.clear()
    state, pending = create_pending(
        "srv",
        client_id="cid",
        client_secret="",
        token_endpoint="https://issuer.example/token",
        redirect_uri="http://x/cb",
        scopes=[],
    )
    expected = (
        base64.urlsafe_b64encode(
            hashlib.sha256(pending.verifier.encode("ascii")).digest()
        )
        .rstrip(b"=")
        .decode("ascii")
    )
    discovery = OAuthDiscovery(
        authorization_endpoint="https://issuer.example/authorize"
    )
    query = parse_qs(urlparse(build_authorization_url(discovery, pending, state)).query)
    assert query["code_challenge"] == [expected]
