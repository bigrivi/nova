"""GoalRunner: judge branches, stalls, preemption, and verdict parsing."""

from __future__ import annotations

import asyncio
import os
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
    **runner_kwargs: Any,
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
        **runner_kwargs,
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
async def test_blocked_settles_to_blocked_without_a_new_turn() -> None:
    repository = _repo()
    service = GoalService(repository)
    await service.set_objective("s1", "goal")
    starts: list[dict[str, Any]] = []
    runner = _runner(repository, Verdict(verdict="blocked", reason="needs you"), starts)

    await runner._loop("s1")

    assert starts == []
    goal = await service.get("s1")
    assert goal is not None and goal.status == "blocked"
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
async def test_judge_exception_counts_as_transport_not_stall() -> None:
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
    assert goal is not None and goal.status == "usage_limited"
    assert goal.transport_failures == 5
    assert goal.parse_failures == 0
    assert goal.stalls == 0
    assert len(starts) == 4


@pytest.mark.asyncio
async def test_parse_failures_pause_after_three_without_stall() -> None:
    repository = _repo()
    service = GoalService(repository)
    await service.set_objective("s1", "goal")
    await repository.add_message(
        NewMessage(session_id="s1", role="user", content="just chatting")
    )
    starts: list[dict[str, Any]] = []
    runner = _runner(
        repository,
        Verdict(
            verdict="continue",
            reason="reviewer gave no usable verdict",
            failure="parse",
        ),
        starts,
    )

    await runner._loop("s1")

    goal = await service.get("s1")
    assert goal is not None and goal.status == "paused"
    assert "repeatedly" in goal.reason
    assert goal.parse_failures == 3
    assert goal.stalls == 0
    assert len(starts) == 2


@pytest.mark.asyncio
async def test_transport_failures_settle_usage_limited_after_five() -> None:
    repository = _repo()
    service = GoalService(repository)
    await service.set_objective("s1", "goal")
    starts: list[dict[str, Any]] = []
    runner = _runner(
        repository,
        Verdict(
            verdict="continue",
            reason="reviewer gave no usable verdict",
            failure="transport",
        ),
        starts,
    )

    await runner._loop("s1")

    goal = await service.get("s1")
    assert goal is not None and goal.status == "usage_limited"
    assert "repeated transport failures" in goal.reason
    assert goal.transport_failures == 5
    assert goal.stalls == 0
    assert len(starts) == 4


@pytest.mark.asyncio
async def test_quota_failure_settles_usage_limited_immediately() -> None:
    repository = _repo()
    service = GoalService(repository)
    await service.set_objective("s1", "goal")
    starts: list[dict[str, Any]] = []
    runner = _runner(
        repository,
        Verdict(
            verdict="continue",
            reason="goal judge unavailable: 429 quota exceeded",
            failure="quota",
        ),
        starts,
    )

    await runner._loop("s1")

    goal = await service.get("s1")
    assert goal is not None and goal.status == "usage_limited"
    assert starts == []
    assert goal.rounds == 0


@pytest.mark.asyncio
async def test_success_clears_failure_counters() -> None:
    repository = _repo()
    service = GoalService(repository)
    await service.set_objective("s1", "goal")
    starts: list[dict[str, Any]] = []
    runner = _runner(
        repository,
        [
            Verdict(
                verdict="continue",
                reason="reviewer gave no usable verdict",
                failure="parse",
            ),
            Verdict(verdict="done", reason="all done"),
        ],
        starts,
    )

    await runner._loop("s1")

    goal = await service.get("s1")
    assert goal is not None and goal.status == "complete"
    assert goal.parse_failures == 0
    assert goal.transport_failures == 0
    assert len(starts) == 1


@pytest.mark.asyncio
async def test_unknown_verdict_counts_as_parse_failure() -> None:
    repository = _repo()
    service = GoalService(repository)
    await service.set_objective("s1", "goal")
    starts: list[dict[str, Any]] = []
    runner = _runner(
        repository, Verdict(verdict="napping", reason="something odd"), starts
    )

    await runner._loop("s1")

    goal = await service.get("s1")
    assert goal is not None and goal.status == "paused"
    assert "repeatedly" in goal.reason
    assert goal.parse_failures == 3
    assert goal.stalls == 0


@pytest.mark.asyncio
async def test_token_budget_settles_budget_limited() -> None:
    repository = _repo()
    service = GoalService(repository)
    await service.set_objective("s1", "goal", token_budget=100)
    goal = await service.get("s1")
    assert goal is not None
    await repository.add_message(
        NewMessage(
            session_id="s1",
            role="assistant",
            content="work",
            tokens_input=1000,
            tokens_output=200,
            cache_read_tokens=900,
            time_created=goal.last_turn_at + 1000,
        )
    )
    starts: list[dict[str, Any]] = []
    runner = _runner(
        repository, Verdict(verdict="continue", reason="keep going"), starts
    )

    await runner._loop("s1")

    goal = await service.get("s1")
    assert goal is not None and goal.status == "budget_limited"
    assert "Reached token budget of 100" in goal.reason
    assert goal.tokens_used == 300
    assert starts == []


