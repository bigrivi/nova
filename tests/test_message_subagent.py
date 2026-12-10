"""message_subagent: deliver a follow-up to a still-running sub-agent task."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping

import pytest

from nova.server.steer_inbox import SteerItem
from nova.tasks.manager import get_background_task_manager
from nova.tasks.models import TaskExecutionContext, TaskExecutionResult
from nova.tools.message_subagent import message_subagent

PARENT = "parent-1"
CHILD = "child-1"


class _FakeService:
    """Records steer calls; optionally fails like a full inbox."""

    def __init__(self, *, fail_full: bool = False) -> None:
        from nova.server.steer_inbox import SteerInboxFull

        self.calls: list[tuple[str, SteerItem]] = []
        self._fail_full = fail_full
        self._full_error = SteerInboxFull

    async def steer(self, session_id: str, item: SteerItem) -> tuple[int, str]:
        if self._fail_full:
            raise self._full_error("session holds the maximum")
        self.calls.append((session_id, item))
        return len(self.calls), "item-1"


async def _hang_with_metadata(
    arguments: Mapping[str, object], context: TaskExecutionContext
) -> TaskExecutionResult:
    context.set_metadata("target", "coder")
    context.set_metadata("child_session_id", CHILD)
    _hang_with_metadata.started.set()  # type: ignore[attr-defined]
    await asyncio.Event().wait()
    return TaskExecutionResult(success=True, result="done")  # pragma: no cover


async def _submit_running_subagent(make_executor) -> object:
    """Submit a sub-agent task that stays running with child metadata set."""
    _hang_with_metadata.started = asyncio.Event()  # type: ignore[attr-defined]
    manager = get_background_task_manager()
    manager.register_executor(
        make_executor("subagent", _hang_with_metadata, unlimited=True)
    )
    task = manager.submit(
        "subagent",
        {"target": "coder"},
        session_id=PARENT,
        label="delegate:coder",
        timeout_seconds=None,
        background=True,
    )
    await asyncio.wait_for(_hang_with_metadata.started.wait(), timeout=10)  # type: ignore[attr-defined]
    await asyncio.wait_for(_running(manager, task.task_id), timeout=10)
    return task


async def _running(manager, task_id: str) -> None:
    while True:
        record = manager.get(task_id, PARENT)
        if record is not None and record.status == "running":
            return
        await asyncio.sleep(0.01)


def _bind_service(monkeypatch, service: object | None) -> None:
    import nova.server.service_ref as service_ref_mod

    monkeypatch.setattr(
        service_ref_mod, "_provider", (lambda: service) if service else None
    )


@pytest.mark.asyncio
async def test_delivers_to_child_session_and_names_target(
    monkeypatch, make_executor
) -> None:
    manager = get_background_task_manager()
    task = await _submit_running_subagent(make_executor)
    fake = _FakeService()
    _bind_service(monkeypatch, fake)
    try:
        result = await message_subagent(
            task.task_id, "  also handle edge cases  ", session_id=PARENT
        )
    finally:
        await manager.shutdown()

    assert result.success is True
    assert "coder" in result.content
    assert "before its next step" in result.content
    assert len(fake.calls) == 1
    child_id, item = fake.calls[0]
    assert child_id == CHILD
    assert item.message == "also handle edge cases"
    assert item.display_text == "also handle edge cases"


@pytest.mark.asyncio
async def test_empty_message_is_rejected(monkeypatch, make_executor) -> None:
    manager = get_background_task_manager()
    task = await _submit_running_subagent(make_executor)
    _bind_service(monkeypatch, _FakeService())
    try:
        result = await message_subagent(task.task_id, "   ", session_id=PARENT)
    finally:
        await manager.shutdown()

    assert result.success is False
    assert result.content == "message must not be empty"


@pytest.mark.asyncio
async def test_unknown_task_is_rejected(monkeypatch) -> None:
    _bind_service(monkeypatch, _FakeService())
    result = await message_subagent("nope", "do more", session_id=PARENT)

    assert result.success is False
    assert result.content == "No such sub-agent task in this conversation"


@pytest.mark.asyncio
async def test_task_from_another_session_is_rejected(
    monkeypatch, make_executor
) -> None:
    manager = get_background_task_manager()
    task = await _submit_running_subagent(make_executor)
    _bind_service(monkeypatch, _FakeService())
    try:
        result = await message_subagent(task.task_id, "do more", session_id="other")
    finally:
        await manager.shutdown()

    assert result.success is False
    assert result.content == "No such sub-agent task in this conversation"


@pytest.mark.asyncio
async def test_non_subagent_kind_is_rejected(monkeypatch, make_executor) -> None:
    async def _quick(
        _arguments: Mapping[str, object], _context: TaskExecutionContext
    ) -> TaskExecutionResult:
        return TaskExecutionResult(success=True, result="ok")

    manager = get_background_task_manager()
    manager.register_executor(make_executor("example", _quick))
    _bind_service(monkeypatch, _FakeService())
    task = manager.submit(
        "example",
        {},
        session_id=PARENT,
        label="example",
        timeout_seconds=10,
        background=True,
    )
    try:
        result = await message_subagent(task.task_id, "do more", session_id=PARENT)
    finally:
        await manager.shutdown()

    assert result.success is False
    assert result.content == f"Task {task.task_id} is not a sub-agent task"


@pytest.mark.asyncio
async def test_missing_child_session_is_rejected(monkeypatch, make_executor) -> None:
    async def _hang_without_child(
        _arguments: Mapping[str, object], context: TaskExecutionContext
    ) -> TaskExecutionResult:
        context.set_metadata("target", "coder")
        _hang_without_child.started.set()  # type: ignore[attr-defined]
        await asyncio.Event().wait()
        return TaskExecutionResult(success=True)  # pragma: no cover

    _hang_without_child.started = asyncio.Event()  # type: ignore[attr-defined]
    manager = get_background_task_manager()
    manager.register_executor(
        make_executor("subagent", _hang_without_child, unlimited=True)
    )
    task = manager.submit(
        "subagent",
        {},
        session_id=PARENT,
        label="delegate:coder",
        timeout_seconds=None,
        background=True,
    )
    await asyncio.wait_for(_hang_without_child.started.wait(), timeout=10)  # type: ignore[attr-defined]
    _bind_service(monkeypatch, _FakeService())
    try:
        result = await message_subagent(task.task_id, "do more", session_id=PARENT)
    finally:
        await manager.shutdown()

    assert result.success is False
    assert result.content == (
        "Sub-agent session is not ready yet; try again in a moment"
    )


@pytest.mark.asyncio
async def test_finished_task_is_rejected(monkeypatch, make_executor) -> None:
    manager = get_background_task_manager()
    task = await _submit_running_subagent(make_executor)
    assert await manager.cancel(task.task_id, PARENT) is True
    _bind_service(monkeypatch, _FakeService())
    try:
        result = await message_subagent(task.task_id, "do more", session_id=PARENT)
    finally:
        await manager.shutdown()

    assert result.success is False
    assert result.content == (
        "Sub-agent task already cancelled; delegate again with "
        "the extra instruction instead"
    )


@pytest.mark.asyncio
async def test_unbound_service_is_rejected(monkeypatch, make_executor) -> None:
    manager = get_background_task_manager()
    task = await _submit_running_subagent(make_executor)
    _bind_service(monkeypatch, None)
    try:
        result = await message_subagent(task.task_id, "do more", session_id=PARENT)
    finally:
        await manager.shutdown()

    assert result.success is False
    assert result.content == "Sub-agent messaging is unavailable in this process"


@pytest.mark.asyncio
async def test_full_inbox_is_rejected(monkeypatch, make_executor) -> None:
    manager = get_background_task_manager()
    task = await _submit_running_subagent(make_executor)
    _bind_service(monkeypatch, _FakeService(fail_full=True))
    try:
        result = await message_subagent(task.task_id, "do more", session_id=PARENT)
    finally:
        await manager.shutdown()

    assert result.success is False
    assert result.content == "Sub-agent inbox is full; wait for it to catch up"


def test_tool_schema_hides_session_id() -> None:
    metadata = message_subagent.__novakit_tool__
    assert metadata["name"] == "message_subagent"
    assert "session_id" not in metadata["parameters"]["properties"]
    assert set(metadata["parameters"]["required"]) == {"task_id", "message"}


@pytest.mark.asyncio
async def test_child_inbox_item_is_drainable_before_next_turn(tmp_path) -> None:
    """Steering a child session queues an item the sub-agent loop drains.

    The TURN_END poll contract itself is pinned by the steer-endpoint suite;
    here the point is only that a steer into the child id lands in the item
    the loop's ``poll_inbox`` would pick up before the child's next step.
    """
    from nova.server.chat_service import ChatService
    from nova.settings import get_settings

    service = ChatService(settings=get_settings())
    position, _item_id = await service.steer(
        CHILD,
        SteerItem(message="also cover retries", display_text="also cover retries"),
    )

    assert position == 1
    assert service.steer_inbox.has_pending(CHILD)
    injected = await service.steer_inbox.drain(CHILD)
    assert [item.content for item in injected] == ["also cover retries"]
    assert [item.display_text for item in injected] == ["also cover retries"]
    assert not service.steer_inbox.has_pending(CHILD)
