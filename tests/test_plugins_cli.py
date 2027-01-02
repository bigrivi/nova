"""nova plugins CLI: list / install / remove / reload."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio

from nova.app import runtime as runtime_module
from nova.cli import plugins as plugins_cli
from nova.db.config import DatabaseConfig
from nova.db.database import close_db, init_db
from nova.plugins import manager as plugin_manager
from nova.settings import get_settings

PLUGIN_PY = """\
from nova.plugins import PluginContext, AgentSpec

def register(ctx: PluginContext) -> None:
    ctx.register_agent(AgentSpec(
        key="cli-helper",
        name="CLI Helper",
        description="Seeded by the plugins CLI test",
        posture="read_only",
        identity_md="# CLI Helper\\n",
    ))
"""

MANIFEST = 'name = "NAME"\nversion = "1.2.3"\n'


def _write_source(base: Path, name: str) -> Path:
    src = base / f"{name}-src"
    src.mkdir(parents=True, exist_ok=True)
    (src / "plugin.toml").write_text(MANIFEST.replace("NAME", name), encoding="utf-8")
    (src / "plugin.py").write_text(PLUGIN_PY, encoding="utf-8")
    return src


@pytest_asyncio.fixture(autouse=True)
async def _plugin_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    home = tmp_path / "cli-home"
    (home / "plugins").mkdir(parents=True, exist_ok=True)
    (home / "config.json").write_text(json.dumps({"providers": {}}), encoding="utf-8")
    monkeypatch.setenv("NOVA_HOME", str(home))
    get_settings.cache_clear()
    plugin_manager.PluginManager._instance = None
    runtime_module._registry_cache.clear()
    runtime_module._registry_cache.clear()
    runtime_module._last_plugin_marker[0] = ""
    await init_db(DatabaseConfig(path=str(tmp_path / "plugins-cli.db")))
    yield home
    await close_db()
    plugin_manager.PluginManager._instance = None
    runtime_module._registry_cache.clear()
    runtime_module._registry_cache.clear()
    runtime_module._last_plugin_marker[0] = ""
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_list_empty_returns_zero(_plugin_env: Path) -> None:
    out = io.StringIO()
    code = await plugins_cli.list_plugins(get_settings(), False, out=out)
    assert code == 0
    assert "no plugins installed" in out.getvalue()


@pytest.mark.asyncio
async def test_list_json_reports_installed(_plugin_env: Path) -> None:
    settings = get_settings()
    src = _write_source(_plugin_env, "demo")
    assert (
        await plugins_cli.install_plugin(
            str(src), settings, False, out=io.StringIO(), err=io.StringIO()
        )
        == 0
    )
    out = io.StringIO()
    code = await plugins_cli.list_plugins(settings, True, out=out)
    assert code == 0
    rows = json.loads(out.getvalue())
    assert rows[0]["name"] == "demo"
    assert rows[0]["status"] == "active"


@pytest.mark.asyncio
async def test_install_local_dir_and_force(_plugin_env: Path) -> None:
    settings = get_settings()
    src = _write_source(_plugin_env, "demo")
    assert (
        await plugins_cli.install_plugin(
            str(src), settings, False, out=io.StringIO(), err=io.StringIO()
        )
        == 0
    )
    dest = settings.home / "plugins" / "demo"
    assert (dest / "plugin.toml").is_file()
    assert (dest / "plugin.py").is_file()
    assert (
        await plugins_cli.install_plugin(
            str(src), settings, False, out=io.StringIO(), err=io.StringIO()
        )
        != 0
    )
    assert (
        await plugins_cli.install_plugin(
            str(src), settings, True, out=io.StringIO(), err=io.StringIO()
        )
        == 0
    )


@pytest.mark.asyncio
async def test_install_zip(_plugin_env: Path) -> None:
    settings = get_settings()
    src = _write_source(_plugin_env, "zipped")
    archive = _plugin_env / "zipped.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.write(src / "plugin.toml", "zipped/plugin.toml")
        zf.write(src / "plugin.py", "zipped/plugin.py")
    code = await plugins_cli.install_plugin(
        str(archive), settings, False, out=io.StringIO(), err=io.StringIO()
    )
    assert code == 0
    assert (settings.home / "plugins" / "zipped" / "plugin.py").is_file()


@pytest.mark.asyncio
async def test_remove_cleans_defined_agent_and_sidecar(_plugin_env: Path) -> None:
    from nova.agent.catalog import get_agent_definition

    settings = get_settings()
    src = _write_source(_plugin_env, "demo")
    assert (
        await plugins_cli.install_plugin(
            str(src), settings, False, out=io.StringIO(), err=io.StringIO()
        )
        == 0
    )
    await plugin_manager.ensure_plugins_loaded()
    definition = get_agent_definition("cli-helper")
    assert definition is not None
    assert definition.scope == "plugin"
    assert not (settings.home / "agents" / "cli-helper" / "IDENTITY.md").is_file()
    sidecar = settings.home / "plugins" / ".seeded" / "demo.json"
    assert sidecar.is_file()
    code = await plugins_cli.remove_plugin(
        "demo", settings, False, out=io.StringIO(), err=io.StringIO()
    )
    assert code == 0
    await plugin_manager.reload_plugins()
    assert get_agent_definition("cli-helper") is None
    assert not (settings.home / "agents" / "cli-helper").exists()
    assert not sidecar.exists()
    assert not (settings.home / "plugins" / "demo").exists()


@pytest.mark.asyncio
async def test_remove_keep_agents_leaves_agent(
    _plugin_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NOVA_PLUGIN_MEMORY_AGENTS", "0")
    from nova.agent.catalog import get_agent_definition

    settings = get_settings()
    src = _write_source(_plugin_env, "demo")
    assert (
        await plugins_cli.install_plugin(
            str(src), settings, False, out=io.StringIO(), err=io.StringIO()
        )
        == 0
    )
    await plugin_manager.ensure_plugins_loaded()
    code = await plugins_cli.remove_plugin(
        "demo", settings, True, out=io.StringIO(), err=io.StringIO()
    )
    assert code == 0
    assert not (settings.home / "plugins" / "demo").exists()
    assert get_agent_definition("cli-helper") is not None


@pytest.mark.asyncio
async def test_remove_missing_returns_nonzero(_plugin_env: Path) -> None:
    code = await plugins_cli.remove_plugin(
        "nope", get_settings(), False, out=io.StringIO(), err=io.StringIO()
    )
    assert code != 0


TOOL_PLUGIN_PY = """\
from nova.plugins import PluginContext, ToolSpec


