"""MCP OAuth Phase 2: token store, config model, refresh injection, API.

The store lives under the tmp ``NOVA_HOME`` the conftest installs, so every
test starts with no tokens. Refresh HTTP is faked at ``_post_token_request``
-- the one seam token taking always crosses -- and the novakit transport
factory is faked where the wiring itself is what's under test.
"""

from __future__ import annotations

import json
import logging
import os
import stat
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from nova.config.service import (
    ConfigService,
    ConfigValidationError,
    McpServerConfig,
    validate_mcp_config,
)
from nova.mcp import transport as transport_module
from nova.mcp.token_store import (
    TokenRecord,
    delete_token,
    get_token,
    load_tokens,
    put_token,
    token_status,
    tokens_path,
)
from nova.settings import Settings

NOW_MS = 1_800_000_000_000


def _record(**overrides: Any) -> TokenRecord:
    base: dict[str, Any] = {
        "access_token": "access-1",
        "refresh_token": "refresh-1",
        "expires_at": NOW_MS + 3_600_000,
        "token_type": "Bearer",
    }
    base.update(overrides)
    return TokenRecord(**base)


def _oauth_config() -> dict[str, Any]:
    return {
        "url": "https://example.com/mcp",
        "headers": {"X-Test": "1"},
        "oauth": {
            "client_id": "cid",
            "client_secret": "{env:MCP_TEST_SECRET}",
            "token_endpoint": "https://example.com/token",
        },
    }


# ── token store ───────────────────────────────────────────────────────


def test_put_get_roundtrip() -> None:
    put_token("srv", _record(client_secret="s3cr3t", token_endpoint="https://e/t"))
    assert get_token("srv") == _record(
        client_secret="s3cr3t", token_endpoint="https://e/t"
    )
    assert load_tokens()["srv"].access_token == "access-1"
    assert get_token("absent") is None


@pytest.mark.skipif(sys.platform.startswith("win"), reason="POSIX modes only")
def test_store_file_is_0600() -> None:
    put_token("srv", _record())
    mode = stat.S_IMODE(os.stat(tokens_path()).st_mode)
    assert mode == 0o600


def test_status_three_states_and_buffer_boundary() -> None:
    assert token_status("srv", now_ms=NOW_MS) == {"state": "none", "expires_at": None}
    put_token("srv", _record(expires_at=NOW_MS + 60_001))
    assert token_status("srv", now_ms=NOW_MS)["state"] == "valid"
    # Inside the 60 s buffer already reads as expired: the boundary itself is out.
    put_token("srv", _record(expires_at=NOW_MS + 60_000))
    assert token_status("srv", now_ms=NOW_MS) == {
        "state": "expired",
        "expires_at": NOW_MS + 60_000,
    }
    put_token("srv", _record(expires_at=None))
    assert token_status("srv", now_ms=NOW_MS) == {"state": "valid", "expires_at": None}


def test_bad_store_file_fails_open() -> None:
    tokens_path().parent.mkdir(parents=True, exist_ok=True)
    tokens_path().write_text("{not json", encoding="utf-8")
    assert load_tokens() == {}
    assert get_token("srv") is None
    assert token_status("srv")["state"] == "none"


def test_delete_is_idempotent() -> None:
    assert delete_token("srv") is False
    put_token("srv", _record())
    assert delete_token("srv") is True
    assert delete_token("srv") is False
    assert get_token("srv") is None


# ── oauth config model ────────────────────────────────────────────────


def _service(tmp_path: Path) -> ConfigService:
    home = tmp_path / "home"
    home.mkdir(parents=True, exist_ok=True)
    config_path = home / "config.json"
    config_path.write_text(json.dumps({"providers": {}}), encoding="utf-8")
    stub = SimpleNamespace(config_path=config_path, home=home)
    return ConfigService(cast(Settings, stub))


def test_oauth_payload_roundtrip() -> None:
    config = validate_mcp_config(
        McpServerConfig(
            name="r",
            url="https://example.com/mcp",
            oauth_client_id="cid",
            oauth_client_secret="{env:MCP_SECRET}",
            oauth_authorization_endpoint="https://example.com/authorize",
            oauth_token_endpoint="https://example.com/token",
            oauth_scopes=("read", "write"),
        )
    )
    payload = config.to_payload()
    assert payload["oauth"] == {
        "client_id": "cid",
        "client_secret": "{env:MCP_SECRET}",
        "authorization_endpoint": "https://example.com/authorize",
        "token_endpoint": "https://example.com/token",
        "scopes": ["read", "write"],
    }
    restored = McpServerConfig.from_payload("r", payload)
    assert restored == config


def test_empty_oauth_writes_no_oauth_key() -> None:
    payload = McpServerConfig(name="r", url="https://example.com/mcp").to_payload()
    assert "oauth" not in payload
    assert McpServerConfig.from_payload("r", payload).oauth_client_id == ""


