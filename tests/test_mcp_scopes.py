"""MCP server scopes: layer files, merge precedence, trust gate, secret discipline.

The CRUD is exercised against a temp home/workspace exactly as
``test_config_mcp`` exercises the user layer against a temp config, and the
manager merge against stubbed settings: no subprocess, no network.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from fastapi import HTTPException

from nova.config.service import (
    ConfigService,
    ConfigValidationError,
    McpServerConfig,
)
from nova.mcp.scopes import (
    load_scope_servers,
    local_mcp_path,
    merge_scoped_servers,
    project_mcp_path,
    validate_project_server_secrets,
)
from nova.server.routers.config import _scope_of
from nova.settings import Settings, get_settings
from nova.worktree import repo_slug_and_hash


def _service(
    tmp_path: Path, *, trust: bool = False
) -> tuple[ConfigService, SimpleNamespace, Path, Path]:
    """A ConfigService over temp home/workspace dirs, plus the parts tests poke."""
    home = tmp_path / "home"
    workspace = tmp_path / "workspace"
    home.mkdir(parents=True, exist_ok=True)
    workspace.mkdir(parents=True, exist_ok=True)
    config_path = home / "config.json"
    config_path.write_text(
        json.dumps({"providers": {}, "mcp_trust_project_servers": trust}),
        encoding="utf-8",
    )
    stub = SimpleNamespace(
        config_path=config_path,
        home=home,
        workspace_dir=workspace,
        mcp_trust_project_servers=trust,
    )
    return ConfigService(cast(Settings, stub)), stub, home, workspace


def _write(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


# ── merge ─────────────────────────────────────────────────────────────


def test_merge_precedence_and_provenance() -> None:
    plugin = {"s": {"command": "plugin"}}
    user = {"s": {"command": "user"}}
    project = {"s": {"command": "project"}}
    local = {"s": {"command": "local"}}
    merged = merge_scoped_servers(user, project, local, plugin=plugin)
    assert merged["s"] == ({"command": "local"}, "local")
    merged = merge_scoped_servers(user, project, {}, plugin=plugin)
    assert merged["s"] == ({"command": "project"}, "project")
    merged = merge_scoped_servers(user, {}, {}, plugin=plugin)
    assert merged["s"] == ({"command": "user"}, "user")
    merged = merge_scoped_servers({}, {}, {}, plugin=plugin)
    assert merged["s"] == ({"command": "plugin"}, "plugin")


def test_merge_keeps_names_unique_to_one_layer() -> None:
    merged = merge_scoped_servers(
        {"u": {"command": "u"}},
        {"p": {"command": "p"}},
        {"l": {"command": "l"}},
        plugin={"pl": {"command": "pl"}},
    )
    assert {name: scope for name, (_cfg, scope) in merged.items()} == {
        "u": "user",
        "p": "project",
        "l": "local",
        "pl": "plugin",
    }


# ── paths / slug ──────────────────────────────────────────────────────


def test_local_path_is_stable_for_a_workspace_and_distinct_across_them(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    first = tmp_path / "one"
    second = tmp_path / "two"
    assert local_mcp_path(home, first) == local_mcp_path(home, first)
    assert local_mcp_path(home, first) != local_mcp_path(home, second)
    assert local_mcp_path(home, first).parent.name == repo_slug_and_hash(first)
    assert local_mcp_path(home, first) == (
        home / "projects" / repo_slug_and_hash(first) / "mcp.json"
    )
    assert project_mcp_path(first) == first / ".mcp.json"


# ── project secret discipline ─────────────────────────────────────────


def test_project_save_rejects_a_literal_header_secret(tmp_path: Path) -> None:
    service, _stub, _home, workspace = _service(tmp_path)
    with pytest.raises(ConfigValidationError, match="local"):
        service.add_mcp_server(
            McpServerConfig(
                name="remote",
                url="https://example.com/mcp",
                headers=(("Authorization", "Bearer plain-token"),),
            ),
            scope="project",
        )
    assert not project_mcp_path(workspace).exists()


def test_project_save_rejects_a_literal_env_value(tmp_path: Path) -> None:
    service, _stub, _home, _workspace = _service(tmp_path)
    with pytest.raises(ConfigValidationError, match="local"):
        service.add_mcp_server(
            McpServerConfig(name="s", command="x", env=(("TOKEN", "plain"),)),
            scope="project",
        )


def test_project_save_accepts_env_and_file_references(tmp_path: Path) -> None:
    service, _stub, _home, workspace = _service(tmp_path)
    service.add_mcp_server(
        McpServerConfig(name="s", command="x", env=(("TOKEN", "{env:TOKEN}"),)),
        scope="project",
    )
    service.add_mcp_server(
        McpServerConfig(
            name="r",
            url="https://example.com/mcp",
            headers=(("Authorization", "{file:/tmp/tok}"),),
        ),
        scope="project",
    )
    stored = json.loads(project_mcp_path(workspace).read_text(encoding="utf-8"))
    assert stored["mcp_servers"]["s"]["env"] == {"TOKEN": "{env:TOKEN}"}
    assert stored["mcp_servers"]["r"]["headers"] == {"Authorization": "{file:/tmp/tok}"}


def test_validate_project_secrets_checks_oauth_client_secret() -> None:
    literal = validate_project_server_secrets(
        {"url": "https://e", "oauth": {"client_secret": "plain"}}
    )
    assert literal is not None and "local" in literal
    assert (
        validate_project_server_secrets(
            {"url": "https://e", "oauth": {"client_secret": "{env:SECRET}"}}
        )
        is None
    )
    assert validate_project_server_secrets({"command": "x"}) is None


def test_local_layer_has_no_secret_discipline(tmp_path: Path) -> None:
    service, _stub, home, workspace = _service(tmp_path)
    service.add_mcp_server(
        McpServerConfig(name="s", command="x", env=(("TOKEN", "plain"),)),
        scope="local",
    )
    stored = json.loads(local_mcp_path(home, workspace).read_text(encoding="utf-8"))
    assert stored["mcp_servers"]["s"]["env"] == {"TOKEN": "plain"}


# ── loading hand-edited files ─────────────────────────────────────────


def test_load_scope_servers_missing_and_broken_files_fail_open(
    tmp_path: Path,
) -> None:
    assert load_scope_servers(tmp_path / "absent.json", scope="project") == {}
    broken = tmp_path / ".mcp.json"
    broken.write_text("{not json", encoding="utf-8")
    assert load_scope_servers(broken, scope="project") == {}
    _write(broken, ["not", "an", "object"])
    assert load_scope_servers(broken, scope="project") == {}


def test_load_scope_servers_skips_bad_entries_and_keeps_good_ones(
    tmp_path: Path,
) -> None:
    path = tmp_path / ".mcp.json"
    _write(
        path,
        {
            "mcp_servers": {
                "good": {"command": "x", "env": {"T": "{env:T}"}},
                "plain": {"command": "y", "env": {"T": "literal"}},
                "badshape": "nope",
                "oauthbad": {
                    "url": "https://example.com",
                    "oauth": {"client_secret": "plain"},
                },
            }
        },
    )
    assert load_scope_servers(path, scope="project") == {
        "good": {"command": "x", "env": {"T": "{env:T}"}}
    }
    # The same file as a local layer is the user's own: nothing is filtered
    # for secrets, only the non-object entry is unusable.
    assert set(load_scope_servers(path, scope="local")) == {
        "good",
        "plain",
        "oauthbad",
    }


# ── CRUD per scope ────────────────────────────────────────────────────


def test_crud_writes_each_scope_to_its_own_file(tmp_path: Path) -> None:
    service, _stub, home, workspace = _service(tmp_path)
    service.add_mcp_server(McpServerConfig(name="u", command="user-cmd"))
    service.add_mcp_server(
        McpServerConfig(name="p", command="proj-cmd", env=(("T", "{env:T}"),)),
        scope="project",
    )
    service.add_mcp_server(
        McpServerConfig(name="l", command="local-cmd", env=(("T", "plain"),)),
        scope="local",
    )
    config = json.loads((home / "config.json").read_text(encoding="utf-8"))
    assert config["mcp_servers"] == {"u": {"command": "user-cmd"}}
    project = json.loads(project_mcp_path(workspace).read_text(encoding="utf-8"))
    assert project == {
        "mcp_servers": {"p": {"command": "proj-cmd", "env": {"T": "{env:T}"}}}
    }
    local = json.loads(local_mcp_path(home, workspace).read_text(encoding="utf-8"))
    assert local == {
        "mcp_servers": {"l": {"command": "local-cmd", "env": {"T": "plain"}}}
    }

    # Secrets merge within the layer, exactly as the user layer always has.
    service.update_mcp_server(
        "l",
        McpServerConfig(name="l", command="local-new", env=(("T", ""),)),
        scope="local",
    )
    assert service.list_mcp_servers(scope="local")["l"] == {
        "command": "local-new",
        "env": {"T": "plain"},
    }
    service.delete_mcp_server("p", scope="project")
    assert service.list_mcp_servers(scope="project") == {}
    # Deleting from one layer never touches another layer's copy.
    assert set(service.list_mcp_servers()) == {"u"}
    assert set(service.list_mcp_servers(scope="local")) == {"l"}


def test_unknown_scope_is_rejected(tmp_path: Path) -> None:
    service, _stub, _home, _workspace = _service(tmp_path)
    with pytest.raises(ConfigValidationError, match="Unknown MCP scope"):
        service.add_mcp_server(
            McpServerConfig(name="s", command="x"), scope=cast(object, "bogus")
        )
    with pytest.raises(HTTPException) as excinfo:
        _scope_of("bogus")
    assert excinfo.value.status_code == 400


# ── scoped list / trust gate ──────────────────────────────────────────


def test_scoped_list_marks_untrusted_project_servers_inactive(
    tmp_path: Path,
) -> None:
    service, stub, _home, _workspace = _service(tmp_path, trust=False)
    service.add_mcp_server(
        McpServerConfig(name="only-project", command="p"), scope="project"
    )
    service.add_mcp_server(McpServerConfig(name="shared", command="from-user"))
    service.add_mcp_server(
        McpServerConfig(name="shared", command="from-project"), scope="project"
    )
    by_name = {entry.name: entry for entry in service.list_mcp_servers_scoped()}
    assert by_name["only-project"].scope == "project"
    assert by_name["only-project"].active is False
    # The user copy still wins while the project layer is untrusted.
    assert by_name["shared"].scope == "user"
    assert by_name["shared"].config == {"command": "from-user"}
    assert by_name["shared"].active is True

    stub.mcp_trust_project_servers = True
    by_name = {entry.name: entry for entry in service.list_mcp_servers_scoped()}
    assert by_name["only-project"].active is True
    assert by_name["shared"].scope == "project"
    assert by_name["shared"].config == {"command": "from-project"}


def test_settings_parses_the_trust_flag_fail_closed(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    home = tmp_path / ".nova"
    home.mkdir(parents=True)

    def load(payload: dict) -> bool:
        get_settings.cache_clear()
        (home / "config.json").write_text(json.dumps(payload), encoding="utf-8")
        return Settings.load_config(ensure=False).mcp_trust_project_servers

    assert load({"providers": {}}) is False
    assert load({"providers": {}, "mcp_trust_project_servers": True}) is True
    with caplog.at_level(logging.WARNING, logger="nova.settings.parsers"):
        assert load({"providers": {}, "mcp_trust_project_servers": "yes"}) is False
    assert "mcp_trust_project_servers" in caplog.text


# ── manager merge ─────────────────────────────────────────────────────


def _stub_manager_settings(tmp_path: Path, *, trust: bool) -> SimpleNamespace:
    home = tmp_path / "home"
    workspace = tmp_path / "workspace"
    home.mkdir(parents=True, exist_ok=True)
    workspace.mkdir(parents=True, exist_ok=True)
    _write(
        project_mcp_path(workspace),
        {
            "mcp_servers": {
                "s": {"command": "project-s"},
                "p": {"command": "project-only"},
            }
        },
    )
    _write(
        local_mcp_path(home, workspace),
        {"mcp_servers": {"s": {"command": "local-s"}, "l": {"command": "local"}}},
    )
    return SimpleNamespace(
        mcp_servers={"u": {"command": "user"}, "s": {"command": "user-s"}},
        home=home,
        workspace_dir=workspace,
        mcp_trust_project_servers=trust,
    )


def test_manager_effective_configs_respect_the_trust_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from nova.mcp.manager import _effective_server_configs
    from nova.plugins.manager import PluginManager

    plugin_stub = SimpleNamespace(
        plugin_mcp_servers=lambda: {
            "u": {"command": "plugin-u"},
            "ponly": {"command": "plugin-only"},
        }
    )
    monkeypatch.setattr(PluginManager, "get_shared", lambda: plugin_stub)

    stub = _stub_manager_settings(tmp_path, trust=False)
    monkeypatch.setattr("nova.mcp.manager.get_settings", lambda: stub)
    effective = _effective_server_configs()
    assert "p" not in effective
    assert effective["u"] == {"command": "user"}  # user beats plugin, as before
    assert effective["s"] == {"command": "local-s"}  # local beats user
    assert effective["ponly"] == {"command": "plugin-only"}

    stub.mcp_trust_project_servers = True
    effective = _effective_server_configs()
    assert effective["p"] == {"command": "project-only"}
    assert effective["s"] == {"command": "local-s"}
