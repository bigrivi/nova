"""GoalRunner: judge branches, stalls, preemption, and verdict parsing."""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace
from typing import Any

import pytest
from novakit.session.models import NewMessage

from nova.db.in_memory.repository import InMemoryRepository
from nova.goal.service import GoalService
from nova.server.goal_runner import GoalRunner, Verdict, parse_verdict


def _repo() -> InMemoryRepository:
    repository = InMemoryRepository()
    repository._sessions["s1"] = {
        "id": "s1",
        "parent_id": None,
        "message_count": 0,
        "turn_count": 0,
    }
    return repository


def _runner(
    repository: InMemoryRepository,
    verdicts: list[Verdict | BaseException] | Verdict,
    starts: list[dict[str, Any]],
    *,
    start_result: bool = True,
) -> GoalRunner:
    queue: list[Verdict | BaseException] = (
        [verdicts] if isinstance(verdicts, (Verdict, BaseException)) else list(verdicts)
    )
    last = queue[-1] if queue else Verdict(verdict="done", reason="done")

    async def fake_judge(session_id: str, goal: object) -> Verdict:
        item = queue.pop(0) if queue else last
        if isinstance(item, BaseException):
            raise item
        assert isinstance(item, Verdict)
        return item

    async def fake_start(session_id: str, text: str, metadata: dict[str, str]) -> bool:
        starts.append({"session_id": session_id, "text": text, **metadata})
        return start_result

    return GoalRunner(
        SimpleNamespace(),
        data_source=repository,
        judge=fake_judge,  # type: ignore[arg-type]
        start_turn=fake_start,
    )


@pytest.mark.asyncio
async def test_continue_starts_one_round_and_counts_it() -> None:
    repository = _repo()
    service = GoalService(repository)
    await service.set_objective("s1", "goal", max_rounds=1)
    starts: list[dict[str, Any]] = []
    runner = _runner(
        repository, Verdict(verdict="continue", reason="first step"), starts
    )

    await runner._loop("s1")

    assert len(starts) == 1
    goal = await service.get("s1")
    assert goal is not None and goal.rounds == 1


@pytest.mark.asyncio
async def test_done_completes_without_a_new_turn() -> None:
    repository = _repo()
    service = GoalService(repository)
    await service.set_objective("s1", "goal")
    starts: list[dict[str, Any]] = []
    runner = _runner(repository, Verdict(verdict="done", reason="all done"), starts)

    await runner._loop("s1")

    assert starts == []
    goal = await service.get("s1")
    assert goal is not None and goal.status == "complete"


@pytest.mark.asyncio
async def test_blocked_pauses_without_a_new_turn() -> None:
    repository = _repo()
    service = GoalService(repository)
    await service.set_objective("s1", "goal")
    starts: list[dict[str, Any]] = []
    runner = _runner(repository, Verdict(verdict="blocked", reason="needs you"), starts)

    await runner._loop("s1")

    assert starts == []
    goal = await service.get("s1")
    assert goal is not None and goal.status == "paused"
    assert goal.reason == "needs you"


@pytest.mark.asyncio
async def test_same_reason_three_times_pauses_as_stalled() -> None:
    repository = _repo()
    service = GoalService(repository)
    await service.set_objective("s1", "goal")
    await repository.add_message(
        NewMessage(
            session_id="s1",
            role="assistant",
            content="working",
            tool_calls=[{"id": "t1", "name": "exec", "arguments": "{}"}],
            time_created=int(time.time() * 1000) + 3600000,
        )
    )
    starts: list[dict[str, Any]] = []
    runner = _runner(
        repository, Verdict(verdict="continue", reason="keep going"), starts
    )

    await runner._loop("s1")

    goal = await service.get("s1")
    assert goal is not None and goal.status == "paused"
    assert "Not making progress" in goal.reason
    assert len(starts) == 3


@pytest.mark.asyncio
async def test_no_tool_calls_three_times_pauses_as_stalled() -> None:
    repository = _repo()
    service = GoalService(repository)
    await service.set_objective("s1", "goal")
    await repository.add_message(
        NewMessage(session_id="s1", role="user", content="just chatting")
    )
    starts: list[dict[str, Any]] = []
    runner = _runner(
        repository,
        [
            Verdict(verdict="continue", reason="reason one"),
            Verdict(verdict="continue", reason="reason two"),
            Verdict(verdict="continue", reason="reason three"),
            Verdict(verdict="continue", reason="reason four"),
        ],
        starts,
    )

    await runner._loop("s1")

    goal = await service.get("s1")
    assert goal is not None and goal.status == "paused"
    assert "Not making progress" in goal.reason
    assert len(starts) == 2


@pytest.mark.asyncio
async def test_running_background_task_skips_judge_and_turn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repository = _repo()
    service = GoalService(repository)
    await service.set_objective("s1", "goal")
    monkeypatch.setattr("nova.tasks.manager.has_running", lambda session_id: True)
    calls: list[str] = []

    async def counting_judge(session_id: str, goal: object) -> Verdict:
        calls.append(session_id)
        return Verdict(verdict="done", reason="done")

    async def counting_start(
        session_id: str, text: str, metadata: dict[str, str]
    ) -> bool:
        calls.append("start")
        return True

    runner = GoalRunner(
        SimpleNamespace(),
        data_source=repository,
        judge=counting_judge,  # type: ignore[arg-type]
        start_turn=counting_start,
    )

    await runner._loop("s1")

    assert calls == []
    goal = await service.get("s1")
    assert goal is not None and goal.status == "active"


