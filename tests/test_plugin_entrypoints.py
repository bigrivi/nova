"""Plugin [entrypoints]: scan collection, serving, SDK, validation."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio

from nova.app import runtime as runtime_module
from nova.db.config import DatabaseConfig
from nova.db.database import close_db, init_db
from nova.plugins import manager as plugin_manager
from nova.settings import get_settings

GUI_JS = (
    'import { defineGuiPlugin } from "@nova/gui-sdk";\n'
    "import other from './other.js';\n"
    "export default defineGuiPlugin({});\n"
)
TUI_TS = (
    'import { defineTuiPlugin } from "@nova/tui-sdk";\n'
    "export default defineTuiPlugin({});\n"
)
GOOD_MANIFEST = """
sensitive = ["api_key"]

[settings]
api_key = "settings-secret"
theme = "dark"

[entrypoints]
server = "plugin.py"
gui = "gui/index.js"
tui = "tui/index.ts"

[[contributions.ui]]
id = "board"
client = "gui"
slot = "gui-right-panel"
kind = "list"
"""


def _write_plugin(
    home: Path,
    name: str,
    *,
    manifest_extra: str = GOOD_MANIFEST,
    plugin_py: str = "def register(ctx):\n    pass\n",
    gui_js: str = GUI_JS,
    tui_ts: str = TUI_TS,
) -> Path:
    target = home / "plugins" / name
    (target / "gui").mkdir(parents=True, exist_ok=True)
    (target / "tui").mkdir(parents=True, exist_ok=True)
    (target / "plugin.toml").write_text(
        f'name = "{name}"\nversion = "1.0.0"\n' + manifest_extra,
        encoding="utf-8",
    )
    (target / "plugin.py").write_text(plugin_py, encoding="utf-8")
    (target / "gui" / "index.js").write_text(gui_js, encoding="utf-8")
    (target / "tui" / "index.ts").write_text(tui_ts, encoding="utf-8")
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
    await init_db(DatabaseConfig(path=str(tmp_path / "entrypoints-test.db")))
    yield home
    await close_db()
    plugin_manager.PluginManager._instance = None
    runtime_module._registry_cache.clear()
    runtime_module._last_plugin_marker[0] = ""
    get_settings.cache_clear()


def _client() -> Any:
    from fastapi.testclient import TestClient

    from nova.server.app import create_app

    return TestClient(create_app(settings=get_settings()))


@pytest.mark.asyncio
async def test_entrypoints_collected_and_served(_plugin_env: Path) -> None:
    _write_plugin(_plugin_env, "epplug")
    (_plugin_env / ".plugin-secrets.json").write_text(
        json.dumps({"epplug": {"api_key": "super-secret-value"}}),
        encoding="utf-8",
    )
    await plugin_manager.ensure_plugins_loaded()
    manager = plugin_manager.get_shared()

    entries = manager.entrypoints()
    assert {(e["surface"], e["path"]) for e in entries} == {
        ("gui", "gui/index.js"),
        ("tui", "tui/index.ts"),
    }
    # Client-safe options: sensitive excluded everywhere, theme kept.
    assert manager.client_options("epplug") == {"theme": "dark"}
    for entry in entries:
        assert entry["options"] == {"theme": "dark"}
    served = json.dumps(entries)
    assert "settings-secret" not in served
    assert "super-secret-value" not in served
    assert "api_key" not in served

    client = _client()
    body = client.get("/api/plugins/contributions").json()
    resolved_tui = manager.resolve_entrypoint("epplug", "tui")
    assert resolved_tui is not None
    assert body["items"][0]["entrypoints"]["tuiPath"] == str(resolved_tui)
    assert "guiPath" not in body["items"][0]["entrypoints"]
    assert body["items"][0]["entrypoints"] == {
        "gui": "/api/plugins/epplug/_entrypoint/gui",
        "tui": "/api/plugins/epplug/_entrypoint/tui",
        "tuiPath": str(resolved_tui),
    }
    contributions_text = client.get("/api/plugins/contributions").text
    assert "settings-secret" not in contributions_text
    assert "super-secret-value" not in contributions_text

    gui = client.get("/api/plugins/epplug/_entrypoint/gui")
    assert gui.status_code == 200
    assert gui.headers["cache-control"] == "no-cache"
    assert gui.headers["x-content-type-options"] == "nosniff"
    assert gui.headers["content-type"].startswith("text/javascript")
    assert 'from "/api/plugins/_sdk/gui.js"' in gui.text
    assert "@nova/gui-sdk" not in gui.text
    assert "from './other.js'" in gui.text

    tui = client.get("/api/plugins/epplug/_entrypoint/tui")
    assert tui.status_code == 200
    assert 'from "/api/plugins/_sdk/tui.js"' in tui.text

    assert client.get("/api/plugins/epplug/_entrypoint/nope").status_code == 404


@pytest.mark.asyncio
async def test_disabled_plugin_entrypoint_404_and_omitted(_plugin_env: Path) -> None:
    _write_plugin(_plugin_env, "epplug")
    (_plugin_env / "config.json").write_text(
        json.dumps({"providers": {}, "disabled_plugins": ["epplug"]}),
        encoding="utf-8",
    )
    await plugin_manager.ensure_plugins_loaded()
    manager = plugin_manager.get_shared()
    assert manager.entrypoints() == []
    assert manager.client_options("epplug") == {}
    client = _client()
    assert client.get("/api/plugins/epplug/_entrypoint/gui").status_code == 404
    assert client.get("/api/plugins/contributions").json() == {"items": []}


@pytest.mark.asyncio
async def test_traversal_entrypoints_rejected_at_scan(_plugin_env: Path) -> None:
    bad = """