def test_literal_client_secret_is_rejected_at_save(tmp_path: Path) -> None:
    service = _service(tmp_path)
    with pytest.raises(ConfigValidationError, match="reference"):
        service.add_mcp_server(
            McpServerConfig(
                name="r",
                url="https://example.com/mcp",
                oauth_client_id="cid",
                oauth_client_secret="plain-secret-value",
            )
        )
    assert service.list_mcp_servers() == {}


def test_client_secret_reference_passes_and_blank_update_keeps_it(
    tmp_path: Path,
) -> None:
    service = _service(tmp_path)
    service.add_mcp_server(
        McpServerConfig(
            name="r",
            url="https://example.com/mcp",
            oauth_client_id="cid",
            oauth_client_secret="{env:MCP_SECRET}",
            oauth_token_endpoint="https://example.com/token",
        )
    )
    stored = service.list_mcp_servers()["r"]
    assert stored["oauth"]["client_secret"] == "{env:MCP_SECRET}"

    # Editing without retyping the secret (the API never returns it) keeps it.
    service.update_mcp_server(
        "r",
        McpServerConfig(
            name="r",
            url="https://example.com/mcp",
            oauth_client_id="cid-renamed",
            oauth_token_endpoint="https://example.com/token",
        ),
    )
    stored = service.list_mcp_servers()["r"]
    assert stored["oauth"]["client_id"] == "cid-renamed"
    assert stored["oauth"]["client_secret"] == "{env:MCP_SECRET}"


# ── header injection and refresh ──────────────────────────────────────


@pytest.mark.asyncio
async def test_no_token_leaves_headers_unchanged() -> None:
    headers = await transport_module.resolved_headers("srv", _oauth_config())
    assert headers == {"X-Test": "1"}


@pytest.mark.asyncio
async def test_valid_token_is_injected_as_bearer() -> None:
    future = int(time.time() * 1000) + 3_600_000
    put_token("srv", _record(expires_at=future))
    headers = await transport_module.resolved_headers("srv", _oauth_config())
    assert headers["Authorization"] == "Bearer access-1"
    assert headers["X-Test"] == "1"


@pytest.mark.asyncio
async def test_custom_token_type_spelling_is_preserved() -> None:
    future = int(time.time() * 1000) + 3_600_000
    put_token("srv", _record(expires_at=future, token_type="DPoP"))
    headers = await transport_module.resolved_headers("srv", _oauth_config())
    assert headers["Authorization"] == "DPoP access-1"


@pytest.mark.asyncio
async def test_expired_token_refreshes_and_writes_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MCP_TEST_SECRET", "resolved-secret")
    past = int(time.time() * 1000) - 1_000
    put_token("srv", _record(expires_at=past))
    calls: list[tuple[str, dict[str, str]]] = []

    async def fake_post(url: str, form: dict[str, str], timeout: int = 30):
        calls.append((url, dict(form)))
        return 200, {
            "access_token": "access-2",
            "refresh_token": "refresh-2",
            "expires_in": 3600,
            "token_type": "Bearer",
        }

    monkeypatch.setattr(transport_module, "_post_token_request", fake_post)
    headers = await transport_module.resolved_headers("srv", _oauth_config())
    assert headers["Authorization"] == "Bearer access-2"
    url, form = calls[0]
    assert url == "https://example.com/token"
    assert form["grant_type"] == "refresh_token"
    assert form["refresh_token"] == "refresh-1"
    assert form["client_id"] == "cid"
    assert form["client_secret"] == "resolved-secret"
    stored = get_token("srv")
    assert stored is not None
    assert stored.access_token == "access-2"
    assert stored.refresh_token == "refresh-2"
    assert stored.expires_at is not None
    assert stored.expires_at > int(time.time() * 1000)


