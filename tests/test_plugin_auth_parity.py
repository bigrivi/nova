"""AC15: plugin proxy routes obey host BasicAuth exactly like other /api routes."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from fastapi.testclient import TestClient

from nova.app import runtime as runtime_module
from nova.db.config import DatabaseConfig
from nova.db.database import close_db, init_db
from nova.plugins import manager as plugin_manager
from nova.settings import Settings, get_settings

_PLUGIN_PY = """\
def register(ctx):
    def hello(request):
        return {"hello": "world", "method": request.method}

    ctx.register_route("GET", "/hello", hello)
"""

_AUTH_USER = "nova"
_AUTH_PASSWORD = "s3cret"
_PLUGIN_PATH = "/api/plugins/authplug/hello"
_REFERENCE_PATH = "/api/agents"


@pytest_asyncio.fixture(autouse=True)
async def _plugin_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    home = tmp_path / "plugin-home"
    (home / "plugins").mkdir(parents=True, exist_ok=True)
    # No server credentials in the file on purpose: the app is built from an
    # explicit Settings object below, so this pins that create_app(settings)
    # is the credential source the middleware reads, not the process-global
    # get_settings() cache (which has none here).
    (home / "config.json").write_text(json.dumps({"providers": {}}), encoding="utf-8")
    monkeypatch.setenv("NOVA_HOME", str(home))
    get_settings.cache_clear()
    plugin_manager.PluginManager._instance = None
    runtime_module._registry_cache.clear()
    runtime_module._last_plugin_marker[0] = ""
    await init_db(DatabaseConfig(path=str(tmp_path / "plugin-auth-parity.db")))
    yield home
    await close_db()
    plugin_manager.PluginManager._instance = None
    runtime_module._registry_cache.clear()
    runtime_module._last_plugin_marker[0] = ""
    get_settings.cache_clear()


def _write_plugin(home: Path) -> None:
    target = home / "plugins" / "authplug"
    target.mkdir(parents=True, exist_ok=True)
    (target / "plugin.toml").write_text(
        'name = "authplug"\nversion = "1.0.0"\nenabled = true\n',
        encoding="utf-8",
    )
    (target / "plugin.py").write_text(_PLUGIN_PY, encoding="utf-8")


def _clients(app: Any) -> tuple[TestClient, TestClient, TestClient]:
    loopback = TestClient(
        app, client=("127.0.0.1", 40000), headers={"host": "127.0.0.1:8765"}
    )
    remote = TestClient(app, client=("192.168.1.50", 40000))
    # Same-host proxy: loopback peer, but public Host + non-loopback
    # X-Forwarded-For hop, so is_loopback judges it remote.
    proxied = TestClient(
        app,
        client=("127.0.0.1", 40000),
        headers={"host": "nova.example.com", "x-forwarded-for": "203.0.113.9"},
    )
    return loopback, remote, proxied


@pytest.mark.asyncio
async def test_plugin_proxy_auth_matches_reference_api(_plugin_env: Path) -> None:
    _write_plugin(_plugin_env)
    await plugin_manager.ensure_plugins_loaded()

    from nova.server.app import create_app

    settings = replace(
        Settings.load_config(),
        auth_user=_AUTH_USER,
        auth_password=_AUTH_PASSWORD,
    )
    app = create_app(settings=settings)
    app.state.context.background_task_manager.set_completion_listener(None)
    loopback, remote, proxied = _clients(app)

    # (a) Loopback with no credentials passes, like other /api routes.
    response = loopback.get(_PLUGIN_PATH)
    assert response.status_code == 200
    assert response.json() == {"hello": "world", "method": "GET"}

    # (b) Remote with no credentials is rejected identically to a reference /api route.
    plugin_rejected = remote.get(_PLUGIN_PATH)
    reference_rejected = remote.get(_REFERENCE_PATH)
    assert plugin_rejected.status_code == reference_rejected.status_code == 401
    assert plugin_rejected.json() == reference_rejected.json()
    assert plugin_rejected.json() == {"detail": "Authentication required"}

    # (b2) Proxy-shaped remote request is rejected identically too.
    plugin_rejected = proxied.get(_PLUGIN_PATH)
    reference_rejected = proxied.get(_REFERENCE_PATH)
    assert plugin_rejected.status_code == reference_rejected.status_code == 401
    assert plugin_rejected.json() == reference_rejected.json()

    # (c) Remote with correct credentials passes.
    response = remote.get(_PLUGIN_PATH, auth=(_AUTH_USER, _AUTH_PASSWORD))
    assert response.status_code == 200
    assert response.json() == {"hello": "world", "method": "GET"}

    # (d) Remote with wrong credentials is rejected identically.
    plugin_rejected = remote.get(_PLUGIN_PATH, auth=(_AUTH_USER, "wrong"))
    reference_rejected = remote.get(_REFERENCE_PATH, auth=(_AUTH_USER, "wrong"))
    assert plugin_rejected.status_code == reference_rejected.status_code == 401
    assert plugin_rejected.json() == reference_rejected.json()
    assert plugin_rejected.json() == {"detail": "Authentication required"}
