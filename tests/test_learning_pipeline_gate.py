"""Learning pipeline gate: extraction persists, and the cheap route is used.

``tests/test_learning_loop.py`` pins the loop mechanics and
``tests/test_budget_and_cheap_routing.py`` pins that assembly injects the
cheap model into the loop. This file pins the two things past injection:
the extraction call itself is made with that model (and with the main model
when the cheap route is empty), and a learned preference can be persisted
through the memory service and found again by search. No semantic quality
is judged — the stub replies with canned preferences.
"""

from __future__ import annotations

import contextlib
import json

import pytest
from novakit.llm.provider import Done, TextDelta

from nova.db.config import DatabaseConfig
from nova.db.sqlite.repository import SqliteRepository
from nova.learning import loop as loop_module
from nova.learning.skill_extractor import EditSignal, TurnContext
from nova.learning.user_model import UserModel
from nova.memory.models import MemoryWriteRequest
from nova.memory.service import MemoryService
from nova.settings import LearningSettings

PREFS = ["prefers concise answers", "uses tabs for indentation"]


class _StubLLM:
    """Stub provider returning canned preferences and recording models."""

    def __init__(self, reply: str) -> None:
        self._reply = reply
        self.models_seen: list[str] = []

    async def chat_stream(self, messages, model="m", tools=None, **kwargs):
        """Yield the canned reply, recording the requested *model*."""
        self.models_seen.append(model)
        yield TextDelta(content=self._reply)
        yield Done(content=self._reply)


def _turn() -> TurnContext:
    """Build a turn carrying one edit, the minimum UserModel.update needs."""
    return TurnContext(
        session_id="gate-s1",
        messages=[{"role": "user", "content": "tidy the indents please"}],
        tool_call_count=1,
        user_id="gate-user",
        edits=[EditSignal(path="/tmp/ws/a.py", old_text="x=1\n", new_text="x = 1\n")],
    )


@pytest.mark.asyncio
async def test_extracted_preferences_persist_and_are_searchable(tmp_path):
    """Stubbed extraction lands in the profile, then in searchable memory."""
    # Arrange
    stub = _StubLLM(json.dumps({"preferences": PREFS}))
    user_model = UserModel(str(tmp_path / "profiles.db"), stub, "main-m")

    db = SqliteRepository(DatabaseConfig(path=":memory:"))
    await db.connect()
    try:
        # Act: extract from the stubbed turn.
        await user_model.update("gate-user", _turn())

        # Assert: persisted in the user profile, verbatim.
        profile = await user_model.load("gate-user")
        assert [p.text for p in profile.preferences] == PREFS

        # Act: persist the same facts through the memory service and search.
        service = MemoryService(data_source=db)
        await service.save(
            request=MemoryWriteRequest(
                key="indent-preference",
                content="uses tabs for indentation",
                summary="uses tabs for indentation",
                scope="user",
                memory_type="preference",
                tags=["indentation"],
            )
        )
        hits = await service.search("indentation", scope="user")

        # Assert
        assert [hit.key for hit in hits] == ["indent-preference"]
    finally:
        await user_model.close()
        await db.close()


@pytest.mark.asyncio
async def test_extraction_call_uses_the_configured_learning_model(tmp_path):
    """LearningSettings.model reaches the actual extraction call, via the loop."""
    # Arrange
    agent_key = "gate-cheap-learning"
    loop_module._loops.pop(agent_key, None)
    stub = _StubLLM(json.dumps({"preferences": PREFS}))
    loop = loop_module.get_learning_loop(
        agent_key,
        LearningSettings(enabled=True, model="tiny-learn"),
        tmp_path / "skills",
        str(tmp_path / "profiles.db"),
        stub,
        "tiny-learn",
    )
    try:
        # Act
        await loop._user_model.update("gate-user", _turn())

        # Assert
        assert stub.models_seen == ["tiny-learn"]
        profile = await loop._user_model.load("gate-user")
        assert [p.text for p in profile.preferences] == PREFS
    finally:
        with contextlib.suppress(Exception):
            await loop._user_model.close()
        loop_module._loops.pop(agent_key, None)


@pytest.mark.asyncio
async def test_extraction_call_falls_back_to_the_main_model_when_unset(tmp_path):
    """An empty cheap route resolves to the main model at assembly, then calls."""
    # Arrange
    from nova.agent.assembly import resolve_aux_route

    agent_key = "gate-main-learning"
    loop_module._loops.pop(agent_key, None)
    stub = _StubLLM(json.dumps({"preferences": PREFS}))
    llm, model = resolve_aux_route("", "", "main-p", "main-m", stub)
    loop = loop_module.get_learning_loop(
        agent_key,
        LearningSettings(enabled=True),
        tmp_path / "skills",
        str(tmp_path / "profiles.db"),
        llm,
        model,
    )
    try:
        # Act
        await loop._user_model.update("gate-user", _turn())

        # Assert
        assert stub.models_seen == ["main-m"]
    finally:
        with contextlib.suppress(Exception):
            await loop._user_model.close()
        loop_module._loops.pop(agent_key, None)
