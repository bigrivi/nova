"""Goal state machine: legal moves, guards, and boot sweeps."""

from __future__ import annotations

import time
from dataclasses import replace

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
        "token_budget": None,
        "tokens_used": 0,
        "parse_failures": 0,
        "transport_failures": 0,
        "gates": [],
        "contract": {
            "outcome": "",
            "verification": "",
            "constraints": "",
            "boundaries": "",
            "stop_when": "",
        },
        "waiting_on_pid": None,
        "waiting_on_session": None,
        "waiting_until": 0,
        "waiting_reason": "",
        "waiting_since": 0,
        "blocker_checks": 0,
        "next_blocker_check_at": 0,
    }


async def test_set_objective_token_budget_validation() -> None:
    service = _service()
    with pytest.raises(ValueError):
        await service.set_objective("s1", "goal", token_budget=0)
    with pytest.raises(ValueError):
        await service.set_objective("s1", "goal", token_budget=-5)
    goal = await service.set_objective("s1", "goal", token_budget=100)
    assert goal.token_budget == 100
    assert goal.tokens_used == 0
    assert goal.parse_failures == 0
    assert goal.transport_failures == 0


async def test_settle_accepts_new_statuses_and_keeps_counters() -> None:
    service = _service()
    goal = await service.set_objective("s1", "goal")
    assert await service.settle("s1", goal, "blocked", "need help") is True
    current = await service.get("s1")
    assert current is not None and current.status == "blocked"
    assert current.tokens_used == 0

    assert await service.resume("s1") is True
    resumed = await service.get("s1")
    assert resumed is not None and resumed.status == "active"

    assert (
        await service.settle(
            "s1",
            resumed,
            "usage_limited",
            "no quota",
            tokens_used=50,
            transport_failures=5,
        )
        is True
    )
    limited = await service.get("s1")
    assert limited is not None and limited.status == "usage_limited"
    assert limited.tokens_used == 50
    assert limited.transport_failures == 5
    assert limited.parse_failures == 0


async def test_resume_from_limited_statuses_resets_tokens_and_counters() -> None:
    service = _service()
    for status in ("blocked", "budget_limited", "usage_limited", "paused"):
        goal = await service.set_objective("s1", "goal")
        assert await service.settle(
            "s1",
            goal,
            status,
            "wait",
            tokens_used=77,
            parse_failures=2,
            transport_failures=3,
        )
        assert await service.resume("s1") is True
        resumed = await service.get("s1")
        assert resumed is not None and resumed.status == "active"
        assert resumed.rounds == 1
        assert resumed.stalls == 0
        assert resumed.tokens_used == 0
        assert resumed.parse_failures == 0
        assert resumed.transport_failures == 0

    goal = await service.set_objective("s1", "goal")
    assert await service.settle("s1", goal, "complete", "done") is True
    assert await service.resume("s1") is False


async def test_advance_carries_tokens_and_counters() -> None:
    service = _service()
    goal = await service.set_objective("s1", "goal")
    advanced = await service.advance(
        "s1",
        goal,
        1,
        0,
        "step",
        tokens_used=120,
        parse_failures=1,
        transport_failures=2,
    )
    assert advanced is not None
    assert advanced.tokens_used == 120
    assert advanced.parse_failures == 1
    assert advanced.transport_failures == 2
    kept = await service.advance("s1", advanced, 2, 0, "next")
    assert kept is not None
    assert kept.tokens_used == 120
    assert kept.parse_failures == 1
    assert kept.transport_failures == 2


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


async def test_gates_roundtrip_as_json_and_lists() -> None:
    service = _service()
    goal = await service.set_objective("s1", "goal", gates=["echo a", "echo b"])

    assert len(goal.gates) == 2
    assert goal.gates[0].command == "echo a"
    assert goal.gates[0].timeout_seconds == 300
    assert goal.gates[0].max_retries == 3
    assert goal.gates[0].attempts == 0
    assert goal.gates[0].last_exit_code is None
    assert goal.gates[0].last_output_tail == ""
    assert (await service.get("s1")) == goal

    record = {
        "root_session_id": "s1",
        "goal_id": goal.id,
        "objective": "goal",
        "status": "active",
        "reason": "",
        "rounds": 0,
        "max_rounds": 50,
        "stalls": 0,
        "boot": goal.boot,
        "last_turn_at": 0,
        "updated_at": goal.updated_at,
        "gates": [gate.to_dict() for gate in goal.gates],
    }
    from nova.goal.service import _from_record as from_record

    assert from_record(record).gates == goal.gates


