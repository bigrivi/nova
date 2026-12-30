"""Project-scope creation/import for file-based agents."""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nova.agent.catalog import (
    agent_paths,
    get_agent_definition,
    project_agents_root,
    write_agent_definition,
)
from nova.cli import console
from nova.config.agent_import_service import import_agent_definition
from nova.server import create_app
from nova.settings import get_settings

CONTENT = "---\nname: Proj Bot\nmode: subagent\nmodel: acme/bot-1\n---\n\nHelp.\n"


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".git").mkdir()
    return repo


def _client() -> TestClient:
    return TestClient(create_app(settings=get_settings()))


def test_project_root_walks_to_git_root(tmp_path) -> None:
    repo = _repo(tmp_path)
    nested = repo / "a" / "b"
    nested.mkdir(parents=True)
    assert project_agents_root(nested) == (repo / ".nova" / "agents").resolve()
    marker = nested / "file.md"
    marker.write_text("x", encoding="utf-8")
    assert project_agents_root(marker) == project_agents_root(nested)


def test_project_root_without_git_is_workspace_and_validates(tmp_path) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    assert project_agents_root(plain) == plain.resolve() / ".nova" / "agents"
    with pytest.raises(ValueError):
        project_agents_root("")
    with pytest.raises(ValueError):
        agent_paths("proj-bot", scope="project")
    with pytest.raises(ValueError):
        agent_paths("proj-bot", scope="builtin", workspace_dir=str(plain))


def test_write_project_definition_via_project_workspace(tmp_path) -> None:
    repo = _repo(tmp_path)
    nested = repo / "sub"
    nested.mkdir()
    path = write_agent_definition(
        "proj-bot",
        name="Proj",
        mode="subagent",
        body="Hi.",
        scope="project",
        project_workspace_dir=str(nested),
    )
    assert path == repo.resolve() / ".nova" / "agents" / "proj-bot" / "IDENTITY.md"
    definition = get_agent_definition("proj-bot", nested)
    assert definition is not None
    assert definition.scope == "project"


def test_create_project_agent_via_api(tmp_path) -> None:
    repo = _repo(tmp_path)
    nested = repo / "sub"
    nested.mkdir()
    client = _client()

    created = client.post(
        "/api/agents",
        params={"scope": "project", "workspace_dir": str(nested)},
        json={
            "key": "proj-bot",
            "name": "Proj",
            "model": "m1",
            "provider": "p1",
            "workspace_dir": "/identity/ws",
        },
    )
    assert created.status_code == 200, created.text
    assert created.json()["source"] == "project"
    identity = repo.resolve() / ".nova" / "agents" / "proj-bot" / "IDENTITY.md"
    assert identity.is_file()
    # Body workspace_dir stays a frontmatter override, not the write target.
    assert "/identity/ws" in identity.read_text(encoding="utf-8")

    listed = client.get("/api/agents", params={"workspace_dir": str(nested)})
    items = {item["key"]: item for item in listed.json()["items"]}
    assert items["proj-bot"]["source"] == "project"

    duplicate = client.post(
        "/api/agents",
        params={"scope": "project", "workspace_dir": str(nested)},
        json={"key": "proj-bot", "name": "Proj", "model": "m1", "provider": "p1"},
    )
    assert duplicate.status_code == 409


def test_main_agent_lists_first(tmp_path) -> None:
    """Nova (key "main") leads the picker even when another key sorts earlier."""
    repo = _repo(tmp_path)
    nested = repo / "sub"
    nested.mkdir()
    client = _client()
    created = client.post(
        "/api/agents",
        params={"scope": "project", "workspace_dir": str(nested)},
        json={"key": "aaa-bot", "name": "Aaa", "model": "m1", "provider": "p1"},
    )
    assert created.status_code == 200, created.text

    listed = client.get("/api/agents", params={"workspace_dir": str(nested)})
    keys = [item["key"] for item in listed.json()["items"]]

    assert keys[0] == "main"
    assert keys[1] == "aaa-bot"


