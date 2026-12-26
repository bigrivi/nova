"""Plugin settings (ctx.options) + disabled_plugins switch."""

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


def _write_plugin(
    home: Path,
    name: str,
    *,
    manifest: str = 'name = "NAME"\nversion = "1.0.0"\n',
    plugin_py: str = "def register(ctx):\n    pass\n",
) -> Path:
    target = home / "plugins" / name
    target.mkdir(parents=True, exist_ok=True)
    (target / "plugin.toml").write_text(
        manifest.replace("NAME", name), encoding="utf-8"
    )
    (target / "plugin.py").write_text(plugin_py, encoding="utf-8")
    return target


def _write_config(home: Path, payload: dict[str, Any]) -> None:
    (home / "config.json").write_text(json.dumps(payload), encoding="utf-8")
    get_settings.cache_clear()


@pytest_asyncio.fixture(autouse=True)
async def _plugin_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    home = tmp_path / "settings-home"
    (home / "plugins").mkdir(parents=True, exist_ok=True)
    (home / "config.json").write_text(json.dumps({"providers": {}}), encoding="utf-8")
    monkeypatch.setenv("NOVA_HOME", str(home))
    get_settings.cache_clear()
    plugin_manager.PluginManager._instance = None
    runtime_module._registry_cache.clear()
    runtime_module._registry_cache.clear()
    runtime_module._last_plugin_marker[0] = ""
    await init_db(DatabaseConfig(path=str(tmp_path / "settings-test.db")))
    yield home
    await close_db()
    plugin_manager.PluginManager._instance = None
    runtime_module._registry_cache.clear()
    runtime_module._registry_cache.clear()
    runtime_module._last_plugin_marker[0] = ""
    get_settings.cache_clear()


def test_plugin_options_merge(_plugin_env: Path) -> None:
    home = _plugin_env
    manifest = {
        "name": "demo",
        "settings": {
            "default_model": "oc2api/deepseek-v4.1-flash-free",
            "timeout": 30,
        },
        "sensitive": ["api_key"],
    }
    _write_config(
        home,
        {
            "providers": {},
            "plugin_settings": {
                "demo": {
                    "timeout": 60,
                    "api_key": "from-config-must-lose",
                    "extra": "cfg",
                }
            },
        },
    )
    (home / ".plugin-secrets.json").write_text(
        json.dumps(
            {
                "demo": {"api_key": "s3cr3t", "timeout": 999, "other": "nope"},
                "someone-else": {"api_key": "x"},
            }
        ),
        encoding="utf-8",
    )
    options = plugin_manager._plugin_options(manifest, get_settings(), "demo")
    assert options["default_model"] == "oc2api/deepseek-v4.1-flash-free"
    assert options["timeout"] == 60
    assert options["extra"] == "cfg"
    assert options["api_key"] == "s3cr3t"
    assert "other" not in options


def test_plugin_options_sensitive_in_settings_section(_plugin_env: Path) -> None:
    manifest = {
        "name": "demo",
        "settings": {"timeout": 5, "sensitive": ["api_key"]},
    }
    (_plugin_env / ".plugin-secrets.json").write_text(
        json.dumps({"demo": {"api_key": "k"}}), encoding="utf-8"
    )
    options = plugin_manager._plugin_options(manifest, get_settings(), "demo")
    assert options["api_key"] == "k"
    assert options["timeout"] == 5
    assert "sensitive" not in options


def test_plugin_options_bad_secrets_is_empty(_plugin_env: Path) -> None:
    manifest = {"name": "demo", "settings": {"timeout": 30}, "sensitive": ["api_key"]}
    (_plugin_env / ".plugin-secrets.json").write_text("{broken", encoding="utf-8")
    options = plugin_manager._plugin_options(manifest, get_settings(), "demo")
    assert options == {"timeout": 30}


@pytest.mark.asyncio
async def test_ctx_options_visible_in_register(_plugin_env: Path) -> None:
    home = _plugin_env
    _write_plugin(
        home,
        "demo",
        manifest='name = "NAME"\nversion = "1.0.0"\n[settings]\nmodel = "dflt"\n',
        plugin_py="""\
from nova.plugins import PluginContext, PromptSection

def register(ctx: PluginContext) -> None:
    ctx.register_prompt_section(PromptSection(
        markdown=f"model-is:{ctx.options.get('model')}",
        order=5,
    ))
""",
    )
    _write_config(
        home, {"providers": {}, "plugin_settings": {"demo": {"model": "cfg"}}}
    )
    await plugin_manager.ensure_plugins_loaded()
    sections = plugin_manager.get_shared().prompt_sections()
    assert "model-is:cfg" in sections
    assert plugin_manager.get_shared().status()["demo"]["options_keys"] == ["model"]


