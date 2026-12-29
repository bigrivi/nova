"""Long-task mechanisms (Tier 1): cross-round, cross-instance, cross-restart.

Existing suites pin single-process goal branches, in-memory scheduler
catch-up, and same-instance checkpoint restore. These tests add only the
long-horizon dimensions they lack: banked token state surviving message
compaction, a file-backed goal surviving a simulated process restart via
the real ``pause_stale_boots`` startup path, a cron job catching up exactly
once after the store is reopened, and checkpoint restore across fresh
store instances with a second checkpoint cycle that does not disturb the
first.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from novakit.checkpoints import CheckpointStore
from novakit.session.models import MessageFilter, NewMessage, SessionContext

import nova.goal.service as goal_service_module
from nova.agent.compaction.store import DataSourceCompactionStore
from nova.db.config import DatabaseConfig
from nova.db.sqlite.repository import SqliteRepository
from nova.goal.service import RESTART_REASON, GoalService
from nova.scheduler.models import ScheduledJob
from nova.scheduler.service import SchedulerService
from nova.server.goal_runner import GoalRunner, Verdict
from nova.tools.checkpoints import checkpoint_root

EPOCH_MS = int(datetime(2026, 1, 5, 12, 0, tzinfo=UTC).timestamp() * 1000)
ROUND_MS = 60_000


def _ms(dt: datetime) -> int:
    return int(dt.timestamp() * 1000)


class _ScriptedDrive:
    """Fake judge/start pair driving a goal through scripted rounds.

    Each started round appends one assistant message carrying a real tool
    call (so the runner's stall check sees progress) and advances the fake
    clock by one round, which makes token accounting deterministic: a
    message stamped exactly at ``last_turn_at`` is never double-counted.
    """

    def __init__(
        self,
        repository: SqliteRepository,
        clock: list[int],
        verdicts: list[Verdict],
        tokens_per_start: list[int],
        *,
        stop_after_starts: int | None = None,
        first_index: int = 1,
        on_judge: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        self._factory_verdicts = verdicts
        self._tokens = tokens_per_start
        self._stop_after = stop_after_starts
        self._first_index = first_index
        self._on_judge = on_judge
        self._repository = repository
        self._clock = clock
        self.starts: list[dict[str, str]] = []
        self.stop = False

    def runner(self) -> GoalRunner:
        verdicts = list(self._factory_verdicts)

        async def judge(session_id: str, goal: object) -> Verdict:
            if self._on_judge is not None:
                await self._on_judge()
            if verdicts:
                return verdicts.pop(0)
            return Verdict(verdict="done", reason="script exhausted")

        async def start_turn(
            session_id: str, text: str, metadata: dict[str, str]
        ) -> bool:
            index = len(self.starts)
            self.starts.append({"session_id": session_id, "text": text, **metadata})
            self._clock[0] += ROUND_MS
            tokens = self._tokens[index] if index < len(self._tokens) else 0
            await self._repository.add_message(
                NewMessage(
                    session_id=session_id,
                    role="assistant",
                    content=f"round-{self._first_index + index} work",
                    tool_calls=[
                        {"id": f"t{index + 1}", "name": "exec", "arguments": "{}"}
                    ],
                    tokens_input=tokens,
                    tokens_output=0,
                    time_created=self._clock[0],
                )
            )
            if self._stop_after is not None and len(self.starts) >= self._stop_after:
                self.stop = True
            return True

        return GoalRunner(
            SimpleNamespace(),  # type: ignore[arg-type]
            data_source=self._repository,
            judge=judge,
            start_turn=start_turn,
        )

    def has_running(self, session_id: str) -> bool:
        return self.stop


async def _open_repo(path: Path) -> SqliteRepository:
    repository = SqliteRepository(DatabaseConfig(path=str(path)))
    await repository.connect()
    await repository.save_session(
        SessionContext(
            id="s1",
            title="longtask",
            metadata={},
            created_at=EPOCH_MS,
            updated_at=EPOCH_MS,
        )
    )
    return repository


def _fake_clock(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    clock = [EPOCH_MS]
    monkeypatch.setattr(time, "time", lambda: clock[0] / 1000)
    return clock


@pytest.mark.asyncio
async def test_banked_tokens_survive_compaction_across_rounds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Tokens banked per round survive compacting the messages behind them.

    Rounds 1-2 bank 100 tokens; round 1's message is then compacted.
    Round 3 budgets only round 2's unbanked spend, and the done round
    banks round 3's, landing on the full 600 with no loss and no recount.
    """
    # Arrange
    clock = _fake_clock(monkeypatch)
    repository = await _open_repo(tmp_path / "goal.db")
    service = GoalService(repository)
    await service.set_objective("s1", "ship the long task", token_budget=100_000)

    # Act: two continue rounds, then stop with the goal still active.
    drive = _ScriptedDrive(
        repository,
        clock,
        [
            Verdict(verdict="continue", reason="step one"),
            Verdict(verdict="continue", reason="step two"),
        ],
        [100, 200],
        stop_after_starts=2,
    )
    monkeypatch.setattr(
        "nova.tasks.manager.has_running",
        lambda session_id, _drive=drive: _drive.stop,
    )
    await drive.runner()._loop("s1")

    goal = await service.get("s1")
    assert goal is not None and goal.status == "active"
    assert goal.rounds == 2 and goal.tokens_used == 100

    all_messages = await repository.get_messages(
        "s1", MessageFilter(include_compacted=True)
    )
    first = next(m for m in all_messages if m.content.startswith("round-1"))
    await repository.mark_messages_compacted_by_ids("s1", [first.id])

    visible = await repository.get_messages("s1")
    assert [m.content for m in visible] == ["round-2 work"]
    banked = await service.get("s1")
    assert banked is not None
    assert banked.tokens_used == 100 and banked.rounds == 2
    assert banked.objective == "ship the long task"

    # Act: finish through the compaction boundary.
    drive.stop = False
    finisher = _ScriptedDrive(
        repository,
        clock,
        [
            Verdict(verdict="continue", reason="step three"),
            Verdict(verdict="done", reason="all steps done"),
        ],
        [300],
        first_index=3,
    )
    await finisher.runner()._loop("s1")

    # Assert
    settled = await service.get("s1")
    assert settled is not None and settled.status == "complete"
    assert settled.tokens_used == 600
    assert settled.rounds == 3
    remaining = await repository.get_messages(
        "s1", MessageFilter(include_compacted=True)
    )
    assert [m.content for m in remaining] == [
        "round-1 work",
        "round-2 work",
        "round-3 work",
    ]
    await repository.close()


@pytest.mark.asyncio
async def test_goal_restart_reconciles_and_resumes_with_banked_tokens(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A dead process's active goal is paused at startup, then resumable.

    The restart is simulated in-process: the boot id flips to a new
    process, every manager/runner/repository instance is discarded, and
    the same file-backed store is reopened. Recovery goes through the
    real startup reconcile (``pause_stale_boots``, as called by the app
    lifespan) plus ``resume(reset_budget=False)`` — no direct DB edits.

    The round in flight at death (its message is persisted but the judge
    never banked it) keeps its spend: the restart settle must not advance
    the ``last_turn_at`` watermark past it, so the first post-resume
    accounting banks it alongside the new round. Total is therefore
    300 banked + 300 in flight + 400 after resume = 1000.
    """
    # Arrange: process 1 banks 300 tokens over three rounds (the third
    # round's own 300-token message is still unbanked), then "dies".
    clock = _fake_clock(monkeypatch)
    monkeypatch.setattr(goal_service_module, "_boot_id", "process-1")
    path = tmp_path / "goal.db"
    repository = await _open_repo(path)
    service = GoalService(repository)
    await service.set_objective("s1", "survive the restart", token_budget=100_000)
    drive = _ScriptedDrive(
        repository,
        clock,
        [
            Verdict(verdict="continue", reason="step one"),
            Verdict(verdict="continue", reason="step two"),
            Verdict(verdict="continue", reason="step three"),
        ],
        [100, 200, 300],
        stop_after_starts=3,
    )
    monkeypatch.setattr(
        "nova.tasks.manager.has_running",
        lambda session_id, _drive=drive: _drive.stop,
    )
    await drive.runner()._loop("s1")
    goal = await service.get("s1")
    assert goal is not None and goal.status == "active" and goal.tokens_used == 300
    assert goal.rounds == 3
    await repository.close()
    del repository, service, drive

    # Act: process 2 reopens the same store and reconciles stale goals.
    monkeypatch.setattr(goal_service_module, "_boot_id", "process-2")
    reopened = SqliteRepository(DatabaseConfig(path=str(path)))
    await reopened.connect()
    service2 = GoalService(reopened)
    assert await service2.pause_stale_boots() == 1

    paused = await service2.get("s1")
    assert paused is not None and paused.status == "paused"
    assert paused.reason == RESTART_REASON
    assert paused.tokens_used == 300 and paused.rounds == 3
    messages = await reopened.get_messages("s1")
    assert [m.content for m in messages] == [
        "round-1 work",
        "round-2 work",
        "round-3 work",
    ]

    assert await service2.resume("s1", reset_budget=False) is True
    resumed = await service2.get("s1")
    assert resumed is not None and resumed.status == "active"
    assert resumed.boot == "process-2"
    assert resumed.tokens_used == 300 and resumed.rounds == 3

    finisher = _ScriptedDrive(
        reopened,
        clock,
        [
            Verdict(verdict="continue", reason="step four"),
            Verdict(verdict="done", reason="finished after restart"),
        ],
        [400],
        first_index=4,
    )
    monkeypatch.setattr(
        "nova.tasks.manager.has_running", lambda session_id: finisher.stop
    )
    await finisher.runner()._loop("s1")

    # Assert
    settled = await service2.get("s1")
    assert settled is not None and settled.status == "complete"
    # 300 banked before death + 300 in flight at death + 400 after resume.
    assert settled.tokens_used == 1000 and settled.rounds == 4
    final_messages = await reopened.get_messages("s1")
    assert [m.content for m in final_messages] == [
        "round-1 work",
        "round-2 work",
        "round-3 work",
        "round-4 work",
    ]
    await reopened.close()


@pytest.mark.asyncio
async def test_cron_missed_during_downtime_catches_up_once_after_reopen(
    tmp_path: Path,
) -> None:
    """A cron that missed several slots while down fires once after reopen.

    The job lives in a file-backed store; the first repository instance is
    closed without ever ticking (downtime), then a brand-new repository
    and scheduler over the same file must catch up exactly once and land
    on the next future 09:00, with no replay on the following tick.
    """
    # Arrange
    path = tmp_path / "scheduler.db"
    repository = SqliteRepository(DatabaseConfig(path=str(path)))
    await repository.connect()
    await repository.create_schedule(
        ScheduledJob(
            id="nightly",
            name="nightly",
            prompt="run",
            kind="cron",
            session_id="session-1",
            cron_expr="0 9 * * *",
            last_run_at=_ms(datetime(2026, 1, 1, 9, 0, tzinfo=UTC)),
            next_run_at=_ms(datetime(2026, 1, 2, 9, 0, tzinfo=UTC)),
        )
    )
    await repository.close()

    # Act: new instances over the same store, now past three missed slots.
    now_box = [_ms(datetime(2026, 1, 5, 12, 0, tzinfo=UTC))]
    calls: list[str] = []

    async def runner(job: ScheduledJob) -> None:
        calls.append(job.id)

    reopened = SqliteRepository(DatabaseConfig(path=str(path)))
    await reopened.connect()
    service = SchedulerService(
        reopened, now_provider=lambda: now_box[0], tick_interval=60.0, runner=runner
    )

    assert await service.tick() == ["nightly"]
    for _ in range(20):
        await asyncio.sleep(0)

    # Assert
    assert calls == ["nightly"]
    stored = await reopened.get_schedule("nightly")
    assert stored is not None
    assert stored.next_run_at == _ms(datetime(2026, 1, 6, 9, 0, tzinfo=UTC))
    assert stored.next_run_at > now_box[0]
    assert stored.last_status == "running"

    assert await service.tick() == []
    assert calls == ["nightly"]
    await service.stop()
    await reopened.close()


def test_checkpoint_restore_across_fresh_instances_then_second_cycle(
    tmp_path: Path,
) -> None:
    """Files-only restore works from a fresh store; a second cycle is isolated.

    Each phase uses a new ``CheckpointStore`` over the same root (the store
    is stateless over disk), simulating process restarts. After the first
    restore, a new turn writes again and checkpoints; restoring the second
    checkpoint undoes only the second turn, both checkpoints stay listed,
    and re-restoring the first (forced) leaves the file at the original
    content without discarding the newer checkpoint.
    """
    workspace = tmp_path / "ws"
    workspace.mkdir()
    target = workspace / "a.txt"
    target.write_text("v0\n", encoding="utf-8")

    # Arrange: turn 1 through store instance 1, then discard it.
    store1 = CheckpointStore(checkpoint_root)
    assert store1.begin_turn("s1", "msg-1", "first turn", str(workspace)) is not None
    store1.record_write(target, "v0\n", "agent-1\n")
    target.write_text("agent-1\n", encoding="utf-8")
    del store1

    # Act: a fresh instance enumerates and restores the first checkpoint.
    store2 = CheckpointStore(checkpoint_root)
    assert [s.checkpoint_id for s in store2.list_checkpoints("s1")] == ["msg-1"]
    report = store2.restore_files("s1", "msg-1")
    assert report.restored == [str(target)]
    assert target.read_text(encoding="utf-8") == "v0\n"
    del store2

    # Act: a second turn writes again and checkpoints, via another instance.
    store3 = CheckpointStore(checkpoint_root)
    assert store3.begin_turn("s1", "msg-2", "second turn", str(workspace)) is not None
    store3.record_write(target, "v0\n", "agent-2\n")
    target.write_text("agent-2\n", encoding="utf-8")

    store4 = CheckpointStore(checkpoint_root)
    report2 = store4.restore_files("s1", "msg-2")
    assert report2.restored == [str(target)]
    assert target.read_text(encoding="utf-8") == "v0\n"

    # Assert: both checkpoints remain enumerable; restoring the first again
    # (forced, since the file no longer matches its post-image hash) is a
    # no-op on content and does not discard the newer checkpoint.
    listed = {s.checkpoint_id for s in store4.list_checkpoints("s1")}
    assert listed == {"msg-1", "msg-2"}
    store4.restore_files("s1", "msg-1", force=True)
    assert target.read_text(encoding="utf-8") == "v0\n"
    listed_after = {s.checkpoint_id for s in store4.list_checkpoints("s1")}
    assert listed_after == {"msg-1", "msg-2"}


@pytest.mark.asyncio
async def test_compaction_between_turn_and_judge_still_banks_round_tokens(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Compaction landing before judging must not erase the round's spend.

    The compaction is driven through the real compaction store (mark the
    round's row compacted, persist a zero-token summary row) from inside
    the judge — after the turn's message is stored, before the runner
    banks tokens. The compacted row keeps its original spend; the summary
    row carries none. Expected total: 250 (compacted round) + 150.
    """
    # Arrange
    clock = _fake_clock(monkeypatch)
    repository = await _open_repo(tmp_path / "goal.db")
    service = GoalService(repository)
    await service.set_objective("s1", "bank through compaction", token_budget=100_000)
    store = DataSourceCompactionStore(repository)
    compacted = False

    async def compact_latest_round() -> None:
        nonlocal compacted
        if compacted:
            return
        messages = await repository.get_messages(
            "s1", MessageFilter(include_compacted=True)
        )
        if not messages:
            return
        compacted = True
        latest = messages[-1]
        await store.mark_messages_compacted_by_ids("s1", [latest.id])
        await store.add_summary("s1", "SUMMARY OF EARLIER TURNS", latest.time_created)

    # Act: round 1's row is compacted while its spend is still unbanked.
    drive = _ScriptedDrive(
        repository,
        clock,
        [
            Verdict(verdict="continue", reason="step one"),
            Verdict(verdict="continue", reason="step two"),
            Verdict(verdict="done", reason="all done"),
        ],
        [250, 150],
        on_judge=compact_latest_round,
    )
    runner = drive.runner()
    await runner._loop("s1")

    # Assert
    assert compacted is True
    settled = await service.get("s1")
    assert settled is not None and settled.status == "complete"
    assert settled.tokens_used == 400
    # The watermark passed both rows at settle time, so re-measuring the
    # same window counts nothing again — the compacted row is banked once.
    assert await runner._round_tokens("s1", settled) == 0
    visible = await repository.get_messages("s1")
    assert [m.content for m in visible] == ["SUMMARY OF EARLIER TURNS", "round-2 work"]
    await repository.close()


@pytest.mark.asyncio
async def test_compacted_tool_calls_do_not_count_as_a_stall(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every round's tool evidence is compacted before judging.

    Distinct continue reasons isolate the tool-evidence path: with the
    compacted rows invisible the stall counter hits the limit and settles
    paused as stalled; counting them keeps stalls at zero and the goal
    completes.
    """
    # Arrange: each judge call compacts every currently visible row.
    clock = _fake_clock(monkeypatch)
    repository = await _open_repo(tmp_path / "goal.db")
    service = GoalService(repository)
    await service.set_objective("s1", "keep progressing", token_budget=100_000)
    store = DataSourceCompactionStore(repository)

    async def compact_visible_rows() -> None:
        visible = await repository.get_messages("s1")
        if not visible:
            return
        await store.mark_messages_compacted_by_ids(
            "s1", [message.id for message in visible]
        )
        await store.add_summary(
            "s1", "SUMMARY OF EARLIER TURNS", visible[-1].time_created
        )

    # Act
    drive = _ScriptedDrive(
        repository,
        clock,
        [
            Verdict(verdict="continue", reason="step one"),
            Verdict(verdict="continue", reason="step two"),
            Verdict(verdict="continue", reason="step three"),
            Verdict(verdict="done", reason="all done"),
        ],
        [10, 10, 10],
        on_judge=compact_visible_rows,
    )
    await drive.runner()._loop("s1")

    # Assert
    settled = await service.get("s1")
    assert settled is not None and settled.status == "complete"
    assert settled.stalls == 0
    assert settled.rounds == 3
    await repository.close()


@pytest.mark.asyncio
async def test_no_tool_evidence_anywhere_still_counts_as_no_progress(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Control: no tool call in the window, compacted or not, stays False.

    The empty-history guard is the mirror case: with no rows at all the
    check still counts as progress (True), exactly as before.
    """
    # Arrange
    clock = _fake_clock(monkeypatch)
    repository = await _open_repo(tmp_path / "goal.db")
    service = GoalService(repository)
    await service.set_objective("s1", "control goal", token_budget=100_000)
    goal = await service.get("s1")
    assert goal is not None
    runner = _ScriptedDrive(repository, clock, [], []).runner()

    # Act / Assert: empty history keeps the progress guard.
    assert await runner._used_tools("s1", goal) is True

    # Act: a tool-free assistant row, then compacted.
    message = await repository.add_message(
        NewMessage(
            session_id="s1",
            role="assistant",
            content="talked, did not act",
            time_created=goal.last_turn_at + 1000,
        )
    )
    await DataSourceCompactionStore(repository).mark_messages_compacted_by_ids(
        "s1", [message.id]
    )

    # Assert: still no tool evidence anywhere in the window.
    assert await runner._used_tools("s1", goal) is False
    await repository.close()