@pytest.mark.asyncio
async def test_done_records_tokens_used() -> None:
    repository = _repo()
    service = GoalService(repository)
    await service.set_objective("s1", "goal")
    goal = await service.get("s1")
    assert goal is not None
    await repository.add_message(
        NewMessage(
            session_id="s1",
            role="assistant",
            content="work",
            tokens_input=500,
            tokens_output=60,
            time_created=goal.last_turn_at + 1000,
        )
    )
    starts: list[dict[str, Any]] = []
    runner = _runner(repository, Verdict(verdict="done", reason="all done"), starts)

    await runner._loop("s1")

    goal = await service.get("s1")
    assert goal is not None and goal.status == "complete"
    assert goal.tokens_used == 560
    assert goal.parse_failures == 0
    assert starts == []


@pytest.mark.asyncio
async def test_on_turn_end_ignores_foreign_origins_and_dedupes() -> None:
    repository = _repo()
    service = GoalService(repository)
    await service.set_objective("s1", "goal")
    calls: list[str] = []

    async def fake_loop(session_id: str, origin: str = "headless") -> None:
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
    assert parse_verdict('{"verdict": "napping", "reason": "x"}') is None
    assert parse_verdict('{"verdict": "wait", "reason": "x"}') == Verdict(
        verdict="wait", reason="x"
    )
    assert parse_verdict(
        '{"verdict": "wait", "reason": "x", "wait_on_pid": 42, '
        '"wait_on_session": "s9", "wait_for_seconds": 30}'
    ) == Verdict(
        verdict="wait",
        reason="x",
        wait_on_pid=42,
        wait_on_session="s9",
        wait_for_seconds=30,
    )
    assert parse_verdict(
        '{"verdict": "wait", "reason": "x", "wait_on_pid": "42"}'
    ) == Verdict(verdict="wait", reason="x", wait_on_pid=42)
    assert parse_verdict(
        '{"verdict": "wait", "reason": "x", "wait_for_seconds": "60"}'
    ) == Verdict(verdict="wait", reason="x", wait_for_seconds=60)
    assert parse_verdict(
        '{"verdict": "wait", "reason": "x", "wait_on_pid": "abc"}'
    ) == Verdict(verdict="wait", reason="x")
    assert parse_verdict(
        '{"verdict": "wait", "reason": "x", "wait_on_pid": true}'
    ) == Verdict(verdict="wait", reason="x")
    assert parse_verdict(
        '{"verdict": "wait", "reason": "x", "wait_on_pid": 0, "wait_for_seconds": -5}'
    ) == Verdict(verdict="wait", reason="x")
    assert parse_verdict('{"verdict": "needs_user", "reason": "creds"}') == Verdict(
        verdict="needs_user", reason="creds"
    )
    assert parse_verdict('{"verdict": "done"}') is None


@pytest.mark.asyncio
async def test_resume_waits_out_a_busy_slot_and_retries() -> None:
    repository = _repo()
    service = GoalService(repository)
    await service.set_objective("s1", "make the suite pass")
    attempts: list[str] = []
    freed = asyncio.Event()

    class _Registry:
        async def wait_free(self, session_id: str) -> None:
            await freed.wait()

    async def fake_start(session_id: str, text: str, metadata: dict[str, str]) -> bool:
        attempts.append(metadata.get("goal_id", ""))
        if len(attempts) == 1:
            freed.set()
            return False
        return True

    async def unused_judge(session_id: str, goal: object) -> Verdict:
        raise AssertionError("judge must not run for a resume start")

    runner = GoalRunner(
        SimpleNamespace(request_registry=_Registry()),
        data_source=repository,
        judge=unused_judge,  # type: ignore[arg-type]
        start_turn=fake_start,
    )

    assert await runner.start_resume("s1") is True
    assert len(attempts) == 2
    assert attempts[0] == attempts[1]


@pytest.mark.asyncio
async def test_resume_retry_gives_up_when_the_goal_changed() -> None:
    repository = _repo()
    service = GoalService(repository)
    await service.set_objective("s1", "make the suite pass")
    attempts: list[str] = []

    class _Registry:
        async def wait_free(self, session_id: str) -> None:
            return

    async def fake_start(session_id: str, text: str, metadata: dict[str, str]) -> bool:
        attempts.append(metadata.get("goal_id", ""))
        await service.pause("s1", "Paused by the user")
        return False

    async def unused_judge(session_id: str, goal: object) -> Verdict:
        raise AssertionError("judge must not run for a resume start")

    runner = GoalRunner(
        SimpleNamespace(request_registry=_Registry()),
        data_source=repository,
        judge=unused_judge,  # type: ignore[arg-type]
        start_turn=fake_start,
    )

    assert await runner.start_resume("s1") is False
    assert len(attempts) == 1


def _gate_repo() -> InMemoryRepository:
    return _repo()


