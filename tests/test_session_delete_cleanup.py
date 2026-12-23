"""Deleting a session also deletes its own goal row, never the root's."""

from __future__ import annotations

import pytest
from novakit.session.models import Session

from nova.db.in_memory.repository import InMemoryRepository
from nova.goal.service import GoalService
from nova.server.session_service import SessionService
from nova.settings import get_settings


@pytest.mark.asyncio
async def test_delete_session_removes_its_goal() -> None:
    repository = InMemoryRepository()
    await repository.save_session(Session(id="root"))
    await GoalService(repository).set_objective("root", "goal")
    service = SessionService(settings=get_settings(), data_source=repository)

    assert await repository.get_goal("root") is not None
    assert await service.delete_session("root") is True
    assert await repository.get_goal("root") is None


@pytest.mark.asyncio
async def test_delete_child_session_keeps_root_goal() -> None:
    repository = InMemoryRepository()
    await repository.save_session(Session(id="root"))
    await repository.save_session(Session(id="child", parent_id="root"))
    goals = GoalService(repository)
    await goals.set_objective("root", "root goal")
    await goals.set_objective("child", "child goal")
    service = SessionService(settings=get_settings(), data_source=repository)

    assert await service.delete_session("child") is True

    assert await repository.get_goal("child") is None
    assert await repository.get_goal("root") is not None
