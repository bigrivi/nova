"""Identity seam wired through the HTTP server.

The community install has no resolver installed, so loopback and Basic auth
requests fall back to the built-in identities while keeping the exact
authentication behaviour. A resolver installed by a deployment takes
precedence and is visible to endpoints and downstream layers alike.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from nova.audit import AuditEvent, set_audit_sink
from nova.identity import (
    DEFAULT_IDENTITY,
    Identity,
    current_identity,
    reset_identity,
    set_identity_resolver,
    use_identity,
)
from nova.server.auth import BasicAuthMiddleware
from nova.server.deps import get_current_identity
from nova.settings import Settings


@pytest.fixture(autouse=True)
def _reset_identity_seam():
    yield
    set_identity_resolver(None)
    set_audit_sink(None)


class _ListSink:
    def __init__(self) -> None:
        self.events: list[AuditEvent] = []

    def write(self, event: AuditEvent) -> None:
        self.events.append(event)


class _StaticResolver:
    def __init__(self, identity: Identity | None) -> None:
        self._identity = identity

    def resolve(self, scope: Mapping[str, Any]) -> Identity | None:
        return self._identity


def _payload(identity: Identity) -> dict[str, Any]:
    return {
        "user_id": identity.user_id,
        "tenant_id": identity.tenant_id,
        "org_id": identity.org_id,
        "roles": sorted(identity.roles),
        "auth_method": identity.auth_method,
    }


def _make_app(settings: Settings | None = None) -> FastAPI:
    app = FastAPI()
    app.add_middleware(BasicAuthMiddleware)
    if settings is not None:
        app.state.settings = settings

    @app.get("/api/ping")
    async def ping(request: Request):
        return {
            "dep": _payload(get_current_identity(request)),
            "ctx": _payload(current_identity()),
        }

    return app


def _app_with_credentials(monkeypatch, tmp_path) -> FastAPI:
    import json

    home = tmp_path / "home"
    home.mkdir()
    (home / "config.json").write_text(
        json.dumps(
            {
                "providers": {},
                "server": {"auth_user": "nova", "auth_password": "s3cret"},
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("NOVA_HOME", str(home))
    return _make_app(Settings.load_config())


def test_default_identity_values():
    assert Identity() == DEFAULT_IDENTITY
    assert DEFAULT_IDENTITY.user_id == "local"
    assert DEFAULT_IDENTITY.tenant_id == "default"
    assert DEFAULT_IDENTITY.org_id == "default"
    assert DEFAULT_IDENTITY.roles == frozenset()
    assert DEFAULT_IDENTITY.auth_method == "local"
    assert current_identity() == DEFAULT_IDENTITY


def test_use_and_reset_identity():
    custom = Identity(
        user_id="alice",
        tenant_id="acme",
        roles=frozenset({"admin"}),
        auth_method="sso",
    )
    token = use_identity(custom)
    try:
        assert current_identity() == custom
    finally:
        reset_identity(token)
    assert current_identity() == DEFAULT_IDENTITY


def test_loopback_request_identity_attached(monkeypatch, tmp_path):
    app = _app_with_credentials(monkeypatch, tmp_path)
    client = TestClient(app, client=("127.0.0.1", 40000))

    response = client.get("/api/ping", headers={"host": "127.0.0.1:8765"})

    assert response.status_code == 200
    assert response.json()["dep"] == response.json()["ctx"]
    assert response.json()["dep"]["auth_method"] == "loopback"
    assert response.json()["dep"]["user_id"] == "local"


def test_custom_resolver_takes_precedence(monkeypatch, tmp_path):
    custom = Identity(
        user_id="alice",
        tenant_id="acme",
        org_id="acme-org",
        roles=frozenset({"admin", "dev"}),
        auth_method="sso",
    )
    set_identity_resolver(_StaticResolver(custom))
    app = _app_with_credentials(monkeypatch, tmp_path)
    client = TestClient(app, client=("127.0.0.1", 40000))

    response = client.get("/api/ping", headers={"host": "127.0.0.1:8765"})

    assert response.status_code == 200
    expected = _payload(custom)
    assert response.json()["dep"] == expected
    assert response.json()["ctx"] == expected


def test_resolver_returning_none_falls_back(monkeypatch, tmp_path):
    set_identity_resolver(_StaticResolver(None))
    app = _app_with_credentials(monkeypatch, tmp_path)
    client = TestClient(app, client=("127.0.0.1", 40000))

    response = client.get("/api/ping", headers={"host": "127.0.0.1:8765"})

    assert response.status_code == 200
    assert response.json()["dep"]["auth_method"] == "loopback"


def test_invalid_remote_basic_auth_rejected_and_audited(monkeypatch, tmp_path):
    sink = _ListSink()
    set_audit_sink(sink)
    app = _app_with_credentials(monkeypatch, tmp_path)
    client = TestClient(app, client=("192.168.1.50", 40000))

    response = client.get(
        "/api/ping",
        headers={"host": "nova.example.com"},
        auth=("nova", "wrong"),
    )

    assert response.status_code == 401
    assert response.json() == {"detail": "Authentication required"}
    assert "www-authenticate" not in response.headers
    assert len(sink.events) == 1
    event = sink.events[0]
    assert event.event == "auth.rejected"
    assert event.action == "request"
    assert event.resource == "/api/ping"
    assert event.outcome == "denied"


def test_valid_remote_basic_auth_identity(monkeypatch, tmp_path):
    app = _app_with_credentials(monkeypatch, tmp_path)
    client = TestClient(app, client=("192.168.1.50", 40000))

    response = client.get(
        "/api/ping",
        headers={"host": "nova.example.com"},
        auth=("nova", "s3cret"),
    )

    assert response.status_code == 200
    assert response.json()["dep"] == response.json()["ctx"]
    assert response.json()["dep"]["auth_method"] == "basic"
    assert response.json()["dep"]["user_id"] == "nova"


def test_loopback_exempt_but_proxied_remote_rejected(monkeypatch, tmp_path):
    app = _app_with_credentials(monkeypatch, tmp_path)
    client = TestClient(app, client=("127.0.0.1", 40000))

    local = client.get("/api/ping", headers={"host": "127.0.0.1:8765"})
    proxied = client.get("/api/ping", headers={"host": "nova.example.com"})

    assert local.status_code == 200
    assert proxied.status_code == 401
