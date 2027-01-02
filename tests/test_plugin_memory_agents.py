"""Plugin memory agents: migration matrix, feature flag, agents API."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from fastapi import HTTPException

from nova.agent.catalog import (
    get_agent_definition,
    invalidate_catalog,
    register_memory_source,
)
from nova.plugins import manager as plugin_manager
from nova.plugins.context import AgentSpec, PluginContext
from nova.settings import get_settings

PLUGIN_PY = """\
from nova.plugins import AgentSpec, PluginContext

def register(ctx: PluginContext) -> None:
    ctx.register_agent(AgentSpec(
        key="mem-agent",
        name="Mem Agent",
        description="Memory description",
        posture="read_only",
        identity_md="# Mem\\nOriginal body.\\n",
        model="prov/model-1",
        reasoning_effort="high",
        hidden=True,
    ))
"""


@pytest_asyncio.fixture(autouse=True)
async def _plugin_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    home = tmp_path / "memory-home"
    (home / "plugins" / "demo").mkdir(parents=True, exist_ok=True)
    (home / "plugins" / "demo" / "plugin.toml").write_text(
        'name = "demo"\nversion = "1.0.0"\n', encoding="utf-8"
    )
    (home / "plugins" / "demo" / "plugin.py").write_text(PLUGIN_PY, encoding="utf-8")
    (home / "config.json").write_text(json.dumps({"providers": {}}), encoding="utf-8")
    monkeypatch.setenv("NOVA_HOME", str(home))
    monkeypatch.delenv("NOVA_PLUGIN_MEMORY_AGENTS", raising=False)
    get_settings.cache_clear()
    plugin_manager.PluginManager._instance = None
    invalidate_catalog()
    yield home
    plugin_manager.PluginManager._instance = None
    register_memory_source(None)
    invalidate_catalog()
    get_settings.cache_clear()


def _identity(home: Path) -> Path:
    return home / "agents" / "mem-agent" / "IDENTITY.md"


def _sidecar(home: Path) -> dict[str, Any]:
    payload = json.loads((home / "plugins" / ".seeded" / "demo.json").read_text())
    assert isinstance(payload, dict)
    return payload


async def _seed_with_files(home: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("NOVA_PLUGIN_MEMORY_AGENTS", "0")
    await plugin_manager.ensure_plugins_loaded()
    path = _identity(home)
    assert path.is_file()
    monkeypatch.delenv("NOVA_PLUGIN_MEMORY_AGENTS", raising=False)
    return path


def test_agent_spec_validation() -> None:
    ctx = PluginContext()
    with pytest.raises(ValueError, match="providerID/modelID"):
        ctx.register_agent(AgentSpec(key="x-bot", name="X", model="noslash"))
    with pytest.raises(ValueError, match="providerID/modelID"):
        ctx.register_agent(AgentSpec(key="x-bot", name="X", model="/model"))
    with pytest.raises(ValueError, match="hidden must be a bool"):
        ctx.register_agent(AgentSpec(key="x-bot", name="X", hidden="yes"))  # type: ignore[arg-type]
    ctx.register_agent(
        AgentSpec(key="x-bot", name="X", model="prov/model-1", hidden=True)
    )
    assert len(ctx.agents) == 1


@pytest.mark.asyncio
async def test_fresh_install_writes_no_file(_plugin_env: Path) -> None:
    await plugin_manager.ensure_plugins_loaded()

    definition = get_agent_definition("mem-agent")
    assert definition is not None
    assert definition.scope == "plugin"
    assert definition.source_path == "memory://demo/mem-agent"
    assert definition.provider == "prov"
    assert definition.model == "model-1"
    assert definition.reasoning_effort == "high"
    assert definition.hidden is True
    assert definition.identity_md == "# Mem\nOriginal body.\n"
    assert not _identity(_plugin_env).is_file()
    assert _sidecar(_plugin_env)["adopted"] == []
    assert _sidecar(_plugin_env)["agents"] == []


@pytest.mark.asyncio
async def test_flag_off_falls_back_to_file_seeding(
    _plugin_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NOVA_PLUGIN_MEMORY_AGENTS", "false")
    await plugin_manager.ensure_plugins_loaded()

    assert _identity(_plugin_env).is_file()
    definition = get_agent_definition("mem-agent")
    assert definition is not None and definition.scope == "user"


@pytest.mark.asyncio
async def test_pure_seeded_file_is_deleted_on_migration(
    _plugin_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _seed_with_files(_plugin_env, monkeypatch)

    await plugin_manager.reload_plugins()
    invalidate_catalog()

    assert not _identity(_plugin_env).is_file()
    definition = get_agent_definition("mem-agent")
    assert definition is not None and definition.scope == "plugin"
    sidecar = _sidecar(_plugin_env)
    assert sidecar["agents"] == ["mem-agent"]
    assert sidecar["adopted"] == []


@pytest.mark.asyncio
async def test_hand_edited_body_is_adopted_as_overlay(
    _plugin_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = await _seed_with_files(_plugin_env, monkeypatch)
    edited = path.read_text(encoding="utf-8").replace(
        "Original body.", "My edited body."
    )
    path.write_text(edited, encoding="utf-8")

    await plugin_manager.reload_plugins()
    invalidate_catalog()

    assert path.read_text(encoding="utf-8") == edited
    definition = get_agent_definition("mem-agent")
    assert definition is not None and definition.scope == "user"
    sidecar = _sidecar(_plugin_env)
    assert sidecar["adopted"] == ["mem-agent"]
    assert sidecar["agents"] == []


@pytest.mark.asyncio
async def test_extra_frontmatter_key_is_adopted_as_overlay(
    _plugin_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = await _seed_with_files(_plugin_env, monkeypatch)
    edited = path.read_text(encoding="utf-8").replace(
        "name: Mem Agent", "name: Mem Agent\nmodel: hand/picked"
    )
    path.write_text(edited, encoding="utf-8")

    await plugin_manager.reload_plugins()
    invalidate_catalog()

    assert path.read_text(encoding="utf-8") == edited
    definition = get_agent_definition("mem-agent")
    assert definition is not None and definition.scope == "user"
    assert definition.provider == "hand"
    assert _sidecar(_plugin_env)["adopted"] == ["mem-agent"]


@pytest.mark.asyncio
async def test_disable_removes_memory_agents(_plugin_env: Path) -> None:
    await plugin_manager.ensure_plugins_loaded()
    assert get_agent_definition("mem-agent") is not None

    config = _plugin_env / "config.json"
    payload = json.loads(config.read_text(encoding="utf-8"))
    payload["disabled_plugins"] = ["demo"]
    config.write_text(json.dumps(payload), encoding="utf-8")
    get_settings.cache_clear()

    await plugin_manager.reload_plugins()
    invalidate_catalog()
    assert get_agent_definition("mem-agent") is None


@pytest.mark.asyncio
async def test_agents_api_patch_creates_overlay_and_delete_conflicts(
    _plugin_env: Path,
) -> None:
    from nova.server.routers.agents import delete_agent, list_agents, update_agent

    await plugin_manager.ensure_plugins_loaded()
    settings = get_settings()

    listing = await list_agents(None, settings)
    item = next(row for row in listing["items"] if row["key"] == "mem-agent")
    assert item["source"] == "plugin:demo"
    assert item["editable"] is False

    with pytest.raises(HTTPException) as caught:
        await delete_agent("mem-agent", None, settings)
    assert caught.value.status_code == 409
    assert "disable the plugin" in str(caught.value.detail)

    updated = await update_agent(
        "mem-agent", {"model": "model-2", "provider": "prov2"}, None, settings
    )
    assert updated["scope"] == "user"
    assert updated["provider"] == "prov2"
    assert updated["model"] == "model-2"
    assert _identity(_plugin_env).is_file()
    # Diff-only overlay: no body copied from the plugin spec.
    assert "Original body." not in _identity(_plugin_env).read_text(encoding="utf-8")

    definition = get_agent_definition("mem-agent")
    assert definition is not None and definition.scope == "user"
    assert definition.identity_md == "# Mem\nOriginal body.\n"


def _write_named_plugin(home: Path, dir_name: str, plugin_id: str, label: str) -> None:
    target = home / "plugins" / dir_name
    target.mkdir(parents=True, exist_ok=True)
    (target / "plugin.toml").write_text(
        f'name = "{plugin_id}"\nversion = "1.0.0"\n', encoding="utf-8"
    )
    (target / "plugin.py").write_text(
        "from nova.plugins import AgentSpec, PluginContext\n\n"
        "def register(ctx: PluginContext) -> None:\n"
        "    ctx.register_agent(AgentSpec(\n"
        '        key="shared-agent",\n'
        f'        name="{label}",\n'
        f'        identity_md="# {label}\\nbody\\n",\n'
        "    ))\n",
        encoding="utf-8",
    )


@pytest.mark.asyncio
async def test_agent_conflict_winner_is_smallest_plugin_id(
    _plugin_env: Path,
) -> None:
    # Directory "z-dir" holds the lexicographically smallest plugin id and
    # is created first; directory "a-dir" (plugin "zzz-plugin") sorts
    # first in a scan. The winner must still be "aaa-plugin".
    _write_named_plugin(_plugin_env, "z-dir", "aaa-plugin", "Winner A")
    _write_named_plugin(_plugin_env, "a-dir", "zzz-plugin", "Loser Z")

    await plugin_manager.ensure_plugins_loaded()
    manager = plugin_manager.get_shared()

    agents = {agent["key"]: agent for agent in manager.memory_agents()}
    assert agents["shared-agent"]["plugin"] == "aaa-plugin"
    assert agents["shared-agent"]["name"] == "Winner A"
    assert manager.agent_conflicts() == [
        {"key": "shared-agent", "winner": "aaa-plugin", "losers": ["zzz-plugin"]}
    ]


@pytest.mark.asyncio
async def test_no_agent_conflicts_when_keys_unique(_plugin_env: Path) -> None:
    await plugin_manager.ensure_plugins_loaded()

    assert plugin_manager.get_shared().agent_conflicts() == []


@pytest.mark.asyncio
async def test_seed_hash_migrates_untouched_file_after_plugin_edit(
    _plugin_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _seed_with_files(_plugin_env, monkeypatch)
    expected_hash = hashlib.sha256(b"# Mem\nOriginal body.").hexdigest()
    assert _sidecar(_plugin_env)["seed_hashes"] == {"mem-agent": expected_hash}

    plugin_py = _plugin_env / "plugins" / "demo" / "plugin.py"
    plugin_py.write_text(
        PLUGIN_PY.replace("Original body.", "Updated plugin body."),
        encoding="utf-8",
    )

    await plugin_manager.reload_plugins()
    invalidate_catalog()

    assert not _identity(_plugin_env).is_file()
    definition = get_agent_definition("mem-agent")
    assert definition is not None and definition.scope == "plugin"
    assert "Updated plugin body." in definition.identity_md
    sidecar = _sidecar(_plugin_env)
    assert sidecar["adopted"] == []
    assert sidecar["agents"] == ["mem-agent"]
    # The recorded seed hash is preserved, not overwritten by the new spec.
    assert sidecar["seed_hashes"] == {"mem-agent": expected_hash}


@pytest.mark.asyncio
async def test_patch_model_only_writes_diff_overlay(_plugin_env: Path) -> None:
    from nova.agent.catalog import _read_frontmatter
    from nova.server.routers.agents import update_agent

    await plugin_manager.ensure_plugins_loaded()
    settings = get_settings()

    updated = await update_agent(
        "mem-agent", {"model": "model-2", "provider": "prov2"}, None, settings
    )
    assert updated["scope"] == "user"
    assert updated["model"] == "model-2"

    frontmatter, body = _read_frontmatter(_identity(_plugin_env))
    assert frontmatter == {"model": "prov2/model-2"}
    assert body == ""

    definition = get_agent_definition("mem-agent")
    assert definition is not None and definition.scope == "user"
    assert definition.provider == "prov2"
    assert definition.model == "model-2"
    # Plugin body and unset frontmatter fields are inherited from the spec.
    assert definition.identity_md == "# Mem\nOriginal body.\n"
    assert definition.name == "Mem Agent"
    assert definition.hidden is True
    assert definition.reasoning_effort == "high"


@pytest.mark.asyncio
async def test_patch_with_changed_body_carries_body(_plugin_env: Path) -> None:
    from nova.agent.catalog import _read_frontmatter
    from nova.server.routers.agents import update_agent

    await plugin_manager.ensure_plugins_loaded()
    settings = get_settings()

    await update_agent(
        "mem-agent",
        {
            "model": "model-2",
            "provider": "prov2",
            "body": "# Mem\nMy edited body.\n",
        },
        None,
        settings,
    )
    frontmatter, body = _read_frontmatter(_identity(_plugin_env))
    assert frontmatter == {"model": "prov2/model-2"}
    assert body == "# Mem\nMy edited body."

    definition = get_agent_definition("mem-agent")
    assert definition is not None
    assert definition.identity_md == ""  # file body wins; no inheritance
    assert "My edited body." in _identity(_plugin_env).read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_patch_with_plugin_body_leaves_overlay_body_empty(
    _plugin_env: Path,
) -> None:
    from nova.agent.catalog import _read_frontmatter
    from nova.server.routers.agents import update_agent

    await plugin_manager.ensure_plugins_loaded()
    settings = get_settings()

    await update_agent(
        "mem-agent",
        {
            "model": "model-2",
            "provider": "prov2",
            "body": "# Mem\nOriginal body.\n",
        },
        None,
        settings,
    )
    _frontmatter, body = _read_frontmatter(_identity(_plugin_env))
    assert body == ""
    definition = get_agent_definition("mem-agent")
    assert definition is not None
    assert definition.identity_md == "# Mem\nOriginal body.\n"


@pytest.mark.asyncio
async def test_legacy_full_overlay_still_wins(_plugin_env: Path) -> None:
    from nova.agent.catalog import read_identity_body, render_definition

    await plugin_manager.ensure_plugins_loaded()
    path = _identity(_plugin_env)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        render_definition(
            {
                "name": "Legacy Name",
                "description": "Legacy description",
                "mode": "primary",
                "model": "legacy/model-9",
                "posture": "full",
            },
            "# Legacy\nLegacy body.\n",
        ),
        encoding="utf-8",
    )
    invalidate_catalog()

    definition = get_agent_definition("mem-agent")
    assert definition is not None and definition.scope == "user"
    assert definition.name == "Legacy Name"
    assert definition.provider == "legacy"
    assert definition.model == "model-9"
    assert definition.mode == "primary"
    assert read_identity_body(path) == "# Legacy\nLegacy body."


@pytest.mark.asyncio
async def test_restore_default_requires_confirm_and_backs_up(
    _plugin_env: Path,
) -> None:
    from fastapi import HTTPException as FastHTTPException

    from nova.server.routers.agents import restore_default, update_agent

    await plugin_manager.ensure_plugins_loaded()
    settings = get_settings()
    await update_agent(
        "mem-agent", {"model": "model-2", "provider": "prov2"}, None, settings
    )
    soul = _identity(_plugin_env).parent / "SOUL.md"
    soul.write_text("# Soul\n", encoding="utf-8")

    with pytest.raises(FastHTTPException) as caught:
        await restore_default("mem-agent", {}, None, settings)
    assert caught.value.status_code == 400
    with pytest.raises(FastHTTPException) as caught:
        await restore_default("mem-agent", {"confirm": False}, None, settings)
    assert caught.value.status_code == 400
    assert _identity(_plugin_env).is_file()

    with pytest.raises(FastHTTPException) as caught:
        await restore_default("no-such-agent", {"confirm": True}, None, settings)
    assert caught.value.status_code == 404
    with pytest.raises(FastHTTPException) as caught:
        await restore_default("main", {"confirm": True}, None, settings)
    assert caught.value.status_code == 409

    restored = await restore_default("mem-agent", {"confirm": True}, None, settings)
    assert restored["restored"] is True
    assert restored["scope"] == "plugin"
    assert restored["provider"] == "prov"
    assert restored["model"] == "model-1"
    assert not _identity(_plugin_env).is_file()
    backups = list(_identity(_plugin_env).parent.glob("IDENTITY.md.bak-*"))
    assert len(backups) == 1
    assert "prov2/model-2" in backups[0].read_text(encoding="utf-8")
    assert soul.is_file()  # only IDENTITY.md was deleted

    again = await restore_default("mem-agent", {"confirm": True}, None, settings)
    assert again["restored"] is False
    assert again["scope"] == "plugin"


@pytest.mark.asyncio
async def test_adoptable_pure_overlay_hint_in_status(
    _plugin_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = await _seed_with_files(_plugin_env, monkeypatch)
    edited = path.read_text(encoding="utf-8").replace(
        "name: Mem Agent", "name: Mem Agent\nmodel: hand/picked"
    )
    path.write_text(edited, encoding="utf-8")  # body still equals the seed body

    await plugin_manager.reload_plugins()
    invalidate_catalog()

    manager = plugin_manager.get_shared()
    hints = manager.status()["demo"]["adoptable_pure_overlays"]
    assert hints == [
        {"key": "mem-agent", "plugin": "demo", "hint": "adoptable-pure-overlay"}
    ]
    # Read-only: the overlay file is untouched by reporting the hint.
    assert path.is_file()


@pytest.mark.asyncio
async def test_seed_hash_does_not_migrate_hand_edited_file(
    _plugin_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = await _seed_with_files(_plugin_env, monkeypatch)
    edited = path.read_text(encoding="utf-8").replace(
        "Original body.", "My edited body."
    )
    path.write_text(edited, encoding="utf-8")

    plugin_py = _plugin_env / "plugins" / "demo" / "plugin.py"
    plugin_py.write_text(
        PLUGIN_PY.replace("Original body.", "Updated plugin body."),
        encoding="utf-8",
    )

    await plugin_manager.reload_plugins()
    invalidate_catalog()

    assert path.read_text(encoding="utf-8") == edited
    definition = get_agent_definition("mem-agent")
    assert definition is not None and definition.scope == "user"
    assert _sidecar(_plugin_env)["adopted"] == ["mem-agent"]