@pytest.mark.asyncio
async def test_gate_failure_skips_judge_and_records_tokens() -> None:
    import sys

    repository = _gate_repo()
    service = GoalService(repository)
    await service.set_objective(
        "s1",
        "goal",
        gates=[f"{sys.executable} -c \"import sys; print('boom'); sys.exit(2)\""],
    )
    goal = await service.get("s1")
    assert goal is not None
    await repository.add_message(
        NewMessage(
            session_id="s1",
            role="assistant",
            content="work",
            tokens_input=100,
            tokens_output=0,
            time_created=goal.last_turn_at + 1000,
        )
    )
    judge_calls: list[str] = []
    starts: list[dict[str, Any]] = []

    async def counting_judge(session_id: str, goal: object) -> Verdict:
        judge_calls.append(session_id)
        return Verdict(verdict="done", reason="done")

    async def fake_start(session_id: str, text: str, metadata: dict[str, str]) -> bool:
        starts.append({"text": text, **metadata})
        return True

    runner = GoalRunner(
        SimpleNamespace(),
        data_source=repository,
        judge=counting_judge,  # type: ignore[arg-type]
        start_turn=fake_start,
    )

    await runner._loop("s1")

    assert judge_calls == []
    assert len(starts) == 2
    assert "exit code 2" in starts[0]["text"]
    assert "boom" in starts[0]["text"]
    goal = await service.get("s1")
    assert goal is not None and goal.status == "paused"
    assert "exhausted its retries (3)" in goal.reason
    assert "sys.exit(2)" in goal.reason
    assert goal.gates[0].attempts == 3
    # The message is timestamped just after the round started, so a later
    # round may see it again; what matters is the spend was never dropped.
    assert goal.tokens_used >= 100
    assert goal.rounds == 2


@pytest.mark.asyncio
async def test_gate_success_proceeds_to_judge() -> None:
    import sys

    repository = _gate_repo()
    service = GoalService(repository)
    await service.set_objective(
        "s1",
        "goal",
        gates=[f"{sys.executable} -c \"print('ok')\""],
    )
    starts: list[dict[str, Any]] = []
    runner = _runner(repository, Verdict(verdict="done", reason="all done"), starts)

    await runner._loop("s1")

    assert starts == []
    goal = await service.get("s1")
    assert goal is not None and goal.status == "complete"
    assert goal.gates[0].attempts == 0
    assert goal.gates[0].last_exit_code == 0


@pytest.mark.asyncio
async def test_gate_runs_in_the_session_workspace(tmp_path) -> None:
    import sys

    repository = _gate_repo()
    repository._sessions["s1"]["workspace_dir"] = str(tmp_path)
    service = GoalService(repository)
    await service.set_objective(
        "s1",
        "goal",
        gates=[
            f'{sys.executable} -c "import pathlib; '
            "pathlib.Path('marker.txt').write_text('x')\""
        ],
    )
    starts: list[dict[str, Any]] = []
    runner = _runner(repository, Verdict(verdict="done", reason="all done"), starts)

    await runner._loop("s1")

    assert (tmp_path / "marker.txt").read_text() == "x"
    goal = await service.get("s1")
    assert goal is not None and goal.status == "complete"


@pytest.mark.asyncio
async def test_gate_timeout_reports_minus_one() -> None:
    import sys

    repository = _gate_repo()
    runner = GoalRunner(SimpleNamespace(), data_source=repository)

    exit_code, tail = await runner._exec_gate(
        f'{sys.executable} -c "import time; time.sleep(30)"', ".", 1
    )

    assert exit_code == -1
    assert "gate timed out" in tail


@pytest.mark.asyncio
async def test_judge_uses_configured_provider_and_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace as NS

    import nova.app.runtime as runtime
    from nova.settings import GoalSettings

    repository = _gate_repo()
    service = GoalService(repository)
    await service.set_objective("s1", "goal")
    goal = await service.get("s1")
    assert goal is not None
    seen: dict[str, object] = {}
    monkeypatch.setattr(
        "nova.settings.get_settings",
        lambda: NS(goals=GoalSettings(judge_provider="cheap", judge_model="tiny")),
    )
    monkeypatch.setattr(
        runtime,
        "build_llm",
        lambda provider=None, model=None: (
            seen.update(provider=provider, model=model) or object()
        ),
    )

    async def fake_stream_once(llm: object, **kwargs: object) -> str | None:
        seen["stream_model"] = kwargs.get("model")
        return '{"verdict": "done", "reason": "all good"}'

    monkeypatch.setattr("novakit.llm.oneshot.stream_text_once", fake_stream_once)
    runner = GoalRunner(SimpleNamespace(), data_source=repository)

    verdict = await runner._judge_with_llm("s1", goal)

    assert verdict.verdict == "done"
    assert seen["provider"] == "cheap"
    assert seen["model"] == "tiny"
    assert seen["stream_model"] == "tiny"


