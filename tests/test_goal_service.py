"""Goal state machine: legal moves, guards, and boot sweeps."""

from __future__ import annotations

import time

import pytest

from nova.db.in_memory.repository import InMemoryRepository
from nova.goal.service import MAX_OBJECTIVE, GoalService, get_boot_id

pytestmark = pytest.mark.asyncio


def _service() -> GoalService:
    return GoalService(InMemoryRepository())


async def test_set_and_get_roundtrip_with_wire_shape() -> None:
    service = _service()
    goal = await service.set_objective("s1", "ship the release")

    assert goal.status == "active"
    assert goal.rounds == 0
    assert goal.stalls == 0
    assert goal.boot == get_boot_id()
    assert (await service.get("s1")) == goal
    assert goal.to_dict() == {
        "id": goal.id,
        "objective": "ship the release",
        "status": "active",
        "reason": "",
        "rounds": 0,
        "max_rounds": 50,
        "stalls": 0,
        "updated_at": goal.updated_at,
    }


async def test_set_rejects_empty_and_oversized_objectives() -> None:
    service = _service()
    with pytest.raises(ValueError):
        await service.set_objective("s1", "   ")
    with pytest.raises(ValueError):
        await service.set_objective("s1", "x" * (MAX_OBJECTIVE + 1))
    assert await service.get("s1") is None


async def test_pause_resume_clear_legal_and_illegal_moves() -> None:
    service = _service()
    assert await service.pause("s1", "why") is False
    assert await service.resume("s1") is False
    assert await service.clear("s1") is False

    await service.set_objective("s1", "goal")
    assert await service.resume("s1") is False
    assert await service.pause("s1", "Paused by the user") is True
    paused = await service.get("s1")
    assert paused is not None and paused.status == "paused"
    assert paused.reason == "Paused by the user"
    assert await service.pause("s1", "again") is False

    assert await service.resume("s1") is True
    resumed = await service.get("s1")
    assert resumed is not None
    assert resumed.status == "active"
    assert resumed.rounds == 1
    assert resumed.stalls == 0

    assert await service.clear("s1") is True
    assert await service.get("s1") is None


async def test_settle_drops_a_stale_write_after_user_pause() -> None:
    service = _service()
    goal = await service.set_objective("s1", "goal")
    assert await service.pause("s1", "Paused by the user") is True

    assert await service.settle("s1", goal, "complete", "done") is False
    current = await service.get("s1")
    assert current is not None and current.status == "paused"

    assert await service.settle("s1", current, "complete", "done") is True
    settled = await service.get("s1")
    assert settled is not None and settled.status == "complete"


async def test_pause_stale_boots_only_touches_older_processes() -> None:
    repository = InMemoryRepository()
    service = GoalService(repository)
    now = int(time.time() * 1000)
    await repository.save_goal(
        {
            "root_session_id": "old",
            "goal_id": "g-old",
            "objective": "stale",
            "status": "active",
            "reason": "",
            "rounds": 2,
            "max_rounds": 50,
            "stalls": 0,
            "boot": "another-process",
            "last_turn_at": 0,
            "updated_at": now,
        }
    )
    await repository.save_goal(
        {
            "root_session_id": "mine",
            "goal_id": "g-mine",
            "objective": "fresh",
            "status": "active",
            "reason": "",
            "rounds": 0,
            "max_rounds": 50,
            "stalls": 0,
            "boot": get_boot_id(),
            "last_turn_at": 0,
            "updated_at": now,
        }
    )

    assert await service.pause_stale_boots() == 1
    stale = await service.get("old")
    assert stale is not None and stale.status == "paused"
    assert stale.reason == "The server restarted while the goal was active"
    fresh = await service.get("mine")
    assert fresh is not None and fresh.status == "active"


async def test_child_session_shares_the_root_goal() -> None:
    repository = InMemoryRepository()
    repository._sessions["root"] = {
        "id": "root",
        "parent_id": None,
        "message_count": 0,
        "turn_count": 0,
    }
    repository._sessions["child"] = {
        "id": "child",
        "parent_id": "root",
        "message_count": 0,
        "turn_count": 0,
    }
    service = GoalService(repository)

    await service.set_objective("child", "from the child")
    assert (await service.get("root")) is not None
    assert (await service.get("root")) == (await service.get("child"))


async def test_sqlite_goal_roundtrip() -> None:
    from nova.db.config import DatabaseConfig
    from nova.db.sqlite.repository import SqliteRepository

    repository = SqliteRepository(DatabaseConfig(path=":memory:"))
    await repository.connect()
    try:
        service = GoalService(repository)
        goal = await service.set_objective("s1", "persist me")
        assert await service.get("s1") == goal
        assert await service.pause("s1", "bye") is True
        assert (await service.get("s1")).status == "paused"  # type: ignore[union-attr]
    finally:
        await repository.close()
