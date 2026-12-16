"""Goal HTTP endpoints: shape, validation, and arming without kickoff."""

from __future__ import annotations

import os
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
def arm() -> Mock:
    return Mock()


@pytest.fixture()
def client(
    repository: InMemoryRepository,
    arm: Mock,
    monkeypatch: pytest.MonkeyPatch,
) -> TestClient:
    async def fake_data_source() -> Any:
        return repository

    monkeypatch.setattr("nova.db.get_default_data_source", fake_data_source)
    chat_service = SimpleNamespace(
        goal_runner=SimpleNamespace(
            start_resume=AsyncMock(return_value=True),
            disarm=Mock(),
            arm=arm,
            ensure_wait_loop=Mock(),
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


def test_set_goal_validates_and_arms_without_kickoff(
    client: TestClient, arm: Mock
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
        "token_budget",
        "tokens_used",
        "parse_failures",
        "transport_failures",
        "gates",
        "contract",
        "waiting_on_pid",
        "waiting_on_session",
        "waiting_until",
        "waiting_reason",
        "waiting_since",
        "blocker_checks",
        "next_blocker_check_at",
    }

    arm.assert_called_once_with("s1")


def test_set_with_token_budget_validates_and_passes_through(
    client: TestClient,
) -> None:
    assert (
        client.post(
            "/api/sessions/s1/goal",
            json={"action": "set", "objective": "goal", "token_budget": 0},
        ).status_code
        == 400
    )
    response = client.post(
        "/api/sessions/s1/goal",
        json={"action": "set", "objective": "goal", "token_budget": 500},
    )
    assert response.status_code == 200
    assert response.json()["goal"]["token_budget"] == 500


@pytest.mark.asyncio
async def test_resume_allows_blocked_goal(
    client: TestClient, repository: InMemoryRepository
) -> None:
    from nova.goal.service import GoalService

    assert (
        client.post(
            "/api/sessions/s1/goal", json={"action": "set", "objective": "goal"}
        ).status_code
        == 200
    )
    service = GoalService(repository)
    current = await service.get("s1")
    assert current is not None
    assert await service.settle("s1", current, "blocked", "need help") is True

    resumed = client.post("/api/sessions/s1/goal", json={"action": "resume"})
    assert resumed.status_code == 200
    assert resumed.json()["goal"]["status"] == "active"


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


def test_set_with_gates_persists_and_echoes_them(client: TestClient) -> None:
    response = client.post(
        "/api/sessions/s1/goal",
        json={"action": "set", "objective": "goal", "gates": ["echo hi"]},
    )
    assert response.status_code == 200
    gates = response.json()["goal"]["gates"]
    assert gates == [
        {
            "command": "echo hi",
            "timeout_seconds": 300,
            "max_retries": 3,
            "attempts": 0,
            "last_exit_code": None,
            "last_output_tail": "",
        }
    ]

    reread = client.get("/api/sessions/s1/goal")
    assert reread.status_code == 200
    assert reread.json()["goal"]["gates"] == gates


def test_set_with_bad_gates_is_400(client: TestClient) -> None:
    assert (
        client.post(
            "/api/sessions/s1/goal",
            json={"action": "set", "objective": "goal", "gates": ["   "]},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/sessions/s1/goal",
            json={"action": "set", "objective": "goal", "gates": ["x" * 2001]},
        ).status_code
        == 400
    )


def test_gate_add_remove_clear(client: TestClient) -> None:
    assert (
        client.post(
            "/api/sessions/s1/goal", json={"action": "set", "objective": "goal"}
        ).status_code
        == 200
    )
    assert (
        client.post("/api/sessions/s1/goal", json={"action": "gate_add"}).status_code
        == 400
    )
    assert (
        client.post(
            "/api/sessions/s1/goal", json={"action": "gate_add", "gate": "  "}
        ).status_code
        == 400
    )

    added = client.post(
        "/api/sessions/s1/goal", json={"action": "gate_add", "gate": "echo a"}
    )
    assert added.status_code == 200
    assert [gate["command"] for gate in added.json()["goal"]["gates"]] == ["echo a"]

    added = client.post(
        "/api/sessions/s1/goal", json={"action": "gate_add", "gate": "echo b"}
    )
    assert [gate["command"] for gate in added.json()["goal"]["gates"]] == [
        "echo a",
        "echo b",
    ]

    assert (
        client.post(
            "/api/sessions/s1/goal", json={"action": "gate_remove"}
        ).status_code
        == 409
    )
    missing = client.post(
        "/api/sessions/s1/goal", json={"action": "gate_remove", "gate_index": 7}
    )
    assert missing.status_code == 409
    assert missing.json()["detail"] == "Gate index out of range."

    removed = client.post(
        "/api/sessions/s1/goal", json={"action": "gate_remove", "gate_index": 0}
    )
    assert removed.status_code == 200
    assert [gate["command"] for gate in removed.json()["goal"]["gates"]] == ["echo b"]

    cleared = client.post("/api/sessions/s1/goal", json={"action": "gate_clear"})
    assert cleared.status_code == 200
    assert cleared.json()["goal"]["gates"] == []


def test_gate_actions_without_a_goal_are_409(client: TestClient) -> None:
    assert (
        client.post(
            "/api/sessions/s1/goal", json={"action": "gate_add", "gate": "echo a"}
        ).status_code
        == 409
    )
    assert (
        client.post(
            "/api/sessions/s1/goal", json={"action": "gate_remove", "gate_index": 0}
        ).status_code
        == 409
    )
    assert (
        client.post("/api/sessions/s1/goal", json={"action": "gate_clear"}).status_code
        == 409
    )


def test_gate_add_beyond_the_limit_is_400(client: TestClient) -> None:
    assert (
        client.post(
            "/api/sessions/s1/goal",
            json={
                "action": "set",
                "objective": "goal",
                "gates": [f"echo {index}" for index in range(10)],
            },
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/sessions/s1/goal", json={"action": "gate_add", "gate": "echo extra"}
        ).status_code
        == 400
    )


def test_token_budget_clamps_to_the_configured_ceiling(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    import nova.server.routers.goal as goal_router

    monkeypatch.setattr(
        goal_router,
        "get_settings",
        lambda: SimpleNamespace(
            goals=SimpleNamespace(
                judge_provider="", judge_model="", max_token_budget=100
            )
        ),
    )

    capped = client.post(
        "/api/sessions/s1/goal", json={"action": "set", "objective": "goal"}
    )
    assert capped.status_code == 200
    assert capped.json()["goal"]["token_budget"] == 100

    clamped = client.post(
        "/api/sessions/s1/goal",
        json={"action": "set", "objective": "goal", "token_budget": 500},
    )
    assert clamped.status_code == 200
    assert clamped.json()["goal"]["token_budget"] == 100

    kept = client.post(
        "/api/sessions/s1/goal",
        json={"action": "set", "objective": "goal", "token_budget": 40},
    )
    assert kept.status_code == 200
    assert kept.json()["goal"]["token_budget"] == 40


def test_wait_needs_an_active_goal_and_a_target(client: TestClient) -> None:
    assert (
        client.post("/api/sessions/s1/goal", json={"action": "wait"}).status_code
        == 409
    )
    assert (
        client.post(
            "/api/sessions/s1/goal", json={"action": "set", "objective": "goal"}
        ).status_code
        == 200
    )
    assert (
        client.post("/api/sessions/s1/goal", json={"action": "wait"}).status_code
        == 400
    )
    dead = client.post(
        "/api/sessions/s1/goal",
        json={"action": "wait", "wait_pid": 1 << 22},
    )
    assert dead.status_code == 400
    assert dead.json()["detail"] == "pid is not alive on this host"


def test_wait_parks_and_unwait_lifts(client: TestClient) -> None:
    assert (
        client.post(
            "/api/sessions/s1/goal", json={"action": "set", "objective": "goal"}
        ).status_code
        == 200
    )
    parked = client.post(
        "/api/sessions/s1/goal",
        json={"action": "wait", "wait_seconds": 60},
    )
    assert parked.status_code == 200
    goal = parked.json()["goal"]
    assert goal["status"] == "active"
    assert goal["waiting_since"] > 0
    assert goal["waiting_until"] > goal["waiting_since"]

    reread = client.get("/api/sessions/s1/goal")
    assert reread.status_code == 200
    assert reread.json()["goal"]["waiting_since"] == goal["waiting_since"]

    lifted = client.post("/api/sessions/s1/goal", json={"action": "unwait"})
    assert lifted.status_code == 200
    assert lifted.json()["goal"]["waiting_since"] == 0
    assert lifted.json()["goal"]["status"] == "active"


def test_unwait_without_a_barrier_is_409(client: TestClient) -> None:
    assert (
        client.post("/api/sessions/s1/goal", json={"action": "unwait"}).status_code
        == 409
    )
    assert (
        client.post(
            "/api/sessions/s1/goal", json={"action": "set", "objective": "goal"}
        ).status_code
        == 200
    )
    assert (
        client.post("/api/sessions/s1/goal", json={"action": "unwait"}).status_code
        == 409
    )
    parked = client.post(
        "/api/sessions/s1/goal",
        json={"action": "wait", "wait_pid": os.getpid()},
    )
    assert parked.status_code == 200
    assert parked.json()["goal"]["waiting_on_pid"] == os.getpid()
    assert (
        client.post("/api/sessions/s1/goal", json={"action": "unwait"}).status_code
        == 200
    )