@pytest.mark.asyncio
async def test_disabled_plugins_skip_and_reload(_plugin_env: Path) -> None:
    home = _plugin_env
    _write_plugin(
        home,
        "demo",
        plugin_py="""\
from nova.plugins import PluginContext, ToolSpec

def _run() -> str:
    return "ok"

def register(ctx: PluginContext) -> None:
    ctx.register_tool(ToolSpec(name="demo_tool", description="d", func=_run))
""",
    )
    _write_config(home, {"providers": {}, "disabled_plugins": ["demo"]})
    await plugin_manager.ensure_plugins_loaded()
    assert plugin_manager.get_shared().plugin_tools() == []
    assert "demo" not in plugin_manager.get_shared().status()

    _write_config(home, {"providers": {}})
    await plugin_manager.reload_plugins()
    assert [t.name for _, t in plugin_manager.get_shared().plugin_tools()] == [
        "demo_tool"
    ]


@pytest.mark.asyncio
async def test_project_disabled_plugins_skip(
    _plugin_env: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    home = _plugin_env
    _write_plugin(home, "demo")
    workspace = tmp_path / "workspace"
    (workspace / ".nova").mkdir(parents=True)
    (workspace / ".nova" / "plugins.json").write_text(
        json.dumps({"disabled_plugins": ["demo"]}), encoding="utf-8"
    )
    monkeypatch.chdir(workspace)
    await plugin_manager.ensure_plugins_loaded()
    assert "demo" not in plugin_manager.get_shared().status()


@pytest.mark.asyncio
async def test_project_empty_overrides_user_disabled(
    _plugin_env: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    home = _plugin_env
    _write_plugin(home, "demo")
    _write_config(home, {"providers": {}, "disabled_plugins": ["demo"]})
    workspace = tmp_path / "workspace"
    (workspace / ".nova").mkdir(parents=True)
    (workspace / ".nova" / "plugins.json").write_text(
        json.dumps({"disabled_plugins": []}), encoding="utf-8"
    )
    monkeypatch.chdir(workspace)
    await plugin_manager.ensure_plugins_loaded()
    assert "demo" in plugin_manager.get_shared().status()


@pytest.mark.asyncio
async def test_missing_project_file_falls_back_to_user(
    _plugin_env: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    home = _plugin_env
    _write_plugin(home, "demo")
    _write_config(home, {"providers": {}, "disabled_plugins": ["demo"]})
    workspace = tmp_path / "workspace"
    workspace.mkdir(parents=True)
    monkeypatch.chdir(workspace)
    await plugin_manager.ensure_plugins_loaded()
    assert "demo" not in plugin_manager.get_shared().status()


@pytest.mark.asyncio
async def test_broken_project_file_falls_back_to_user(
    _plugin_env: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    home = _plugin_env
    _write_plugin(home, "demo")
    _write_config(home, {"providers": {}, "disabled_plugins": ["demo"]})
    workspace = tmp_path / "workspace"
    (workspace / ".nova").mkdir(parents=True)
    (workspace / ".nova" / "plugins.json").write_text("{broken", encoding="utf-8")
    monkeypatch.chdir(workspace)
    await plugin_manager.ensure_plugins_loaded()
    assert "demo" not in plugin_manager.get_shared().status()


@pytest.mark.asyncio
async def test_marker_follows_project_disabled(
    _plugin_env: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    home = _plugin_env
    _write_plugin(home, "demo")
    workspace = tmp_path / "workspace"
    (workspace / ".nova").mkdir(parents=True)
    project_file = workspace / ".nova" / "plugins.json"
    project_file.write_text(json.dumps({"disabled_plugins": []}), encoding="utf-8")
    monkeypatch.chdir(workspace)
    await plugin_manager.ensure_plugins_loaded()
    plain = plugin_manager.get_plugin_marker()
    assert "disabled:demo" not in plain

    project_file.write_text(
        json.dumps({"disabled_plugins": ["demo"]}), encoding="utf-8"
    )
    await plugin_manager.reload_plugins()
    assert "disabled:demo" in plugin_manager.get_plugin_marker()
    assert "demo" not in plugin_manager.get_shared().status()


@pytest.mark.asyncio
async def test_marker_changes_with_disabled(_plugin_env: Path) -> None:
    home = _plugin_env
    _write_plugin(home, "demo")
    await plugin_manager.ensure_plugins_loaded()
    plain = plugin_manager.get_plugin_marker()

    _write_config(home, {"providers": {}, "disabled_plugins": ["demo"]})
    await plugin_manager.reload_plugins()
    disabled_marker = plugin_manager.get_plugin_marker()

    assert disabled_marker != plain
    assert "disabled:demo" in disabled_marker
