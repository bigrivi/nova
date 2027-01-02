"""Directory-bundle plugins: no plugin.py, load skills/agents/hooks/mcp."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio

from nova.agent.plugin_hooks import PluginHookBehavior
from nova.app import runtime as runtime_module
from nova.db.config import DatabaseConfig
from nova.db.database import close_db, init_db
from nova.plugins import manager as plugin_manager
from nova.plugins.context import HookContext
from nova.settings import get_settings

AGENT_MD = """\
---
description: Bundle test agent.
tools: read
---

# Bota

You are Bota.
"""

HOOKS = [
    {"event": "tool.before", "match": "shell", "deny": "reason here"},
    {
        "event": "tool.after",
        "match": "read",
        "content_replace": [["old", "new"]],
    },
]


def _write_bundle(
    home: Path,
    name: str,
    *,
    with_plugin_py: bool = False,
    hooks: Any = HOOKS,
    mcp: Any = None,
    agent_md: str = AGENT_MD,
) -> Path:
    target = home / "plugins" / name
    target.mkdir(parents=True, exist_ok=True)
    (target / "plugin.toml").write_text(
        f'name = "{name}"\nversion = "1.0.0"\n', encoding="utf-8"
    )
    if with_plugin_py:
        (target / "plugin.py").write_text(
            "def register(ctx):\n    return None\n", encoding="utf-8"
        )
    skill = target / "skills" / "s1"
    skill.mkdir(parents=True, exist_ok=True)
    (skill / "SKILL.md").write_text("# S1\n", encoding="utf-8")
    agents = target / "agents"
    agents.mkdir(parents=True, exist_ok=True)
    (agents / "bota.md").write_text(agent_md, encoding="utf-8")
    if hooks is not None:
        (target / "hooks.json").write_text(
            json.dumps(hooks) if not isinstance(hooks, str) else hooks,
            encoding="utf-8",
        )
    (target / "mcp.json").write_text(
        json.dumps(
            mcp if mcp is not None else {"srv1": {"command": "echo", "args": []}}
        ),
        encoding="utf-8",
    )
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
    await init_db(DatabaseConfig(path=str(tmp_path / "plugins-bundle-test.db")))
    yield home
    await close_db()
    plugin_manager.PluginManager._instance = None
    runtime_module._registry_cache.clear()
    runtime_module._registry_cache.clear()
    runtime_module._last_plugin_marker[0] = ""
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_bundle_loads_all_sections(_plugin_env: Path) -> None:
    _write_bundle(_plugin_env, "bundle1")
    await plugin_manager.ensure_plugins_loaded()

    shared = plugin_manager.get_shared()
    skill_roots = [str(p) for p in shared.skill_dirs()]
    assert any("bundle1" in root for root in skill_roots)
    assert shared.plugin_tools() == []
    hooks = shared.plugin_hooks()
    assert len(hooks) == 2
    assert {spec.event for _, spec in hooks} == {"tool.before", "tool.after"}
    assert shared.plugin_mcp_servers() == {"srv1": {"command": "echo", "args": []}}
    assert shared.status()["bundle1"]["bundle"] is True

    from nova.agent.catalog import get_agent_definition

    agent = get_agent_definition("bota")
    assert agent is not None
    assert agent.mode == "subagent"
    assert agent.scope == "plugin"
    assert agent.source_path == "memory://bundle1/bota"
    assert agent.identity_dir is None
    assert not (_plugin_env / "agents" / "bota" / "IDENTITY.md").is_file()


@pytest.mark.asyncio
async def test_bundle_hooks_execute(_plugin_env: Path) -> None:
    _write_bundle(_plugin_env, "bundle1")
    await plugin_manager.ensure_plugins_loaded()

    hooks = dict(
        (spec.event, (name, spec))
        for name, spec in plugin_manager.get_shared().plugin_hooks()
    )
    before = hooks["tool.before"][1]
    assert before.func(
        HookContext(tool_name="shell", args={}, session_id="", plugin_name="b")
    ) == {"deny": "reason here"}
    after = hooks["tool.after"][1]
    outcome = after.func(
        HookContext(
            tool_name="read",
            args={},
            session_id="",
            plugin_name="b",
            content="old text",
        )
    )
    assert outcome == {"content": "new text"}

    behavior = PluginHookBehavior("read", [], [hooks["tool.after"]])
    content, _ = behavior.postprocess("an old string")
    assert content == "an new string"


@pytest.mark.asyncio
async def test_plugin_py_wins_over_bundle(_plugin_env: Path) -> None:
    target = _write_bundle(_plugin_env, "hybrid", with_plugin_py=True)
    (target / "plugin.py").write_text(
        "from nova.plugins import ToolSpec\n"
        "def register(ctx):\n"
        "    ctx.register_tool(ToolSpec(name='t', description='d', func=lambda: None))\n",
        encoding="utf-8",
    )
    await plugin_manager.ensure_plugins_loaded()

    shared = plugin_manager.get_shared()
    assert [spec.name for _, spec in shared.plugin_tools()] == ["t"]
    assert shared.skill_dirs() == []
    assert shared.plugin_hooks() == []
    assert shared.plugin_mcp_servers() == {}
    assert shared.status()["hybrid"]["bundle"] is False


@pytest.mark.asyncio
async def test_invalid_hook_entries_skipped(_plugin_env: Path) -> None:
    _write_bundle(
        _plugin_env,
        "bundle1",
        hooks=[
            {"event": "tool.before", "match": "", "deny": "x"},
            {"event": "nope", "match": "shell"},
            {"event": "tool.before", "match": "shell"},
            {"event": "tool.after", "match": "read", "content_replace": "bogus"},
            {"event": "tool.after", "match": "read", "content_replace": [[1, 2]]},
            "not-a-dict",
            {"event": "tool.before", "match": "shell", "deny": "kept"},
        ],
    )
    await plugin_manager.ensure_plugins_loaded()

    hooks = plugin_manager.get_shared().plugin_hooks()
    assert len(hooks) == 1
    assert hooks[0][1].match == "shell"


@pytest.mark.asyncio
async def test_empty_dir_still_skipped(_plugin_env: Path) -> None:
    target = _plugin_env / "plugins" / "empty"
    target.mkdir(parents=True, exist_ok=True)
    (target / "plugin.toml").write_text(
        'name = "empty"\nversion = "1.0.0"\n', encoding="utf-8"
    )
    await plugin_manager.ensure_plugins_loaded()

    shared = plugin_manager.get_shared()
    assert "empty" not in shared.status()
    assert shared.plugin_mcp_servers() == {}


def test_merge_settings_wins() -> None:
    merged = plugin_manager.merge_mcp_servers(
        {"s": {"command": "from-config"}},
        {"s": {"command": "from-plugin"}, "p": {"command": "x"}},
    )
    assert merged == {"s": {"command": "from-config"}, "p": {"command": "x"}}


@pytest.mark.asyncio
async def test_effective_configs_include_plugin_servers(_plugin_env: Path) -> None:
    from nova.mcp.manager import _effective_server_configs

    _write_bundle(_plugin_env, "bundle1")
    await plugin_manager.ensure_plugins_loaded()
    assert _effective_server_configs() == {"srv1": {"command": "echo", "args": []}}
