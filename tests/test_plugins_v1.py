"""V1 plugin system: loading, seeding, cache keys and prompt wiring."""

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

GOOD_PLUGIN_PY = """\
from nova.plugins import PluginContext, AgentSpec, SkillSpec, PromptSection

def register(ctx: PluginContext) -> None:
    ctx.register_agent(AgentSpec(
        key="specialist",
        name="Specialist",
        description="Handles delegated work",
        posture="read_only",
        identity_md="# Specialist\\nYou do delegated work.\\n",
    ))
    ctx.register_prompt_section(PromptSection(
        markdown="Delegate research to @specialist.",
        order=10,
    ))
"""

SKILL_MD = """\
---
name: brief
description: Write briefs.
allowed-tools: [read]
---

# Brief

Write it short.
"""


def _write_plugin(
    home: Path,
    name: str,
    *,
    manifest: str = 'name = "NAME"\nversion = "1.0.0"\n',
    plugin_py: str = GOOD_PLUGIN_PY,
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


def _faker_config(home: Path) -> None:
    (home / "config.json").write_text(
        json.dumps(
            {
                "providers": {
                    "faker": {
                        "type": "faker",
                        "name": "Faker",
                        "options": {},
                        "models": {"fake": {"name": "fake"}},
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_empty_plugins_dir_starts_cleanly() -> None:
    await plugin_manager.ensure_plugins_loaded()
    await plugin_manager.ensure_plugins_loaded()

    assert plugin_manager.get_plugin_marker() == ""
    assert plugin_manager.get_shared().skill_dirs() == []
    assert plugin_manager.get_shared().prompt_sections() == []
    assert plugin_manager.get_shared().status() == {}


@pytest.mark.asyncio
async def test_empty_plugins_dir_full_build_agent_regression(
    _plugin_env: Path,
) -> None:
    _faker_config(_plugin_env)
    agent = await runtime_module.build_agent(provider="faker", model="fake")

    assert agent.agent_key == "main"


@pytest.mark.asyncio
async def test_broken_plugins_are_skipped(_plugin_env: Path) -> None:
    _write_plugin(_plugin_env, "explode", plugin_py="def register(ctx):\n    boom\n")
    broken = _plugin_env / "plugins" / "bad-toml"
    broken.mkdir(parents=True, exist_ok=True)
    (broken / "plugin.toml").write_text("not = [valid toml\n", encoding="utf-8")
    (broken / "plugin.py").write_text(
        "def register(ctx):\n    pass\n", encoding="utf-8"
    )
    _write_plugin(
        _plugin_env,
        "disabled",
        manifest='name = "NAME"\nversion = "1"\nenabled = false\n',
    )
    _write_plugin(
        _plugin_env,
        "future",
        manifest='name = "NAME"\nversion = "1"\nrequires_nova = "999"\n',
    )
    _write_plugin(_plugin_env, "no-register", plugin_py="VALUE = 42\n")
    _write_plugin(_plugin_env, "good")

    await plugin_manager.ensure_plugins_loaded()

    from nova.agent.catalog import get_agent_definition

    assert get_agent_definition("specialist") is not None
    assert get_agent_definition("explode") is None
    assert get_agent_definition("no-register") is None
    assert set(plugin_manager.get_shared().status()) == {"good"}

    from nova.agent.assembly import build_agent_dependencies

    dependencies = build_agent_dependencies(agent_key="main")
    prompt = dependencies.prompt_builder.build(available_skills=[])
    assert "Delegate research to @specialist." in prompt


@pytest.mark.asyncio
async def test_agent_memory_is_idempotent_and_overlay_wins(
    _plugin_env: Path,
) -> None:
    _write_plugin(_plugin_env, "good")

    await plugin_manager.ensure_plugins_loaded()
    await plugin_manager.reload_plugins()

    from nova.agent.catalog import get_agent_definition, write_agent_definition

    settings = get_settings()
    first = get_agent_definition("specialist")
    assert first is not None
    assert first.posture == "read_only"
    assert first.mode == "subagent"
    assert first.scope == "plugin"
    identity = settings.home / "agents" / "specialist" / "IDENTITY.md"
    assert not identity.is_file()

    write_agent_definition(
        "specialist",
        name="Specialist",
        description="user edited",
        mode="subagent",
        posture="read_only",
        body="Mine.",
    )
    edited = identity.read_text(encoding="utf-8")

    await plugin_manager.reload_plugins()

    second = get_agent_definition("specialist")
    assert second is not None
    assert second.scope == "user"
    assert second.description == "user edited"
    assert identity.read_text(encoding="utf-8") == edited


@pytest.mark.asyncio
async def test_seeded_agent_is_in_the_catalog_roster() -> None:
    from nova.agent.hierarchy import AgentHierarchy

    home_plugin = get_settings().home / "plugins" / "good"
    home_plugin.mkdir(parents=True, exist_ok=True)
    (home_plugin / "plugin.toml").write_text(
        'name = "good"\nversion = "1.0.0"\n', encoding="utf-8"
    )
    (home_plugin / "plugin.py").write_text(GOOD_PLUGIN_PY, encoding="utf-8")

    await plugin_manager.ensure_plugins_loaded()

    from nova.agent.catalog import get_agent_definition

    assert get_agent_definition("specialist") is not None
    hierarchy = AgentHierarchy(agent_key="main")
    roster = await hierarchy.child_agent_records()
    assert {r["key"] for r in roster} >= {"specialist"}


@pytest.mark.asyncio
async def test_plugin_skill_dir_is_scannable(_plugin_env: Path) -> None:
    plugin_dir = _write_plugin(
        _plugin_env,
        "good",
        plugin_py="""\
from pathlib import Path
from nova.plugins import PluginContext, SkillSpec

def register(ctx: PluginContext) -> None:
    ctx.register_skill(SkillSpec(
        name="brief",
        source_dir=Path(__file__).parent / "skills" / "brief",
    ))
""",
    )
    skill_dir = plugin_dir / "skills" / "brief"
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_text(SKILL_MD, encoding="utf-8")

    await plugin_manager.ensure_plugins_loaded()

    assert plugin_manager.get_shared().skill_dirs() != []

    from nova.agent.assembly import build_agent_dependencies

    dependencies = build_agent_dependencies(agent_key="main")
    names = [s.name for s in dependencies.skill_service.list_skills()]
    assert "brief" in names
    document = dependencies.skill_service.load_skill("brief")
    assert document.name == "brief"


@pytest.mark.asyncio
async def test_plugin_marker_changes_registry_key(_plugin_env: Path) -> None:
    await plugin_manager.ensure_plugins_loaded()
    before = plugin_manager.get_plugin_marker()

    _write_plugin(_plugin_env, "good")
    await plugin_manager.reload_plugins()
    after = plugin_manager.get_plugin_marker()

    assert before == ""
    assert after != ""
    kwargs: dict[str, Any] = {
        "agent_key": "main",
        "model": "fake",
        "is_sub_agent": False,
        "posture_marker": "",
        "permission_mode": "dontAsk",
    }
    assert runtime_module.registry_cache_key(
        **kwargs, plugin_marker=before
    ) != runtime_module.registry_cache_key(**kwargs, plugin_marker=after)


@pytest.mark.asyncio
async def test_orchestration_only_in_main_prompt(_plugin_env: Path) -> None:
    _write_plugin(_plugin_env, "good")
    await plugin_manager.ensure_plugins_loaded()

    from nova.agent.assembly import build_agent_dependencies

    main = build_agent_dependencies(agent_key="main")
    main_prompt = main.prompt_builder.build(available_skills=[])
    assert "## Orchestration" in main_prompt
    assert "Delegate research to @specialist." in main_prompt
    identity_at = main_prompt.index("You are Nova")
    orch_at = main_prompt.index("## Orchestration")
    assert identity_at < orch_at

    sub = build_agent_dependencies(agent_key="specialist", is_sub_agent=True)
    sub_prompt = sub.prompt_builder.build(available_skills=[])
    assert "## Orchestration" not in sub_prompt


@pytest.mark.asyncio
async def test_primary_agent_spec_seeds_a_primary_definition(
    _plugin_env: Path,
) -> None:
    plugin_py = """\
from nova.plugins import AgentSpec, PluginContext

def register(ctx: PluginContext) -> None:
    ctx.register_agent(AgentSpec(
        key="orchestrator",
        name="Orchestrator",
        description="Coordinates specialists",
        posture="full",
        identity_md="# Orchestrator\\nYou coordinate.\\n",
        mode="primary",
    ))
"""
    _write_plugin(_plugin_env, "primary", plugin_py=plugin_py)
    await plugin_manager.ensure_plugins_loaded()

    from nova.agent.catalog import get_agent_definition, primary_definitions

    definition = get_agent_definition("orchestrator")
    assert definition is not None
    assert definition.mode == "primary"
    assert definition.posture == "full"
    assert definition.scope == "plugin"
    assert any(item.key == "orchestrator" for item in primary_definitions())
    assert not (
        get_settings().home / "agents" / "orchestrator" / "IDENTITY.md"
    ).is_file()


@pytest.mark.asyncio
async def test_server_lifespan_loads_plugins_before_first_request(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    home = tmp_path / "lifespan-plugin-home"
    (home / "plugins").mkdir(parents=True, exist_ok=True)
    (home / "config.json").write_text(json.dumps({"providers": {}}), encoding="utf-8")
    monkeypatch.setenv("NOVA_HOME", str(home))
    get_settings.cache_clear()
    plugin_manager.PluginManager._instance = None
    plugin_py = """\
from nova.plugins import AgentSpec, PluginContext

def register(ctx: PluginContext) -> None:
    ctx.register_agent(AgentSpec(
        key="lifespan-primary",
        name="Lifespan Primary",
        identity_md="# Lifespan\\n",
        mode="primary",
    ))
"""
    _write_plugin(home, "lifespan", plugin_py=plugin_py)

    await init_db(DatabaseConfig(path=str(tmp_path / "lifespan-plugins.db")))
    from nova.server.app import create_app
    from nova.settings import Settings

    app = create_app(settings=Settings.load_config())
    try:
        async with app.router.lifespan_context(app):
            from nova.agent.catalog import get_agent_definition

            definition = get_agent_definition("lifespan-primary")
            assert definition is not None
            assert definition.mode == "primary"
            assert definition.scope == "plugin"
            assert not (home / "agents" / "lifespan-primary" / "IDENTITY.md").is_file()
    finally:
        await close_db()
        plugin_manager.PluginManager._instance = None
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_seed_ownership_survives_reload_and_sidecar_loss(
    _plugin_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NOVA_PLUGIN_MEMORY_AGENTS", "0")
    plugin_py = """\
from nova.plugins import AgentSpec, PluginContext

def register(ctx: PluginContext) -> None:
    ctx.register_agent(AgentSpec(
        key="owned-agent", name="Owned", identity_md="# Owned\\n",
    ))
    ctx.register_agent(AgentSpec(
        key="unowned", name="Unowned", identity_md="# Unowned\\n",
    ))
"""
    _write_plugin(_plugin_env, "seeded", plugin_py=plugin_py)
    user_unowned = get_settings().home / "agents" / "unowned" / "IDENTITY.md"
    user_unowned.parent.mkdir(parents=True, exist_ok=True)
    user_unowned.write_text(
        "---\nname: User Unowned\nmode: subagent\n---\n\nuser body\n",
        encoding="utf-8",
    )
    unowned_before = user_unowned.read_text(encoding="utf-8")

    await plugin_manager.ensure_plugins_loaded()
    sidecar_path = get_settings().home / "plugins" / ".seeded" / "seeded.json"
    sidecar = json.loads(sidecar_path.read_text(encoding="utf-8"))
    assert sidecar["agents"] == ["owned-agent"]
    assert len(sidecar["agent_files"]) == 1
    assert user_unowned.read_text(encoding="utf-8") == unowned_before

    await plugin_manager.reload_plugins()
    sidecar = json.loads(sidecar_path.read_text(encoding="utf-8"))
    assert sidecar["agents"] == ["owned-agent"]
    assert len(sidecar["agent_files"]) == 1

    # A lost sidecar is recovered when the seeded body still matches the plugin.
    sidecar_path.unlink()
    await plugin_manager.reload_plugins()
    recovered = json.loads(sidecar_path.read_text(encoding="utf-8"))
    assert recovered["agents"] == ["owned-agent"]
    assert len(recovered["agent_files"]) == 1
    assert user_unowned.read_text(encoding="utf-8") == unowned_before
