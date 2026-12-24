"""Compaction pipeline gate: over-threshold histories fold end to end.

``tests/test_compaction.py`` pins the pieces (split points, boundary placement,
retry, failure atomicity) and ``tests/test_budget_and_cheap_routing.py`` pins
that the summary call receives the cheap model. This file pins the *pipeline*
contract those pieces compose into: an oversized history triggers one summary,
the summary is persisted and leads the active history, the recent window
survives verbatim, the session keeps accepting messages afterwards — and the
threshold is judged against the main model's window even when summarisation
itself is routed to a cheap model.
"""

from __future__ import annotations

import time

import pytest
from novakit.llm.provider import Done, TextDelta
from novakit.session.models import NewMessage

from nova.agent.compaction import CompactionController
from nova.agent.compaction.adapter import NovaCompactor
from nova.db.config import DatabaseConfig
from nova.db.sqlite.repository import SqliteRepository
from nova.session.manager import SessionContext

WINDOW = 4_000


class _RecordingSummaryProvider:
    """Stub LLM that records the model each summary call was made with."""

    def __init__(self, summary: str = "gate summary text") -> None:
        self._summary = summary
        self.models_seen: list[str] = []

    async def chat_stream(self, messages, model="m", tools=None, **kwargs):
        """Yield the canned summary in two deltas, recording *model*."""
        self.models_seen.append(model)
        midpoint = len(self._summary) // 2
        yield TextDelta(content=self._summary[:midpoint])
        yield TextDelta(content=self._summary[midpoint:])
        yield Done(content=self._summary)

    async def count_tokens(self, text: str, model: str | None = None) -> int:
        """Return a character-count token estimate."""
        return len(text)


async def _seed(db: SqliteRepository, session_id: str, *, bulky: bool) -> None:
    """Seed a session: four bulky turns, then a short recent turn to keep."""
    session = SessionContext.create()
    session.id = session_id
    await db.save_session(session)
    now = int(time.time() * 1000)
    for turn in range(4):
        pad = "x" * 8_000 if bulky else "x" * 10
        await db.add_message(
            NewMessage(session_id, "user", f"q{turn} " + pad, time_created=now + turn)
        )
        await db.add_message(
            NewMessage(
                session_id,
                "assistant",
                f"a{turn} " + pad,
                time_created=now + 10 + turn,
            )
        )
    await db.add_message(
        NewMessage(session_id, "user", "RECENT-QUESTION", time_created=now + 100)
    )
    await db.add_message(
        NewMessage(session_id, "assistant", "RECENT-ANSWER", time_created=now + 101)
    )


def _patch_window(monkeypatch: pytest.MonkeyPatch, seen: list[tuple[str, str]]):
    """Pin every context-limit lookup to WINDOW, recording (model, provider)."""

    def limit(model, provider):
        seen.append((model, provider))
        return WINDOW

    monkeypatch.setattr("nova.agent.compaction.orchestrator.get_context_limit", limit)
    monkeypatch.setattr("nova.agent.compaction.policy.get_context_limit", limit)


async def _emit(event, payload) -> None:
    """Sink for compaction events."""
    return None


@pytest.mark.asyncio
async def test_over_threshold_history_folds_and_session_continues(monkeypatch):
    """One pipeline pass: trigger, persist, keep the recent window verbatim."""
    # Arrange
    _patch_window(monkeypatch, [])
    db = SqliteRepository(DatabaseConfig(path=":memory:"))
    await db.connect()
    try:
        session_id = "gate-pipeline"
        await _seed(db, session_id, bulky=True)
        live_session = await db.get_session(session_id)
        messages = await db.get_messages(session_id)
        stub = _RecordingSummaryProvider()
        controller = CompactionController(model="main-m", provider="main-p")

        # Act
        async for _ in controller.maybe_compact(
            messages=messages, session=live_session, db=db, llm=stub, emit=_emit
        ):
            pass

        # Assert: exactly one summary call, summary persisted and leading.
        assert controller.compacted is True
        assert stub.models_seen == ["main-m"]
        active = await db.get_messages(session_id)
        summaries = [m for m in active if m.summary == 1]
        assert len(summaries) == 1
        assert "gate summary text" in summaries[0].content
        assert active[0].summary == 1
        assert (await db.get_session(session_id))["compacted_at"] is not None

        # Assert: recent window verbatim, oldest turns gone from the active set.
        contents = [m.content or "" for m in active]
        assert "RECENT-QUESTION" in contents
        assert "RECENT-ANSWER" in contents
        assert not any(c.startswith("q0 ") for c in contents)

        # Assert: the session continues after compaction.
        await db.add_message(NewMessage(session_id, "user", "AFTER-COMPACTION"))
        continued = await db.get_messages(session_id)
        continued_contents = [m.content or "" for m in continued]
        assert "AFTER-COMPACTION" in continued_contents
        assert any("gate summary text" in c for c in continued_contents)
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_under_threshold_history_is_left_untouched(monkeypatch):
    """Below the threshold the pipeline is a no-op: no call, no rewrite."""
    # Arrange
    _patch_window(monkeypatch, [])
    db = SqliteRepository(DatabaseConfig(path=":memory:"))
    await db.connect()
    try:
        session_id = "gate-under"
        await _seed(db, session_id, bulky=False)
        live_session = await db.get_session(session_id)
        messages = await db.get_messages(session_id)
        before_ids = [m.id for m in messages]
        stub = _RecordingSummaryProvider()
        controller = CompactionController(model="main-m", provider="main-p")

        # Act
        async for _ in controller.maybe_compact(
            messages=messages, session=live_session, db=db, llm=stub, emit=_emit
        ):
            pass

        # Assert
        assert controller.compacted is False
        assert stub.models_seen == []
        active = await db.get_messages(session_id)
        assert [m.id for m in active] == before_ids
        assert not [m for m in active if m.summary == 1]
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_threshold_is_judged_on_the_main_window_not_the_cheap_one(monkeypatch):
    """Cheap routing changes who summarises, never what counts as oversized.

    The cheap model's window is huge, so a threshold judged against it would
    never fire; the fold must still happen because the *main* window is small,
    and every limit lookup must name the main model.
    """
    # Arrange
    seen: list[tuple[str, str]] = []

    def limit(model, provider):
        seen.append((model, provider))
        return WINDOW if model == "main-m" else 10**9

    monkeypatch.setattr("nova.agent.compaction.orchestrator.get_context_limit", limit)
    monkeypatch.setattr("nova.agent.compaction.policy.get_context_limit", limit)

    db = SqliteRepository(DatabaseConfig(path=":memory:"))
    await db.connect()
    try:
        session_id = "gate-cheap-threshold"
        await _seed(db, session_id, bulky=True)
        live_session = await db.get_session(session_id)
        messages = await db.get_messages(session_id)
        main = _RecordingSummaryProvider("main summary")
        cheap = _RecordingSummaryProvider("cheap folded text")
        controller = CompactionController(model="main-m", provider="main-p")
        compactor = NovaCompactor(
            controller, data_source=db, llm=cheap, model="tiny-sum"
        )

        # Act
        async for _ in compactor.maybe_compact(messages, live_session, main, _emit):
            pass

        # Assert: folded via the cheap route, judged by the main window.
        assert compactor.compacted is True
        assert cheap.models_seen == ["tiny-sum"]
        assert main.models_seen == []
        assert seen, "the threshold must have been consulted"
        assert {model for model, _provider in seen} == {"main-m"}
        active = await db.get_messages(session_id)
        assert any("cheap folded text" in (m.content or "") for m in active)
    finally:
        await db.close()
