"""Live plan push: plan tools publish the stored plan of the root session."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio

from nova.db import get_default_data_source
from nova.db.config import DatabaseConfig
from nova.db.database import close_db, init_db
from nova.server.chat_service import ChatService
from nova.session.manager import get_session_manager
from nova.settings import get_settings
from nova.tools.plan import plan_update, plan_write


@pytest_asyncio.fixture
async def db(tmp_path: Path):  # type: ignore[no-untyped-def]
    """Scratch sqlite DB behind the tools' process-global data source."""
    await init_db(DatabaseConfig(path=str(tmp_path / "plan-events.db")))
    yield await get_default_data_source()
    await close_db()


def _steps() -> list[dict[str, Any]]:
    return [
        {"id": "s1", "content": "Explore the codebase", "status": "pending"},
        {"id": "s2", "content": "Implement the plan store", "deps": ["s1"]},
    ]


async def _primary_session():  # type: ignore[no-untyped-def]
    """Create a root session and leave it current; returns the manager."""
    manager = get_session_manager()
    await manager.create_session(first_message="plan root")
    return manager


class _RecordingService:
    """Fake chat service recording plan-push calls."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def notify_plan_changed(self, session_id: str, plan: dict[str, Any]) -> None:
        """Record one plan-push call."""
        self.calls.append((session_id, plan))


@pytest.mark.asyncio
async def test_plan_write_publishes_root_plan(db, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    manager = await _primary_session()
    current = manager.get_current_session()
    assert current is not None
    fake = _RecordingService()
    monkeypatch.setattr("nova.server.service_ref.get_chat_service", lambda: fake)

    written = await plan_write("Ship it", _steps())

    assert written.success is True
    assert len(fake.calls) == 1
    session_id, plan = fake.calls[0]
    assert session_id == current.id
    assert plan["goal"] == "Ship it"
    assert [step["id"] for step in plan["steps"]] == ["s1", "s2"]
    assert plan["steps"][0]["status"] == "pending"


@pytest.mark.asyncio
async def test_plan_update_from_child_publishes_root_plan(db, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    manager = await _primary_session()
    parent = manager.get_current_session()
    assert parent is not None
    fake = _RecordingService()
    monkeypatch.setattr("nova.server.service_ref.get_chat_service", lambda: fake)
    assert (await plan_write("Ship it", _steps())).success is True
    fake.calls.clear()
    await manager.create_child_session(parent.id)

    updated = await plan_update("s2", "done", note="landed by child")

    assert updated.success is True
    assert len(fake.calls) == 1
    session_id, plan = fake.calls[0]
    assert session_id == parent.id
    by_id = {step["id"]: step for step in plan["steps"]}
    assert by_id["s2"]["status"] == "done"
    assert by_id["s2"]["note"] == "landed by child"


@pytest.mark.asyncio
async def test_plan_tools_succeed_without_chat_service(db, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    await _primary_session()
    monkeypatch.setattr("nova.server.service_ref.get_chat_service", lambda: None)

    assert (await plan_write("Ship it", _steps())).success is True
    updated = await plan_update("s1", "done")

    assert updated.success is True
    assert updated.content == "s1 -> done"


def test_notify_plan_changed_noops_without_callback() -> None:
    service = ChatService(settings=get_settings())

    service.notify_plan_changed("s1", {"goal": "G", "steps": []})


def test_notify_plan_changed_swallows_callback_errors() -> None:
    def boom(session_id: str, plan: dict[str, Any]) -> None:
        raise RuntimeError("bus down")

    service = ChatService(settings=get_settings(), on_plan_changed=boom)

    service.notify_plan_changed("s1", {"goal": "G", "steps": []})


def test_create_app_wires_plan_push_to_event_bus(monkeypatch, tmp_path) -> None:  # type: ignore[no-untyped-def]
    from nova.server import create_app

    monkeypatch.setenv("NOVA_HOME", str(tmp_path / "home"))
    app = create_app(settings=get_settings())
    manager = app.state.context.background_task_manager
    # Mirror the task-wiring test: never let a completion wake a real turn.
    manager.set_completion_listener(None)
    queue = app.state.context.session_event_bus.subscribe()
    plan = {"goal": "Ship it", "steps": [{"id": "s1", "status": "done"}]}
    try:
        app.state.context.chat_service.notify_plan_changed("s1", plan)

        assert queue.get_nowait() == {
            "type": "plan",
            "session_id": "s1",
            "plan": plan,
        }
    finally:
        app.state.context.session_event_bus.unsubscribe(queue)
