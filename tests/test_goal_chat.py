"""Chat ``goal`` metadata: a normal turn that also stores an active goal."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from types import SimpleNamespace
from typing import Any

import pytest
from novakit.events import AgentEvent, AgentEventFrame

from nova.db.in_memory.repository import InMemoryRepository
from nova.goal.service import GoalService
from nova.server.chat_service import ChatService
from nova.server.schemas import ChatRequest
from nova.settings import get_settings

pytestmark = pytest.mark.asyncio


def _service(
    repository: InMemoryRepository,
    seen: list[tuple[str, dict[str, object] | None]],
) -> ChatService:
    def record(session_id: str, goal: dict[str, object] | None) -> None:
        seen.append((session_id, goal))

    service = ChatService(
        settings=get_settings(),
        data_source=repository,
        on_goal_changed=record,
    )
    service.goal_runner.on_turn_end = lambda *args: None  # type: ignore[method-assign]
    return service


async def _drain(service: ChatService, request: ChatRequest) -> list[bytes]:
    return [chunk async for chunk in service.chat_stream_ai_sdk(request)]


def _frames(session_id: str | None) -> Any:
    async def fake(
        request: ChatRequest, **kwargs: object
    ) -> AsyncGenerator[AgentEventFrame, None]:
        if session_id is not None:
            yield AgentEvent.SESSION, session_id
        yield AgentEvent.DONE, {"reason": "completed", "content": "ok"}

    return fake


async def test_goal_message_on_existing_session_stores_and_arms() -> None:
    repository = InMemoryRepository()
    repository._sessions["s1"] = {
        "id": "s1",
        "parent_id": None,
        "message_count": 0,
        "turn_count": 0,
    }
    seen: list[tuple[str, dict[str, object] | None]] = []
    service = _service(repository, seen)
    service._agent_event_stream = _frames(None)  # type: ignore[method-assign]

    chunks = await _drain(
        service,
        ChatRequest(session_id="s1", message="ship it", metadata={"goal": True}),
    )

    assert chunks != []
    goal = await GoalService(repository).get("s1")
    assert goal is not None and goal.status == "active"
    assert goal.objective == "ship it"
    assert goal.last_turn_at == goal.updated_at
    assert "s1" in service.goal_runner._armed
    assert seen and seen[0][0] == "s1"
    assert isinstance(seen[0][1], dict) and seen[0][1]["objective"] == "ship it"
    assert "tokens_used" in seen[0][1] and "token_budget" in seen[0][1]


async def test_goal_message_on_draft_session_applies_after_session_event() -> None:
    repository = InMemoryRepository()
    seen: list[tuple[str, dict[str, object] | None]] = []
    service = _service(repository, seen)
    service._agent_event_stream = _frames("new1")  # type: ignore[method-assign]

    chunks = await _drain(
        service, ChatRequest(message="draft goal", metadata={"goal": True})
    )

    assert chunks != []
    goal = await GoalService(repository).get("new1")
    assert goal is not None and goal.objective == "draft goal"
    assert "new1" in service.goal_runner._armed
    assert seen and seen[0][0] == "new1"


async def test_goal_message_applies_once_despite_repeated_session_events() -> None:
    repository = InMemoryRepository()
    seen: list[tuple[str, dict[str, object] | None]] = []
    service = _service(repository, seen)

    async def fake(
        request: ChatRequest, **kwargs: object
    ) -> AsyncGenerator[AgentEventFrame, None]:
        yield AgentEvent.SESSION, "dup"
        yield AgentEvent.SESSION, "dup"
        yield AgentEvent.DONE, {"reason": "completed", "content": "ok"}

    service._agent_event_stream = fake  # type: ignore[method-assign]

    await _drain(service, ChatRequest(message="once", metadata={"goal": True}))

    assert len(seen) == 1
    goal = await GoalService(repository).get("dup")
    assert goal is not None and goal.objective == "once"


async def test_invalid_goal_objective_warns_and_turn_still_runs() -> None:
    repository = InMemoryRepository()
    repository._sessions["s1"] = {
        "id": "s1",
        "parent_id": None,
        "message_count": 0,
        "turn_count": 0,
    }
    seen: list[tuple[str, dict[str, object] | None]] = []
    service = _service(repository, seen)
    service._agent_event_stream = _frames(None)  # type: ignore[method-assign]

    chunks = await _drain(
        service,
        ChatRequest(session_id="s1", message="   ", metadata={"goal": True}),
    )

    assert chunks != []
    assert await GoalService(repository).get("s1") is None
    assert seen == []
    assert "s1" not in service.goal_runner._armed


async def test_non_goal_message_stores_nothing() -> None:
    repository = InMemoryRepository()
    namespace = SimpleNamespace(_armed=set(), on_turn_end=lambda *args: None)
    service = ChatService(
        settings=get_settings(), data_source=repository, on_goal_changed=None
    )
    service._goal_runner = namespace  # type: ignore[assignment]

    async def fake(
        request: ChatRequest, **kwargs: object
    ) -> AsyncGenerator[AgentEventFrame, None]:
        yield AgentEvent.DONE, {"reason": "completed", "content": "ok"}

    service._agent_event_stream = fake  # type: ignore[method-assign]

    await _drain(service, ChatRequest(session_id="s1", message="hello"))

    assert await GoalService(repository).get("s1") is None
    assert namespace._armed == set()


async def test_chat_drains_the_stream_so_post_turn_hooks_run() -> None:
    """``chat()`` must not break on the terminal part.

    Breaking closes the generator at its yield point, so the post-loop
    bookkeeping in ``_chat_stream_turn`` (mark_done, goal ``on_turn_end``)
    never runs and a goal submitted via ``POST /api/chat`` is never judged.
    """
    repository = InMemoryRepository()
    seen: list[tuple[str, dict[str, object] | None]] = []
    service = _service(repository, seen)
    drained: list[bool] = []

    async def fake_stream(
        request: ChatRequest, **kwargs: object
    ) -> AsyncGenerator[bytes, None]:
        yield b'data: {"type": "finish"}\n\n'
        drained.append(True)
        yield b"data: [DONE]\n\n"

    service.chat_stream_ai_sdk = fake_stream  # type: ignore[method-assign]

    response = await service.chat(ChatRequest(session_id="s1", message="hi"))

    assert response.status == "completed"
    assert drained == [True]


async def test_goal_message_applies_configured_budget_ceiling() -> None:
    from dataclasses import replace

    from nova.settings import GoalSettings, get_settings

    repository = InMemoryRepository()
    repository._sessions["s1"] = {
        "id": "s1",
        "parent_id": None,
        "message_count": 0,
        "turn_count": 0,
    }
    seen: list[tuple[str, dict[str, object] | None]] = []
    service = ChatService(
        settings=replace(get_settings(), goals=GoalSettings(max_token_budget=250)),
        data_source=repository,
        on_goal_changed=lambda session_id, goal: seen.append((session_id, goal)),
    )
    service.goal_runner.on_turn_end = lambda *args: None  # type: ignore[method-assign]
    service._agent_event_stream = _frames(None)  # type: ignore[method-assign]

    await _drain(
        service,
        ChatRequest(session_id="s1", message="ship it", metadata={"goal": True}),
    )

    goal = await GoalService(repository).get("s1")
    assert goal is not None and goal.token_budget == 250
