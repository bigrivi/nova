"""Goal SSE push: bus frame shape, runner notify, and endpoint echo."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from nova.db.in_memory.repository import InMemoryRepository
from nova.goal.service import GoalService
from nova.server.goal_runner import GoalRunner, Verdict
from nova.server.routers.goal import router
from nova.server.session_event_bus import SessionEventBus

_GOAL_KEYS = {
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


def _repo() -> InMemoryRepository:
    repository = InMemoryRepository()
    repository._sessions["s1"] = {
        "id": "s1",
        "parent_id": None,
        "message_count": 0,
        "turn_count": 0,
    }
    return repository


def test_publish_goal_broadcasts_frame_shape() -> None:
    bus = SessionEventBus()
    queue = bus.subscribe()
    payload: dict[str, object] = {
        "id": "g1",
        "objective": "ship it",
        "status": "active",
        "reason": "",
        "rounds": 1,
        "max_rounds": 50,
        "stalls": 0,
        "updated_at": 123,
    }

    bus.publish_goal("s1", payload)

    assert queue.get_nowait() == {
        "type": "goal",
        "session_id": "s1",
        "goal": payload,
    }

    bus.publish_goal("s1", None)

    assert queue.get_nowait() == {
        "type": "goal",
        "session_id": "s1",
        "goal": None,
    }


def _runner(
    repository: InMemoryRepository,
    verdict: Verdict,
    calls: list[tuple[str, dict[str, object] | None]],
    *,
    start_result: bool = True,
    fail_push: bool = False,
) -> GoalRunner:
    async def fake_judge(session_id: str, goal: object) -> Verdict:
        return verdict

    async def fake_start(session_id: str, text: str, metadata: dict[str, str]) -> bool:
        return start_result

    def record(session_id: str, goal: dict[str, object] | None) -> None:
        if fail_push:
            raise RuntimeError("subscriber went away")
        calls.append((session_id, goal))

    return GoalRunner(
        SimpleNamespace(_on_goal_changed=record),
        data_source=repository,
        judge=fake_judge,  # type: ignore[arg-type]
        start_turn=fake_start,
    )


@pytest.mark.asyncio
async def test_advance_and_settle_each_push_once() -> None:
    repository = _repo()
    await GoalService(repository).set_objective("s1", "goal", max_rounds=1)
    calls: list[tuple[str, dict[str, object] | None]] = []
    runner = _runner(
        repository, Verdict(verdict="continue", reason="first step"), calls
    )

    await runner._loop("s1")

    assert [session_id for session_id, _ in calls] == ["s1", "s1"]
    first = calls[0][1]
    second = calls[1][1]
    assert isinstance(first, dict) and isinstance(second, dict)
    assert first["status"] == "active" and first["rounds"] == 1
    assert set(first) == _GOAL_KEYS
    assert second["status"] == "paused"


@pytest.mark.asyncio
async def test_done_settle_pushes_complete() -> None:
    repository = _repo()
    await GoalService(repository).set_objective("s1", "goal")
    calls: list[tuple[str, dict[str, object] | None]] = []
    runner = _runner(repository, Verdict(verdict="done", reason="all done"), calls)

    await runner._loop("s1")

    assert len(calls) == 1
    payload = calls[0][1]
    assert isinstance(payload, dict)
    assert payload["status"] == "complete"
    assert payload["reason"] == "all done"


@pytest.mark.asyncio
async def test_failing_callback_does_not_break_loop() -> None:
    repository = _repo()
    await GoalService(repository).set_objective("s1", "goal")
    calls: list[tuple[str, dict[str, object] | None]] = []
    runner = _runner(
        repository,
        Verdict(verdict="done", reason="all done"),
        calls,
        fail_push=True,
    )

    await runner._loop("s1")

    goal = await GoalService(repository).get("s1")
    assert goal is not None and goal.status == "complete"


@pytest.mark.asyncio
async def test_missing_callback_is_silently_skipped() -> None:
    repository = _repo()
    await GoalService(repository).set_objective("s1", "goal")

    async def fake_judge(session_id: str, goal: object) -> Verdict:
        return Verdict(verdict="done", reason="all done")

    async def fake_start(session_id: str, text: str, metadata: dict[str, str]) -> bool:
        raise AssertionError("no turn should start for a done goal")

    runner = GoalRunner(
        SimpleNamespace(),
        data_source=repository,
        judge=fake_judge,  # type: ignore[arg-type]
        start_turn=fake_start,
    )

    await runner._loop("s1")

    goal = await GoalService(repository).get("s1")
    assert goal is not None and goal.status == "complete"


@pytest.fixture()
def goal_client(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[TestClient, Mock]:
    repository = _repo()

    async def fake_data_source() -> Any:
        return repository

    monkeypatch.setattr("nova.db.get_default_data_source", fake_data_source)
    publish_goal = Mock()
    chat_service = SimpleNamespace(
        goal_runner=SimpleNamespace(
            start_resume=AsyncMock(return_value=True),
            disarm=Mock(),
            arm=Mock(),
        )
    )
    app = FastAPI()
    app.state.context = SimpleNamespace(
        chat_service=chat_service,
        session_event_bus=SimpleNamespace(publish_goal=publish_goal),
    )
    app.include_router(router)
    return TestClient(app, raise_server_exceptions=False), publish_goal


def test_goal_endpoints_echo_state_changes(
    goal_client: tuple[TestClient, Mock],
) -> None:
    client, publish_goal = goal_client

    created = client.post(
        "/api/sessions/s1/goal", json={"action": "set", "objective": "ship it"}
    )
    assert created.status_code == 200
    assert publish_goal.call_count == 1
    session_id, payload = publish_goal.call_args.args
    assert session_id == "s1"
    assert isinstance(payload, dict)
    assert set(payload) == _GOAL_KEYS
    assert payload["status"] == "active"
    goal_id = payload["id"]

    paused = client.post("/api/sessions/s1/goal", json={"action": "pause"})
    assert paused.status_code == 200
    assert publish_goal.call_count == 2
    _, paused_payload = publish_goal.call_args.args
    assert isinstance(paused_payload, dict)
    assert paused_payload["id"] == goal_id
    assert paused_payload["status"] == "paused"

    resumed = client.post("/api/sessions/s1/goal", json={"action": "resume"})
    assert resumed.status_code == 200
    assert publish_goal.call_count == 3
    _, resumed_payload = publish_goal.call_args.args
    assert isinstance(resumed_payload, dict)
    assert resumed_payload["id"] == goal_id
    assert resumed_payload["status"] == "active"

    cleared = client.post("/api/sessions/s1/goal", json={"action": "clear"})
    assert cleared.status_code == 200
    assert cleared.json() == {"goal": None}
    assert publish_goal.call_count == 4
    assert publish_goal.call_args.args == ("s1", None)