def _run() -> str:
    return "ok"


def register(ctx: PluginContext) -> None:
    ctx.register_tool(ToolSpec(
        name="helper-tool", description="Helps in tests", func=_run,
    ))
"""

TOOL_PLUGIN_PY_V2 = """\
from nova.plugins import HookSpec, PluginContext, ToolSpec


def _run() -> str:
    return "ok"


def _hook(hctx: object) -> None:
    return None


def register(ctx: PluginContext) -> None:
    ctx.register_tool(ToolSpec(
        name="helper-tool", description="Helps in tests", func=_run,
    ))
    ctx.register_tool(ToolSpec(
        name="second-tool",
        description="Added in v2",
        func=_run,
        requires_approval=True,
    ))
    ctx.register_hook(HookSpec(
        event="tool.before", match="helper-*", func=_hook,
    ))
"""

PROMPT_ONLY_PY = """\
from nova.plugins import PluginContext, PromptSection


def register(ctx: PluginContext) -> None:
    ctx.register_prompt_section(
        PromptSection(slot="after_identity", markdown="Be concise.")
    )
"""


def _write_source_with(base: Path, name: str, module: str) -> Path:
    src = base / f"{name}-src"
    src.mkdir(parents=True, exist_ok=True)
    (src / "plugin.toml").write_text(MANIFEST.replace("NAME", name), encoding="utf-8")
    (src / "plugin.py").write_text(module, encoding="utf-8")
    return src


@pytest.mark.asyncio
async def test_install_tool_plugin_needs_consent(_plugin_env: Path) -> None:
    settings = get_settings()
    src = _write_source_with(_plugin_env, "tooled", TOOL_PLUGIN_PY)
    out, err = io.StringIO(), io.StringIO()
    code = await plugins_cli.install_plugin(str(src), settings, False, out=out, err=err)
    assert code != 0
    assert not (settings.home / "plugins" / "tooled").exists()
    assert "helper-tool" in out.getvalue()
    assert "--consent" in err.getvalue()
    out, err = io.StringIO(), io.StringIO()
    assert (
        await plugins_cli.install_plugin(
            str(src), settings, False, True, out=out, err=err
        )
        == 0
    )
    assert (settings.home / "plugins" / "tooled" / "plugin.py").is_file()


@pytest.mark.asyncio
async def test_install_update_reports_added_capabilities(
    _plugin_env: Path,
) -> None:
    settings = get_settings()
    src = _write_source_with(_plugin_env, "tooled", TOOL_PLUGIN_PY)
    assert (
        await plugins_cli.install_plugin(
            str(src),
            settings,
            False,
            True,
            out=io.StringIO(),
            err=io.StringIO(),
        )
        == 0
    )
    (src / "plugin.py").write_text(TOOL_PLUGIN_PY_V2, encoding="utf-8")
    out, err = io.StringIO(), io.StringIO()
    assert (
        await plugins_cli.install_plugin(
            str(src), settings, True, True, out=out, err=err
        )
        == 0
    )
    report = out.getvalue()
    assert "second-tool" in report
    assert "tool.before:helper-*" in report
    assert "新增" in report


@pytest.mark.asyncio
async def test_install_prompt_only_needs_no_consent(
    _plugin_env: Path,
) -> None:
    settings = get_settings()
    src = _write_source_with(_plugin_env, "quiet", PROMPT_ONLY_PY)
    assert (
        await plugins_cli.install_plugin(
            str(src), settings, False, out=io.StringIO(), err=io.StringIO()
        )
        == 0
    )
    assert (settings.home / "plugins" / "quiet" / "plugin.py").is_file()


@pytest.mark.asyncio
async def test_reload_loads_installed_plugin(_plugin_env: Path) -> None:
    from nova.agent.catalog import get_agent_definition

    settings = get_settings()
    src = _write_source(_plugin_env, "demo")
    assert (
        await plugins_cli.install_plugin(
            str(src), settings, False, out=io.StringIO(), err=io.StringIO()
        )
        == 0
    )
    out, err = io.StringIO(), io.StringIO()
    code = await plugins_cli.reload_plugins(settings, False, out=out, err=err)
    assert code == 0
    assert "demo" in out.getvalue()
    assert get_agent_definition("cli-helper") is not None


def _write_bundle_source(base: Path, name: str, *, with_hooks: bool = True) -> Path:
    src = base / f"{name}-bundle"
    skill = src / "skills" / "hello"
    skill.mkdir(parents=True, exist_ok=True)
    (skill / "SKILL.md").write_text(
        "---\nname: hello\ndescription: Hello skill.\n---\n\n# Hello\n",
        encoding="utf-8",
    )
    (src / "plugin.toml").write_text(MANIFEST.replace("NAME", name), encoding="utf-8")
    if with_hooks:
        (src / "hooks.json").write_text(
            json.dumps(
                [
                    {
                        "event": "tool.after",
                        "match": "read",
                        "content_replace": [["a", "b"]],
                    }
                ]
            ),
            encoding="utf-8",
        )
        (src / "mcp.json").write_text(
            json.dumps({"bundle-mcp": {"command": "echo", "args": []}}),
            encoding="utf-8",
        )
    return src


@pytest.mark.asyncio
async def test_install_bundle_needs_consent_and_skips_plugin_py(
    _plugin_env: Path,
) -> None:
    settings = get_settings()
    src = _write_bundle_source(_plugin_env, "bundled")
    out, err = io.StringIO(), io.StringIO()
    code = await plugins_cli.install_plugin(str(src), settings, False, out=out, err=err)
    assert code != 0
    assert not (settings.home / "plugins" / "bundled").exists()
    assert "tool.after:read" in out.getvalue()
    assert "bundle-mcp" in out.getvalue()
    assert "--consent" in err.getvalue()

    out, err = io.StringIO(), io.StringIO()
    assert (
        await plugins_cli.install_plugin(
            str(src), settings, False, True, out=out, err=err
        )
        == 0
    )
    dest = settings.home / "plugins" / "bundled"
    assert (dest / "plugin.toml").is_file()
    assert not (dest / "plugin.py").exists()
    assert (dest / "skills" / "hello" / "SKILL.md").is_file()

    out, err = io.StringIO(), io.StringIO()
    code = await plugins_cli.validate_plugins(str(dest), settings, out=out, err=err)
    assert code == 0
    assert "PASS bundled" in out.getvalue()


@pytest.mark.asyncio
async def test_install_bundle_skills_only_needs_no_consent(
    _plugin_env: Path,
) -> None:
    settings = get_settings()
    src = _write_bundle_source(_plugin_env, "skillonly", with_hooks=False)
    code = await plugins_cli.install_plugin(
        str(src),
        settings,
        False,
        out=io.StringIO(),
        err=io.StringIO(),
    )
    assert code == 0
    assert (
        settings.home / "plugins" / "skillonly" / "skills" / "hello" / "SKILL.md"
    ).is_file()


@pytest.mark.asyncio
async def test_bundle_mcp_change_requires_consent_on_update(
    _plugin_env: Path,
) -> None:
    settings = get_settings()
    src = _write_bundle_source(_plugin_env, "bundled")
    assert (
        await plugins_cli.install_plugin(
            str(src), settings, False, True, out=io.StringIO(), err=io.StringIO()
        )
        == 0
    )
    (src / "mcp.json").write_text(
        json.dumps({"bundle-mcp": {"command": "ls", "args": []}}),
        encoding="utf-8",
    )
    out, err = io.StringIO(), io.StringIO()
    code = await plugins_cli.install_plugin(
        str(src), settings, True, False, out=out, err=err
    )
    assert code != 0
    assert "变更 mcp: bundle-mcp" in out.getvalue()
    assert "--consent" in err.getvalue()
    assert (
        await plugins_cli.install_plugin(
            str(src), settings, True, True, out=io.StringIO(), err=io.StringIO()
        )
        == 0
    )


@pytest.mark.asyncio
async def test_validate_rejects_directory_without_code_or_bundle(
    _plugin_env: Path,
) -> None:
    path = _plugin_env / "empty-plugin"
    path.mkdir()
    (path / "plugin.toml").write_text(
        MANIFEST.replace("NAME", "empty-plugin"), encoding="utf-8"
    )
    out, err = io.StringIO(), io.StringIO()
    code = await plugins_cli.validate_plugins(
        str(path), get_settings(), out=out, err=err
    )
    assert code != 0
    assert "plugin.py is missing and no bundle files found" in out.getvalue()


@pytest.mark.asyncio
async def test_validate_reports_malformed_bundle_hooks(_plugin_env: Path) -> None:
    src = _write_bundle_source(_plugin_env, "brokenbundle")
    (src / "hooks.json").write_text(
        json.dumps([{"event": "tool.after", "match": "read"}]), encoding="utf-8"
    )
    out, err = io.StringIO(), io.StringIO()
    code = await plugins_cli.validate_plugins(
        str(src), get_settings(), out=out, err=err
    )
    assert code != 0
    assert "FAIL brokenbundle" in out.getvalue()
    assert "content_replace" in out.getvalue()


@pytest.mark.asyncio
async def test_install_and_remove_leave_existing_user_agents_untouched(
    _plugin_env: Path,
) -> None:
    settings = get_settings()
    plugin_py = """\
