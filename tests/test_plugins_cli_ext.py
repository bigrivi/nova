"""nova plugins CLI: disable / enable / validate / new."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pytest

from nova.cli import plugins as plugins_cli
from nova.settings import get_settings

GOOD_PY = """\
from nova.plugins import PluginContext, PromptSection

def register(ctx: PluginContext) -> None:
    ctx.register_prompt_section(PromptSection(slot="after_identity", markdown="Hi"))
"""

RAISING_PY = """\
def register(ctx) -> None:
    raise RuntimeError("boom")
"""

BAD_TOOL_PY = """\
from nova.plugins import PluginContext, ToolSpec

def register(ctx: PluginContext) -> None:
    ctx.register_tool(ToolSpec(name="", description="", func="nope",
                               params_schema={"type": "string"}))
"""


def _write_plugin(base: Path, name: str, manifest: str, module: str) -> Path:
    target = base / name
    target.mkdir(parents=True, exist_ok=True)
    (target / "plugin.toml").write_text(manifest, encoding="utf-8")
    (target / "plugin.py").write_text(module, encoding="utf-8")
    return target


@pytest.fixture()
def _ext_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    home = tmp_path / "ext-home"
    (home / "plugins").mkdir(parents=True, exist_ok=True)
    (home / "config.json").write_text(
        json.dumps({"providers": {}, "other": 1}), encoding="utf-8"
    )
    monkeypatch.setenv("NOVA_HOME", str(home))
    get_settings.cache_clear()
    yield home
    get_settings.cache_clear()


def _config(home: Path) -> dict[str, Any]:
    return json.loads((home / "config.json").read_text(encoding="utf-8"))


@pytest.mark.asyncio
async def test_disable_records_and_preserves_keys(_ext_env: Path) -> None:
    settings = get_settings()
    _write_plugin(
        settings.home / "plugins", "demo", 'name = "demo"\nversion = "1.0"\n', GOOD_PY
    )
    out, err = io.StringIO(), io.StringIO()
    assert await plugins_cli.disable_plugin("demo", settings, out=out, err=err) == 0
    payload = _config(_ext_env)
    assert payload["disabled_plugins"] == ["demo"]
    assert payload["other"] == 1
    assert payload["providers"] == {}


@pytest.mark.asyncio
async def test_disable_idempotent_and_unknown_fails(_ext_env: Path) -> None:
    settings = get_settings()
    _write_plugin(
        settings.home / "plugins", "demo", 'name = "demo"\nversion = "1.0"\n', GOOD_PY
    )
    assert await plugins_cli.disable_plugin("demo", settings) == 0
    assert await plugins_cli.disable_plugin("demo", settings) == 0
    assert _config(_ext_env)["disabled_plugins"] == ["demo"]
    err = io.StringIO()
    assert await plugins_cli.disable_plugin("nope", settings, err=err) != 0


@pytest.mark.asyncio
async def test_enable_removes_and_safe_when_absent(_ext_env: Path) -> None:
    settings = get_settings()
    _write_plugin(
        settings.home / "plugins", "demo", 'name = "demo"\nversion = "1.0"\n', GOOD_PY
    )
    assert await plugins_cli.disable_plugin("demo", settings) == 0
    assert await plugins_cli.enable_plugin("demo", settings) == 0
    assert _config(_ext_env)["disabled_plugins"] == []
    assert await plugins_cli.enable_plugin("demo", settings) == 0
    err = io.StringIO()
    assert await plugins_cli.enable_plugin("nope", settings, err=err) != 0


@pytest.mark.asyncio
async def test_validate_good_plugin(_ext_env: Path) -> None:
    settings = get_settings()
    _write_plugin(
        settings.home / "plugins", "demo", 'name = "demo"\nversion = "1.0"\n', GOOD_PY
    )
    out = io.StringIO()
    assert await plugins_cli.validate_plugins("demo", settings, out=out) == 0
    assert "PASS demo" in out.getvalue()


@pytest.mark.asyncio
async def test_validate_all_plugins(_ext_env: Path) -> None:
    settings = get_settings()
    _write_plugin(
        settings.home / "plugins", "demo", 'name = "demo"\nversion = "1.0"\n', GOOD_PY
    )
    out = io.StringIO()
    assert await plugins_cli.validate_plugins(None, settings, out=out) == 0
    assert "PASS demo" in out.getvalue()


@pytest.mark.asyncio
async def test_validate_bad_manifest(_ext_env: Path) -> None:
    settings = get_settings()
    _write_plugin(settings.home / "plugins", "bad", 'version = "1.0"\n', GOOD_PY)
    out = io.StringIO()
    assert await plugins_cli.validate_plugins("bad", settings, out=out) != 0
    assert "FAIL bad" in out.getvalue()
    assert "plugin.toml: name:" in out.getvalue()


@pytest.mark.asyncio
async def test_validate_does_not_execute_register(_ext_env: Path) -> None:
    # validate is static: a register() that would raise is never called.
    settings = get_settings()
    _write_plugin(
        settings.home / "plugins",
        "oops",
        'name = "oops"\nversion = "1.0"\n',
        RAISING_PY,
    )
    out = io.StringIO()
    assert await plugins_cli.validate_plugins("oops", settings, out=out) == 0
    assert "PASS oops" in out.getvalue()


@pytest.mark.asyncio
async def test_validate_is_static_for_tool_specs(_ext_env: Path) -> None:
    # Static shape check only: bad ToolSpec values are caught at load time,
    # not by executing plugin.py during validate.
    settings = get_settings()
    _write_plugin(
        settings.home / "plugins",
        "tools",
        'name = "tools"\nversion = "1.0"\n',
        BAD_TOOL_PY,
    )
    out = io.StringIO()
    # By path: a bare "tools" would resolve to ./tools in the repo root.
    target = settings.home / "plugins" / "tools"
    assert await plugins_cli.validate_plugins(str(target), settings, out=out) == 0
    assert "PASS tools" in out.getvalue()


@pytest.mark.asyncio
async def test_validate_missing_register_function(_ext_env: Path) -> None:
    settings = get_settings()
    _write_plugin(
        settings.home / "plugins",
        "noreg",
        'name = "noreg"\nversion = "1.0"\n',
        "VALUE = 1\n",
    )
    out = io.StringIO()
    assert await plugins_cli.validate_plugins("noreg", settings, out=out) != 0
    assert "FAIL noreg" in out.getvalue()
    assert "plugin.py: register:" in out.getvalue()


@pytest.mark.asyncio
async def test_validate_by_path_and_unknown(_ext_env: Path) -> None:
    settings = get_settings()
    target = _write_plugin(
        _ext_env / "elsewhere", "demo", 'name = "demo"\nversion = "1.0"\n', GOOD_PY
    )
    out = io.StringIO()
    assert await plugins_cli.validate_plugins(str(target), settings, out=out) == 0
    assert "PASS demo" in out.getvalue()
    assert await plugins_cli.validate_plugins("nope", settings, err=io.StringIO()) != 0


@pytest.mark.asyncio
async def test_new_scaffolds_plugin(
    _ext_env: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = get_settings()
    monkeypatch.chdir(tmp_path)
    out = io.StringIO()
    assert await plugins_cli.new_plugin("hello", settings, out=out) == 0
    dest = tmp_path / "hello"
    for relative in ("plugin.toml", "plugin.py", "skills/hello/SKILL.md", "README.md"):
        assert (dest / relative).is_file()
    assert "hello" in (dest / "plugin.toml").read_text(encoding="utf-8")
    assert "hello" in out.getvalue()
    validate_out = io.StringIO()
    assert (
        await plugins_cli.validate_plugins(str(dest), settings, out=validate_out) == 0
    )


@pytest.mark.asyncio
async def test_project_scope_disable_enable(
    _ext_env: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.chdir(workspace)
    settings = get_settings()
    _write_plugin(
        settings.home / "plugins", "demo", 'name = "demo"\nversion = "1.0"\n', GOOD_PY
    )
    out = io.StringIO()
    assert await plugins_cli.disable_plugin("demo", settings, "project", out=out) == 0
    assert "(project scope)" in out.getvalue()
    project_file = workspace / ".nova" / "plugins.json"
    assert json.loads(project_file.read_text(encoding="utf-8"))["disabled_plugins"] == [
        "demo"
    ]
    assert "disabled_plugins" not in _config(_ext_env)
    out = io.StringIO()
    assert await plugins_cli.enable_plugin("demo", settings, "project", out=out) == 0
    assert "(project scope)" in out.getvalue()
    assert (
        json.loads(project_file.read_text(encoding="utf-8"))["disabled_plugins"] == []
    )
    assert "disabled_plugins" not in _config(_ext_env)


@pytest.mark.asyncio
async def test_project_scope_preserves_other_keys_and_idempotent(
    _ext_env: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = tmp_path / "workspace"
    (workspace / ".nova").mkdir(parents=True)
    (workspace / ".nova" / "plugins.json").write_text(
        json.dumps({"disabled_plugins": [], "other": 1}), encoding="utf-8"
    )
    monkeypatch.chdir(workspace)
    settings = get_settings()
    _write_plugin(
        settings.home / "plugins", "demo", 'name = "demo"\nversion = "1.0"\n', GOOD_PY
    )
    assert await plugins_cli.disable_plugin("demo", settings, scope="project") == 0
    assert await plugins_cli.disable_plugin("demo", settings, scope="project") == 0
    payload = json.loads(
        (workspace / ".nova" / "plugins.json").read_text(encoding="utf-8")
    )
    assert payload["disabled_plugins"] == ["demo"]
    assert payload["other"] == 1
    assert (
        await plugins_cli.disable_plugin(
            "nope", settings, scope="project", err=io.StringIO()
        )
        != 0
    )
    assert (
        await plugins_cli.disable_plugin(
            "demo", settings, scope="bogus", err=io.StringIO()
        )
        != 0
    )


@pytest.mark.asyncio
async def test_user_scope_default_unchanged(_ext_env: Path) -> None:
    settings = get_settings()
    _write_plugin(
        settings.home / "plugins", "demo", 'name = "demo"\nversion = "1.0"\n', GOOD_PY
    )
    out = io.StringIO()
    assert await plugins_cli.disable_plugin("demo", settings, out=out) == 0
    assert "(user scope)" in out.getvalue()
    assert _config(_ext_env)["disabled_plugins"] == ["demo"]


def test_main_routes_plugins_scope(
    _ext_env: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import nova.__main__ as nova_main
    from nova.cli import console

    captured: dict[str, object] = {}

    async def fake_disable(
        name: str, settings: Any, scope: str = "user", **kwargs: Any
    ) -> int:
        captured.update(name=name, scope=scope)
        return console.EXIT_OK

    monkeypatch.setattr(plugins_cli, "disable_plugin", fake_disable)
    monkeypatch.setattr(
        nova_main.os, "_exit", lambda code: (_ for _ in ()).throw(SystemExit(code))
    )
    monkeypatch.setattr(
        nova_main.sys,
        "argv",
        ["nova", "plugins", "disable", "demo", "--scope", "project"],
    )
    with pytest.raises(SystemExit) as exit_info:
        nova_main.main()
    assert exit_info.value.code == console.EXIT_OK
    assert captured == {"name": "demo", "scope": "project"}


def test_main_routes_plugins_install_consent(
    _ext_env: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import nova.__main__ as nova_main
    from nova.cli import console

    captured: dict[str, object] = {}

    async def fake_install(
        source: str, settings: Any, force: bool = False, **kwargs: Any
    ) -> int:
        captured.update(source=source, force=force, **kwargs)
        return console.EXIT_OK

    src = tmp_path / "src"
    src.mkdir()
    monkeypatch.setattr(plugins_cli, "install_plugin", fake_install)
    monkeypatch.setattr(
        nova_main.os, "_exit", lambda code: (_ for _ in ()).throw(SystemExit(code))
    )
    monkeypatch.setattr(
        nova_main.sys,
        "argv",
        ["nova", "plugins", "install", str(src), "--consent"],
    )
    with pytest.raises(SystemExit) as exit_info:
        nova_main.main()
    assert exit_info.value.code == console.EXIT_OK
    assert captured == {"source": str(src), "force": False, "consent": True}


@pytest.mark.asyncio
async def test_new_existing_needs_force(
    _ext_env: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = get_settings()
    monkeypatch.chdir(tmp_path)
    assert await plugins_cli.new_plugin("hello", settings) == 0
    assert await plugins_cli.new_plugin("hello", settings, err=io.StringIO()) != 0
    assert await plugins_cli.new_plugin("hello", settings, force=True) == 0
    assert await plugins_cli.new_plugin("Bad Name!", settings, err=io.StringIO()) != 0