async def test_record_gate_result_success_clears_and_failure_counts() -> None:
    service = _service()
    goal = await service.set_objective("s1", "goal", gates=["echo a", "echo b"])

    cleared = await service.record_gate_result("s1", goal, 1, 2, "boom")
    assert cleared is not None
    assert cleared.gates[1].attempts == 1
    assert cleared.gates[1].last_exit_code == 2
    assert cleared.gates[1].last_output_tail == "boom"

    again = await service.record_gate_result("s1", cleared, 1, 2, "boom")
    assert again is not None
    assert again.gates[1].attempts == 2

    passed = await service.record_gate_result("s1", again, 1, 0, "ignored")
    assert passed is not None
    assert passed.gates[1].attempts == 0
    assert passed.gates[1].last_exit_code == 0
    assert passed.gates[1].last_output_tail == ""
    assert (await service.get("s1")) == passed


async def test_record_gate_result_caps_the_tail_at_its_end() -> None:
    service = _service()
    goal = await service.set_objective("s1", "goal", gates=["echo a"])

    tail = "A" * 3500 + "END"
    updated = await service.record_gate_result("s1", goal, 0, 1, tail)

    assert updated is not None
    assert len(updated.gates[0].last_output_tail) == 3000
    assert updated.gates[0].last_output_tail.endswith("END")


async def test_record_gate_result_stale_returns_none() -> None:
    service = _service()
    goal = await service.set_objective("s1", "goal", gates=["echo a"])
    assert await service.pause("s1", "Paused by the user") is True

    assert await service.record_gate_result("s1", goal, 0, 0, "") is None
    assert await service.record_gate_result("s1", goal, 9, 1, "x") is None


async def test_set_objective_rejects_bad_gates() -> None:
    service = _service()
    with pytest.raises(ValueError):
        await service.set_objective("s1", "goal", gates=["   "])
    with pytest.raises(ValueError):
        await service.set_objective("s1", "goal", gates=["x" * 2001])
    with pytest.raises(ValueError):
        await service.set_objective("s1", "goal", gates=[f"cmd {i}" for i in range(11)])
    assert await service.get("s1") is None


async def test_set_gates_replaces_and_validates() -> None:
    service = _service()
    goal = await service.set_objective("s1", "goal", gates=["echo a"])
    updated = await service.set_gates("s1", goal, ["echo b", "echo c"])

    assert updated is not None
    assert [gate.command for gate in updated.gates] == ["echo b", "echo c"]
    assert all(gate.attempts == 0 for gate in updated.gates)
    assert (await service.get("s1")) == updated

    with pytest.raises(ValueError):
        await service.set_gates("s1", updated, [""])
    assert await service.pause("s1", "Paused by the user") is True
    assert await service.set_gates("s1", updated, ["echo d"]) is None


async def test_sqlite_goal_gates_roundtrip() -> None:
    from nova.db.config import DatabaseConfig
    from nova.db.sqlite.repository import SqliteRepository

    repository = SqliteRepository(DatabaseConfig(path=":memory:"))
    await repository.connect()
    try:
        service = GoalService(repository)
        goal = await service.set_objective("s1", "persist me", gates=["echo hi"])
        assert await service.get("s1") == goal
        updated = await service.record_gate_result("s1", goal, 0, 1, "nope")
        assert updated is not None
        assert (await service.get("s1")) == updated
    finally:
        await repository.close()


async def test_wait_barrier_park_and_clear_roundtrip() -> None:
    service = _service()
    goal = await service.set_objective("s1", "goal")

    parked = await service.park_wait(
        "s1", goal, pid=123, session="s9", until_ms=999, reason="waiting"
    )
    assert parked is not None
    assert parked.status == "active"
    assert parked.waiting_on_pid == 123
    assert parked.waiting_on_session == "s9"
    assert parked.waiting_until == 999
    assert parked.waiting_reason == "waiting"
    assert parked.waiting_since > 0
    assert (await service.get("s1")) == parked
    assert parked.to_dict()["waiting_on_pid"] == 123
    assert parked.to_dict()["waiting_on_session"] == "s9"

    assert await service.park_wait(
        "s1", replace(goal, updated_at=goal.updated_at - 1), pid=1
    ) is None
    assert await service.clear_wait(
        "s1", replace(goal, updated_at=goal.updated_at - 1)
    ) is None

    cleared = await service.clear_wait("s1", parked)
    assert cleared is not None
    assert cleared.status == "active"
    assert cleared.waiting_on_pid is None
    assert cleared.waiting_on_session is None
    assert cleared.waiting_until == 0
    assert cleared.waiting_since == 0
    assert cleared.to_dict()["waiting_on_pid"] is None
    assert cleared.to_dict()["waiting_since"] == 0