def test_create_project_requires_workspace_and_valid_scope(tmp_path) -> None:
    client = _client()
    payload = {"key": "proj-bot", "name": "Proj", "model": "m1", "provider": "p1"}
    missing = client.post("/api/agents", params={"scope": "project"}, json=payload)
    assert missing.status_code == 400
    invalid = client.post(
        "/api/agents",
        params={"scope": "builtin", "workspace_dir": str(tmp_path)},
        json=payload,
    )
    assert invalid.status_code == 400


def test_import_project_agent_via_api(tmp_path) -> None:
    repo = _repo(tmp_path)
    client = _client()
    created = client.post(
        "/api/agents/import",
        params={"scope": "project", "workspace_dir": str(repo)},
        json={"content": CONTENT, "key": "proj-import"},
    )
    assert created.status_code == 200, created.text
    assert created.json()["agent"]["source"] == "project"
    identity = repo.resolve() / ".nova" / "agents" / "proj-import" / "IDENTITY.md"
    assert identity.is_file()

    conflict = client.post(
        "/api/agents/import",
        params={"scope": "project", "workspace_dir": str(repo)},
        json={"content": CONTENT, "key": "proj-import"},
    )
    assert conflict.status_code == 409

    missing = client.post(
        "/api/agents/import",
        params={"scope": "project"},
        json={"content": CONTENT, "key": "proj-import-2"},
    )
    assert missing.status_code == 400


@pytest.mark.asyncio
async def test_import_service_project_scope_rules(tmp_path) -> None:
    settings = get_settings()
    repo = _repo(tmp_path)
    write_agent_definition("shared-bot", name="User", body="User.", mode="subagent")

    with pytest.raises(Exception, match="Project scope requires workspace_dir"):
        await import_agent_definition(
            settings, content=CONTENT, key="x-bot", scope="project"
        )
    with pytest.raises(Exception, match="Invalid agent scope"):
        await import_agent_definition(
            settings, content=CONTENT, key="x-bot", scope="builtin"
        )

    # A project import may shadow a user key: conflicts are per-scope.
    outcome = await import_agent_definition(
        settings,
        content=CONTENT,
        key="shared-bot",
        scope="project",
        workspace_dir=str(repo),
    )
    assert outcome.agent["source"] == "project"
    assert outcome.replaced is False


@pytest.mark.asyncio
async def test_console_import_project_scope(tmp_path) -> None:
    repo = _repo(tmp_path)
    nested = repo / "deep"
    nested.mkdir()
    source = tmp_path / "bot.md"
    source.write_text(CONTENT, encoding="utf-8")
    settings = get_settings()

    code = await console.import_agent(
        str(source),
        settings=settings,
        key="cli-proj",
        scope="project",
        workspace_dir=str(nested),
        out=io.StringIO(),
        err=io.StringIO(),
    )
    assert code == console.EXIT_OK
    identity = repo.resolve() / ".nova" / "agents" / "cli-proj" / "IDENTITY.md"
    assert identity.is_file()

    err = io.StringIO()
    code = await console.import_agent(
        str(source),
        settings=settings,
        key="cli-proj-2",
        scope="project",
        out=io.StringIO(),
        err=err,
    )
    assert code == console.EXIT_ERROR
    assert "Project scope requires --workspace." in err.getvalue()


def test_project_agent_patch_and_delete_stay_read_only(tmp_path) -> None:
    repo = _repo(tmp_path)
    client = _client()
    created = client.post(
        "/api/agents/import",
        params={"scope": "project", "workspace_dir": str(repo)},
        json={"content": CONTENT, "key": "ro-bot"},
    )
    assert created.status_code == 200, created.text

    patched = client.patch(
        "/api/agents/ro-bot",
        params={"workspace_dir": str(repo)},
        json={"model": "m2", "provider": "p2"},
    )
    assert patched.status_code == 403
    deleted = client.delete("/api/agents/ro-bot", params={"workspace_dir": str(repo)})
    assert deleted.status_code == 403
