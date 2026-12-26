"""Plugin cleanup / on_shutdown lifecycle: reload and shutdown."""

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
    plugin_py: str,
) -> Path:
    target = home / "plugins" / name
    target.mkdir(parents=True, exist_ok=True)
    (target / "plugin.toml").write_text(
        manifest.replace("NAME", name), encoding="utf-8"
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
    runtime_module._registry_cache.clear()
    runtime_module._last_plugin_marker[0] = ""
    await init_db(DatabaseConfig(path=str(tmp_path / "plugins-test.db")))
    yield home
    await close_db()
    plugin_manager.PluginManager._instance = None
    runtime_module._registry_cache.clear()
    runtime_module._registry_cache.clear()
    runtime_module._last_plugin_marker[0] = ""
    get_settings.cache_clear()


def _calls(home: Path) -> list[str]:
    path = home / "calls.log"
    if not path.is_file():
        return []
    return path.read_text(encoding="utf-8").splitlines()


@pytest.mark.asyncio
async def test_reload_runs_sync_cleanup_once(_plugin_env: Path) -> None:
    _write_plugin(
        _plugin_env,
        "cleaner",
        plugin_py="""\
from pathlib import Path
from nova.plugins import PluginContext

def _bye() -> None:
    home = Path(__file__).parents[2]
    with (home / "calls.log").open("a", encoding="utf-8") as f:
        f.write("bye\\n")

def register(ctx: PluginContext) -> None:
    ctx.on_shutdown(_bye)
""",
    )

    await plugin_manager.ensure_plugins_loaded()
    assert _calls(_plugin_env) == []

    await plugin_manager.reload_plugins()
    assert _calls(_plugin_env) == ["bye"]


@pytest.mark.asyncio
async def test_reload_awaits_async_cleanup(_plugin_env: Path) -> None:
    _write_plugin(
        _plugin_env,
        "cleaner",
        plugin_py="""\
from pathlib import Path
from nova.plugins import PluginContext

async def _bye() -> None:
    home = Path(__file__).parents[2]
    with (home / "calls.log").open("a", encoding="utf-8") as f:
        f.write("async-bye\\n")

def register(ctx: PluginContext) -> None:
    ctx.on_shutdown(_bye)
""",
    )

    await plugin_manager.ensure_plugins_loaded()
    await plugin_manager.reload_plugins()
    assert _calls(_plugin_env) == ["async-bye"]


@pytest.mark.asyncio
async def test_failing_cleanup_does_not_block_others(_plugin_env: Path) -> None:
    _write_plugin(
        _plugin_env,
        "flaky",
        plugin_py="""\
from pathlib import Path
from nova.plugins import PluginContext

def _boom() -> None:
    raise RuntimeError("cleanup failed")

def _ok() -> None:
    home = Path(__file__).parents[2]
    with (home / "calls.log").open("a", encoding="utf-8") as f:
        f.write("ok\\n")

def register(ctx: PluginContext) -> None:
    ctx.on_shutdown(_boom)
    ctx.on_shutdown(_ok)
""",
    )

    await plugin_manager.ensure_plugins_loaded()
    await plugin_manager.reload_plugins()

    assert _calls(_plugin_env) == ["ok"]


@pytest.mark.asyncio
async def test_shutdown_plugins_runs_loaded_cleanups(_plugin_env: Path) -> None:
    _write_plugin(
        _plugin_env,
        "cleaner",
        plugin_py="""\
from pathlib import Path
from nova.plugins import PluginContext

def _bye() -> None:
    home = Path(__file__).parents[2]
    with (home / "calls.log").open("a", encoding="utf-8") as f:
        f.write("bye\\n")

def register(ctx: PluginContext) -> None:
    ctx.on_shutdown(_bye)
""",
    )

    await plugin_manager.ensure_plugins_loaded()
    await plugin_manager.shutdown_plugins()

    assert _calls(_plugin_env) == ["bye"]


@pytest.mark.asyncio
async def test_plugin_without_cleanup_regression(_plugin_env: Path) -> None:
    _write_plugin(
        _plugin_env,
        "plain",
        plugin_py="""\
from nova.plugins import PluginContext, PromptSection

def register(ctx: PluginContext) -> None:
    ctx.register_prompt_section(PromptSection(markdown="hi", order=10))
""",
    )

    await plugin_manager.ensure_plugins_loaded()
    await plugin_manager.reload_plugins()
    await plugin_manager.shutdown_plugins()

    assert set(plugin_manager.get_shared().status()) == {"plain"}
    assert plugin_manager.get_shared().prompt_sections() == ["hi"]
