"""Goal reminder: always inserted at index 1 for active goals."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from novakit.agent.state import TurnState

from nova.agent.messaging import AgentMessaging
from nova.db.in_memory.repository import InMemoryRepository
from nova.goal.service import GoalService
from nova.prompt.builder import PromptBuilder, PromptConfig

pytestmark = pytest.mark.asyncio


def _loaded(role: str, content: str) -> SimpleNamespace:
    return SimpleNamespace(
        role=role,
        content=content,
        tool_call_id=None,
        tool_calls=None,
        images=None,
        reasoning_content=None,
        provider_meta=None,
        model=None,
    )


def _messaging(
    session_id: str,
    repository: InMemoryRepository,
    monkeypatch: pytest.MonkeyPatch,
) -> AgentMessaging:
    agent_dir = Path("/agent")
    session = SimpleNamespace(id=session_id)

    async def fake_data_source() -> Any:
        return repository

    monkeypatch.setattr("nova.db.get_default_data_source", fake_data_source)
    ctx = SimpleNamespace(
        agent_dir=agent_dir,
        agent_key="main",
        is_sub_agent=False,
        skill_service=SimpleNamespace(list_skills=lambda: []),
        prompt_builder=PromptBuilder(PromptConfig(workspace_dir=str(agent_dir))),
        session=SimpleNamespace(
            get_current_session=lambda: session, get_messages=lambda: []
        ),
        learning_loop=None,
    )
    state = TurnState(base_system_prompt="system")
    return AgentMessaging(ctx, state)  # type: ignore[arg-type]


async def test_reminder_inserted_once_after_first_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repository = InMemoryRepository()
    await GoalService(repository).set_objective("s1", "ship the release")
    messaging = _messaging("s1", repository, monkeypatch)

    messages = await messaging.build_messages([_loaded("user", "hello")])

    assert len(messages) == 3
    assert messages[0].role == "system"
    assert messages[1].role == "user"
    assert "ship the release" in messages[1].content


async def test_reminder_inserted_even_when_objective_in_history(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The first user turn carries the objective, so the old skip hid guidance."""
    repository = InMemoryRepository()
    await GoalService(repository).set_objective("s1", "ship the release")
    messaging = _messaging("s1", repository, monkeypatch)

    messages = await messaging.build_messages(
        [_loaded("user", "working on ship the release today")]
    )

    assert len(messages) == 3
    assert messages[0].role == "system"
    assert messages[1].role == "user"
    assert "ship the release" in messages[1].content
    assert "<system-update>" in messages[1].content


async def test_reminder_skipped_without_active_goal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repository = InMemoryRepository()
    messaging = _messaging("s1", repository, monkeypatch)

    messages = await messaging.build_messages([_loaded("user", "hello")])
    assert len(messages) == 2

    await GoalService(repository).set_objective("s1", "ship the release")
    assert await GoalService(repository).pause("s1", "Paused by the user") is True
    messages = await messaging.build_messages([_loaded("user", "hello")])
    assert len(messages) == 2