@pytest.mark.asyncio
async def test_record_token_endpoint_wins_over_config(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    past = int(time.time() * 1000) - 1_000
    put_token(
        "srv",
        _record(expires_at=past, token_endpoint="https://record.example/token"),
    )
    seen: list[str] = []

    async def fake_post(url: str, form: dict[str, str], timeout: int = 30):
        seen.append(url)
        return 200, {"access_token": "access-2", "expires_in": 3600}

    monkeypatch.setattr(transport_module, "_post_token_request", fake_post)
    await transport_module.resolved_headers("srv", _oauth_config())
    assert seen == ["https://record.example/token"]


@pytest.mark.asyncio
async def test_expired_without_refresh_token_injects_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    past = int(time.time() * 1000) - 1_000
    put_token("srv", _record(expires_at=past, refresh_token=""))
    calls: list[str] = []

    async def fake_post(url: str, form: dict[str, str], timeout: int = 30):
        calls.append(url)
        return 200, {"access_token": "access-2"}

    monkeypatch.setattr(transport_module, "_post_token_request", fake_post)
    headers = await transport_module.resolved_headers("srv", _oauth_config())
    assert "Authorization" not in headers
    assert calls == []


@pytest.mark.asyncio
async def test_refresh_401_injects_nothing_and_never_logs_tokens(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    past = int(time.time() * 1000) - 1_000
    put_token(
        "srv",
        _record(
            expires_at=past,
            access_token="expired-access-xyz",
            refresh_token="refresh-secret-xyz",
        ),
    )

    async def fake_post(url: str, form: dict[str, str], timeout: int = 30):
        return 401, {"error": "invalid_grant", "detail": "leak-me-not-xyz"}

    monkeypatch.setattr(transport_module, "_post_token_request", fake_post)
    with caplog.at_level(logging.WARNING, logger="nova.mcp.transport"):
        headers = await transport_module.resolved_headers("srv", _oauth_config())
    assert "Authorization" not in headers
    assert "srv" in caplog.text
    assert "401" in caplog.text
    for secret in ("expired-access-xyz", "refresh-secret-xyz", "leak-me-not-xyz"):
        assert secret not in caplog.text


# ── transport wiring ──────────────────────────────────────────────────


def test_sync_create_transport_injects_valid_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    future = int(time.time() * 1000) + 3_600_000
    put_token("srv", _record(expires_at=future))
    captured: list[dict[str, Any]] = []

    def fake_create(config: dict[str, Any]):
        captured.append(config)
        return cast(Any, object())

    monkeypatch.setattr(transport_module, "_create_transport", fake_create)
    transport_module.create_transport(_oauth_config(), "srv")
    assert captured[0]["headers"]["Authorization"] == "Bearer access-1"

    captured.clear()
    transport_module.create_transport(_oauth_config())
    assert "Authorization" not in captured[0].get("headers", {})


@pytest.mark.asyncio
async def test_async_create_transport_refreshes_before_connecting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    past = int(time.time() * 1000) - 1_000
    put_token("srv", _record(expires_at=past))
    captured: list[dict[str, Any]] = []

    def fake_create(config: dict[str, Any]):
        captured.append(config)
        return cast(Any, object())

    async def fake_post(url: str, form: dict[str, str], timeout: int = 30):
        return 200, {"access_token": "access-2", "expires_in": 3600}

    monkeypatch.setattr(transport_module, "_create_transport", fake_create)
    monkeypatch.setattr(transport_module, "_post_token_request", fake_post)
    await transport_module.create_transport_async(_oauth_config(), "srv")
    assert captured[0]["headers"]["Authorization"] == "Bearer access-2"


# ── delete removes the token (service layer) ──────────────────────────


def test_deleting_a_server_clears_its_token(tmp_path: Path) -> None:
    service = _service(tmp_path)
    service.add_mcp_server(McpServerConfig(name="srv", url="https://example.com/mcp"))
    put_token("srv", _record())
    service.delete_mcp_server("srv")
    assert get_token("srv") is None


# ── API ───────────────────────────────────────────────────────────────


def _api_setup(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    from nova.server.app import create_app
    from nova.settings import get_settings

    home = tmp_path / "home"
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.json").write_text(
        json.dumps(
            {
                "providers": {},
                "mcp_servers": {"srv": {"url": "https://example.com/mcp"}},
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("NOVA_HOME", str(home))
    get_settings.cache_clear()
    reloads: list[bool] = []

    async def fake_reload() -> None:
        reloads.append(True)

    monkeypatch.setattr("nova.app.runtime.reload_mcp_servers", fake_reload)
    from fastapi.testclient import TestClient

    client = TestClient(create_app(settings=get_settings()))
    return client, reloads


def test_auth_status_shape(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    client, _reloads = _api_setup(monkeypatch, tmp_path)
    response = client.get("/api/config/mcp/auth/status")
    assert response.status_code == 200, response.text
    assert response.json() == {
        "servers": {"srv": {"state": "none", "expires_at": None}}
    }

    future = int(time.time() * 1000) + 3_600_000
    put_token("srv", _record(expires_at=future))
    # An orphaned entry (server long deleted by hand) is not reported.
    put_token("orphan", _record())
    body = client.get("/api/config/mcp/auth/status").json()
    assert body["servers"]["srv"] == {"state": "valid", "expires_at": future}
    assert "orphan" not in body["servers"]


def test_auth_clear_removes_token_reloads_and_is_idempotent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    client, reloads = _api_setup(monkeypatch, tmp_path)
    put_token("srv", _record())

    response = client.post("/api/config/mcp/auth/clear", json={"name": "srv"})
    assert response.status_code == 200, response.text
    assert response.json() == {"name": "srv", "state": "none", "expires_at": None}
    assert get_token("srv") is None
    assert reloads == [True]

    # Clearing again (nothing stored) is the same success, not a 404.
    response = client.post("/api/config/mcp/auth/clear", json={"name": "srv"})
    assert response.status_code == 200, response.text
    assert response.json()["state"] == "none"
