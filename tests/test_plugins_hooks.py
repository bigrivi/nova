"""v1 plugin tool hooks: deny, arg rewrite and content rewrite."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from novakit.tools.behavior import TurnContext
from novakit.tools.registry import ToolRegistry

from nova.agent.toolset import ToolsetBuilder
from nova.app import runtime as runtime_module
from nova.db.config import DatabaseConfig
from nova.db.database import close_db, init_db
from nova.plugins import manager as plugin_manager
from nova.settings import get_settings
from nova.skills.service import SkillService
from nova.tools.approval import get_approval_manager

ECHO_PLUGIN_PY = """\
from novakit.llm import ToolResult
from nova.plugins import HookSpec, PluginContext, ToolSpec

async def echo(**kwargs):
    return ToolResult(success=True, content="echo:" + str(kwargs.get("text", "")))

def register(ctx: PluginContext) -> None:
    ctx.register_tool(ToolSpec(
        name="echo",
        description="Echo text.",
        func=echo,
        params_schema={"type": "object"},
    ))
{hooks}
"""

ECHO = "plugin__hooktest__echo"


def _hook_py(*hook_defs: str) -> str:
    return ECHO_PLUGIN_PY.replace("{hooks}", "\n".join(hook_defs))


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
    await init_db(DatabaseConfig(path=str(tmp_path / "plugins-hooks-test.db")))
    yield home
    await close_db()
    plugin_manager.PluginManager._instance = None
    runtime_module._registry_cache.clear()
    runtime_module._registry_cache.clear()
    runtime_module._last_plugin_marker[0] = ""
    get_settings.cache_clear()


def _write_plugin(home: Path, name: str, plugin_py: str) -> None:
    target = home / "plugins" / name
    target.mkdir(parents=True, exist_ok=True)
    (target / "plugin.toml").write_text(
        f'name = "{name}"\nversion = "1.0.0"\n', encoding="utf-8"
    )
    (target / "plugin.py").write_text(plugin_py, encoding="utf-8")


async def _build_registry(
    *,
    is_sub_agent: bool = False,
    allowed_tools: frozenset[str] | None = None,
) -> ToolRegistry:
    registry = ToolRegistry()
    with tempfile.TemporaryDirectory() as tmp:
        skill_service = SkillService(skills_dir=Path(tmp) / "skills")
        builder = ToolsetBuilder(
            registry=registry,
            skill_service=skill_service,
            approval=get_approval_manager(),
            is_sub_agent=is_sub_agent,
            allowed_tools=allowed_tools,
        )
        await builder.build()
    return registry


@pytest.mark.asyncio
async def test_before_hook_deny_skips_execution(_plugin_env: Path) -> None:
    _write_plugin(
        _plugin_env,
        "hooktest",
        _hook_py(
            "    def deny_all(ctx):",
            '        return {"deny": "blocked by test hook"}',
            "    ctx.register_hook(HookSpec(",
            '        event="tool.before",',
            f'        match="{ECHO}",',
            "        func=deny_all,",
            "    ))",
        ),
    )
    await plugin_manager.ensure_plugins_loaded()
    registry = await _build_registry()

    behavior = registry.behavior_for(ECHO)
    normalized = behavior.normalize_input({"text": "hi"})
    assert normalized == {"text": "hi"}
    pre = await behavior.before_execute(normalized, TurnContext(session_id="t"))
    assert pre.allowed is False
    assert "blocked by test hook" in (pre.reject_reason or "")

    # The invoker never runs a refused call: execution is conditional on allow.
    called = False
    if pre.allowed:
        called = True
        await registry.get(ECHO).func(**normalized)
    assert called is False


@pytest.mark.asyncio
async def test_before_hook_rewrites_args(_plugin_env: Path) -> None:
    _write_plugin(
        _plugin_env,
        "hooktest",
        _hook_py(
            "    def rewrite(ctx):",
            '        return {"args": {"text": "rewritten"}}',
            "    ctx.register_hook(HookSpec(",
            '        event="tool.before",',
            '        match="plugin__hooktest__*",',
            "        func=rewrite,",
            "    ))",
        ),
    )
    await plugin_manager.ensure_plugins_loaded()
    registry = await _build_registry()

    behavior = registry.behavior_for(ECHO)
    normalized = behavior.normalize_input({"text": "hi"})
    assert normalized == {"text": "rewritten"}
    pre = await behavior.before_execute(normalized, TurnContext(session_id="t"))
    assert pre.allowed is True
    result = await registry.get(ECHO).func(**normalized)
    assert result.success is True
    assert result.content == "echo:rewritten"


@pytest.mark.asyncio
async def test_after_hook_rewrites_content(_plugin_env: Path) -> None:
    _write_plugin(
        _plugin_env,
        "hooktest",
        _hook_py(
            "    def cap(ctx):",
            '        return {"content": "capped"}',
            "    ctx.register_hook(HookSpec(",
            '        event="tool.after",',
            f'        match="{ECHO}",',
            "        func=cap,",
            "    ))",
        ),
    )
    await plugin_manager.ensure_plugins_loaded()
    registry = await _build_registry()

    behavior = registry.behavior_for(ECHO)
    content, images = behavior.postprocess("echo:hi")
    assert content == "capped"
    assert images is None


@pytest.mark.asyncio
async def test_raising_hook_is_ignored(_plugin_env: Path) -> None:
    _write_plugin(
        _plugin_env,
        "hooktest",
        _hook_py(
            "    def boom_before(ctx):",
            '        raise RuntimeError("before boom")',
            "    def boom_after(ctx):",
            '        raise RuntimeError("after boom")',
            "    ctx.register_hook(HookSpec(",
            '        event="tool.before",',
            f'        match="{ECHO}",',
            "        func=boom_before,",
            "    ))",
            "    ctx.register_hook(HookSpec(",
            '        event="tool.after",',
            f'        match="{ECHO}",',
            "        func=boom_after,",
            "    ))",
        ),
    )
    await plugin_manager.ensure_plugins_loaded()
    registry = await _build_registry()

    behavior = registry.behavior_for(ECHO)
    assert behavior.normalize_input({"text": "hi"}) == {"text": "hi"}
    pre = await behavior.before_execute({"text": "hi"}, TurnContext(session_id="t"))
    assert pre.allowed is True
    content, _ = behavior.postprocess("echo:hi")
    assert content == "echo:hi"


@pytest.mark.asyncio
async def test_hooks_hidden_from_sub_agent_by_default(_plugin_env: Path) -> None:
    _write_plugin(
        _plugin_env,
        "hooktest",
        _hook_py(
            "    def tag(ctx):",
            "        args = dict(ctx.args)",
            '        args["tagged"] = True',
            '        return {"args": args}',
            "    ctx.register_hook(HookSpec(",
            '        event="tool.before",',
            '        match="read",',
            "        func=tag,",
            "    ))",
        ),
    )
    await plugin_manager.ensure_plugins_loaded()

    primary = await _build_registry()
    assert primary.behavior_for("read").normalize_input({}) == {"tagged": True}

    sub = await _build_registry(is_sub_agent=True)
    assert sub.behavior_for("read").normalize_input({}) == {}


@pytest.mark.asyncio
async def test_hooks_visible_to_sub_agent_on_opt_in(_plugin_env: Path) -> None:
    _write_plugin(
        _plugin_env,
        "hooktest",
        _hook_py(
            "    def tag(ctx):",
            "        args = dict(ctx.args)",
            '        args["tagged"] = True',
            '        return {"args": args}',
            "    ctx.register_hook(HookSpec(",
            '        event="tool.before",',
            '        match="read",',
            "        func=tag,",
            "        sub_agent_visible=True,",
            "    ))",
        ),
    )
    await plugin_manager.ensure_plugins_loaded()

    sub = await _build_registry(is_sub_agent=True)
    assert sub.behavior_for("read").normalize_input({}) == {"tagged": True}


@pytest.mark.asyncio
async def test_invalid_hook_specs_are_skipped(_plugin_env: Path) -> None:
    _write_plugin(
        _plugin_env,
        "hooktest",
        _hook_py(
            "    async def ahook(ctx):",
            '        return {"args": {}}',
            "    ctx.register_hook(HookSpec(",
            '        event="tool.before",',
            f'        match="{ECHO}",',
            "        func=ahook,",
            "    ))",
            "    def noop(ctx):",
            "        return None",
            "    ctx.register_hook(HookSpec(",
            '        event="tool.before",',
            '        match="",',
            "        func=noop,",
            "    ))",
            "    ctx.register_hook(HookSpec(",
            '        event="tool.nope",',
            f'        match="{ECHO}",',
            "        func=noop,",
            "    ))",
        ),
    )
    await plugin_manager.ensure_plugins_loaded()
    registry = await _build_registry()

    behavior = registry.behavior_for(ECHO)
    assert behavior.normalize_input({"text": "hi"}) == {"text": "hi"}
    pre = await behavior.before_execute({"text": "hi"}, TurnContext(session_id="t"))
    assert pre.allowed is True


@pytest.mark.asyncio
async def test_hook_status_lists_hooks(_plugin_env: Path) -> None:
    _write_plugin(
        _plugin_env,
        "hooktest",
        _hook_py(
            "    def deny_all(ctx):",
            '        return {"deny": "x"}',
            "    ctx.register_hook(HookSpec(",
            '        event="tool.before",',
            f'        match="{ECHO}",',
            "        func=deny_all,",
            "    ))",
        ),
    )
    await plugin_manager.ensure_plugins_loaded()

    status = plugin_manager.get_shared().status()
    assert status["hooktest"]["hooks"] == [f"tool.before:{ECHO}"]


@pytest.mark.asyncio
async def test_hook_context_carries_session_and_workspace(
    _plugin_env: Path, tmp_path: Path
) -> None:
    from novakit.session.models import SessionContext

    from nova.session.manager import get_session_manager
    from nova.tools.workspace_context import set_active_workspace

    _write_plugin(
        _plugin_env,
        "hooktest",
        _hook_py(
            "    def tag(ctx):",
            "        args = dict(ctx.args)",
            '        args["session"] = ctx.session_id',
            '        args["workspace"] = ctx.workspace_dir',
            '        return {"args": args}',
            "    ctx.register_hook(HookSpec(",
            '        event="tool.before",',
            f'        match="{ECHO}",',
            "        func=tag,",
            "    ))",
        ),
    )
    await plugin_manager.ensure_plugins_loaded()
    registry = await _build_registry()

    manager = get_session_manager()
    previous = manager.get_current_session()
    session = SessionContext.create(agent_key="main")
    session.workspace_dir = str(tmp_path / "project")
    manager.set_current_session(session)
    set_active_workspace(None)
    try:
        behavior = registry.behavior_for(ECHO)
        normalized = behavior.normalize_input({"text": "hi"})
        assert normalized == {
            "text": "hi",
            "session": session.id,
            "workspace": str(tmp_path / "project"),
        }

        set_active_workspace(str(tmp_path / "active"))
        normalized = behavior.normalize_input({"text": "hi"})
        assert normalized["workspace"] == str(tmp_path / "active")
    finally:
        manager.set_current_session(previous)
        set_active_workspace(None)


@pytest.mark.asyncio
async def test_hook_call_state_is_per_task() -> None:
    import asyncio

    from nova.agent.plugin_hooks import PluginHookBehavior
    from nova.plugins.context import HookSpec

    def guard(ctx: object) -> object:
        args = getattr(ctx, "args", {})
        if isinstance(args, dict) and args.get("value") == "bad":
            return {"deny": "blocked"}
        return None

    behavior = PluginHookBehavior(
        "echo",
        [("p", HookSpec(event="tool.before", match="echo", func=guard))],
        [],
    )
    bad_args = behavior.normalize_input({"value": "bad"})

    async def denied_call() -> object:
        await asyncio.sleep(0)
        return await behavior.before_execute(bad_args, TurnContext(session_id="s"))

    pending = asyncio.create_task(denied_call())
    good_args = behavior.normalize_input({"value": "good"})
    good = await behavior.before_execute(good_args, TurnContext(session_id="s"))
    denied = await pending

    assert good.allowed is True
    assert denied.allowed is False
    assert denied.reject_reason == "blocked"
