"""Goal HTTP endpoints: shape, validation, and kickoff."""

from __future__ import annotations

import time
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from nova.db.in_memory.repository import InMemoryRepository
from nova.server.routers.goal import router


@pytest.fixture()
def repository() -> InMemoryRepository:
    repository = InMemoryRepository()
    repository._sessions["s1"] = {
        "id": "s1",
        "parent_id": None,
        "message_count": 0,
        "turn_count": 0,
    }
    return repository


@pytest.fixture()
def kickoff() -> AsyncMock:
    return AsyncMock(return_value=True)


@pytest.fixture()
def client(
    repository: InMemoryRepository,
    kickoff: AsyncMock,
    monkeypatch: pytest.MonkeyPatch,
) -> TestClient:
    async def fake_data_source() -> Any:
        return repository

    monkeypatch.setattr("nova.db.get_default_data_source", fake_data_source)
    chat_service = SimpleNamespace(
        goal_runner=SimpleNamespace(
            start_kickoff=kickoff,
            start_resume=AsyncMock(return_value=True),
            disarm=Mock(),
            arm=Mock(),
        )
    )
    app = FastAPI()
    app.state.context = SimpleNamespace(
        chat_service=chat_service,
        session_event_bus=SimpleNamespace(publish_goal=Mock()),
    )
    app.include_router(router)
    return TestClient(app, raise_server_exceptions=False)


def test_read_goal_missing_session_is_404(client: TestClient) -> None:
    assert client.get("/api/sessions/nope/goal").status_code == 404


def test_read_goal_without_goal_is_null(client: TestClient) -> None:
    response = client.get("/api/sessions/s1/goal")
    assert response.status_code == 200
    assert response.json() == {"goal": None}


def test_set_goal_validates_and_kicks_off(
    client: TestClient, kickoff: AsyncMock
) -> None:
    assert client.post("/api/sessions/s1/goal", json={"action": "set"}).status_code in (
        400,
        422,
    )
    assert (
        client.post(
            "/api/sessions/s1/goal", json={"action": "set", "objective": "   "}
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/sessions/s1/goal",
            json={"action": "set", "objective": "x" * 4001},
        ).status_code
        == 400
    )
    assert (
        client.post("/api/sessions/nope/goal", json={"action": "clear"}).status_code
        == 404
    )

    response = client.post(
        "/api/sessions/s1/goal",
        json={"action": "set", "objective": "ship it", "max_rounds": 10},
    )
    assert response.status_code == 200
    payload = response.json()["goal"]
    assert payload["objective"] == "ship it"
    assert payload["status"] == "active"
    assert payload["max_rounds"] == 10
    assert set(payload) == {
        "id",
        "objective",
        "status",
        "reason",
        "rounds",
        "max_rounds",
        "stalls",
        "updated_at",
    }

    deadline = time.time() + 5
    while time.time() < deadline and not kickoff.await_count:
        time.sleep(0.05)
    kickoff.assert_awaited_once_with("s1")


def test_pause_resume_clear_transitions(client: TestClient) -> None:
    assert (
        client.post("/api/sessions/s1/goal", json={"action": "pause"}).status_code
        == 409
    )
    assert (
        client.post("/api/sessions/s1/goal", json={"action": "resume"}).status_code
        == 409
    )
    assert (
        client.post("/api/sessions/s1/goal", json={"action": "clear"}).status_code
        == 409
    )

    assert (
        client.post(
            "/api/sessions/s1/goal", json={"action": "set", "objective": "goal"}
        ).status_code
        == 200
    )
    paused = client.post("/api/sessions/s1/goal", json={"action": "pause"})
    assert paused.status_code == 200
    assert paused.json()["goal"]["status"] == "paused"
    assert (
        client.post("/api/sessions/s1/goal", json={"action": "pause"}).status_code
        == 409
    )

    resumed = client.post("/api/sessions/s1/goal", json={"action": "resume"})
    assert resumed.status_code == 200
    assert resumed.json()["goal"]["status"] == "active"
    assert resumed.json()["goal"]["rounds"] == 1
    assert (
        client.post("/api/sessions/s1/goal", json={"action": "resume"}).status_code
        == 409
    )

    cleared = client.post("/api/sessions/s1/goal", json={"action": "clear"})
    assert cleared.status_code == 200
    assert cleared.json() == {"goal": None}
    assert client.get("/api/sessions/s1/goal").json() == {"goal": None}