@pytest.mark.asyncio
async def test_judge_falls_back_to_the_session_route(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import nova.app.runtime as runtime

    repository = _gate_repo()
    repository._sessions["s1"]["provider"] = "sess-prov"
    repository._sessions["s1"]["model"] = "sess-model"
    service = GoalService(repository)
    await service.set_objective("s1", "goal")
    goal = await service.get("s1")
    assert goal is not None
    seen: dict[str, object] = {}
    monkeypatch.setattr(
        runtime,
        "build_llm",
        lambda provider=None, model=None: (
            seen.update(provider=provider, model=model) or object()
        ),
    )

    async def fake_stream_once(llm: object, **kwargs: object) -> str | None:
        seen["stream_model"] = kwargs.get("model")
        return '{"verdict": "done", "reason": "all good"}'

    monkeypatch.setattr("novakit.llm.oneshot.stream_text_once", fake_stream_once)
    runner = GoalRunner(SimpleNamespace(), data_source=repository)

    verdict = await runner._judge_with_llm("s1", goal)

    assert verdict.verdict == "done"
    assert seen["provider"] == "sess-prov"
    assert seen["model"] == "sess-model"
    assert seen["stream_model"] == "sess-model"


@pytest.mark.skipif(os.name != "posix", reason="pid probe is posix-only")
def test_is_pid_alive_probes_the_host() -> None:
    from nova.server.goal_runner import is_pid_alive

    assert is_pid_alive(os.getpid()) is True
    assert is_pid_alive(1 << 30) is False
    assert is_pid_alive(0) is False
    assert is_pid_alive(-3) is False


@pytest.mark.asyncio
async def test_needs_user_recovers_and_keeps_tokens() -> None:
    repository = _repo()
    service = GoalService(repository)
    await service.set_objective("s1", "goal")
    starts: list[dict[str, Any]] = []
    runner = _runner(
        repository,
        Verdict(verdict="needs_user", reason="need creds"),
        starts,
        blocker_delays=(0.0, 0.0, 0.0),
    )

    async def fake_start(session_id: str, text: str, metadata: dict[str, str]) -> bool:
        if metadata.get("source") == "goal-blocker-check":
            await repository.add_message(
                NewMessage(
                    session_id="s1",
                    role="assistant",
                    content="blocker gone",
                    tokens_input=50,
                    tokens_output=20,
                    time_created=int(time.time() * 1000) + 1000,
                )
            )
        starts.append({"session_id": session_id, "text": text, **metadata})
        return True

    runner._start_turn = fake_start  # type: ignore[method-assign]

    async def fake_cleared(session_id: str, goal: object, report: str) -> bool:
        assert report == "blocker gone"
        return True

    runner._judge_blocker_cleared = fake_cleared  # type: ignore[method-assign]

    await runner._loop("s1")

    blocked = await service.get("s1")
    assert blocked is not None and blocked.status == "blocked"
    assert blocked.tokens_used == 0
    task = runner._blocker_tasks.get("s1")
    assert task is not None
    await asyncio.wait_for(task, timeout=5)

    resumed = await service.get("s1")
    assert resumed is not None and resumed.status == "active"
    assert resumed.tokens_used == 70
    assert resumed.rounds == 0
    assert resumed.blocker_checks == 0
    assert [entry["source"] for entry in starts] == ["goal-blocker-check", "goal"]


@pytest.mark.asyncio
async def test_needs_user_three_misses_stays_blocked() -> None:
    repository = _repo()
    service = GoalService(repository)
    await service.set_objective("s1", "goal")
    starts: list[dict[str, Any]] = []
    runner = _runner(
        repository,
        Verdict(verdict="needs_user", reason="need creds"),
        starts,
        blocker_delays=(0.0, 0.0, 0.0),
    )

    async def fake_start(session_id: str, text: str, metadata: dict[str, str]) -> bool:
        await repository.add_message(
            NewMessage(
                session_id="s1",
                role="assistant",
                content="still stuck",
                tokens_input=10,
                tokens_output=0,
                time_created=int(time.time() * 1000) + 1000,
            )
        )
        starts.append({"session_id": session_id, "text": text, **metadata})
        return True

    runner._start_turn = fake_start  # type: ignore[method-assign]

    async def fake_stuck(session_id: str, goal: object, report: str) -> bool:
        return False

    runner._judge_blocker_cleared = fake_stuck  # type: ignore[method-assign]

    await runner._loop("s1")

    task = runner._blocker_tasks.get("s1")
    assert task is not None
    await asyncio.wait_for(task, timeout=5)

    goal = await service.get("s1")
    assert goal is not None and goal.status == "blocked"
    assert goal.reason == "need creds"
    assert goal.blocker_checks == 3
    assert goal.next_blocker_check_at == 0
    assert [entry["source"] for entry in starts] == ["goal-blocker-check"] * 3


@pytest.mark.asyncio
async def test_wait_verdict_parks_and_lifts_when_pid_exits() -> None:
    repository = _repo()
    service = GoalService(repository)
    await service.set_objective("s1", "goal")
    judge_calls: list[str] = []
    starts: list[dict[str, Any]] = []

    async def counting_judge(session_id: str, goal: object) -> Verdict:
        judge_calls.append(session_id)
        return Verdict(verdict="wait", reason="waiting on job", wait_on_pid=1 << 22)

    async def fake_start(session_id: str, text: str, metadata: dict[str, str]) -> bool:
        starts.append({"session_id": session_id, "text": text, **metadata})
        return True

    runner = GoalRunner(
        SimpleNamespace(),
        data_source=repository,
        judge=counting_judge,  # type: ignore[arg-type]
        start_turn=fake_start,
        wait_poll_seconds=0.01,
        wait_max_seconds=5.0,
    )
    runner.arm("s1")

    await runner._loop("s1")

    assert judge_calls == ["s1"]
    parked = await service.get("s1")
    assert parked is not None and parked.status == "active"
    assert parked.waiting_on_pid == 1 << 22
    assert parked.waiting_since > 0
    task = runner._wait_tasks.get("s1")
    assert task is not None
    await asyncio.wait_for(task, timeout=5)

    lifted = await service.get("s1")
    assert lifted is not None and lifted.status == "active"
    assert lifted.waiting_since == 0
    assert lifted.waiting_on_pid is None
    assert len(starts) == 1
    assert starts[0]["source"] == "goal"


@pytest.mark.asyncio
async def test_wait_barrier_times_out_to_paused() -> None:
    repository = _repo()
    service = GoalService(repository)
    await service.set_objective("s1", "goal")
    starts: list[dict[str, Any]] = []
    runner = _runner(
        repository,
        Verdict(verdict="wait", reason="waiting on job", wait_on_pid=os.getpid()),
        starts,
        wait_poll_seconds=0.01,
        wait_max_seconds=0.05,
    )
    runner.arm("s1")

    await runner._loop("s1")

    task = runner._wait_tasks.get("s1")
    assert task is not None
    await asyncio.wait_for(task, timeout=5)

    goal = await service.get("s1")
    assert goal is not None and goal.status == "paused"
    assert "timed out" in goal.reason
    assert goal.waiting_since == 0
    assert starts == []


@pytest.mark.asyncio
async def test_drive_with_barrier_returns_without_judging() -> None:
    repository = _repo()
    service = GoalService(repository)
    await service.set_objective("s1", "goal")
    goal = await service.get("s1")
    assert goal is not None
    parked = await service.park_wait("s1", goal, pid=os.getpid(), reason="manual hold")
    assert parked is not None
    judge_calls: list[str] = []
    starts: list[dict[str, Any]] = []

    async def counting_judge(session_id: str, goal: object) -> Verdict:
        judge_calls.append(session_id)
        return Verdict(verdict="done", reason="done")

    async def fake_start(session_id: str, text: str, metadata: dict[str, str]) -> bool:
        starts.append({"session_id": session_id, "text": text, **metadata})
        return True

    runner = GoalRunner(
        SimpleNamespace(),
        data_source=repository,
        judge=counting_judge,  # type: ignore[arg-type]
        start_turn=fake_start,
        wait_poll_seconds=0.01,
        wait_max_seconds=0.05,
    )
    runner.arm("s1")

    await runner._loop("s1")

    assert judge_calls == []
    assert starts == []
    task = runner._wait_tasks.get("s1")
    assert task is not None
    await asyncio.wait_for(task, timeout=5)
    goal = await service.get("s1")
    assert goal is not None and goal.status == "paused"
    assert "timed out" in goal.reason


@pytest.mark.asyncio
async def test_wait_without_target_pauses_instead_of_parking() -> None:
    repository = _repo()
    service = GoalService(repository)
    await service.set_objective("s1", "goal")
    starts: list[dict[str, Any]] = []
    runner = _runner(
        repository,
        Verdict(verdict="wait", reason="holding"),
        starts,
    )

    await runner._loop("s1")

    assert starts == []
    goal = await service.get("s1")
    assert goal is not None and goal.status == "paused"
    assert "without a wait target" in goal.reason
    assert goal.waiting_since == 0


@pytest.mark.asyncio
async def test_wait_loop_times_out_a_targetless_barrier() -> None:
    repository = _repo()
    service = GoalService(repository)
    await service.set_objective("s1", "goal")
    goal = await service.get("s1")
    assert goal is not None
    parked = await service.park_wait("s1", goal, reason="hold")
    assert parked is not None and parked.waiting_since > 0
    runner = GoalRunner(
        SimpleNamespace(),
        data_source=repository,
        wait_poll_seconds=0.01,
        wait_max_seconds=0.05,
    )

    await asyncio.wait_for(runner._wait_loop("s1"), timeout=5)

    lifted = await service.get("s1")
    assert lifted is not None and lifted.status == "paused"
    assert "timed out" in lifted.reason
    assert lifted.waiting_since == 0


@pytest.mark.asyncio
async def test_needs_user_tokens_are_not_double_counted() -> None:
    repository = _repo()
    service = GoalService(repository)
    await service.set_objective("s1", "goal")
    goal = await service.get("s1")
    assert goal is not None
    await repository.add_message(
        NewMessage(
            session_id="s1",
            role="assistant",
            content="round work",
            tokens_input=100,
            tokens_output=0,
            time_created=goal.last_turn_at + 1,
        )
    )
    await asyncio.sleep(0.01)
    blocked_tokens: list[int] = []
    starts: list[dict[str, Any]] = []
    runner = _runner(
        repository,
        Verdict(verdict="needs_user", reason="need creds"),
        starts,
        blocker_delays=(0.0, 0.0, 0.0),
    )

    async def fake_start(session_id: str, text: str, metadata: dict[str, str]) -> bool:
        if metadata.get("source") == "goal-blocker-check":
            current = await service.get("s1")
            assert current is not None
            blocked_tokens.append(current.tokens_used)
            await repository.add_message(
                NewMessage(
                    session_id="s1",
                    role="assistant",
                    content="blocker gone",
                    tokens_input=50,
                    tokens_output=20,
                    time_created=int(time.time() * 1000) + 1000,
                )
            )
        starts.append({"session_id": session_id, "text": text, **metadata})
        return True

    runner._start_turn = fake_start  # type: ignore[method-assign]

    async def fake_cleared(session_id: str, goal: object, report: str) -> bool:
        return True

    runner._judge_blocker_cleared = fake_cleared  # type: ignore[method-assign]

    await runner._loop("s1")

    task = runner._blocker_tasks.get("s1")
    assert task is not None
    await asyncio.wait_for(task, timeout=5)

    assert blocked_tokens == [100]
    resumed = await service.get("s1")
    assert resumed is not None and resumed.status == "active"
    assert resumed.tokens_used == 170


@pytest.mark.asyncio
async def test_gate_failure_hits_budget_before_exhaustion() -> None:
    import sys

    repository = _repo()
    service = GoalService(repository)
    await service.set_objective(
        "s1",
        "goal",
        token_budget=10,
        gates=[f'{sys.executable} -c "import sys; sys.exit(2)"'],
    )
    goal = await service.get("s1")
    assert goal is not None
    await repository.add_message(
        NewMessage(
            session_id="s1",
            role="assistant",
            content="work",
            tokens_input=100000,
            tokens_output=0,
            time_created=goal.last_turn_at + 1,
        )
    )
    starts: list[dict[str, Any]] = []
    runner = _runner(repository, Verdict(verdict="done", reason="done"), starts)

    await runner._loop("s1")

    settled = await service.get("s1")
    assert settled is not None and settled.status == "budget_limited"
    assert "Reached token budget of 10" in settled.reason
    assert settled.gates[0].attempts == 1
    assert starts == []


@pytest.mark.asyncio
async def test_parse_failures_hit_budget_before_the_limit() -> None:
    repository = _repo()
    service = GoalService(repository)
    await service.set_objective("s1", "goal", token_budget=10)
    goal = await service.get("s1")
    assert goal is not None
    await repository.add_message(
        NewMessage(
            session_id="s1",
            role="assistant",
            content="work",
            tokens_input=100000,
            tokens_output=0,
            time_created=goal.last_turn_at + 1,
        )
    )
    starts: list[dict[str, Any]] = []
    runner = _runner(
        repository,
        Verdict(
            verdict="continue",
            reason="reviewer gave no usable verdict",
            failure="parse",
        ),
        starts,
    )

    await runner._loop("s1")

    settled = await service.get("s1")
    assert settled is not None and settled.status == "budget_limited"
    assert "Reached token budget of 10" in settled.reason
    assert starts == []


@pytest.mark.asyncio
async def test_blocked_user_reply_recovers_the_goal() -> None:
    repository = _repo()
    service = GoalService(repository)
    await service.set_objective("s1", "goal")
    goal = await service.get("s1")
    assert goal is not None
    assert await service.settle("s1", goal, "blocked", "need creds") is True
    blocked = await service.get("s1")
    assert blocked is not None
    # Let the wall clock move past the settled baseline so this message is
    # counted once, then the resumed judge loop does not count it again.
    await asyncio.sleep(0.01)
    await repository.add_message(
        NewMessage(
            session_id="s1",
            role="user",
            content="here are the creds",
            tokens_input=30,
            tokens_output=0,
            time_created=int(time.time() * 1000),
        )
    )
    reports: list[str] = []
    resumed: list[bool] = []
    judged: list[str] = []

    async def fake_judge(session_id: str, goal: object) -> Verdict:
        judged.append(session_id)
        return Verdict(verdict="done", reason="continuation finished the goal")

    runner = GoalRunner(
        SimpleNamespace(),
        data_source=repository,
        judge=fake_judge,  # type: ignore[arg-type]
    )

    async def fake_cleared(session_id: str, goal: object, report: str) -> bool:
        reports.append(report)
        return True

    async def fake_retry(session_id: str) -> bool:
        resumed.append(True)
        return True

    runner._judge_blocker_cleared = fake_cleared  # type: ignore[method-assign]
    runner._start_with_retry = fake_retry  # type: ignore[method-assign]

    await runner._drive("s1", "user")

    assert reports == ["here are the creds"]
    assert resumed == [True]
    assert judged == ["s1"]
    current = await service.get("s1")
    assert current is not None and current.status == "complete"
    assert current.tokens_used == 30


@pytest.mark.asyncio
async def test_blocked_headless_turn_leaves_the_goal_alone() -> None:
    repository = _repo()
    service = GoalService(repository)
    await service.set_objective("s1", "goal")
    goal = await service.get("s1")
    assert goal is not None
    assert await service.settle("s1", goal, "blocked", "need creds") is True
    calls: list[str] = []
    runner = GoalRunner(SimpleNamespace(), data_source=repository)

    async def counting_cleared(session_id: str, goal: object, report: str) -> bool:
        calls.append(session_id)
        return True

    runner._judge_blocker_cleared = counting_cleared  # type: ignore[method-assign]

    await runner._drive("s1")

    assert calls == []
    current = await service.get("s1")
    assert current is not None and current.status == "blocked"
    assert current.blocker_checks == 0


@pytest.mark.asyncio
async def test_blocked_user_reply_keeps_the_goal_when_stuck() -> None:
    repository = _repo()
    service = GoalService(repository)
    await service.set_objective("s1", "goal")
    goal = await service.get("s1")
    assert goal is not None
    assert await service.settle("s1", goal, "blocked", "need creds") is True
    await repository.add_message(
        NewMessage(session_id="s1", role="user", content="still waiting")
    )
    retried: list[bool] = []
    runner = GoalRunner(SimpleNamespace(), data_source=repository)

    async def fake_stuck(session_id: str, goal: object, report: str) -> bool:
        return False

    async def fake_retry(session_id: str) -> bool:
        retried.append(True)
        return True

    runner._judge_blocker_cleared = fake_stuck  # type: ignore[method-assign]
    runner._start_with_retry = fake_retry  # type: ignore[method-assign]

    await runner._drive("s1", "user")

    assert retried == []
    current = await service.get("s1")
    assert current is not None and current.status == "blocked"
    assert current.reason == "need creds"
    assert current.blocker_checks == 0


@pytest.mark.asyncio
async def test_disarm_keeps_a_blocked_goal_armed() -> None:
    repository = _repo()
    service = GoalService(repository)
    await service.set_objective("s1", "goal")
    goal = await service.get("s1")
    assert goal is not None
    runner = GoalRunner(SimpleNamespace(), data_source=repository)
    runner.arm("s1")

    assert await service.settle("s1", goal, "blocked", "need creds") is True
    await runner._disarm_if_settled("s1")
    assert "s1" in runner._armed

    current = await service.get("s1")
    assert current is not None
    assert await service.settle("s1", current, "paused", "later") is True
    await runner._disarm_if_settled("s1")
    assert "s1" not in runner._armed


@pytest.mark.asyncio
async def test_blocker_busy_turn_retries_without_a_miss() -> None:
    repository = _repo()
    service = GoalService(repository)
    await service.set_objective("s1", "goal")
    calls: list[str] = []
    starts: list[dict[str, Any]] = []
    runner = _runner(
        repository,
        Verdict(verdict="needs_user", reason="need creds"),
        starts,
        blocker_delays=(0.01, 0.01, 0.01),
        wait_poll_seconds=0.01,
    )

    async def flaky_start(session_id: str, text: str, metadata: dict[str, str]) -> bool:
        source = metadata.get("source", "")
        calls.append(source)
        if source == "goal-blocker-check" and calls.count(source) == 1:
            return False
        if source == "goal-blocker-check":
            await repository.add_message(
                NewMessage(
                    session_id="s1",
                    role="assistant",
                    content="blocker gone",
                    tokens_input=50,
                    tokens_output=20,
                    time_created=int(time.time() * 1000) + 1000,
                )
            )
        starts.append({"session_id": session_id, "text": text, **metadata})
        return True

    runner._start_turn = flaky_start  # type: ignore[method-assign]

    async def fake_cleared(session_id: str, goal: object, report: str) -> bool:
        return True

    runner._judge_blocker_cleared = fake_cleared  # type: ignore[method-assign]

    await runner._loop("s1")

    task = runner._blocker_tasks.get("s1")
    assert task is not None
    await asyncio.wait_for(task, timeout=5)

    assert calls.count("goal-blocker-check") == 2
    assert calls[-1] == "goal"
    goal = await service.get("s1")
    assert goal is not None and goal.status == "active"
    assert goal.blocker_checks == 0
    assert goal.tokens_used == 70


@pytest.mark.asyncio
async def test_round_tokens_include_descendant_sessions_only() -> None:
    repository = _repo()
    for child_id, parent_id in (("c1", "s1"), ("g1", "c1"), ("x1", None)):
        repository._sessions[child_id] = {
            "id": child_id,
            "parent_id": parent_id,
            "created_at": 1,
            "updated_at": 1,
            "message_count": 0,
            "turn_count": 0,
        }
    service = GoalService(repository)
    await service.set_objective("s1", "goal")
    goal = await service.get("s1")
    assert goal is not None
    after = goal.last_turn_at + 1000
    for message in (
        NewMessage(
            session_id="s1",
            role="assistant",
            content="root",
            tokens_input=1000,
            tokens_output=200,
            cache_read_tokens=900,
            time_created=after,
        ),
        NewMessage(
            session_id="c1",
            role="assistant",
            content="child",
            tokens_input=500,
            tokens_output=60,
            time_created=after,
        ),
        NewMessage(
            session_id="c1",
            role="assistant",
            content="old child",
            tokens_input=9999,
            tokens_output=9999,
            time_created=goal.last_turn_at,
        ),
        NewMessage(
            session_id="g1",
            role="assistant",
            content="grandchild",
            tokens_input=100,
            tokens_output=10,
            cache_read_tokens=150,
            time_created=after,
        ),
        NewMessage(
            session_id="x1",
            role="assistant",
            content="unrelated",
            tokens_input=10000,
            tokens_output=10000,
            time_created=after,
        ),
    ):
        await repository.add_message(message)

    runner = _runner(repository, Verdict(verdict="done", reason="done"), [])

    # (1000-900)+200 + 500+60 + max(100-150,0)+10 = 870; x1 and the stale
    # child message (at last_turn_at) are excluded.
    assert await runner._round_tokens("s1", goal) == 870


def _token_message(
    time_created: int, tokens_input: int, tokens_output: int, cache: int = 0
) -> SimpleNamespace:
    return SimpleNamespace(
        time_created=time_created,
        tokens_input=tokens_input,
        tokens_output=tokens_output,
        cache_read_tokens=cache,
    )


class _SinceOnlyRepo:
    """Only ``get_messages_since``; the full scan explodes if touched."""

    def __init__(self) -> None:
        self.messages = {
            "s1": [_token_message(50, 999, 999), _token_message(150, 100, 10, 40)],
            "c1": [_token_message(150, 50, 5)],
            "g1": [_token_message(150, 20, 2)],
        }
        self.children = {"s1": [{"id": "c1"}], "c1": [{"id": "g1"}], "g1": []}
        self.since_calls: list[tuple[str, int, bool]] = []

    async def get_messages_since(
        self, session_id: str, since_ms: int, *, include_compacted: bool = False
    ) -> list[SimpleNamespace]:
        self.since_calls.append((session_id, since_ms, include_compacted))
        return [
            m for m in self.messages.get(session_id, []) if m.time_created > since_ms
        ]

    async def get_messages(self, *args: Any, **kwargs: Any) -> Any:
        raise AssertionError("full scan must not run")

    async def get_sessions_by_parent_id(
        self, parent_id: str, limit: int = 50
    ) -> list[dict[str, str]]:
        return self.children.get(parent_id, [])


class _LegacyTokenRepo(_SinceOnlyRepo):
    """No ``get_messages_since`` attribute; full scan + Python filter."""

    get_messages_since = None  # type: ignore[assignment]

    async def get_messages(self, session_id: str) -> list[SimpleNamespace]:
        return list(self.messages.get(session_id, []))


@pytest.mark.asyncio
async def test_round_tokens_uses_get_messages_since_with_descendants() -> None:
    repo = _SinceOnlyRepo()
    runner = GoalRunner(
        SimpleNamespace(),  # type: ignore[arg-type]
        data_source=repo,  # type: ignore[arg-type]
        judge=lambda sid, goal: None,  # type: ignore[arg-type]
        start_turn=lambda sid, text, meta: None,  # type: ignore[arg-type]
    )
    goal = SimpleNamespace(last_turn_at=100)
    # (100-40)+10 + 50+5 + 20+2 = 147; the t=50 row is before the bound.
    assert await runner._round_tokens("s1", goal) == 147  # type: ignore[arg-type]
    assert repo.since_calls == [
        ("s1", 100, True),
        ("c1", 100, True),
        ("g1", 100, True),
    ]


@pytest.mark.asyncio
async def test_round_tokens_falls_back_without_get_messages_since() -> None:
    repo = _LegacyTokenRepo()
    runner = GoalRunner(
        SimpleNamespace(),  # type: ignore[arg-type]
        data_source=repo,  # type: ignore[arg-type]
        judge=lambda sid, goal: None,  # type: ignore[arg-type]
        start_turn=lambda sid, text, meta: None,  # type: ignore[arg-type]
    )
    goal = SimpleNamespace(last_turn_at=100)
    assert await runner._round_tokens("s1", goal) == 147  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_done_tokens_used_include_descendant_sessions() -> None:
    repository = _repo()
    repository._sessions["c1"] = {
        "id": "c1",
        "parent_id": "s1",
        "created_at": 1,
        "updated_at": 1,
        "message_count": 0,
        "turn_count": 0,
    }
    service = GoalService(repository)
    await service.set_objective("s1", "goal")
    goal = await service.get("s1")
    assert goal is not None
    await repository.add_message(
        NewMessage(
            session_id="c1",
            role="assistant",
            content="child",
            tokens_input=500,
            tokens_output=60,
            time_created=goal.last_turn_at + 1000,
        )
    )
    runner = _runner(repository, Verdict(verdict="done", reason="done"), [])

    await runner._loop("s1")

    goal = await service.get("s1")
    assert goal is not None and goal.tokens_used == 560
