"""Loop handler: tick lifecycle, judges, pacing, recovery — all faked."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from nova.db.in_memory.repository import InMemoryRepository
from nova.scheduler.models import ScheduledJob
from nova.scheduler.service import SchedulerService
from nova.server.chat_service import ChatService
from nova.server.loop_handler import LoopHandler
from nova.server.request_registry import _RESERVED
from nova.settings import LoopSettings, get_settings

BASE = 1_700_000_000_000
SID = "session-1"


class FakeRegistry:
    def __init__(self, free: bool = True) -> None:
        self.free = free

    async def is_free(self, session_id: str) -> bool:
        return self.free


class Harness:
    """A handler wired to fakes; ``replies`` queue feeds assistant turns."""

    def __init__(self, **handler_overrides) -> None:
        self.now = [BASE]
        self.replies: list[str] = []
        self.messages: list[SimpleNamespace] = []
        self.turns: list[tuple[str, str, dict]] = []
        self.frames: list[tuple[str, dict | None]] = []
        self.interrupts: list[str] = []
        self.registry = FakeRegistry()
        self.goal_status: str | None = None
        self.start_result = True
        self.on_turn = None
        self.judge_verdicts: list[tuple[str, str]] = []
        self.judge_calls: list[tuple[str, str, str]] = []
        self.until_calls: list[tuple[str, str]] = []
        self.until_result = True
        self.pace_delay: tuple[int, str] | None = (120, "soon")
        self.repo = InMemoryRepository()
        self.settings = SimpleNamespace(
            loops=LoopSettings(
                min_interval_seconds=30,
                max_ticks=100,
                max_lifetime_days=30,
                self_paced_floor_seconds=60,
                self_paced_ceiling_seconds=900,
            )
        )
        overrides = {
            "now_ms": lambda: self.now[0],
            "start_turn": self._start_turn,
            "judge_condition": self._judge_condition,
            "judge_pace": self._judge_pace,
            "publish_loop": self._publish,
            "goal_status": self._goal_status,
            "run_until_command": self._run_until_command,
        }
        overrides.update(handler_overrides)
        chat = SimpleNamespace(
            request_registry=self.registry, interrupt=self._interrupt
        )
        self.handler = LoopHandler(self.repo, chat, self.settings, **overrides)

    async def _start_turn(self, session_id, text, metadata) -> bool:
        self.turns.append((session_id, text, dict(metadata)))
        if self.on_turn is not None:
            await self.on_turn()
        reply = self.replies.pop(0) if self.replies else "working"
        self.messages.append(SimpleNamespace(role="assistant", content=reply))
        return self.start_result

    async def _judge_condition(self, prompt, until, evidence):
        self.judge_calls.append((prompt, until, evidence))
        if self.judge_verdicts:
            return self.judge_verdicts.pop(0)
        return "continue", "not yet"

    async def _run_until_command(self, command, workspace):
        self.until_calls.append((command, workspace))
        return self.until_result

    async def _judge_pace(self, prompt, last_reply):
        return self.pace_delay

    async def _goal_status(self, session_id):
        return self.goal_status

    async def _interrupt(self, session_id):
        self.interrupts.append(session_id)
        return True

    def _publish(self, session_id, payload):
        self.frames.append((session_id, payload))

    async def connect(self, *, session: bool = True, workspace: str = ""):
        await self.repo.connect()
        if session:

            async def get_session(session_id):
                row: dict[str, str] = {"id": session_id}
                if workspace:
                    row["workspace_dir"] = workspace
                return row

            self.repo.get_session = get_session  # type: ignore[method-assign]

        async def get_messages(session_id):
            return list(self.messages)

        self.repo.get_messages = get_messages  # type: ignore[method-assign]
        return self

    async def set_fixed(self, session_id: str = SID, **overrides):
        fields = {
            "prompt": "check the build",
            "interval_seconds": 120,
            "times_limit": None,
            "until_condition": "",
            "until_command": "",
            "forever": False,
            "later": False,
        }
        fields.update(overrides)
        return await self.handler.set_loop(session_id, **fields)

    async def stored(self, job_id: str) -> ScheduledJob:
        job = await self.repo.get_schedule(job_id)
        assert job is not None
        return job


@pytest.mark.asyncio
async def test_fixed_tick_text_ticks_next_run_and_publish():
    h = await Harness().connect()
    job = await h.set_fixed()
    h.frames.clear()

    await h.handler.run(job)

    assert len(h.turns) == 1
    _, text, metadata = h.turns[0]
    assert text.startswith("[loop 1/100 · every 2m]\ncheck the build\n")
    assert "LOOP_COMPLETE on its own line" in text
    assert metadata == {"source": "loop", "loop_id": job.id, "tick": 1}
    stored = await h.stored(job.id)
    assert stored.ticks == 1
    assert stored.last_run_at == BASE
    assert stored.last_status == "ok"
    assert stored.next_run_at == BASE + 120_000
    assert any(
        frame[1] is not None and frame[1]["ticks"] == 1 for frame in h.frames
    )


@pytest.mark.asyncio
async def test_start_turn_failure_reschedules_without_evaluating():
    h = await Harness().connect()
    h.start_result = False
    job = await h.set_fixed()

    await h.handler.run(job)

    stored = await h.stored(job.id)
    assert stored.ticks == 1  # a claimed tick counts as an attempt
    assert stored.last_status == "error"
    assert stored.next_run_at == BASE + 120_000


@pytest.mark.asyncio
async def test_busy_session_skips_then_fires_when_free():
    h = await Harness().connect()
    h.registry.free = False
    job = await h.set_fixed()

    await h.handler.run(job)
    stored = await h.stored(job.id)
    assert h.turns == []
    assert stored.ticks == 0
    assert stored.next_run_at == BASE

    h.registry.free = True
    await h.handler.run(stored)
    assert len(h.turns) == 1


@pytest.mark.asyncio
async def test_active_goal_blocks_the_loop():
    h = await Harness().connect()
    h.goal_status = "active"
    job = await h.set_fixed()

    await h.handler.run(job)

    assert h.turns == []
    assert (await h.stored(job.id)).ticks == 0


@pytest.mark.asyncio
async def test_loop_complete_row_settles_complete():
    h = await Harness().connect()
    h.replies = ["still working LOOP_COMPLETE inline", "done\nLOOP_COMPLETE\n"]
    job = await h.set_fixed()

    await h.handler.run(job)
    stored = await h.stored(job.id)
    assert stored.loop_status == "active"  # inline mention does not count

    await h.handler.run(stored)
    stored = await h.stored(job.id)
    assert stored.loop_status == "complete"
    assert stored.enabled is False
    assert stored.next_run_at is None
    assert stored.last_status == "ok"


@pytest.mark.asyncio
async def test_until_condition_satisfied_and_impossible():
    h = await Harness().connect()
    job = await h.set_fixed(until_condition="build is green")
    h.judge_verdicts = [("satisfied", "green")]
    await h.handler.run(job)
    assert (await h.stored(job.id)).loop_status == "complete"

    job2 = await h.set_fixed(until_condition="build is green")
    h.judge_verdicts = [("impossible", "no network")]
    await h.handler.run(job2)
    stored = await h.stored(job2.id)
    assert stored.loop_status == "paused"
    assert stored.enabled is False
    assert stored.next_run_at is None
    assert stored.last_error == "no network"


@pytest.mark.asyncio
async def test_judge_errors_pause_after_three_and_success_resets():
    h = await Harness().connect()
    job = await h.set_fixed(until_condition="x")
    h.judge_verdicts = [
        ("error", "boom"),
        ("error", "boom"),
        ("continue", "ok"),
        ("error", "boom"),
        ("error", "boom"),
    ]
    for _ in range(5):
        await h.handler.run(await h.stored(job.id))
    stored = await h.stored(job.id)
    assert stored.loop_status == "active"
    assert stored.judge_failures == 2

    h.judge_verdicts = [("error", "boom")]
    await h.handler.run(stored)
    stored = await h.stored(job.id)
    assert stored.loop_status == "paused"
    assert stored.enabled is False
    assert "reviewer" in stored.last_error


@pytest.mark.asyncio
async def test_limits_complete_exhaust_and_expire():
    h = await Harness().connect()
    job = await h.set_fixed(times_limit=1)
    await h.handler.run(job)
    assert (await h.stored(job.id)).loop_status == "complete"

    # Pre-flight: ticks already at the user limit settles without a turn.
    job = await h.set_fixed()
    stored = await h.stored(job.id)
    stored.times_limit = 3
    stored.ticks = 3
    await h.repo.update_schedule(stored)
    turns_before = len(h.turns)
    await h.handler.run(stored)
    assert (await h.stored(job.id)).loop_status == "complete"
    assert len(h.turns) == turns_before

    job = await h.set_fixed()
    stored = await h.stored(job.id)
    stored.max_ticks = 2
    stored.ticks = 2
    await h.repo.update_schedule(stored)
    await h.handler.run(stored)
    assert (await h.stored(job.id)).loop_status == "exhausted"

    job = await h.set_fixed()
    stored = await h.stored(job.id)
    stored.expires_at = BASE - 1
    await h.repo.update_schedule(stored)
    await h.handler.run(stored)
    assert (await h.stored(job.id)).loop_status == "expired"


@pytest.mark.asyncio
async def test_forever_drops_ceiling_but_times_limit_still_caps():
    h = await Harness().connect()
    job = await h.set_fixed(forever=True, times_limit=2)
    stored = await h.stored(job.id)
    assert stored.max_ticks == 0
    assert stored.expires_at is None
    assert stored.loop_forever == 1

    await h.handler.run(stored)
    assert (await h.stored(job.id)).loop_status == "active"
    await h.handler.run(await h.stored(job.id))
    assert (await h.stored(job.id)).loop_status == "complete"


@pytest.mark.asyncio
async def test_selfpace_delay_quiet_streak_and_fallback():
    h = await Harness().connect()
    job = await h.set_fixed(interval_seconds=None)
    stored = await h.stored(job.id)
    assert stored.loop_mode == "selfpace"

    h.replies = ["same"]
    await h.handler.run(stored)
    assert "[loop 1/100 · self-paced]" in h.turns[0][1]
    stored = await h.stored(job.id)
    assert stored.next_run_at == BASE + 120_000
    assert stored.quiet_streak == 0

    h.replies = ["same"]
    await h.handler.run(stored)
    stored = await h.stored(job.id)
    assert stored.quiet_streak == 1
    assert stored.next_run_at == BASE + 240_000

    h.replies = ["different"]
    await h.handler.run(stored)
    stored = await h.stored(job.id)
    assert stored.quiet_streak == 0
    assert stored.next_run_at == BASE + 120_000

    h.pace_delay = None
    h.replies = ["changed again"]
    await h.handler.run(stored)
    stored = await h.stored(job.id)
    assert stored.next_run_at == BASE + 60_000  # floor fallback


@pytest.mark.asyncio
async def test_pause_resume_and_stop():
    h = await Harness().connect()
    job = await h.set_fixed()
    paused = await h.handler.pause_loop(await h.stored(job.id))
    assert paused.loop_status == "paused"
    assert paused.enabled is False
    assert paused.next_run_at is None

    await h.handler.run(paused)
    assert h.turns == []  # paused loops never fire

    resumed = await h.handler.resume_loop(paused)
    assert resumed.loop_status == "active"
    assert resumed.next_run_at == BASE

    await h.handler.run(resumed)
    assert len(h.turns) == 1

    # Stop mid-turn interrupts the running tick and deletes the row.
    job2 = await h.set_fixed()

    async def stop_mid_turn():
        await h.handler.stop_loop(SID, await h.stored(job2.id))

    h.on_turn = stop_mid_turn
    await h.handler.run(await h.stored(job2.id))
    assert h.interrupts == [SID]
    assert await h.repo.get_schedule(job2.id) is None
    assert h.frames[-1] == (SID, None)


@pytest.mark.asyncio
async def test_recover_marks_crashed_loop_due_and_expires_stale():
    h = await Harness().connect()
    job = await h.set_fixed()
    stored = await h.stored(job.id)
    stored.next_run_at = None
    stored.last_status = "running"
    await h.repo.update_schedule(stored)

    stale = await h.set_fixed("session-2")
    stored = await h.stored(stale.id)
    stored.expires_at = BASE - 1
    await h.repo.update_schedule(stored)

    await h.handler.recover()

    recovered = await h.stored(job.id)
    assert recovered.loop_status == "active"
    assert recovered.next_run_at == BASE
    assert (await h.stored(stale.id)).loop_status == "expired"


@pytest.mark.asyncio
async def test_missing_session_expires_the_loop():
    h = await Harness().connect(session=False)
    job = await h.set_fixed()

    await h.handler.run(job)

    stored = await h.stored(job.id)
    assert stored.loop_status == "expired"
    assert stored.enabled is False
    assert stored.last_error == "session no longer exists"
    assert h.turns == []


@pytest.mark.asyncio
async def test_replace_resets_ticks():
    h = await Harness().connect()
    job = await h.set_fixed()
    await h.handler.run(job)
    assert (await h.stored(job.id)).ticks == 1

    fresh = await h.set_fixed(prompt="new prompt")
    assert fresh.id != job.id
    assert fresh.ticks == 0
    assert await h.repo.get_schedule(job.id) is None


@pytest.mark.asyncio
async def test_scheduler_dispatches_loop_through_handler():
    h = await Harness().connect()
    job = await h.set_fixed()
    service = SchedulerService(
        h.repo,
        tick_interval=1.0,
        now_provider=lambda: h.now[0],
        runner=lambda due: h.handler.run(due),
    )
    assert service._lease_ttl_ms >= 10_000  # not tick*3 = 3s

    triggered = await service.tick()
    for _ in range(20):
        await asyncio.sleep(0)

    assert triggered == [job.id]
    stored = await h.stored(job.id)
    assert stored.ticks == 1
    assert stored.last_status == "ok"  # handler owns it, not "running"
    assert stored.next_run_at == BASE + 120_000
    await service.stop()


@pytest.mark.asyncio
async def test_user_interrupt_during_wake_turn_pauses_loop():
    mark = [0]
    h = await Harness(interrupt_mark=lambda session_id: mark[0]).connect()
    job = await h.set_fixed()

    async def simulate_interrupt() -> None:
        mark[0] = 5

    h.on_turn = simulate_interrupt
    h.frames.clear()
    await h.handler.run(job)

    stored = await h.stored(job.id)
    assert stored.loop_status == "paused"
    assert stored.enabled is False
    assert stored.next_run_at is None
    assert stored.last_status == "paused"
    assert "Interrupted" in (stored.last_error or "")
    assert any(
        frame[1] is not None and frame[1]["status"] == "paused" for frame in h.frames
    )

    await h.handler.run(stored)
    assert len(h.turns) == 1


@pytest.mark.asyncio
async def test_unchanged_interrupt_mark_schedules_next_tick():
    h = await Harness(interrupt_mark=lambda session_id: 0).connect()
    job = await h.set_fixed()

    await h.handler.run(job)

    stored = await h.stored(job.id)
    assert stored.loop_status == "active"
    assert stored.enabled is True
    assert stored.next_run_at == BASE + 120_000


@pytest.mark.asyncio
async def test_chat_service_interrupt_bumps_mark_only_on_success():
    service = ChatService(settings=get_settings())
    results = [True, False]
    assert await service.request_registry.try_register(SID, _RESERVED)

    async def fake_interrupt(session_id: str) -> bool:
        return results.pop(0)

    service._request_registry.interrupt = fake_interrupt  # type: ignore[method-assign]

    assert service.interrupt_mark(SID) == 0
    assert await service.interrupt(SID) is True
    assert service.interrupt_mark(SID) > 0
    marked = service.interrupt_mark(SID)
    assert await service.interrupt(SID) is False
    assert service.interrupt_mark(SID) == marked


@pytest.mark.asyncio
async def test_until_command_pass_without_condition_completes_without_judge():
    h = await Harness().connect()
    job = await h.set_fixed(until_command="pytest -q", until_condition="")
    h.until_result = True

    await h.handler.run(job)

    stored = await h.stored(job.id)
    assert stored.loop_status == "complete"
    assert stored.enabled is False
    assert h.judge_calls == []
    assert h.until_calls == [("pytest -q", ".")]
    assert "End condition command: pytest -q" in h.turns[0][1]


@pytest.mark.asyncio
async def test_until_command_failure_skips_judge_and_reschedules():
    h = await Harness().connect()
    job = await h.set_fixed(until_command="pytest -q", until_condition="green")
    h.until_result = False
    h.judge_verdicts = [("satisfied", "green")]

    await h.handler.run(job)

    stored = await h.stored(job.id)
    assert stored.loop_status == "active"
    assert stored.next_run_at == BASE + 120_000
    assert stored.last_status == "ok"
    assert stored.last_error == ""
    assert stored.judge_failures == 0
    assert h.judge_calls == []


@pytest.mark.asyncio
async def test_until_command_pass_with_condition_uses_judge():
    h = await Harness().connect()
    job = await h.set_fixed(until_command="pytest -q", until_condition="green")
    h.until_result = True
    h.judge_verdicts = [("satisfied", "green")]

    await h.handler.run(job)

    assert (await h.stored(job.id)).loop_status == "complete"
    assert len(h.judge_calls) == 1


@pytest.mark.asyncio
async def test_until_command_uses_session_workspace(tmp_path):
    h = await Harness().connect(workspace=str(tmp_path))
    job = await h.set_fixed(until_command="make check")
    h.until_result = True

    await h.handler.run(job)

    assert h.until_calls == [("make check", str(tmp_path))]


@pytest.mark.asyncio
async def test_empty_prompt_uses_workspace_loop_md_and_rereads(tmp_path, monkeypatch):
    monkeypatch.setenv("NOVA_HOME", str(tmp_path / "home"))
    workspace = tmp_path / "ws"
    loop_md = workspace / ".nova" / "loop.md"
    loop_md.parent.mkdir(parents=True)
    loop_md.write_text("workspace task v1", encoding="utf-8")
    h = await Harness().connect(workspace=str(workspace))
    job = await h.set_fixed(prompt="")

    await h.handler.run(job)
    assert "workspace task v1" in h.turns[0][1]

    loop_md.write_text("workspace task v2", encoding="utf-8")
    await h.handler.run(await h.stored(job.id))
    assert "workspace task v2" in h.turns[1][1]
    assert "workspace task v1" not in h.turns[1][1]


@pytest.mark.asyncio
async def test_empty_prompt_workspace_wins_then_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    (home / "loop.md").write_text("home task", encoding="utf-8")
    monkeypatch.setenv("NOVA_HOME", str(home))
    workspace = tmp_path / "ws"
    (workspace / ".nova").mkdir(parents=True)
    (workspace / ".nova" / "loop.md").write_text("workspace task", encoding="utf-8")
    h = await Harness().connect(workspace=str(workspace))
    job = await h.set_fixed(prompt="")

    assert h.handler._resolve_prompt(job, str(workspace)) == "workspace task"

    (workspace / ".nova" / "loop.md").write_text("  \n", encoding="utf-8")
    assert h.handler._resolve_prompt(job, str(workspace)) == "home task"


@pytest.mark.asyncio
async def test_empty_prompt_without_loop_md_uses_builtin_default(tmp_path, monkeypatch):
    monkeypatch.setenv("NOVA_HOME", str(tmp_path / "home"))
    h = await Harness().connect(workspace=str(tmp_path / "ws"))
    job = await h.set_fixed(prompt="")

    await h.handler.run(job)

    text = h.turns[0][1]
    assert "unfinished work" in text
    assert "review" in text
    assert "quality check" in text
    assert "unrelated work" in text


@pytest.mark.asyncio
async def test_empty_prompt_until_judge_gets_resolved_task(tmp_path, monkeypatch):
    monkeypatch.setenv("NOVA_HOME", str(tmp_path / "home"))
    workspace = tmp_path / "ws"
    (workspace / ".nova").mkdir(parents=True)
    (workspace / ".nova" / "loop.md").write_text("workspace task", encoding="utf-8")
    h = await Harness().connect(workspace=str(workspace))
    job = await h.set_fixed(prompt="", until_condition="green")
    h.judge_verdicts = [("satisfied", "green")]

    await h.handler.run(job)

    assert h.judge_calls[0][0] == "workspace task"
    assert (await h.stored(job.id)).loop_status == "complete"


@pytest.mark.asyncio
async def test_loop_md_truncated_to_25000_bytes(tmp_path, monkeypatch):
    monkeypatch.setenv("NOVA_HOME", str(tmp_path / "home"))
    workspace = tmp_path / "ws"
    (workspace / ".nova").mkdir(parents=True)
    (workspace / ".nova" / "loop.md").write_bytes("é".encode() * 20_000)
    h = await Harness().connect(workspace=str(workspace))
    job = await h.set_fixed(prompt="")

    resolved = h.handler._resolve_prompt(job, str(workspace))

    assert resolved == "é" * 12_500


@pytest.mark.asyncio
async def test_typed_prompt_never_reads_loop_md(tmp_path, monkeypatch):
    monkeypatch.setenv("NOVA_HOME", str(tmp_path / "home"))
    workspace = tmp_path / "ws"
    (workspace / ".nova").mkdir(parents=True)
    (workspace / ".nova" / "loop.md").write_text("file task", encoding="utf-8")
    h = await Harness().connect(workspace=str(workspace))
    job = await h.set_fixed(prompt="explicit task")

    await h.handler.run(job)

    assert "explicit task" in h.turns[0][1]
    assert "file task" not in h.turns[0][1]
