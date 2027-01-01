"""Session archive HTTP surface: list filter and PUT archived state."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from novakit.session.models import Session

from nova.db.config import DatabaseConfig
from nova.db.database import init_db
from nova.server import create_app
from nova.settings import Settings


async def _client_with_sessions(monkeypatch, tmp_path) -> TestClient:
    """Seed one active and one archived session on a real sqlite DB."""
    monkeypatch.setenv("NOVA_HOME", str(tmp_path / "home"))
    settings = Settings.load_config()
    db = await init_db(DatabaseConfig(path=str(settings.database_path)))
    await db.save_session(Session(id="s-active", title="Active"))
    await db.save_session(Session(id="s-archived", title="Archived"))
    await db.set_session_archived("s-archived", True)
    return TestClient(create_app(settings=settings))


@pytest.mark.asyncio
async def test_list_excludes_archived_by_default(monkeypatch, tmp_path):
    client = await _client_with_sessions(monkeypatch, tmp_path)

    response = client.get("/api/sessions")

    assert response.status_code == 200
    assert [item["id"] for item in response.json()["items"]] == ["s-active"]


@pytest.mark.asyncio
async def test_list_archived_only_and_include(monkeypatch, tmp_path):
    client = await _client_with_sessions(monkeypatch, tmp_path)

    only = client.get("/api/sessions", params={"archived": "only"})
    assert only.status_code == 200
    items = only.json()["items"]
    assert [item["id"] for item in items] == ["s-archived"]
    assert items[0]["archived"] is True

    both = client.get("/api/sessions", params={"archived": "include"})
    assert both.status_code == 200
    assert {item["id"] for item in both.json()["items"]} == {
        "s-active",
        "s-archived",
    }


@pytest.mark.asyncio
async def test_put_archive_moves_and_unarchive_restores(monkeypatch, tmp_path):
    client = await _client_with_sessions(monkeypatch, tmp_path)

    put = client.put("/api/sessions/s-active/archived", json={"archived": True})
    assert put.status_code == 200
    assert put.json() == {
        "status": "archived_updated",
        "session_id": "s-active",
    }
    active_ids = [item["id"] for item in client.get("/api/sessions").json()["items"]]
    assert "s-active" not in active_ids
    archived_ids = [
        item["id"]
        for item in client.get(
            "/api/sessions", params={"archived": "only"}
        ).json()["items"]
    ]
    assert "s-active" in archived_ids

    restore = client.put("/api/sessions/s-active/archived", json={"archived": False})
    assert restore.status_code == 200
    active_ids = [item["id"] for item in client.get("/api/sessions").json()["items"]]
    assert "s-active" in active_ids


@pytest.mark.asyncio
async def test_put_archive_unknown_session_is_404(monkeypatch, tmp_path):
    client = await _client_with_sessions(monkeypatch, tmp_path)

    response = client.put("/api/sessions/ghost/archived", json={"archived": True})

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_invalid_archived_filter_is_422(monkeypatch, tmp_path):
    client = await _client_with_sessions(monkeypatch, tmp_path)

    response = client.get("/api/sessions", params={"archived": "bogus"})

    assert response.status_code == 422
