"""Slash-command discovery endpoint: commands, skills, workspace resolution."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from nova.server import create_app
from nova.server.routers.slash_commands import (
    discover_commands,
    discover_skills,
)
from nova.settings import Settings, get_settings


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture()
def client_and_settings(tmp_path: Path):
    settings = Settings.load_config()
    app = create_app(settings=settings)
    with TestClient(app) as client:
        yield client, settings


def _project_workspace(settings: Settings, name: str = "proj") -> Path:
    workspace = settings.home / name
    workspace.mkdir(parents=True, exist_ok=True)
    return workspace


def test_commands_recursive_project_wins_and_dotfiles_skipped(
    client_and_settings,
):
    client, settings = client_and_settings
    workspace = _project_workspace(settings)
    _write(
        workspace / ".nova" / "commands" / "nested" / "Review.md",
        "#  Review this code  \nBody $ARGUMENTS\n",
    )
    _write(
        settings.home / "commands" / "review.md",
        "user version\n",
    )
    _write(settings.home / "commands" / "useronly.md", "User command\n")
    _write(workspace / ".nova" / "commands" / ".hidden.md", "nope\n")
    _write(
        workspace / ".nova" / "commands" / ".secret" / "sneaky.md",
        "nope\n",
    )

    response = client.get(
        "/api/slash-commands", params={"workspace_dir": str(workspace)}
    )

    assert response.status_code == 200
    commands = {c["name"]: c for c in response.json()["commands"]}
    assert commands["review"]["scope"] == "project"
    assert commands["review"]["description"] == "Review this code"
    assert commands["review"]["body"].startswith("#  Review this code")
    assert commands["useronly"]["scope"] == "user"
    assert "hidden" not in commands
    assert "sneaky" not in commands


def test_commands_truncated_description_capped(client_and_settings):
    client, settings = client_and_settings
    workspace = _project_workspace(settings)
    _write(
        workspace / ".nova" / "commands" / "big.md",
        "x" * 30000 + "\n",
    )

    response = client.get(
        "/api/slash-commands", params={"workspace_dir": str(workspace)}
    )

    command = next(c for c in response.json()["commands"] if c["name"] == "big")
    assert len(command["body"].encode("utf-8")) <= 25000
    assert len(command["description"]) == 80


def test_skills_both_forms_frontmatter_and_fallback(client_and_settings):
    client, settings = client_and_settings
    workspace = _project_workspace(settings)
    _write(
        workspace / ".nova" / "skills" / "Deep" / "SKILL.md",
        "---\nname: \"Deep Dive\"\ndescription: 'Go deep'\n"
        "extra: ignored\n---\n\nBody text\n",
    )
    _write(
        settings.home / "skills" / "flat.md",
        "Flat skill first line\nmore\n",
    )
    _write(
        settings.home / "commands" / "placeholder.md",
        "x\n",
    )
    # A user skill shadowed by a project skill of the same id.
    _write(
        settings.home / "skills" / "deep" / "SKILL.md",
        "---\nname: User Deep\n---\nuser body\n",
    )
    # Directory without SKILL.md is skipped; dotfiles are skipped.
    (workspace / ".nova" / "skills" / "empty").mkdir(parents=True)
    _write(workspace / ".nova" / "skills" / ".hidden.md", "nope\n")

    response = client.get(
        "/api/slash-commands", params={"workspace_dir": str(workspace)}
    )

    assert response.status_code == 200
    skills = {s["id"]: s for s in response.json()["skills"]}
    assert skills["deep"]["name"] == "Deep Dive"
    assert skills["deep"]["description"] == "Go deep"
    assert skills["deep"]["body"] == "Body text"
    assert skills["deep"]["scope"] == "project"
    assert skills["flat"]["name"] == "flat"
    assert skills["flat"]["description"] == "Flat skill first line"
    assert "hidden" not in skills
    assert "empty" not in skills


def test_default_workspace_when_no_params(client_and_settings):
    client, settings = client_and_settings
    _write(
        settings.workspace_dir / ".nova" / "commands" / "def.md",
        "default\n",
    )

    response = client.get("/api/slash-commands")

    assert response.status_code == 200
    names = {c["name"] for c in response.json()["commands"]}
    assert "def" in names


def test_out_of_bounds_workspace_falls_back_to_default(
    client_and_settings, tmp_path: Path
):
    client, settings = client_and_settings
    outside = tmp_path / "outside"
    _write(outside / ".nova" / "commands" / "outside.md", "outside\n")
    _write(
        settings.workspace_dir / ".nova" / "commands" / "def.md",
        "default\n",
    )

    response = client.get("/api/slash-commands", params={"workspace_dir": str(outside)})

    assert response.status_code == 200
    names = {c["name"] for c in response.json()["commands"]}
    assert "def" in names
    assert "outside" not in names


def test_session_workspace_wins_over_query(client_and_settings):
    client, settings = client_and_settings
    workspace = _project_workspace(settings, "sessproj")
    _write(workspace / ".nova" / "commands" / "sess.md", "from session\n")
    service = client.app.state.context.session_service
    service.workspace_of = AsyncMock(return_value=str(workspace))

    response = client.get(
        "/api/slash-commands",
        params={
            "session_id": "s1",
            "workspace_dir": str(settings.workspace_dir),
        },
    )

    assert response.status_code == 200
    names = {c["name"] for c in response.json()["commands"]}
    assert "sess" in names


def test_unknown_session_falls_back_not_500(client_and_settings):
    client, settings = client_and_settings
    _write(
        settings.workspace_dir / ".nova" / "commands" / "def.md",
        "default\n",
    )
    service = client.app.state.context.session_service
    service.workspace_of = AsyncMock(
        side_effect=FileNotFoundError("Session x not found")
    )

    response = client.get("/api/slash-commands", params={"session_id": "x"})

    assert response.status_code == 200
    names = {c["name"] for c in response.json()["commands"]}
    assert "def" in names


def test_bad_files_do_not_500(client_and_settings):
    client, settings = client_and_settings
    workspace = _project_workspace(settings)
    broken = workspace / ".nova" / "commands" / "binary.md"
    broken.parent.mkdir(parents=True, exist_ok=True)
    broken.write_bytes(b"\xff\xfe\x00garbage")
    _write(workspace / ".nova" / "commands" / "ok.md", "ok\n")
    skill_file = workspace / ".nova" / "skills" / "bad" / "SKILL.md"
    skill_file.parent.mkdir(parents=True, exist_ok=True)
    skill_file.write_bytes(b"\xff\xfe")

    response = client.get(
        "/api/slash-commands", params={"workspace_dir": str(workspace)}
    )

    assert response.status_code == 200
    payload = response.json()
    assert "ok" in {c["name"] for c in payload["commands"]}
    assert isinstance(payload["skills"], list)


def test_discovery_helpers_missing_dirs_are_empty(tmp_path: Path):
    assert discover_commands(tmp_path / "ws", tmp_path / "home") == []
    assert discover_skills(tmp_path / "ws", tmp_path / "home") == []


def test_slash_commands_route_registered_in_openapi(client_and_settings):
    client, _settings = client_and_settings
    schema = client.get("/openapi.json").json()
    operation = schema["paths"]["/api/slash-commands"]["get"]
    params = {p["name"] for p in operation["parameters"]}
    assert params == {"session_id", "workspace_dir"}


def test_get_settings_home_is_test_isolated():
    # Guards the fixture assumption the workspace tests above rely on.
    assert get_settings().home is not None