async def test_blocker_schedule_miss_and_token_accounting() -> None:
    service = _service()
    goal = await service.set_objective("s1", "goal")
    assert await service.settle("s1", goal, "blocked", "need creds") is True
    blocked = await service.get("s1")
    assert blocked is not None

    scheduled = await service.schedule_blocker_check("s1", blocked, 0.05)
    assert scheduled is not None
    assert scheduled.next_blocker_check_at >= scheduled.updated_at
    assert await service.schedule_blocker_check(
        "s1", replace(blocked, updated_at=blocked.updated_at - 1), 1
    ) is None

    banked = await service.account_tokens("s1", scheduled, 77)
    assert banked is not None
    assert banked.tokens_used == 77
    assert banked.status == "blocked"
    # Banking moves the baseline so the next delta never recounts this spend.
    assert banked.last_turn_at >= scheduled.last_turn_at
    assert await service.account_tokens(
        "s1", replace(scheduled, updated_at=scheduled.updated_at - 1), 1
    ) is None

    missed = await service.record_blocker_miss("s1", banked)
    assert missed is not None
    assert missed.blocker_checks == 1
    assert missed.next_blocker_check_at == 0
    assert missed.tokens_used == 77
    assert await service.record_blocker_miss(
        "s1", replace(banked, updated_at=banked.updated_at - 1)
    ) is None


async def test_resume_without_budget_reset_keeps_rounds_and_tokens() -> None:
    service = _service()
    goal = await service.set_objective("s1", "goal")
    advanced = await service.advance("s1", goal, 4, 1, "step", tokens_used=77)
    assert advanced is not None
    parked = await service.park_wait("s1", advanced, pid=5, reason="hold")
    assert parked is not None
    assert await service.settle("s1", parked, "blocked", "need creds") is True

    assert await service.resume("s1", reset_budget=False) is True
    resumed = await service.get("s1")
    assert resumed is not None
    assert resumed.status == "active"
    assert resumed.rounds == 4
    assert resumed.tokens_used == 77
    assert resumed.stalls == 0
    assert resumed.parse_failures == 0
    assert resumed.transport_failures == 0
    assert resumed.waiting_on_pid is None
    assert resumed.waiting_since == 0
    assert resumed.blocker_checks == 0


async def test_resume_default_clears_wait_barrier_and_budget() -> None:
    service = _service()
    goal = await service.set_objective("s1", "goal")
    parked = await service.park_wait("s1", goal, pid=5, reason="hold")
    assert parked is not None
    assert await service.pause("s1", "Paused by the user") is True

    assert await service.resume("s1") is True
    resumed = await service.get("s1")
    assert resumed is not None
    assert (resumed.rounds, resumed.tokens_used) == (1, 0)
    assert resumed.waiting_since == 0
    assert resumed.waiting_on_pid is None


async def test_sqlite_goal_wait_fields_roundtrip() -> None:
    from nova.db.config import DatabaseConfig
    from nova.db.sqlite.repository import SqliteRepository

    repository = SqliteRepository(DatabaseConfig(path=":memory:"))
    await repository.connect()
    try:
        service = GoalService(repository)
        goal = await service.set_objective("s1", "persist me")
        parked = await service.park_wait(
            "s1", goal, pid=4242, session="s9", until_ms=123, reason="hold"
        )
        assert parked is not None
        assert await service.get("s1") == parked
        missed = await service.record_blocker_miss("s1", parked)
        assert missed is not None
        assert missed.blocker_checks == 1
        assert await service.settle("s1", missed, "blocked", "stuck") is True
        blocked = await service.get("s1")
        assert blocked is not None
        assert blocked.waiting_on_pid == 4242
        assert blocked.blocker_checks == 1
        assert await service.resume("s1", reset_budget=False) is True
        resumed = await service.get("s1")
        assert resumed is not None
        assert resumed.waiting_since == 0
        assert resumed.blocker_checks == 0
    finally:
        await repository.close()


async def test_settle_moves_the_token_baseline() -> None:
    service = _service()
    goal = await service.set_objective("s1", "goal")

    assert await service.settle("s1", goal, "blocked", "need help") is True
    settled = await service.get("s1")
    assert settled is not None and settled.status == "blocked"
    assert settled.last_turn_at >= goal.last_turn_at
    assert settled.last_turn_at == settled.updated_at


async def test_resume_resets_gate_attempts() -> None:
    service = _service()
    goal = await service.set_objective("s1", "goal", gates=["echo hi"])
    failed = await service.record_gate_result("s1", goal, 0, 2, "boom")
    assert failed is not None
    failed = await service.record_gate_result("s1", failed, 0, 2, "boom")
    assert failed is not None
    failed = await service.record_gate_result("s1", failed, 0, 2, "boom")
    assert failed is not None and failed.gates[0].attempts == 3
    assert await service.settle("s1", failed, "paused", "later") is True

    assert await service.resume("s1") is True
    resumed = await service.get("s1")
    assert resumed is not None and resumed.status == "active"
    assert resumed.gates[0].attempts == 0
    assert resumed.gates[0].last_exit_code is None
    assert resumed.gates[0].last_output_tail == ""
