"""Plugin v2 contributions: manifest + register() UI panels, endpoint."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import pytest_asyncio

from nova.app import runtime as runtime_module
from nova.db.config import DatabaseConfig
from nova.db.database import close_db, init_db
from nova.plugins import manager as plugin_manager
from nova.plugins.context import PluginContext
from nova.settings import get_settings

REGISTER_PY = """\
def register(ctx):
    ctx.register_ui_panel(
        "gui", "gui-right-panel", 20, "from-register",
        props={"origin": "register"}, panel_id="from-code",
    )
    ctx.register_ui_panel(
        client="tui", slot="sidebar-panel", order=30, kind="from-register",
        props={"origin": "dup"}, panel_id="board",
    )
"""

MANIFEST_EXTRA = """

[[contributions.ui]]
id = "board"
client = "gui"
slot = "gui-right-panel"
order = 10
kind = "from-manifest"
props = {origin = "manifest"}

[[contributions.ui]]
id = "defaults"
slot = "gui-right-panel"
kind = "unknown-kind-xyz"
data = {note = "hi"}
"""


def _write_plugin(
    home: Path,
    name: str,
    *,
    manifest_extra: str = "",
    plugin_py: str = REGISTER_PY,
    enabled: bool = True,
) -> Path:
    target = home / "plugins" / name
    target.mkdir(parents=True, exist_ok=True)
    (target / "plugin.toml").write_text(
        f'name = "{name}"\nversion = "1.0.0"\n'
        f"enabled = {str(enabled).lower()}\n" + manifest_extra,
        encoding="utf-8",
    )
    (target / "plugin.py").write_text(plugin_py, encoding="utf-8")
    return target


@pytest_asyncio.fixture(autouse=True)
async def _plugin_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    home = tmp_path / "plugin-home"
    (home / "plugins").mkdir(parents=True, exist_ok=True)
    (home / "config.json").write_text(json.dumps({"providers": {}}), encoding="utf-8")
    monkeypatch.setenv("NOVA_HOME", str(home))
    get_settings.cache_clear()
    plugin_manager.PluginManager._instance = None
    runtime_module._registry_cache.clear()
    runtime_module._last_plugin_marker[0] = ""
    await init_db(DatabaseConfig(path=str(tmp_path / "plugins-contrib-test.db")))
    yield home
    await close_db()
    plugin_manager.PluginManager._instance = None
    runtime_module._registry_cache.clear()
    runtime_module._last_plugin_marker[0] = ""
    get_settings.cache_clear()


def _by_id(items: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {item["id"]: item for item in items}


def test_register_ui_panel_rejects_non_serializable_props() -> None:
    ctx = PluginContext()
    with pytest.raises(ValueError, match="JSON-serializable"):
        ctx.register_ui_panel(
            "gui",
            "gui-right-panel",
            10,
            "board",
            props={"bad": object()},
            panel_id="p1",
        )
    with pytest.raises(ValueError, match="JSON-serializable"):
        ctx.register_ui_panel(
            "gui",
            "gui-right-panel",
            10,
            "board",
            props={"bad": {1, 2}},
            panel_id="p2",
        )
    assert ctx.ui_panels == []


def test_register_ui_panel_collects_valid_panel() -> None:
    ctx = PluginContext()
    spec = ctx.register_ui_panel(
        "gui",
        "gui-right-panel",
        10,
        "board",
        props={"title": "Hi"},
        panel_id="p1",
    )
    assert ctx.ui_panels == [spec]
    assert spec.panel_id == "p1"
    assert spec.id == "p1"
    assert spec.client == "gui"
    assert spec.order == 10


@pytest.mark.asyncio
async def test_manifest_parsing_and_register_merge(_plugin_env: Path) -> None:
    _write_plugin(_plugin_env, "good", manifest_extra=MANIFEST_EXTRA)
    await plugin_manager.ensure_plugins_loaded()

    items = _by_id(plugin_manager.get_shared().contributions())
    assert set(items) == {"board", "defaults", "from-code"}
    # Manifest wins on the duplicate id.
    assert items["board"]["kind"] == "from-manifest"
    assert items["board"]["props"] == {"origin": "manifest"}
    assert items["board"]["plugin"] == "good"
    assert items["board"]["slot"] == "gui-right-panel"
    assert items["board"]["order"] == 10
    # Defaults applied; unknown kind still served; data aliases props.
    assert items["defaults"]["client"] == "both"
    assert items["defaults"]["order"] == 100
    assert items["defaults"]["kind"] == "unknown-kind-xyz"
    assert items["defaults"]["props"] == {"note": "hi"}
    assert items["from-code"]["kind"] == "from-register"
    json.dumps(plugin_manager.get_shared().contributions())


@pytest.mark.asyncio
async def test_missing_contributions_section_is_empty(_plugin_env: Path) -> None:
    _write_plugin(_plugin_env, "plain", plugin_py="def register(ctx):\n    pass\n")
    await plugin_manager.ensure_plugins_loaded()

    assert "plain" in plugin_manager.get_shared().status()
    assert plugin_manager.get_shared().contributions() == []


@pytest.mark.asyncio
async def test_malformed_manifest_entries_skipped(_plugin_env: Path) -> None:
    bad = """

[[contributions.ui]]
slot = "gui-right-panel"
kind = "no-id"

[[contributions.ui]]
id = "no-kind"
slot = "gui-right-panel"

[[contributions.ui]]
id = "bad-order"
slot = "gui-right-panel"
kind = "board"
order = "ten"

[[contributions.ui]]
id = "kept"
slot = "gui-right-panel"
kind = "board"
"""
    _write_plugin(
        _plugin_env,
        "mixed",
        manifest_extra=bad,
        plugin_py="def register(ctx):\n    pass\n",
    )
    await plugin_manager.ensure_plugins_loaded()

    items = _by_id(plugin_manager.get_shared().contributions())
    assert set(items) == {"kept"}
    assert "mixed" in plugin_manager.get_shared().status()


@pytest.mark.asyncio
async def test_endpoint_enabled_only_and_no_sensitive_settings(
    _plugin_env: Path,
) -> None:
    sensitive_manifest = (
        'sensitive = ["api_key"]\n\n[settings]\napi_key = "settings-secret"\n'
    )
    _write_plugin(
        _plugin_env,
        "enabled-one",
        manifest_extra=sensitive_manifest + MANIFEST_EXTRA,
    )
    _write_plugin(
        _plugin_env, "disabled-one", manifest_extra=MANIFEST_EXTRA, enabled=False
    )
    (_plugin_env / ".plugin-secrets.json").write_text(
        json.dumps({"enabled-one": {"api_key": "super-secret-value"}}),
        encoding="utf-8",
    )
    await plugin_manager.ensure_plugins_loaded()

    from fastapi.testclient import TestClient

    from nova.server.app import create_app

    client = TestClient(create_app(settings=get_settings()))
    response = client.get("/api/plugins/contributions")
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"items"}
    plugins = {item["plugin"] for item in body["items"]}
    assert plugins == {"enabled-one"}
    assert "api_key" not in response.text
    assert "super-secret-value" not in response.text
    assert "settings-secret" not in response.text
    assert "options" not in response.text


@pytest.mark.asyncio
async def test_endpoint_returns_empty_without_context() -> None:
    from nova.server.routers.plugins import list_plugin_contributions

    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))
    assert await list_plugin_contributions(request) == {"items": []}  # type: ignore[arg-type]