from nova.plugins import AgentSpec, PluginContext

def register(ctx: PluginContext) -> None:
    ctx.register_agent(AgentSpec(
        key="cli-helper", name="Plugin Helper", identity_md="plugin",
    ))
    ctx.register_agent(AgentSpec(
        key="seeded-only", name="Seeded Only", identity_md="seeded",
    ))
"""
    src = _plugin_env / "agents-src"
    src.mkdir()
    (src / "plugin.toml").write_text(
        MANIFEST.replace("NAME", "agents"), encoding="utf-8"
    )
    (src / "plugin.py").write_text(plugin_py, encoding="utf-8")

    user_agent = settings.home / "agents" / "cli-helper" / "IDENTITY.md"
    user_agent.parent.mkdir(parents=True, exist_ok=True)
    user_agent.write_text("---\nname: Mine\n---\n\nmy user agent\n", encoding="utf-8")
    main_agent = settings.home / "agents" / "main" / "IDENTITY.md"
    main_agent.parent.mkdir(parents=True, exist_ok=True)
    main_agent.write_text("---\nname: Nova\n---\n\nmain agent\n", encoding="utf-8")
    main_before = main_agent.read_text(encoding="utf-8")

    assert (
        await plugins_cli.install_plugin(
            str(src), settings, False, out=io.StringIO(), err=io.StringIO()
        )
        == 0
    )
    await plugin_manager.reload_plugins()
    assert user_agent.read_text(encoding="utf-8").strip().endswith("my user agent")
    assert main_agent.read_text(encoding="utf-8") == main_before
    assert not (settings.home / "agents" / "seeded-only" / "IDENTITY.md").is_file()

    from nova.agent.catalog import get_agent_definition

    seeded = get_agent_definition("seeded-only")
    assert seeded is not None and seeded.scope == "plugin"
    assert get_agent_definition("cli-helper").scope == "user"  # type: ignore[union-attr]

    sidecar = json.loads(
        (settings.home / "plugins" / ".seeded" / "agents.json").read_text(
            encoding="utf-8"
        )
    )
    assert sidecar["agents"] == []
    assert sidecar["adopted"] == ["cli-helper"]

    assert (
        await plugins_cli.remove_plugin(
            "agents", settings, False, out=io.StringIO(), err=io.StringIO()
        )
        == 0
    )
    await plugin_manager.reload_plugins()
    assert user_agent.read_text(encoding="utf-8").strip().endswith("my user agent")
    assert main_agent.read_text(encoding="utf-8") == main_before
    assert not (settings.home / "agents" / "seeded-only").exists()
    assert get_agent_definition("seeded-only") is None


@pytest.mark.asyncio
async def test_new_scaffolds_panel_plugin_and_validates(
    _plugin_env: Path,
) -> None:
    settings = get_settings()
    dest = _plugin_env / "example-todo"
    out, err = io.StringIO(), io.StringIO()
    code = await plugins_cli.new_plugin(
        "example-todo", settings, dest, out=out, err=err
    )
    assert code == 0, err.getvalue()
    for relative in (
        "plugin.toml",
        "plugin.py",
        "skills/example-todo/SKILL.md",
        "tests/test_plugin.py",
    ):
        assert (dest / relative).is_file()
    manifest = (dest / "plugin.toml").read_text(encoding="utf-8")
    assert "[[contributions.ui]]" in manifest
    module = (dest / "plugin.py").read_text(encoding="utf-8")
    assert 'register_route("GET", "/items"' in module
    assert 'register_route("POST", "/items/{item_id}/done"' in module
    assert "register_ui_panel(" in module
    assert 'slot="side-panel"' in module
    assert 'kind="list"' in module
    assert 'ctx.publish_plugin("items-changed"' in module
    assert "retained=True" in module
    out = io.StringIO()
    assert await plugins_cli.validate_plugins(str(dest), settings, out=out) == 0, (
        out.getvalue()
    )
    assert "PASS example-todo" in out.getvalue()


@pytest.mark.asyncio
async def test_new_refuses_existing_dir(_plugin_env: Path) -> None:
    settings = get_settings()
    dest = _plugin_env / "example-todo"
    assert (
        await plugins_cli.new_plugin(
            "example-todo", settings, dest, out=io.StringIO(), err=io.StringIO()
        )
        == 0
    )
    err = io.StringIO()
    code = await plugins_cli.new_plugin(
        "example-todo", settings, dest, out=io.StringIO(), err=err
    )
    assert code != 0
    assert "exists" in err.getvalue()


BAD_CONTRIBUTIONS_TOML = """\
name = "badpanel"
version = "1.0.0"