@pytest.mark.asyncio
async def test_busy_session_pauses_with_typing_reason() -> None:
    repository = _repo()
    service = GoalService(repository)
    await service.set_objective("s1", "goal")
    starts: list[dict[str, Any]] = []
    runner = _runner(
        repository,
        Verdict(verdict="continue", reason="go"),
        starts,
        start_result=False,
    )

    await runner._loop("s1")

    assert len(starts) == 1
    goal = await service.get("s1")
    assert goal is not None and goal.status == "paused"
    assert goal.reason == "Paused while you were typing"


@pytest.mark.asyncio
async def test_judge_failure_continues_and_is_counted_as_stall() -> None:
    repository = _repo()
    service = GoalService(repository)
    await service.set_objective("s1", "goal")
    await repository.add_message(
        NewMessage(session_id="s1", role="user", content="just chatting")
    )
    starts: list[dict[str, Any]] = []
    runner = _runner(repository, RuntimeError("boom"), starts)  # type: ignore[list-item]

    await runner._loop("s1")

    goal = await service.get("s1")
    assert goal is not None and goal.status == "paused"
    assert "Not making progress" in goal.reason
    assert "reviewer gave no usable verdict" in goal.reason


@pytest.mark.asyncio
async def test_on_turn_end_ignores_foreign_origins_and_dedupes() -> None:
    repository = _repo()
    service = GoalService(repository)
    await service.set_objective("s1", "goal")
    calls: list[str] = []

    async def fake_loop(session_id: str) -> None:
        calls.append(session_id)
        await asyncio.sleep(0.05)

    runner = GoalRunner(SimpleNamespace(), data_source=repository)
    runner._loop = fake_loop  # type: ignore[method-assign]
    runner.arm("s1")

    runner.on_turn_end("s1", "subagent")
    runner.on_turn_end("s1", "user")
    runner.on_turn_end("s1", "headless")
    await asyncio.sleep(0.15)

    assert calls == ["s1"]


def test_parse_verdict_accepts_fences_and_rejects_garbage() -> None:
    fenced = '```json\n{"verdict": "done", "reason": "all green"}\n```'
    assert parse_verdict(fenced) == Verdict(verdict="done", reason="all green")
    padded = (
        'sure, here: {"verdict": "continue", "reason": "more", "next_step": "x"} bye'
    )
    assert parse_verdict(padded) == Verdict(
        verdict="continue", reason="more", next_step="x"
    )
    assert parse_verdict("not json at all") is None
    assert parse_verdict("") is None
    assert parse_verdict(None) is None
    assert parse_verdict('{"verdict": "wait", "reason": "x"}') is None
    assert parse_verdict('{"verdict": "done"}') is None


@pytest.mark.asyncio
async def test_kickoff_waits_out_a_busy_slot_and_retries() -> None:
    repository = _repo()
    service = GoalService(repository)
    await service.set_objective("s1", "make the suite pass")
    attempts: list[str] = []
    freed = asyncio.Event()

    class _Registry:
        async def wait_free(self, session_id: str) -> None:
            await freed.wait()

    async def fake_start(
        session_id: str, text: str, metadata: dict[str, str]
    ) -> bool:
        attempts.append(metadata.get("goal_id", ""))
        if len(attempts) == 1:
            freed.set()
            return False
        return True

    async def unused_judge(session_id: str, goal: object) -> Verdict:
        raise AssertionError("judge must not run for a kickoff")

    runner = GoalRunner(
        SimpleNamespace(request_registry=_Registry()),
        data_source=repository,
        judge=unused_judge,  # type: ignore[arg-type]
        start_turn=fake_start,
    )

    assert await runner.start_kickoff("s1") is True
    assert len(attempts) == 2
    assert attempts[0] == attempts[1]


@pytest.mark.asyncio
async def test_kickoff_retry_gives_up_when_the_goal_changed() -> None:
    repository = _repo()
    service = GoalService(repository)
    await service.set_objective("s1", "make the suite pass")
    attempts: list[str] = []

    class _Registry:
        async def wait_free(self, session_id: str) -> None:
            return

    async def fake_start(
        session_id: str, text: str, metadata: dict[str, str]
    ) -> bool:
        attempts.append(metadata.get("goal_id", ""))
        await service.pause("s1", "Paused by the user")
        return False

    async def unused_judge(session_id: str, goal: object) -> Verdict:
        raise AssertionError("judge must not run for a kickoff")

    runner = GoalRunner(
        SimpleNamespace(request_registry=_Registry()),
        data_source=repository,
        judge=unused_judge,  # type: ignore[arg-type]
        start_turn=fake_start,
    )

    assert await runner.start_kickoff("s1") is False
    assert len(attempts) == 1
