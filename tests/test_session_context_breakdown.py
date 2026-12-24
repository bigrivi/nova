"""Context breakdown payload: new fields, legacy fields unchanged.

``used``/``limit``/``percent`` stay on the compaction-threshold semantics;
the breakdown is an estimate split of the stored message bodies.
"""

from __future__ import annotations

import pytest
from novakit.session.models import NewMessage, Session

from nova.agent.compaction import compaction_threshold
from nova.db.config import DatabaseConfig
from nova.db.sqlite.repository import SqliteRepository
from nova.server.session_service import SessionService
from nova.settings import get_settings


async def _service_with(repository: SqliteRepository) -> SessionService:
    return SessionService(settings=get_settings(), data_source=repository)


@pytest.mark.asyncio
async def test_breakdown_splits_messages_by_role_and_keeps_legacy_semantics():
    repository = SqliteRepository(DatabaseConfig(path=":memory:"))
    await repository.connect()
    try:
        await repository.save_session(
            Session(id="breakdown", provider="openai", model="gpt-5")
        )
        await repository.add_message(NewMessage("breakdown", "user", "hello there"))
        await repository.add_message(
            NewMessage(
                "breakdown",
                "assistant",
                "hi",
                tokens_input=1000,
                cache_read_tokens=900,
            )
        )
        await repository.add_message(
            NewMessage("breakdown", "tool", "tool result body", tool_call_id="call-1")
        )
        await repository.add_message(
            NewMessage("breakdown", "user", "look", images=["data:image/png;base64,x"])
        )
        await repository.add_message(NewMessage("breakdown", "", "orphan"))

        service = await _service_with(repository)
        payload = await service.get_context("breakdown")

        # Legacy semantics unchanged.
        assert payload["limit"] == compaction_threshold(400_000)
        assert payload["percent"] == int(payload["used"] / payload["limit"] * 100)
        assert payload["message_count"] == 5
        assert payload["prompt_tokens"] == 1000
        assert payload["cached_tokens"] == 900
        assert payload["hit_rate"] == 90.0

        # New routing / window fields.
        assert payload["provider"] == "openai"
        assert payload["model"] == "gpt-5"
        assert payload["window_limit"] == 400_000
        assert payload["distance_to_compaction_tokens"] == max(
            payload["limit"] - payload["used"], 0
        )
        assert payload["distance_to_compaction_tokens"] > 0

        breakdown = payload["breakdown"]
        assert breakdown["prompt_overhead_tokens"] == max(
            payload["used"] - breakdown["messages_tokens"], 0
        )
        assert breakdown["prompt_overhead_tokens"] >= 0
        assert breakdown["image_messages"] == 1

        by_role = breakdown["by_role"]
        assert sum(bucket["tokens"] for bucket in by_role.values()) == breakdown[
            "messages_tokens"
        ]
        assert sum(bucket["count"] for bucket in by_role.values()) == 5
        assert by_role["user"]["count"] == 2
        assert by_role["assistant"]["count"] == 1
        assert by_role["tool"]["count"] == 1
        assert by_role["unknown"]["count"] == 1
        assert all(bucket["tokens"] > 0 for bucket in by_role.values())
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_a_session_with_no_messages_reports_a_zero_breakdown():
    repository = SqliteRepository(DatabaseConfig(path=":memory:"))
    await repository.connect()
    try:
        await repository.save_session(
            Session(id="blank", provider="openai", model="gpt-5")
        )
        service = await _service_with(repository)
        payload = await service.get_context("blank")

        assert payload["used"] == 0
        assert payload["distance_to_compaction_tokens"] == payload["limit"]
        assert payload["breakdown"] == {
            "messages_tokens": 0,
            "prompt_overhead_tokens": 0,
            "by_role": {},
            "image_messages": 0,
        }
    finally:
        await repository.close()