[[contributions.ui]]
id = "bad-kind"
slot = "side-panel"
kind = "hologram"

[[contributions.ui]]
id = "bad-slot"
slot = "nowhere"
kind = "list"

[[contributions.ui]]
slot = "side-panel"
kind = "list"

[[contributions.ui]]
id = "bad-route"
slot = "side-panel"
kind = "list"
[contributions.ui.data]
route = "https://evil.example/items"

[[contributions.ui]]
id = "bad-action"
slot = "side-panel"
kind = "list"
[contributions.ui.data]
route = "/items"
[[contributions.ui.actions]]
id = "go"
label = "Go"
route = "/items/../secret"
method = "TELEPORT"
scope = "item"
"""


@pytest.mark.asyncio
async def test_validate_rejects_bad_contributions(_plugin_env: Path) -> None:
    target = _plugin_env / "badpanel"
    target.mkdir()
    (target / "plugin.toml").write_text(BAD_CONTRIBUTIONS_TOML, encoding="utf-8")
    (target / "plugin.py").write_text(PROMPT_ONLY_PY, encoding="utf-8")
    out, err = io.StringIO(), io.StringIO()
    code = await plugins_cli.validate_plugins(
        str(target), get_settings(), out=out, err=err
    )
    text = out.getvalue()
    assert code != 0
    assert "FAIL badpanel" in text
    assert "contributions.ui[0].kind" in text
    assert "contributions.ui[1].slot" in text
    assert "contributions.ui[2].id" in text
    assert "contributions.ui[3].data.route" in text
    assert "contributions.ui[4].actions[0].route" in text
    assert "contributions.ui[4].actions[0].method" in text


@pytest.mark.asyncio
async def test_validate_does_not_execute_register(_plugin_env: Path) -> None:
    target = _plugin_env / "explosive"
    target.mkdir()
    (target / "plugin.toml").write_text(
        MANIFEST.replace("NAME", "explosive"), encoding="utf-8"
    )
    (target / "plugin.py").write_text(
        "import no_such_module_xyz  # would fail if imported\n"
        "\n"
        "def register(ctx) -> None:\n"
        "    raise RuntimeError('boom')\n",
        encoding="utf-8",
    )
    out, err = io.StringIO(), io.StringIO()
    code = await plugins_cli.validate_plugins(
        str(target), get_settings(), out=out, err=err
    )
    assert code == 0, out.getvalue()
    assert "PASS explosive" in out.getvalue()


SHARED_AGENT_PY = """\
from nova.plugins import AgentSpec, PluginContext