[entrypoints]
gui = "../evil.js"
tui = "https://evil.example/x.ts"
"""
    _write_plugin(
        _plugin_env,
        "badplug",
        manifest_extra=bad,
        plugin_py="def register(ctx):\n    pass\n",
    )
    abs_url = """
[entrypoints]
gui = "/etc/passwd.js"
"""
    _write_plugin(
        _plugin_env,
        "absplug",
        manifest_extra=abs_url,
        plugin_py="def register(ctx):\n    pass\n",
    )
    await plugin_manager.ensure_plugins_loaded()
    manager = plugin_manager.get_shared()
    # Plugins stay loaded; only the bad entries are skipped.
    assert "badplug" in manager.status()
    assert "absplug" in manager.status()
    assert manager.entrypoints() == []
    client = _client()
    assert client.get("/api/plugins/badplug/_entrypoint/gui").status_code == 404
    assert client.get("/api/plugins/absplug/_entrypoint/gui").status_code == 404


@pytest.mark.asyncio
async def test_sdk_routes(_plugin_env: Path) -> None:
    await plugin_manager.ensure_plugins_loaded()
    client = _client()
    gui = client.get("/api/plugins/_sdk/gui.js")
    assert gui.status_code == 200
    assert "defineGuiPlugin" in gui.text
    assert gui.headers["cache-control"] == "no-cache"
    # Served SDK must be executable JavaScript, not TypeScript source.
    assert "export type" not in gui.text
    assert "createElement" in gui.text
    tui = client.get("/api/plugins/_sdk/tui.js")
    assert tui.status_code == 200
    assert "defineTuiPlugin" in tui.text
    assert "export type" not in tui.text
    assert client.get("/api/plugins/_sdk/nope.js").status_code == 404


@pytest.mark.asyncio
async def test_code_only_plugin_gets_entrypoint_carrier_item(
    _plugin_env: Path,
) -> None:
    _write_plugin(
        _plugin_env,
        "codeplug",
        manifest_extra='[entrypoints]\ngui = "gui/index.js"\ntui = "tui/index.ts"\n',
    )
    await plugin_manager.ensure_plugins_loaded()
    client = _client()
    body = client.get("/api/plugins/contributions").json()
    carriers = [i for i in body["items"] if i["plugin"] == "codeplug"]
    assert len(carriers) == 1
    assert carriers[0]["entrypoints"] == {
        "gui": "/api/plugins/codeplug/_entrypoint/gui",
        "tui": "/api/plugins/codeplug/_entrypoint/tui",
        "tuiPath": carriers[0]["entrypoints"]["tuiPath"],
    }


@pytest.mark.asyncio
async def test_reload_failure_retains_and_disable_evicts(
    _plugin_env: Path,
) -> None:
    target = _write_plugin(_plugin_env, "epplug")
    await plugin_manager.ensure_plugins_loaded()
    manager = plugin_manager.get_shared()
    assert len(manager.entrypoints()) == 2

    (target / "plugin.py").write_text(
        "def register(ctx):\n    raise RuntimeError('boom')\n", encoding="utf-8"
    )
    await manager.reload_plugins()
    assert {(e["surface"]) for e in manager.entrypoints()} == {"gui", "tui"}
    assert manager.client_options("epplug") == {"theme": "dark"}

    (_plugin_env / "config.json").write_text(
        json.dumps({"providers": {}, "disabled_plugins": ["epplug"]}),
        encoding="utf-8",
    )
    await manager.reload_plugins()
    assert manager.entrypoints() == []
    assert manager.client_options("epplug") == {}


def test_validate_flags_bad_entrypoints(tmp_path: Path) -> None:
    from nova.cli.plugins import _validate_plugin_dir

    target = tmp_path / "badplug"
    (target / "gui").mkdir(parents=True)
    (target / "plugin.toml").write_text(
        'name = "badplug"\nversion = "1.0.0"\n'
        "[entrypoints]\n"
        'gui = "../evil.js"\n'
        'tui = "https://evil.example/x.ts"\n'
        'bogus = "x.js"\n'
        "server = 42\n",
        encoding="utf-8",
    )
    (target / "plugin.py").write_text(
        "def register(ctx):\n    pass\n", encoding="utf-8"
    )
    _name, problems, _warnings = _validate_plugin_dir(target)
    assert any(p.startswith("plugin.toml: entrypoints.gui:") for p in problems)
    assert any(p.startswith("plugin.toml: entrypoints.tui:") for p in problems)
    assert any(p.startswith("plugin.toml: entrypoints.bogus:") for p in problems)
    assert any(p.startswith("plugin.toml: entrypoints.server:") for p in problems)


def test_validate_flags_missing_entrypoint_file(tmp_path: Path) -> None:
    from nova.cli.plugins import _validate_plugin_dir

    target = tmp_path / "missplug"
    target.mkdir(parents=True)
    (target / "plugin.toml").write_text(
        'name = "missplug"\nversion = "1.0.0"\n[entrypoints]\ngui = "gui/missing.js"\n',
        encoding="utf-8",
    )
    (target / "plugin.py").write_text(
        "def register(ctx):\n    pass\n", encoding="utf-8"
    )
    _name, problems, _warnings = _validate_plugin_dir(target)
    assert any(
        p.startswith("plugin.toml: entrypoints.gui:") and "does not exist" in p
        for p in problems
    )
