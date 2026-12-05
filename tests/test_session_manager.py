"""SessionManager.apply_generated_title: a user rename always wins."""

from __future__ import annotations

import pytest

from nova.db.in_memory.repository import InMemoryRepository
from nova.session.manager import (
    SessionContext,
    SessionManager,
    default_session_title,
)


def make_manager() -> tuple[SessionManager, InMemoryRepository]:
    repository = InMemoryRepository()
    return SessionManager(data_source=repository), repository


async def store_session(
    repository: InMemoryRepository, session: SessionContext
) -> None:
    await repository.save_session(session)


def test_default_session_title_keeps_the_whole_message() -> None:
    message = "a" * 200
    assert default_session_title(message) == message


def test_default_session_title_trims_and_falls_back() -> None:
    assert default_session_title("  hi  ") == "hi"
    assert default_session_title("") == "New Session"
    assert default_session_title(None) == "New Session"


@pytest.mark.asyncio
async def test_generated_title_replaces_the_derived_default() -> None:
    manager, repository = make_manager()
    session = SessionContext.create()
    session.title = default_session_title("帮我看看这个 bug")
    await store_session(repository, session)

    applied = await manager.apply_generated_title(session.id, "排查 Bug", session.title)

    assert applied is True
    stored = await repository.get_session(session.id)
    assert stored is not None
    assert stored["title"] == "排查 Bug"


@pytest.mark.asyncio
async def test_user_rename_is_never_clobbered() -> None:
    manager, repository = make_manager()
    session = SessionContext.create()
    derived = default_session_title("帮我看看这个 bug")
    session.title = "用户自己起的名字"
    await store_session(repository, session)

    applied = await manager.apply_generated_title(session.id, "LLM 生成的名字", derived)

    assert applied is False
    stored = await repository.get_session(session.id)
    assert stored is not None
    assert stored["title"] == "用户自己起的名字"


@pytest.mark.asyncio
async def test_missing_session_is_a_no_op() -> None:
    manager, _ = make_manager()
    assert await manager.apply_generated_title("nope", "Title", "Default") is False


@pytest.mark.asyncio
async def test_user_turn_count_counts_user_turns_only() -> None:
    """One user message is one turn; every persisted row is a message.

    Pins the approved 0.2 semantic at the manager level: assistant, tool
    and system rows bump nothing, and rolling back non-user rows leaves
    the count alone.
    """
    manager, _ = make_manager()
    await manager.create_session(persist=True)

    user_message = await manager.add_message(role="user", content="hello")
    await manager.add_message(role="assistant", content="hi")
    tool_message = await manager.add_message(
        role="tool", content="done", tool_call_id="call-1"
    )

    session = manager.get_current_session()
    assert session is not None
    assert session.user_turn_count == 1

    await manager.rollback_messages([tool_message.id])
    current = manager.get_current_session()
    assert current is not None
    assert current.user_turn_count == 1

    await manager.rollback_messages([user_message.id])
    current = manager.get_current_session()
    assert current is not None
    assert current.user_turn_count == 0


@pytest.mark.asyncio
async def test_cached_current_session_is_kept_in_step() -> None:
    """A later save_session of this context must not resurrect the old title."""
    manager, repository = make_manager()
    session = SessionContext.create()
    session.title = "首条消息"
    await store_session(repository, session)
    manager.set_current_session(session)

    assert await manager.apply_generated_title(session.id, "新标题", "首条消息")
    assert session.title == "新标题"