def register(ctx: PluginContext) -> None:
    ctx.register_agent(AgentSpec(
        key="shared-agent",
        name="Shared Agent",
        description="Registered by two plugins in the doctor test",
        posture="read_only",
        identity_md="# Shared Agent\\nShared body.\\n",
    ))
__EXTRA__
"""


@pytest.mark.asyncio
async def test_doctor_reports_conflict_and_adoptable_hint(
    _plugin_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = get_settings()
    root = settings.home / "plugins"
    for plugin_name, extra in (
        (
            "aaa-same",
            "    ctx.register_route('GET', '/dup', lambda request: {})\n"
            "    ctx.register_route('GET', '/dup', lambda request: {})\n",
        ),
        ("bbb-same", ""),
    ):
        target = root / plugin_name
        target.mkdir(parents=True)
        (target / "plugin.toml").write_text(
            MANIFEST.replace("NAME", plugin_name), encoding="utf-8"
        )
        (target / "plugin.py").write_text(
            SHARED_AGENT_PY.replace("__EXTRA__", extra), encoding="utf-8"
        )
    # Seed the shared agent as a v1 file first, then hand-edit only its
    # frontmatter: the body still equals the seed, so memory mode adopts it
    # as a pure overlay that doctor should hint about.
    monkeypatch.setenv("NOVA_PLUGIN_MEMORY_AGENTS", "0")
    await plugin_manager.ensure_plugins_loaded()
    identity = settings.home / "agents" / "shared-agent" / "IDENTITY.md"
    assert identity.is_file()
    identity.write_text(
        identity.read_text(encoding="utf-8").replace(
            "name: Shared Agent", "name: Shared Agent\nmodel: hand/picked"
        ),
        encoding="utf-8",
    )
    monkeypatch.delenv("NOVA_PLUGIN_MEMORY_AGENTS", raising=False)
    out, err = io.StringIO(), io.StringIO()
    code = await plugins_cli.doctor_plugins(settings, out=out, err=err)
    text = out.getvalue()
    assert code == 0
    assert "agent conflict" in text
    assert "shared-agent" in text
    assert "aaa-same" in text
    assert "bbb-same" in text
    assert "duplicate route dropped: GET /dup" in text
    assert "adoptable-pure-overlay" in text
    assert identity.is_file()  # doctor is read-only
