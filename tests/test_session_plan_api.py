"""Session plan HTTP surface: root resolution, empty plan, and stored steps."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from novakit.session.models import Session

from nova.db.config import DatabaseConfig
from nova.db.database import init_db
from nova.server import create_app
from nova.settings import Settings


async def _client_with_sessions(monkeypatch, tmp_path):
    """Seed a root session and a child session on a real sqlite DB."""
    monkeypatch.setenv("NOVA_HOME", str(tmp_path / "home"))
    settings = Settings.load_config()
    db = await init_db(DatabaseConfig(path=str(settings.database_path)))
    await db.save_session(Session(id="s-root", title="Root"))
    await db.save_session(Session(id="s-child", title="Child", parent_id="s-root"))
    return db, TestClient(create_app(settings=settings))


@pytest.mark.asyncio
async def test_unknown_session_is_404(monkeypatch, tmp_path):
    _, client = await _client_with_sessions(monkeypatch, tmp_path)

    response = client.get("/api/sessions/ghost/plan")

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_session_without_plan_returns_empty_plan(monkeypatch, tmp_path):
    _, client = await _client_with_sessions(monkeypatch, tmp_path)

    response = client.get("/api/sessions/s-root/plan")

    assert response.status_code == 200
    assert response.json() == {
        "root_session_id": "s-root",
        "goal": "",
        "steps": [],
    }


@pytest.mark.asyncio
async def test_saved_plan_is_returned(monkeypatch, tmp_path):
    db, client = await _client_with_sessions(monkeypatch, tmp_path)
    await db.save_plan(
        "s-root",
        "Ship the panel",
        [
            {
                "id": "step-1",
                "content": "Backend endpoint",
                "status": "in_progress",
                "deps": [],
                "owner": "primary",
                "write_scope": ["nova/server"],
                "verify": "pytest",
                "note": "wip",
            },
            {
                "id": "step-2",
                "content": "Frontend panel",
                "status": "pending",
                "deps": ["step-1"],
                "owner": None,
                "write_scope": [],
                "verify": None,
                "note": None,
            },
        ],
    )

    response = client.get("/api/sessions/s-root/plan")

    assert response.status_code == 200
    body = response.json()
    assert body["root_session_id"] == "s-root"
    assert body["goal"] == "Ship the panel"
    assert [step["id"] for step in body["steps"]] == ["step-1", "step-2"]
    assert body["steps"][0]["status"] == "in_progress"
    assert body["steps"][0]["deps"] == []
    assert body["steps"][0]["owner"] == "primary"
    assert body["steps"][0]["note"] == "wip"
    assert body["steps"][1]["deps"] == ["step-1"]


@pytest.mark.asyncio
async def test_child_session_resolves_root_plan(monkeypatch, tmp_path):
    db, client = await _client_with_sessions(monkeypatch, tmp_path)
    await db.save_plan(
        "s-root",
        "Root goal",
        [
            {
                "id": "a",
                "content": "Do the thing",
                "status": "pending",
                "deps": [],
                "owner": None,
                "write_scope": [],
                "verify": None,
                "note": None,
            }
        ],
    )

    response = client.get("/api/sessions/s-child/plan")

    assert response.status_code == 200
    body = response.json()
    assert body["root_session_id"] == "s-root"
    assert body["goal"] == "Root goal"
    assert [step["id"] for step in body["steps"]] == ["a"]
